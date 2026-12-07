# artifacts 扫描缓存：只读会话记录的新增部分

> 2026-12-07 注记：方案评审第 2 轮收敛（0 高 0 中）；已编码，单测与本机实测通过，代码评审中。

## 1. 背景

`multi-claude artifacts` 每次都把所有账号的会话记录从头读一遍。本机实测（v0.20.0，2026-12-07）：

- `multi-claude artifacts` 与 `multi-claude artifacts --limit 10` 都约 11 秒，加 `--no-local` 也一样；
- 性能分析：`artifacts.collect`（`src/multi_claude/artifacts.py:367`）11.66 秒中，`scan_file`（`:138`）占 11.60 秒，共扫 1164 个文件；其中逐行判断候选标记（`:160` 的 `any(...)`）约 4.2 秒，逐行迭代本身约 5.3 秒，前缀哈希约 1.1 秒，JSON 解析约 0.6 秒；打开 1168 个文件共 0.06 秒；
- 会话文件共约 5.3 GB；只做“整块读入 + 查找两个标记”不解析，也要约 6.7 秒。

`--limit` 在汇总、排序后才截取（`cli.py` `cmd_artifacts`），不能提前停：排序要所有发布记录的时间，归属判定要看到同一记录在所有账号里的副本（`collect` 文档字符串 `:370`）。

会话文件的写法：Claude Code 写入方式没有官方文档，本方案不依赖“只追加”成立，而是每次核对文件开头和上次读到处的末尾（§5.1 第 5 步），核不上就整份重读。handoff 覆盖目标文件用“临时文件 + `os.replace`”（`sessions.py:193`），会换 inode。

## 2. 目标 / 非目标

目标：

1. 第二次起运行 `multi-claude artifacts`（含 `--limit`、`--grep`、指定账号、`--json`），没变的文件不读内容，有新增的只读新增部分。本机预期 1 秒以内。
2. 输出与不用缓存时一致（列表、归属、首末发布时间、发布次数、跳过的文件数）；例外见 §7.4。
3. 缓存坏了、版本不对、写不进去，都退回整份重读，命令照常成功。

非目标：

- 不改首次运行的速度（仍约 11 秒）；不做 `--limit` 提前停。
- 不加新的命令行参数；不改 `sessions`、`usage` 等其它读会话记录的命令。

## 3. 假设与约束

- 缓存放工具状态目录 `platform.state_dir()`（`platform.py:77`），与 `handoffs.jsonl` 同处（`usage.py:151` 的快照也放这里）；内含会话里的标题、说明、路径，权限 0600。
- 只用标准库，支持 Python 3.8。
- Windows 上 `os.stat` 的 `st_ino` / `st_dev` 是文件索引号和卷序列号（Python 文档 `os.stat_result`：Windows 上 3.5 起填充）；某些文件系统可能给 0，未实测。`st_ino == 0` 时不比较 inode，只靠第 5 步的内容核对（仓库先例 `refresh.py:257` 也用 `(st_dev, st_ino, st_mtime_ns)`）。

## 4. 涉及模块

| 区域 | 行号锚点（main `0370ca8`） | 改动类型 | 改动点 |
| ---- | ---- | ---- | ---- |
| `artifacts.py` 模块说明 | `:6` | 修改 | “只读会话记录”补一句：扫描结果缓存在状态目录 |
| `artifacts.py` 常量 | `:24-28` 邻近 | 新增 | `SCAN_CACHE`、`SCAN_CACHE_VERSION = 1`、`_EDGE_CHECK = 4096` |
| `artifacts.py` `scan_file` | `:138-167` | 修改 | 新参数 `start`、`uses`；返回值改为 `ScanResult`（见 5.1） |
| `artifacts.py` 新代码 | `scan_file` 之后 | 新增 | `ScanResult`、`_ScanCache`（读、判有效、增量起点、写回）、`Publish` 与 JSON 互转、`_range_digest(path, start, end)` |
| `artifacts.py` `collect` | `:367-388` | 修改 | 扫描前载入缓存，逐文件按 5.1 走，扫完原子写缓存；签名与返回值不变 |
| `cli.py` `cmd_artifacts` 文档字符串 | `:2738` | 修改 | “不保存”改为“扫描结果缓存在状态目录” |
| `tests/test_artifacts.py` | 文件末尾 | 新增 | `ScanCacheTest`（§8 用例 1–15） |
| `README.md` | `:453` | 修改 | “Listing is read-only … saves or sends nothing” 改为说明缓存文件 |
| `README.zh-CN.md` | `:444` | 修改 | 同上中文 |
| `SECURITY.md` | `:69-72` | 修改 | “Nothing is saved” 改为说明缓存文件位置、0600、内容来自会话，写法参照 `:73-76` |
| `CHANGELOG.md` | `[Unreleased]` | 新增 | Changed：第二次起只读新增部分，缓存文件位置 |

