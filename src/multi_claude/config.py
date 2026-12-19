"""配置模型：读写 config.json，校验账号名、代理值、额外环境变量与启动参数。

config.json 是唯一的权威源，启动命令、共享链接都是从它推导出来的产物（方案 §5.1.1）。
本模块只负责数据本身，不创建或删除任何账号文件。
"""

import datetime
import json
import os
import re
import urllib.parse
from typing import Dict, List, NamedTuple, Optional, Tuple

from .i18n import _
from . import platform
from .fsutil import atomic_write, expand

CONFIG_VERSION = 1
DEFAULT_SHARED_ITEMS = ["agents", "commands", "skills", "CLAUDE.md"]
# add/set --shared 在未设置共享目录时使用的默认值；原样写进配置，使用时再展开 ~。
DEFAULT_SHARED_DIR = "~/.claude-shared"
# 账号私有的状态：凭据、全局状态、会话与历史、运行时状态。共享出去会让一个账号的登录或会话
# 被所有账号读写，所以不允许出现在 shared.items 里（方案 feature-shared-exclude §5.1.4）。
UNSHAREABLE_ITEMS = (".credentials.json", ".claude.json", "settings.local.json", "projects", "history.jsonl",
                     "file-history", "sessions", "session-env", "shell-snapshots", "todos")


def is_unshareable(item: str) -> bool:
    # macOS 默认文件系统不区分大小写，`Projects` 指向的就是 `projects`。
    return item.casefold() in {name.casefold() for name in UNSHAREABLE_ITEMS}

# 以字母或数字开头：不会被当成命令行选项，也不会以 `.` 开头与 `.migration` 等目录混淆。
NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@+-]{0,63}$")

PROXY_INHERIT = "inherit"
PROXY_OFF = "off"
# Claude Code 官方文档明确写着不支持 SOCKS 代理（方案 §3 依据 5），所以只接受 http/https。
PROXY_SCHEMES = ("http", "https")
PROXY_VARS = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY",
              "https_proxy", "http_proxy", "all_proxy", "no_proxy")

# 账号身份（方案 §5.1.4、§5.1.6）：
# - dir：启动命令设置 CLAUDE_CONFIG_DIR=<账号目录>，macOS 登录绑定在这串路径上；
# - default：由 migrate-default 产生，启动命令不设 CLAUDE_CONFIG_DIR，沿用 ~/.claude、
#   ~/.claude.json 和不带后缀的钥匙串条目，与直接运行 `claude` 完全一致。
IDENTITY_DIR = "dir"
IDENTITY_DEFAULT = "default"
IDENTITIES = (IDENTITY_DIR, IDENTITY_DEFAULT)

ENV_KEY_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# 改变账号身份的变量：写进启动命令会静默改变登录绑定（方案 §5.1.5）。
# USERPROFILE 等是 Windows 上决定家目录与配置位置的变量，作用与 HOME 相同（方案 feature-windows-support §5.1 B4）。
_IDENTITY_KEYS = ("CLAUDE_CONFIG_DIR", "CLAUDE_SECURESTORAGE_CONFIG_DIR", "CLAUDE_CODE_CUSTOM_OAUTH_URL",
                  "HOME", "USER", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA")
# 官方 env-vars 页列出的凭据变量；启动命令是 0755 明文文件，写进去即泄露。
_CREDENTIAL_KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN",
                    "CLAUDE_CODE_OAUTH_REFRESH_TOKEN", "ANTHROPIC_FOUNDRY_API_KEY", "ANTHROPIC_AWS_API_KEY",
                    "ANTHROPIC_FOUNDRY_AUTH_TOKEN", "AWS_BEARER_TOKEN_BEDROCK", "MCP_CLIENT_SECRET")
# 按下划线分段后整段相等才算凭据：`MAX_THINKING_TOKENS` 的 `TOKENS` 不能误伤。
_CREDENTIAL_SEGMENTS = ("TOKEN", "SECRET", "PASSWORD", "PASSPHRASE")


class ConfigError(Exception):
    """配置文件内容不合法，对应退出码 1。"""


class RouteRule(NamedTuple):
    """按目录选账号的一条规则：当前目录位于 path 之下时用 account（方案 feature-directory-routing §5.1.1）。"""
    # 用户写法（如 "~/work"）；比较时经 expand 展开，claude-auto 启动时再求物理路径
    path: str
    account: str


