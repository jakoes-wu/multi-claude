"""提示文字中英切换（方案 docs/feature/feature-i18n-zh.md §8）。

三类检查：
- 静态：按语法树核对每条 `_()` / `_n()` 都有中文、占位符一致、文字被代码依赖的位置守住约束，
  并反向扫描源码里没套 `_()` 又不在白名单里的英文提示（新增提示忘了翻，CI 就失败）。
- 进程内：i18n 本身的取语言、格式化防护、对齐与折行、argparse 接管与复原。
  已导入模块的常量不会跟着 set_lang 变，所以凡涉及模块级常量的中文断言都走子进程。
- 子进程：MULTI_CLAUDE_LANG=zh 下的帮助、报错、lang 命令与写文件内容。
"""

import argparse
import ast
import io
import os
import re
import string
import sys
import tempfile
import tokenize
import unittest
from unittest import mock

from helpers import CliTestCase, SRC

from multi_claude import i18n, zh  # noqa: E402

PACKAGE = os.path.join(SRC, "multi_claude")
TESTS = os.path.dirname(os.path.abspath(__file__))

# 整函数白名单：生成写进文件的内容（启动命令、补全脚本、shell 配置块），或在语言设置之前输出（钩子）
WHITELIST_FUNCTIONS = {
    "hook.py": {"main", "_main_windows"},
    "launcher.py": {"render", "render_windows", "_net_check_lines", "_identity_lines", "_proxy_lines"},
    "routes.py": {"render_router", "render_router_windows"},
    "completion.py": {"_bash", "_zsh", "_fish", "_powershell", "_positional_cases"},
    "shellrc.py": {"block_lines"},
}
# argparse 自带文字里保持英文的两句：error / warning 前缀不翻
ARGPARSE_KEEP = {"%(prog)s: error: %(message)s\n", "%(prog)s: warning: %(message)s\n"}
# §5.1.5：clashfind 按第一个 ": " 拆出原因的消息
CLASH_SPLIT_KEYS = ("Clash controller {}: {}", "Clash controller {}: timed out")
# §5.1.5：clashfind 取最后一个空格后的状态码
CLASH_HTTP_KEY = "Clash controller {} returned HTTP {}"
FIRST_LINE_KEY = "Claude Code was not started: network check failed for account {} ({}){}"


def source_files():
    for name in sorted(os.listdir(PACKAGE)):
        if name.endswith(".py") and name not in ("zh.py", "i18n.py"):
            yield name, os.path.join(PACKAGE, name)


def parse(path):
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    return text, ast.parse(text)


def is_gettext_call(node):
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("_", "_n")


def extracted_keys():
    """源码里全部 `_()` 第一个参数与 `_n()` 单数句（中文按单数句查表）。"""
    keys = {}
    for name, path in source_files():
        _text, tree = parse(path)
        for node in ast.walk(tree):
            if is_gettext_call(node) and node.args and isinstance(node.args[0], ast.Constant):
                keys.setdefault(node.args[0].value, []).append("{}:{}".format(name, node.lineno))
    return keys


def format_fields(text):
    """str.format 的占位符：自动编号换算成序号，返回 {(序号或名字, 转换符, 格式说明)} 集合。"""
    fields = set()
    auto = 0
    for _literal, field, spec, conversion in string.Formatter().parse(text):
        if field is None:
            continue
        name = field
        if field == "":
            name = str(auto)
            auto += 1
        fields.add((name, conversion, spec))
    return fields


PERCENT = re.compile(r"%(?:\([^)]*\))?[sdr%]")


def display_lines_ok(text, limit):
    return all(i18n.display_width(line) <= limit for line in text.split("\n"))