## 5. 方案

### 5.1 实现要点

**`scan_file(path, project, relpath, expected_prefix=None, start=0, uses=None)`** 返回 `ScanResult`：

- `complete`：以 `\n` 结尾的行里找到的发布；
- `partial`：最后一行没有 `\n` 时从它找到的发布（0 或 1 条）；
- `end`：最后一个以 `\n` 结尾的行之后的偏移（没有完整行时等于 `start`）；
- `uses`：扫描结束时的 `uses` 全集（含已配对的，不剔除——`_parse_line` 从不删除，`:188`；同一 tool_use 的结果行重复出现时仍会再生成发布）。每项只存 `{"description": _text(input.get("description"))}`（统一成字符串，免得类型校验让整个缓存反复作废），`_publish` 只读这一项（`:209`）；
- `prefix_ok`：同现在。

从 `start` 起读，`offset` 从 `start` 起算；`uses` 为 None 时用空字典。`start > 0` 时调用方必须传 `expected_prefix=None`（前缀另算，见第 5 步）。整份扫描（`start=0`）的结果为 `complete + partial`，与现在相同。

**缓存文件** `<state_dir>/artifacts-cache.json`：

```json
{"v": 1, "tool": "0.20.0",
 "files": {"<session_files 给出的完整路径>": {
   "dev": 1, "ino": 2, "size": 3, "mtime_ns": 4, "scanned_ns": 5,
   "end": 3,
   "head": "<[0, min(4096,end)) 的 SHA-256>",
   "tail": "<[max(0,end-4096), end) 的 SHA-256>",
   "uses": {"<tool_use id>": {"description": "..."}},
   "publishes": [{...complete 中各 Publish，timestamp 存 isoformat 或 null...}],
   "prefix": [N, "<期望 sha>", true]
 }}}
```

- `size`、`mtime_ns`、`dev`、`ino` 取打开后、读内容前对同一句柄的 `os.fstat`：读的过程中追加的字节在下次会因大小不同而被读到；与句柄同源，没有 stat 与 open 之间文件被替换的时间窗。
- `publishes` 只存 `complete`；`partial` 只进本次结果，下次从 `end` 重读那一行。
- `prefix`：本次使用的交接前缀 `(字节数, 期望哈希)` 与比对结果；无交接记录为 `null`。
- `scanned_ns`：取 fstat 那一刻的 `time.time_ns()`。修改时间离它不到 2 秒的文件，第 4 步不认“没变”，改走第 5 步核内容——修改时间按文件系统时钟刻度记（Linux 上按内核时钟刻度、FAT 为 2 秒），同一刻度内的等长改写单看修改时间看不出来（编码时发现，参照 git 的 racy 判定）。
- `v` 或 `tool`（`multi_claude.__version__`）对不上，整个缓存作废；单个文件的条目字段类型不对，只作废这一条（该文件整份重读）。**约束：改 `scan_file`、`_parse_line`、`_publish` 的行为时必须把 `SCAN_CACHE_VERSION` 加 1**（写进常量旁注释），开发期不改工具版本号也能让旧缓存作废。

**每个文件的处理**（`collect` 循环 `:381-388` 内）：

