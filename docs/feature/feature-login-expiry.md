# list 显示登录到期日

> 2026-12-10 注记：已落地（分支 `feature/login-expiry`）。读取在 `src/multi_claude/identity.py` `token_of` / `_ms_or_none`，带出在 `src/multi_claude/plan.py` `query` / `_login_expiry`，显示与提醒在 `src/multi_claude/cli.py` `_login_end`、`_login_ends_cell`、`_login_ends_dict`、`_report_login_ends`；用例在 `tests/test_plan.py` `LoginEndsTest`、`LoginEndsCellTest` 与 `tests/test_refresh.py` `test_f1b_*`。本机 5 个账号实测与 `claude auth status --json` 的 `loginExpiresAt` 日期一致。

## 1. 背景

Claude Code 的 claude.ai 登录有固定期限：到期后要重新登录，否则这个账号启动就用不了。Claude Code 2.1.318 起在 `claude auth status --json` 里给出这个日子（`loginExpiresAt`），并在 `claude -p` 的文本输出里提前 10 天打一行提醒（CHANGELOG 2.1.318：“Added the date a stored claude.ai sign-in ends to `claude auth status` (`loginExpiresAt`)”“Added a one-line stderr warning to `claude -p` text output, starting 10 days before a stored claude.ai sign-in ends”）。交互会话里看不到这行提醒，多账号时更不知道哪个账号快到期了。

已核实的事实（2026-12-10，本机 macOS，Claude Code 2.1.341，5 个账号）：

- 登录信息（钥匙串条目或 `.credentials.json` 的 `claudeAiOauth`）里有 `refreshTokenExpiresAt`（毫秒时间戳）。5 个账号逐个与 `claude auth status --json` 的 `loginExpiresAt` 比对，到秒一致（如某账号都是 `2026-12-15T11:16:20Z`）。
- 这个日子不随访问令牌续期顺延：一个几分钟前还在用、访问令牌每几小时续期一次的账号，到期日是 5 天后；其余账号在 12 天到 29 天之间。
- `multi-claude list` 默认（不加 `--offline`）本来就为查套餐读一次各账号的登录信息（`src/multi_claude/plan.py:318`），解析在 `src/multi_claude/identity.py:218` `token_of`，目前只取 `accessToken` 与 `expiresAt`。
- multi-claude 自己续期时，服务端返回 `refresh_token_expires_in` 就写回 `refreshTokenExpiresAt`（`src/multi_claude/refresh.py:135`、`:171-172`）。
- `auth status` 里的套餐取自本机缓存，与服务端不一致（icloud 账号缓存为 `max_5x`，服务端为免费），所以套餐仍按 `feature-live-plan.md` 联网查询，本方案不改。

用户要求（2026-12-10）：在 `list` 里显示各账号登录到期日，快到期时提醒；不增加联网。

## 2. 目标 / 非目标

目标：

1. `list`（默认、`--verbose`、`--json`）给出每个账号的登录到期日和剩余天数。
2. 剩 10 天以内或已到期时，在 stderr 提醒用 `multi-claude login 名称` 重新登录。
3. 不新增联网、不启动 `claude`；复用查套餐时已读出的那份登录信息，只有本次刚续期成功的账号多读一次（取续期后的新值）。

非目标：

- 不改套餐、付款渠道的查询方式。
- `--offline` 不显示这一列（该模式承诺不读登录信息，`README.zh-CN.md:385`）。
- 不自动重新登录、不改登录信息。
- `doctor`、`usage`、状态栏不加这项。

## 3. 假设与约束

- `refreshTokenExpiresAt` 是 Claude Code 写入的未公开字段，与 `loginExpiresAt` 的对应关系来自上面的实测（2.1.341）。字段缺失或格式不对时显示 `-`，不报错。
- 剩余天数按本机时区的日期计算，与 `RENEWS` 一致（`src/multi_claude/cli.py:2171-2173` `_local_today`）。
- 提醒门槛取 10 天，与 Claude Code 自己 `-p` 提醒的门槛相同。
- 重新登录会换一份新的登录、到期日随之更新：这是 Claude Code 2.1.318 失败提示给出的处理办法（CHANGELOG：“names `claude auth login` and `claude setup-token`”），`multi-claude login` 就是以账号身份运行 `claude auth login`（`src/multi_claude/cli.py:1735-1747`）。重登后到期日是否确实变化，由实机 L3 实测。

