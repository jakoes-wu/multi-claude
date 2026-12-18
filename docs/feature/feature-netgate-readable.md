# 启动前网络检查：失败提示改可读

> 2026-12-18 注记：设计评审 4 轮收敛，代码评审 2 轮可合并；已随 v0.23.0 发布（PR #76 合入 main `b741bb7`）。实现位置：`src/multi_claude/launchgate.py` 的 `failure_text`、`hint_lines`、`item_label`，`src/multi_claude/cli.py` 的 `cmd_netcheck_show`。

## 1. 背景

2026-12-18 Clash 节点不通时，`claude-<账号>` 被启动前网络检查拒绝，stderr 输出（账号名已替换）：

```text
multi-claude: network check failed for account work (strict, US, clash tun): direct-country: /cdn-cgi/trace (direct): TLS error ([SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol (_ssl.c:1006)) (retried once; first attempt: /cdn-cgi/trace (direct): TLS error ([SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol (_ssl.c:1006))) (10141 ms)
  passed: clash, proxy-port
  skip once: MULTI_CLAUDE_SKIP_NETCHECK=1 claude-work
  turn off:  multi-claude netcheck work off --clash off
```

这段文字由 `src/multi_claude/launchgate.py:236-256`（`failure_text`）拼出，原因部分来自各检查项抛出的 `CheckFailure` 消息（`_classify` :469-484、`_retry_once` :182-200、`_check_country` :404-435）。问题：

1. “Claude Code 没有启动”这个结论没有明说，原因埋在一长句中间。
2. 检查项用内部名 `direct-country` / `proxy-port` / `clash`。
3. 开着 Clash TUN 时，不设代理的请求实际被 TUN 接进 Clash，但说明写的是 `(direct)`，字面像直连（`_check_country` :409 `via = "direct"`）。
4. `_classify` 把 Python 原始 SSL 报错整段带出（:476-477），重试同样失败时又整段重复一遍（:199）。
5. `passed: clash` 只说明 Clash 的设置（TUN、模式）和控制接口没问题，不说明节点能用，与“Clash 出了问题”看似矛盾。
6. 只给了“跳过一次”“关掉检查”两条绕过办法，没有可能原因与修复办法，也没指向诊断命令。

`multi-claude netcheck NAME` 的逐项诊断输出（`src/multi_claude/cli.py:1543-1562`）同样用内部项名和原始报错。

## 2. 目标 / 非目标

目标：

1. 启动被拒时，第一行直说 Claude Code 没有启动及原因；随后按失败类别给出“可能原因 + 怎么修”，并给出诊断命令 `multi-claude netcheck NAME`。
2. 检查项名改成用户看得懂的说法；不把“不设代理的请求”写成 direct（开着 TUN 时它经 TUN 进 Clash，没开 Clash 检查时不知道它走哪）；原始报错只留异常类名，重试结果相同时只写一句“重试仍同样失败”；已通过的 Clash 项说明只核了设置、不代表节点可用；“跳过一次”标“不建议”。
3. `multi-claude netcheck NAME` 的诊断输出同步采用新项名、新原因文字，失败项下给出同样的“可能原因 + 怎么修”。

非目标：

- 不改放行逻辑、检查顺序、重试规则、超时、退出码（失败仍是 5）。
- 不加中文提示（另列待办，以后做）。
- 不改通过时那一行 `network check passed for account …`、跳过时那一行、设置检查时的提醒（`setting_warning`）。
- 不改 `doctor --network`（`netcheck.py`，独立的分类函数）。

## 3. 假设与约束

