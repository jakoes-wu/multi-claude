# 启动前查出口国家：连接中途断开时重试一次

> 2026-12-13 注记：已落地（未发版）。设计评审 3 轮收敛；代码评审 1 轮“可以合并”（0 阻塞 / 高 / 中，5 低：说明补 BrokenPipeError、旧方案措辞、README 补 502/503/504 已修；立即重试不退避按 §6 有记录地偏离；Windows CI 以实跑为准）。
> 落点：`src/multi_claude/launchgate.py` `_retry_once`、`_tunnel_kind`、`_transient`、`_failure_kind`、`KIND_TRANSIENT`；`run_checks` 两项查国家包上 `_retry_once`。测试：`tests/test_launchgate.py` `_TraceHTTP` 与 `test_retry_*` / `test_no_retry_*` / `test_transient_classification`。

## 1. 背景

strict 级别的启动前网络检查会访问 `https://api.anthropic.com/cdn-cgi/trace` 两次，一次直连（`direct-country`），一次经代理（`proxy-country`），要求响应里的 `loc` 等于设定的国家。原设计不重试（`src/multi_claude/launchgate.py:133` docstring，`docs/feature/feature-launch-gate.md:116`），任何一次失败都拒绝启动，返回 5。

2026-12-13 在本机实测：

- `multi-claude netgate <账号>` 连跑 10 次失败 4 次，报错 `/cdn-cgi/trace (...): TLS error ([SSL: UNEXPECTED_EOF_WHILE_READING] ...)`，两项都出现过，每次约 5 秒。
- 用 curl 经 Clash 7901 端口连测 107 次失败 3 次。订阅 mihomo 调试日志后看到，每次失败都对应 `dial <节点> ... error: <中转机>:<端口> connect error: context deadline exceeded`，即 mihomo 5 秒内没连上第一跳中转机。同期其它软件经全局线路也失败了 8 次。
- 关掉整机断网开关后连测 150 次失败 5 次，与开着时同一水平。
- 出错的原因在本机到中转机这一段，mihomo 已对客户端回了 `CONNECT 200`，然后才去拨号，拨号失败就直接断开连接。客户端看到的是 TLS 握手读到 EOF。最小复现（本地服务器 accept 后立即 close / 读完 ClientHello 再 close / RST，直连与“代理先回 CONNECT 200 再断”两种走法）在 3.8–3.14 上实跑，抛出的只有三类：`ssl.SSLEOFError`（多数版本）、`ConnectionResetError`（RST）、`ssl.SSLZeroReturnError`（3.8 + OpenSSL 3）。直连一项在 Clash TUN 接管下也走同一条路，所以两项都会失败。

单次请求失败率约 3%。两项都开时，一次启动被误拒的概率约 6%。

## 2. 目标 / 非目标

目标：

1. `direct-country`、`proxy-country` 两项遇到“连接中途被对方断开”这类瞬时网络失败时（超时不算，见 §3），立即再试一次，第二次成功就算通过。
2. 明确不属于瞬时失败的情况（国家不符、证书校验失败、HTTP 非 200、响应里没有 loc、代理要密码、端口不像 http 代理、本机代理端口连不上）不重试，照旧立即失败。
3. `multi-claude netcheck NAME`（逐项诊断，打印每项 detail）里能看出“第一次失败、重试通过”，便于发现线路问题。启动用的放行子命令 `multi-claude netgate NAME`（`cli.py:1521-1533`，通过时只打一行 passed、不带 detail）只体现为放行率提高。

非目标：

- 不修中转机或线路本身，这一点重试解决不了，本机其它软件照样受影响。
- 不给 `clash`、`proxy-port` 两项加重试：它们只连本机，不经过中转机。
- 不改 multi-codex（同源逻辑，另议）。
- 不加重试次数、间隔的配置项。

## 3. 假设与约束

- 重试只一次，不等待直接重来：失败来自新建连接偶发丢失，不是对方限流，立即重连即可。实测失败彼此独立（相邻失败间隔几十秒）。
- 只重试“连接被对方断开”，不重试超时：实测的失败全是约 5 秒后被断开（mihomo 拨号超时后关连接），一次超时都没出现；而直连被长期封锁最常见的表现正是超时，若也重试，拒绝会晚一倍。被 RST 断开的封锁会重试一次，但 RST 很快返回，代价可忽略。
- 耗时：`TRACE_TIMEOUT_SEC`（8 秒，`launchgate.py:37`）是每次 socket 操作各自的超时（建连、CONNECT 读取、TLS 握手、发请求、读响应，见 `launchgate.py:322/335/371`、`netcheck.py:477-489`），不是整次 trace 的总上限。重试只在“被断开”后发生，被断开那次的耗时取决于对方何时断（实测约 5 秒），重试那次的最坏耗时与原来一次 trace 相同；超时类失败不重试，所以长期封锁时拒绝时间不变。
- 异常类实测覆盖 macOS 上 Python 3.8–3.14；Linux（ECONNRESET → `ConnectionResetError`）、Windows（`ConnectionAbortedError`）按标准库映射纳入集合，未实测。
- 支持 Python 3.8+（`pyproject.toml:12`）：`ssl.SSLEOFError`、`ConnectionResetError` 等在 3.8 都有。

