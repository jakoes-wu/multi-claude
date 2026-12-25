# 换过目录的会话，续聊命令指向旧副本

> 2026-12-24 注记：已落地，随 v0.25.0 发布（PR #81 合入 main `8a4adf0`）。`src/multi_claude/sessions.py:60`（`in_project`）、`:294`（`copy_states`）、`:346`（`_resume_directory`）、`:361`（`_find_project_cwd`）；`src/multi_claude/cli.py:2915`（`_session_note`）、`:3173`（`_recorded_directory`）。本机 macOS 全量 813 个用例无失败、23 个按环境跳过；新用例放到基线源码上，10 个里 9 个失败，剩下的 R5 验证“保持原行为”，基线上也应通过。Linux 由 CI 跑全量。Windows 的 CI 只跑 `test_windows` 与 `test_launchgate`，不含本次用例，Windows 上的 `NOTE` 列与目录选择未实测。基线：main `d984b26`（v0.24.0），下文行号都以它为准。

## 1. 背景

会话在 A 目录开、后来改到 B 目录续聊时，Claude Code 把会话记录复制到 B 的项目目录接着写，A 的项目目录里留下一份旧副本。`multi-claude sessions` 对两份记录都显示目录 A，`--cmd` 给出的都是 `cd A && … --resume <会话ID>`。照它执行打开的是旧副本。

实例：一个会话于 2026-12-24 17:13（PST）被这样打开，旧副本里又续写了几轮。

## 2. 目标 / 非目标

目标：

1. 续聊命令进入的目录，对应记录实际所在的项目目录。
2. 会话的第一个 `cwd` 只作“启动目录”展示。
3. 同一账号里同一会话 ID 有多份记录时，标出哪份最新、哪份是旧副本。

非目标：

- 不合并、不隐藏、不删除旧副本，不改写任何会话记录。
- 不比较不同账号之间的副本（`handoff` 复制的，各账号独立续聊）。
- 不改 `handoff`：它按当前目录找项目目录（`src/multi_claude/sessions.py:73`），不受本问题影响。

## 3. 假设与约束

- 目录名编码沿用 `encode`（`sessions.py:56`）：非字母数字字符换成 `-`，超过 200 字符时截断并接哈希。编码有损，但两个目录编码相同就对应同一个项目目录，`cd` 到哪个都能找到这份记录。
- Claude Code 按当前目录找会话，依据是上面的实例和 README 已有说明（`README.md:452`），没有读它的源码核实。
- 只用标准库，兼容 Python 3.8。

## 4. 根因分析

- **现象**：B 里那份记录的目录显示成 A。
- **触发条件**：记录的第一个 `cwd` 编码后不等于它所在的项目目录名。
- **失效路径**：`_scan_head` 只认第一个 `cwd`（`sessions.py:342-345`）→ `read_session` 直接拿它当目录（`sessions.py:292`）→ `_resume_command` 拼进 `cd`（`src/multi_claude/cli.py:3175-3186`）。同一函数里“编码后等于项目目录名”的核对（`sessions.py:293-299`）只在头部没读到 `cwd` 时才执行。
- **原设计为什么这样写**：`docs/feature/feature-session-list.md:24` 当时统计 114 个会话，第一个 `cwd` 全部与项目目录相符，于是把“启动目录”和“续聊目录”当成了一回事。换目录时复制记录的情况不在那批样本里。

只读统计本机 227 份记录（只取 `cwd` 与文件大小）：

| 情况 | 份数 |
| ---- | ---- |
| 第一个 `cwd` 与项目目录相符 | 224 |
| 不相符，正确目录在开头 1 MB 或末尾 64 KB 内 | 0 |
| 不相符，正确目录只在文件中间 | 3 |

所以只看文件尾部也不够：会话之后可能又换到别的目录，只看头尾修不好这 3 份。上面实例里较新的那份已手工改过第一个 `cwd`，计入“相符”。