- 提示只写 stderr / stdout 给人看，无机器解析方；唯一的外部约定是 README 让用户“看 stderr 里有没有 `network check failed`”（`README.md:248`，中文版 :239），新首行保留这个子串。
- `clash-api auto` 的候选说明（`clashfind._describe`，`clashfind.py:133-145`）对 unreachable 类取 `CheckFailure` 消息冒号后的部分；本方案改 `_classify` 后那里的原因文字随之变短（`connection refused`、`timed out` 不变，SSL 类只剩类名），是期望的效果；其余类别 `_describe` 按 kind 写死，不受影响。仓库内没有断言 clashfind 原因文字的测试。
- 支持 Python 3.8+：`NamedTuple` 字段带默认值在 3.6.1 起可用。
- 各类“可能原因 + 怎么修”是按错误类别给的常见情况，不是诊断结论；用 “likely” 措辞，并总是附诊断命令。
- TUN 状态有三态：Clash 检查通过且读到 TUN 开（on）/ 读到 TUN 关（off，只可能出现在只开了 `--clash-global` 时）/ 没开 Clash 检查或 Clash 检查失败（unknown）。只有开了 Clash 检查（`account.net_check.clash`）时提示里才出现 Clash 专属的修法。

## 4. 涉及模块

| 区域 | 行号锚点（origin/main e7690ad） | 改动类型 | 改动点 |
| ---- | ---- | ---- | ---- |
| `launchgate.py` 常量区 | 49-59 之后 | 新增 | 失败类别常量 `REASON_*`；`item_label`、`hint_lines` |
| `launchgate.py` `CheckResult` | 62-68 | 修改 | 加字段 `reason: str = ""`、`tun: Optional[bool] = None` |
| `launchgate.py` `CheckFailure` | 71-82 | 修改 | 构造参数加 `reason=""`；docstring 写明 reason 与 kind 分工 |
| `launchgate.py` `run_checks` | 134-179 | 修改 | Clash 步骤传入 state 收 TUN 状态；结果带 reason；direct-country 结果带 tun；line() 重抛（:155）保留 reason 与 kind |
| `launchgate.py` `_retry_once` | 182-200 | 修改 | 两次失败类别相同时写 `retried once, failed the same way`；保留 reason |
| `launchgate.py` `failure_text` | 236-256 | 重写 | 新版多行格式（§5.1.3） |
| `launchgate.py` `_effective_line` | 291-319 | 修改 | :297/:301/:307/:309/:315 加 `reason=REASON_SETTING` |
| `launchgate.py` `_check_port` | 322-329 | 修改 | :327 加 `reason=REASON_PORT` |
| `launchgate.py` `_open_via_proxy` | 361-378 | 修改 | :366 → port；:370 用新增 `_tunnel_reason`；:374 文字改为 §5.1.2 格式（去掉 `/cdn-cgi/trace (via X): ` 前缀，改后缀），reason 用 `_reason_of` |
| `launchgate.py` `_tunnel_reason` | 395-401 之后 | 新增 | CONNECT 失败的 reason |
| `launchgate.py` `_check_country` | 404-435 | 修改 | 文字按 §5.1.2；:415 → setting；:425 → `_reason_of`；:429、:432 → answer；:434 → country |
| `launchgate.py` `_classify` | 469-484 | 修改 | 只留短说明 + 异常类名（§5.1.2）；其后新增 `_reason_of(exc)` |
| `launchgate.py` `_check_clash` | 490-507 | 修改 | 各 raise 带 reason；新增可选参数 `state: Optional[dict]`，只在返回前（全部判定通过）写入 `state["tun"]`；返回的 detail 不变 |
| `launchgate.py` `read_clash_state` | 510-543 | 修改 | 各 raise 带 reason（kind 不变）；401 消息去掉修复命令（移到提示行） |
| `launchgate.py` `_pipe_get` | 633-638 | 修改 | :638 原始异常文字改为只写类名 |
| `cli.py` `cmd_netcheck_show` | 1559-1561 | 修改 | 用 `item_label`；Clash ok 项加“只核设置”；失败项下打 likely / fix |
| `tests/test_launchgate.py` | 见 §8 第 1 条 | 修改 + 新增 | 更新旧断言；新增各类别提示用例 |
| `README.md` | :221 strict 一行、:233 失败说明 | 修改 | :221 `fetched directly (no proxy)` 改为 `fetched without a proxy (with Clash TUN on, that request goes through TUN)`；:233 改写失败说明并附示例输出 |
| `README.zh-CN.md` | :213 strict 一行（“直连（不走代理）”）、:231 失败说明 | 修改 | 与英文版同步（中文说明，示例输出照英文原样） |
| `docs/feature/feature-launch-gate.md` | :120-127 失败文案示例 | 修改 | 示例换成新格式，注明见本方案 |
| `CHANGELOG.md` | `[Unreleased]` | 新增 | Changed 条目 |

