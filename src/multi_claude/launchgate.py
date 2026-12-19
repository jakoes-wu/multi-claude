"""启动前网络检查（方案 docs/feature/feature-launch-gate.md）。

职责：按账号设置检查 Claude 实际会用的代理端口、出口国家与 Clash 状态，决定是否放行这一次 Claude 启动。
只读网络状态，不改任何配置；不缓存结果，每次启动重新检查。

“实际代理”与 `doctor --network` 同一算法（netcheck.account_route_env / parse_proxy / route）：启动命令的
代理设置，再按 Claude Code 的规则用账号 settings.json 的 env 覆盖。不模拟 --settings、托管设置与项目级设置。

局限（方案 §2）：只在启动那一刻检查一次；Claude 桌面版、VS Code 插件与直接运行的 `claude` 不经过本检查。
本模块不能、也不声称能防止运行中改走直连。

只用标准库：直连请求用 http.client（它不读环境变量代理，直连因此真的不走代理）；经代理时自己建 CONNECT 隧道。
本模块只在账号开启检查时才被导入（cli._launchgate），未开启的账号启动时不加载本模块。
"""

import http.client
import io
import json
import os
import socket
import ssl
import sys
import threading
import time
import urllib.parse
from typing import Callable, List, NamedTuple, Optional, Tuple

from .i18n import _, display_width, pad
from . import __version__, netcheck, platform
from .config import NETCHECK_SKIP_ENV, PIPE_PREFIX, Account, Config

# 查出口国家的地址（用户 2026-11-05 拍板）：Claude 的接口域名上的 Cloudflare 诊断页，响应是 key=value 行。
TRACE_HOST = "api.anthropic.com"
TRACE_PORT = 443
TRACE_PATH = "/cdn-cgi/trace"
# 单位：秒。端口与 Clash 都在本机，3 s 足够；trace 要出国际网络，单次连接 / 读写给 8 s。
PORT_TIMEOUT_SEC = 3
TRACE_TIMEOUT_SEC = 8
CLASH_TIMEOUT_SEC = 3
# trace 响应正常不到 1 KB；读满上限仍找不到 loc 就判失败，防止对方返回大文件。
MAX_RESPONSE_BYTES = 64 * 1024

# 跳过变量：值（去掉首尾空白后）为 "1" 时本次跳过并提示一行；其它值视为未设置。
SKIP_ENV = NETCHECK_SKIP_ENV
SKIP_PRINT = "1"
# 测试钩子（只在 MULTI_CLAUDE_TEST_MODE=1 时生效）：trace 目标改为本地假服务器 HOST:PORT；TLS 校验改用指定的 CA 文件。
TEST_TRACE_ENV = "MULTI_CLAUDE_TEST_TRACE"
TEST_CA_ENV = "MULTI_CLAUDE_TEST_CA"

ITEM_CLASH = "clash"
ITEM_PORT = "proxy-port"
ITEM_DIRECT = "direct-country"
ITEM_PROXY = "proxy-country"

# CheckFailure.kind：查国家时连接被对方中途断开，可以立即重试一次（见 _retry_once）。
KIND_TRANSIENT = "transient"
# 代理回这些状态码表示它连上游失败（网关类错误），与连接被断同属线路瞬时问题。
_TRANSIENT_PROXY_STATUS = (502, 503, 504)
# 3.8/3.9 上 socket.timeout 与 TimeoutError 是两个类，3.10 起才是别名，两个都要接。
_TIMEOUTS = (socket.timeout, TimeoutError)

# CheckFailure.reason：失败类别，只用来挑选失败提示里的“可能原因 / 怎么修”（hint_lines），
# 不参与放行与重试判定（那些只看 ok 与 kind）。方案 docs/feature/feature-netgate-readable.md §5.1.1。
REASON_SETTING = "setting"  # 代理设置本身有问题，消息里已写明怎么改，不另给提示
REASON_PORT = "port"  # 代理端口连不上（TCP 建连失败）
REASON_CUT = "cut"  # 连接被对方中途断开，或代理回 502/503/504；与 kind=transient 同一判定
REASON_TIMEOUT = "timeout"
REASON_COUNTRY = "country"
REASON_CERT = "cert"
REASON_DNS = "dns"
REASON_PROXY = "proxy"  # 代理拒绝建隧道：407、回包不像 http 代理、其它 CONNECT 状态码
REASON_ANSWER = "answer"  # trace 回了非 200 或没有 loc
REASON_NETWORK = "network"  # 其余网络错误，含不设代理那一项直连被拒
REASON_CLASH_UNSET = "clash-unset"
REASON_CLASH_UNREACHABLE = "clash-unreachable"
REASON_CLASH_AUTH = "clash-auth"
REASON_CLASH_SECRET = "clash-secret"
REASON_CLASH_BAD = "clash-bad"
REASON_TUN_OFF = "tun-off"
REASON_MODE_GLOBAL = "mode-global"
REASON_MODE_DIRECT = "mode-direct"


class CheckResult(NamedTuple):
    """一项检查的结果；detail 是给人看的说明（失败时含错误分类），不含代理密码与 Clash secret。

    reason：失败时的类别（REASON_*），通过时为空串。
    tun：只对不设代理那一项有意义——本次 Clash 检查通过时读到的 TUN 开关；没开 Clash 检查或它没通过时为 None
    （此时不知道不设代理的请求实际走哪，提示里既不能写成“经 TUN”，也不能写成“直连”）。
    """

    item: str
    ok: bool
    detail: str
    elapsed_ms: int
    reason: str = ""
    tun: Optional[bool] = None