## 4. 涉及模块

基线：`origin/main` `7408114`（v0.21.0）。

| 区域 | 行号锚点 | 改动类型 | 改动点 |
| ---- | ---- | ---- | ---- |
| `src/multi_claude/identity.py` `OAuthToken` | 143-148 | 修改 | 追加字段 `login_expires_at_ms: Optional[int] = None` |
| `src/multi_claude/identity.py` `token_of` | 218-231 | 修改 | 同时取 `refreshTokenExpiresAt`，校验规则与 `expiresAt` 相同（抽出一个小函数复用） |
| `src/multi_claude/plan.py` `PlanResult` | 99-114 | 修改 | 追加字段 `login_expires_at_ms: Optional[int] = None` |
| `src/multi_claude/plan.py` `query` | 309-357 | 修改 | 原函数体从第 319 行起移入新函数 `_query_with_token`；`query` 读令牌后调用它，再把到期日填进结果 |
| `src/multi_claude/plan.py` `to_dict` | 531-535 | 不改 | `plan` 对象保持原样，到期日另放（见 5.2） |
| `src/multi_claude/cli.py` 帮助文本 | 156-169（`_LIST_EXAMPLES`、`_RENEWS_LEGEND`）、417-420（`list` 的 epilog） | 修改 | `_LIST_EXAMPLES` 的 `--json` 一行补 `login_ends`；新增 `_LOGIN_ENDS_LEGEND`（三行：列含义、`(5d!)` 10 天以内、`(ended)` 已到期要重新登录），epilog 接在 `_RENEWS_LEGEND` 之后 |
| `src/multi_claude/cli.py` `cmd_list` | 2104-2112、2129-2153 | 修改 | 完整表加 `LOGIN ENDS` 列；JSON 与表格之后调用新的提醒函数 |
| `src/multi_claude/cli.py` 列辅助函数 | 2157-2168 邻近追加 | 新增 | `_login_ends_header`、`_login_ends_cells`、`_login_ends_cell`、`_login_ends_dict`、`_report_login_ends` |
| `src/multi_claude/cli.py` `_print_brief_list` | 2261-2278 | 修改 | 简表加 `LOGIN ENDS` 列与提醒 |
| `src/multi_claude/cli.py` `_account_entries` | 2349-2351 | 修改 | 有套餐结果时同时加 `login_ends` 键 |
| `tests/test_plan.py` | 新增用例 | 新增 | 见第 8 节 |
| `tests/test_help_examples.py` | 159（test_e6_existing_help_untouched） | 修改 | 期望的 epilog 改为与实现相同的拼法：`... + [""] + cli._RENEWS_LEGEND + [""] + cli._LOGIN_ENDS_LEGEND`；示例表的 `--json` 一行随实现改 |
| `tests/test_help.py`、`tests/test_renewal.py` | test_help.py:48、:50、:79；test_renewal.py:119 | 不改 | 这些用例用正则锁死表头；其假凭据没有 `refreshTokenExpiresAt`，按“没有任何账号取到就不加列”的规则表头不变，作为回归守卫保留 |
| `README.md`、`README.zh-CN.md` | 中文 369-385，英文 378-394 | 修改 | 示例表加列，新增“登录到期日”一段；命令表 `list` 一行补一句 |
| `CHANGELOG.md` | 顶部 | 新增 | Unreleased 条目 |
| `docs/analysis/roadmap.md` | 已完成表 | 新增 | 一行；按仓库惯例在发版提交里补（版本号与 PR 号那时才有） |

## 5. 方案

### 5.1 实现要点

**读取（identity.py）**