## 5. 复现步骤

用测试沙箱（临时家目录）造两份同 ID 的记录，已在基线上复现：

1. `projects/-w-a/<ID>.jsonl`：一条 `cwd` 为 `/w/a` 的提问。
2. `projects/-w-b/<ID>.jsonl`：同样的开头，隔 1 MB 填充后是 `cwd` 为 `/w/b` 的提问，再隔 64 KB 填充后以 `/w/b/sub` 结尾。
3. 运行 `multi-claude sessions --cmd`：两行都是 `cd /w/a && claude-a --resume <ID>`。期望第二份是 `cd /w/b && …`。

## 6. 影响版本

v0.10.0（`sessions` 首次发布）至 v0.24.0，各平台都有，与配置无关。

## 7. 涉及模块

| 文件 | 行号锚点（基线） | 类型 | 改动点 |
| ---- | ---- | ---- | ---- |
| `src/multi_claude/sessions.py` | `:56` 之后 | 新增 | `_in_project(cwd, project)` |
| `src/multi_claude/sessions.py` | `:217-231` | 修改 | `SessionInfo` 改 `directory` 的说明，末尾加带默认值的 `start_directory`、`size` |
| `src/multi_claude/sessions.py` | `:268` 之后 | 新增 | `copy_states(found)` |
| `src/multi_claude/sessions.py` | `:277-306` | 修改 | `read_session` 按项目目录定续聊目录 |
| `src/multi_claude/sessions.py` | `:355` 之后 | 新增 | `_find_project_cwd(handle, project)` |
| `src/multi_claude/cli.py` | `:2835-2843` | 修改 | 过滤前算副本状态；`--grep` 也匹配启动目录 |
| `src/multi_claude/cli.py` | `:2852-2859` | 修改 | JSON 加三个字段 |
| `src/multi_claude/cli.py` | `:2864-2894` | 修改 | 按需加 `NOTE` 列 |
| `src/multi_claude/cli.py` | `:3175-3179` | 修改 | 只改说明文字 |
| `src/multi_claude/cli.py` | `:3147-3160` | 修改 / 新增 | `_artifact_resume` 按项目目录定目录；其前新增 `_recorded_directory` |
| `tests/test_artifacts.py` | `:407` 之前 | 新增 | R11 |
| `docs/feature/feature-artifact-list.md` | `:164` 之前 | 新增 | 修订注记 |
| `tests/test_sessions.py` | `:152`、`:268` 类内 | 修改 / 新增 | JSON 结构用例加字段；新增 §10 用例 |
| `README.md` | `:447-452` | 修改 | 字段、`NOTE` 列、读取范围、目录说明 |
| `README.zh-CN.md` | `:438-443` | 修改 | 同上 |
| `SECURITY.md` | `:63-68` | 修改 | 读取范围，打印内容加目录 |
| `CHANGELOG.md` | `:7` | 新增 | `Unreleased` 下记 Fixed / Added |
| `docs/feature/feature-session-list.md` | 文首 | 新增 | 注记：`directory` 的取法以本文为准 |

## 8. 方案

### 8.1 实现要点

**续聊目录**（`read_session`，替换 `:292-299`），依次取第一个满足的：

1. 头部第一个 `cwd` 属于本项目目录：用它。绝大多数会话走这条，读取量不变。
2. 尾部窗口里最后一个属于本项目目录的 `cwd`。
3. 从头逐行通读，找到第一个属于本项目目录的 `cwd` 就停。
4. 都没有，或通读途中读取出错：退回头部第一个 `cwd`，与现在相同。此时没有证据说明它错，不把原本能用的命令改成“目录未知”。

第一个 `cwd` 因含控制字符等被拒绝时，仍直接记为未知（`feature-session-list.md:114` 的既有约定）。候选值都要过 `_usable_cwd`（`sessions.py:424`）。