## 5. 方案

### 5.1 实现要点

#### 5.1.1 失败类别（reason）

`CheckFailure` 新增 `reason`，在每个 raise 点显式给出；`kind` 原样保留（只管重试与 `clash-api auto`）。类别与来源：

| reason | 含义 | 来源 |
| ---- | ---- | ---- |
| `setting` | 代理设置本身有问题（无代理、SOCKS、URL 非法、NO_PROXY 绕过、settings.json 读不出、https:// 代理） | `_effective_line` 全部；`_check_country` :415 |
| `port` | 代理端口连不上 | `_check_port` :327；`_open_via_proxy` :366 |
| `cut` | 连接被对方中途断开，或代理回 502/503/504 / 连上游后断开 | `_reason_of`：`_transient(exc)` 为真；`_tunnel_reason`：`_tunnel_kind` 为 transient |
| `timeout` | 超时（含代理连上游超时） | `_reason_of`：`_TIMEOUTS`；`_tunnel_reason`：`proxy_upstream_timeout` |
| `country` | 出口国家不符 | `_check_country` :434 |
| `cert` | 证书校验失败 | `_reason_of`：`SSLCertVerificationError` |
| `dns` | 域名解析失败 | `_reason_of`：`socket.gaierror` |
| `proxy` | 代理回了别的：407、不像 http 代理、其它 CONNECT 状态码 | `_tunnel_reason` 其余分支 |
| `answer` | trace 回了非 200 或没有 loc | `_check_country` :429、:432 |
| `network` | 其它网络错误：非证书、非断开的 SSLError；不设代理那一项直连 trace 被拒（ConnectionRefusedError）等 | `_reason_of` 兜底 |
| `clash-unset` | 没设 Clash 控制接口 | `_check_clash` :498 |
| `clash-unreachable` | 控制接口连不上 / 超时 | `read_clash_state` :520、:522（含 `_pipe_get` :633、:636、:638 转来的） |
| `clash-auth` | 控制接口回 401 | :530 |
| `clash-secret` | 保存的 secret 含无法放进 HTTP 头的字符 | :527 |
| `clash-bad` | 接口回了非 200 或不像 mihomo | :533、:541 |
| `tun-off` | TUN 关着 | :504 |
| `mode-global` | 要求全局模式但不是 | :502 |
| `mode-direct` | 只要求 TUN 而模式是 direct | :506 |

`_reason_of(exc)` 与 `_classify` 并列，判断顺序与 `_classify` 一致（子类在前）：gaierror → dns；`SSLCertVerificationError` → cert；`_transient(exc)` → cut；`_TIMEOUTS` → timeout；其它 → network。两处 TCP 连代理（:327、:366）不调用 `_reason_of`，直接给 port。

#### 5.1.2 原因文字

`_classify`：

| 异常 | 旧 | 新 |
| ---- | ---- | ---- |
| gaierror | `DNS lookup failed (<原文>)` | `DNS lookup failed (gaierror)` |
| 证书 | `TLS certificate verification failed (<verify_message>); Python may not find …` | `TLS certificate not trusted (<verify_message>)`；verify_message 是 OpenSSL 的短句（如 `self-signed certificate in certificate chain`），保留；“Python 找不到系统证书”移到提示行 |
| `_transient` 为真的 | `TLS error (<原文>)` / `ConnectionResetError (<原文>)` 等 | `connection cut off by the other side (<类名>)` |
| 其它 SSLError | `TLS error (<原文>)` | `TLS error (<类名>)` |
| 超时 | `timed out` | 不变 |
| 拒绝连接 | `connection refused` | 不变 |
| HTTPException（非断开类） | `bad HTTP response (<类名>)` | 不变 |
| 其它 OSError | `<类名> (<原文>)` | `<strerror> (<类名>)`；没有 strerror 时只写类名 |

`_transient` 分支必须在证书分支之后、“其它 SSLError”分支之前（SSLEOFError、SSLZeroReturnError 是 SSLError 子类）。`_pipe_get` :638 改为 `"Clash controller {}: {}".format(path, error.__class__.__name__)`。