```python
class OAuthToken(NamedTuple):
    state: str
    access_token: str
    expires_at_ms: Optional[int]
    # 登录本身的到期时刻（claudeAiOauth.refreshTokenExpiresAt，毫秒）；到期后要重新登录。
    # 与 claude auth status 的 loginExpiresAt 相同（2.1.341 实测）；没有该字段时为 None
    login_expires_at_ms: Optional[int] = None
```

`token_of`（替换 218-231）：把现有对 `expiresAt` 的校验（排除 bool、非数字、非有限浮点）抽成 `_ms_or_none(value)`，`expiresAt` 与 `refreshTokenExpiresAt` 都过它。访问令牌无效时仍返回 `None`，与现在相同。

**带出（plan.py）**

`PlanResult` 末尾追加 `login_expires_at_ms: Optional[int] = None`（`plan.py:114` 之后）。

`query`（替换 309-357）：

```python
def query(...同原签名...) -> PlanResult:
    account_dir = accounts.account_dir(config, account.name)
    token = identity.read_oauth_token(account.identity, account_dir)
    result = _query_with_token(config, account, account_dir, token, base_env, now_ms,
                               socket_timeout, allow_refresh, on_commit, on_settled)
    return result._replace(login_expires_at_ms=_login_expiry(account, account_dir, token, result))
```

`_query_with_token` 是原第 319-357 行，一字不改，只把局部变量 `account_dir`、`token` 改为参数。

`_login_expiry`：`result.refresh` 属于 `refresh.USABLE`（`REFRESHED`、`ADOPTED`、`SAVE_FAILED`，登录信息可能刚被换过；`SAVE_FAILED` 是写回后核对失败，新值可能已经写进去）时，重读一次 `identity.read_oauth_token`，取到值就用实际存着的值，读不到返回 None（显示 `-`，不退回可能已过去的旧值）；其它情况用开头读到的 `token.login_expires_at_ms`。`SAVE_FAILED` 的账号已有“新登录没存下来”的提示，不再另打到期提醒。（2026-12-11 按 PR #72 Sourcery 意见修订）重读只发生在本次确实续期的账号上，平时读取次数不变。

**显示（cli.py）**

- 列名 `LOGIN ENDS`，位置紧跟 `PLAN`、`BILLING` 之后、`RENEWS` 之前。出现条件：本次查过套餐（`plans is not None`），且至少一个账号取到了到期日；否则不加这一列，表格与现在完全相同（与 `RENEWS` 列的做法一致，`cli.py:2176-2178` `_has_renewals`）。`--offline` 时一定没有这一列。
- 时刻换算统一走一个函数 `_login_end(ms)`，返回 `(到期时刻 UTC, 到期的本机日期)` 或 `None`：`ms <= 0` 直接返回 `None`（负数在 macOS / Linux 上不抛异常，会得到 1969 年的日期，误报已到期）；`datetime.fromtimestamp(ms / 1000, timezone.utc)` 与 `.astimezone().date()` 都放在同一个 `try` 里，捕获 `(OverflowError, ValueError, OSError)` 返回 `None`，按“没有值”处理（超大整数、负数等坏值不让 `list` 崩溃；这段在主线程渲染时执行，不在 `_query_into` 的异常兜底里）。
- “已到期”按时刻判断：到期时刻 ≤ 现在（UTC）即已到期；没到期时剩余天数按本机日期相减（`到期时刻.astimezone().date() - today`）。
- 一格的写法与 `RENEWS` 对齐：同年写 `MM-DD`，跨年写全；后面括号里：已到期写 `(ended)`；没到期时 0 天写 `(today!)`、1～10 天写 `(5d!)`、更多写 `(29d)`。例：`12-15 (5d!)`、`12-10 (today!)`、`12-01 (ended)`、`2027-01-08 (29d)`。没有值写 `-`（没登录、凭据读不出、只用 API key、老版本没写这个字段、值不合法、查询超时没拿到结果）。
- 简表（`_print_brief_list`）与完整表（`cmd_list --verbose`）都加。
- `list -h` 的说明：示例表 `--json` 一行改为 `'for scripts; each account has "renews" and "login_ends", or null'`；图例 `_LOGIN_ENDS_LEGEND`（每行不超过 80 字符）：`LOGIN ENDS: when the login saved for the account stops working;`、`(29d) days left, (5d!) ten days or less, (today!) ends today,`、`(ended) sign in again with multi-claude login NAME.`
- `_report_login_ends(plans, now, today)`：表格（或 JSON）输出之后，对没到期、剩 0～10 天的账号打 `[multi-claude] login of A ends on 2026-12-15 (5 days left); run multi-claude login A to sign in again`（0 天写 `ends today`），对已到期的打 `[multi-claude] login of A has ended; run multi-claude login A`。走 stderr，不混进 `--json`。该账号的续期结果属于 `refresh.NEEDS_LOGIN` 时（`_report_plan_problems` 已经提示过 `multi-claude login`，`cli.py:2241`），不论天数都不再出新提醒。