`_in_project`：`encode(cwd) == project`；编码超过 200 字符时，改为判断 `project` 是否以“前 200 字符加 `-`”开头，与 `project_dir`（`sessions.py:85-88`）一致。

`_find_project_cwd`：先用正则在原始字节里取 `"cwd"` 的值，编码对得上才解析整行，确认它是顶层字段。不逐行解析 JSON，因为大文件会慢很多。本机实测同样的扫法读 125 MB 约 0.2 秒；只有不相符的记录才会走到，本机合计 3 份。

**副本状态**（`copy_states`）：在一个账号的全部会话里按会话 ID 分组，只有一份的不标。多份时，`updated` 最大的标 `newest`（并列都标），其余标 `old`。在 `--grep` 和 `--limit` 之前计算，否则另一份被滤掉后就看不出有副本。

**为什么还要显示大小**：误开旧副本并续写后，旧副本的更新时间会变成最新。上面的实例在 17:14 到 17:20 之间就是这样，只看时间会标反。大小不参与判断，只显示出来供用户辨认（该例约 82.7 MB 对 6.6 MB）。

**文本输出**：本次要打印的行里有需要说明的才加 `NOTE` 列，否则输出与现在逐字节相同。不带 `--cmd` 时放在 `SESSION ID` 之后，带 `--cmd` 时放在 `CMD` 之前。内容按下面拼，多项用 `; ` 隔开：

- 有多份：`newest copy, 82.7 MB` 或 `old copy, 6.6 MB`（1 MB = 10^6 字节，保留一位小数）。
- 仅带 `--cmd`、且启动目录与续聊目录不同：`started in ~/x`。

说明不接在命令后面，否则整行复制去执行会出错。列名和取值按仓库约定保持英文，不进翻译表。

```text
TITLE      ACCOUNT  CREATED           UPDATED           NOTE
New title  a        2026-12-17 22:56  2026-12-24 17:25  newest copy, 82.7 MB; started in ~/a
  cd ~/b && claude-a --resume <ID>
Old title  a       2026-12-17 22:56  2026-12-24 17:14  old copy, 6.6 MB
  cd ~/a && claude-a --resume <ID>
```

### 8.2 接口变更

| 接口 | 变更 | 兼容性 |
| ---- | ---- | ---- |
| `sessions --json` 的 `directory`、`resume` | 修改：由启动目录改为续聊目录 | 只有原先给错的记录会变 |
| `sessions --json` 的 `start_directory` | 新增：第一个 `cwd`，取不到为 null | 新增字段，`schema_version` 仍为 1 |
| `sessions --json` 的 `copy` | 新增：`newest`、`old` 或 null | 同上 |
| `sessions --json` 的 `size` | 新增：文件字节数 | 同上 |
| `artifacts` 的 `--cmd` 与 `--json` 的 `resume` | 修改：进入会话记录对应的目录 | 只有原先对不上的会变 |
| `sessions` 文本 | 有副本或目录不同时多一列 `NOTE` | 没有这类会话时不变 |
| `--grep` | 目录同时匹配续聊目录和启动目录 | 原来能搜到的仍能搜到 |

本仓库没有 `docs/reference/`，不涉及 reference 回补。

**`artifacts` 的续聊命令**（`_artifact_resume`）：发布时的 `cwd` 缺失、不可信，或不属于该项目目录时（在子目录里发布，或会话换过目录），从主会话记录取相符的目录；取不到或主会话文件不在时，仍用发布时的 `cwd`。同一会话的查找结果在一次运行内缓存，免得发布过很多次的大会话反复通读。`--json` 的 `directory` 仍是发布时的目录，只有 `resume` 变。

## 9. 备选方案与影响分析

### 9.1 备选方案