class CheckFailure(Exception):
    """检查项未通过；消息即对外的失败说明。

    kind 是失败类别，只有 Clash 接口读取设置（read_clash_state）：unreachable 连不上 / 超时，auth 被拒（401），
    http 其它非 200，not-clash 回包不像 mihomo，other 其它。自动查找（clashfind）按 kind 写每个候选的结果说明，
    不靠匹配文字。查出口国家（_check_country）另用 transient：连接被对方中途断开，run_checks 会对它重试一次
    （见 _transient）。
    reason 是给用户看的失败类别（REASON_*），只决定失败提示里的“可能原因 / 怎么修”；改 reason 不影响放行与重试。
    """

    def __init__(self, message: str, kind: str = "other", reason: str = "") -> None:
        super().__init__(message)
        self.kind = kind
        self.reason = reason


class _Line(NamedTuple):
    """Claude 访问 api.anthropic.com 实际走的线路。"""

    proxy: "netcheck.Proxy"
    env: dict
    # 请求不发往 api.anthropic.com 时的去向说明（ANTHROPIC_BASE_URL 主机名或云厂商名），否则 None
    endpoint: Optional[str]


def skip_mode() -> bool:
    """跳过变量是否为 1。先 strip()：cmd 的 `set X=1 && …` 会把 && 前的空格算进值里。"""
    return os.environ.get(SKIP_ENV, "").strip() == SKIP_PRINT


def scope_text(account: Account) -> str:
    """提示行括号里的检查范围：basic / `strict, 国家`，开了 Clash 再加一段；只开 Clash 时只有这一段。

    Clash 段：两项都开写 `clash`，只开一项写 `clash tun` / `clash global`。
    """
    check = account.net_check
    parts = []
    if check.level == "basic":
        parts.append("basic")
    elif check.level == "strict":
        parts.extend(["strict", check.country])
    if check.clash_tun and check.clash_global:
        parts.append("clash")
    elif check.clash_tun:
        parts.append("clash tun")  # i18n: keep
    elif check.clash_global:
        parts.append("clash global")  # i18n: keep
    return ", ".join(parts)


def endpoint_note(config: Config, account: Account) -> str:
    """请求不发往 api.anthropic.com 的账号，在通过行 / 失败行末尾附的一句；其它情况返回空串。

    只在检查代理（basic / strict）时附：只开 Clash 时没有按 api.anthropic.com 检查任何东西。
    """
    if account.net_check.level not in ("basic", "strict"):
        return ""
    path = netcheck.settings_path(config, account)
    env, _unused, _unused = netcheck.account_route_env(config, account, os.environ, path)
    place = netcheck.custom_endpoint(env)
    if not place:
        return ""
    return _("; requests go to {}; checked {} only").format(place, TRACE_HOST)


def run_checks(config: Config, account: Account, stop_on_failure: bool) -> List[CheckResult]:
    """按 clash → proxy-port → direct-country → proxy-country 的顺序检查账号开启的项。

    stop_on_failure=True 用于放行判断：第一项失败就停，失败时尽快拒绝启动；
    `netcheck NAME` 诊断用 False，逐项列出全部结果。
    两项查出口国家在“连接被对方中途断开”（kind=transient）时立即重试一次，其余失败不重试（_retry_once）；
    clash、proxy-port 只连本机，不重试。
    经代理查国家依赖 proxy-port 求出的线路；线路求不出（proxy-port 失败在第 0–3 条）时，proxy-country 记同一原因。
    """
    check = account.net_check
    state = {}  # type: dict

    def line() -> _Line:
        # 只算一次：proxy-port 与 proxy-country 用同一条线路，避免两次读 settings.json 之间文件被改导致不一致。
        if "line" not in state:
            try:
                state["line"] = _effective_line(config, account)
            except CheckFailure as exc:
                state["line"] = exc
        value = state["line"]
        if isinstance(value, CheckFailure):
            # 每次抛新异常（同一个异常对象不能在两项里各抛一次），类别原样带上，提示才与 proxy-port 一致。
            raise CheckFailure(str(value), value.kind, value.reason)
        return value

    # Clash 检查全部通过时由 _check_clash 写入 "tun"；不设代理那一项靠它决定提示里怎么说这条线路。
    clash_state = {}  # type: dict
    steps = []
    if check.clash:
        steps.append((ITEM_CLASH, lambda: _check_clash(config, check.clash_tun, check.clash_global, clash_state)))
    if check.level in ("basic", "strict"):
        steps.append((ITEM_PORT, lambda: _check_port(line())))
    if check.level == "strict":
        steps.append((ITEM_DIRECT, lambda: _retry_once(lambda: _check_country(None, None, check.country))))
        steps.append((ITEM_PROXY, lambda: _retry_once(
            lambda: _check_country(line().proxy, line().env, check.country))))
    results = []
    for item, step in steps:
        start = time.monotonic()
        reason = ""
        try:
            detail = step()
            ok = True
        except CheckFailure as exc:
            detail = str(exc)
            ok = False
            reason = exc.reason
        tun = clash_state.get("tun") if item == ITEM_DIRECT else None
        results.append(CheckResult(item, ok, detail, int((time.monotonic() - start) * 1000), reason, tun))
        if not ok and stop_on_failure:
            break
    return results


def _retry_once(step: Callable[[], str]) -> str:
    """执行一项查国家的检查；第一次以 transient 失败时立即再试一次。

    2026-12-13 实测：本机所有线路共用的第一跳中转机偶发丢新建连接（约 3%），mihomo 已回 CONNECT 200
    或 TUN 已接下连接后才拨号，拨不通就断开，客户端看到的是握手读到 EOF。重来一次即可通过。
    超时、国家不符、证书错误等不是 transient，立即失败：重试对它们没用，只会让真问题的拒绝晚一倍。
    不等待直接重试：失败来自新建连接偶发丢失，不是对方限流。
    通过时 detail 末尾带上第一次的原因（`netcheck NAME` 能看到）。两次都失败时：失败类别（reason）相同只写一句
    “failed the same way”，不同才带上第一次的原因，免得同一段报错在提示里重复两遍。按类别而不按文字比：
    同一种断开在两次里可能抛出不同的异常类（Python 3.8 实测一次 SSLZeroReturnError、一次 ConnectionResetError），
    对用户是同一回事。
    """
    try:
        return step()
    except CheckFailure as first:
        if first.kind != KIND_TRANSIENT:
            raise
        try:
            detail = step()
        except CheckFailure as second:
            if second.reason == first.reason:
                message = _("{}; retried once, failed the same way").format(second)
            else:
                message = _("{}; retried once, first attempt: {}").format(second, first)
            raise CheckFailure(message, second.kind, second.reason)
        return _("{}; passed on retry after: {}").format(detail, first)