## 4. 涉及模块

| 区域 | 行号锚点（origin/main 3d3c298） | 改动类型 | 改动点 |
| ---- | ---- | ---- | ---- |
| `src/multi_claude/launchgate.py` `CheckFailure` docstring | 66-77 | 修改 | kind 增加取值 `transient`（瞬时网络失败，可重试） |
| `launchgate.py` `run_checks` | 129-171 | 修改 | 两项国家检查包一层重试；docstring 去掉“不重试”，写明重试规则 |
| `launchgate.py` `_open_via_proxy` | 332-348 | 修改 | 隧道失败、TLS 握手失败按瞬时与否设 kind |
| `launchgate.py` `_check_country` | 365-395 | 修改 | 请求 / 读响应失败按瞬时与否设 kind |
| `launchgate.py` `_classify` 邻近 | 408 之前 | 新增 | `_transient(exc)`：判断底层异常是否属瞬时 |
| `tests/test_launchgate.py` `ChecksTest` | 428-470 邻近 | 新增 | 重试用例（见 §8） |
| `docs/feature/feature-launch-gate.md` | 116 | 修改 | “不重试”改为指向本方案 |
| `README.md` / `README.zh-CN.md` | strict 一行（`README.md:222`，中文版同节） | 修改 | 补一句“连接中途被断开时重试一次（超时不重试）” |
| `CHANGELOG.md` | `[Unreleased]` | 新增 | Changed 条目 |

## 5. 方案

### 5.1 实现要点

**瞬时失败的判定**（新增 `_transient(exc)`，放在 `_classify` 前）：

- 是瞬时（连接被对方断开）：`ssl.SSLEOFError`、`ssl.SSLZeroReturnError`、`ConnectionResetError`（含其子类 `http.client.RemoteDisconnected`）、`ConnectionAbortedError`、`BrokenPipeError`、`http.client.IncompleteRead`。
- 不是瞬时：超时（`_TIMEOUTS`，理由见 §3）、`ssl.SSLCertVerificationError`、其它 `ssl.SSLError`、`socket.gaierror`（DNS 失败通常是配置问题）、`ConnectionRefusedError`，以及其它所有异常。
- 判断顺序：`SSLEOFError`、`SSLZeroReturnError` 都是 `ssl.SSLError` 的子类，必须先按瞬时子类判断，再落到“其它 SSLError 不是瞬时”，与 `_classify` 的“子类在前”（`launchgate.py:409`）同理。

**设置 kind**：

- `_open_via_proxy`（`launchgate.py:332`）：
  - TCP 连本机代理端口失败（`:335-337`）：不是瞬时（本机端口不通是配置问题），kind 保持 `other`。
  - 隧道失败（`:339-341`）：`proxy_upstream_failed` 且状态码为 None（连接被断：`netcheck.py:488-489` 的其它 OSError、`:490-491` 的没收到数据；`:486-487` 的超时已先被单独接住，返回 `proxy_upstream_timeout`）或属于 502/503/504（代理连上游失败），记 `transient`；`proxy_upstream_timeout`（超时，理由见 §3）、`proxy_auth`、`proxy_bad_reply` 及其它状态码不是瞬时。已接受的边角：本机端口其实不是 http 代理、且连上后直接关闭不回数据时，也会走“状态码为 None”这条，多一次很快结束的重试，无害。
  - TLS 握手失败（`:344-345`）：按 `_transient(exc)` 判断。
- `_check_country`（`launchgate.py:385-386`）：请求 / 读响应异常按 `_transient(exc)` 设 kind；HTTP 非 200、没有 loc、loc 不符这三种情况（`:389-394`）不是瞬时。直连分支在 `conn.request` 时才建立连接，TCP 建连和 TLS 失败都在这里被接住，同样按 `_transient` 判断。

**重试**（`run_checks`，`launchgate.py:157-158`）：两项的 lambda 改为经 `_retry_once(fn)` 调用：

```python
def _retry_once(step):
    # 中转线路偶发丢新建连接（2026-12-13 实测约 3%），只对瞬时失败再试一次；国家不符、证书错误等立即失败。
    try:
        return step()
    except CheckFailure as first:
        if first.kind != "transient":
            raise
        try:
            return "{}; passed on retry after: {}".format(step(), first)
        except CheckFailure as second:
            raise CheckFailure("{} (retried once; first attempt: {})".format(second, first), second.kind)
```

