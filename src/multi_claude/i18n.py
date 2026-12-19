"""面向用户的提示文字在英文与中文之间切换（方案 docs/feature/feature-i18n-zh.md）。

用法与 gettext 相同：代码里保留英文原句，外面套 `_()`，格式化由调用处 `.format()` 做；
中文对照表在 zh.py，按英文原句查。语言按“环境变量 MULTI_CLAUDE_LANG > <状态目录>/lang > 英文”
取一次，进程内不再变（测试用 set_lang / reset 切换）。

边界：
- 英文时 `_()` 原样返回同一个 str，`setup()` 什么都不改，英文输出逐字不变。
- 只翻显示给人看的文字；写进文件的内容、--json 键名、表头与状态取值、前缀不经这里。
- 模块级常量在导入时就按当时语言翻好，所以 platform.py、fsutil.py 顶层不得调 `_()`
  （本模块解析语言时要导入 platform，顶层调用会循环导入）。
"""

import argparse
import os
import re
import sys
import textwrap
import unicodedata
from typing import Dict, List, Optional, Tuple

ENV_VAR = "MULTI_CLAUDE_LANG"
LANG_FILE_NAME = "lang"
LANGUAGES = ("en", "zh")
DEFAULT_LANG = "en"

# 语言来源，lang 命令按它显示“由谁决定”
SOURCE_ENV = "env"
SOURCE_FILE = "file"
SOURCE_DEFAULT = "default"

# None 表示还没解析；解析一次后整个进程沿用（模块级常量已按它翻好，中途改会前后不一致）
_resolved: Optional[Tuple[str, str]] = None
# setup() 换掉的 argparse 原函数，reset() 用它复原；None 表示没有接管
_saved_argparse: Optional[Dict[str, object]] = None


def lang_file_path() -> str:
    # 函数内导入：platform 在导入期不依赖本模块，但本模块被很多模块在顶层导入，放顶层会形成循环
    from . import platform
    return os.path.join(platform.state_dir(), LANG_FILE_NAME)