class TableTest(unittest.TestCase):
    """§8-2 ～ §8-4、§5.1.5：对照表本身。"""

    def test_every_key_translated_and_no_extra(self):
        keys = extracted_keys()
        missing = sorted(set(keys) - set(zh.ZH))
        self.assertEqual(missing, [], "没有中文的提示：{}".format([(k, keys[k][0]) for k in missing[:20]]))
        extra = sorted(set(zh.ZH) - set(keys))
        self.assertEqual(extra, [], "对照表里多余的条目（英文改了或删了？）")

    def test_gettext_argument_is_literal(self):
        for name, path in source_files():
            _text, tree = parse(path)
            for node in ast.walk(tree):
                if is_gettext_call(node):
                    count = 3 if node.func.id == "_n" else 1
                    with self.subTest(at="{}:{}".format(name, node.lineno)):
                        self.assertEqual(len(node.args), count)
                        literal = node.args[:2] if node.func.id == "_n" else node.args
                        self.assertTrue(all(isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                                            for arg in literal))

    def test_argparse_texts_covered(self):
        with open(argparse.__file__, encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
        found = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id == "_" and node.args and isinstance(node.args[0], ast.Constant):
                    found.add(node.args[0].value)
                if node.func.id == "ngettext":
                    found.update(arg.value for arg in node.args[:2] if isinstance(arg, ast.Constant))
        self.assertTrue(found, "当前解释器的 argparse 改了写法，抽不到文字")
        self.assertEqual(sorted(found - ARGPARSE_KEEP - set(zh.ZH_ARGPARSE)), [])
        self.assertFalse(ARGPARSE_KEEP & set(zh.ZH_ARGPARSE))

    def test_placeholders_match(self):
        for table in (zh.ZH, zh.ZH_ARGPARSE):
            for english, chinese in table.items():
                with self.subTest(english=english):
                    self.assertEqual(format_fields(chinese), format_fields(english))
                    self.assertEqual(sorted(PERCENT.findall(chinese)), sorted(PERCENT.findall(english)))

    def test_layout_kept(self):
        for english, chinese in zh.ZH.items():
            with self.subTest(english=english):
                # 行首缩进（两格以上或换行）与结尾换行都是排版的一部分，译文要照留
                lead = english[:len(english) - len(english.lstrip())]
                if len(lead) >= 2 or "\n" in lead:
                    self.assertTrue(chinese.startswith(lead))
                self.assertEqual(len(chinese) - len(chinese.rstrip("\n")), len(english) - len(english.rstrip("\n")))
                for prefix in ("multi-claude: ", "[multi-claude] "):
                    if english.startswith(prefix):
                        self.assertTrue(chinese.startswith(prefix))
                if "\n" in english.rstrip("\n"):
                    # 手工断行的说明：中文同样手工断行，每行不超过 79 个显示宽度（argparse 原样输出，不再折行）
                    self.assertIn("\n", chinese.rstrip("\n"))
                    self.assertTrue(display_lines_ok(chinese, 79), chinese)

    def test_texts_parsed_by_code(self):
        """§5.1.5：失败提示首行保留 network check failed；clashfind 要拆的两种消息守住格式。"""
        self.assertIn("network check failed", zh.ZH[FIRST_LINE_KEY])
        for key in CLASH_SPLIT_KEYS:
            chinese = zh.ZH[key]
            self.assertEqual(chinese.index(": "), chinese.index("{}") + 2, chinese)
        self.assertTrue(zh.ZH[CLASH_HTTP_KEY].endswith(" {}"))


class SourceScanTest(unittest.TestCase):
    """§8-5：反向全量扫描漏翻，以及几条防回归的写法约束。"""

    def keep_lines(self, path):
        lines = set()
        with open(path, encoding="utf-8") as handle:
            for token in tokenize.generate_tokens(handle.readline):
                if token.type == tokenize.COMMENT and "i18n: keep" in token.string:
                    lines.add(token.start[0])
        return lines

    def test_no_untranslated_messages(self):
        problems = []
        for name, path in source_files():
            _text, tree = parse(path)
            keep = self.keep_lines(path)
            parents = {}
            for node in ast.walk(tree):
                for child in ast.iter_child_nodes(node):
                    parents[child] = node
            docstrings = set()
            for node in ast.walk(tree):
                if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
                    first = node.body[0]
                    if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                        docstrings.add(first.value)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Constant) or not isinstance(node.value, str) or node in docstrings:
                    continue
                value = node.value
                if not re.search(r"[A-Za-z]", value) or not (" " in value or value.rstrip().endswith(":")):
                    continue
                # 示例命令与前缀本身不翻（前缀在任何语言下保持原样）
                if value.startswith("multi-claude ") or value in ("multi-claude: ", "[multi-claude] "):
                    continue
                if is_gettext_call(parents.get(node)):
                    continue
                if set(range(node.lineno, node.end_lineno + 1)) & keep:
                    continue
                owner = node
                function = None
                while owner in parents:
                    owner = parents[owner]
                    if isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        function = owner.name
                        break
                if function in WHITELIST_FUNCTIONS.get(name, ()):
                    continue
                problems.append("{}:{} {!r}".format(name, node.lineno, value[:60]))
        self.assertEqual(problems, [], "没套 _() 也没标 # i18n: keep 的英文提示")

    def test_no_plural_suffix_trick(self):
        for name, path in source_files():
            _text, tree = parse(path)
            for node in ast.walk(tree):
                if isinstance(node, ast.IfExp) and all(isinstance(side, ast.Constant) for side in (node.body, node.orelse)):
                    with self.subTest(at="{}:{}".format(name, node.lineno)):
                        self.assertNotEqual({node.body.value, node.orelse.value}, {"", "s"}, "复数请用 _n()")

    def test_no_top_level_gettext_in_platform_and_fsutil(self):
        # i18n 解析语言时要导入 platform：这两个模块顶层调 _() 会循环导入
        for name in ("platform.py", "fsutil.py"):
            _text, tree = parse(os.path.join(PACKAGE, name))
            for statement in tree.body:
                if isinstance(statement, (ast.FunctionDef, ast.ClassDef)):
                    continue
                for node in ast.walk(statement):
                    self.assertFalse(is_gettext_call(node), "{}:{}".format(name, getattr(node, "lineno", "?")))

    def test_underscore_not_rebound(self):
        # 函数里给 _ 赋值会让整个函数里的 _ 变成局部变量，_("...") 就会出错
        for name, path in source_files():
            _text, tree = parse(path)
            for function in ast.walk(tree):
                if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for node in ast.walk(function):
                        if isinstance(node, ast.Name) and node.id == "_" and isinstance(node.ctx, ast.Store):
                            self.fail("{}:{} 给 _ 赋值".format(name, node.lineno))

    def test_helpers_imported_first(self):
        for name in sorted(os.listdir(TESTS)):
            if not (name.startswith("test_") and name.endswith(".py")):
                continue
            with open(os.path.join(TESTS, name), encoding="utf-8") as handle:
                lines = handle.read().split("\n")
            first_package = next((i for i, line in enumerate(lines)
                                  if re.match(r"(import multi_claude|from multi_claude)", line)), None)
            if first_package is None:
                continue
            first_helpers = next((i for i, line in enumerate(lines)
                                  if re.match(r"(import helpers|from helpers import)", line)), None)
            with self.subTest(file=name):
                self.assertIsNotNone(first_helpers)
                self.assertLess(first_helpers, first_package)


