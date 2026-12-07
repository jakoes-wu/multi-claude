# multi-claude：`artifacts` 同时列出本地登记的交互页

> 2026-12-07 注记：代码已落地（未提交），单测 `tests/test_artifacts.py` `LocalIndexTest` 12 项覆盖 §8-1～8；§8-9 实机待做。基线：main `ce8b7c3`（v0.19.0）。

## 1. 背景

用户 2026-12-07 发现：用 `multi-claude artifacts` 查不到刚生成的本地交互页（`~/claude-work/catkin_ws/dlzy-6017/pullfix/6019-replays.html`）。原因是 `artifacts` 只认会话记录里 Artifact 工具发布成功、带 claude.ai 链接的记录（`src/multi_claude/artifacts.py:1-6`、`:170-195`），而用户的全局规则要求交互页只做成离线单文件、不发布到外部服务，登记在本地清单 `~/claude-work/_index/artifacts.json`。用户在两个做法中选定：“让 `artifacts` 同时读本地清单，页面仍只留本机”。

已核实的本地清单形态（2026-12-07，49 条）：

| 事实 | 依据 |
| ---- | ---- |
| 顶层键 `_说明`、`collections`、`items` | `json.load` 实读 |
| 每条都有 `id`、`date`（`YYYY-MM-DD`）、`project`、`task`、`collection`、`type`、`title`、`entry`、`desc`、`tags`；41 条有 `extra` | 同上，键计数 |
| `entry` / `extra` 是相对 `~/claude-work` 的路径（清单文件在 `~/claude-work/_index/` 下） | `~/claude-work/_index/build.py:72-74` 按此拼路径 |
| 该清单由 `build.py` 读取生成索引页，未知顶层键不影响它（只读 `items`、`collections`） | `build.py:58-74` |

## 2. 目标 / 非目标

**目标**

1. 配置里登记一个或多个本地清单文件后，`multi-claude artifacts` 在同一张表里列出清单条目：标题、账号列写 `local`、时间取 `date`、URL 列写本地文件路径（不存在时标 `(missing)`），与已发布的 artifact 一起按时间排序。
2. 提供登记 / 撤销 / 查看清单文件的命令，不需要手改配置文件。
3. `--grep` 同样搜清单条目的标题、说明、路径、标签；`--json` 增加独立的 `local` 数组，原 `artifacts` 数组不变。

**非目标**

- 不发布、不联网；不自动扫描磁盘找 html。
- 不定义完整的产物管理格式，只读下文 §5.1 列出的字段；不改用户清单的生成脚本 `build.py`（只在清单顶层加一个 `base` 键，见 §5.1）。
- 指定账号 `artifacts NAME` 时不列本地条目（本地条目不属于任何账号）。

## 3. 假设与约束

- 清单是用户自己的文件，读不了、不是 JSON、结构不对时只警告并跳过该清单，不影响已发布 artifact 的列出与退出码。
- 单条缺 `title` 或 `entry` 的跳过并计数，警告里报条数。
- 配置文件只在登记过清单时多写一个键，没用这项功能的配置内容不变（与 `clash_api` 同一做法，`config.py:198-200`）。

## 4. 涉及模块

| 区域 | 行号锚点（main `ce8b7c3`） | 改动类型 | 改动点 |
| ---- | ---- | ---- | ---- |
| `src/multi_claude/config.py` `Config.__init__` / `copy` / `to_dict` | `:130-147`、`:181-185`、`:187-201` | 修改 | 新增属性 `local_artifact_indexes: List[str]`，只在非空时写出 `"local_artifacts": {"indexes": [...]}` |
| `src/multi_claude/config.py` `parse_config` | `:296-298` 邻近 | 修改 | 解析 `local_artifacts.indexes`（字符串列表，必须是绝对路径或以 `~/` 开头），类型错误抛 `ConfigError` |
| `src/multi_claude/localartifacts.py` | 新文件 | 新增 | 读清单、解析条目、拼路径（§5.1） |
| `src/multi_claude/cli.py` 子命令定义 | `:565-581` | 修改 | `artifacts` 加 `--add-index PATH`、`--remove-index PATH`、`--indexes`、`--no-local` |
| `src/multi_claude/cli.py` 帮助示例 | `:311-316` | 修改 | 加一行 `multi-claude artifacts --add-index ~/notes/artifacts.json` |
| `src/multi_claude/cli.py` `cmd_artifacts` | `:2675-2763` | 修改 | 合并本地条目进文本表与 JSON；新增登记命令分支 |
| `src/multi_claude/completion.py` | `:27` | 修改 | `--add-index` / `--remove-index` 补全为文件 |
| `tests/test_artifacts.py` | 文件末尾 | 新增 | §8 的用例 |
| `README.md`、`README.zh-CN.md` “Finding an artifact” 节 | `README.md:432-454` 及中文同节 | 修改 | 说明本地清单与格式 |
| `CHANGELOG.md` | 顶部 | 修改 | Unreleased 条目 |

## 5. 方案

### 5.1 实现要点

清单格式（只读这些键，其余忽略）：

```json
{
  "base": "..",
  "items": [
    {"title": "…", "entry": "catkin_ws/…/x.html", "date": "2026-12-07",
     "desc": "…", "tags": ["dlzy"], "project": "catkin_ws", "task": "…"}
  ]
}
```