def gate(config: Config, account: Account, hint: str) -> Optional[str]:
    """启动前的放行判断：返回 None 表示放行，否则返回拒绝说明（多行，调用方打印到 stderr 并退出 5）。

    未开启检查 → 直接放行，不读跳过变量。跳过变量为 1 → 放行并提示一行，同时从 os.environ 删掉它：
    在 Python 里启动 Claude 的路径不让 Claude 继承“跳过”（调用方另从已算好的子进程环境里删）。
    通过时向 stderr 打一行“passed”。hint 是用户本次运行的命令，用于拼出“本次跳过”的写法。
    KeyboardInterrupt 不在这里处理，由调用方转成退出码 130。
    """
    if not account.net_check.active:
        return None
    if skip_mode():
        os.environ.pop(SKIP_ENV, None)
        _print_stderr(_("multi-claude: network check skipped for this run ({}=1)").format(SKIP_ENV))
        return None
    start = time.monotonic()
    results = run_checks(config, account, stop_on_failure=True)
    note = _safe_endpoint_note(config, account)
    failed = [result for result in results if not result.ok]
    if not failed:
        _print_stderr(_("multi-claude: network check passed for account {} ({}; {} ms){}").format(
            account.name, scope_text(account), int((time.monotonic() - start) * 1000), note))
        return None
    return failure_text(account, results, hint, note)


def _safe_endpoint_note(config: Config, account: Account) -> str:
    # 附注只是提示，求它出错（如 settings.json 读不出，proxy-port 已报）不能影响放行判断本身。
    try:
        return endpoint_note(config, account)
    except Exception:
        return ""


def _short_row(label: str, text: str) -> str:
    """失败提示里短标签那一组的一行：两格缩进，标签补到 10 个显示宽度，再空一格接正文（正文都从第 13 格起）。

    按显示宽度补而不是 str.format 的 {:<10}：中文标签每字占两格，按字数补会让正文错位。英文下与原来逐字相同。"""
    return "  " + pad(label, 10) + " " + text


def hint_label(key: str) -> str:
    """hint_lines 给出的键（likely / fix）的显示标签，带冒号；启动被拒提示与 netcheck NAME 共用。"""
    return {"likely": _("likely:"), "fix": _("fix:")}.get(key, key + ":")


def failure_text(account: Account, results: List[CheckResult], hint: str, note: str = "") -> str:
    """拼出检查不通过时给用户看的多行说明（方案 feature-netgate-readable §5.1.3）。

    第一行直说 Claude Code 没有启动及账号、检查范围；然后是失败项与原因、可能原因与修法（hint_lines）、
    逐项诊断命令、已通过的项（Clash 一项注明只核了设置）、本次跳过的写法（标“不建议”，Windows 给
    PowerShell 与 cmd 两种）和关闭检查的命令。首行保留 “network check failed”：README 让用户按它在 stderr 里
    区分本检查与 Claude Code 自己的退出码 5。results 里至少要有一个失败项。"""
    failed = [result for result in results if not result.ok][0]
    # 前缀不进翻译：[multi-claude] / multi-claude: 在任何语言下都保持原样，便于在 stderr 里认出本工具
    lines = ["multi-claude: " + _("Claude Code was not started: network check failed for account {} ({}){}").format(
        account.name, scope_text(account), note)]
    lines.append(_short_row(_("failed:"), _("{}: {} ({} ms)").format(item_label(failed.item, failed.tun),
                                                                   failed.detail, failed.elapsed_ms)))
    for key, text in hint_lines(failed, account):
        lines.append(_short_row(hint_label(key), text))
    lines.append(_short_row(_("check all:"), "multi-claude netcheck {}".format(account.name)))
    passed = [_passed_label(result) for result in results if result.ok]
    if passed:
        lines.append(_short_row(_("passed:"), ", ".join(passed)))
    if platform.IS_WINDOWS:
        # 两种写法上下对齐：标签补到两者中较宽者的显示宽度，命令从同一列开始，方便复制
        powershell = _("skip once (not recommended, PowerShell):")
        cmd = _("skip once (not recommended, cmd):")
        width = max(display_width(powershell), display_width(cmd))
        lines.append("  " + pad(powershell, width) + " " + "try {{ $env:{0}=1; {1} }} finally "  # i18n: keep
                     "{{ Remove-Item Env:{0} }}".format(SKIP_ENV, hint))  # i18n: keep
        lines.append("  " + pad(cmd, width) + " " + 'cmd /c "set {}=1&& {}"'.format(SKIP_ENV, hint))  # i18n: keep
    else:
        lines.append("  " + _("skip once (not recommended):") + " " + "{}=1 {}".format(SKIP_ENV, hint))
    turn_off = "multi-claude netcheck {} off".format(account.name)
    if account.net_check.clash:
        turn_off += " --clash off"  # i18n: keep
    lines.append(_short_row(_("turn off:"), turn_off))
    return "\n".join(lines)


# Clash 检查只读控制接口的设置（TUN、模式），不经节点发任何请求；通过不代表节点能用。
CLASH_NOT_TESTED = _("the node itself is not tested")
# 开着 TUN 时，rule 模式下 api.anthropic.com 也可能命中 DIRECT 规则、从本机直接出去，不经节点。
_RULE_NOTE = _(" (in rule mode, api.anthropic.com may also match a DIRECT rule)")


