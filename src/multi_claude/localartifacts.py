"""读取用户自己维护的本地产物清单，让 `artifacts` 把本机页面和已发布的 artifact 列在一起（方案 feature-local-artifacts）。

清单是普通 JSON 文件，只读下面这些键，其余一律忽略（用户的清单还被别的脚本使用，可以带任意别的键）：

    {"base": "..", "items": [{"title": …, "entry": …, "date": "YYYY-MM-DD", "desc": …, "tags": […],
                              "project": …, "task": …}]}

entry 是绝对路径或 ~ 开头时直接用；否则相对 base 拼接。base 缺省为清单文件所在目录，base 本身是
相对路径时也相对清单文件所在目录。只读、不联网、不跟随清单里的任何链接。
"""

import json
import os
from datetime import datetime
from typing import List, NamedTuple, Optional, Tuple

# 清单大小上限：正常的清单几十 KB；防止误登记一个大文件后每次 artifacts 都把它整个读进内存
MAX_INDEX_BYTES = 16 * 1024 * 1024


class LocalArtifact(NamedTuple):
    title: str
    description: str
    path: str  # 解析后的绝对路径
    date: Optional[datetime]  # 本地时区当天 00:00；清单里没有或不合法时为 None
    tags: List[str]
    project: str
    task: str
    index: str  # 登记时的清单路径原文（可带 ~），用来在警告和 JSON 里指出来源


class IndexResult(NamedTuple):
    items: List[LocalArtifact]
    skipped: int  # 缺 title 或 entry、类型不对而跳过的条目数
    error: Optional[str]  # 整份清单读不了时的原因；None 表示读到了


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _date(value: object) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        # 只有日期没有时刻：按本地当天 00:00，排序时排在同一天发布的 artifact 之后
        return datetime.strptime(value, "%Y-%m-%d").astimezone()
    except (ValueError, OverflowError, OSError):
        return None


def _resolve(entry: str, base_dir: str) -> str:
    if entry.startswith("~"):
        return os.path.normpath(os.path.expanduser(entry))
    return os.path.normpath(os.path.join(base_dir, entry))


def read_index(registered: str) -> IndexResult:
    """读一份登记过的清单。任何问题都不抛异常：读不了返回 error，单条不合格计入 skipped。"""
    path = os.path.expanduser(registered)
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_INDEX_BYTES + 1)
    except OSError as exc:
        return IndexResult([], 0, exc.strerror or str(exc))
    if len(raw) > MAX_INDEX_BYTES:
        return IndexResult([], 0, "larger than {} MB".format(MAX_INDEX_BYTES // (1024 * 1024)))  # i18n: keep
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return IndexResult([], 0, "not valid JSON")  # i18n: keep
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        return IndexResult([], 0, "no 'items' list")  # i18n: keep
    index_dir = os.path.dirname(os.path.abspath(path))
    base = data.get("base")
    if base is None:
        base_dir = index_dir
    elif isinstance(base, str) and base:
        base_dir = _resolve(base, index_dir)
    else:
        return IndexResult([], 0, "'base' must be a non-empty string")  # i18n: keep
    items: List[LocalArtifact] = []
    skipped = 0
    for item in data["items"]:
        if not isinstance(item, dict):
            skipped += 1
            continue
        title, entry = item.get("title"), item.get("entry")
        if not isinstance(title, str) or not title.strip() or not isinstance(entry, str) or not entry.strip():
            skipped += 1
            continue
        tags = item.get("tags")
        items.append(LocalArtifact(
            title=title, description=_text(item.get("desc")), path=_resolve(entry, base_dir),
            date=_date(item.get("date")),
            tags=[tag for tag in tags if isinstance(tag, str)] if isinstance(tags, list) else [],
            project=_text(item.get("project")), task=_text(item.get("task")), index=registered))
    return IndexResult(items, skipped, None)


def collect(registered: List[str]) -> Tuple[List[LocalArtifact], List[Tuple[str, IndexResult]]]:
    """按登记顺序读全部清单，返回 (全部条目, 每份清单的读取结果)；调用方据后者打警告。"""
    found: List[LocalArtifact] = []
    results = []
    for index in registered:
        result = read_index(index)
        found.extend(result.items)
        results.append((index, result))
    return found, results