class Account(object):
    """一个已登记的账号。

    managed_links 与 identity 是工具内部状态：前者记录本工具在该账号目录里建立过的共享链接，
    关闭共享时只删除这些链接；后者只能由 migrate-default 改为 default，apply -f 不接受外部改写。
    env / args 是启动命令额外设置的环境变量和固定参数，与全局 defaults 合并后生效。
    """

    def __init__(self, name: str, proxy: str = PROXY_INHERIT, shared: bool = False,
                 managed_links: Optional[List[str]] = None, identity: str = IDENTITY_DIR,
                 env: Optional[Dict[str, str]] = None, args: Optional[List[str]] = None,
                 dir: Optional[str] = None, shared_exclude: Optional[List[str]] = None,
                 renews: Optional[str] = None, net_check: Optional["NetCheck"] = None) -> None:
        self.name = name
        # 账号目录在根目录下的名字。缺省等于账号名；rename 只改 name、不改 dir，
        # 目录路径不变，macOS 上按路径绑定的登录就不会丢（方案 feature-rename-mcp §3）。
        self.dir = dir or name
        self.proxy = proxy
        self.shared = shared
        self.managed_links = list(managed_links or [])
        # 共享开启时仍不链接的项（用户配置，apply -f 按文件生效）；本工具建过的这些项的链接会被删除。
        self.shared_exclude = list(shared_exclude or [])
        self.identity = identity
        self.env = dict(env or {})
        self.args = list(args or [])
        # 订阅续费日 YYYY-MM-DD，用户照着 App Store / Google Play 订阅页手填；None 表示没填。
        # 服务端接口给不出准确的到期日，所以只能手填（方案 feature-renewal-date §1）。
        self.renews = renews
        # 启动前网络检查设置（方案 feature-launch-gate §5.1.1）；默认关闭。
        self.net_check = net_check.copy() if net_check else NetCheck()

    def copy(self) -> "Account":
        # migrate-default、restore 靠 config.copy() 复制配置，漏掉任何字段都会让这两个命令把它清掉。
        return Account(self.name, self.proxy, self.shared, list(self.managed_links), self.identity,
                       dict(self.env), list(self.args), self.dir, list(self.shared_exclude), self.renews,
                       self.net_check)

    def to_dict(self) -> dict:
        data = {"identity": self.identity, "proxy": self.proxy, "shared": self.shared,
                "managed_links": list(self.managed_links), "env": dict(self.env), "args": list(self.args)}
        # 只在与账号名不同时写出：没改过名的账号，配置内容与 v0.2 逐字相同。
        if self.dir != self.name:
            data["dir"] = self.dir
        # 同理只在非空时写出，没有退出项的账号配置内容不变。
        if self.shared_exclude:
            data["shared_exclude"] = list(self.shared_exclude)
        # 同理只在填过续费日时写出。
        if self.renews:
            data["renews"] = self.renews
        # 同理只在开启网络检查时写出。
        if self.net_check.active:
            data["net_check"] = self.net_check.to_dict()
        return data