def item_label(item: str, tun: Optional[bool] = None) -> str:
    """检查项的显示名。不设代理那一项按 tun 三态写：只陈述读到的 TUN 开关，不写成 direct（开着 TUN 时
    这些请求通常经 TUN 进了 Clash），也不断言一定经 TUN（Clash 的自动路由关着时请求可能不进 TUN）；
    不知道 TUN 状态时只说“不设代理”。"""
    if item == ITEM_CLASH:
        return _("Clash settings")
    if item == ITEM_PORT:
        return _("proxy port")
    if item == ITEM_PROXY:
        return _("exit country through the proxy")
    if item == ITEM_DIRECT:
        label = _("exit country of requests without a proxy")
        if tun is True:
            return label + _(" (Clash TUN is on)")
        if tun is False:
            return label + _(" (Clash TUN is off)")
        return label
    return item


def check_detail(result: CheckResult) -> str:
    """逐项列出时的说明：通过的 Clash 一项补一句“不核节点”，免得与“节点不通”的失败看似矛盾。"""
    if result.ok and result.item == ITEM_CLASH:
        return "{}; {}".format(result.detail, CLASH_NOT_TESTED)
    return result.detail


def _passed_label(result: CheckResult) -> str:
    if result.item == ITEM_CLASH:
        return "{} ({})".format(item_label(result.item), check_detail(result))
    return item_label(result.item, result.tun)


def hint_lines(result: CheckResult, account: Account) -> List[Tuple[str, str]]:
    """按失败类别给出 [("likely", 可能原因), ("fix", 怎么修)]；不需要时返回空列表（方案 §5.1.4）。

    这是按类别给的常见情况，不是诊断结论，所以措辞用 likely，并总在后面附逐项诊断命令。
    只用 result 与账号设置，不读 config，也不联网。断开、超时、国家不符、回包异常按线路分三档：
    经节点（经代理那一项，或 TUN 开着时不设代理那一项）、本机网络（TUN 关着）、不明（没开 Clash 检查）。
    “换节点”这类 Clash 专属的说法只在账号开了 Clash 检查时出现：没开时代理不一定是 Clash。
    """
    reason = result.reason
    name = account.name
    country = account.net_check.country
    has_clash = account.net_check.clash
    if result.item == ITEM_PROXY or result.tun is True:
        path = "node"
    elif result.tun is False:
        path = "own"
    else:
        path = "unknown"
    if has_clash:
        node, switch = _("the Clash node in use"), _("switch Clash to another node")
    else:
        node, switch = _("the proxy's upstream server"), _("switch the proxy to another server")
    rule_note = _RULE_NOTE if result.item == ITEM_DIRECT and result.tun is True else ""

    likely = fix = ""
    if reason == REASON_PORT:
        # 代理主机名解析失败（gaierror）也归在这里：detail 已写 DNS lookup failed，likely 一并提到。
        likely = (_("Clash or the proxy is not running, it listens on another port, or its host name cannot be "
                    "resolved") if has_clash
                  else _("the proxy is not running, it listens on another port, or its host name cannot be resolved"))
        fix = (_("start it, or correct the proxy shown above: multi-claude proxy {} PORT, "
                 "or the env block of the account's settings.json").format(name))
    elif reason == REASON_CUT:
        likely, fix = {
            "node": (_("{} is down, or the line to it is dropping connections").format(node),
                     _("{}, or wait a minute and try again").format(switch)),
            "own": (_("your network dropped the connection"),
                    _("try again; if it keeps failing, check the network")),
            "unknown": (_("the connection was dropped on the way (by your network, or by the TUN / VPN node "
                          "it goes through)"),
                        _("if a TUN / VPN is on, switch its node; otherwise check the network, then try again")),
        }[path]
    elif reason == REASON_TIMEOUT:
        likely, fix = {
            "node": (_("{} is too slow or not reachable").format(node), switch),
            "own": (_("your network is slow or blocks direct connections to {}").format(TRACE_HOST),
                    _("turn on Clash TUN so this traffic goes through a node, or check the network")),
            "unknown": (_("the network on the way (or the TUN / VPN node it goes through) is slow or blocked"),
                        _("check the TUN / VPN node, or the network")),
        }[path]
    elif reason == REASON_COUNTRY:
        node_fix = _("switch to a node in {}").format(country)
        if has_clash and result.item == ITEM_PROXY:
            node_fix += _(" (in rule mode, check which rule {} matches)").format(TRACE_HOST)
        likely, fix = {
            "node": (_("{} does not exit in {}").format(node, country), node_fix),
            "own": (_("requests without a proxy leave from your own network, not through a node in {}").format(
                country), _("turn on Clash TUN with a node in {}").format(country)),
            "unknown": (_("requests without a proxy do not leave from {}: TUN / VPN is off, or uses a node "
                          "elsewhere").format(country), _("turn on TUN / VPN with a node in {}").format(country)),
        }[path]
    elif reason == REASON_CERT:
        likely = (_("something on the way replaces HTTPS certificates (a company proxy, security software), "
                    "or Python cannot find the system CA certificates"))
        # NODE_EXTRA_CA_CERTS 只在经代理那一项加载（_tls_context 收到 env 时），不设代理那一项用不上它。
        if result.item == ITEM_PROXY:
            fix = (_("if the proxy replaces certificates, set NODE_EXTRA_CA_CERTS (in the terminal or the "
                     "account's settings.json env) to its CA file; with python.org Python on macOS, run "
                     "\"Install Certificates.command\""))
        else:
            fix = (_("with python.org Python on macOS, run \"Install Certificates.command\" "
                     "(NODE_EXTRA_CA_CERTS is not used for requests without a proxy)"))
    elif reason == REASON_DNS:
        likely = _("{} cannot be resolved: the network is down or DNS is blocked").format(TRACE_HOST)
        # 只有确实经 TUN 进 Clash 的那项（不设代理且 TUN 开）才由 Clash 的 DNS 解析，才提 Clash 的 DNS 设置。
        fix = (_("check the network connection and the DNS settings of Clash") if result.tun is True
               else _("check the network connection and DNS"))
    elif reason == REASON_PROXY:
        likely, fix = _("the proxy refused to open the connection"), _("check the proxy shown above and its logs")
    elif reason == REASON_ANSWER:
        likely = (_("{} gave an unexpected answer (blocked, rate-limited, or answered by something on the "
                    "way)").format(TRACE_HOST))
        fix = _("{}, or try again later").format(switch) if path == "node" else _("try again later")
    elif reason == REASON_NETWORK:
        likely, fix = _("a network error on the way"), _("check the network, then run the check again")
    elif reason == REASON_CLASH_UNSET:
        likely, fix = _("no Clash controller is set"), "multi-claude clash-api auto"
    elif reason == REASON_CLASH_UNREACHABLE:
        likely = _("Clash is not running, or its controller moved to another address")
        fix = _("start Clash, then run: multi-claude clash-api auto")
    elif reason == REASON_CLASH_AUTH:
        likely = _("the controller needs a secret, and the saved one is missing or wrong")
        fix = "multi-claude clash-api ADDRESS --secret-stdin"
    elif reason == REASON_CLASH_SECRET:
        likely = _("the saved secret has characters that cannot be sent in a request")
        fix = _("set it again: multi-claude clash-api ADDRESS --secret-stdin")
    elif reason == REASON_CLASH_BAD:
        likely = _("the saved address does not answer like a Clash / mihomo controller")
        fix = "multi-claude clash-api auto"
    elif reason == REASON_TUN_OFF:
        likely, fix = _("TUN mode is off in Clash"), _("turn on TUN mode in Clash")
    elif reason == REASON_MODE_GLOBAL:
        likely, fix = _("Clash is not in global mode"), _("switch Clash to global mode")
    elif reason == REASON_MODE_DIRECT:
        likely = _("Clash is in direct mode, so TUN passes traffic out without a node")
        fix = _("switch Clash to rule or global mode")
    if not likely:
        # setting：消息本身已写明怎么改；未知类别也不编造提示。
        return []
    if reason in (REASON_CUT, REASON_TIMEOUT, REASON_COUNTRY):
        likely += rule_note
    return [("likely", likely), ("fix", fix)]