1. 打开文件并 `os.fstat`（读不了照旧 `skipped += 1`、不列出、不写缓存——所以第 4 步也要打开，保证跳过计数与整份扫描一致；打开全部文件实测约 0.06 秒）。
2. 缓存无此路径，或 `dev` 不同，或两边 `ino` 都非 0 且不同，或 `size < end` → 整份扫描。
3. 本次交接前缀与缓存 `prefix` 的前两项不同 → 整份扫描。
4. `size == 缓存 size == end`、`mtime_ns` 相同，且 `mtime_ns < scanned_ns - 2 秒` → 用缓存的 `publishes`、`prefix` 结果，不读内容。
5. 否则核对：读 `[0, min(4096,end))` 与 `[max(0,end-4096), end)`，任一哈希与缓存不同 → 整份扫描。都相同 → 从 `end` 增量扫描（`expected_prefix=None`，`uses` 取缓存）；本次结果为 缓存 `publishes` + 新 `complete` + 新 `partial`。若有交接前缀且 `N ≤ end`，重算 `[0, N)` 的哈希刷新 `prefix` 结果（开头被等长改写时归属随之变为判不出，与整份扫描一致）；`N > end` 时整份扫描。

整份扫描时 `expected_prefix` 照旧传入。每次扫描（整份或增量）后都按本次 `end` 重算 `head`、`tail`，用同一个文件句柄 seek 回去读（只有 8 KB）；扫描与重算之间若被原地改写，见 §7.4 的例外。

**写回**：扫完所有来源后，只保留本次见到且读成功的路径，用 `fsutil.atomic_write(path, json, mode=0o600)` 写入。写失败（`OSError`）静默忽略。两个 `artifacts` 同时运行时后写的覆盖先写的，两份都有效。

**`Publish` 互转**：`timestamp` 用 `isoformat()` 存、`datetime.fromisoformat` 读回（`history._parse_time` 返回带时区的 UTC，`history.py:56-66`，3.8 上往返等值）；其余字段原样，类型不对则整个缓存作废。

### 5.2 接口变更

- 新增本机文件 `<state_dir>/artifacts-cache.json`（macOS / Linux 为 `~/.config/multi-claude/artifacts-cache.json`，Windows 为 `%APPDATA%\multi-claude\artifacts-cache.json`），格式见 5.1，内部使用、不承诺兼容；删掉后下次自动重建。
- 命令行参数、输出格式、退出码不变。
- README、SECURITY.md 的“列出时不保存”改为说明这个缓存文件。

无 `docs/reference/*` 改动。

## 6. 备选方案与决策

- **`--limit` 提前停**（按文件修改时间从新到旧读，凑够 N 条且其余文件更旧就停）：只对 `--limit` 有效；同一页面多次发布时首次发布时间、发布次数可能只算到一部分，底部总数也给不出。用户 2026-12-07 选了缓存方案。
- **只改读法**（整块读、按块查标记）：实测下限约 6.7 秒，提速有限，不做。

## 7. 影响分析

1. **结果一致性**：缓存只保存 `scan_file` 的输出；`_owner_dir`、`_gate`、`_group` 每次用全部数据重算，交接记录每次重新读（`collect` `:372`）。
2. **偏移**：`Publish.offset` 是追链依据（`:51`）。增量扫描从 `end` 起算，与整份扫描的偏移相同；没写完的末行不进缓存，下次从它的起点重读。
3. **前缀与归属**：交接记录变了整份扫描；文件有变化时重算前缀哈希。`README.md:450` 与测试 r8、r11b（`tests/test_artifacts.py:224-246`）的“副本开头被改写 → 判不出”在有缓存时同样成立。
4. **判断失效的情形（例外）**：
   - 扫描完到重算 `head`/`tail` 之间（毫秒级）文件被原地改写：缓存的哈希对应新内容、发布对应旧内容，下次可能误判没变。Claude Code 不原地改写会话记录，不处理；删缓存即可恢复。
   - 同一 inode 上原地改写中间部分（不碰开头 4 KB 和上次末尾 4 KB）、长度不变或变长——会漏掉。长度变化的改写会让末尾错位、被第 5 步发现；等长改写中间且不改开头的写法在 Claude Code 与本仓库都没有见到。删缓存文件即可恢复。
   - 大小与修改时间都不变时第 4 步不读内容：`touch -m` 回拨修改时间配合等长改写才会漏，不处理。
   - inode 复用（ext4 上会很快复用）：要“两次运行之间被替换、大小与修改时间又恰好相同”才会命中第 4 步；handoff 的替换同时写交接记录，第 3 步会整份扫描兜住。