class Config(object):
    def __init__(self, root: str, bin_dir: str, shared_dir: Optional[str], shared_items: List[str],
                 accounts: Dict[str, Account], defaults_env: Optional[Dict[str, str]] = None,
                 defaults_args: Optional[List[str]] = None, route_rules: Optional[List[RouteRule]] = None,
                 route_default: Optional[str] = None, clash_api: Optional["ClashApi"] = None,
                 local_artifact_indexes: Optional[List[str]] = None) -> None:
        self.root = root
        self.bin_dir = bin_dir
        self.shared_dir = shared_dir
        self.shared_items = list(shared_items)
        # 键保持账号名的原始大小写；查找一律经 find() 做大小写不敏感匹配。
        self.accounts = accounts
        self.defaults_env = dict(defaults_env or {})
        self.defaults_args = list(defaults_args or [])
        # 路由规则保持配置中的顺序：两条规则的物理路径相同时，靠前的一条生效。
        self.route_rules = list(route_rules or [])
        # 没有规则命中时 claude-auto 使用的账号名；None 表示直接运行 claude。
        self.route_default = route_default
        # Clash / mihomo 外部控制接口；本机状态，None 表示未设置。
        self.clash_api = clash_api
        # artifacts 命令额外读取的本地产物清单（本机文件路径，按登记原文保存，可带 ~）；本机状态，
        # 空表示没用这项功能，此时配置文件里不出现 local_artifacts（方案 feature-local-artifacts）。
        self.local_artifact_indexes = list(local_artifact_indexes or [])

    @property
    def routes_enabled(self) -> bool:
        return bool(self.route_rules) or self.route_default is not None

    def find(self, name: str) -> Optional[Account]:
        """按大小写不敏感匹配查找账号。

        macOS 默认文件系统不区分大小写，`Work` 与 `work` 实际指向同一个目录和同一个启动命令，
        所以必须视为同一个账号。
        """
        folded = name.casefold()
        for account in self.accounts.values():
            if account.name.casefold() == folded:
                return account
        return None

    def default_account(self) -> Optional[Account]:
        for account in self.accounts.values():
            if account.identity == IDENTITY_DEFAULT:
                return account
        return None

    def effective_env(self, account: Account) -> Dict[str, str]:
        """全局 defaults.env 再用账号 env 覆盖同名键（方案 §5.1.5）。"""
        merged = dict(self.defaults_env)
        merged.update(account.env)
        return merged

    def effective_args(self, account: Account) -> List[str]:
        """全局 defaults.args 在前、账号 args 在后；启动命令再把 "$@" 接在最后。"""
        return list(self.defaults_args) + list(account.args)

    def copy(self) -> "Config":
        return Config(self.root, self.bin_dir, self.shared_dir, self.shared_items,
                      {key: value.copy() for key, value in self.accounts.items()},
                      dict(self.defaults_env), list(self.defaults_args), list(self.route_rules), self.route_default,
                      self.clash_api, list(self.local_artifact_indexes))

    def to_dict(self) -> dict:
        data = {
            "version": CONFIG_VERSION,
            "root": self.root,
            "bin_dir": self.bin_dir,
            "shared": {"dir": self.shared_dir, "items": list(self.shared_items)},
            "defaults": {"env": dict(self.defaults_env), "args": list(self.defaults_args)},
            "accounts": {name: account.to_dict() for name, account in self.accounts.items()},
            "routes": {"default": self.route_default,
                       "rules": [{"path": rule.path, "account": rule.account} for rule in self.route_rules]},
        }
        # 只在设置过时写出：没用这项功能的配置内容不变。
        if self.clash_api is not None:
            data["clash_api"] = self.clash_api.to_dict()
        if self.local_artifact_indexes:
            data["local_artifacts"] = {"indexes": list(self.local_artifact_indexes)}
        return data


def default_config() -> Config:
    return Config(platform.default_root(), platform.default_bin_dir(), None,
                  DEFAULT_SHARED_ITEMS, {})


def config_path() -> str:
    return os.path.join(platform.state_dir(), "config.json")


def dump_config(config: Config) -> str:
    return json.dumps(config.to_dict(), indent=2, ensure_ascii=False) + "\n"


def load_config() -> Tuple[Config, bool]:
    """读取 config.json，返回 (配置, 文件是否存在)。

    文件不存在时返回默认配置，第一次写命令会把它写出来（方案 §5.1.1 自动初始化）。
    """
    path = config_path()
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = handle.read()
    except FileNotFoundError:
        return default_config(), False
    except OSError as exc:
        raise ConfigError(_("cannot read {}: {}").format(path, exc))
    return parse_config(raw, path), True


def save_config(config: Config) -> None:
    atomic_write(config_path(), dump_config(config), mode=0o600)