- 通过时 detail 带上第一次的失败原因，`netcheck NAME` 逐项输出里能看到；`gate()` 的 passed 行不受影响（它不打印 detail）。
- 第二次还失败，失败说明里带上第一次的原因。
- `elapsed_ms` 照旧统计整项耗时（含重试）。
- `proxy-country` 依赖的线路 `line()` 已缓存（`:139-150`），重试不会重读 settings.json。

### 5.2 接口变更

- 退出码、检查项名称、配置字段都不变。
- `netcheck NAME` 的逐项输出与启动失败时的说明文字会多出 `passed on retry after: ...` 和 `(retried once; first attempt: ...)` 两种后缀。这是给人看的文字，没有程序按它解析（`grep -rn "detail" src/` 只用于打印）。
- `CheckFailure.kind` 多出取值 `transient`。现有唯一按 kind 分支的消费方是 clashfind（只看 `read_clash_state` 抛出的 kind），国家检查不会进到那里，不受影响。

## 6. 备选方案与决策

- 重试前等 1 秒：失败原因是新连接偶发丢失，等不等结果一样，还会多耗时，所以不等。
- 所有失败都重试：国家不符、证书错误重试也没用，还会让真问题的报错晚一倍，所以不采用。
- 超时也重试：长期封锁的常见表现就是超时，会让拒绝晚一倍（最坏多出若干个 8 秒）；实测的偶发失败没有一次是超时，所以不重试超时。
- 允许配置重试次数：需求只说“加一次”，按最小改动不做。

## 7. 影响分析

- **正向调用链**：`run_checks` 由 `gate()`（`launchgate.py:174`，被 `cli.py:1508` 的 `_net_gate` 用于所有启动路径：`cli.py:1293/1411/1441/1481/1532`）和 `netcheck NAME` 逐项诊断（`cmd_netcheck_show`，`cli.py:1543-1562`）调用。两条路径都会自动带上重试。
- **启动耗时**：正常路径不变。遇到“被断开”时多一次 trace，以前那种情况会直接拒绝。
- **长期性失败**：直连被长期封锁、表现为超时的，不重试，拒绝时间不变；表现为 RST 的会重试一次，RST 很快返回，拒绝只晚几十毫秒到一次往返。代理 502/503/504 会重试一次，拒绝约晚一次 CONNECT 往返。这些代价可接受（§6）。
- **误判风险**：瞬时失败只认“连接被对方断开”这类异常（超时不算），国家不符、证书错误照旧立即拒绝，不会把真问题放过去。安全边界没有放宽：第二次的 loc 照样必须等于设定国家。
- **Ctrl-C**：`KeyboardInterrupt` 不是 `CheckFailure`，`_retry_once` 不接它，照旧由调用方转成 130。
- **测试替身**：`tests/test_launchgate.py` 的 TraceServer / ProxyServer 要能控制“前 N 次连接直接断开”，以便构造重试场景。

## 8. 回归测试

测试替身改造（`tests/test_launchgate.py`）：现有 TraceServer 把监听 socket 整个包成 TLS（`:85-87`），握手在 accept 里完成，`count` 只在 `do_GET` 里加（`:62-64`），插不进“握手前断开”，也数不到握手失败的连接。改为重写 `get_request`：accept 原始 socket，先给连接计数（新增 `connections`，`do_GET` 里原有的 `count` 保留，现有断言 `:426`、`:1125`、`:1293` 含义不变），再按开关处理前 N 个连接——`drop` 直接 close；`reset` 设 `SO_LINGER(1,0)` 后 close（RST）；`hang` 收下连接、不回任何数据，存进列表，在 `stop()` 里逐个关闭——被处理掉的连接在 `get_request` 里抛 OSError，让 socketserver 跳过；其余连接逐个包 TLS 交给 HTTP 处理。drop / reset 在关闭 socket 后主动 `raise OSError(...)`；包 TLS 时握手失败（第 6 条证书失败）先关闭原始 socket 再抛出，避免全量测试出现 ResourceWarning。

用例配置：直连与经代理两项默认都打到同一个 trace 端口（ProxyServer 把隧道接到 CONNECT 目标，`:146-148`、`:409`），且 `run_checks` 先跑 direct-country 再跑 proxy-country（`launchgate.py:157-158`）。为避免计数混在一起：

- 只测直连的用例（第 1、2、4、5、6、10 条）账号设 level strict、不配代理：proxy-country 因 `no proxy in effect`（`launchgate.py:272-274`）失败、不连 trace，计数只来自直连；必须经 `run_checks` 调用，不能直接调 `_check_country`（会绕过 `_retry_once`，第 1、2、4 条验不到重试）；
- 经代理的用例（第 3、7、8、9 条）照现有 `:418-426` 的写法，让 `proxy.server.redirect` 指向专用的第二个 TraceServer，drop 与计数都在第二个上做，按检查项（`result.item`）分别断言。