- **只看头部和尾部**：本机 3 份实例都修不好（§4），否决。
- **从项目目录名反推路径**：编码有损，`my_app` 与 `my-app` 编码相同，还要遍历磁盘且目录可能已删，否决。
- **用大小判断哪份最新**：如果用户有意在较小的那份里继续，会一直标错，否决；只作参考显示。
- **旧副本不给命令或直接隐藏**：用户可能就是要看旧副本，否决。

### 9.2 影响分析

1. **`SessionInfo` 的其它使用方**：全仓只有 `sessions.py:305` 和 `cli.py:3154`（`artifacts` 按位置传参）两处构造。新字段在末尾且有默认值，后者不用改。对应 R9。
2. **耗时与内存**：相符的记录读取量不变。不相符的每次运行都要扫描，最坏通读全文；逐行读，内存峰值是最长的一行。对应 R8。
3. **正在写入的会话**：只读打开，末尾半行解析失败就跳过，与现有行为一致。对应 R4。
4. **编码规则对不上的路径**（如含表情字符，Claude 的编码细节未核实）：走第 4 步，结果与现在相同，只多一次扫描。对应 R5。
5. **隐私说明**：读取范围从“开头和结尾”变为“必要时通读找目录”，文档同步改。启动目录原本就会随 `--cmd` 和 `--json` 输出。
6. **排版**：`NOTE` 让表更宽，更容易从单行切到两行，切换规则不变（`cli.py:2883-2887`）。对应 R6。

## 10. 回归测试

全部在 `tests/helpers.py` 的临时家目录里造数据，不碰 `~/.cc`。

| 编号 | 用例 | 期望 |
| ---- | ---- | ---- |
| R1 | §5 的两份记录，正确目录只在文件中间 | 各自 `cd` 到 `/w/a`、`/w/b`；第二份 `start_directory` 为 `/w/a`；基线上失败 |
| R2 | 正确目录在尾部窗口 | 取尾部那个 |
| R3 | 两份更新时间不同；相同；分属两个账号 | `newest` 加 `old`；都是 `newest`；都为 null |
| R4 | 中间有坏行、嵌套在内层的 `cwd`、末尾半行 | 都不采用，不报错 |
| R5 | 全文没有相符的 `cwd` | 退回第一个 `cwd`，命令与现在相同 |
| R5b | 通读途中读取出错 | 会话仍列出，用第一个 `cwd` |
| R6 | 有副本时的宽、窄两种排版，带与不带 `--cmd` | `NOTE` 位置与内容如 §8.1；命令行后面没有附加文字 |
| R7 | `--grep` 只命中一份、`--limit 1` | 副本标记不丢；按启动目录也能搜到 |
| R8 | 第一个 `cwd` 相符（打桩让通读函数一调用就报错） | 正常返回，证明没有通读 |
| R9 | 现有全部用例。改两处期望：`test_t16_json_structure` 加三个字段；`test_t5b` 中首个带 `cwd` 的行超过 1 MB、尾部没有相符目录时，由“目录未知”变为找到正确目录 | 通过 |
| R11 | `artifacts`：在子目录里发布；发布那一行没有可信目录；记录里没有相符目录；主会话文件不在 | 前两种进入项目目录；后两种仍用发布时的目录；`directory` 不变 |
| R10 | 超过 200 字符的路径，项目目录名带哈希后缀 | 相符的不通读，换过目录的取到正确目录 |

命令：`python3 -m unittest discover -s tests -t tests`。整套较慢，按测试文件分组并行跑，每个文件都要跑到。

实例核对（只读）：对 §1 的会话运行 `multi-claude sessions --grep <ID> --cmd`，新的那份进入 B 目录并标 `newest copy`，留在 A 的标 `old copy`。2026-12-24 已核对，旧副本前后 md5 一致。

## 11. 日志 / 观测点

命令只读、一次性运行，不加日志。用 `--json` 的 `directory`、`start_directory`、`project`、`copy`、`file` 判断结果：`directory` 编码后应等于 `project`；不等说明走了第 4 步退回。