def _normalize(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    value = value.strip().lower()
    return value if value in LANGUAGES else None


def _read_lang_file() -> Optional[str]:
    try:
        # utf-8-sig：Windows 记事本保存时会带 BOM，按普通 utf-8 读会多出一个不可见字符而认不出
        with open(lang_file_path(), encoding="utf-8-sig") as handle:
            return _normalize(handle.read())
    except (OSError, ValueError):
        # 文件不存在、读不了、不是 utf-8：一律当作没设置，不报错（报错本身也需要先定语言）
        return None


def resolve() -> Tuple[str, str]:
    """返回（语言, 来源）。非法取值与读失败都退回英文，不抛异常。"""
    global _resolved
    if _resolved is None:
        from_env = _normalize(os.environ.get(ENV_VAR))
        if from_env is not None:
            _resolved = (from_env, SOURCE_ENV)
        else:
            from_file = _read_lang_file()
            _resolved = (from_file, SOURCE_FILE) if from_file is not None else (DEFAULT_LANG, SOURCE_DEFAULT)
    return _resolved


def current() -> str:
    return resolve()[0]


def env_override() -> Optional[str]:
    """环境变量里合法的语言；lang 命令写设置文件时用它提醒“当前由环境变量决定”。"""
    return _normalize(os.environ.get(ENV_VAR))


def set_lang(value: str, source: str = SOURCE_FILE) -> None:
    """把本进程的语言改成 value。只用于 lang 命令写入后的确认句与测试；已导入模块的常量不会跟着变。"""
    global _resolved
    _resolved = (value, source)


class _Text(str):
    """中文译文：普通 str，另带英文原句，格式化失败时退回英文，绝不因译文写错让命令崩溃。

    不重写 __eq__ / __hash__：相等与哈希按译文内容，与普通 str 相同。`+`、str() 得到的是普通 str，
    失去这层防护；真正的保证是 tests/test_i18n.py 的占位符一致检查。
    """

    def __new__(cls, value: str, english: Optional[str] = None) -> "_Text":
        obj = str.__new__(cls, value)
        # english 带默认值：copy / pickle 重建时只传一个参数
        obj.english = value if english is None else english
        return obj

    def format(self, *args: object, **kwargs: object) -> str:
        try:
            return str.format(self, *args, **kwargs)
        except (IndexError, KeyError, ValueError, AttributeError, TypeError):
            return str.format(self.english, *args, **kwargs)

    def __mod__(self, values: object) -> str:
        try:
            return str.__mod__(self, values)
        except (KeyError, ValueError, TypeError):
            return str.__mod__(self.english, values)


def _zh_lookup(table_name: str, text: str) -> str:
    from . import zh
    translated = getattr(zh, table_name).get(text)
    return _Text(translated, text) if translated is not None else text


def _(text: str) -> str:
    """提示文字的当前语言版本。英文、或对照表里没有这句时原样返回。"""
    if current() != "zh":
        return text
    return _zh_lookup("ZH", text)


def _n(singular: str, plural: str, count: int) -> str:
    """带数量的提示：英文按 count 选单数或复数整句；中文只有一句，按英文单数句查表。"""
    if current() != "zh":
        return singular if count == 1 else plural
    from . import zh
    translated = zh.ZH.get(singular)
    english = singular if count == 1 else plural
    return _Text(translated, english) if translated is not None else english


def display_width(text: str) -> int:
    """文字在终端里占的格数：中日韩等宽字符占 2 格，组合字符和零宽连接符不占格。

    表情符号的组合序列在不同终端里宽度不一，这里可能差一格。
    """
    width = 0
    for char in text:
        # U+200C、U+200D 是 clean_title 特意保留的零宽字符
        if char in "\u200c\u200d" or unicodedata.category(char) in ("Mn", "Me"):
            continue
        width += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return width


def pad(text: str, width: int) -> str:
    """按显示宽度补空格到 width；全 ASCII 时与 str.ljust 相同。"""
    return text + " " * max(0, width - display_width(text))


# 折行的最小单位：一段空白、一个连续的可见 ASCII 词、或单个其它字符（中文逐字可断）
_WRAP_TOKEN = re.compile(r"\s+|[\x21-\x7e]+|.", re.S)


def wrap(text: str, width: int) -> List[str]:
    """按显示宽度折行。全 ASCII 时直接交给 textwrap.wrap，保证英文与原来逐字相同。"""
    if all(ord(char) < 128 for char in text):
        return textwrap.wrap(text, width)
    lines: List[str] = []
    line = ""
    line_width = 0
    for token in _WRAP_TOKEN.findall(text):
        if token.isspace():
            # 连续空白压成一个空格；行首不留空格
            if line:
                line += " "
                line_width += 1
            continue
        token_width = display_width(token)
        if line and line_width + token_width > width:
            lines.append(line.rstrip())
            line = ""
            line_width = 0
        line += token
        line_width += token_width
    if line.strip():
        lines.append(line.rstrip())
    return lines


def _argparse_gettext(text: str) -> str:
    return _zh_lookup("ZH_ARGPARSE", text)


def _argparse_ngettext(singular: str, plural: str, count: int) -> str:
    return _zh_lookup("ZH_ARGPARSE", singular if count == 1 else plural)


def _split_lines_by_width(self: argparse.HelpFormatter, text: str, width: int) -> List[str]:
    # 与 argparse 原实现相同（先压空白再折行），只把按字数折行换成按显示宽度折行，
    # 否则中文选项说明一行会宽出将近一倍
    text = self._whitespace_matcher.sub(" ", text).strip()
    return wrap(text, width)


def setup() -> None:
    """进程开头调用一次：中文时接管 argparse 的自带文字与折行，并让输出流遇到写不出的字符时替换而不是崩溃。"""
    global _saved_argparse
    if current() != "zh":
        return
    if _saved_argparse is None:
        saved: Dict[str, object] = {}
        # argparse 3.8–3.13 都在模块顶层 `from gettext import gettext as _, ngettext`，调用时按模块全局名查找；
        # 以后版本若改写法，这里取不到就跳过，那部分文字保持英文
        for name, replacement in (("_", _argparse_gettext), ("ngettext", _argparse_ngettext)):
            if hasattr(argparse, name):
                saved[name] = getattr(argparse, name)
                setattr(argparse, name, replacement)
        saved["_split_lines"] = argparse.HelpFormatter.__dict__["_split_lines"]
        argparse.HelpFormatter._split_lines = _split_lines_by_width  # type: ignore[assignment]
        _saved_argparse = saved
    for stream in (sys.stdout, sys.stderr):
        # 输出到非 UTF-8 的管道或文件时中文写不出，替换成 ? 而不是抛 UnicodeEncodeError；
        # 进程内测试换成的 StringIO 没有 reconfigure
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(errors="replace")
            except (ValueError, OSError):
                pass


def reset() -> None:
    """复原 argparse 并清掉语言缓存。只给测试用。"""
    global _resolved, _saved_argparse
    if _saved_argparse is not None:
        for name in ("_", "ngettext"):
            if name in _saved_argparse:
                setattr(argparse, name, _saved_argparse[name])
        argparse.HelpFormatter._split_lines = _saved_argparse["_split_lines"]  # type: ignore[assignment]
        _saved_argparse = None
    _resolved = None