- `entry` 是绝对路径（或 `~` 开头）时直接用；否则相对 `base` 拼接。`base` 缺省为清单文件所在目录；`base` 本身是相对路径时相对清单文件所在目录。用户的清单加 `"base": ".."` 即对上 `~/claude-work`。
- `date` 解析为当天本地 00:00，不合法时为空（排在最后，与无时间的已发布记录同规则 `artifacts.py:450-452`）。
- 文本表一行：`TITLE` 用 `title`，`ACCOUNT` 写 `local`，`UPDATED` 写日期，`URL` 列写路径（主目录换成 `~`，不加 shell 引号），文件不存在时后缀 `(missing)`；`--path` 对本地条目不再重复打印路径，`--cmd` 对本地条目不打印。
- 合并后统一排序、统一套 `--limit`，“showing N of M”的 M 含本地条目。
- `--grep` 匹配 `title`、`desc`、路径、`tags`、`project`、`task`。
- `--no-local` 本次不读清单。
- 登记命令：`--add-index PATH` 把路径加进配置并立即试读一次、报告条目数。绝对路径或 `~/` 开头的原样保存（`~user/` 形式拒绝，退出码 2），相对路径换成绝对路径保存。文件不存在、读不了或不是清单格式（同 §3 整份坏的情形）时拒绝，退出码 1。已登记过的（按 `realpath` 比较，`~` 与绝对路径、软链算同一份）不写配置，只报条目数、退出码 0，且在加写锁之前只读判断（用户 2026-12-07 定：每次出完交互页自动运行一次，故必须可重复运行）；锁内再判一次防并发。`--remove-index PATH` 移除，未登记时在加锁前只读提示、退出码 0；`--indexes` 列出已登记的清单、各自条目数与读取错误。三者互斥（argparse 互斥组），与查询参数同用时退出码 2。写配置走写锁与 `dispatch` 的收敛写入（同 `clash-api`）。
- `apply -f FILE`：文件里的 `local_artifacts` 忽略并警告，保留本机当前登记（同 `clash_api`，`cli.py` `_load_apply_file`）。
- 补全：`--add-index`、`--remove-index` 的值按文件补全（`completion.py` `PATH_OPTIONS`）。

### 5.2 接口变更

- 新增：`artifacts --add-index PATH`、`--remove-index PATH`、`--indexes`、`--no-local`；配置键 `local_artifacts.indexes`。
- JSON 输出：顶层新增 `local` 数组（每项 `title`、`description`、`path`、`path_exists`、`date`、`tags`、`project`、`task`、`index`），`total` 含义不变（只计已发布），新增 `local_total`。`schema_version` 不变：只加键。`--limit` 对已发布与本地页面合并计数，所以给了 `--limit` 时 `artifacts` 数组可能少于 N 条；`total` 仍是已发布总数，旧消费者用 `total > len(artifacts)` 照样能看出被截断（README 已写明）。
- 文本输出：多出 `ACCOUNT` 为 `local` 的行；未登记清单时输出与现在逐字相同。

- 自动运行（用户机器上的配套改动，不在本仓库）：`~/claude-work/_index/build.py` 重建索引后调用一次 `multi-claude artifacts --add-index <清单>`；找不到 multi-claude 或命令失败只打印提示，不影响索引页生成。

## 6. 备选方案与决策

- 环境变量指定清单：要改 shell 启动文件、不好发现，否决。
- 自动扫描目录里的 html：没有标题、说明，结果杂，否决。

## 7. 影响分析

- 未登记清单：读配置多一次键查找，其余路径不变；输出逐字不变（§8-1 验证）。
- 已登记：每次 `artifacts` 多读一个几十 KB 的 JSON，相对扫描会话记录（秒级）可忽略。
- 配置文件：登记后多一个键。旧版本按键名取值、忽略未知顶层键（`config.py:272-298`，只 `data.get` 已知键），降级读取不报错；但旧版本写配置时按 `to_dict`（`:187-201`）重写整个文件，会丢掉 `local_artifacts`，降级后需重新 `--add-index`。写进 CHANGELOG。
- `artifacts NAME`：行为不变（不含本地条目）。

## 8. 回归测试

1. 未登记清单：现有 `tests/test_artifacts.py` 全过，文本输出与改前逐字相同。
2. 登记一个含 3 条（1 条文件存在、1 条不存在、1 条缺 `entry`）的清单：表里出现 2 条 `local` 行，不存在的标 `(missing)`，警告报跳过 1 条。
3. `base` 缺省 / 相对 / 绝对三种拼路径。
4. 本地条目与已发布记录按时间混排；`--limit` 截断与 “showing N of M” 计数正确。
5. `--grep` 命中标签、项目名；`--no-local` 不出本地行；`artifacts NAME` 不出本地行。
6. 清单损坏（非 JSON、`items` 不是数组）：警告、退出码 0、已发布记录照常列出。
7. `--add-index` 不存在的文件被拒；重复登记不重复写；`--remove-index` 后配置恢复为不含该键（逐字节与登记前一致）。
8. `--json`：原 `artifacts` 数组与改前一致，`local` 数组字段齐全。
9. 实机：登记 `~/claude-work/_index/artifacts.json`（加 `"base": ".."` 后），`multi-claude artifacts --grep 6019` 能列出 `6019-replays.html`。

## 9. 日志 / 观测点

- 警告：`could not read local artifact index <path>: <原因>`、`skipped N item(s) without title or entry in <path>`。
- `--indexes` 输出每个清单的路径、条目数、读取错误。