查国家两项的 detail 统一为 `<说明>` 加经代理时的后缀 `, via <proxy_label>`；不设代理那一项不加后缀（项名已说明），也不再出现 `direct` 与路径 `/cdn-cgi/trace`：

| 情况 | 不设代理那一项 | 经代理那一项 |
| ---- | ---- | ---- |
| 通过 | `loc=US` | `loc=US, via http://127.0.0.1:7901 from HTTPS_PROXY (launcher)` |
| 国家不符 | `exits in JP, expected US` | `exits in JP, expected US, via …` |
| 请求 / TLS 失败（:374、:425） | `<_classify 文字>` | `<_classify 文字>, via …` |
| 非 200（:429） | `api.anthropic.com returned HTTP 403` | 同左加 `, via …` |
| 无 loc（:432） | `api.anthropic.com answered without a loc= line` | 同左加 `, via …` |

`_tunnel_text`（:381-392）的文字本身已以 `the proxy <label> …` 开头，不变。

`_retry_once` 两次都失败：`second.reason == first.reason` 时写 `<second>; retried once, failed the same way`，否则 `<second>; retried once, first attempt: <first>`。按类别而不按文字比较：同一种断开在两次里可能抛出不同的异常类（编码阶段在 Python 3.8 上实测：一次 `SSLZeroReturnError`、一次 `ConnectionResetError`），对用户是同一回事。通过时的 `; passed on retry after: <first>` 不变。两种情况都 `raise CheckFailure(…, second.kind, reason=second.reason)`。

`read_clash_state` :530 的 401 消息改为 `Clash controller <地址> rejected the request (401)`（修复命令移到提示行）；:498 未设置改为 `Clash controller is not set`。

#### 5.1.3 失败提示格式（`failure_text`）

```text
multi-claude: Claude Code was not started: network check failed for account work (strict, US, clash tun)
  failed:    exit country of requests without a proxy (Clash TUN is on): connection cut off by the other side (SSLEOFError); retried once, failed the same way (10141 ms)
  likely:    the Clash node in use is down, or the line to it is dropping connections (in rule mode, api.anthropic.com may also match a DIRECT rule)
  fix:       switch Clash to another node, or wait a minute and try again
  check all: multi-claude netcheck work
  passed:    Clash settings (mode=rule, tun on; the node itself is not tested), proxy port
  skip once (not recommended): MULTI_CLAUDE_SKIP_NETCHECK=1 claude-work
  turn off:  multi-claude netcheck work off --clash off
```

- 首行：`multi-claude: Claude Code was not started: network check failed for account <名> (<scope_text>)<endpoint note>`。
- `failed:` 行：`<项名>: <detail> (<ms> ms)`。
- `likely:` / `fix:` 行：`hint_lines(result, account)` 的结果（§5.1.4）；为空时不出。
- `check all:` 总是出现。
- `passed:` 行：通过项的项名，逗号分隔；Clash 一项写成 `Clash settings (<detail>; the node itself is not tested)`，其它只写项名。没有通过项时不出。
- Windows：`skip once (not recommended, PowerShell): …`、`skip once (not recommended, cmd): …`，命令文字不变。
- `turn off:` 不变。

项名 `item_label(item, tun)`：

| 内部项 | 显示 |
| ---- | ---- |
| `clash` | `Clash settings` |
| `proxy-port` | `proxy port` |
| `direct-country`，tun 为 True | `exit country of requests without a proxy (Clash TUN is on)` |
| `direct-country`，tun 为 False | `exit country of requests without a proxy (Clash TUN is off)` |
| `direct-country`，tun 为 None | `exit country of requests without a proxy` |
| `proxy-country` | `exit country through the proxy` |

tun 的取得：`run_checks` 建 `state` dict，Clash 步骤调用 `_check_clash(config, need_tun, need_global, state)`；`_check_clash` 只在全部判定通过、即将返回时写 `state["tun"] = tun_on`（失败路径不写，诊断模式下 Clash 失败后继续检查也拿不到值）。direct-country 结果的 `tun = state.get("tun")`；其它项为 None。stop_on_failure 为真时 Clash 失败即停，走不到 direct-country；为假时 Clash 失败则 tun 为 None。