def parse_config(raw: str, source: str) -> Config:
    """解析并校验配置文本；任何不合法内容都抛出 ConfigError，并指明出错的字段。"""
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise ConfigError(_("{} is not valid JSON: {}").format(source, exc))
    if not isinstance(data, dict):
        raise ConfigError(_("{}: top level must be an object").format(source))
    if data.get("version", CONFIG_VERSION) != CONFIG_VERSION:
        raise ConfigError(_("{}: unsupported version {!r}").format(source, data.get("version")))

    defaults = default_config()
    root = _string_field(data, "root", defaults.root, source)
    bin_dir = _string_field(data, "bin_dir", defaults.bin_dir, source)

    shared = data.get("shared", {})
    if not isinstance(shared, dict):
        raise ConfigError(_("{}: 'shared' must be an object").format(source))
    shared_dir = shared.get("dir")
    if shared_dir is not None and (not isinstance(shared_dir, str) or not shared_dir):
        raise ConfigError(_("{}: 'shared.dir' must be a non-empty string or null").format(source))
    shared_items = shared.get("items", DEFAULT_SHARED_ITEMS)
    if not isinstance(shared_items, list) or not all(_valid_item(item) for item in shared_items):
        raise ConfigError(_("{}: 'shared.items' must be a list of plain file names").format(source))
    for item in shared_items:
        if is_unshareable(item):
            raise ConfigError(_("{}: 'shared.items' must not include {}: it holds account-specific state").format(
                source, item))

    launch_defaults = data.get("defaults", {})
    if not isinstance(launch_defaults, dict):
        raise ConfigError(_("{}: 'defaults' must be an object").format(source))
    defaults_env = _parse_env(launch_defaults.get("env", {}), _("{}: defaults.env").format(source))
    defaults_args = _parse_args(launch_defaults.get("args", []), _("{}: defaults.args").format(source))

    accounts_raw = data.get("accounts", {})
    if not isinstance(accounts_raw, dict):
        raise ConfigError(_("{}: 'accounts' must be an object").format(source))
    accounts: Dict[str, Account] = {}
    seen = {}
    default_name = None
    for name, value in accounts_raw.items():
        if not NAME_PATTERN.match(name):
            raise ConfigError(_("{}: invalid account name {!r}").format(source, name))
        folded = name.casefold()
        if folded in seen:
            raise ConfigError(_("{}: account names {!r} and {!r} differ only in case").format(
                source, seen[folded], name))
        seen[folded] = name
        account = _parse_account(name, value, source)
        if account.identity == IDENTITY_DEFAULT:
            # 一台机器只有一个 ~/.claude，不可能有两个 default 身份的账号。
            if default_name is not None:
                raise ConfigError(_("{}: accounts {!r} and {!r} both have identity 'default'").format(
                    source, default_name, name))
            default_name = name
        accounts[name] = account
    _check_dirs(accounts, source)
    route_rules, route_default = _parse_routes(data.get("routes", {}), source)
    clash_api = _parse_clash_api(data.get("clash_api"), source)
    local_indexes = _parse_local_artifacts(data.get("local_artifacts"), source)
    return Config(root, bin_dir, shared_dir, shared_items, accounts, defaults_env, defaults_args,
                  route_rules, route_default, clash_api, local_indexes)


def _check_dirs(accounts: Dict[str, Account], source: str) -> None:
    """账号目录互不相同，且账号名不能等于另一个账号的目录（否则新账号会落进别人的目录）。"""
    owners: Dict[str, str] = {}
    for account in accounts.values():
        folded = account.dir.casefold()
        if folded in owners:
            raise ConfigError(_("{}: accounts {!r} and {!r} use the same directory {!r}").format(
                source, owners[folded], account.name, account.dir))
        owners[folded] = account.name
    for account in accounts.values():
        owner = owners.get(account.name.casefold())
        if owner is not None and owner != account.name:
            raise ConfigError(_("{}: account {!r} has the name of the directory of account {!r}").format(
                source, account.name, owner))


def _parse_routes(value: object, source: str) -> Tuple[List[RouteRule], Optional[str]]:
    """只校验形状；“规则引用的账号已登记”放到收敛计划里判冲突，remove 与 apply -f 才能得到同样的退出码 3。"""
    if not isinstance(value, dict):
        raise ConfigError(_("{}: 'routes' must be an object").format(source))
    default = value.get("default")
    if default is not None and (not isinstance(default, str) or not NAME_PATTERN.match(default)):
        raise ConfigError(_("{}: 'routes.default' must be an account name or null").format(source))
    rules_raw = value.get("rules", [])
    if not isinstance(rules_raw, list):
        raise ConfigError(_("{}: 'routes.rules' must be a list").format(source))
    rules: List[RouteRule] = []
    seen = {}
    for item in rules_raw:
        if not isinstance(item, dict) or set(item) != {"path", "account"}:
            raise ConfigError(_("{}: each route must be an object with exactly 'path' and 'account'").format(source))
        path, account = item["path"], item["account"]
        if not isinstance(account, str) or not NAME_PATTERN.match(account):
            raise ConfigError(_("{}: route {!r}: invalid account name {!r}").format(source, path, account))
        try:
            expanded = validate_route_path(path)
        except ValueError as exc:
            raise ConfigError("{}: {}".format(source, exc))
        if expanded in seen:
            raise ConfigError(_("{}: routes {!r} and {!r} point to the same directory").format(
                source, seen[expanded], path))
        seen[expanded] = path
        rules.append(RouteRule(path, account))
    return rules, default