### 5.2 接口变更

- `list` 表格：查了套餐且至少一个账号取到到期日时，新增 `LOGIN ENDS` 列，位于 `BILLING` 之后。按列位置解析表格的脚本会受影响；README 已说明脚本应读 `--json`（`README.zh-CN.md:385`）。
- `list --json`：查套餐时每个账号新增 `"login_ends": {"at": "2026-12-15T11:16:20Z", "days_left": 5, "ended": false}`，取不到为 `null`；`--offline` 时没有这个键（与 `plan` 键相同）。JSON 不受“没有任何账号取到就不加列”的影响：查过套餐就有这个键。`at` 用现有的 `_iso`（`cli.py:2443-2444`，格式 `%Y-%m-%dT%H:%M:%SZ`，UTC、到秒）；`days_left` 按本机日期算，已过日期时为负数；`ended` 按时刻判断。`schema_version` 仍为 1（只加键）。
- stderr：新增上述两种提醒。
- Python 内部：`OAuthToken`、`PlanResult` 各加一个带默认值的字段，现有按位置构造的调用不受影响。

**reference sibling 回补检查**：N/A——本仓库没有 `docs/reference/`，接口说明在 README，新增即文档化（README 改动同步落地）。

## 6. 备选方案与决策

| 备选 | 结论 | 理由 |
| ---- | ---- | ---- |
| 每个账号运行一次 `claude auth status --json` 取 `loginExpiresAt` | 否决 | 要求 Claude Code ≥ 2.1.318；每个账号多启动一次 `claude`（本机实测冷启动 0.58 秒、之后约 0.12 秒），用户的 `claude` 可能是包装脚本（本机 `~/.claude-shared/bin/claude` 会起网络看门狗）；它读的是同一个字段，没有多出信息 |
| 单独再读一次登录信息 | 否决 | 多一次钥匙串调用，读取次数翻倍；查套餐时已读到 |
| 放进 `plan` 对象 | 否决 | `plan` 描述服务端返回的订阅，登录到期是本机登录信息里的值，分开放语义清楚 |

## 7. 影响分析

- **读取次数**：每个账号仍只读一次登录信息；只有本次续期成功或采用了别的进程的续期结果时多读一次（为了拿到续期后的新值）。不新增网络请求。
- **`query` 拆函数**：原函数体逐字移入 `_query_with_token`，所有返回路径（没登录、凭据读不出、过期不续、续期失败、测试钩子、代理错误、请求结果）都经过 `query` 末尾的 `_replace`，结果里的其它字段不变。测试里直接调用 `plan.query` 的用例签名不变。
- **线程与超时**：`_query_into` 在线程里调用 `query`（`plan.py:299`）；总时限内没完成的账号，`query_all` 给一个不带到期日的占位结果（`STATUS_ERROR`、`REASON_TIMEOUT`，`plan.py` `query_all` 末行），该账号这一列显示 `-`，与 `PLAN` 列的超时表现一致。
- **续期**：`_login_expiry` 只读不写；续期本身的锁与写回逻辑不动。
- **输出**：至少一个账号取到到期日时表格多一列，最宽 19 个字符（`2027-01-08 (today!)`）；`--offline` 与 `--names`、`--shared-items` 输出不变；概览（不带参数运行 multi-claude，`cli.py:1759` 调 `list`）同样多这一列。
- **平台**：Linux 从 `.credentials.json` 读，字段相同（编译机实测 2.1.319 的凭据文件含 `refreshTokenExpiresAt`）。Windows 有凭据文件时同 Linux；登录存在系统凭据管理器、没有凭据文件时 `read_oauth_token` 返回 `TOKEN_NONE`，这一列显示 `-`（与 `PLAN` 列相同）。
- **隐私**：只多取一个时间戳，令牌照旧不进任何输出。