def _print_stderr(message: str) -> None:
    """提示写 stderr：stdout 可能被调用方当作 Claude 的输出读取（如 `claude-work -p … > out`）。"""
    sys.stderr.write(message + "\n")
    sys.stderr.flush()


# ---------------------------------------------------------------- 实际线路


def proxy_label(proxy: "netcheck.Proxy") -> str:
    """代理的对外写法：只含 scheme、主机端口、变量名与来源，不含用户名密码。"""
    return _("{}://{} from {} ({})").format(proxy.scheme, netcheck.authority(proxy.host, proxy.port),
                                         proxy.variable, proxy.source)


def setting_warning(config: Config, account: Account) -> Optional[str]:
    """设置检查时的提醒：此刻算出的实际代理会让启动被拒时，返回一句说明；否则返回 None。

    只提醒、不拒绝设置（方案 §5.1.5）：实际代理可能来自终端或 settings.json，要到启动时才能定。
    """
    if account.net_check.level not in ("basic", "strict"):
        return None
    try:
        line = _effective_line(config, account)
    except CheckFailure as exc:
        return _("launches of {} will be refused unless this changes: {}").format(account.name, exc)
    if account.net_check.level == "strict" and line.proxy.scheme != "http":
        return (_("the strict check needs an http:// proxy, but {} uses {}; launches of {} will be refused").format(
            account.name, proxy_label(line.proxy), account.name))
    return None


def _effective_line(config: Config, account: Account) -> _Line:
    """按方案 §3 判定规则第 0–3 条求 Claude 访问 api.anthropic.com 实际走的代理；不满足时抛 CheckFailure。"""
    path = netcheck.settings_path(config, account)
    env, sources, unreadable = netcheck.account_route_env(config, account, os.environ, path)
    if unreadable:
        # 放行判断不能忽略这份设置：它可能把代理改到别处，忽略就可能放过 Claude 实际会走的线路。
        raise CheckFailure(_("cannot read {} (not valid JSON, or env is not an object); fix it so the check "
                             "knows which proxy Claude uses").format(path), reason=REASON_SETTING)
    parsed = netcheck.parse_proxy(env, sources)
    if parsed is None:
        raise CheckFailure(_("no proxy in effect: the proxy setting of {} is {}, and neither the terminal nor {} "
                             "sets HTTPS_PROXY / HTTP_PROXY; set one with `multi-claude proxy {} <port>`").format(
                               account.name, account.proxy, path, account.name), reason=REASON_SETTING)
    if not isinstance(parsed, netcheck.Proxy):
        code, label = parsed
        if code == "unsupported_socks":
            raise CheckFailure(_("{} is a SOCKS proxy, which Claude Code does not support; use an http proxy").format(
                label), reason=REASON_SETTING)
        raise CheckFailure(_("{} is not a valid proxy URL and Claude Code will fail to start; "
                             "use http://host:port").format(label), reason=REASON_SETTING)
    endpoint = netcheck.custom_endpoint(env)
    if endpoint is None and netcheck.route(parsed, env, TRACE_HOST).proxy is None:
        # Claude 对这个目标实际直连：代理端口通也没用。请求发往别处的账号不判这条：绕过一个它不访问的地址与它无关。
        raise CheckFailure(_("{} is bypassed by NO_PROXY, so Claude connects directly instead of through {}; "
                             "remove it from NO_PROXY").format(TRACE_HOST, proxy_label(parsed)), reason=REASON_SETTING)
    return _Line(parsed, env, endpoint)


# ---------------------------------------------------------------- 各检查项


def _check_port(line: _Line) -> str:
    proxy = line.proxy
    try:
        sock = socket.create_connection((proxy.host, proxy.port), PORT_TIMEOUT_SEC)
    except OSError as exc:
        raise CheckFailure(_("{} not reachable: {}").format(proxy_label(proxy), _classify(exc)), reason=REASON_PORT)
    sock.close()
    return _("{} reachable").format(proxy_label(proxy))