def validate_route_path(path: object) -> str:
    """规则目录必须是绝对路径（可用 ~）且不是 /；返回 expand 后的路径。"""
    if not isinstance(path, str) or not path:
        raise ValueError(_("route path must be a non-empty string"))
    if platform.IS_WINDOWS:
        return _validate_route_path_windows(path)
    if not (path.startswith("/") or path == "~" or path.startswith("~/")):
        raise ValueError(_("route path {!r} must be absolute or start with ~/").format(path))
    validate_value(path)
    expanded = expand(path)
    if expanded == "/":
        raise ValueError(_("route path must not be / (use `route --default` instead)"))
    return expanded


def _validate_route_path_windows(path: str) -> str:
    """Windows：带盘符的绝对路径，或 `~`、`~/`、`~\\` 开头；不能是盘符根目录（如 C:\\）。

    `\\work` 这种没有盘符的路径 isabs 也为真，但它跟着当前盘符变，规则会随所在盘漂移，所以要求带盘符或 UNC 前缀。
    """
    has_drive = os.path.isabs(path) and bool(os.path.splitdrive(path)[0])
    if not (has_drive or path == "~" or path.startswith("~/") or path.startswith("~\\")):
        raise ValueError(_("route path {!r} must be absolute or start with ~\\").format(path))
    validate_value(path)
    expanded = expand(path)
    if os.path.splitdrive(expanded)[1] in ("\\", "/", ""):
        raise ValueError(_("route path must not be a drive root (use `route --default` instead)"))
    return expanded


def _string_field(data: dict, key: str, default: str, source: str) -> str:
    value = data.get(key, default)
    if not isinstance(value, str) or not value:
        raise ConfigError(_("{}: '{}' must be a non-empty string").format(source, key))
    return value


def _valid_item(item: object) -> bool:
    # 共享条目只能是账号目录下的一级名称，不能带路径分隔符或指向上级目录。
    return isinstance(item, str) and item not in ("", ".", "..") and "/" not in item


def _parse_account(name: str, value: object, source: str) -> Account:
    if not isinstance(value, dict):
        raise ConfigError(_("{}: account {!r} must be an object").format(source, name))
    proxy_raw = value.get("proxy", PROXY_INHERIT)
    try:
        proxy = normalize_proxy(proxy_raw if proxy_raw is not None else PROXY_INHERIT)
    except ValueError as exc:
        raise ConfigError(_("{}: account {!r}: {}").format(source, name, exc))
    shared = value.get("shared", False)
    if not isinstance(shared, bool):
        raise ConfigError(_("{}: account {!r}: 'shared' must be true or false").format(source, name))
    links = value.get("managed_links", [])
    if not isinstance(links, list) or not all(_valid_item(item) for item in links):
        raise ConfigError(_("{}: account {!r}: 'managed_links' must be a list of names").format(source, name))
    identity = value.get("identity", IDENTITY_DIR)
    if identity not in IDENTITIES:
        raise ConfigError(_("{}: account {!r}: 'identity' must be one of {}").format(
            source, name, ", ".join(IDENTITIES)))
    where = _("{}: account {!r}").format(source, name)
    env = _parse_env(value.get("env", {}), where + " env")  # i18n: keep
    args = _parse_args(value.get("args", []), where + " args")  # i18n: keep
    directory = value.get("dir", name)
    if not isinstance(directory, str) or not NAME_PATTERN.match(directory):
        raise ConfigError(_("{}: 'dir' must be a directory name like an account name").format(where))
    exclude = value.get("shared_exclude", [])
    if not isinstance(exclude, list) or not all(_valid_item(item) for item in exclude):
        raise ConfigError(_("{}: 'shared_exclude' must be a list of names").format(where))
    renews = value.get("renews")
    if renews is not None:
        try:
            renews = validate_renews(renews)
        except ValueError:
            raise ConfigError(_("{}: 'renews' must be a date YYYY-MM-DD").format(where))
    net_check = _parse_net_check(value.get("net_check"), where)
    return Account(name, proxy, shared, links, identity, env, args, directory, _unique(exclude), renews,
                   net_check)


def validate_renews(value: object) -> str:
    """校验续费日：整串 YYYY-MM-DD 且是真实存在的日期（拒绝 2026-02-30）。"""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError(_("renewal date must be YYYY-MM-DD, e.g. 2026-11-10"))
    try:
        datetime.datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise ValueError(_("renewal date must be YYYY-MM-DD, e.g. 2026-11-10"))
    return value


def _unique(items: List[str]) -> List[str]:
    """去重并保持首次出现的顺序。"""
    seen: List[str] = []
    for item in items:
        if item not in seen:
            seen.append(item)
    return seen