5. **磁盘与隐私**：缓存约每文件 300 字节加发布记录，本机 1164 个文件，预计数百 KB；含标题、说明、路径，与会话记录同等敏感，0600，SECURITY.md 同步说明。
6. **并发**：只读会话文件；缓存原子替换；不拿工具写锁（`artifacts` 原本不拿）。
7. **Windows**：`atomic_write` 已处理共享冲突重试；`st_ino == 0` 时退到内容核对。
8. **首次运行**：多算 1164 × 8 KB 哈希和一次写缓存，约 0.1 秒。
9. **有交接记录的文件每次变化都重算 `[0,N)` 哈希**：N 为交接时复制的字节数，本机实测时一并记录最大 N 与这部分耗时，超出 1 秒目标再优化（如缓存中间状态）。

## 8. 回归测试

单测（`cd tests && python3 -m unittest test_artifacts`），每项都对比“有缓存”与“删掉缓存重跑”的 `collect` 结果完全相同。夹具覆盖：timestamp 为 None、cwd 为 None、`record_id` 走 `url|timestamp` 兜底（`:212`）、中文标题、子代理文件。

1. 第二次运行结果相同；未变的会话文件不读内容（打桩计读取字节数，只统计会话文件，不含 `handoffs.jsonl` 和缓存文件）。
2. 缓存后追加一次完整发布 → 列出。
3. tool_use 在缓存前、结果在缓存后 → 列出。
4. 同一 tool_use 的结果行在缓存前后各出现一次 → 两条都在，与整份扫描相同。
5. 缓存时末行是完整 JSON 但没有换行（含一条发布）→ 本次列出；不再追加时第二次仍列出且只一次；之后补上换行再追加 → 不重复。
6. 文件被 `os.replace` 换成不同内容 → 按新内容。
7. 文件被截短 → 整份扫描。
8. 同一 inode 长度变大、末 4 KB 被改 → 整份扫描。
9. 缓存后用 `r+b` 等长改写开头（r8 场景）→ 归属为判不出，与无缓存相同；另一例改写位置在 4096 之后、N 之内且不碰末尾 4 KB，再追加一行 → 走增量并重算前缀，归属为判不出。
10. 缓存后新增交接记录 → 归属与无缓存相同。
11. 缓存后文件变为读不了（打桩 `open` 抛 `PermissionError`）→ 跳过计数加 1、不列出。
12. 缓存文件损坏、`v` 或 `tool` 不同 → 忽略并重写。
13. 写缓存失败（打桩 `atomic_write` 抛 `OSError`，各平台通用，不靠目录权限）→ 命令成功、输出正确。
14. 已删除的会话文件从缓存中去掉。
15. 缓存文件权限 0600（非 Windows 才测）。

全量：`cd tests && python3 -m unittest` 全过；`pyflakes src tests` 无告警。

本机实测：用工作树代码，`artifacts --limit 0 --json` 跑两次、删缓存再跑一次，三份输出一致；记录第一、第二次耗时（目标第二次 1 秒内）。

## 9. 日志 / 观测点

- 不新增输出：缓存命中与否对用户不可见，失败也静默。
- 观测：缓存文件是否生成、大小与权限；第二次运行耗时；有无缓存的 `--json` 输出对比。

## 评审记录

- 第 1 轮（plan-reviewer）：0 高 4 中 7 低。修订：D1 末行没写完的发布只进本次结果、第 4 步要求 `size == end`、stat 取打开前；D2 不再依赖“只追加”前提，第 5 步加开头 4 KB 核对并重算前缀哈希；D3 `uses` 存全集、只存 description；D4 补 SECURITY.md 与两处文档字符串；D5 第 4 步也打开文件，跳过计数一致；D6 `st_ino == 0` 处理；D7 inode 复用写入 §7.4；D8 `scan_file` 参数与返回值列清；D9 文件数统一为 1164；D10 缓存版本号约束；D11 测试夹具与打桩方式。
- 编码时补充：第 4 步加修改时间离扫描太近不认“没变”（`scanned_ns`）；条目坏只作废该条。
- 第 2 轮（同一 plan-reviewer）：0 高 0 中 6 低，收敛。顺手修订：D12 每次扫描后按新 end 重算 head/tail；D13 时间窗写入 §7.4；D14 description 统一成字符串；D15 交接前缀重算耗时列入 §7.9 本机实测；D16 用例 9 补中段改写；D17 改为打开后 fstat。