1. 直连，第 1 个连接 drop、第 2 个正常：`direct-country` 通过，detail 含 `passed on retry after`，`connections == 2`。
2. 直连，第 1 个连接 reset：同上通过，`connections == 2`。
3. 经代理（代理回 CONNECT 200 后，第二个 TraceServer drop 第 1 个连接，模拟 mihomo 拨号失败）：`proxy-country` 通过，`len(targets) == 2`，第二个 TraceServer `connections == 2`。
4. 直连，连续两次 drop：失败，说明含 `retried once; first attempt`，`connections == 2`。
5. 直连，loc 不符：`connections == 1`，立即失败。
6. 直连，证书校验失败（不加载测试 CA）：`connections == 1`，立即失败（握手失败的连接也被计数）。
7. 经代理，代理回 407：`len(targets) == 1`，不重试。
8. 经代理，本机代理端口不通：给 `_open_via_proxy` 计调用次数（mock 包一层计数），为 1，不重试。
9. 经代理，代理回 502（现有 `test_strict_proxy_replies` 的 502 子测试，`:448-456`）：行为变化，改断言为重试一次，`len(targets) == 2`，说明含 `retried once`。
10. 直连，超时不重试：主 TraceServer 用 `hang` 模式，`mock.patch.object(launchgate, "TRACE_TIMEOUT_SEC", 0.3)`（同进程调用，`TRACE_TIMEOUT_SEC` 在调用时按模块全局名取值，`launchgate.py:325/335/371`），失败说明含 `timed out`、不含 `retried once`，`connections == 1`。
11. 原有 `ChecksTest`、`ConfigTest` 全部照过；全量 `python3 -m unittest` 通过。

上线后在本机复测：`multi-claude netgate <账号>` 连跑 20 次，0 次被拒（放行率）；`multi-claude netcheck <账号>` 连跑 20 次，偶尔能看到 `passed on retry after`（诊断显示）。

## 9. 日志 / 观测点

- `multi-claude netcheck NAME` 每项一行。重试通过时 detail 以 `passed on retry after: <第一次原因>` 结尾，说明这次碰上了线路丢连接。
- 启动被拒时，stderr 的失败说明里带 `(retried once; first attempt: ...)`。

> 2026-12-18 注记：两次都失败时的写法已改为 `; retried once, failed the same way`（两次失败类别相同）或 `; retried once, first attempt: ...`（类别不同），见 `docs/feature/feature-netgate-readable.md` §5.1.2。
- 启动通过的 `network check passed ... (N ms)` 行格式不变，N 会包含重试的耗时。

## 附：修订说明

第 1 轮评审（0 高 3 中 3 低）后的修订：

- D1：逐项打印 detail 的诊断命令改为 `netcheck NAME`；`netgate` 只用于统计放行率（§2、§5、§7、§8、§9）。
- D2：改为不重试超时类失败，只重试“连接被断开”，这样长期封锁（超时）时拒绝时间不变；改正 §3 的耗时说法（8 秒是每次 socket 操作各自的超时）；§6、§7 补了相应说明。
- D3：§8 重写测试替身方案（计连接数，前 N 个连接 drop / reset），按连接数或 CONNECT 次数断言；第 6、8 条写明观测手段。
- D4：§8 补上 502 重试一次的用例；§5.1 写明“非 http 代理连上即关”这一已接受的边角情况。
- D5：§5.1 写明判断顺序，先瞬时子类，再其它 SSLError。
- D6：§1、§3 补上 3.8–3.14 的实测异常类，含 3.8 + OpenSSL3 抛的 `SSLZeroReturnError`。

第 2 轮评审（0 高 2 中 2 低）后的修订：

- D7：§2 目标 1、§4 README 一行、§7 误判风险中残留的“超时也重试”说法，统一改为只重试“连接被对方断开”。
- D8：§8 写明用例配置，只测直连的不配代理；经代理的改用第二个 TraceServer，按检查项分别断言。
- D9：替身加上 `hang` 模式，`stop()` 时清理；第 10 条断言写全。
- D10：§5.1 的隧道锚点改为 `netcheck.py:488-491`，并说明 `:486-487` 的超时先被单独接住。

第 3 轮评审结论：收敛（0 高 0 中 2 低），两条低级问题已一并修订：

- D11：直连用例写明设 strict、不配代理，并且必须经 `run_checks` 调用。
- D12：替身被处理掉的连接先关 socket 再抛错，握手失败时也先关闭原始 socket。