class InProcessTest(unittest.TestCase):
    """§8-6、§8-10：i18n 本身。每个切中文的用例结束时复原 argparse 与语言缓存。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.addCleanup(i18n.reset)
        i18n.reset()

    def environ(self, **values):
        env = {key: value for key, value in os.environ.items() if key != i18n.ENV_VAR}
        env.update({"XDG_CONFIG_HOME": self.tmp, "APPDATA": self.tmp})
        env.update(values)
        return mock.patch.dict(os.environ, env, clear=True)

    def write_lang(self, content, encoding="utf-8"):
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.tmp, "APPDATA": self.tmp}):
            path = i18n.lang_file_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding=encoding) as handle:
            handle.write(content)

    def test_resolution_order(self):
        with self.environ():
            self.assertEqual(i18n.resolve(), ("en", i18n.SOURCE_DEFAULT))
        i18n.reset()
        self.write_lang("zh\n")
        with self.environ():
            self.assertEqual(i18n.resolve(), ("zh", i18n.SOURCE_FILE))
        i18n.reset()
        with self.environ(MULTI_CLAUDE_LANG=" EN "):
            self.assertEqual(i18n.resolve(), ("en", i18n.SOURCE_ENV))

    def test_bad_values_fall_back_to_english(self):
        for env_value, file_content in (("fr", None), ("", "jp"), ("", b"\xff\xfe")):
            i18n.reset()
            if isinstance(file_content, bytes):
                with self.environ():
                    path = i18n.lang_file_path()
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as handle:
                    handle.write(file_content)
            elif file_content is not None:
                self.write_lang(file_content)
            with self.environ(MULTI_CLAUDE_LANG=env_value):
                self.assertEqual(i18n.current(), "en")

    def test_bom_file(self):
        self.write_lang("\ufeffzh\r\n")
        with self.environ():
            self.assertEqual(i18n.current(), "zh")

    def test_resolved_once(self):
        with self.environ(MULTI_CLAUDE_LANG="zh"):
            self.assertEqual(i18n.current(), "zh")
        with self.environ(MULTI_CLAUDE_LANG="en"):
            self.assertEqual(i18n.current(), "zh")

    def test_english_returns_same_object(self):
        i18n.set_lang("en")
        text = "account {!r} already exists"
        self.assertIs(i18n._(text), text)
        self.assertEqual(i18n._n("ends on {} ({} day left)", "ends on {} ({} days left)", 2),
                         "ends on {} ({} days left)")

    def test_chinese_and_format_fallback(self):
        i18n.set_lang("zh")
        self.assertEqual(i18n._("account {!r} already exists").format("w"), "账号 'w' 已存在")
        self.assertEqual(i18n._("no such sentence"), "no such sentence")
        self.assertEqual(i18n._n("ends on {} ({} day left)", "ends on {} ({} days left)", 3).format("d", 3),
                         "d 失效（还剩 3 天）")
        broken = i18n._Text("坏的 {2}", "fine {}")
        self.assertEqual(broken.format("x"), "fine x")
        self.assertEqual(i18n._Text("坏的 %(x)s", "fine %s") % "y", "fine y")
        # 相等、哈希、复制都按普通 str
        import copy
        import pickle
        self.assertEqual(copy.copy(broken), "坏的 {2}")
        self.assertEqual(pickle.loads(pickle.dumps(broken)), "坏的 {2}")
        self.assertEqual(hash(broken), hash("坏的 {2}"))

    def test_width_pad_wrap(self):
        self.assertEqual(i18n.display_width("中a"), 3)
        self.assertEqual(i18n.pad("失败：", 10), "失败：    ")
        self.assertEqual(i18n.pad("failed:", 10), "failed:".ljust(10))
        english = "check the accounts, launchers and environment and print what to fix " * 3
        import textwrap
        self.assertEqual(i18n.wrap(english, 30), textwrap.wrap(english, 30))
        lines = i18n.wrap("把共享项链接进本账号；给了 DIR 时还把 DIR 设为所有账号的共享目录（默认 ~/.claude-shared）", 30)
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(i18n.display_width(line) <= 30 for line in lines), lines)
        self.assertFalse(any(line.startswith(" ") for line in lines))

    def test_setup_and_reset(self):
        original = (argparse._, argparse.ngettext, argparse.HelpFormatter.__dict__["_split_lines"])
        i18n.set_lang("en")
        i18n.setup()
        self.assertIs(argparse._, original[0])
        i18n.set_lang("zh")
        streams = (io.StringIO(), io.StringIO())
        with mock.patch.object(sys, "stdout", streams[0]), mock.patch.object(sys, "stderr", streams[1]):
            i18n.setup()  # StringIO 没有 reconfigure，不应报错
        self.assertEqual(argparse._("usage: "), "用法：")
        self.assertEqual(argparse.ngettext("expected %s argument", "expected %s arguments", 2), "需要 %s 个参数")
        i18n.reset()
        self.assertEqual((argparse._, argparse.ngettext, argparse.HelpFormatter.__dict__["_split_lines"]), original)

    def test_failure_text_alignment(self):
        """§8-8：短标签组正文都从第 13 格起；Windows 两行正文起点相同；POSIX skip once 标签后一个空格。"""
        from multi_claude import launchgate
        from multi_claude.config import parse_config
        import json
        data = {"root": self.tmp, "bin_dir": self.tmp, "accounts": {"work": {"net_check": {"level": "basic"}}}}
        account = parse_config(json.dumps(data), "test").accounts["work"]
        results = [launchgate.CheckResult("proxy-port", False, "x", 3, launchgate.REASON_PORT)]
        i18n.set_lang("zh")
        for windows in (False, True):
            with mock.patch.object(launchgate.platform, "IS_WINDOWS", windows):
                lines = launchgate.failure_text(account, results, "claude-work").split("\n")
            self.assertTrue(lines[0].startswith("multi-claude: "))
            self.assertIn("network check failed", lines[0])
            short = [line for line in lines[1:] if not line.startswith("  跳过一次")]
            for line in short:
                body_start = self.body_column(line)
                self.assertEqual(body_start, 13, line)
            skips = [line for line in lines if line.startswith("  跳过一次")]
            if windows:
                self.assertEqual(len(skips), 2)
                self.assertEqual(self.body_column(skips[0]), self.body_column(skips[1]))
            else:
                self.assertEqual(len(skips), 1)
                self.assertIn("）： ", skips[0])

    @staticmethod
    def body_column(line):
        # 标签以全角冒号结束，之后的空格都是补齐；正文从第一个非空格字符开始
        head, rest = line.split("：", 1)
        padding = len(rest) - len(rest.lstrip(" "))
        return i18n.display_width(head + "：") + padding

    def test_clashfind_describe_in_chinese(self):
        """§8-9：中文下连不上的候选说明只含原因，不带地址。"""
        from multi_claude import clashfind, launchgate
        i18n.set_lang("zh")
        address = "127.0.0.1:1"
        for message, expected in (
                (i18n._("Clash controller {}: {}").format(address, i18n._("connection refused")), "连接被拒绝"),
                (i18n._("Clash controller {}: timed out").format(address), "超时")):
            failure = launchgate.CheckFailure(message, "unreachable")
            self.assertEqual(clashfind._describe(failure), expected)
        failure = launchgate.CheckFailure(i18n._("Clash controller {} returned HTTP {}").format(address, 503), "http")
        self.assertEqual(clashfind._describe(failure), "HTTP 503")


class ChineseCliTest(CliTestCase):
    """§8-7、§8-8、§8-11 ～ §8-13：子进程里的中文输出。"""

    ZH_ENV = {"MULTI_CLAUDE_LANG": "zh", "COLUMNS": "80"}

    def subcommands(self):
        from multi_claude import cli
        parser = cli.build_parser()
        action = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
        return sorted(set(action.choices))

    def test_help_is_chinese_and_fits(self):
        top = self.ok("--help", env=self.ZH_ENV).out
        self.assertIn("用法：", top)
        # 3.8 的 argparse 标题是 optional arguments（可选参数），3.10 起是 options（选项）
        self.assertTrue("选项" in top or "可选参数" in top, top)
        for name in self.subcommands():
            with self.subTest(command=name):
                text = self.ok(name, "--help", env=self.ZH_ENV).out
                self.assertIn("用法：", text)
                # 选项说明由 argparse 按显示宽度折行；说明段（示例之前、用法之后）逐行不超过 80
                body = text.split("示例：")[0]
                for line in body.split("\n")[1:]:
                    if line.startswith(" " * 6) and line.strip().startswith(("[", "multi-claude")):
                        continue  # 用法行的续行
                    self.assertLessEqual(i18n.display_width(line), 80, line)

    def test_usage_error_keeps_error_prefix(self):
        result = self.run_cli("add", env=self.ZH_ENV)
        self.assertEqual(result.code, 2)
        self.assertIn("error:", result.err)
        self.assertIn("缺少以下参数", result.err)

    def test_messages_and_prefix(self):
        self.ok("add", "work", env=self.ZH_ENV)
        result = self.run_cli("path", "ghost", env=self.ZH_ENV)
        self.assertNotEqual(result.code, 0)
        self.assertIn("账号 'ghost' 没有登记", result.err)
        self.assertTrue(result.err.startswith("[multi-claude]"), result.err)
        doctor = self.run_cli("doctor", env=self.ZH_ENV)
        self.assertIn("项正常", doctor.out)

    def test_lang_command(self):
        self.assertEqual(self.ok("lang").out.strip(), "en (default)")
        self.ok("lang", "zh")
        shown = self.ok("lang").out.strip()
        self.assertTrue(shown.startswith("zh（设置文件 "), shown)
        self.assertIn("用法：", self.ok("--help").out)
        override = self.run_cli("lang", "en", env={"MULTI_CLAUDE_LANG": "zh"})
        self.assertEqual(override.code, 0)
        self.assertIn("MULTI_CLAUDE_LANG=zh", override.err)
        self.assertEqual(self.ok("lang", env={"MULTI_CLAUDE_LANG": "zh"}).out.strip(), "zh（由 MULTI_CLAUDE_LANG 决定）")
        self.assertEqual(self.run_cli("lang", "fr").code, 2)
        self.ok("lang", "en")
        self.assertIn("usage:", self.ok("--help").out)

    def test_ascii_output_does_not_crash(self):
        result = self.run_cli("--help", env=dict(self.ZH_ENV, PYTHONIOENCODING="ascii"))
        self.assertEqual(result.code, 0, result)

    def test_written_files_stay_english(self):
        self.ok("add", "work", "--proxy", "7901")
        bin_dir = os.path.join(self.home, ".local", "bin")
        before = self.snapshot(bin_dir)
        self.ok("apply", env=self.ZH_ENV)
        self.assertTrue(before)
        self.assertEqual(self.snapshot(bin_dir), before)

    def test_lang_zh_on_ascii_output(self):
        # 从英文切到中文、输出编码是 ascii 时，确认句不得让命令崩溃
        result = self.run_cli("lang", "zh", env={"PYTHONIOENCODING": "ascii"})
        self.assertEqual(result.code, 0, result)

    @unittest.skipIf(sys.platform == "win32", "zsh 配置块只在 POSIX 上写")
    def test_completion_block_stays_english(self):
        # 方案 §8-13：中文下 completion --install 写进 shell 配置文件的块与英文逐字节相同
        zshrc = os.path.join(self.home, ".zshrc")
        blocks = {}
        for lang in ("en", "zh"):
            if os.path.exists(zshrc):
                os.remove(zshrc)
            self.ok("completion", "--install", env={"SHELL": "/bin/zsh", "MULTI_CLAUDE_LANG": lang})
            with open(zshrc, "rb") as handle:
                blocks[lang] = handle.read()
        self.assertTrue(blocks["en"])
        self.assertEqual(blocks["zh"], blocks["en"])

    def test_plural_english_unchanged(self):
        # 英文的单复数在真实输出里由 test_renewal 等原有逐字断言守住
        i18n.set_lang("en")
        self.addCleanup(i18n.reset)
        self.assertEqual(i18n._n("ends on {} ({} day left)", "ends on {} ({} days left)", 1).format("d", 1),
                         "ends on d (1 day left)")
        self.assertEqual(i18n._n("  no replies in the last {} day", "  no replies in the last {} days", 7).format(7),
                         "  no replies in the last 7 days")


if __name__ == "__main__":
    unittest.main()