def _trace_target() -> Tuple[str, int]:
    override = platform.test_hook_value(TEST_TRACE_ENV)
    if override:
        host, _unused, port = override.rpartition(":")
        return host, int(port)
    return TRACE_HOST, TRACE_PORT


def _tls_context(env: Optional[dict]) -> ssl.SSLContext:
    """默认证书；测试时改用测试 CA。经代理时再加载 NODE_EXTRA_CA_CERTS（公司代理换证书的场景，
    Claude Code 也信任它）；文件读不出就不加载，与 doctor --network 的处理一致。"""
    context = ssl.create_default_context(cafile=platform.test_hook_value(TEST_CA_ENV) or None)
    extra = netcheck.env_value(env, "NODE_EXTRA_CA_CERTS") if env is not None else ""
    if extra and netcheck.usable_ca(extra):
        context.load_verify_locations(extra)
    return context


class _TunnelHTTPSConnection(http.client.HTTPSConnection):
    """在已建好的 TLS 连接上发请求：CONNECT 隧道与 TLS 由 _open_via_proxy 完成，这里只负责 HTTP。"""

    def __init__(self, host: str, port: int, sock: socket.socket) -> None:
        super().__init__(host, port, timeout=TRACE_TIMEOUT_SEC)
        self._ready = sock

    def connect(self) -> None:
        self.sock = self._ready


def _open_via_proxy(proxy: "netcheck.Proxy", host: str, port: int, context: ssl.SSLContext) -> socket.socket:
    """TCP 连代理 → CONNECT（带 Proxy-Authorization）→ 按目标主机名 TLS 握手；失败抛 CheckFailure。"""
    try:
        sock = socket.create_connection((proxy.host, proxy.port), TRACE_TIMEOUT_SEC)
    except OSError as exc:
        raise CheckFailure(_("{} not reachable: {}").format(proxy_label(proxy), _classify(exc)), reason=REASON_PORT)
    try:
        failure = netcheck.tunnel(sock, host, port, proxy.authorization)
        if failure is not None:
            raise CheckFailure(_tunnel_text(failure, proxy), _tunnel_kind(failure), _tunnel_reason(failure))
        try:
            return context.wrap_socket(sock, server_hostname=host)
        except OSError as exc:
            raise CheckFailure(_("{}, via {}").format(_classify(exc), proxy_label(proxy)), _failure_kind(exc),
                               _reason_of(exc))
    except BaseException:
        sock.close()
        raise


def _tunnel_text(failure: Tuple[str, Optional[int]], proxy: "netcheck.Proxy") -> str:
    code, status = failure
    via = proxy_label(proxy)
    if code == "proxy_auth":
        return _("the proxy {} asks for a user name and password (407)").format(via)
    if code == "proxy_upstream_timeout":
        return _("the proxy {} did not connect to {} in time").format(via, TRACE_HOST)
    if code == "proxy_bad_reply":
        return _("the proxy {} did not answer like an http proxy; check the port").format(via)
    if status is not None:
        return _("the proxy {} could not reach {} (CONNECT {})").format(via, TRACE_HOST, status)
    return _("the proxy {} closed the connection instead of reaching {}").format(via, TRACE_HOST)


def _tunnel_kind(failure: Tuple[str, Optional[int]]) -> str:
    """CONNECT 失败里只有“代理把连接断了”（netcheck._tunnel 的 OSError / 没收到数据，状态码 None）和
    代理连上游失败的 502/503/504 算 transient；代理超时（proxy_upstream_timeout）不算，理由见 _transient。"""
    code, status = failure
    if code == "proxy_upstream_failed" and (status is None or status in _TRANSIENT_PROXY_STATUS):
        return KIND_TRANSIENT
    return "other"


def _tunnel_reason(failure: Tuple[str, Optional[int]]) -> str:
    """CONNECT 失败的提示类别：与 _tunnel_kind 的 transient 判定一致的算“连接被断”，代理连上游超时算超时，
    其余（407、回包不像 http 代理、403 等状态码）算代理拒绝。"""
    if _tunnel_kind(failure) == KIND_TRANSIENT:
        return REASON_CUT
    if failure[0] == "proxy_upstream_timeout":
        return REASON_TIMEOUT
    return REASON_PROXY


def _check_country(proxy: Optional["netcheck.Proxy"], env: Optional[dict], country: str) -> str:
    """访问 trace 地址，要求 loc 等于 country。proxy 为 None 时不设代理（不读任何代理设置）。

    说明文字不写 “direct”：开着 Clash TUN 时不设代理的请求实际经 TUN 进了 Clash，项名（item_label）
    已说明是哪种请求；经代理时在末尾加 “, via <代理>”。
    """
    host, port = _trace_target()
    context = _tls_context(env)
    if proxy is None:
        via = ""
        conn = http.client.HTTPSConnection(host, port, timeout=TRACE_TIMEOUT_SEC, context=context)
    else:
        via = _(", via ") + proxy_label(proxy)
        if proxy.scheme != "http":
            # https:// 代理要 TLS 套 TLS，标准库做不到。
            raise CheckFailure(_("{}: {} proxies are not supported by the strict check; use an http:// proxy").format(
                proxy_label(proxy), proxy.scheme), reason=REASON_SETTING)
        conn = _TunnelHTTPSConnection(host, port, _open_via_proxy(proxy, host, port, context))
    try:
        try:
            conn.request("GET", TRACE_PATH, headers={
                "User-Agent": "multi-claude/" + __version__, "Connection": "close"})
            response = conn.getresponse()
            body = response.read(MAX_RESPONSE_BYTES)
        except (OSError, http.client.HTTPException) as exc:
            raise CheckFailure("{}{}".format(_classify(exc), via), _failure_kind(exc), _reason_of(exc))
    finally:
        conn.close()
    if response.status != 200:
        raise CheckFailure(_("{} returned HTTP {}{}").format(TRACE_HOST, response.status, via), reason=REASON_ANSWER)
    loc = parse_loc(body)
    if loc is None:
        raise CheckFailure(_("{} answered without a loc= line{}").format(TRACE_HOST, via), reason=REASON_ANSWER)
    if loc.upper() != country.upper():
        raise CheckFailure(_("exits in {}, expected {}{}").format(loc, country, via), reason=REASON_COUNTRY)
    return "loc={}{}".format(loc, via)