## 8. 回归测试

单元测试（`tests/test_plan.py`，假凭据 + 本地假服务，沿用现有测试工具）：

| 编号 | 场景 | 期望 |
| ---- | ---- | ---- |
| R1 | 凭据含 `refreshTokenExpiresAt`，剩 25 天 | 简表、完整表都有 `LOGIN ENDS`，格 `MM-DD (25d)`；stderr 无提醒 |
| R1b | 所有账号凭据都没有该字段 | 简表、完整表表头与改动前相同（无 `LOGIN ENDS`）；JSON 里 `login_ends` 为 `null` |
| R2 | 剩 5 天、今天稍后到期、今天早些时候已到期、已过 3 天 | 格分别为 `(5d!)`、`(today!)`、`(ended)`、`(ended)`；stderr 依次为“ends on … (5 days left)”“ends today”“has ended”“has ended” |
| R3 | 字段缺失、为 bool、为字符串、为 `1e999`、为 1 后跟 400 个 0 的整数、为负数 | 格 `-`（或该账号无值），无提醒，套餐照常，`list` 退出 0 |
| R4 | `--json` | 有 `login_ends`（`at` 为 UTC、到秒、带 `Z`，`days_left`、`ended` 正确）；缺字段时为 `null`；提醒在 stderr、stdout 仍是合法 JSON |
| R5 | `--offline` | 表格与 JSON 与改动前完全相同（沿用 `test_t11_offline_reads_nothing_and_keeps_the_old_output`，加断言无 `LOGIN ENDS`、无 `login_ends`） |
| R6 | 访问令牌过期、续期成功且返回新的 `refresh_token_expires_in` | 显示续期后写回的新日期 |
| R7 | 续期被拒（`refresh_rejected`），到期日为今天早些时候或已过几天 | 只出现原有的 `multi-claude login` 提示一次，不重复 |
| R8 | 现有全部用例（test_help.py、test_renewal.py 锁死表头的用例不改；test_help_examples.py:159 按 §4 随改） | `python -m unittest discover -s tests -t tests` 全过；`pyflakes src tests` 无告警 |

实机：

| 编号 | 环境 | 期望 |
| ---- | ---- | ---- |
| L1 | 本机 macOS，5 个账号 | `list` 的 `LOGIN ENDS` 与各账号 `claude auth status --json` 的 `loginExpiresAt` 日期一致；即将到期的账号有提醒；总耗时与改动前同量级（改前实测 1.4～1.6 秒） |
| L2 | 编译机 Linux（凭据文件；该账号登录 2026-11-30 已到期） | 显示 `11-30 (ended)` 与“has ended”提醒（若续期被拒则只出现原有提示） |
| L3 | 用户自行重新登录快到期的账号后 | 再运行 `list`，该账号到期日变新、提醒消失（本条由用户决定何时重登，不阻塞发版） |

## 9. 日志 / 观测点

- stderr 提醒行（前缀 `[multi-claude]`）：`login of <名称> ends on <日期> (<N> days left)`、`login of <名称> ends today`、`login of <名称> has ended`。
- `list --json` 的 `accounts[].login_ends`：脚本与测试的判据。
- 核对真值：`CLAUDE_CONFIG_DIR=<账号目录> claude auth status --json` 的 `loginExpiresAt`（Claude Code ≥ 2.1.318）。