#### 5.1.4 可能原因与修复（`hint_lines`）

`hint_lines(result, account) -> List[Tuple[str, str]]`，返回 `[("likely", …), ("fix", …)]` 或空列表；只用 `result.item`、`result.reason`、`result.tun`、`account.name`、`account.net_check.country`（记作 `<C>`）、`account.net_check.clash`（记作 has_clash），不依赖 config。

线路分三档：

- 经节点：proxy-country；或 direct-country 且 tun 为 True。
- 本机网络：direct-country 且 tun 为 False。
- 不明：direct-country 且 tun 为 None。

不设代理那一项且 tun 为 True 时，cut / timeout / country 三类的 likely 末尾都追加 ` (in rule mode, api.anthropic.com may also match a DIRECT rule)`；country 行 fix 里原有的 rule 模式说明只在经代理一项出现，避免重复。

“节点”用语：has_clash 时 node = `the Clash node in use`、switch = `switch Clash to another node`；否则 node = `the proxy's upstream server`、switch = `switch the proxy to another server`。

| reason | 线路 | likely | fix |
| ---- | ---- | ---- | ---- |
| `setting` | — | （不出，detail 已写明怎么改） | |
| `port` | — | has_clash 时 `Clash or the proxy is not running, it listens on another port, or its host name cannot be resolved`；否则 `the proxy is not running, it listens on another port, or its host name cannot be resolved`（代理主机名解析失败也记 port） | start it, or correct the proxy shown above: `multi-claude proxy NAME PORT`, or the env block of the account's settings.json |
| `cut` | 经节点 | node is down, or the line to it is dropping connections | switch, or wait a minute and try again |
| `cut` | 本机网络 | your network dropped the connection | try again; if it keeps failing, check the network |
| `cut` | 不明 | the connection was dropped on the way (by your network, or by the TUN / VPN node it goes through) | if a TUN / VPN is on, switch its node; otherwise check the network, then try again |
| `timeout` | 经节点 | node is too slow or not reachable | switch |
| `timeout` | 本机网络 | your network is slow or blocks direct connections to api.anthropic.com | turn on Clash TUN so this traffic goes through a node, or check the network |
| `timeout` | 不明 | the network on the way (or the TUN / VPN node it goes through) is slow or blocked | check the TUN / VPN node, or the network |
| `country` | 经节点 | node does not exit in `<C>` | switch to a node in `<C>`；has_clash 且为经代理一项时追加 ` (in rule mode, check which rule api.anthropic.com matches)` |
| `country` | 本机网络 | requests without a proxy leave from your own network, not through a node in `<C>` | turn on Clash TUN with a node in `<C>` |
| `country` | 不明 | requests without a proxy do not leave from `<C>`: TUN / VPN is off, or uses a node elsewhere | turn on TUN / VPN with a node in `<C>` |
| `cert` | proxy-country | something on the way replaces HTTPS certificates (a company proxy, security software), or Python cannot find the system CA certificates | if the proxy replaces certificates, set NODE_EXTRA_CA_CERTS (in the terminal or the account's settings.json env) to its CA file; with python.org Python on macOS, run "Install Certificates.command" |
| `cert` | direct-country | 同上 | with python.org Python on macOS, run "Install Certificates.command" (NODE_EXTRA_CA_CERTS is not used for requests without a proxy) |
| `dns` | — | api.anthropic.com cannot be resolved: the network is down or DNS is blocked | check the network connection and DNS；不设代理那一项且 tun 为 True 时写 `… and the DNS settings of Clash`（只有它经 TUN 由 Clash 解析） |
| `proxy` | — | the proxy refused to open the connection | check the proxy shown above and its logs |
| `answer` | 经节点 | api.anthropic.com gave an unexpected answer (blocked, rate-limited, or answered by something on the way) | switch, or try again later |
| `answer` | 本机网络 / 不明 | 同上 | try again later |
| `network` | — | a network error on the way | check the network, then run the check again |
| `clash-unset` | — | no Clash controller is set | `multi-claude clash-api auto` |
| `clash-unreachable` | — | Clash is not running, or its controller moved to another address | start Clash, then run: `multi-claude clash-api auto` |
| `clash-auth` | — | the controller needs a secret, and the saved one is missing or wrong | `multi-claude clash-api ADDRESS --secret-stdin` |
| `clash-secret` | — | the saved secret has characters that cannot be sent in a request | set it again: `multi-claude clash-api ADDRESS --secret-stdin` |
| `clash-bad` | — | the saved address does not answer like a Clash / mihomo controller | `multi-claude clash-api auto` |
| `tun-off` | — | TUN mode is off in Clash | turn on TUN mode in Clash |
| `mode-global` | — | Clash is not in global mode | switch Clash to global mode |
| `mode-direct` | — | Clash is in direct mode, so TUN passes traffic out without a node | switch Clash to rule or global mode |

NAME 写真实账号名；PORT、ADDRESS 原样写（实际地址已在 failed 行的 detail 里）。fix 列的反引号只是文档标记，输出里没有。

依据：NODE_EXTRA_CA_CERTS 只在经代理时加载（`_tls_context` :340-348，`_check_country` :407 传入 env，不设代理那一项 env 为 None，见 run_checks :164）；该变量的取值经 `netcheck.account_route_env` 合并终端与 settings.json（`netcheck.py:225-241`）。

#### 5.1.5 `netcheck NAME` 输出

```text
network check of work: strict, US, clash tun
ok   Clash settings: mode=rule, tun on; the node itself is not tested (3 ms)
ok   proxy port: http://127.0.0.1:7901 from HTTPS_PROXY (launcher) reachable (1 ms)
fail exit country of requests without a proxy (Clash TUN is on): connection cut off by the other side (SSLEOFError); retried once, failed the same way (10141 ms)
       likely: the Clash node in use is down, or the line to it is dropping connections (in rule mode, api.anthropic.com may also match a DIRECT rule)
       fix:    switch Clash to another node, or wait a minute and try again
fail exit country through the proxy: connection cut off by the other side (SSLEOFError), via http://127.0.0.1:7901 from HTTPS_PROXY (launcher); retried once, failed the same way (10137 ms)
       likely: the Clash node in use is down, or the line to it is dropping connections
       fix:    switch Clash to another node, or wait a minute and try again
```

- 每行 `<ok|fail> <项名>: <detail> (<ms> ms)`；ok 的 Clash 项 detail 后加 `; the node itself is not tested`。
- 失败项下用 `hint_lines` 出 likely / fix（缩进 7 格），为空时不出。
- 诊断时 Clash 失败后仍逐项检查（原行为），此时 tun 为 None。

### 5.2 接口变更

- 对外：stderr 失败提示与 `netcheck NAME` stdout 的文字格式变化；`clash-api auto` 候选说明里“连不上”类的原因文字变短；退出码、放行结果不变；失败首行仍含 `network check failed`。无配置、命令、参数变化。
- 内部：`CheckResult` 加两个带默认值字段；`CheckFailure` 加 `reason` 关键字参数；`_check_clash` 加可选参数；新增 `item_label`、`hint_lines`、`_reason_of`、`_tunnel_reason`。`clashfind` 只用 `read_clash_state` 与 `kind`，不受影响。

无 `docs/reference/*` 改动，不适用 sibling 回补检查。

## 6. 备选方案与决策

- 在 failure_text 里按消息文字匹配类别：省掉 reason 字段，但消息一改就失配，否决。
- 复用 `kind` 表达类别：kind 已承担“是否重试”和 `clash-api auto` 的语义，混用会让重试判定与提示耦合，否决。

## 7. 影响分析

- 正向：`failure_text` 只被 `gate`（:225）调用；`gate` 被 `cli._net_gate`（cli.py:1508）调用，后者被 `claude-<名>`（netgate :1532）、`claude-auto`、`run`、`login`、`code`（:1293、:1411、:1441、:1481）使用，只把返回文字写 stderr，退出码不依赖文字。`run_checks` 另被 `cmd_netcheck_show` 调用，只打印。
- `_classify` 另被 `_check_port`、`_open_via_proxy`、`read_clash_state` 使用；`read_clash_state` 被 `clashfind` 调用（§3）。
- `CheckResult` 新字段有默认值；只有 `run_checks` :177 构造它。
- `_retry_once` 只改文字，判定仍看 `first.kind`。
- 运行时：只增加字符串拼接，无新增网络请求、无额外耗时。
- 部署形态：Windows 两种跳过写法照旧输出，只改前缀文字。

## 8. 回归测试

在 `tests/test_launchgate.py`：

1. 更新旧断言（全集由 `grep -n "passed: \|skip once\|turn off\|proxy-port\|direct-country\|proxy-country\|(direct)\|loc is\|retried\|passed on retry\|certificate verification\|TLS error\|secret-stdin\|clash-api auto\|ok   \|fail \|network check failed" tests/test_launchgate.py` 无截断列出）。断言 `result.item` 的保持不变；断言文字的按新格式改，至少包括：
   - :449-450（`loc=US (direct)` / `(via`）、:465、:473（国家不符）、:476、:479、:485（证书）、:498-500、:528、:538、:547、:555、:564、:574（重试措辞）、:600、:652-677（Clash：401 与未设置改断言 `hint_lines` 含 `--secret-stdin` / `clash-api auto`）。
   - `failure_text` 用例 :707-722。
   - `assert_refused` :924-927（被多个启动入口用例共用）：改断言首行 `multi-claude: Claude Code was not started: network check failed for account work ({level})`、`failed:    proxy port:`、`skip once (not recommended)`、`turn off:  multi-claude netcheck work off`。
   - :1033-1040、:1088、:1107、:1117（`netcheck` 输出）；:1204（`skip once`）；:1267-1268（strict 首行与 passed 行）。
2. 新增 `failure_text` 用例：有 `check all: multi-claude netcheck work`；Clash 通过时 passed 行含 `Clash settings (mode=…; the node itself is not tested)`；Windows 分支（`platform.IS_WINDOWS` 打桩）两行都带 `not recommended`。
3. 新增：断开类失败两次（类别相同，异常类可能不同）→ detail 只出现一次“connection cut off”、含 `failed the same way`，不含 `UNEXPECTED_EOF`；两次不同 → 含 `first attempt:`。
4. 新增：tun 三态的项名——开 TUN 检查且 Clash 通过 → `Clash TUN is on`；只开全局且 TUN 关 → `Clash TUN is off`；没开 Clash 检查 → 不提 TUN；三种都不含 `direct`。诊断模式下 Clash 失败（如模式不符但 TUN 开）→ direct-country 的 tun 为 None。
5. 新增：`hint_lines` 对每个 reason 的输出——setting 为空，其余非空；cut / timeout / country 三档线路措辞不同；has_clash 为假时不出现 `Clash`（tun-off 等 Clash 专属类别除外，它们只在开 Clash 检查时出现）；country 含设定国家；cert 两项 fix 不同。
6. 新增：各 raise 点给出预期 reason（借现有假服务器用例补断言）：经代理那一项与 proxy port 一项连代理被拒 → port；不设代理那一项直连 trace 被拒 → network；超时 → timeout；断开 → cut；证书 → cert；国家 → country；非 200 / 无 loc → answer；401 → clash-auth；TUN 关 → tun-off；模式 → mode-global / mode-direct；未设置 → clash-unset；控制接口连不上 → clash-unreachable；无代理 → setting。
7. 不变项：放行 / 拒绝结果、退出码 5、重试次数断言（`connections == 2` 等）保持原值通过；`clash-api auto` 相关用例全过。
8. 全量测试 `python -m unittest discover -s tests -t tests`（与 CI `.github/workflows/ci.yml:55` 一致）通过。

手工：本机 `multi-claude netcheck <账号>`（指向一个关着的代理端口）看一遍诊断输出；`MULTI_CLAUDE_TEST_MODE=1` + `MULTI_CLAUDE_TEST_TRACE` 指向立即断开的本地服务器，看启动被拒时的整段提示。

## 9. 日志 / 观测点

- stderr 首行 `Claude Code was not started: network check failed`；`failed:` / `likely:` / `fix:` / `check all:` 行。
- `multi-claude netcheck NAME` 的退出码（0 / 5）与每项 `ok` / `fail` 行及其下的 likely / fix。