def parse_loc(body: bytes) -> Optional[str]:
    """从 trace 响应（逐行 key=value）里取 loc 的值。"""
    for line in body.decode("utf-8", "replace").splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() == "loc":
            return value.strip()
    return None


def _transient(exc: BaseException) -> bool:
    """底层异常是否属于“连接被对方中途断开”，即值得立即重试一次。

    实测（macOS，Python 3.8–3.14）握手被断时抛 SSLEOFError、ConnectionResetError（RST）、
    SSLZeroReturnError（3.8 + OpenSSL 3），RST 后客户端还在发送时是 BrokenPipeError；Windows 上可能是
    ConnectionAbortedError。SSLEOFError / SSLZeroReturnError 是 ssl.SSLError 的子类，
    必须在这里先认出来，其它 SSLError（含证书错误）不算。超时故意不算：直连被长期封锁最常见的表现就是超时，
    重试只会让拒绝晚一倍，而实测的偶发失败没有一次是超时。
    """
    if isinstance(exc, (ssl.SSLEOFError, ssl.SSLZeroReturnError)):
        return True
    if isinstance(exc, _TIMEOUTS):
        return False
    # RemoteDisconnected 是 ConnectionResetError 的子类，已含在内。
    return isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError,
                            http.client.IncompleteRead))


def _failure_kind(exc: BaseException) -> str:
    return KIND_TRANSIENT if _transient(exc) else "other"


def _classify(exc: BaseException) -> str:
    """把底层异常转成一句短说明，只带异常类名，不带 Python / OpenSSL 的原始报错（太长、对用户没用）。

    子类在前：ssl / timeout 都是 OSError 的子类；SSLEOFError、SSLZeroReturnError 是 SSLError 的子类，
    “连接被断”分支必须在证书之后、其它 SSLError 之前，否则会被写成 TLS error。
    证书错误保留 OpenSSL 的 verify_message（如 self-signed certificate in certificate chain），它短且有用。
    """
    if isinstance(exc, socket.gaierror):
        return _("DNS lookup failed (gaierror)")
    if isinstance(exc, ssl.SSLCertVerificationError):
        return _("TLS certificate not trusted ({})").format(exc.verify_message or exc.__class__.__name__)
    if _transient(exc):
        return _("connection cut off by the other side ({})").format(exc.__class__.__name__)
    if isinstance(exc, ssl.SSLError):
        return _("TLS error ({})").format(exc.__class__.__name__)
    if isinstance(exc, _TIMEOUTS):
        return _("timed out")
    if isinstance(exc, ConnectionRefusedError):
        return _("connection refused")
    if isinstance(exc, http.client.HTTPException):
        return _("bad HTTP response ({})").format(exc.__class__.__name__)
    strerror = getattr(exc, "strerror", None)
    if strerror:
        return "{} ({})".format(strerror, exc.__class__.__name__)
    return exc.__class__.__name__


def _reason_of(exc: BaseException) -> str:
    """底层异常对应的提示类别，判断顺序与 _classify 一致。
    两处 TCP 连代理（_check_port、_open_via_proxy 建连）不走这里，直接记 REASON_PORT。"""
    if isinstance(exc, socket.gaierror):
        return REASON_DNS
    if isinstance(exc, ssl.SSLCertVerificationError):
        return REASON_CERT
    if _transient(exc):
        return REASON_CUT
    if isinstance(exc, _TIMEOUTS):
        return REASON_TIMEOUT
    return REASON_NETWORK


# ---------------------------------------------------------------- Clash / mihomo


def _check_clash(config: Config, need_tun: bool, need_global: bool, state: Optional[dict] = None) -> str:
    """按账号开启的两项判定 Clash 状态。只读，不修改 Clash 的任何设置。

    need_global：mode 必须是 global。need_tun：tun.enable 必须为真；只要求 TUN 时还要拒绝 direct 模式——
    direct 下 TUN 接住的流量照样直连出去，等于没开代理。只要求全局时不看 TUN（设置时已提醒其局限）。
    state：传入时，全部判定通过后写入 state["tun"]（读到的 TUN 开关），供不设代理那一项的提示用。
    失败路径故意不写：诊断模式下 Clash 失败后仍会接着查国家，这时 TUN 状态不作数，提示按“不明”写。
    """
    api = config.clash_api
    if api is None:
        raise CheckFailure(_("Clash controller is not set"), reason=REASON_CLASH_UNSET)
    mode, tun_on = read_clash_state(api.address, api.secret)
    if need_global and mode != "global":
        raise CheckFailure(_("Clash mode is {}, expected global").format(mode), reason=REASON_MODE_GLOBAL)
    if need_tun and not tun_on:
        raise CheckFailure(_("Clash TUN is off"), reason=REASON_TUN_OFF)
    if need_tun and not need_global and mode == "direct":
        raise CheckFailure(_("Clash mode is direct; TUN would pass traffic through without the proxy"),
                           reason=REASON_MODE_DIRECT)
    if state is not None:
        state["tun"] = tun_on
    return "mode={}, tun {}".format(mode, "on" if tun_on else "off")  # i18n: keep