def _parse_env(value: object, where: str) -> Dict[str, str]:
    if not isinstance(value, dict):
        raise ConfigError(_("{} must be an object").format(where))
    result: Dict[str, str] = {}
    for key, item in value.items():
        if not isinstance(item, str):
            raise ConfigError(_("{}: value of {!r} must be a string").format(where, key))
        try:
            validate_env_key(key)
            validate_value(item)
        except ValueError as exc:
            raise ConfigError("{}: {}".format(where, exc))
        result[key] = item
    return result


def _parse_args(value: object, where: str) -> List[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(_("{} must be a list of strings").format(where))
    for item in value:
        try:
            validate_value(item)
        except ValueError as exc:
            raise ConfigError("{}: {}".format(where, exc))
    return list(value)


def validate_name(name: str) -> None:
    if not NAME_PATTERN.match(name):
        raise ValueError(
            _("invalid account name {!r}: use 1-64 characters from [A-Za-z0-9._@+-], "
              "starting with a letter or digit").format(name))


def validate_env_key(key: str) -> None:
    """拒绝不能写进启动命令的环境变量名（方案 §5.1.5），比较时不分大小写。"""
    if not isinstance(key, str) or not ENV_KEY_PATTERN.match(key):
        raise ValueError(_("invalid environment variable name {!r}").format(key))
    upper = key.upper()
    if upper in _IDENTITY_KEYS:
        raise ValueError(_("{} decides which login the account uses and cannot be set per launcher").format(key))
    if upper in (var.upper() for var in PROXY_VARS):
        raise ValueError(_("{} is managed by the proxy setting; use `multi-claude proxy`").format(key))
    if upper == NETCHECK_SKIP_ENV:
        # 写进账号 env 会让这个账号每次都跳过网络检查，等于悄悄关掉它（方案 feature-launch-gate §7 第 4 条）。
        raise ValueError(_("{} is reserved; set it on the command line for one run").format(NETCHECK_SKIP_ENV))
    if (upper in _CREDENTIAL_KEYS or upper == "API_KEY" or upper.endswith("_API_KEY")
            or any(segment in _CREDENTIAL_SEGMENTS for segment in upper.split("_"))):
        raise ValueError(_("{} looks like a credential; launchers are world-readable files, so put it in the "
                           "account's settings.json env or use apiKeyHelper instead").format(key))


def validate_value(value: str) -> None:
    # 换行和 NUL 写进 sh 脚本会破坏单行赋值的结构，也传不进 exec 的参数。
    if "\n" in value or "\r" in value or "\0" in value:
        raise ValueError(_("values must not contain line breaks or NUL characters"))


def normalize_proxy(value: object) -> str:
    """把用户输入的代理值规范化为 `inherit`、`off` 或 `scheme://host:port`。

    只写端口号时展开为 http://127.0.0.1:<端口>。
    带用户名密码的 URL 一律拒绝：启动命令是所有人可读的明文文件，写进去就泄露了。
    """
    if not isinstance(value, str) or not value:
        raise ValueError(_("proxy must be a port number, a URL, 'off' or 'inherit'"))
    if value in (PROXY_INHERIT, PROXY_OFF):
        return value
    if value.isdigit():
        port = int(value)
        _check_port(port)
        return "http://127.0.0.1:{}".format(port)
    if "://" not in value:
        # 例如 `7891x`、`127.0.0.1:7890`：urlsplit 会得到空的或错误的 scheme，原报错让人看不出该怎么写。
        raise ValueError(_("proxy must be a port (e.g. 7890), an http(s) URL (e.g. http://127.0.0.1:7890), "
                           "off or inherit; got {!r}").format(value))
    parts = urllib.parse.urlsplit(value)
    if parts.scheme in ("socks5", "socks5h", "socks4", "socks4a", "socks"):
        raise ValueError(_("SOCKS proxies are not supported by Claude Code "
                           "(https://code.claude.com/docs/en/network-config); use an HTTP proxy"))
    if parts.scheme not in PROXY_SCHEMES:
        raise ValueError(_("unsupported proxy scheme {!r}; use one of {}").format(
            parts.scheme, ", ".join(PROXY_SCHEMES)))
    if parts.username is not None or parts.password is not None:
        raise ValueError(_("proxy URL must not contain credentials"))
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError(_("proxy URL must not contain a path, query or fragment"))
    host = parts.hostname
    if not host:
        raise ValueError(_("proxy URL must contain a host"))
    try:
        port = parts.port
    except ValueError:
        raise ValueError(_("proxy URL has an invalid port"))
    if port is None:
        raise ValueError(_("proxy URL must contain a port"))
    _check_port(port)
    if ":" in host:
        host = "[{}]".format(host)
    return "{}://{}:{}".format(parts.scheme, host, port)


def _check_port(port: int) -> None:
    if not 1 <= port <= 65535:
        raise ValueError(_("proxy port must be between 1 and 65535, got {}").format(port))


NET_CHECK_LEVELS = ("off", "basic", "strict")
# 本次跳过网络检查的环境变量。放在 config 而不是 launchgate，是为了让生成启动命令的 launcher 与 cli
# 不必导入联网模块 launchgate，未开启检查的账号启动时不加载它。
NETCHECK_SKIP_ENV = "MULTI_CLAUDE_SKIP_NETCHECK"
DEFAULT_COUNTRY = "US"
COUNTRY_PATTERN = re.compile(r"^[A-Za-z]{2}$")


class NetCheck(object):
    """账号的启动前网络检查设置（方案 feature-launch-gate §5.1.1）。

    level：off 不检查代理；basic 只要求 Claude 实际会用的代理端口能连通；strict 另要求直连与经代理访问
    api.anthropic.com/cdn-cgi/trace 得到的 loc 都等于 country。
    clash_tun：要求 Clash / mihomo 的 TUN 已开启且不是 direct 模式（direct 下 TUN 接住的流量照样直连）；
    clash_global：要求 Clash / mihomo 为全局模式。两项与 level 相互独立。
    country 在非 strict 档位也保存，切到 strict 时生效。
    """

    def __init__(self, level: str = "off", country: str = DEFAULT_COUNTRY, clash_tun: bool = False,
                 clash_global: bool = False) -> None:
        self.level = level
        self.country = country
        self.clash_tun = clash_tun
        self.clash_global = clash_global

    @property
    def clash(self) -> bool:
        """是否开启了任一项 Clash 检查。"""
        return self.clash_tun or self.clash_global

    @property
    def active(self) -> bool:
        """是否需要在启动前检查；为假时启动命令与配置文件都与旧版逐字相同。"""
        return self.level != "off" or self.clash

    def copy(self) -> "NetCheck":
        return NetCheck(self.level, self.country, self.clash_tun, self.clash_global)

    def to_dict(self) -> dict:
        # 只写新字段：旧字段 clash 只读不写，配置整体重写时自然换成新写法。
        return {"level": self.level, "country": self.country, "clash_tun": self.clash_tun,
                "clash_global": self.clash_global}


class ClashApi(object):
    r"""Clash / mihomo 外部控制接口。

    address 已规范化为三种形态之一：`http://HOST:PORT`、`unix:/绝对路径`（仅 POSIX）、
    `\\.\pipe\名称`（仅 Windows）。secret 只用于 TCP 形态（mihomo 的 unix 套接字与命名管道不鉴权），
    空字符串表示不带。它和账号 env 一样存在 0600 的 config.json 里。
    """

    def __init__(self, address: str, secret: str = "") -> None:
        self.address = address
        self.secret = secret

    def to_dict(self) -> dict:
        data = {"address": self.address}
        if self.secret:
            data["secret"] = self.secret
        return data


def normalize_country(value: object) -> str:
    """两位字母国家代码，存大写。"""
    if not isinstance(value, str) or not COUNTRY_PATTERN.match(value):
        raise ValueError(_("invalid country {!r}: use a two-letter code such as US").format(value))
    return value.upper()


PIPE_PREFIX = "\\\\.\\pipe\\"


def normalize_clash_address(value: object) -> str:
    r"""把 Clash 接口地址规范化为 `http://HOST:PORT`、`unix:/路径` 或 `\\.\pipe\名称`。

    mihomo 的命名管道名必须以 `\\.\pipe\` 开头（hub/route/server.go 的 startPipe），这里同样要求。
    """
    if not isinstance(value, str) or not value:
        raise ValueError(_("Clash controller address must be a non-empty string"))
    if value.startswith("pipe:"):  # i18n: keep
        value = value[len("pipe:"):]  # i18n: keep
    if value.lower().startswith(PIPE_PREFIX):
        if not platform.IS_WINDOWS:
            raise ValueError(_("named pipe addresses are only supported on Windows"))
        if len(value) == len(PIPE_PREFIX):
            raise ValueError(_("named pipe address must include a pipe name"))
        return value
    if value.startswith("unix:"):  # i18n: keep
        path = value[len("unix:"):]  # i18n: keep
        if platform.IS_WINDOWS:
            raise ValueError(_("unix socket addresses are not supported on Windows; use a TCP address "
                               "or \\\\.\\pipe\\NAME"))
        if not os.path.isabs(path):
            raise ValueError(_("unix socket address must be an absolute path, e.g. unix:/tmp/mihomo.sock"))
        return "unix:" + path  # i18n: keep
    if "://" not in value:
        value = "http://" + value
    parts = urllib.parse.urlsplit(value)
    if parts.scheme != "http":
        raise ValueError(_("unsupported Clash controller scheme {!r}; use HOST:PORT, http://HOST:PORT, "
                           "unix:/PATH or \\\\.\\pipe\\NAME").format(parts.scheme))
    if parts.username is not None or parts.password is not None or parts.path not in ("", "/") \
            or parts.query or parts.fragment:
        raise ValueError(_("Clash controller address must be HOST:PORT without a path; "
                           "pass the secret with --secret-stdin"))
    host = parts.hostname
    try:
        port = parts.port
    except ValueError:
        raise ValueError(_("Clash controller address has an invalid port"))
    if not host or port is None:
        raise ValueError(_("Clash controller address must contain a host and a port"))
    if not 1 <= port <= 65535:
        raise ValueError(_("Clash controller port must be between 1 and 65535, got {}").format(port))
    if ":" in host:
        host = "[{}]".format(host)
    return "http://{}:{}".format(host, port)


def _parse_net_check(value: object, where: str) -> NetCheck:
    if value is None:
        return NetCheck()
    if not isinstance(value, dict):
        raise ConfigError(_("{}: 'net_check' must be an object").format(where))
    level = value.get("level", "off")
    if level not in NET_CHECK_LEVELS:
        raise ConfigError(_("{}: 'net_check.level' must be one of {}").format(where, ", ".join(NET_CHECK_LEVELS)))
    try:
        country = normalize_country(value.get("country", DEFAULT_COUNTRY))
    except ValueError as exc:
        raise ConfigError(_("{}: 'net_check.country': {}").format(where, exc))
    if "clash_tun" in value or "clash_global" in value:
        # 新字段优先；同时残留的旧字段 clash 忽略。
        flags = []
        for key in ("clash_tun", "clash_global"):
            flag = value.get(key, False)
            if not isinstance(flag, bool):
                raise ConfigError(_("{}: 'net_check.{}' must be true or false").format(where, key))
            flags.append(flag)
        return NetCheck(level, country, flags[0], flags[1])
    # 旧写法 "clash": true 表示 TUN 与全局都要求（与 multi-codex 拆分前的配置兼容）。
    clash = value.get("clash", False)
    if not isinstance(clash, bool):
        raise ConfigError(_("{}: 'net_check.clash' must be true or false").format(where))
    return NetCheck(level, country, clash, clash)


def check_local_index_path(path: object) -> str:
    """本地产物清单路径必须是单行的绝对路径或 ~ 开头：相对路径会随运行目录变，结果不可预期。"""
    if not isinstance(path, str) or not path or "\n" in path or "\r" in path or "\0" in path:
        raise ValueError(_("must be a non-empty single-line string"))
    if not (os.path.isabs(path) or path == "~" or path.startswith("~/") or path.startswith("~" + os.sep)):
        raise ValueError(_("{!r} must be an absolute path or start with ~").format(path))
    return path


def _parse_local_artifacts(value: object, source: str) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, dict):
        raise ConfigError(_("{}: 'local_artifacts' must be an object").format(source))
    indexes = value.get("indexes", [])
    if not isinstance(indexes, list):
        raise ConfigError(_("{}: 'local_artifacts.indexes' must be a list").format(source))
    result: List[str] = []
    for item in indexes:
        try:
            result.append(check_local_index_path(item))
        except ValueError as exc:
            raise ConfigError(_("{}: 'local_artifacts.indexes': {}").format(source, exc))
    return result


def _parse_clash_api(value: object, source: str) -> Optional[ClashApi]:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ConfigError(_("{}: 'clash_api' must be an object").format(source))
    try:
        address = normalize_clash_address(value.get("address"))
    except ValueError as exc:
        raise ConfigError(_("{}: 'clash_api.address': {}").format(source, exc))
    secret = value.get("secret", "")
    if not isinstance(secret, str) or "\n" in secret or "\r" in secret:
        raise ConfigError(_("{}: 'clash_api.secret' must be a single-line string").format(source))
    return ClashApi(address, secret)