def read_clash_state(address: str, secret: str) -> Tuple[str, bool]:
    """GET /configs，返回 (mode 小写, tun.enable 是否为真)（mihomo v1.19.32 hub/route/configs.go）。

    TUN 启动失败时 mihomo 会把 tun.enable 写回 false（listener/listener.go），所以它反映的是实际状态。
    失败抛 CheckFailure 并按类别设 kind（clash-api auto 用）与 reason（启动提示用）；启动检查与
    `clash-api auto` 的候选验证共用这一个读法。修复命令写在启动提示的 fix 行，不放进消息。
    """
    try:
        status, body = _clash_get(address, secret)
    except CheckFailure as exc:
        # _pipe_get 自己抛的（管道超时等）都属于连不上。
        raise CheckFailure(str(exc), "unreachable", REASON_CLASH_UNREACHABLE)
    except (OSError, http.client.HTTPException) as exc:
        raise CheckFailure(_("Clash controller {}: {}").format(address, _classify(exc)), "unreachable",
                           REASON_CLASH_UNREACHABLE)
    except UnicodeError:
        # http.client 按 latin-1 编码请求头，secret 含中文等字符时在发送前就抛 UnicodeEncodeError；
        # 自动查找会从别人写的配置文件里读到这种 secret，不兜住会带 traceback 退出、后面的候选也不再试。
        # 说明里不带 secret 原文。
        raise CheckFailure(_("Clash controller {}: the secret has characters that cannot be sent in an HTTP "
                             "header").format(address), "other", REASON_CLASH_SECRET)
    if status == 401:
        raise CheckFailure(_("Clash controller {} rejected the request (401)").format(address), "auth",
                           REASON_CLASH_AUTH)
    if status != 200:
        raise CheckFailure(_("Clash controller {} returned HTTP {}").format(address, status), "http", REASON_CLASH_BAD)
    try:
        data = json.loads(body.decode("utf-8"))
    except ValueError:
        data = None
    mode = data.get("mode") if isinstance(data, dict) else None
    tun = data.get("tun") if isinstance(data, dict) else None
    if not isinstance(mode, str) or not isinstance(tun, dict) or "enable" not in tun:
        raise CheckFailure(_("Clash controller {} gave an unexpected response (no mode / tun.enable); "
                             "is it a Clash / mihomo controller?").format(address), "not-clash", REASON_CLASH_BAD)
    return mode.lower(), tun.get("enable") is True


def _clash_get(address: str, secret: str) -> Tuple[int, bytes]:
    headers = {"Connection": "close", "User-Agent": "multi-claude/" + __version__}
    if address.lower().startswith(PIPE_PREFIX):  # 规范化时按不区分大小写接受，原样保存
        return _pipe_get(address, headers)
    if address.startswith("unix:"):  # i18n: keep
        conn = _UnixHTTPConnection(address[len("unix:"):], CLASH_TIMEOUT_SEC)  # type: http.client.HTTPConnection (i18n: keep)
    else:
        parts = urllib.parse.urlsplit(address)
        conn = http.client.HTTPConnection(parts.hostname or "", parts.port, timeout=CLASH_TIMEOUT_SEC)
        # mihomo 只在 TCP 接口上校验 secret；unix 套接字与命名管道不鉴权，不发送。
        if secret:
            headers["Authorization"] = "Bearer " + secret  # i18n: keep
    try:
        conn.request("GET", "/configs", headers=headers)
        response = conn.getresponse()
        return response.status, response.read(MAX_RESPONSE_BYTES)
    finally:
        conn.close()


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)  # type: ignore[attr-defined]
        sock.settimeout(self.timeout)
        try:
            sock.connect(self._path)
        except BaseException:
            sock.close()
            raise
        self.sock = sock


class _BufferSocket(object):
    """让 http.client.HTTPResponse 解析已读到内存里的响应：它只调用 makefile("rb")。"""

    def __init__(self, data: bytes) -> None:
        self._data = data

    def makefile(self, *args: object, **kwargs: object) -> io.BytesIO:
        return io.BytesIO(self._data)


def _parse_raw_response(data: bytes) -> Tuple[int, bytes]:
    """把已读全的原始 HTTP 响应字节交给 http.client 解析，返回（状态码，正文）；
    带 Content-Length 与分块编码两种回包都能处理。命名管道没有 socket 可读，所以先读全再解析。"""
    response = http.client.HTTPResponse(_BufferSocket(data))  # type: ignore
    response.begin()
    return response.status, response.read()


def _pipe_get(path: str, headers: dict) -> Tuple[int, bytes]:
    """经 Windows 命名管道发 GET /configs，读到 EOF 后再解析。

    请求带 Connection: close，mihomo 回完就关管道；读到空字节或 BrokenPipeError 都按读完处理。
    管道句柄的读写没有超时参数，所以放在守护线程里做，主线程最多等 CLASH_TIMEOUT_SEC；
    超时后线程仍可能阻塞在读上，它是守护线程，不阻止进程退出。
    """
    outcome = {}  # type: dict

    def worker() -> None:
        try:
            with open(path, "r+b", buffering=0) as handle:
                # 用 HTTP/1.0：服务端不会回分块编码，读到 EOF 即整份响应。
                request = "GET /configs HTTP/1.0\r\nHost: localhost\r\n" + "".join(  # i18n: keep
                    "{}: {}\r\n".format(key, value) for key, value in headers.items()) + "\r\n"
                handle.write(request.encode("ascii"))
                data = b""
                while len(data) < MAX_RESPONSE_BYTES:
                    try:
                        chunk = handle.read(MAX_RESPONSE_BYTES - len(data))
                    except BrokenPipeError:
                        break
                    if not chunk:
                        break
                    data += chunk
            outcome["result"] = _parse_raw_response(data)
        except BaseException as exc:  # 交回主线程分类
            outcome["error"] = exc

    thread = threading.Thread(target=worker, name="launchgate-pipe", daemon=True)
    thread.start()
    thread.join(CLASH_TIMEOUT_SEC)
    if thread.is_alive():
        raise CheckFailure(_("Clash controller {}: timed out").format(path))
    if "error" in outcome:
        error = outcome["error"]
        if isinstance(error, (OSError, http.client.HTTPException)):
            raise error
        # 只写类名：原始异常文字可能很长，且“原始报错只留类名”（方案 §5.1.2）。
        raise CheckFailure(_("Clash controller {}: {}").format(path, error.__class__.__name__))
    return outcome["result"]
