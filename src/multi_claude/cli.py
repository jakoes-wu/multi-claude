"""命令行入口：解析参数、加锁、组装新配置，再交给收敛引擎或迁移模块。

退出码契约（方案 §5.2，沿用 multi-codex）：0 成功或已是目标状态；1 运行错误；2 参数不合法；
3 存在冲突且未做任何修改；4 迁移源目录正被占用。
"""

import argparse
import difflib
import functools
import json
import os
import platform as py_platform
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from typing import List, NamedTuple, Optional, Tuple

from . import i18n
from .i18n import _, _n, display_width, pad, wrap
from . import (__version__, accounts, artifacts, bundle, completion, doctor, history, hook, identity, launcher,
               localartifacts, migrate, plan, platform, refresh, restore, routes, sessions, shellpath, shellrc,
               statusline, usage)
from .actions import LOG_PREFIX, error, info, warn
from .config import (DEFAULT_SHARED_DIR, DEFAULT_SHARED_ITEMS, IDENTITY_DEFAULT, IDENTITY_DIR, NET_CHECK_LEVELS,
                     NETCHECK_SKIP_ENV, Account, ClashApi, Config, ConfigError, RouteRule, normalize_clash_address,
                     normalize_country, is_unshareable, load_config, normalize_proxy, parse_config, validate_env_key, validate_name,
                     validate_renews, validate_route_path, validate_value, config_path,
                     check_local_index_path)
from .env import account_env
from .fsutil import KIND_FILE, KIND_LINK, KIND_MISSING, atomic_write, entry_kind, expand, read_text
from .lock import LockBusyError, WriteLock

# 源码中出现、官方文档未列出的代理变量（方案 §10）：`off` 一期不清除它们，list 时只提示。
_UNMANAGED_PROXY_VARS = ("CLAUDE_CODE_HTTP_PROXY", "CLAUDE_CODE_HTTPS_PROXY")
_ONE_DAY = timedelta(days=1)


class UsageError(Exception):
    """命令行参数不合法，对应退出码 2。"""


# (分组标题, [(命令显示名, 说明)])。命令显示名里用逗号并列的每个名字都必须是子命令。
COMMAND_GROUPS = [
    (_("Getting started"), [
        ("add NAME", _("create an account and its launcher claude-NAME")),  # i18n: keep
        ("login NAME", _("sign in to an account")),  # i18n: keep
        ("list", _("show accounts, logins and usage")),
    ]),
    (_("Account settings"), [
        ("set NAME", _("change an account: proxy, sharing, renewal date")),  # i18n: keep
        ("proxy, env, args", _("set the proxy, extra variables or fixed arguments of a launcher")),  # i18n: keep
        ("netcheck NAME", _("check the network before each launch (proxy, exit country, Clash)")),  # i18n: keep
        ("rename, remove", _("rename or unregister an account")),  # i18n: keep
        ("migrate-default, restore", _("turn the existing ~/.claude into an account, or back")),  # i18n: keep
        ("export, import", _("copy an account's settings to a file and back (no logins)")),  # i18n: keep
    ]),
    (_("Everyday"), [
        ("usage", _("5-hour and 7-day usage of each account")),
        ("route, which", _("choose an account by directory (launcher claude-auto)")),  # i18n: keep
        ("handoff", _("copy a session to another account")),
        ("sessions", _("find a session across accounts and directories")),
        ("artifacts", _("find the artifacts you published, across accounts")),
        ("mcp", _("run `claude mcp` as an account")),
        ("run, path", _("run any command as an account; print its directory")),  # i18n: keep
        ("code", _("open VS Code for an account (experimental)")),
    ]),
    (_("Setup and checks"), [
        ("init, apply", _("global settings; converge everything to config.json")),  # i18n: keep
        ("doctor", _("check the setup and suggest fixes")),
        ("clash-api", _("set the Clash / mihomo controller used by the network check")),
        ("statusline", _("record usage from the status line")),
        ("completion", _("print a shell completion script")),
        ("lang", _("show or set the language of messages (en / zh)")),
    ]),
]

_EXAMPLES = [
    ("multi-claude add work --proxy 7901", ""),
    ("multi-claude login work", ""),
    ("multi-claude route ~/work work", ""),
    ("multi-claude set work --renews 2026-11-10", _("record when the plan renews")),
    ("multi-claude add --help", _("details of one command")),
]


def grouped_command_names() -> List[str]:
    """COMMAND_GROUPS 里出现的全部子命令名（去掉 NAME 之类的参数占位）。"""
    names = []
    for _title, items in COMMAND_GROUPS:
        for shown, _text in items:
            for part in shown.split(","):
                names.append(part.split()[0])
    return names


def _help_epilog() -> str:
    lines = []
    for title, items in COMMAND_GROUPS:
        lines.append("{}:".format(title))
        for shown, text in items:
            lines.append("  {:<18}{}".format(shown, text))
        lines.append("")
    lines.extend(_examples_lines(_EXAMPLES))
    return "\n".join(lines)


def _examples_lines(examples: List[Tuple[str, str]]) -> List[str]:
    """帮助末尾的 Examples: 段。列宽按最长的命令算：固定列宽遇到长命令时说明会紧贴在命令后面，
    测试按“两个以上空格”切分命令与说明，贴住就切不开（方案 feature-renewal-date §5.1.4）。"""
    width = max(len(command) for command, _text in examples) + 2
    lines = [_("Examples:")]
    for command, text in examples:
        lines.append("  {}{}".format(command.ljust(width), text).rstrip())
    return lines


def _attach_examples(parser: argparse.ArgumentParser, examples: List[Tuple[str, str]]) -> None:
    """给子命令帮助末尾加 Examples: 段。示例要靠 RawDescriptionHelpFormatter 才能保留列对齐，
    但它对说明文字也不再折行，所以先把说明按 79 列折好；已手动加过 \\n 的说明是作者自己排过版的，原样保留。
    argparse 在打印帮助时才读这三个属性，子解析器建好后再设置同样生效（方案 feature-help-examples §3）。"""
    if "\n" not in (parser.description or ""):
        # 按显示宽度折行：中文按字数折会宽出将近一倍；英文时与 textwrap.wrap 逐字相同
        parser.description = "\n".join(wrap(parser.description or "", 79))
    parser.epilog = "\n".join(_examples_lines(examples))
    parser.formatter_class = argparse.RawDescriptionHelpFormatter


# 子命令帮助末尾的示例：覆盖该命令的全部选项（公共写选项 --verbose 除外），测试逐条解析核对。
_SET_EXAMPLES = [
    ("multi-claude set work --proxy 7901", _("set the proxy to http://127.0.0.1:7901")),
    ("multi-claude set work --proxy off", _("start claude-work without a proxy")),
    ("multi-claude set work --shared", _("link the shared items (default {})").format(DEFAULT_SHARED_DIR)),
    ("multi-claude set work --shared ~/claude-common", _("make ~/claude-common the shared directory for every account")),
    ("multi-claude set work --no-shared", _("remove the shared links of this account")),
    ("multi-claude set work --shared-exclude skills", _("do not link skills into this account")),
    ("multi-claude set work --shared-include skills", _("link skills again")),
    ("multi-claude set work --renews 2026-11-10", _("record the renewal date shown by the App Store / Google Play")),
    ("multi-claude set work --renews off", _("forget the renewal date")),
    ("multi-claude set work --renews 2026-11-10 --dry-run", _("show what would change without writing")),
]

_ADD_EXAMPLES = [
    ("multi-claude add work", _("create account work and its launcher claude-work")),
    ("multi-claude add work --proxy 7901 --shared", _("with a proxy and the shared items")),
    ("multi-claude add work --no-shared", _("keep the account without shared links")),
    ("multi-claude add work --shared-exclude skills", _("share everything except skills")),
    ("multi-claude add work --shared-include skills", _("share skills again")),
    ("multi-claude add work --renews 2026-11-10", _("also record the renewal date")),
    ("multi-claude add work --shared --adopt", _("take over shared links that already exist")),
    ("multi-claude add work --config-from home", _("copy settings.json from account home once")),
    ("multi-claude add work --dry-run", _("show what would be created")),
]

_LIST_EXAMPLES = [
    ("multi-claude list", _("accounts, plan, usage; RENEWS appears once a renewal date is set")),
    ("multi-claude list --offline", _("no token read, no network (RENEWS still shown)")),
    ("multi-claude list --no-refresh", _("never renew an expired access token")),
    ("multi-claude list --verbose", _("every field and the global settings")),
    ("multi-claude list --json", _('for scripts; each account has "renews" and "login_ends", or null')),
    ("multi-claude list --names", _("account names only")),
]

_RENEWS_LEGEND = [
    _("RENEWS: the date you recorded with `multi-claude set NAME --renews YYYY-MM-DD`;"),
    _("(25d) days left, (3d!) three days or less, (today!) renews today,"),
    _("(6d ago) passed: update it after the store renews."),
]

_LOGIN_ENDS_LEGEND = [
    _("LOGIN ENDS: when the login saved for the account stops working;"),
    _("(29d) days left, (5d!) ten days or less, (today!) ends today,"),
    _("(ended) sign in again with multi-claude login NAME."),
]

# 其余子命令帮助末尾的示例（方案 feature-help-examples §5.1.2）：合起来覆盖每个选项与固定取值，照抄即可运行；
# tests/test_help_examples.py 逐条解析、在沙箱里实跑，并核对没有漏掉的选项。add、set、list 的示例在上面单独定义。
_SUBCOMMAND_EXAMPLES = {
    "init": [
        ("multi-claude init --root ~/.cc --bin-dir ~/.local/bin", _("where account directories and launchers go")),
        ("multi-claude init --shared-dir ~/.claude-shared", _("directory whose items can be linked into accounts")),
        ("multi-claude init --shared-items agents,commands,skills,CLAUDE.md", _("items to share (this is the default)")),
        ("multi-claude init --root ~/.cc --dry-run --verbose", _("list every planned action without writing")),
    ],
    "migrate-default": [
        ("multi-claude migrate-default --dry-run", _("preview; without NAME, usually the login e-mail")),
        ("multi-claude migrate-default home", _("turn ~/.claude into account home, login kept")),
        ("multi-claude migrate-default home --proxy 7901", _("and give it a proxy")),
        ("multi-claude migrate-default home --copy --keep-backup", _("copy instead of rename; keep the original")),
        ("multi-claude migrate-default home --skip-process-check", _("do not check for running Claude Code (risky)")),
    ],
    "proxy": [
        ("multi-claude proxy work 7901", _("same as http://127.0.0.1:7901")),
        ("multi-claude proxy work https://proxy.example.com:8443", _("any http(s) URL without user or password")),
        ("multi-claude proxy work off", _("unset the proxy variables in claude-work")),
        ("multi-claude proxy work inherit --dry-run", _("keep the shell's proxy (default); preview only")),
    ],
    "netcheck": [
        ("multi-claude netcheck work", _("show the setting and test it now")),
        ("multi-claude netcheck work basic", _("the proxy Claude uses must accept connections")),
        ("multi-claude netcheck work strict --country JP", _("also exit country JP, direct and through the proxy")),
        ("multi-claude netcheck work --clash-tun on --clash-global off", _("only Clash TUN (not direct)")),
        ("multi-claude netcheck work --clash on", _("both Clash checks: TUN and global mode")),
        ("multi-claude netcheck work off --clash off --dry-run", _("turn the check off; preview only")),
    ],
    "clash-api": [
        ("multi-claude clash-api", _("show the controller")),
        ("multi-claude clash-api auto", _("find the running Clash / mihomo")),
        ("multi-claude clash-api 127.0.0.1:9097 --secret-stdin < secret.txt", _("set it by hand")),
        ("multi-claude clash-api off --dry-run", _("clear it; preview only")),
    ],
    "env": [
        ("multi-claude env work MAX_THINKING_TOKENS=8000", _("add or change a variable")),
        ("multi-claude env work --unset MAX_THINKING_TOKENS", _("remove it again")),
        ("multi-claude env --defaults MAX_THINKING_TOKENS=8000", _("for every account")),
        ("multi-claude env work DISABLE_TELEMETRY=1 --dry-run", _("preview only")),
    ],
    "args": [
        ("multi-claude args work -- --ide", _("claude-work always starts with --ide")),
        ("multi-claude args --defaults -- --ide", _("the same for every account")),
        ("multi-claude args work --", _("clear the fixed arguments of work")),
        ("multi-claude args work --dry-run -- --ide", _("preview only")),
    ],
    "remove": [
        ("multi-claude remove work", _("unregister work; directory and login stay")),
        ("multi-claude remove work --dry-run", _("preview only")),
    ],
    "apply": [
        ("multi-claude apply", _("rewrite launchers and links to match config.json")),
        ("multi-claude apply --dry-run --verbose", _("list every planned action without writing")),
        ("multi-claude apply -f accounts.json", _("adopt accounts.json as the new configuration")),
    ],
    "usage": [
        ("multi-claude usage", _("5-hour and 7-day usage of every account")),
        ("multi-claude usage work --json", _("one account, for scripts")),
        ("multi-claude usage --history", _("tokens per day, last 7 days")),
        ("multi-claude usage --history work --days 30 --by model", _("one account, 30 days, per model")),
        ("multi-claude usage --history --by day", _("per day (the default grouping)")),
    ],
    "doctor": [
        ("multi-claude doctor", _("check the setup and suggest fixes")),
        ("multi-claude doctor --verbose", _("also list the checks that passed")),
        ("multi-claude doctor --json", _("for scripts")),
        ("multi-claude doctor --network", _("also check that each account can reach Anthropic (uses the network)")),
    ],
    "route": [
        ("multi-claude route ~/work work", _("claude-auto uses work under ~/work")),
        ("multi-claude route ~/work --remove", _("remove that route")),
        ("multi-claude route --default home", _("use home where no route matches")),
        ("multi-claude route --no-default", _("run plain claude where no route matches")),
        ("multi-claude route ~/work work --dry-run", _("preview only")),
    ],
    "rename": [
        ("multi-claude rename work job", _("claude-work becomes claude-job")),
        ("multi-claude rename work job --dry-run", _("preview only")),
    ],
    "mcp": [
        ("multi-claude mcp work list", _("the MCP servers of work")),
        ("multi-claude mcp work add --scope user github -- npx -y @modelcontextprotocol/server-github", _("everything after the name goes to `claude mcp`")),
    ],
    "login": [
        ("multi-claude login work", _("runs `claude auth login` as work")),
    ],
    "which": [
        ("multi-claude which", _("the account claude-auto would use here")),
        ("multi-claude which ~/work", _("... in ~/work")),
    ],
    "run": [
        ("multi-claude run work", _("same as claude-work")),
        ("multi-claude run work -- claude --version", _("any command, with the environment of claude-work")),
        ("multi-claude run -- env", _("without a name: the account claude-auto would use here")),
    ],
    "path": [
        ("multi-claude path work", _("print the directory of work")),
    ],
    "code": [
        ("multi-claude code work ~/work", _("a separate VS Code window for work")),
        ("multi-claude code work . -- --disable-gpu", _("arguments after -- go to VS Code")),
    ],
    "restore": [
        ("multi-claude restore home --dry-run", _("preview moving home back to ~/.claude")),
        ("multi-claude restore home", _("undo migrate-default, login kept")),
        ("multi-claude restore home --skip-process-check", _("do not check for running Claude Code (risky)")),
    ],
    "export": [
        ("multi-claude export work ~/work-settings.tar.gz", _("settings, CLAUDE.md, agents, skills, MCP; no logins")),
    ],
    "import": [
        ("multi-claude import ~/work-settings.tar.gz home", _("into an existing account")),
        ("multi-claude import ~/work-settings.tar.gz home --dry-run", _("preview only")),
        ("multi-claude import ~/work-settings.tar.gz home --force", _("back up and replace items that differ")),
    ],
    "lang": [
        ("multi-claude lang", _("show the language and where it comes from")),
        ("multi-claude lang zh", _("show messages in Chinese")),
        ("multi-claude lang en", _("back to English (the default)")),
    ],
    "completion": [
        ("multi-claude completion --install", _("set up completion for your shell; stays current after upgrades")),
        ("multi-claude completion --uninstall", _("remove it again (install.sh will not add it back)")),
        ("multi-claude completion bash > ~/.local/share/bash-completion/completions/multi-claude", _("bash completion for your user")),
        ('multi-claude completion zsh > "${fpath[1]}/_multi-claude"', _("zsh: any directory on your fpath")),
        ("multi-claude completion fish > ~/.config/fish/completions/multi-claude.fish", _("fish: a saved copy, to redo after upgrades")),
        ("multi-claude completion powershell | Add-Content $PROFILE", _("PowerShell: add to your profile")),
    ],
    "statusline": [
        ("multi-claude statusline install ~/.claude/settings.json", _("record fresh usage from the status line")),
        ("multi-claude statusline uninstall ~/.claude/settings.json --dry-run", _("preview restoring the original command")),
    ],
    "handoff": [
        ("! multi-claude handoff home", _("inside a Claude session: hand it to home")),  # i18n: keep
        ("multi-claude handoff home --from work", _("the latest session of work in this directory")),
        ("multi-claude handoff home --from work --session 3c588340-1219-48df-a231-509866789487", _("a given session")),
        ("multi-claude handoff home --from work --force --dry-run", _("preview replacing a different copy")),
    ],
    "sessions": [
        ("multi-claude sessions", _("the 30 newest sessions of every account")),
        ("multi-claude sessions work --limit 10", _("one account, 10 sessions")),
        ("multi-claude sessions --grep importer --cmd", _("with the command that resumes each")),
        ("multi-claude sessions --limit 0 --json", _("every session, for scripts")),
        ("multi-claude conversations --grep importer", _("another name for sessions")),
    ],
    "artifacts": [
        ("multi-claude artifacts", _("the 30 newest artifacts of every account")),
        ("multi-claude artifacts work --grep report", _("one account, matching text")),
        ("multi-claude artifacts --path --cmd", _("with the source file and the resume command")),
        ("multi-claude artifacts --limit 0 --json", _("every artifact, for scripts")),
        ("multi-claude artifacts --add-index ~/notes/artifacts.json", _("also list the local pages in this index")),
        ("multi-claude artifacts --indexes", _("the registered local indexes and their page counts")),
        ("multi-claude artifacts --remove-index ~/notes/artifacts.json", _("stop listing the pages of that index")),
        ("multi-claude artifacts --no-local", _("published artifacts only, this time")),
    ],
}


def build_parser() -> argparse.ArgumentParser:
    # 子命令不传 help=，argparse 就不会把它们平铺成一列；改由 epilog 按用途分组列出（方案 feature-clearer-help §5.1.1）。
    # 新增子命令时必须同时写进 COMMAND_GROUPS，测试会核对两者一致。
    parser = argparse.ArgumentParser(
        prog="multi-claude",
        description=_("Manage multiple Claude Code accounts: separate CLAUDE_CONFIG_DIR directories,\n"
                      "per-account launchers, proxies, environment variables and arguments."),
        epilog=_help_epilog(), formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__,  # i18n: keep
                        # 3.8 的 argparse 默认说明没套 gettext，接管不到，这里显式给出
                        help=_("show program's version number and exit"))
    sub = parser.add_subparsers(dest="command", metavar="COMMAND", help=_("one of the commands listed below"))
    sub.required = True

    p_init = sub.add_parser("init", description=_("create or update the global settings"))
    p_init.add_argument("--root", help=_("directory that holds account directories (default ~/.cc)"))
    p_init.add_argument("--bin-dir", help=_("directory for claude-<name> launchers (default ~/.local/bin)"))
    p_init.add_argument("--shared-dir", help=_("directory whose items can be linked into accounts"))
    p_init.add_argument("--shared-items", help=_("comma-separated items to share "
                        "(default {})").format(",".join(DEFAULT_SHARED_ITEMS)))
    _add_write_options(p_init)

    p_mig = sub.add_parser("migrate-default", description=_("turn the default ~/.claude into a named account "
                                                   "without losing its login"))
    # 省略时依次取：未完成迁移记录里的名称、已有 default 身份账号的名称、~/.claude.json 里登录账号的邮箱。
    p_mig.add_argument("name", nargs="?")
    p_mig.add_argument("--copy", action="store_true",
                       help=_("copy and verify instead of renaming (used automatically across file systems)"))
    p_mig.add_argument("--keep-backup", action="store_true",
                       help=_("in copy mode, keep the original directory as a backup"))
    p_mig.add_argument("--proxy", help=_("proxy for the new account: port, URL, off or inherit"))
    p_mig.add_argument("--skip-process-check", action="store_true",
                       help=_("do not check whether Claude Code is running (at your own risk)"))
    _add_dry_run(p_mig)

    # 带 epilog 示例的子命令用 RawDescriptionHelpFormatter 保留换行；description 因此不再自动折行，须手动加 \n。
    p_add = sub.add_parser("add", description=_("add an account, adopt an existing directory, or change its options"),
                           epilog="\n".join(_examples_lines(_ADD_EXAMPLES)),
                           formatter_class=argparse.RawDescriptionHelpFormatter)
    _add_account_options(p_add, adopt=True)
    p_add.add_argument("--config-from", metavar="OTHER",
                       help=_("copy settings.json from account OTHER into this account once"))

    p_set = sub.add_parser("set", description=_("change an existing account: proxy, sharing and renewal date\n"
                                                "(use env, args, rename for the rest)"),
                           epilog="\n".join(_examples_lines(_SET_EXAMPLES)),
                           formatter_class=argparse.RawDescriptionHelpFormatter)
    _add_account_options(p_set, adopt=False)

    p_proxy = sub.add_parser("proxy", description=_("set the proxy of an account"))
    p_proxy.add_argument("name")
    p_proxy.add_argument("value", help=_("port (e.g. 7901), http(s) URL, off or inherit"))
    _add_write_options(p_proxy)

    p_netcheck = sub.add_parser("netcheck", description=_("set or test the network check run before each launch "
                                                          "of an account; a launch that fails it exits 5"))
    p_netcheck.add_argument("name")
    p_netcheck.add_argument("level", nargs="?", choices=NET_CHECK_LEVELS,
                            help=_("off: no proxy check; basic: the proxy Claude uses must accept connections; "
                                   "strict: also the exit country, direct and through the proxy (omit: keep the "
                                   "current level)"))
    p_netcheck.add_argument("--country", metavar="CC",
                            help=_("two-letter country code the strict level requires (default US)"))
    p_netcheck.add_argument("--clash", choices=("on", "off"),
                            help=_("both Clash checks: TUN on and global mode (same as --clash-tun and "
                                   "--clash-global together)"))
    p_netcheck.add_argument("--clash-tun", choices=("on", "off"),
                            help=_("require Clash / mihomo TUN on and a mode other than direct"))
    p_netcheck.add_argument("--clash-global", choices=("on", "off"),
                            help=_("require Clash / mihomo in global mode"))
    _add_write_options(p_netcheck)

    p_env = sub.add_parser("env", description=_("set or unset extra environment variables of a launcher"))
    p_env.add_argument("items", nargs="*", metavar="NAME|K=V",
                       help=_("account name (omit with --defaults) followed by K=V assignments"))
    p_env.add_argument("--defaults", action="store_true", help=_("change the defaults used by every account"))
    p_env.add_argument("--unset", action="append", default=[], metavar="K", help=_("remove a variable"))
    _add_write_options(p_env)

    # `args` 的参数列表在 argparse 之前从 argv 里切走（见 _split_args_command），这里只解析 `--` 之前的部分。
    p_args = sub.add_parser("args", description=_("replace the fixed arguments of a launcher: args NAME -- [ARG ...]"))
    p_args.add_argument("name", nargs="?")
    p_args.add_argument("--defaults", action="store_true", help=_("change the defaults used by every account"))
    _add_write_options(p_args)

    p_remove = sub.add_parser("remove", description=_("unregister an account (its directory and login are kept)"))
    p_remove.add_argument("name")
    _add_write_options(p_remove)

    p_apply = sub.add_parser("apply", description=_("converge all accounts to the configuration"))
    p_apply.add_argument("-f", "--file", help=_("use this file as the new configuration"))
    _add_write_options(p_apply)

    p_list = sub.add_parser("list", description=_("show accounts and their status; looks up each account's plan\n"
                            "and billing channel from Anthropic unless --offline is given"),
                            epilog="\n".join(_examples_lines(_LIST_EXAMPLES) + [""] + _RENEWS_LEGEND
                                             + [""] + _LOGIN_ENDS_LEGEND),
                            formatter_class=argparse.RawDescriptionHelpFormatter)
    list_mode = p_list.add_mutually_exclusive_group()
    list_mode.add_argument("--verbose", action="store_true",
                           help=_("show every field, the global settings and the keychain details"))
    list_mode.add_argument("--json", action="store_true", help=_("print machine-readable JSON (includes usage)"))
    list_mode.add_argument("--names", action="store_true", help=_("print only the account names, one per line"))
    # 隐藏入口：补全脚本在 --shared-exclude / --shared-include 之后调用它取共享项名（方案 feature-completion-values）。
    list_mode.add_argument("--shared-items", action="store_true", help=argparse.SUPPRESS)
    p_list.add_argument("--no-refresh", action="store_true",
                        help=_("do not renew an expired access token (never write to the login); "
                               "such accounts show 'token expired'"))
    p_list.add_argument("--offline", action="store_true",
                        help=_("skip the plan lookup: do not read access tokens and do not connect to the network"))

    p_usage = sub.add_parser("usage", description=_("show the last known 5-hour and 7-day usage of each account "
                                           "(from Claude Code's own cache; never reads credentials)"))
    p_usage.add_argument("name", nargs="?")
    p_usage.add_argument("--json", action="store_true", help=_("print machine-readable JSON"))
    p_usage.add_argument("--history", action="store_true",
                         help=_("show token usage counted from the session files on this machine instead"))
    p_usage.add_argument("--days", type=int, metavar="N", help=_("with --history: the last N days (default 7)"))
    p_usage.add_argument("--by", choices=("day", "model"), help=_("with --history: group by day (default) or model"))

    p_doctor = sub.add_parser("doctor", description=_("check the accounts, launchers and environment (read-only)"))
    p_doctor.add_argument("--json", action="store_true", help=_("print machine-readable JSON"))
    p_doctor.add_argument("--verbose", action="store_true", help=_("also list the checks that passed"))
    p_doctor.add_argument("--network", action="store_true",
                          help=_("also connect to api.anthropic.com and platform.claude.com through each account's "
                                 "proxy (sends no credentials)"))

    p_clash = sub.add_parser("clash-api", description=_("set the Clash / mihomo controller that the network check "
                                                        "reads TUN and mode from (a setting of this machine)"))
    p_clash.add_argument("address", nargs="?",
                         help=_("HOST:PORT of external-controller, unix:/PATH, \\\\.\\pipe\\NAME (Windows), "
                                "auto (find the running Clash / mihomo on this machine) or off"))
    p_clash.add_argument("--secret-stdin", action="store_true",
                         help=_("read the controller secret from one line of standard input; without it the "
                                "secret is cleared"))
    _add_write_options(p_clash)

    p_route = sub.add_parser("route", description=_("choose an account by directory for claude-auto: route DIR NAME, "
                                           "route DIR --remove, route --default NAME, route --no-default"))
    p_route.add_argument("path", nargs="?", metavar="DIR")
    p_route.add_argument("name", nargs="?", metavar="NAME")
    route_mode = p_route.add_mutually_exclusive_group()
    route_mode.add_argument("--remove", action="store_true", help=_("remove the route of DIR"))
    route_mode.add_argument("--default", metavar="NAME", help=_("account used when no route matches"))
    route_mode.add_argument("--no-default", action="store_true",
                            help=_("run plain claude when no route matches (the initial behaviour)"))
    _add_write_options(p_route)

    p_rename = sub.add_parser("rename", description=_("rename an account and its launcher; the directory and login stay"))
    p_rename.add_argument("old")
    p_rename.add_argument("new")
    _add_write_options(p_rename)

    # mcp 的 claude 参数在 argparse 之前从 argv 里切走（见 _split_args_command）。
    p_mcp = sub.add_parser("mcp", description=_("run `claude mcp ...` as an account: mcp NAME [ARG ...]"))
    p_mcp.add_argument("name")

    # login 的 claude 参数与 mcp 一样，在 argparse 之前从 argv 里切走（见 _split_args_command）。
    p_login = sub.add_parser("login", description=_("sign in to an account: runs `claude auth login` as that account: "
                                           "login NAME [ARG ...]"))
    p_login.add_argument("name")

    p_which = sub.add_parser("which", description=_("show which account claude-auto would use in DIR (default: here)"))
    p_which.add_argument("path", nargs="?", metavar="DIR")

    # run 的命令在 argparse 之前从 argv 里切走（见 _split_args_command）。
    p_run = sub.add_parser("run", description=_("run a command with the environment of an account's launcher: "
                                                "run [NAME] [-- COMMAND ...]; without COMMAND it runs claude, "
                                                "without NAME it uses the account claude-auto would choose here"))
    p_run.add_argument("name", nargs="?")

    p_path = sub.add_parser("path", description=_("print the directory of an account"))
    p_path.add_argument("name")

    # code 的 VS Code 参数与 run 一样，在 argparse 之前从第一个 `--` 处切走。
    p_code = sub.add_parser("code", description=_("open a separate VS Code instance with the environment of an "
                                                  "account (experimental): code NAME [PATH] [-- CODE_ARGS ...]"))
    p_code.add_argument("name")
    p_code.add_argument("path", nargs="?", metavar="PATH")

    p_restore = sub.add_parser("restore", description=_("undo migrate-default: move the account directory back to "
                                                        "~/.claude and unregister the account; the login is kept"))
    p_restore.add_argument("name")
    p_restore.add_argument("--skip-process-check", action="store_true",
                           help=_("do not check whether Claude Code is running (at your own risk)"))
    _add_dry_run(p_restore)

    p_export = sub.add_parser("export", description=_("write the settings of an account to FILE (.tar.gz): "
                                                      "settings.json, CLAUDE.md, agents, commands, skills, "
                                                      "output-styles and its MCP servers; never logins or sessions"))
    p_export.add_argument("name")
    p_export.add_argument("file", metavar="FILE")

    p_import = sub.add_parser("import", description=_("import a file written by `export` into an existing account"))
    p_import.add_argument("file", metavar="FILE")
    p_import.add_argument("name")
    p_import.add_argument("--force", action="store_true",
                          help=_("back up and replace items and MCP servers that differ"))
    _add_dry_run(p_import)

    p_lang = sub.add_parser("lang", description=_("show or set the language of multi-claude's messages; "
                                                  "MULTI_CLAUDE_LANG=en|zh overrides the setting for one run"))
    p_lang.add_argument("language", nargs="?", choices=i18n.LANGUAGES,
                        help=_("en or zh; without it, show the current language"))

    p_completion = sub.add_parser("completion", description=_("print a shell completion script, or set up (--install) / "
                                                              "remove (--uninstall) completion in your shell profile"))
    p_completion.add_argument("shell", nargs="?", choices=completion.SHELLS,
                              help=_("default for --install / --uninstall: the shell in $SHELL (PowerShell on Windows)"))
    completion_mode = p_completion.add_mutually_exclusive_group()
    completion_mode.add_argument("--install", action="store_true",
                                 help=_("add a setup to your shell profile that generates the completion each time a "
                                        "shell starts, so it stays current after upgrades"))
    completion_mode.add_argument("--uninstall", action="store_true",
                                 help=_("remove that setup; install.sh will not add it back"))
    # install.sh 专用：安装时尊重用户的关闭标记、认不出 shell 不算错；卸载时清理全部候选文件
    p_completion.add_argument("--auto", action="store_true", help=argparse.SUPPRESS)

    # 钩子 statusline-hook 不是子命令：它在 main 里先于 argparse 被拦下，不出现在帮助与补全中。
    p_statusline = sub.add_parser("statusline", description=_("record usage from Claude's status line: wrap (install) or "
                                                     "restore (uninstall) the statusLine command in a settings FILE"))
    p_statusline.add_argument("action", choices=("install", "uninstall"))
    p_statusline.add_argument("file", metavar="FILE")
    _add_dry_run(p_statusline)

    p_handoff = sub.add_parser("handoff", description=_("copy a Claude session to another account so that it can be resumed "
                                               "there: handoff TARGET [--from NAME] [--session ID]"))
    p_handoff.add_argument("target", metavar="TARGET")
    p_handoff.add_argument("--from", dest="source", metavar="NAME",
                           help=_("account that has the session (default: the account of the Claude session "
                                  "this runs in)"))
    p_handoff.add_argument("--session", metavar="ID",
                           help=_("session to copy (default: the current session, else the latest one here)"))
    p_handoff.add_argument("--force", action="store_true",
                           help=_("back up and replace a different copy of the session in TARGET"))
    _add_dry_run(p_handoff)

    p_sessions = sub.add_parser("sessions", description=_("list the Claude sessions of every account and every directory, "
                                                 "newest first; --cmd adds the command that resumes each "
                                                 "(read-only; also available as `conversations`): "
                                                 "sessions [NAME] [--grep TEXT] [--limit N] [--cmd] [--json]"))
    p_sessions.add_argument("name", nargs="?", metavar="NAME",
                            help=_("only this account (`default` is the unregistered ~/.claude)"))
    p_sessions.add_argument("--grep", metavar="TEXT",
                            help=_("only sessions whose title, directory or id contains TEXT (case-insensitive)"))
    p_sessions.add_argument("--limit", type=int, metavar="N",
                            help=_("show at most N sessions, 0 for all (default: 30, or all with --json)"))
    p_sessions.add_argument("--cmd", action="store_true",
                            help=_("also print the command that resumes each session (a CMD column when the "
                                   "terminal is wide enough, otherwise a line below each session); the SESSION ID "
                                   "column is then left out, since the command contains the id"))
    p_sessions.add_argument("--json", action="store_true", help=_("print machine-readable JSON"))

    p_artifacts = sub.add_parser("artifacts", description=_("list the artifacts published from the Claude sessions of "
                                                   "every account on this machine, and the local pages of the "
                                                   "registered local indexes, newest first: "
                                                   "artifacts [NAME] [--grep TEXT] [--limit N] [--path] [--cmd] "
                                                   "[--no-local] [--json]; artifacts --add-index FILE | "
                                                   "--remove-index FILE | --indexes"))
    p_artifacts.add_argument("name", nargs="?", metavar="NAME",
                             help=_("only artifacts owned by this account (`default` is the unregistered ~/.claude)"))
    p_artifacts.add_argument("--grep", metavar="TEXT",
                             help=_("only artifacts whose title, description, URL, directory, source file or session "
                                    "id contains TEXT (case-insensitive)"))
    p_artifacts.add_argument("--limit", type=int, metavar="N",
                             help=_("show at most N artifacts, 0 for all (default: 30, or all with --json)"))
    p_artifacts.add_argument("--cmd", action="store_true",
                             help=_("also print, below each artifact, the command that resumes the session that "
                                    "published it"))
    p_artifacts.add_argument("--path", action="store_true",
                             help=_("also print, below each artifact, the local file it was published from, marked "
                                    "(missing) when it no longer exists"))
    p_artifacts.add_argument("--no-local", action="store_true",
                             help=_("leave out the local pages of the registered local indexes"))
    p_artifacts.add_argument("--json", action="store_true", help=_("print machine-readable JSON"))
    # 登记本地清单的三个动作彼此互斥，也不能与上面的查询参数同用（_check_artifacts_index_args 里检查）
    index_mode = p_artifacts.add_mutually_exclusive_group()
    index_mode.add_argument("--add-index", metavar="FILE",
                            help=_("register a local index (a JSON file with an 'items' list) whose pages are listed "
                                   "too; registering it again only reports its page count"))
    index_mode.add_argument("--remove-index", metavar="FILE", help=_("stop listing the pages of this local index"))
    index_mode.add_argument("--indexes", action="store_true",
                            help=_("show the registered local indexes and how many pages each lists"))
    # 登记 / 撤销走 dispatch 的收敛写入，那里要读这两个写命令的公共选项；artifacts 不提供它们
    p_artifacts.set_defaults(dry_run=False, verbose=False)
    # add、set、list 的示例在 add_parser 时已传入；其余子命令在这里统一挂上（键必须是已定义的子命令名）。
    for name, examples in _SUBCOMMAND_EXAMPLES.items():
        _attach_examples(sub.choices[name], examples)
    return parser


def _add_dry_run(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--dry-run", action="store_true", help=_("show the planned actions without changing anything"))


def _add_account_options(parser: argparse.ArgumentParser, adopt: bool) -> None:
    """add 与 set 共用的选项；只有 add 有 --adopt（接管只在登记已有目录时有意义）。"""
    parser.add_argument("name")
    parser.add_argument("--proxy", help=_("port, URL, off or inherit (new accounts default to inherit)"))
    shared_group = parser.add_mutually_exclusive_group()
    # --shared 可带一个目录：不带时用已设置的共享目录（未设置则为 ~/.claude-shared），
    # 带 DIR 时把全局共享目录改为 DIR，所有开启共享的账号的链接都改指向它（方案 feature-set-command §5.1）。
    shared_group.add_argument("--shared", dest="shared_to", nargs="?", const=True, default=None, metavar="DIR",
                              help=_("link the shared items into this account; with DIR, also make DIR the shared "
                                     "directory for every account (default {})").format(DEFAULT_SHARED_DIR))
    shared_group.add_argument("--no-shared", dest="no_shared", action="store_true",
                              help=_("do not link shared items (default for new accounts)"))
    if adopt:
        parser.add_argument("--adopt", action="store_true",
                            help=_("take over existing links that already point to the shared items, "
                                   "so that turning sharing off later removes them too"))
    parser.add_argument("--shared-exclude", action="append", default=[], metavar="ITEM",
                        help=_("do not link this shared item into the account (repeatable); "
                               "the link multi-claude made is removed"))
    parser.add_argument("--shared-include", action="append", default=[], metavar="ITEM",
                        help=_("undo --shared-exclude for this item (repeatable)"))
    # 续费日由用户照着 App Store / Google Play 的订阅页手填：服务端接口给不出准确的到期日（方案 feature-renewal-date §1）。
    parser.add_argument("--renews", metavar="DATE",
                        help=_("renewal date of the subscription, YYYY-MM-DD as shown by the store; off to clear it"))
    _add_write_options(parser)


def _add_write_options(parser: argparse.ArgumentParser) -> None:
    """收敛类写命令的公共选项：默认只打印有变化的动作，--verbose 列出全部。"""
    _add_dry_run(parser)
    parser.add_argument("--verbose", action="store_true", help=_("also show items that are already up to date"))


def _split_args_command(argv: List[str]) -> Tuple[List[str], Optional[List[str]]]:
    """子命令是 `args` 时，把第一个 `--` 之后的全部内容取出来作为参数列表；
    子命令是 `mcp` 或 `login` 时，账号名之后的全部内容原样作为 `claude mcp` / `claude auth login` 的参数（不经 argparse）；
    子命令是 `run` / `code` 时，第一个 `--` 之后的内容是要运行的命令 / 传给 VS Code 的参数。

    不能用 argparse.REMAINDER：可选位置参数加 --defaults 加 REMAINDER 时，
    `args --defaults -- --settings s` 会被解析成账号名 `--settings`（方案 §5.1.2，实测 3.10/3.11/3.13）。
    返回 (交给 argparse 的部分, 参数列表)；不是这两个子命令时参数列表为 None。
    """
    command_index = None
    for index, token in enumerate(argv):
        if token == "--":
            break
        if not token.startswith("-"):
            command_index = index
            break
    if command_index is not None and argv[command_index] in ("mcp", "login"):
        command = argv[command_index]
        rest = argv[command_index + 1:]
        if rest and rest[0] in ("-h", "--help"):
            return argv, []
        if not rest or rest[0].startswith("-"):
            example = "multi-claude mcp NAME list" if command == "mcp" else "multi-claude login NAME"
            raise UsageError(_("{} needs an account name first, e.g. `{}`").format(command, example))
        return argv[:command_index + 2], rest[1:]
    if command_index is not None and argv[command_index] in ("run", "code"):
        # run 的命令（code 的 VS Code 参数）从第一个 `--` 之后原样取出；没有 `--` 与 `--` 后为空都表示“没有”。
        if "--" not in argv[command_index + 1:]:
            return argv, None
        separator = argv.index("--", command_index + 1)
        return argv[:separator], argv[separator + 1:]
    if command_index is None or argv[command_index] != "args":
        return argv, None
    try:
        separator = argv.index("--", command_index + 1)
    except ValueError:
        # 要求显式写 `--`：否则 `args work --resume` 这种写法里的参数会被误当成账号名或选项。
        if any(token in ("-h", "--help") for token in argv[command_index + 1:]):
            return argv, []
        raise UsageError(_("args needs `--` before the argument list, e.g. `multi-claude args NAME -- --ide` "
                           "(use `args NAME --` to clear)"))
    return argv[:separator], argv[separator + 1:]


UNSUPPORTED_PLATFORM = _("this platform is not supported yet (macOS, Linux and Windows only)")
# Windows 启动命令调用的隐藏子命令
LAUNCH_COMMAND = "launch"
LAUNCH_SEPARATOR = "--"
# 开启网络检查的 POSIX 启动命令在启动 Claude 前调用的隐藏子命令（launcher._net_check_lines 写死同一个名字）
NETGATE_COMMAND = "netgate"


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == [hook.HOOK_COMMAND]:
        # 状态栏每次刷新都会执行钩子：跳过参数解析、平台检查与迁移记录读取，尽快把进程交给原命令。
        if len(argv) != 2:
            error("usage: multi-claude {} COMMAND".format(hook.HOOK_COMMAND))  # i18n: keep
            return accounts.EXIT_USAGE
        return hook.main(argv[1:])
    # 放在钩子分支之后：状态栏每次刷新都走上面那条路，不为它读语言设置；放在 Windows 启动与 netgate 之前，
    # 启动被拒的提示才能按设置的语言显示。中文时接管 argparse 的自带文字，必须早于 build_parser()
    i18n.setup()
    if platform.IS_WINDOWS and argv[:1] == [LAUNCH_COMMAND]:
        # Windows 启动命令 claude-<名称>.cmd / claude-auto.cmd 的入口（方案 feature-windows-support D3）：
        # 不走 argparse，免得用户参数里的 --help 之类被当成本工具的选项；只在 Windows 上存在，POSIX 子命令集合不变。
        return cmd_launch(argv[1:])
    if argv[:1] == [NETGATE_COMMAND]:
        # 两平台都接受的隐藏子命令：只由开启了网络检查的 POSIX 启动命令调用（launcher._net_check_lines），
        # 不进 argparse、帮助与补全，账号名以 - 开头等情况也不会被当成选项（方案 feature-launch-gate §5.1.3）。
        try:
            return cmd_netgate(argv[1:])
        except ConfigError as exc:
            error(str(exc), phase="config")
            return accounts.EXIT_ERROR
        except OSError as exc:
            error("{}: {}".format(type(exc).__name__, exc))
            return accounts.EXIT_ERROR
    if platform.IS_WINDOWS and argv[:1] == [hook.CAPTURE_COMMAND]:
        # 状态栏钩子在 Windows 上不能 fork，改为起一个后台进程跑本命令采集用量（方案 F1）
        return hook.capture_main()
    if not argv:
        # 不带参数：新用户先看到怎么上手，已有配置的用户看到账号表（方案 feature-easier-onboarding §5.1.1）。
        return cmd_overview()
    argv = _resolve_command_alias(argv)
    parser = build_parser()
    unknown = _unknown_command(parser, argv) or _misplaced_account_name(argv)
    if unknown is not None:
        error(unknown)
        return accounts.EXIT_USAGE
    try:
        argv, launch_args = _split_args_command(argv)
    except UsageError as exc:
        error(str(exc))
        return accounts.EXIT_USAGE
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        # argparse 在参数错误时以 2 退出、--help/--version 以 0 退出，与本工具的退出码契约一致。
        return int(exc.code or 0)
    args.launch_args = launch_args

    if not platform.is_supported():
        error(UNSUPPORTED_PLATFORM)
        return accounts.EXIT_ERROR

    # completion 与 doctor 在读取迁移记录之前分派：前者不依赖任何状态，后者要把损坏的配置或
    # 迁移记录报告成检查项，而不是被下面的统一异常处理打断（方案 v0.2 §5.1.6）。
    if args.command == "completion":
        return cmd_completion(args)
    if args.command == "lang":
        # 不读配置与迁移记录：配置文件损坏时也要能先把语言切过来，再看懂后面的报错
        return cmd_lang(args.language)
    if args.command == "doctor":
        return cmd_doctor(args.json, args.verbose, args.network)

    try:
        notice = migrate.pending_journal_notice()
        if notice:
            warn(notice)
        # list 与 usage 只读：不加写锁，迁移未完成时也放行。
        if args.command == "list":
            return cmd_list(verbose=args.verbose, as_json=args.json, names_only=args.names, offline=args.offline,
                            refresh_tokens=not args.no_refresh, shared_items_only=args.shared_items)
        if args.command == "usage":
            if args.history:
                return cmd_usage_history(args.name, args.days, args.by or "day", args.json)
            if args.days is not None or args.by is not None:
                raise UsageError(_("--days and --by need --history"))
            return cmd_usage(args.name, args.json)
        if args.command == "sessions":
            # 只读：不加写锁，迁移未完成时也放行（与 list、usage 相同）。
            return cmd_sessions(args.name, args.grep, args.limit, args.json, args.cmd)
        if args.command == "artifacts":
            _check_artifacts_index_args(args)
            if args.indexes:
                return cmd_artifacts_indexes()
            if args.add_index is not None:
                # 出完交互页会自动重跑登记：已登记时在这里只读地报条数，不加锁、不写配置
                done = _precheck_add_index(args.add_index)
                if done is not None:
                    return done
            elif args.remove_index is not None:
                # 撤销一份没登记的清单什么都不用写：只读提示，不加锁、迁移未完成时也放行
                config, _unused = load_config()
                if _registered_index(config, args.remove_index) is None:
                    info(_("local index {} is not registered").format(args.remove_index))
                    return accounts.EXIT_OK
            else:
                # 只读：不加写锁，迁移未完成时也放行（与 sessions 相同）。
                return cmd_artifacts(args.name, args.grep, args.limit, args.json, args.cmd, args.path,
                                     local=not args.no_local)
            # 登记新清单或撤销：与其它写命令一样走写锁与收敛写入
        if args.command == "which":
            return cmd_which(args.path)
        if args.command == "statusline":
            # 只改用户指定的设置文件，不碰 config.json 与账号目录，所以不加写锁、迁移未完成时也放行。
            return cmd_statusline(args.action, args.file, args.dry_run)
        if args.command == "handoff":
            if notice:
                # 迁移进行到一半时账号目录可能正在搬动，复制进去的会话可能落在半迁移的目录里。
                error(_("finish the unfinished migration before running `handoff`"), phase="handoff")
                return accounts.EXIT_ERROR
            # 不加写锁：只读来源账号、只写目标账号的 projects/，不碰 config.json。
            return cmd_handoff(args.target, args.source, args.session, args.force, args.dry_run)
        if args.command == "login":
            if notice:
                # 与 mcp 相同：迁移进行到一半时账号目录可能正在搬动。
                error(_("finish the unfinished migration before running `login`"))
                return accounts.EXIT_ERROR
            # 不加写锁：凭据由 Claude 自己写入，登录过程需要浏览器交互，可能持续很久。
            return cmd_login(args.name, args.launch_args or [])
        if args.command in ("run", "path", "code"):
            if notice:
                # 与 mcp 相同：迁移进行到一半时账号目录可能正在搬动。
                error(_("finish the unfinished migration before running `{}`").format(args.command))
                return accounts.EXIT_ERROR
            # 只读配置、不加写锁：run 会把进程换成目标命令，可能运行很久。
            if args.command == "path":
                return cmd_path(args.name)
            if args.command == "code":
                return cmd_code(args.name, args.path, args.launch_args or [])
            return cmd_run(args.name, args.launch_args or [])
        if args.command == "mcp":
            if notice:
                # 迁移进行到一半时账号目录可能正在搬动，claude 写进去的内容可能落在半迁移的目录里。
                error(_("finish the unfinished migration before running `mcp`"))
                return accounts.EXIT_ERROR
            # 不加写锁：claude mcp 只改 Claude 自己的文件，可能需要交互（如远程服务器登录）。
            return cmd_mcp(args.name, args.launch_args or [])
        if args.command == "netcheck" and args.level is None and args.country is None and args.clash is None \
                and args.clash_tun is None and args.clash_global is None:
            # 不带修改项：显示设置并立即检查一次。只读，不加锁，迁移未完成时也放行。
            return cmd_netcheck_show(args.name)
        if args.command == "clash-api" and args.address is None:
            if args.secret_stdin:
                raise UsageError(_("--secret-stdin needs an ADDRESS"))
            return cmd_clash_api_show()
        if _blocked_by_migration(args, notice):
            return accounts.EXIT_ERROR
        found = _prepare_clash_find(args)
        if found is not None:
            return found
        with WriteLock():
            # 加锁前的检查与加锁之间，另一条命令可能刚开始一次迁移，拿到锁后再确认一次。
            if _blocked_by_migration(args, migrate.pending_journal_notice()):
                return accounts.EXIT_ERROR
            return dispatch(args)
    except migrate.JournalError as exc:
        error(_("{}. Check where the complete data of the unfinished migration is (the source, "
                "the target account directory, or a *.multi-claude-bak.* backup next to the source), "
                "make sure it is back at the source path, then delete the journal file").format(exc),
              phase="resume")
        return accounts.EXIT_ERROR
    except LockBusyError as exc:
        error(_("another multi-claude command is running (pid {})").format(exc.holder_pid or _("unknown")))
        return accounts.EXIT_ERROR
    except UsageError as exc:
        error(str(exc))
        return accounts.EXIT_USAGE
    except _RenameConflict as exc:
        error(_("account {!r} already exists").format(exc.args[0]))
        return accounts.EXIT_CONFLICT
    except _NotRegistered as exc:
        # 与 proxy 一致：对未登记的账号名返回 1。
        error(_("account {!r} is not registered{}").format(
            exc.args[0], "; " + exc.args[1] if len(exc.args) > 1 else ""))
        return accounts.EXIT_ERROR
    except ConfigError as exc:
        error(str(exc), phase="config")
        return accounts.EXIT_ERROR
    except OSError as exc:
        error("{}: {}".format(type(exc).__name__, exc))
        return accounts.EXIT_ERROR


def cmd_lang(language: Optional[str]) -> int:
    """lang 子命令：不给参数时显示当前语言及来源；给了 en / zh 就写进 <状态目录>/lang，下次运行起生效。

    语言单独存一个文件、不进 config.json：配置文件解析出错时，报错也要能按设置的语言显示。
    只写一个一行的文件并原子替换，不取写锁。环境变量 MULTI_CLAUDE_LANG 优先于该文件，设着时提醒一句。
    """
    if language is None:
        current, source = i18n.resolve()
        if source == i18n.SOURCE_ENV:
            print(_("{} (set by {})").format(current, i18n.ENV_VAR))
        elif source == i18n.SOURCE_FILE:
            print(_("{} (setting file {})").format(current, i18n.lang_file_path()))
        else:
            print(_("{} (default)").format(current))
        return accounts.EXIT_OK
    path = i18n.lang_file_path()
    try:
        atomic_write(path, language + "\n")
    except OSError as exc:
        error(_("cannot write {}: {}").format(path, exc))
        return accounts.EXIT_ERROR
    # 本进程改用新语言，确认句就用刚设的语言显示
    i18n.set_lang(language)
    # 从英文切到中文时，开头的 setup() 是按英文跑的，没给输出流加 errors="replace"；补一次，
    # 否则输出编码是 ascii 时打印中文确认句会崩（设置其实已写好）
    i18n.setup()
    info(_("language set to {} ({})").format(language, path))
    override = i18n.env_override()
    if override is not None:
        warn(_("{}={} is set in this shell; it decides the language until you unset it").format(i18n.ENV_VAR,
                                                                                               override))
    return accounts.EXIT_OK


def cmd_completion(args: argparse.Namespace) -> int:
    """打印补全脚本，或把“现场生成补全”的设置写进 / 移出 shell 配置文件（方案 feature-auto-completion）。"""
    if not (args.install or args.uninstall):
        if args.shell is None:
            print(_("completion: choose a shell ({}) or use --install").format(
                ", ".join(completion.SHELLS)), file=sys.stderr)
            return accounts.EXIT_USAGE
        print(completion.render(args.shell, build_parser()), end="")
        return accounts.EXIT_OK
    try:
        if args.install:
            outcomes, code = shellrc.install(args.shell, args.auto, os.environ)
        else:
            outcomes, code = shellrc.uninstall(args.shell, args.auto, os.environ)
    except shellrc.UsageError as exc:
        print(_("completion: {}").format(exc), file=sys.stderr)
        return accounts.EXIT_USAGE
    for item in outcomes:
        if item.error:
            print(_("error: completion: {}: {}").format(item.path, item.error), file=sys.stderr)
            continue
        if item.status == "absent" and args.auto:
            continue
        if item.status:
            suffix = _(" (open a new terminal)") if item.status in ("installed", "updated") else ""
            print(_("completion: {} {}{}").format(item.status, item.path, suffix))
        if item.note:
            print(_("completion: note: {}").format(item.note))
    return code


def _blocked_by_migration(args: argparse.Namespace, notice: Optional[str]) -> bool:
    # 迁移中途禁止其它写命令，防止根目录或账号在迁移过程中被改动。
    # export 没有 --dry-run；用 getattr，免得写命令里少一个选项就在这里崩溃
    if notice and args.command != "migrate-default" and not getattr(args, "dry_run", False):
        error(_("finish the unfinished migration before running `{}`").format(args.command))
        return True
    return False


def dispatch(args: argparse.Namespace) -> int:
    if args.command in ("export", "import"):
        # 两者都只读写这个账号的白名单条目与 .claude.json 的 mcpServers，不改 config.json 与启动命令。
        config, _unused = load_config()
        account = _registered(config, _checked_name(args.name))
        if args.command == "export":
            return bundle.export_account(config, account, args.file)
        return bundle.import_account(config, account, args.file, args.force, args.dry_run)
    if args.command == "restore":
        return restore.restore(_checked_name(args.name), args.skip_process_check, args.dry_run)
    if args.command == "migrate-default":
        name = _checked_name(args.name) if args.name is not None else _default_migration_name()
        proxy = _checked_proxy(args.proxy) if args.proxy is not None else None
        return migrate.migrate_default(name, None, args.copy, args.keep_backup, proxy,
                                       args.skip_process_check, args.dry_run)

    old, exists = load_config()
    new = old.copy()
    orphan_scope = accounts.NO_ORPHANS
    adopt_accounts = frozenset()
    # 写完后要检查“可变参数吞参”与“settings 覆盖代理”的账号；None 表示全部账号。
    warn_names: Optional[List[str]] = []
    adopted_dir: Optional[str] = None
    renamed: Optional[Tuple[str, str]] = None
    # --shared DIR 修改全局共享目录时记下 (旧值, 新值)，收敛成功后告诉用户所有共享账号都跟着改了。
    changed_shared_dir: Optional[Tuple[Optional[str], str]] = None
    # add --config-from：预检通过后要写入的 (目标路径, 文本, 权限位, 来源账号名)；None 表示不复制。
    config_copy: Optional[Tuple[str, str, int, str]] = None

    if args.command == "init":
        if args.root:
            new.root = args.root
        if args.bin_dir:
            new.bin_dir = args.bin_dir
        if args.shared_dir:
            new.shared_dir = args.shared_dir
        if args.shared_items is not None:
            items = [item.strip() for item in args.shared_items.split(",") if item.strip()]
            if any(item in (".", "..") or _has_path_char(item) for item in items):
                raise UsageError(_("--shared-items must be plain names without '/'"))
            unshareable = [item for item in items if is_unshareable(item)]
            if unshareable:
                raise UsageError(_("--shared-items must not include {}: it holds account-specific state").format(
                    ", ".join(unshareable)))
            new.shared_items = items
    elif args.command in ("add", "set"):
        name = _checked_name(args.name)
        account = new.find(name)
        if account is None and args.command == "set":
            raise _NotRegistered(name, _("use multi-claude add {} to create it").format(name))
        if args.command == "set" and not _has_account_option(args):
            raise UsageError(_("nothing to set; give at least one option, e.g. `multi-claude set {} --proxy 7901`")
                             .format(name))
        if account is None:
            account = Account(name)
            new.accounts[name] = account
            directory = accounts.account_dir(new, name)
            if os.path.isdir(directory):
                adopted_dir = directory
        if args.proxy is not None:
            account.proxy = _checked_proxy(args.proxy)
        if args.shared_to is not None:
            if args.shared_to is not True:
                changed_shared_dir = (new.shared_dir, _checked_shared_dir(args.shared_to))
                new.shared_dir = changed_shared_dir[1]
            elif not new.shared_dir:
                new.shared_dir = DEFAULT_SHARED_DIR
            account.shared = True
        elif args.no_shared:
            account.shared = False
        if args.renews is not None:
            account.renews = None if args.renews == "off" else _checked_renews(args.renews)
        _apply_shared_exclude(new, account, args.shared_exclude, args.shared_include)
        if getattr(args, "adopt", False):
            # 接管只对开启了共享的账号有意义；关闭状态下工具本来就不管这些软链。
            if not account.shared:
                raise UsageError(_("--adopt requires sharing to be on for {!r}; add --shared").format(account.name))
            adopt_accounts = frozenset([account.name.casefold()])
        if getattr(args, "config_from", None) is not None:
            config_copy = _plan_config_copy(new, account, args.config_from, args.verbose)
            if isinstance(config_copy, int):
                return config_copy
        warn_names = [account.name]
    elif args.command == "proxy":
        account = new.find(_checked_name(args.name))
        if account is None:
            error(_("account {!r} is not registered").format(args.name))
            return accounts.EXIT_ERROR
        account.proxy = _checked_proxy(args.value)
        warn_names = [account.name]
    elif args.command == "netcheck":
        account = new.find(_checked_name(args.name))
        if account is None:
            error(_("account {!r} is not registered").format(args.name))
            return accounts.EXIT_ERROR
        _apply_netcheck_changes(new, account, args)
    elif args.command == "clash-api":
        new.clash_api = _clash_api_from_args(args)
    elif args.command == "artifacts":
        done = _change_local_indexes(new, args)
        if done is not None:
            return done
    elif args.command == "env":
        target, assignments = _env_target(args)
        env = new.defaults_env if target is None else _registered(new, target).env
        for key in args.unset:
            # 删除不存在的键不算错误，重复执行结果相同（幂等）。
            env.pop(key, None)
        for key, value in assignments:
            env[key] = value
        warn_names = None if target is None else [target]
    elif args.command == "args":
        launch_args = _checked_args(args.launch_args or [])
        if args.defaults:
            if args.name is not None:
                raise UsageError(_("give either an account name or --defaults, not both"))
            new.defaults_args = launch_args
            warn_names = None
        else:
            if args.name is None:
                raise UsageError(_("args needs an account name or --defaults"))
            account = _registered(new, _checked_name(args.name))
            account.args = launch_args
            warn_names = [account.name]
    elif args.command == "route":
        _apply_route_args(args, new)
    elif args.command == "rename":
        old_name = _rename(new, args.old, args.new)
        orphan_scope = frozenset([old_name.casefold()])
        renamed = (old_name, args.new)
    elif args.command == "remove":
        name = _checked_name(args.name)
        account = new.find(name)
        if account is None:
            info(_("{} is not registered").format(name))
        else:
            del new.accounts[account.name]
        orphan_scope = frozenset([name.casefold()])
    elif args.command == "apply":
        orphan_scope = accounts.ALL_ORPHANS
        if args.file:
            new = _load_apply_file(args.file, old)
        warn_names = None

    code = accounts.converge(old, new, config_exists=exists, dry_run=args.dry_run, verbose=args.verbose,
                             orphan_scope=orphan_scope, adopt_accounts=adopt_accounts)
    if code == accounts.EXIT_OK and renamed is not None and not args.dry_run:
        info(_("renamed {} to {} (directory {} unchanged)").format(
            renamed[0], renamed[1], accounts.account_dir(new, renamed[1])))
    if code == accounts.EXIT_OK and config_copy is not None:
        code = _copy_settings(config_copy, args.dry_run)
    if args.command == "artifacts" and code == accounts.EXIT_OK:
        if args.add_index is not None:
            info(_("registered local index {} ({})").format(new.local_artifact_indexes[-1], _index_count_text(
                localartifacts.read_index(new.local_artifact_indexes[-1]))))
        else:
            info(_("removed local index {}").format(args.remove_index))
    if args.command == "netcheck" and code == accounts.EXIT_OK and not args.dry_run:
        changed = new.find(args.name)
        if changed is not None:
            info(_("network check of {}: {}").format(changed.name, _launchgate().scope_text(changed)
                                                  if changed.net_check.active else "off"))
    if code == accounts.EXIT_OK:
        accounts.warn_launch_settings(new, warn_names)
        if adopted_dir is not None:
            _warn_if_not_logged_in(adopted_dir)
        if args.command == "add" and not args.dry_run:
            _hint_next_step(new, args.name)
            _hint_bin_on_path(new, args.name)
        if args.command in ("add", "set") and not args.dry_run:
            if changed_shared_dir is not None and changed_shared_dir[0] != changed_shared_dir[1]:
                info(_("shared directory is now {} (was {}); links of every shared account point there").format(
                    changed_shared_dir[1], changed_shared_dir[0] or _("not set")))
            _hint_empty_shared_dir(new, args.name)
    return code


def _default_migration_name() -> str:
    """migrate-default 省略名称时的名称来源（方案 feature-everyday-commands §5.1.3），按顺序：

    1. 未完成迁移记录里的名称：续跑必须用同一个名字；
    2. 已有 default 身份账号的名称：迁移后重复执行仍是 already migrated，不会因邮箱名不同而判冲突；
    3. ~/.claude.json 里登录账号的邮箱（只读这一个字段，不读凭据）。
    """
    journal = migrate.load_journal()
    if journal is not None:
        return journal["name"]
    config, _unused = load_config()
    existing = config.default_account()
    if existing is not None:
        return existing.name
    path = os.path.join(os.path.expanduser("~"), ".claude.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        raise UsageError(_("migrate-default needs a NAME here: {} does not exist").format(path))
    except (OSError, ValueError) as exc:
        raise UsageError(_("migrate-default needs a NAME here: cannot read {} ({})").format(path, exc))
    oauth = data.get("oauthAccount") if isinstance(data, dict) else None
    email = oauth.get("emailAddress") if isinstance(oauth, dict) else None
    if not isinstance(email, str) or not email:
        raise UsageError(_("migrate-default needs a NAME here: {} has no login email").format(path))
    try:
        validate_name(email)
    except ValueError as exc:
        raise UsageError(_("migrate-default needs a NAME here: the login email cannot be an account name ({})")
                         .format(exc))
    info(_("using the name {} (the email of the login in {})").format(email, path))
    return email


_SETTINGS_FILE = "settings.json"


def _plan_config_copy(config: Config, account: Account, other_name: str, verbose: bool):
    """add --config-from 的预检，必须在收敛之前完成：任何一项不满足都退出，账号不登记、目录不创建。

    返回 (目标路径, 文本, 权限位, 来源账号名)、None（目标已是相同内容，不用复制）或退出码（int）。
    """
    other = config.find(_checked_name(other_name))
    if other is None:
        error(_("account {!r} is not registered").format(other_name))
        return accounts.EXIT_ERROR
    if other.name == account.name:
        raise UsageError(_("--config-from must name another account"))
    source = os.path.join(accounts.account_dir(config, other.name), _SETTINGS_FILE)
    source_kind = entry_kind(source)
    if source_kind == KIND_LINK:
        # 来源是软链说明它是共享条目：两个账号本来就读同一份，复制没有意义。
        error(_("{} of {} is a link (a shared item); nothing to copy").format(_SETTINGS_FILE, other.name),
              path=source)
        return accounts.EXIT_ERROR
    if source_kind != KIND_FILE:
        error(_("{} has no {} to copy").format(other.name, _SETTINGS_FILE), path=source)
        return accounts.EXIT_ERROR
    if (account.shared and _SETTINGS_FILE in config.shared_items
            and _SETTINGS_FILE not in account.shared_exclude):
        # 收敛会在目标处建共享软链，复制再把它换成普通文件：共享被悄悄断开，之后每次收敛都判冲突。
        error(_("{} shares {}; copying would replace the shared link. Exclude it first with "
                "--shared-exclude {}").format(account.name, _SETTINGS_FILE, _SETTINGS_FILE))
        return accounts.EXIT_CONFLICT
    try:
        with open(source, "r", encoding="utf-8") as handle:
            text = handle.read()
        mode = stat.S_IMODE(os.stat(source).st_mode)
    except (OSError, ValueError) as exc:
        error(_("cannot read {}: {}").format(source, exc), path=source)
        return accounts.EXIT_ERROR
    target = os.path.join(accounts.account_dir(config, account.name), _SETTINGS_FILE)
    target_kind = entry_kind(target)
    if target_kind == KIND_MISSING:
        return (target, text, mode, other.name)
    if target_kind == KIND_FILE and read_text(target) == text:
        if verbose:
            info(_("{} of {} already matches {} (unchanged)").format(_SETTINGS_FILE, account.name, other.name))
        return None
    error(_("{} already exists with different content; move it away first").format(target), path=target)
    return accounts.EXIT_CONFLICT


def _copy_settings(planned: Tuple[str, str, int, str], dry_run: bool) -> int:
    """收敛成功后写入预检读到的文本；写之前再确认目标仍不存在，避免覆盖收敛期间出现的软链或文件。"""
    target, text, mode, other_name = planned
    if dry_run:
        info(_("would copy {} from {}").format(_SETTINGS_FILE, other_name))
        return accounts.EXIT_OK
    if entry_kind(target) != KIND_MISSING:
        warn(_("{} appeared while adding the account; not copied").format(target))
        return accounts.EXIT_OK
    atomic_write(target, text, mode=mode)
    info(_("copied {} from {}").format(_SETTINGS_FILE, other_name))
    return accounts.EXIT_OK


def _apply_shared_exclude(config: Config, account: Account, exclude: List[str], include: List[str]) -> None:
    """add 的 --shared-exclude / --shared-include：先撤销再排除。只改配置，链接由随后的收敛计划处理。"""
    for item in exclude + include:
        if item in (".", "..") or _has_path_char(item) or not item:
            raise UsageError(_("shared items must be plain names without '/': {!r}").format(item))
    both = sorted(set(exclude) & set(include))
    if both:
        raise UsageError(_("{} given to both --shared-exclude and --shared-include").format(", ".join(both)))
    account.shared_exclude = [item for item in account.shared_exclude if item not in include]
    for item in exclude:
        if item not in account.shared_exclude:
            account.shared_exclude.append(item)
        if item not in config.shared_items:
            info(_("note: {} is not in shared.items; it takes effect only if added there").format(item))
    if exclude and not account.shared:
        info(_("note: sharing is off for {}; the exclusion applies once it is turned on").format(account.name))


def _apply_route_args(args: argparse.Namespace, new: Config) -> None:
    """route 的四种形式（互斥）：DIR NAME、DIR --remove、--default NAME、--no-default。"""
    if args.default is not None or args.no_default:
        if args.path is not None or args.name is not None:
            raise UsageError(_("--default and --no-default do not take DIR or NAME"))
        if args.no_default:
            new.route_default = None
            return
        new.route_default = _registered(new, _checked_name(args.default)).name
        return
    if args.path is None:
        raise UsageError(_("route needs DIR NAME, DIR --remove, --default NAME or --no-default"))
    path = routes.normalize_path(args.path, os.getcwd())
    try:
        expanded = validate_route_path(path)
    except ValueError as exc:
        raise UsageError(str(exc))
    existing = [index for index, rule in enumerate(new.route_rules) if expand(rule.path) == expanded]
    if args.remove:
        if args.name is not None:
            raise UsageError(_("route DIR --remove does not take NAME"))
        if not existing:
            info(_("{} has no route").format(path))
        new.route_rules = [rule for rule in new.route_rules if expand(rule.path) != expanded]
        return
    if args.name is None:
        raise UsageError(_("route DIR needs NAME (or --remove)"))
    account = _registered(new, _checked_name(args.name))
    if not os.path.isdir(expanded):
        warn(_("{} does not exist; the route is ignored until it does").format(path))
    rule = RouteRule(path, account.name)
    if existing:
        # 改指已有规则时保留它在列表中的位置：位置决定“物理路径相同的两条规则”谁生效。
        new.route_rules[existing[0]] = RouteRule(new.route_rules[existing[0]].path, account.name)
    else:
        new.route_rules.append(rule)


def _rename(new: Config, old: str, target: str) -> str:
    """改账号名：账号对象换键、dir 不变，路由引用跟着改。返回原登记的账号名。"""
    _checked_name(target)
    account = _registered(new, _checked_name(old))
    if account.name.casefold() == target.casefold():
        # 大小写不敏感的文件系统上新旧启动命令是同一个文件，删旧建新会互相覆盖。
        raise UsageError(_("only the letter case differs; renaming that way is not supported"))
    if new.find(target) is not None:
        # 交给收敛计划报冲突（退出码 3）：这里只需保证不覆盖已有账号。
        raise _RenameConflict(target)
    old_name = account.name
    del new.accounts[old_name]
    account.name = target
    new.accounts[target] = account
    new.route_rules = [RouteRule(rule.path, target) if rule.account == old_name else rule
                       for rule in new.route_rules]
    if new.route_default == old_name:
        new.route_default = target
    return old_name


class _RenameConflict(Exception):
    """rename 的新名字已被另一个账号使用，对应退出码 3。"""


def _account_process_env(name: str, gate_hint: Optional[str] = None) -> Tuple[Optional[dict], int]:
    """mcp 与 login 共用：检查账号可用，返回 (该账号的进程环境, 0)；不可用时返回 (None, 退出码)。

    给了 gate_hint（login）时在账号可用之后做启动前网络检查，未通过返回 (None, 5)；mcp 不检查（方案 §5.1.4）。
    """
    config, _unused = load_config()
    account = config.find(_checked_name(name))
    if account is None:
        error(_("account {!r} is not registered").format(name))
        return None, accounts.EXIT_ERROR
    process_env, code = _usable_account_env(config, account)
    if process_env is None:
        return None, code
    if gate_hint is not None:
        gate_code = _net_gate(config, account, gate_hint, process_env)
        if gate_code is not None:
            return None, gate_code
    if platform.which("claude", process_env.get("PATH")) is None:
        error(_("claude not found in PATH") + _CLAUDE_NOT_FOUND_HINT)
        return None, 127
    return process_env, accounts.EXIT_OK


def _usable_account_env(config: Config, account: Account) -> Tuple[Optional[dict], int]:
    """账号能否以启动命令的身份运行：目录存在，default 身份时 ~/.claude 仍指向它。返回 (进程环境, 0) 或 (None, 1)。"""
    directory = accounts.account_dir(config, account.name)
    if not os.path.isdir(directory):
        error(_("account directory does not exist: {}").format(directory))
        return None, accounts.EXIT_ERROR
    if account.identity == IDENTITY_DEFAULT and accounts.default_link_status(config, account) != "ok":
        # 与启动命令相同的保护：~/.claude 不再指向账号目录时，直接运行会落到别的目录。
        error(_("{} no longer points to {}; restore the link or run multi-claude migrate-default again").format(
            accounts.default_dir(), directory))
        return None, accounts.EXIT_ERROR
    return account_env(config, account, os.environ), accounts.EXIT_OK


def cmd_run(name: Optional[str], command: List[str]) -> int:
    """以账号启动命令的环境运行任意命令（方案 feature-everyday-commands §5.1.1）。

    不给命令时运行 claude 加账号的固定参数，与 claude-NAME 逐项一致；不给 NAME 时按 claude-auto 的路由选账号。
    成功时用 exec 把本进程换成目标命令，退出码与信号都由它决定，不会返回。
    """
    config, _unused = load_config()
    if name is not None:
        account = config.find(_checked_name(name))
        if account is None:
            error(_("account {!r} is not registered").format(name))
            return accounts.EXIT_ERROR
    else:
        account, rule = routes.resolve(config, os.getcwd())
        if account is None:
            if rule is not None or config.route_default is not None:
                error(_("the route for this directory uses account {!r}, which is not registered; run "
                        "`multi-claude doctor`").format(rule.account if rule else config.route_default))
                return accounts.EXIT_ERROR
            raise UsageError(_("no route or default account applies here; give the account name, "
                               "e.g. `multi-claude run NAME`"))
        # 提示写 stderr：stdout 留给目标命令，`run -- cmd | …` 才不会混进这一行。
        print(_("[multi-claude] run: using account {} ({})").format(
            account.name, _("route ") + rule.path if rule is not None else _("default")), file=sys.stderr)
    if not command:
        # 固定参数按启动命令的规则展开 `~`（launcher.render），两种启动方式收到的参数才逐项相同。
        command = ["claude"] + [launcher.expand_value(arg) for arg in config.effective_args(account)]
    return _exec_as(config, account, command,
                    not_found_hint=_CLAUDE_NOT_FOUND_HINT if command[0] == "claude" else "",
                    gate_hint="multi-claude run {}".format(account.name))


# 找不到 claude 时附上的官方安装方法（https://code.claude.com/docs/en/setup，2026-10-03 核对）。
# 只用于 multi-claude 自己的报错：启动命令里的文字不改，改了所有启动命令都会变成过期。
_CLAUDE_NOT_FOUND_HINT = (_("; install Claude Code: {} (other ways: https://code.claude.com/docs/en/setup)").format(
    "irm https://claude.ai/install.ps1 | iex" if platform.IS_WINDOWS  # i18n: keep
    else "curl -fsSL https://claude.ai/install.sh | bash"))  # i18n: keep


def _call_command(command: List[str], process_env: dict) -> int:
    """运行子程序并等它结束，返回它的退出码（mcp、login 共用；Windows 上 run / code / launch 也用它）。

    POSIX 与原实现相同。Windows 没有 exec（os.exec* 是另起进程后父进程立即退出，控制台会乱），所以等子进程结束：
    - 按 PATH 找完整路径，不查当前目录：项目目录里放一个 claude.cmd 不能被执行到；
    - Ctrl+C 会发给同一控制台里的所有进程，本进程忽略它，交给 Claude 自己处理，否则本进程先退出、Claude 被留在后台。
    """
    if not platform.IS_WINDOWS:
        return subprocess.call(command, env=process_env)
    executable = platform.which(command[0], process_env.get("PATH"))
    if executable is None:
        error(_("{} not found in PATH").format(command[0]))
        return 127
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    return subprocess.call([executable] + command[1:], env=process_env)


def cmd_launch(argv: List[str]) -> int:
    """Windows 启动命令的实际执行者：`launch NAME -- ARGS` 对应 claude-NAME.cmd，`launch -- ARGS` 对应 claude-auto.cmd。

    输出与失败文案逐条对齐 POSIX 的 sh 模板（launcher.render、routes.render_router），而不是 run 的报错：
    启动命令的表现必须与直接运行 claude 一样，不打印“using account”，报错不带 [multi-claude] 前缀。
    """
    if LAUNCH_SEPARATOR not in argv or argv.index(LAUNCH_SEPARATOR) > 1:
        sys.stderr.write("multi-claude: usage: multi-claude launch [NAME] -- [ARGS...]\n")  # i18n: keep
        return accounts.EXIT_USAGE
    separator = argv.index(LAUNCH_SEPARATOR)
    name = argv[0] if separator == 1 else None
    user_args = argv[separator + 1:]
    try:
        config, _unused = load_config()
        if name is None:
            account, rule = routes.resolve(config, os.getcwd())
            target = rule.account if rule is not None else config.route_default
            if account is None and target is not None:
                # POSIX 版此时 exec 一个不存在的启动命令，sh 报 not found 并以 127 退出
                sys.stderr.write(_("multi-claude: account {!r} used by the route is not registered; "
                                   "run multi-claude doctor\n").format(target))
                return 127
            if account is None:
                # 没有规则也没有默认账号：原样运行 claude，不加账号环境与固定参数
                return _launch_claude(["claude"] + user_args, dict(os.environ))
        else:
            account = config.find(name)
            if account is None:
                sys.stderr.write(_("multi-claude: account {!r} is not registered; run multi-claude apply\n").format(name))
                return accounts.EXIT_ERROR
        directory = accounts.account_dir(config, account.name)
        if not os.path.isdir(directory):
            sys.stderr.write(_("multi-claude: account directory does not exist: {}\n").format(directory))
            return accounts.EXIT_ERROR
        if account.identity == IDENTITY_DEFAULT and accounts.default_link_status(config, account) != "ok":
            sys.stderr.write(_("multi-claude: {} no longer points to {}; restore the link or run "
                               "multi-claude migrate-default again\n").format(accounts.default_dir(), directory))
            return accounts.EXIT_ERROR
        # 与 POSIX 启动命令的顺序相同：目录 → 链接 → 网络检查 → claude 是否存在
        gate_code = _net_gate(config, account, "claude-" + account.name)
        if gate_code is not None:
            return gate_code
        command = (["claude"] + [launcher.expand_value(arg) for arg in config.effective_args(account)]
                   + user_args)
        return _launch_claude(command, account_env(config, account, os.environ))
    except (ConfigError, OSError) as exc:
        sys.stderr.write("multi-claude: {}\n".format(exc))  # i18n: keep
        return accounts.EXIT_ERROR


def _launch_claude(command: List[str], process_env: dict) -> int:
    # 文案与 sh 模板相同，不带安装提示：启动命令里的文字与 POSIX 版保持一致
    if platform.which(command[0], process_env.get("PATH")) is None:
        sys.stderr.write(_("multi-claude: claude not found in PATH\n"))
        return 127
    return _call_command(command, process_env)


def _exec_as(config: Config, account: Account, command: List[str], not_found_hint: str = "",
             gate_hint: Optional[str] = None) -> int:
    """run 与 code 共用：账号可用时以它的启动命令环境 exec 目标命令，成功则不返回。

    返回值只出现在失败时：账号不可用 1，网络检查未通过 5，PATH 中找不到命令 127。
    gate_hint 只由 run 传入；code 在建目录之前自己检查，这里不再查第二次。
    """
    process_env, code = _usable_account_env(config, account)
    if process_env is None:
        return code
    if gate_hint is not None:
        gate_code = _net_gate(config, account, gate_hint, process_env)
        if gate_code is not None:
            return gate_code
    if platform.which(command[0], process_env.get("PATH")) is None:
        error(_("{} not found in PATH{}").format(command[0], not_found_hint))
        return 127
    sys.stdout.flush()
    sys.stderr.flush()
    if platform.IS_WINDOWS:
        return _call_command(command, process_env)
    # exec 失败（权限、格式错误）抛 OSError，由 main 统一按退出码 1 报告。
    os.execvpe(command[0], command, process_env)
    return accounts.EXIT_ERROR  # 不会执行到这里：execvpe 成功后不返回


# code 依赖的未公开行为由 2026-10-02 实测确认的版本（方案 feature-vscode-launch §1.1）。
VSCODE_VERIFIED_WITH = "VS Code 1.139.1, extension 2.1.286"  # i18n: keep
# macOS 的 unix 套接字路径上限是 104 字节，VS Code 在 macOS 上把主套接字放在用户数据目录下（形如 1.13-main.sock，
# 约 15 字节，见 VS Code out/main.js 构造套接字路径的函数）；Linux 设了 XDG_RUNTIME_DIR 时不放在这里。
_SOCKET_DIR_WARN_LENGTH = 80
_CODE_NOT_FOUND_HINT = _("; in VS Code run \"Shell Command: Install 'code' command in PATH\"")


def cmd_code(name: str, path: Optional[str], code_args: List[str]) -> int:
    """以账号环境打开一个独立的 VS Code 实例（实验功能，方案 feature-vscode-launch §5.1）。

    必须给每个账号单独的 --user-data-dir：VS Code 已在运行时，同一用户数据目录的请求会转给已运行的实例，
    新窗口沿用那个实例的环境，账号就不生效了。目录按账号目录名存放，rename 后数据仍在原处。
    """
    warn(_("experimental: code relies on undocumented behaviour of VS Code and the Claude Code extension "
           "(verified with {})").format(VSCODE_VERIFIED_WITH))
    config, _unused = load_config()
    account = config.find(_checked_name(name))
    if account is None:
        error(_("account {!r} is not registered").format(name))
        return accounts.EXIT_ERROR
    # 先确认账号可用、找得到 code 命令，再建目录：任何失败都不留下空的用户数据目录。
    process_env, code = _usable_account_env(config, account)
    if process_env is None:
        return code
    gate_code = _net_gate(config, account, "multi-claude code {}".format(account.name), process_env)
    if gate_code is not None:
        return gate_code
    if platform.which("code", process_env.get("PATH")) is None:
        error(_("code not found in PATH{}").format(_CODE_NOT_FOUND_HINT))
        return 127
    data_dir = _private_dirs(expand(config.root), [".apps", account.dir, "vscode"])
    if sys.platform == "darwin":
        if len(data_dir) > _SOCKET_DIR_WARN_LENGTH:
            warn(_("{} is long; VS Code's socket path inside it may exceed the 104-byte limit").format(data_dir))
        warn(_("on macOS, code passes the whole environment (including this account's variables) to "
               "`open --env`, so the values are briefly visible in the process list"))
    command = ["code", "--user-data-dir", data_dir] + ([path] if path else []) + list(code_args)
    return _exec_as(config, account, command, not_found_hint=_CODE_NOT_FOUND_HINT)


def _net_gate(config: Config, account: Account, hint: str, process_env: Optional[dict] = None) -> Optional[int]:
    """启动前网络检查（方案 feature-launch-gate §5.1.4）：返回 None 表示放行，否则返回调用方应直接返回的退出码。

    未开启、或账号目录不存在时不检查：目录错误交给原有路径报告，与启动命令里“目录 → 检查 → claude”的顺序一致。
    失败返回 EXIT_NETCHECK（5），此时没有启动任何程序；Ctrl+C 中断检查返回 130（与 shell 的 SIGINT 约定一致）。
    process_env 是调用方已算好的子进程环境：放行后从里面删掉跳过变量，Claude 及其子进程不继承“跳过”，
    否则在 Claude 里再开一个开启检查的账号也会被跳过。
    """
    if not account.net_check.active or not os.path.isdir(accounts.account_dir(config, account.name)):
        return None
    try:
        failure = _launchgate().gate(config, account, hint)
    except KeyboardInterrupt:
        sys.stderr.write(_("multi-claude: network check interrupted\n"))
        return 130
    if process_env is not None:
        process_env.pop(NETCHECK_SKIP_ENV, None)
    if failure is None:
        return None
    sys.stderr.write(failure + "\n")
    sys.stderr.flush()
    return accounts.EXIT_NETCHECK


def cmd_netgate(argv: List[str]) -> int:
    """隐藏子命令 `netgate NAME`：开启网络检查的 POSIX 启动命令在启动 Claude 前调用，通过返回 0，未通过返回 5。"""
    if len(argv) != 1:
        sys.stderr.write(_("multi-claude: usage: multi-claude {} NAME\n").format(NETGATE_COMMAND))
        return accounts.EXIT_USAGE
    config, exists = load_config()
    account = config.find(argv[0]) if exists else None
    if account is None:
        # 带上配置路径：启动命令在运行时读配置，换了 XDG_CONFIG_HOME 就会读到另一份（方案 §3）。
        error(_("account {!r} is not registered in {}").format(argv[0], config_path()))
        return accounts.EXIT_ERROR
    gate_code = _net_gate(config, account, "claude-" + account.name)
    return accounts.EXIT_OK if gate_code is None else gate_code


def _launchgate():
    """延迟导入网络检查模块：只有真正要检查或显示检查设置时才加载它，
    未开启检查的账号（Windows 上每次 `.cmd` 启动都经过 cli）启动速度不受影响。"""
    from . import launchgate
    return launchgate


def cmd_netcheck_show(name: str) -> int:
    """`netcheck NAME`：显示设置并立即检查一次，逐项列出（不在第一个失败处停下）。只读、不加锁。"""
    config, exists = load_config()
    account = config.find(_checked_name(name)) if exists else None
    if account is None:
        error(_("account {!r} is not registered").format(name))
        return accounts.EXIT_ERROR
    if not account.net_check.active:
        print(_("network check is off for {}").format(account.name))
        return accounts.EXIT_OK
    print(_("network check of {}: {}").format(account.name, _launchgate().scope_text(account)))
    try:
        results = _launchgate().run_checks(config, account, stop_on_failure=False)
    except KeyboardInterrupt:
        sys.stderr.write(_("multi-claude: network check interrupted\n"))
        return 130
    gate = _launchgate()
    for result in results:
        # 项名与说明和启动被拒时的提示一致；失败项下给同样的可能原因与修法（方案 feature-netgate-readable §5.1.5）。
        print(_("{:<4} {}: {} ({} ms)").format("ok" if result.ok else "fail", gate.item_label(result.item, result.tun),
                                            gate.check_detail(result), result.elapsed_ms))
        if not result.ok:
            for key, text in gate.hint_lines(result, account):
                # 标签按显示宽度补齐：中文标签每字占两格，按字数补会让正文错位
                print("       " + pad(gate.hint_label(key), 7) + " " + text)
    return accounts.EXIT_OK if all(result.ok for result in results) else accounts.EXIT_NETCHECK


def cmd_clash_api_show() -> int:
    """`clash-api`：显示 Clash 接口设置；secret 只说有没有设置，不显示内容。"""
    config, _unused = load_config()
    if config.clash_api is None:
        print(_("Clash controller is not set"))
    else:
        print(_("Clash controller: {} (secret {})").format(config.clash_api.address,
                                                         _("set") if config.clash_api.secret else _("not set")))
    return accounts.EXIT_OK


def _apply_netcheck_changes(config: Config, account: Account, args: argparse.Namespace) -> None:
    """按 netcheck 的写形态修改账号设置；按改完后的结果校验，不合法时抛 UsageError（退出 2）。

    与 multi-codex 不同，不因代理是 inherit / off 拒绝设置：Claude 实际用的代理可能来自终端或账号的
    settings.json，要到启动时才能定；此刻算出的线路会让启动被拒时只 warn（方案 §5.1.5）。
    """
    check = account.net_check
    if args.level is not None:
        check.level = args.level
    if args.country is not None:
        try:
            check.country = normalize_country(args.country)
        except ValueError as exc:
            raise UsageError(str(exc))
    _check_clash_flags(args)
    if args.clash is not None:
        check.clash_tun = check.clash_global = args.clash == "on"
    if args.clash_tun is not None:
        check.clash_tun = args.clash_tun == "on"
    if args.clash_global is not None:
        check.clash_global = args.clash_global == "on"
    if args.country is not None and not check.active:
        # 未开启的账号不保存检查设置（Account.to_dict 只在开启时写 net_check），明说一句，免得以为已记下。
        warn(_("the network check of {} is off, so --country is not saved; turn it on with "
               "`multi-claude netcheck {} strict --country {}`").format(account.name, account.name, check.country))
    problem = _launchgate().setting_warning(config, account)
    if problem:
        warn(problem)
    if check.clash_global and not check.clash_tun:
        # 只查全局防不住直连回落：Claude 不走代理端口时 Clash 根本接不到这些流量。每次写都提醒，不只在改动时。
        warn(_("global mode without TUN only covers traffic sent to the proxy port; a direct connection is not "
               "caught. Add --clash-tun on to cover it"))
    found = getattr(args, "found_clash", None)
    if check.clash and config.clash_api is not None and found is not None:
        # 加锁前找到了接口，但等锁期间另一条命令已经设好了接口：不覆盖，说明一句，免得以为已写入。
        info(_("a Clash controller was set meanwhile ({}); the one found is not used").format(config.clash_api.address))
    if check.clash and config.clash_api is None:
        if found is not None:
            # 加锁前已找到本机 Clash 接口（_prepare_clash_find），随本次写入一起保存。
            config.clash_api = found
        else:
            # 允许先设账号再设接口；启动时会失败并提示设置接口。
            warn(_("the Clash controller is not set; launches of {} will be refused until you run "
                   "`multi-claude clash-api auto` or `multi-claude clash-api ADDRESS`").format(account.name))


def _check_clash_flags(args: argparse.Namespace) -> None:
    """--clash 是两项一起的简写，与单项开关同时给出时含义不清，直接拒绝（退出 2）。"""
    if args.clash is not None and (args.clash_tun is not None or args.clash_global is not None):
        raise UsageError(_("--clash sets both Clash checks; use it alone or use --clash-tun / --clash-global"))


def _prepare_clash_find(args: argparse.Namespace) -> Optional[int]:
    """加锁前找本机 Clash 接口（方案 §5.1.5），结果放在 args.found_clash 供写命令使用。

    只在两种情况下查找：`clash-api auto`；netcheck 开启 Clash 检查而接口尚未设置。查找要枚举进程
    （Windows 上最长等 90 秒），所以放在迁移检查之后、写锁之前，不长时间占着锁。返回 None 继续，
    返回整数时调用方直接以它退出；参数冲突抛 UsageError（退出 2），在查找之前判断，免得白等。
    """
    args.found_clash = None
    if args.command == "clash-api" and args.address is not None and args.address.lower() == "auto":
        if args.secret_stdin:
            raise UsageError(_("--secret-stdin cannot be used with auto; mihomo does not check the secret on a "
                               "unix socket or named pipe, and a TCP secret is read from Clash itself"))
        return _find_clash(args, required=True)
    if args.command != "netcheck":
        return None
    _check_clash_flags(args)
    if "on" not in (args.clash, args.clash_tun, args.clash_global):
        return None
    config, exists = load_config()
    if not exists or config.find(args.name) is None or config.clash_api is not None:
        # 账号未登记交给 dispatch 照常报错；接口已设置则不覆盖。
        return None
    _find_clash(args, required=False)
    return None


def _find_clash(args: argparse.Namespace, required: bool) -> Optional[int]:
    from . import clashfind
    api, detail, notes = clashfind.find_controller()
    if api is None:
        if not required:
            if args.verbose:
                for note in notes:
                    _find_note("  " + note, prefix=False)
            return None
        error(_("no working Clash / mihomo controller found; is Clash running? Set one by hand with "
                "`multi-claude clash-api ADDRESS`"))
        for note in notes or [_("no Clash / mihomo process or configuration file was found")]:
            _find_note("  " + note, prefix=False)
        return accounts.EXIT_ERROR
    if args.verbose:
        for note in notes:
            _find_note("  " + note, prefix=False)
    _find_note(_("found Clash controller {} ({})").format(api.address, detail))
    args.found_clash = api
    return None


def _find_note(message: str, prefix: bool = True) -> None:
    """查找过程的说明写 stderr：stdout 留给写命令的动作行；说明里只有地址与来源，不含 secret。"""
    sys.stdout.flush()
    sys.stderr.write("{}{}\n".format(LOG_PREFIX + " " if prefix else "", message))


def _clash_api_from_args(args: argparse.Namespace) -> Optional[ClashApi]:
    """clash-api 的写形态：返回新设置，off 返回 None。secret 只从标准输入读，不接受命令行参数（ps 可见）。

    auto 时返回加锁前已找到的设置（_prepare_clash_find）。
    """
    if args.address.lower() == "auto":
        return args.found_clash
    if args.address.lower() == "off":
        if args.secret_stdin:
            raise UsageError(_("--secret-stdin cannot be used with off"))
        return None
    try:
        address = normalize_clash_address(args.address)
    except ValueError as exc:
        raise UsageError(str(exc))
    secret = ""
    if args.secret_stdin:
        secret = sys.stdin.readline().rstrip("\r\n")
        if not secret:
            raise UsageError(_("no secret was read from standard input"))
    return ClashApi(address, secret)


def _private_dirs(root: str, parts: List[str]) -> str:
    """在 root 下逐级创建 parts，每一级都只允许本人访问（makedirs 的 mode 受 umask 影响，所以再 chmod）。"""
    path = root
    for part in parts:
        path = os.path.join(path, part)
        os.makedirs(path, mode=0o700, exist_ok=True)
        os.chmod(path, 0o700)
    return path


def cmd_path(name: str) -> int:
    """打印账号目录；目录不存在时照样打印，但以 1 退出，脚本里 `cd "$(multi-claude path X)"` 不会静默进错目录。"""
    config, _unused = load_config()
    account = config.find(_checked_name(name))
    if account is None:
        error(_("account {!r} is not registered").format(name))
        return accounts.EXIT_ERROR
    directory = accounts.account_dir(config, account.name)
    print(directory)
    if not os.path.isdir(directory):
        error(_("account directory does not exist: {}").format(directory))
        return accounts.EXIT_ERROR
    return accounts.EXIT_OK


def cmd_mcp(name: str, claude_args: List[str]) -> int:
    """以账号的身份环境运行 `claude mcp …`；不带固定参数（见 env.py 说明）。"""
    process_env, code = _account_process_env(name)
    if process_env is None:
        return code
    return _call_command(["claude", "mcp"] + claude_args, process_env)


# 只用于判断“账号名看起来像邮箱”，以便给登录页预填；不做完整的邮箱校验。
_EMAIL_LIKE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def cmd_login(name: str, claude_args: List[str]) -> int:
    """以账号的身份环境运行 `claude auth login …`（方案 feature-easier-onboarding §5.1.4）。

    凭据由 Claude 自己写入该账号的钥匙串条目或凭据文件，本命令不读写凭据。
    不带账号的固定参数：取多个值的选项会把 `auth login` 当成自己的值吞掉（同 mcp）。
    """
    process_env, code = _account_process_env(name, gate_hint="multi-claude login {}".format(name))
    if process_env is None:
        return code
    login_args = list(claude_args)
    if _EMAIL_LIKE.match(name) and not any(arg == "--email" or arg.startswith("--email=") for arg in login_args):
        login_args += ["--email", name]
    return _call_command(["claude", "auth", "login"] + login_args, process_env)


def cmd_overview() -> int:
    """不带参数时的输出：没有配置就给上手步骤，有配置就显示账号表。"""
    if not platform.is_supported():
        # 与其它命令一致：不支持的平台上先报平台错误，不给出走不通的上手步骤。
        error(UNSUPPORTED_PLATFORM)
        return accounts.EXIT_ERROR
    if not os.path.exists(config_path()):
        print(_GETTING_STARTED, end="")
        return accounts.EXIT_OK
    code = main(["list"])
    if code == accounts.EXIT_OK:
        print(_("All commands: multi-claude --help"))
    return code


_GETTING_STARTED = """multi-claude runs several Claude Code accounts side by side, each with its own launcher.

Get started:
  multi-claude add work      create the account "work" and the launcher claude-work
  multi-claude login work    sign in to that account
  claude-work                start Claude Code with it

Already have a login in ~/.claude? It keeps working as plain `claude`;
`multi-claude migrate-default --help` explains how to turn it into an account.
All commands: multi-claude --help
"""


# 别名 -> 子命令。不用 argparse 的 aliases：别名进了解析器，分组帮助、补全和 args.command 都要跟着处理两个名字。
_COMMAND_ALIASES = {"conversations": "sessions"}


def _resolve_command_alias(argv: List[str]) -> List[str]:
    """把子命令位置上的别名换成正式的子命令名；其它位置上的同名词（例如叫 conversations 的账号）不动。

    子命令位置就是第一个不以 - 开头的词：顶层解析器没有带值的选项，_unknown_command 也按同一规则取词。
    """
    for index, token in enumerate(argv):
        if not token.startswith("-"):
            if token in _COMMAND_ALIASES:
                return argv[:index] + [_COMMAND_ALIASES[token]] + argv[index + 1:]
            break
    return argv


def _unknown_command(parser: argparse.ArgumentParser, argv: List[str]) -> Optional[str]:
    """第一个非选项参数不是子命令时，返回带建议的报错文字；否则返回 None 交给 argparse。"""
    word = next((token for token in argv if not token.startswith("-")), None)
    if word is None:
        return None
    names = [name for action in parser._actions if isinstance(action, argparse._SubParsersAction)
             for name in action.choices]
    if word in names:
        return None
    close = difflib.get_close_matches(word, names, n=1, cutoff=0.6)
    if close:
        return _("unknown command {!r}; did you mean {!r}?").format(word, close[0])
    return _("unknown command {!r}; run multi-claude --help for the list").format(word)


def cmd_which(path: Optional[str]) -> int:
    """只读：显示 DIR 下运行 claude-auto 会用哪个账号；与 claude-auto 使用同一判定规则。"""
    directory = os.path.abspath(os.path.expanduser(path)) if path else os.getcwd()
    if not os.path.isdir(directory):
        error(_("{} is not a directory").format(directory))
        return accounts.EXIT_ERROR
    config, _unused = load_config()
    account, rule = routes.resolve(config, directory)
    if account is not None and rule is not None:
        print(_("{} (route {})").format(account.name, rule.path))
    elif account is not None:
        print(_("{} (default)").format(account.name))
    elif rule is not None or config.route_default is not None:
        # 规则或默认账号引用了未登记的账号：只会出现在手工改过的配置里。
        print(_("{} (not registered; run `multi-claude doctor`)").format(rule.account if rule else config.route_default))
        return accounts.EXIT_ERROR
    else:
        print(_("claude (no route, no default)"))
    return accounts.EXIT_OK


class _NotRegistered(Exception):
    """env / args / set 指定的账号未登记，对应退出码 1。args[1]（可选）是附加在报错后的提示。"""


def _registered(config: Config, name: str) -> Account:
    account = config.find(name)
    if account is None:
        raise _NotRegistered(name)
    return account


def _env_target(args: argparse.Namespace) -> Tuple[Optional[str], List[Tuple[str, str]]]:
    """拆出 env 命令的作用对象（账号名，或 None 表示 --defaults）与 K=V 列表，并校验键和值。"""
    items = list(args.items)
    target = None
    if not args.defaults:
        if not items or "=" in items[0]:
            raise UsageError(_("env needs an account name or --defaults"))
        target = _checked_name(items.pop(0))
    assignments = []
    for item in items:
        key, sep, value = item.partition("=")
        if not sep:
            raise UsageError(_("expected K=V, got {!r}").format(item))
        try:
            validate_env_key(key)
            validate_value(value)
        except ValueError as exc:
            raise UsageError(str(exc))
        assignments.append((key, value))
    if not assignments and not args.unset:
        raise UsageError(_("env needs at least one K=V or --unset K"))
    return target, assignments


def _checked_args(values: List[str]) -> List[str]:
    for value in values:
        try:
            validate_value(value)
        except ValueError as exc:
            raise UsageError(str(exc))
    return list(values)


def _hint_next_step(config: Config, name: str) -> None:
    """add 成功后，账号还没有登录时提示下一步；已登录或探测失败时不打扰。"""
    account = config.find(name)
    if account is None:
        return
    if identity.probe(account.identity, accounts.account_dir(config, account.name)) == identity.LOGIN_NONE:
        info(_("next: multi-claude login {0}   (then start claude-{0})").format(account.name))


def _has_account_option(args: argparse.Namespace) -> bool:
    return bool(args.proxy is not None or args.shared_to is not None or args.no_shared
                or args.shared_exclude or args.shared_include or args.renews is not None)


def _looks_like_path(value: str) -> bool:
    if platform.IS_WINDOWS and ("\\" in value or value[1:2] == ":"):
        return True
    return "/" in value or value.startswith(("~", "."))


def _has_path_char(item: str) -> bool:
    """共享条目名里出现路径字符：Windows 上 \\ 是分隔符，: 会被当成盘符或备用数据流。"""
    return "/" in item or (platform.IS_WINDOWS and ("\\" in item or ":" in item))


# add/set 里取一个值的选项：判断位置参数时要跳过它们的值。
_VALUE_OPTIONS = ("--proxy", "--shared-exclude", "--shared-include", "--config-from")


def _misplaced_account_name(argv: List[str]) -> Optional[str]:
    """`add --shared work` 这类把账号名写在选项后面的输入：argparse 会把 work 当成 --shared 的目录，
    再报“缺少 name”，看不出原因。只在“除这个词外没有任何位置参数”（argparse 本来就会报错）时接管报错。
    """
    # --version / --help 会让 argparse 直接输出后正常退出；--no-shared 与 --shared 同时出现时
    # argparse 会报互斥错误，那条更准确。这几种情况都不接管。
    if any(token in ("--version", "-h", "--help", "--no-shared") for token in argv):
        return None
    command_index = next((i for i, token in enumerate(argv) if not token.startswith("-")), None)
    if command_index is None or argv[command_index] not in ("add", "set"):
        return None
    rest = argv[command_index + 1:]
    candidate = None
    positionals = []
    index = 0
    while index < len(rest):
        token = rest[index]
        if token in _VALUE_OPTIONS:
            index += 2
            continue
        if token == "--shared":
            following = rest[index + 1] if index + 1 < len(rest) else None
            if following is not None and not following.startswith("-") and not _looks_like_path(following):
                candidate = following
            index += 2 if following is not None and not following.startswith("-") else 1
            continue
        if not token.startswith("-"):
            positionals.append(token)
        index += 1
    if candidate is None or positionals:
        return None
    return _("put the account name before the options, e.g. multi-claude {} {} --shared").format(
        argv[command_index], candidate)


def _checked_shared_dir(value: str) -> str:
    """--shared DIR 的值必须像路径，免得把 `add --shared work` 里的账号名之类的词当成目录。"""
    if not _looks_like_path(value):
        raise UsageError(_("--shared DIR expects a directory path, e.g. --shared ~/claude-shared; got {!r}").format(value))
    return value


def _hint_empty_shared_dir(config: Config, name: str) -> None:
    """开启共享后，共享目录里一个默认条目都没有时，说明该往哪里放什么（工具不替用户创建）。"""
    account = config.find(name)
    if account is None or not account.shared or not config.shared_dir:
        return
    root = expand(config.shared_dir)
    if any(os.path.lexists(os.path.join(root, item)) for item in config.shared_items):
        return
    info(_("note: {} has none of {} yet; put what every account should share there, then run "
           "multi-claude apply").format(config.shared_dir, ", ".join(config.shared_items)))


def _hint_bin_on_path(config: Config, name: str) -> None:
    """启动命令目录不在 PATH 上时，`claude-NAME` 会找不到；给出按当前 shell 可直接粘贴的命令。"""
    bin_dir = expand(config.bin_dir)
    if shellpath.on_path(bin_dir, os.environ.get("PATH", "")):
        return
    account = config.find(name)
    launcher_name = "claude-" + (account.name if account is not None else name)
    info(_("note: {} is not on PATH, so {} will not be found; {}").format(
        bin_dir, launcher_name, shellpath.path_hint(bin_dir, os.environ.get("SHELL"), py_platform.system())))


def _warn_if_not_logged_in(directory: str) -> None:
    """add 登记已有目录时的只读登录探测（方案 §5.1.9）：只提示，不改变退出码。

    macOS 上登录绑定在路径字符串上：以前用 `~/x` 与 `/Users/me/x` 两种写法登录过，结果并不相同。
    """
    if sys.platform != "darwin":
        return
    if "CLAUDE_CODE_CUSTOM_OAUTH_URL" in os.environ:
        warn(_("CLAUDE_CODE_CUSTOM_OAUTH_URL is set; the login check assumes the production service "
               "and may be wrong"))
    if identity.probe(IDENTITY_DIR, directory) == identity.LOGIN_NONE:
        warn(_("no login found for the path {}; the first launch will ask you to log in. If you logged in "
               "with a different spelling of this path before, keep using that spelling").format(directory))


def _load_apply_file(path: str, old: Config) -> Config:
    """读取 apply -f 的文件。

    managed_links、identity 与 dir 是工具内部状态，已登记账号一律沿用当前配置里的值；
    dir 与 default 之间的转换只能由 migrate-default 完成（方案 §5.1.6）。文件中未登记、
    却写了 identity=default 的账号不登记：直接建目录会得到一个没有登录的空账号。
    """
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = handle.read()
    except OSError as exc:
        raise ConfigError(_("cannot read {}: {}").format(path, exc))
    # Clash 接口地址与 secret 是本机状态（各机器的 Clash 配置不同）：先从原始 JSON 里拿掉再校验，
    # 否则文件里另一个平台的地址（如在 macOS 上写了 \\.\pipe\…）会让整个 apply 校验失败。
    clash_written = False
    try:
        document = json.loads(raw)
    except ValueError:
        document = None  # 不是合法 JSON，交给 parse_config 给出统一的报错
    if isinstance(document, dict) and "clash_api" in document:
        clash_written = True
        del document["clash_api"]
        raw = json.dumps(document)
    # 本地产物清单同样是本机状态（路径只在这台机器上有意义），处理方式与 clash_api 相同
    indexes_written = False
    if isinstance(document, dict) and "local_artifacts" in document:
        indexes_written = True
        del document["local_artifacts"]
        raw = json.dumps(document)
    new = parse_config(raw, path)
    if clash_written:
        warn(_("'clash_api' in {} is ignored; it is a setting of this machine, change it with "
               "`multi-claude clash-api`").format(path))
    if indexes_written:
        warn(_("'local_artifacts' in {} is ignored; it is a setting of this machine, change it with "
               "`multi-claude artifacts --add-index` / `--remove-index`").format(path))
    new.clash_api = old.clash_api
    new.local_artifact_indexes = list(old.local_artifact_indexes)
    skipped = set()
    for name, account in list(new.accounts.items()):
        current = old.find(account.name)
        if current is not None:
            account.identity = current.identity
            account.managed_links = list(current.managed_links)
            # 目录名同样是内部状态：改了它，macOS 上按路径绑定的登录就会丢。
            account.dir = current.dir
            continue
        if account.identity == IDENTITY_DEFAULT:
            info(_("skip account {0} (identity is default; run multi-claude migrate-default {0} to create it, "
                   "then set its proxy/env/args/shared again)").format(account.name))
            del new.accounts[name]
            skipped.add(name.casefold())
            continue
        account.managed_links = []
    # 引用被跳过账号的路由一并跳过：否则整条 apply 会因“规则引用未登记账号”判冲突，
    # 带路由的配置文件就无法在新机器上使用。迁移完成后由用户重新设置。
    for rule in [rule for rule in new.route_rules if rule.account.casefold() in skipped]:
        info(_("skip route {} (account {} is skipped; set it again with `multi-claude route {} {}`)").format(
            rule.path, rule.account, rule.path, rule.account))
        new.route_rules.remove(rule)
    if new.route_default is not None and new.route_default.casefold() in skipped:
        info(_("skip default route (account {0} is skipped; set it again with "
               "`multi-claude route --default {0}`)").format(new.route_default))
        new.route_default = None
    return new


def _checked_name(name: str) -> str:
    try:
        validate_name(name)
    except ValueError as exc:
        raise UsageError(str(exc))
    return name


def _checked_proxy(value: str) -> str:
    try:
        return normalize_proxy(value)
    except ValueError as exc:
        raise UsageError(str(exc))


def _checked_renews(value: str) -> str:
    try:
        return validate_renews(value)
    except ValueError as exc:
        raise UsageError(str(exc))


def cmd_list(verbose: bool = False, as_json: bool = False, names_only: bool = False, offline: bool = False,
             refresh_tokens: bool = True, shared_items_only: bool = False) -> int:
    """列出账号。除 --names 与 --offline 外，会读各账号的访问令牌并向服务端查询套餐（方案 feature-live-plan）；
    访问令牌过期时先刷新并写回凭据，refresh_tokens 为假时不刷新（方案 feature-token-refresh）。

    shared_items_only 对应隐藏选项 --shared-items，只给补全脚本用：每行一个共享项名，没有配置文件时
    输出默认共享项；配置读不了时输出空并退出 0，不在用户按 Tab 时打出错误。"""
    if shared_items_only:
        try:
            items = load_config()[0].shared_items
        except (ConfigError, OSError):
            items = []
        for item in items:
            # 补全脚本会把这些名字交给 compgen -W 或写进 zsh 数组，含 $、反引号、空白等字符的名字
            # 可能被展开或拆开，所以按补全模块同一份白名单过滤，过滤掉的位置退回“不补”。
            if completion.SAFE_WORD.match(item):
                print(item)
        return accounts.EXIT_OK
    config, exists = load_config()
    if names_only:
        # 给补全脚本用：只输出名称，不输出任何告警。
        for name in config.accounts if exists else []:
            print(name)
        return accounts.EXIT_OK
    migrate.warn_isolation_env()
    for variable in _UNMANAGED_PROXY_VARS:
        if variable in os.environ:
            warn(_("{} is set; launchers do not change it, even with proxy off").format(variable))
    # 套餐只查一次，表格与 JSON 共用；None 表示本次不查（--offline 或还没有配置）。
    plans = None if offline or not exists else plan.query_all(config, os.environ, datetime.now(timezone.utc),
                                                             allow_refresh=refresh_tokens)
    if as_json:
        # 只取一次今天与现在：JSON 里的 days_left、ended 与 stderr 的提示在跨午夜、跨到期时刻时也一致。
        now = datetime.now(timezone.utc)
        today = now.astimezone().date()
        _print_json(_list_data(config, exists, plans, today, now))
        if exists:
            _report_plan_problems(plans)
            _report_login_ends(plans, now, today)
            _report_renewals(config, today)
            accounts.warn_launch_settings(config, None, note_invalid=True)
        return accounts.EXIT_OK
    if not exists:
        info(_("no configuration yet at {}; run `multi-claude add NAME` to start").format(
            os.path.join(platform.state_dir(), "config.json")))
        return accounts.EXIT_OK
    if not verbose:
        return _print_brief_list(config, plans)
    print("root: {}".format(expand(config.root)))  # i18n: keep
    print("bin_dir: {}".format(expand(config.bin_dir)))  # i18n: keep
    print("shared.dir: {}".format(expand(config.shared_dir) if config.shared_dir else _("(not set)")))  # i18n: keep
    if not config.accounts:
        print(_("no accounts registered"))
        return accounts.EXIT_OK
    if "CLAUDE_CODE_CUSTOM_OAUTH_URL" in os.environ:
        warn(_("CLAUDE_CODE_CUSTOM_OAUTH_URL is set; LOGIN assumes the production service and may be wrong"))
    now = datetime.now(timezone.utc)
    # 今天由同一时刻推出：两次分别取时钟，跨午夜时天数会差一天。
    today = now.astimezone().date()
    renews_shown = _has_renewals(config)
    login_ends_shown = _has_login_ends(plans)
    rows = [("NAME", "IDENTITY", "DIR", "PROXY", "SHARED", "LAUNCHER", "LOGIN") + _plan_header(plans)
            + _login_ends_header(login_ends_shown) + _renews_header(renews_shown) + ("LINK",)]
    details = []
    default_account = None
    for entry in _account_entries(config):
        if entry["identity"] == IDENTITY_DEFAULT:
            default_account = entry["name"]
        rows.append((entry["name"], entry["identity"], "ok" if entry["dir_exists"] else "missing-dir",
                     entry["proxy"], _shared_cell(entry), entry["launcher"], entry["login"])
                    + _plan_cells(plans, entry["name"])
                    + _login_ends_cells(login_ends_shown, plans, entry["name"], now, today)
                    + _renews_cells(renews_shown, config.find(entry["name"]).renews, today)
                    + (entry["link"] or "-",))
        if verbose:
            details.append(_("  {}: keychain service {!r}, credentials file {}").format(
                entry["name"], entry["keychain_service"], entry["credentials_file"]))
    _print_table(rows)
    _print_routes(config)
    if default_account is not None:
        print(_("note: {} keeps its global state in {} (not moved by migrate-default)").format(
            default_account, os.path.join(os.path.expanduser("~"), ".claude.json")))
    for line in details:
        print(line)
    _report_plan_problems(plans)
    _report_login_ends(plans, now, today)
    _report_renewals(config, today)
    accounts.warn_launch_settings(config, None, note_invalid=True)
    return accounts.EXIT_OK


_PLAN_HEADER = ("PLAN", "BILLING")


def _plan_header(plans: Optional[dict]) -> tuple:
    """--offline 时不加这两列，表格与改动前完全相同。"""
    return () if plans is None else _PLAN_HEADER


def _plan_cells(plans: Optional[dict], name: str) -> tuple:
    if plans is None:
        return ()
    return (plan.plan_cell(plans[name]), plan.billing_cell(plans[name]))


# 登录到期前多少天开始提醒；与 Claude Code 自己在 claude -p 里提前提醒的天数相同（CHANGELOG 2.1.318）
_LOGIN_ENDS_WARN_DAYS = 10


class _LoginEnd(NamedTuple):
    # 到期时刻（UTC）：判断“已到期”按时刻，到期当天早些时候过了点就已经用不了
    at: datetime
    # 到期时刻在本机时区的日期：剩余天数与显示都按它，与 RENEWS 一致
    day: date


def _login_end(ms: Optional[int]) -> Optional[_LoginEnd]:
    """把登录信息里的到期毫秒数换成时刻与本机日期；没有值或值不合法时返回 None。

    <= 0 当作没有值：负数在 macOS / Linux 上不会抛异常，而是换成 1969 年，会被误报为已到期。
    过大的值在换算或换时区时抛异常；这段在主线程画表格时执行，不能让一个坏字段使 list 整体失败。
    """
    if ms is None or ms <= 0:
        return None
    try:
        moment = datetime.fromtimestamp(ms / 1000, timezone.utc)
        return _LoginEnd(moment, moment.astimezone().date())
    except (OverflowError, ValueError, OSError):
        return None


def _login_end_of(plans: Optional[dict], name: str) -> Optional[_LoginEnd]:
    # query_all 对每个账号都给结果；超时的账号是不带到期日的占位结果，显示为没有值
    result = plans.get(name) if plans is not None else None
    return None if result is None else _login_end(result.login_expires_at_ms)


def _has_login_ends(plans: Optional[dict]) -> bool:
    """--offline 或没有任何账号取到到期日时不加 LOGIN ENDS 列，表格与改动前完全相同。"""
    return plans is not None and any(_login_end_of(plans, name) is not None for name in plans)


def _login_ends_header(shown: bool) -> tuple:
    return ("LOGIN ENDS",) if shown else ()  # i18n: keep


def _login_ends_cells(shown: bool, plans: Optional[dict], name: str, now: datetime, today: date) -> tuple:
    return (_login_ends_cell(_login_end_of(plans, name), now, today),) if shown else ()


def _login_ends_cell(end: Optional[_LoginEnd], now: datetime, today: date) -> str:
    """LOGIN ENDS 列的一格：同年只写月-日；已过到期时刻写 ended，10 天以内加 !。"""
    if end is None:
        return "-"
    shown = end.day.strftime("%m-%d") if end.day.year == today.year else end.day.isoformat()
    if end.at <= now:
        return "{} (ended)".format(shown)  # i18n: keep
    days = (end.day - today).days
    if days <= 0:
        return "{} (today!)".format(shown)  # i18n: keep
    if days <= _LOGIN_ENDS_WARN_DAYS:
        return "{} ({}d!)".format(shown, days)  # i18n: keep
    return "{} ({}d)".format(shown, days)  # i18n: keep


def _login_ends_dict(plans: Optional[dict], name: str, now: datetime, today: date) -> Optional[dict]:
    """--json 的 login_ends 键：取不到为 None；days_left 按本机日期、过了日期为负数，ended 按时刻。"""
    end = _login_end_of(plans, name)
    if end is None:
        return None
    return {"at": _iso(end.at), "days_left": (end.day - today).days, "ended": end.at <= now}


def _report_login_ends(plans: Optional[dict], now: datetime, today: date) -> None:
    """登录快到期或已到期的账号打一行到 stderr（不混进 --json），提示重新登录。

    续期已被拒（NEEDS_LOGIN）或新登录信息没存下来（SAVE_FAILED）的账号，_report_plan_problems
    已经提示过 multi-claude login，这里不再重复。"""
    if plans is None:
        return
    for name, result in plans.items():
        if result.refresh in refresh.NEEDS_LOGIN or result.refresh == refresh.SAVE_FAILED:
            continue
        end = _login_end(result.login_expires_at_ms)
        if end is None:
            continue
        if end.at <= now:
            message = _("login of {0} has ended; run multi-claude login {0}").format(name)
        else:
            days = (end.day - today).days
            if days > _LOGIN_ENDS_WARN_DAYS:
                continue
            when = _("ends today") if days <= 0 else _n("ends on {} ({} day left)", "ends on {} ({} days left)",
                                                        days).format(end.day.isoformat(), days)
            message = _("login of {0} {1}; run multi-claude login {0} to sign in again").format(name, when)
        print("{} {}".format(LOG_PREFIX, message), file=sys.stderr)


def _local_today() -> date:
    """本机时区的今天；续费日按商店页面显示的日期手填，剩余天数也按本地日期算。"""
    return datetime.now().astimezone().date()


def _has_renewals(config: Config) -> bool:
    """没有任何账号填过续费日时不加 RENEWS 列，表格与改动前完全相同。"""
    return any(account.renews for account in config.accounts.values())


def _renews_header(shown: bool) -> tuple:
    return ("RENEWS",) if shown else ()


def _renews_cells(shown: bool, renews: Optional[str], today: date) -> tuple:
    return (_renews_cell(renews, today),) if shown else ()


def _renews_days(renews: str, today: date) -> int:
    return (datetime.strptime(renews, "%Y-%m-%d").date() - today).days


def _renews_cell(renews: Optional[str], today: date) -> str:
    """RENEWS 列的一格：同年只写月-日，括号里是剩余天数；3 天内加 !，已过写 ago，提醒去商店页核对后更新。"""
    if not renews:
        return "-"
    day = datetime.strptime(renews, "%Y-%m-%d").date()
    shown = day.strftime("%m-%d") if day.year == today.year else renews
    days = (day - today).days
    if days == 0:
        return "{} (today!)".format(shown)  # i18n: keep
    if days < 0:
        return "{} ({}d ago)".format(shown, -days)  # i18n: keep
    if days <= 3:
        return "{} ({}d!)".format(shown, days)  # i18n: keep
    return "{} ({}d)".format(shown, days)  # i18n: keep


def _renews_dict(renews: Optional[str], today: date) -> Optional[dict]:
    """--json 的 renews 键：没填为 None；days_left 可为负数（日期已过）。"""
    if not renews:
        return None
    return {"date": renews, "days_left": _renews_days(renews, today)}


def _report_renewals(config: Config, today: date) -> None:
    """续费日已过的账号打一行到 stderr：多半是商店已自动续费、用户还没更新日期。走 stderr 不混进 --json。"""
    passed = [name for name, account in config.accounts.items()
              if account.renews and _renews_days(account.renews, today) < 0]
    if passed:
        print(_("{} renewal date has passed for {}: check the store's subscription page, then run "
                "multi-claude set NAME --renews YYYY-MM-DD (or --renews off)").format(LOG_PREFIX, ", ".join(passed)),
              file=sys.stderr)


def _report_plan_problems(plans: Optional[dict]) -> None:
    """套餐查询与令牌刷新的失败提示，打到 stderr；不影响表格、STATUS 列与退出码。"""
    if plans is None:
        return
    expired = []
    for name, result in plans.items():
        if result.refresh == refresh.SAVE_FAILED:
            # 新令牌只用了这一次、没存下来：旧的刷新令牌多半已作废，下次启动可能要重新登录。
            error(_("the renewed login of {0} could not be saved; if claude-{0} asks you to log in, "
                    "run multi-claude login {0}").format(name))
        if result.status == plan.STATUS_ERROR:
            warn(plan.failure_text(name, result))
        elif result.status == plan.STATUS_EXPIRED:
            expired.append(name)
            if result.refresh is not None:
                hint = _("; run multi-claude login {}").format(name) if result.refresh in refresh.NEEDS_LOGIN else ""
                warn(_("token refresh failed for {}: {}{}").format(name, result.refresh, hint))
    if expired:
        # 走 stderr 而不是 info()：info() 写 stdout，会混进 --json 的输出。
        print(_("{} token expired: the access token ran out, the subscription is not affected; start {} once, "
                "then run list again").format(LOG_PREFIX, ", ".join("claude-" + name for name in expired)),
              file=sys.stderr)


def _print_brief_list(config: Config, plans: Optional[dict] = None) -> int:
    """list 的默认输出：只放新用户关心的列（方案 feature-clearer-help §5.1.2）；完整信息见 --verbose。"""
    if not config.accounts:
        print(_("no accounts registered; run `multi-claude add NAME` to start"))
        return accounts.EXIT_OK
    if "CLAUDE_CODE_CUSTOM_OAUTH_URL" in os.environ:
        # 与完整输出相同：LOGIN 与由它得出的 STATUS 都按正式服务探测，这时可能不准。
        warn(_("CLAUDE_CODE_CUSTOM_OAUTH_URL is set; LOGIN assumes the production service and may be wrong"))
    now = datetime.now(timezone.utc)
    # 今天由同一时刻推出：两次分别取时钟，跨午夜时天数会差一天。
    today = now.astimezone().date()
    renews_shown = _has_renewals(config)
    login_ends_shown = _has_login_ends(plans)
    rows = [("NAME", "LOGIN") + _plan_header(plans) + _login_ends_header(login_ends_shown)
            + _renews_header(renews_shown) + ("PROXY", "SHARED", "5H", "7D", "LAST USED", "STATUS")]  # i18n: keep
    has_problem = False
    for entry in _account_entries(config):
        report = usage.read_account_usage(config, config.find(entry["name"]), now)
        status = _status_cell(entry)
        has_problem = has_problem or status != "ok"
        rows.append((entry["name"], entry["login"]) + _plan_cells(plans, entry["name"])
                    + _login_ends_cells(login_ends_shown, plans, entry["name"], now, today)
                    + _renews_cells(renews_shown, config.find(entry["name"]).renews, today)
                    + (entry["proxy"], _shared_cell(entry),
                       _window_cell(report.five_hour, now), _window_cell(report.seven_day, now),
                       _last_used_cell(entry["last_used"], now), status))
    _print_table(rows)
    _print_routes(config)
    if has_problem:
        print(_("run multi-claude doctor for details"))
    _report_plan_problems(plans)
    _report_login_ends(plans, now, today)
    _report_renewals(config, today)
    accounts.warn_launch_settings(config, None, note_invalid=True)
    return accounts.EXIT_OK


def _status_cell(entry: dict) -> str:
    """把账号的各项问题合成一格；顺序固定，便于用户和测试对照。"""
    problems = []
    if not entry["dir_exists"]:
        problems.append("directory missing")  # i18n: keep
    if entry["launcher"] != "ok":
        problems.append("launcher {}".format(entry["launcher"]))  # i18n: keep
    if entry["link"] not in (None, "ok"):
        problems.append("link {}".format(entry["link"]))  # i18n: keep
    if entry["login"] == identity.LOGIN_NONE:
        problems.append("not logged in")  # i18n: keep
    return ", ".join(problems) or "ok"


def _print_table(rows: List[tuple]) -> None:
    widths = [max(len(row[index]) for row in rows) for index in range(len(rows[0]))]
    for row in rows:
        print("  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip())


def _print_routes(config: Config) -> None:
    if not config.routes_enabled:
        return
    print(_("routes:"))
    for rule in config.route_rules:
        print("  {} -> {}".format(rule.path, rule.account))
    if config.route_default is not None:
        print(_("  (default) -> {}").format(config.route_default))


def _shared_cell(entry: dict) -> str:
    if not entry["shared"]:
        return "no"
    if entry["shared_exclude"]:
        return "yes (not: {})".format(",".join(entry["shared_exclude"]))  # i18n: keep
    return "yes"


def _account_entries(config: Config, with_usage: bool = False, plans: Optional[dict] = None,
                     today: Optional[date] = None, now: Optional[datetime] = None) -> List[dict]:
    """list 的表格与 JSON 共用的每账号数据；表格的列取自这里，保证两种输出口径一致。"""
    now = now or datetime.now(timezone.utc)
    today = today or _local_today()
    entries = []
    for name, account in config.accounts.items():
        directory = accounts.account_dir(config, name)
        is_default = account.identity == IDENTITY_DEFAULT
        entry = {
            "name": name,
            "identity": account.identity,
            "dir": directory,
            "dir_exists": os.path.isdir(directory),
            "proxy": account.proxy,
            "shared": account.shared,
            "shared_exclude": list(account.shared_exclude),
            "launcher": accounts.launcher_status(config, name),
            "login": identity.probe(account.identity, directory),
            "link": accounts.default_link_status(config, account) if is_default else None,
            "keychain_service": identity.service_name(account.identity, directory),
            "credentials_file": identity.credentials_file(directory),
            # history.jsonl 与会话文件的最大 mtime；只 stat 不读内容（方案 feature-usage-history §5.1.3）
            "last_used": _iso(history.last_used(directory)),
            "renews": _renews_dict(account.renews, today),
        }
        if with_usage:
            entry["usage"] = usage.report_to_dict(usage.read_account_usage(config, account, now), now)
        if plans is not None:
            # 本次没查套餐（--offline）时不加这两个键，JSON 与改动前相同
            entry["plan"] = plan.to_dict(plans[name])
            entry["login_ends"] = _login_ends_dict(plans, name, now, today)
        entries.append(entry)
    return entries


def _list_data(config: Config, exists: bool, plans: Optional[dict] = None, today: Optional[date] = None,
               now: Optional[datetime] = None) -> dict:
    if not exists:
        return {"schema_version": 1, "configured": False, "accounts": [],
                "routes": {"default": None, "rules": []}}
    return {
        "schema_version": 1,
        "configured": True,
        "root": expand(config.root),
        "bin_dir": expand(config.bin_dir),
        "shared_dir": expand(config.shared_dir) if config.shared_dir else None,
        "accounts": _account_entries(config, with_usage=True, plans=plans, today=today, now=now),
        "routes": {"default": config.route_default,
                   "rules": [{"path": rule.path, "account": rule.account, "exists": os.path.isdir(expand(rule.path))}
                             for rule in config.route_rules]},
    }


def _print_json(data: dict) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


# 固定英文缩写，不用 %a：%a 随系统语言变化，表格对不齐，也不利于脚本解析。
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def cmd_usage(name: Optional[str], as_json: bool) -> int:
    """显示各账号最近一次已知的用量。数据来自 Claude Code 自己的缓存，不读凭据、不联网。"""
    config, exists = load_config()
    selected = list(config.accounts.values()) if exists else []
    if name is not None:
        account = config.find(_checked_name(name)) if exists else None
        if account is None:
            error(_("account {!r} is not registered").format(name))
            return accounts.EXIT_ERROR
        selected = [account]
    now = datetime.now(timezone.utc)
    reports = []
    for account in selected:
        reports.append((account.name, usage.read_account_usage(config, account, now)))
    if as_json:
        data = {"schema_version": 1, "configured": exists,
                "accounts": [{"name": account_name, "usage": usage.report_to_dict(report, now)}
                             for account_name, report in reports]}
        _print_json(data)
        return accounts.EXIT_OK
    if not exists:
        info(_("no configuration yet at {}; run `multi-claude add NAME` to start").format(
            os.path.join(platform.state_dir(), "config.json")))
        return accounts.EXIT_OK
    rows = [("NAME", "5H", "7D", "UPDATED")]
    for account_name, report in reports:
        rows.append((account_name, _window_cell(report.five_hour, now), _window_cell(report.seven_day, now),
                     _updated_cell(account_name, report, now)))
    widths = [max(len(row[index]) for row in rows) for index in range(len(rows[0]))]
    for row in rows:
        print("  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip())
    print(_("Values come from Claude Code's own cache (.claude.json) or the statusline hook, and may be out of date; "
            "this command never reads credentials."))
    return accounts.EXIT_OK


def _window_cell(window: Optional[usage.UsageWindow], now: datetime) -> str:
    if window is None:
        return "-"
    if usage.window_is_reset(window, now):
        return "reset"
    text = "{}%".format(int(round(window.percent)))
    if window.resets_at is None:
        return text
    local = window.resets_at.astimezone()
    when = local.strftime("%H:%M") if window.resets_at - now <= _ONE_DAY else _WEEKDAYS[local.weekday()]
    return "{} {}".format(text, when)


def _updated_cell(name: str, report: usage.UsageReport, now: datetime) -> str:
    if report.status == usage.STATUS_NO_DATA:
        return "no data (start claude-{} once)".format(name)  # i18n: keep
    if report.status == usage.STATUS_UNREADABLE:
        return "unreadable"
    if report.status == usage.STATUS_OTHER_ACCOUNT:
        return "cache belongs to an earlier login"  # i18n: keep
    age = _format_age(now - report.fetched_at)
    if report.status == usage.STATUS_STALE:
        age += " (stale)"  # i18n: keep
    return age + (" (statusline)" if report.source == usage.SOURCE_STATUSLINE else "")  # i18n: keep


def _iso(moment: Optional[datetime]) -> Optional[str]:
    return None if moment is None else moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _last_used_cell(value: Optional[str], now: datetime) -> str:
    if value is None:
        return "-"
    moment = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return _format_age(now - moment)


_HISTORY_COLUMNS = ("INPUT", "OUTPUT", "CACHE READ", "CACHE WRITE", "REPLIES")  # i18n: keep


def cmd_usage_history(name: Optional[str], days: Optional[int], by: str, as_json: bool) -> int:
    """按天或按模型汇总本机会话记录里的 token 用量（方案 feature-usage-history §5.1.2）。

    只读计数字段，不输出对话内容、不联网、不读凭据。各账号分别计数；TOTAL 跨账号按回复 ID 去重，
    因为 handoff 复制过的会话在两个账号里都有同样的回复。
    """
    days = 7 if days is None else days
    if not 1 <= days <= 366:
        raise UsageError(_("--days must be between 1 and 366"))
    config, exists = load_config()
    selected = list(config.accounts.values()) if exists else []
    if name is not None:
        account = config.find(_checked_name(name)) if exists else None
        if account is None:
            error(_("account {!r} is not registered").format(name))
            return accounts.EXIT_ERROR
        selected = [account]
    local_now = datetime.now().astimezone()
    start_local = (local_now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    since = start_local.astimezone(timezone.utc)
    per_account = []
    combined: dict = {}
    skipped = 0
    for account in selected:
        replies, unreadable = history.scan(accounts.account_dir(config, account.name), since)
        skipped += unreadable
        per_account.append((account.name, history.summarize(replies.values(), by)))
        for reply_id, reply in replies.items():
            # 同一回复出现在多个账号（handoff）时只算一次，计数仍按各项取最大值合并
            combined[reply_id] = reply if reply_id not in combined else history.merge(combined[reply_id], reply)
    if skipped:
        warn(_("skipped {} session file(s) that could not be read").format(skipped))
    total = history.summarize(combined.values(), by)
    if as_json:
        _print_json({"schema_version": 1, "days": days, "by": by,
                     "accounts": [{"name": account_name, "rows": [row._asdict() for row in rows]}
                                  for account_name, rows in per_account],
                     "total": [row._asdict() for row in total]})
        return accounts.EXIT_OK
    if not exists:
        info(_("no configuration yet at {}; run `multi-claude add NAME` to start").format(
            os.path.join(platform.state_dir(), "config.json")))
        return accounts.EXIT_OK
    for account_name, rows in per_account:
        _print_history_block(account_name, rows, by, days)
    if len(per_account) > 1:
        _print_history_block(_("TOTAL (each reply counted once)"), total, by, days)
    print(_("Counted from the session files on this machine (not other machines, not deleted sessions); "
            "this command reads only the token counts, never connects to the network and never reads credentials."))
    return accounts.EXIT_OK


def _print_history_block(title: str, rows, by: str, days: int) -> None:
    print("{}:".format(title))
    if not rows:
        print(_n("  no replies in the last {} day", "  no replies in the last {} days", days).format(days))
        return
    table = [("  " + ("DATE" if by == "day" else "MODEL"),) + _HISTORY_COLUMNS]
    for row in rows:
        table.append(("  " + row.key,) + tuple("{:,}".format(value) for value in row[1:]))
    widths = [max(len(line[index]) for line in table) for index in range(len(table[0]))]
    for line in table:
        cells = [line[0].ljust(widths[0])] + [cell.rjust(width) for cell, width in zip(line[1:], widths[1:])]
        print("  ".join(cells).rstrip())


def _format_age(delta) -> str:
    minutes = max(0, int(delta.total_seconds() // 60))
    if minutes < 60:
        return "{}m ago".format(minutes)  # i18n: keep
    if minutes < 48 * 60:
        return "{}h ago".format(minutes // 60)  # i18n: keep
    return "{}d ago".format(minutes // (24 * 60))  # i18n: keep


def cmd_handoff(target_name: str, source_name: Optional[str], session_id: Optional[str], force: bool,
                dry_run: bool) -> int:
    """把一条会话复制到目标账号并打印续聊命令。目标已有不同内容的同 ID 会话时退出 3、不改任何文件。"""
    config, exists = load_config()
    if not exists:
        raise _NotRegistered(target_name)
    target = _registered(config, _checked_name(target_name))
    environ = os.environ
    in_session = bool(environ.get("CLAUDECODE"))
    # 当前 Claude 会话所属账号；不在会话里时为 None。
    session_account = statusline.account_for(config, environ.get("CLAUDE_CONFIG_DIR")) if in_session else None
    if source_name is not None:
        source = _registered(config, _checked_name(source_name))
    elif in_session:
        # 在会话里用 ! 运行：Claude 把自己的 CLAUDE_CONFIG_DIR 传给子进程，default 身份账号则没有这个变量。
        source = session_account
        if source is None:
            raise UsageError(_("cannot tell which account this Claude session belongs to; use --from NAME"))
    else:
        # 普通终端里没有 CLAUDE_CONFIG_DIR 不能说明用的是 default 账号，不猜。
        raise UsageError(_("--from is required outside a Claude session"))
    if source.name == target.name:
        raise UsageError(_("the session is already in account {!r}").format(target.name))
    if session_id is not None and not sessions.SESSION_ID_PATTERN.match(session_id):
        raise UsageError(_("invalid session id {!r}").format(session_id))
    # 只有来源就是当前会话所属账号时，CLAUDE_CODE_SESSION_ID 才指向来源里的会话。
    current = environ.get("CLAUDE_CODE_SESSION_ID") if session_account is not None and session_account is source \
        else None
    target_dir = accounts.account_dir(config, target.name)
    if not os.path.isdir(target_dir):
        error(_("account directory of {} does not exist").format(target.name), phase="handoff", path=target_dir)
        return accounts.EXIT_ERROR
    try:
        handoff = sessions.plan(accounts.account_dir(config, source.name), target_dir,
                                sessions.cwd_variants(dict(environ)), session_id, current)
    except sessions.HandoffError as exc:
        error(str(exc), phase="handoff")
        return accounts.EXIT_ERROR
    target_file = os.path.join(handoff.target_dir, handoff.session_id + ".jsonl")
    if handoff.state == sessions.CONFLICT and not force:
        error(_("{} already has a different copy of session {}; use --force to back it up and replace it").format(
            target.name, handoff.session_id), phase="handoff", path=target_file)
        return accounts.EXIT_CONFLICT
    # cd 到找到会话时用的写法（物理路径或软链写法的 $PWD），目标账号才会按同一目录名找到会话。
    resume = _cd_and_run(handoff.cwd, "claude-{} --resume {}".format(target.name, handoff.session_id))  # i18n: keep
    if handoff.state == sessions.UNCHANGED:
        info(_("handoff: session {} is already in {} (unchanged)").format(handoff.session_id, target.name))
    elif dry_run:
        info(_("handoff: would copy session {} from {} to {} ({}){}").format(
            handoff.session_id, source.name, target.name, handoff.target_dir,
            _(", backing up the existing copy") if handoff.state == sessions.CONFLICT else ""))
        return accounts.EXIT_OK
    else:
        backups = sessions.execute(handoff, force)
        info(_("handoff: copied session {} from {} to {} ({})").format(
            handoff.session_id, source.name, target.name, handoff.target_dir))
        for backup in backups:
            info(_("backup: {}").format(backup))
        # 交接记录只供 artifacts 判断归属（方案 feature-artifact-list §5.1.2）。会话已复制成功，写不进去只警告，
        # 不改退出码；但缺了这一环，artifacts 可能把这个会话里的发布判给错误的账号，警告里要说出来。
        try:
            artifacts.record_handoff(handoff, accounts.account_dir(config, source.name), target_dir)
        except (OSError, ValueError) as exc:
            warn(_("could not record the handoff in {}: {}; artifacts may show the wrong owner for this session").format(
                artifacts.log_path(), exc))
    info(_("continue with: {}").format(resume))
    return accounts.EXIT_OK


class _SessionSource(NamedTuple):
    # 账号列显示的名字；未登记的默认目录显示 default
    name: str
    directory: str
    # 续聊命令里启动 Claude 的那一段
    launcher: str
    registered: bool


_UNREGISTERED_DEFAULT = "default"
# 未登记的默认目录没有启动命令，只能直接运行 claude；去掉这两个变量，在别的账号的 Claude 会话里
# 运行也会落到默认目录（default 身份的启动命令同样先 unset 它们）。
_DEFAULT_LAUNCHER = ("$env:CLAUDE_CONFIG_DIR=$null; $env:CLAUDE_SECURESTORAGE_CONFIG_DIR=$null; claude"  # i18n: keep
                     if platform.IS_WINDOWS
                     else "env -u CLAUDE_CONFIG_DIR -u CLAUDE_SECURESTORAGE_CONFIG_DIR claude")  # i18n: keep
_SESSIONS_TEXT_LIMIT = 30
# 标题来自会话内容，可能是整段粘贴的提问：表格里只留开头，JSON 里也设上限
_TITLE_TEXT_CHARS = 60
_TITLE_JSON_CHARS = 200


def _session_sources(config: Config, exists: bool) -> List[_SessionSource]:
    """要列会话的目录：登记的每个账号，加上还没迁移成账号的默认目录 ~/.claude。"""
    sources = [_SessionSource(account.name, accounts.account_dir(config, account.name), "claude-" + account.name, True)
               for account in (config.accounts.values() if exists else [])]
    default = accounts.default_dir()
    # 做过 migrate-default 后 ~/.claude 是指向账号目录的软链，按真实路径比较才不会把同一批会话列两遍
    known = {os.path.realpath(source.directory) for source in sources}
    if os.path.isdir(os.path.join(default, "projects")) and os.path.realpath(default) not in known:
        sources.append(_SessionSource(_UNREGISTERED_DEFAULT, default, _DEFAULT_LAUNCHER, False))
    return sources


def cmd_sessions(name: Optional[str], grep: Optional[str], limit: Optional[int], as_json: bool,
                 show_cmd: bool = False) -> int:
    """只读列出各账号、各目录的会话，最近更新的在前（方案 feature-session-list、feature-sessions-cmd-column）。

    show_cmd 只影响文本输出：为真时才打印续聊命令。JSON 输出始终带 resume 字段，不受它影响。

    会把会话标题或首条提问的开头打印出来（这是对话内容的片段），不保存、不联网、不读凭据。
    同一会话 ID 在多个账号里各有一份时（handoff 复制过）各列一行，不合并。同一账号里有多份时
    （会话中途换过目录）也各列一行，并标出哪份最新、哪份是旧副本（方案 fix-sessions-resume-dir）。
    """
    if limit is not None and limit < 0:
        raise UsageError(_("--limit must be 0 or more"))
    config, exists = load_config()
    sources = _session_sources(config, exists)
    if name is not None:
        # 名字先校验，没有配置文件时也一样：不合法的名字是用法错误（退出 2），不是“未登记”
        _checked_name(name)
        account = config.find(name) if exists else None
        if account is not None:
            # 登记账号优先：账号本身叫 default 时，`sessions default` 指的是它，不是未登记的默认目录
            sources = [source for source in sources if source.registered and source.name == account.name]
        elif name.casefold() == _UNREGISTERED_DEFAULT and any(not source.registered for source in sources):
            sources = [source for source in sources if not source.registered]
        else:
            error(_("account {!r} is not registered").format(name))
            return accounts.EXIT_ERROR
    entries = []
    skipped = 0
    copies = {}
    needle = grep.casefold() if grep else None
    for source in sources:
        found, unreadable = sessions.list_sessions(source.directory)
        skipped += unreadable
        # 必须在 --grep、--limit 之前算：另一份被滤掉后就看不出这份是旧副本了
        copies.update(sessions.copy_states(found))
        for session in found:
            full_title = sessions.clean_title(session.title, len(session.title))
            if needle is not None and not any(needle in text.casefold() for text in (
                    full_title, session.directory or session.project, session.start_directory or "",
                    session.session_id)):
                continue
            entries.append((source, session, full_title))
    entries.sort(key=lambda entry: (-entry[1].updated.timestamp(), entry[0].name, entry[1].session_id))
    total = len(entries)
    if limit is None:
        limit = 0 if as_json else _SESSIONS_TEXT_LIMIT
    if limit:
        entries = entries[:limit]
    if skipped:
        warn(_("skipped {} session file(s) that could not be read").format(skipped))
    if as_json:
        _print_json({"schema_version": 1, "sessions": [{
            "account": source.name, "registered": source.registered, "directory": session.directory,
            "start_directory": session.start_directory,
            "project": session.project, "session_id": session.session_id,
            "title": sessions.clean_title(full_title, _TITLE_JSON_CHARS), "title_source": session.title_source,
            "created": _iso(session.created), "updated": _iso(session.updated), "file": session.path,
            "size": session.size, "copy": copies.get(session.path),
            "resume": _resume_command(source, session)} for source, session, full_title in entries],
            "total": total, "skipped": skipped})
        return accounts.EXIT_OK
    if not entries:
        print(_("no sessions found"))
        return accounts.EXIT_OK
    # 不用 _print_table：标题在第一列且可能是中文，要按终端显示宽度对齐；带 --cmd 时还要在两种排版之间选。
    header = ["TITLE", "ACCOUNT", "CREATED", "UPDATED", "SESSION ID"]  # i18n: keep
    rows = []
    commands = []
    notes = [_session_note(session, copies.get(session.path), show_cmd) for _source, session, _title in entries]
    for source, session, full_title in entries:
        rows.append([sessions.clean_title(full_title, _TITLE_TEXT_CHARS) or "-", source.name,
                     _local_minute(session.created), _local_minute(session.updated), session.session_id])
        resume = _resume_command(source, session, tilde=True)
        if session.directory is None:
            resume += _("  (start directory unknown; project {})").format(
                sessions.clean_title(session.project, len(session.project)))
        commands.append(resume)
    if show_cmd:
        # 续聊命令里总有 --resume <会话ID>（目录未知时也有），带 --cmd 时两种排版都去掉 SESSION ID 列，
        # 免得同一串 ID 在一条会话里出现两次；不带 --cmd 时它是唯一能看到 ID 的地方，必须保留。
        header = header[:-1]
        rows = [row[:-1] for row in rows]
    if any(notes):
        # 说明单独成列，不接在命令后面：整行命令要能直接复制执行。没有要说明的会话时不加这一列
        header = header + ["NOTE"]  # i18n: keep
        rows = [row + [note or "-"] for row, note in zip(rows, notes)]
    if not show_cmd:
        for line in _aligned([header] + rows):
            print(line)
    else:
        # 续聊命令很长：整张表（表头与数据行，不含末尾的截断提示）放得下终端宽度才并成 CMD 列，
        # 否则命令在窄终端里会从中间折行，比单独一行更难读、也更难复制。按整张表决定，不逐行切换。
        wide = _aligned([header + ["CMD"]] + [row + [command] for row, command in zip(rows, commands)])
        if max(_display_width(line) for line in wide) <= shutil.get_terminal_size((80, 24)).columns:
            for line in wide:
                print(line)
        else:
            narrow = _aligned([header] + rows)
            print(narrow[0])
            for line, command in zip(narrow[1:], commands):
                print(line)
                print("  " + command)
    if total > len(entries):
        print(_("showing {} of {} sessions; use --limit 0 for all, or --grep TEXT to narrow").format(len(entries), total))
    return accounts.EXIT_OK


def _session_note(session: sessions.SessionInfo, copy: Optional[str], show_start: bool) -> str:
    """NOTE 列的内容；没有要说明的返回空串。大小用来辨认被误开续写过、时间反而更新的旧副本。"""
    parts = []
    if copy is not None:
        parts.append("{} copy, {:.1f} MB".format(copy, session.size / 1e6))  # i18n: keep
    if show_start and session.start_directory is not None and session.start_directory != session.directory:
        start = session.start_directory if platform.IS_WINDOWS else _tilde_path(session.start_directory)
        parts.append("started in {}".format(start))  # i18n: keep
    return "; ".join(parts)


_ARTIFACTS_TEXT_LIMIT = 30
_UNCERTAIN_NOTE = _("? = owner unknown: the session was copied with handoff before multi-claude recorded handoffs")
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def cmd_artifacts(name: Optional[str], grep: Optional[str], limit: Optional[int], as_json: bool,
                  show_cmd: bool = False, show_path: bool = False, local: bool = True) -> int:
    """只读列出本机各账号会话里发布过的 artifact，最近发布的在前（方案 feature-artifact-list）。

    归属判定要看到所有副本，所以无论 NAME 是什么都扫全部账号目录，最后才按 NAME 过滤。
    会打印 artifact 标题、说明和源文件路径（来自会话内容），不联网、不读凭据；扫描结果缓存在工具状态目录
    （artifacts-cache.json，0600），第二次起只读会话文件新增的部分（方案 feature-artifacts-cache）。
    show_cmd、show_path 只影响文本输出；JSON 始终带 resume、path、path_exists。

    另把登记过的本地清单里的页面（账号列写 local）按时间混排进同一张表（方案 feature-local-artifacts）。
    本地页面不属于任何账号，所以指定 NAME 或 local 为假时不读清单；清单读不了只警告，不影响退出码。
    """
    if limit is not None and limit < 0:
        raise UsageError(_("--limit must be 0 or more"))
    config, exists = load_config()
    sources = _session_sources(config, exists)
    wanted: Optional[_SessionSource] = None
    if name is not None:
        # 名字校验与“未登记”判定同 cmd_sessions
        _checked_name(name)
        account = config.find(name) if exists else None
        if account is not None:
            wanted = next(source for source in sources if source.registered and source.name == account.name)
        elif name.casefold() == _UNREGISTERED_DEFAULT and any(not source.registered for source in sources):
            wanted = next(source for source in sources if not source.registered)
        else:
            error(_("account {!r} is not registered").format(name))
            return accounts.EXIT_ERROR
    by_name = {source.name: source for source in sources}
    try:
        found, skipped, bad_lines = artifacts.collect([(source.name, source.directory) for source in sources])
    except OSError as exc:
        # 交接记录文件读不了：不猜归属，整体报错（列出来的归属会是错的）
        error(_("could not read {}: {}").format(artifacts.log_path(), exc), phase="artifacts")
        return accounts.EXIT_ERROR
    needle = grep.casefold() if grep else None
    entries = []
    for artifact in found:
        if wanted is not None and wanted.name not in artifact.accounts:
            # uncertain 时 accounts 是所有有副本的账号，正好是“所有者不确定且该账号有副本”
            continue
        publish = artifact.representative.publish
        if needle is not None and not any(needle in text.casefold() for text in (
                artifact.title, artifact.description, artifact.url, publish.cwd or publish.project,
                publish.path or "", publish.session_id)):
            continue
        entries.append(artifact)
    pages = _local_pages(config, needle) if wanted is None and local and exists else []
    published_total, local_total = len(entries), len(pages)
    # 已发布与本地页面统一按时间排序、统一套 --limit；两者都没有时间的排最后（与 artifacts._time_key 同规则）
    merged: list = [(artifact.last_published, artifact.url, artifact) for artifact in entries]
    merged += [(page.date, page.path, page) for page in pages]
    merged.sort(key=lambda row: (-artifacts._time_key(row[0]), row[1]))
    total = len(merged)
    if limit is None:
        limit = 0 if as_json else _ARTIFACTS_TEXT_LIMIT
    if limit:
        merged = merged[:limit]
    shown = [row[2] for row in merged]
    entries = [item for item in shown if not isinstance(item, localartifacts.LocalArtifact)]
    if skipped:
        warn(_("skipped {} session file(s) that could not be read").format(skipped))
    if bad_lines:
        warn(_("ignored {} unreadable line(s) in {}").format(bad_lines, artifacts.log_path()))
    if as_json:
        # 只加键：artifacts、total 与改前含义相同（只计已发布），本地页面单列在 local、local_total
        _print_json({"schema_version": 1, "artifacts": [_artifact_json(artifact, by_name) for artifact in entries],
                     "total": published_total, "skipped": skipped,
                     "local": [_local_page_json(item) for item in shown
                               if isinstance(item, localartifacts.LocalArtifact)],
                     "local_total": local_total})
        return accounts.EXIT_OK
    if not shown:
        print(_("no artifacts found"))
        return accounts.EXIT_OK
    rows = [["TITLE", "ACCOUNT", "UPDATED", "URL"]]
    for item in shown:
        if isinstance(item, localartifacts.LocalArtifact):
            rows.append([sessions.clean_title(item.title, _TITLE_TEXT_CHARS) or "-", "local",
                         _local_day(item.date), _local_page_location(item)])
            continue
        owner = ",".join(item.accounts)
        if item.ownership == artifacts.OWNERSHIP_UNCERTAIN:
            owner += " ?"
        rows.append([sessions.clean_title(item.title, _TITLE_TEXT_CHARS) or "-", owner,
                     _local_minute(item.last_published), item.url])
    lines = _aligned(rows)
    print(lines[0])
    for line, artifact in zip(lines[1:], shown):
        print(line)
        if isinstance(artifact, localartifacts.LocalArtifact):
            # 本地页面的路径已在 URL 列里，也没有会话可续，--path、--cmd 都不再多打一行
            continue
        if show_path:
            # 路径来自会话内容，过 clean_title 去掉控制字符；源文件多在临时 scratchpad 里，常已被清掉
            source_path = artifact.representative.publish.path
            if source_path is None:
                print(_("  (no source file)"))
            else:
                print("  " + sessions.clean_title(source_path, len(source_path))
                      + ("" if os.path.isfile(source_path) else _("  (missing)")))
        if show_cmd:
            # URL 列已经很宽，不像 sessions --cmd 那样尝试并成一列，命令一律单独一行
            print("  " + _artifact_resume(artifact, by_name, tilde=True))
    if any(artifact.ownership == artifacts.OWNERSHIP_UNCERTAIN for artifact in entries):
        print(_UNCERTAIN_NOTE)
    if total > len(shown):
        print(_("showing {} of {} artifacts; use --limit 0 for all, or --grep TEXT to narrow").format(
            len(shown), total))
    return accounts.EXIT_OK


def _local_pages(config: Config, needle: Optional[str]) -> List["localartifacts.LocalArtifact"]:
    """读全部登记的本地清单，按 --grep 过滤；读不了的清单、跳过的条目只警告（方案 feature-local-artifacts §3）。"""
    pages, results = localartifacts.collect(config.local_artifact_indexes)
    for index, result in results:
        if result.error is not None:
            warn(_("could not read local artifact index {}: {}").format(index, result.error))
        elif result.skipped:
            warn(_("skipped {} item(s) without title or entry in {}").format(result.skipped, index))
    if needle is None:
        return pages
    return [page for page in pages if any(needle in text.casefold() for text in (
        page.title, page.description, page.path, page.project, page.task, *page.tags))]


def _local_day(moment: Optional[datetime]) -> str:
    # 清单只记到日期，不写成 00:00，免得看起来像真有那个时刻
    return moment.strftime("%Y-%m-%d") if moment is not None else "-"


def _local_page_location(page: "localartifacts.LocalArtifact") -> str:
    # 路径来自用户的清单，同样过 clean_title 去掉控制字符；页面被删了照样列出，标 (missing)。
    # 只给人看、不拼进命令，所以主目录换成 ~ 但不加 shell 引号（Windows 路径里的反斜杠加了引号反而难读）
    shown = sessions.clean_title(page.path, len(page.path))
    home = os.path.expanduser("~")
    if os.path.isabs(home) and home != os.sep and shown.startswith(home + os.sep):
        shown = "~" + shown[len(home):]
    return shown + ("" if os.path.isfile(page.path) else _("  (missing)"))


def _local_page_json(page: "localartifacts.LocalArtifact") -> dict:
    return {"title": sessions.clean_title(page.title, _TITLE_JSON_CHARS),
            "description": sessions.clean_title(page.description, _TITLE_JSON_CHARS),
            "path": page.path, "path_exists": os.path.isfile(page.path),
            "date": page.date.strftime("%Y-%m-%d") if page.date is not None else None,
            "tags": page.tags, "project": page.project, "task": page.task, "index": page.index}


# ---- 本地清单的登记、撤销与查看（方案 feature-local-artifacts §5.1） ----

def _check_artifacts_index_args(args: argparse.Namespace) -> None:
    if not (args.add_index is not None or args.remove_index is not None or args.indexes):
        return
    if (args.name is not None or args.grep is not None or args.limit is not None or args.json or args.cmd
            or args.path or args.no_local):
        raise UsageError(_("--add-index, --remove-index and --indexes cannot be combined with other options"))


def _stored_index_path(raw: str) -> str:
    """配置里保存的写法：绝对路径或 ~ 开头的原样保存（主目录变了也能用），相对路径换成绝对路径。"""
    stored = raw if raw.startswith("~") or os.path.isabs(raw) else os.path.abspath(raw)
    try:
        return check_local_index_path(stored)
    except ValueError as exc:
        raise UsageError(_("local index {}").format(exc))


def _index_key(path: str) -> str:
    # 同一文件的不同写法（~ 与绝对路径、经过软链）算同一份，重复登记才认得出来
    return os.path.normcase(os.path.realpath(os.path.expanduser(path)))


def _registered_index(config: Config, raw: str) -> Optional[str]:
    key = _index_key(_stored_index_path(raw))
    return next((index for index in config.local_artifact_indexes if _index_key(index) == key), None)


def _index_count_text(result: "localartifacts.IndexResult") -> str:
    text = _("{} page(s)").format(len(result.items))
    if result.skipped:
        text += _(", {} item(s) skipped without title or entry").format(result.skipped)
    return text


def _precheck_add_index(raw: str) -> Optional[int]:
    """加锁前的只读检查：清单读不了就拒绝；已登记时只报条数、退出码 0。返回 None 表示要写配置。

    每次出完交互页都会自动运行一次登记，所以重复登记必须是不报错、不写文件的空操作。
    """
    stored = _stored_index_path(raw)
    result = localartifacts.read_index(stored)
    if result.error is not None:
        error(_("cannot register local index {}: {}").format(stored, result.error), phase="artifacts")
        return accounts.EXIT_ERROR
    config, _unused = load_config()
    existing = _registered_index(config, stored)
    if existing is None:
        return None
    info(_("local index {} is already registered ({})").format(existing, _index_count_text(result)))
    return accounts.EXIT_OK


def _change_local_indexes(new: Config, args: argparse.Namespace) -> Optional[int]:
    """在写锁内修改配置里的清单列表；无需写入时返回退出码，返回 None 表示继续收敛写入。"""
    if args.add_index is not None:
        stored = _stored_index_path(args.add_index)
        # 加锁前检查过，但锁外另一条命令可能刚登记了同一份
        existing = _registered_index(new, stored)
        if existing is not None:
            info(_("local index {} is already registered ({})").format(
                existing, _index_count_text(localartifacts.read_index(existing))))
            return accounts.EXIT_OK
        new.local_artifact_indexes.append(stored)
        return None
    existing = _registered_index(new, args.remove_index)
    if existing is None:
        info(_("local index {} is not registered").format(args.remove_index))
        return accounts.EXIT_OK
    new.local_artifact_indexes.remove(existing)
    return None


def cmd_artifacts_indexes() -> int:
    config, _unused = load_config()
    if not config.local_artifact_indexes:
        print(_("no local indexes registered; add one with `multi-claude artifacts --add-index FILE`"))
        return accounts.EXIT_OK
    rows = [["INDEX", "PAGES", "STATUS"]]
    for index in config.local_artifact_indexes:
        result = localartifacts.read_index(index)
        if result.error is not None:
            rows.append([index, "-", "unreadable: " + result.error])  # i18n: keep
        else:
            rows.append([index, str(len(result.items)),
                         "ok" if not result.skipped else "{} item(s) skipped".format(result.skipped)])  # i18n: keep
    for line in _aligned(rows):
        print(line)
    return accounts.EXIT_OK


@functools.lru_cache(maxsize=None)
def _recorded_directory(main_file: str, project: str) -> Optional[str]:
    """从主会话记录里找属于 project 的目录；找不到或读不了时返回 None。

    结果在本次运行内缓存：一个会话可能发布过很多 artifact，而换过目录的大文件每找一次都要通读。
    """
    try:
        directory = sessions.read_session(main_file).directory
    except OSError:
        return None
    return directory if directory is not None and sessions.in_project(directory, project) else None


def _artifact_resume(artifact: "artifacts.Artifact", by_name: dict, tilde: bool = False) -> str:
    """代表副本所在会话的续聊命令；子代理里发布的，续的是父会话。"""
    copy = artifact.representative
    publish = copy.publish
    source = by_name[copy.account]
    # _resume_command 只读 session_id 与 directory，其余字段按真实值填，不编造
    main_file = os.path.join(source.directory, "projects", publish.project, publish.session_id + ".jsonl")
    directory = publish.cwd
    if directory is None or not sessions.in_project(directory, publish.project):
        # 发布那一行可能没有可信的目录；也可能是在子目录里发布、会话中途换过目录，发布时的目录找不到这份会话记录
        directory = _recorded_directory(main_file, publish.project) or directory
    session = sessions.SessionInfo(publish.session_id, directory, publish.project, "", sessions.TITLE_NONE, None,
                                   artifact.last_published or _EPOCH, main_file)
    resume = _resume_command(source, session, tilde=tilde)
    if directory is None and tilde:
        resume += _("  (start directory unknown; project {})").format(
            sessions.clean_title(publish.project, len(publish.project)))
    return resume


def _artifact_json(artifact: "artifacts.Artifact", by_name: dict) -> dict:
    publish = artifact.representative.publish
    return {"url": artifact.url, "title": sessions.clean_title(artifact.title, _TITLE_JSON_CHARS),
            "description": sessions.clean_title(artifact.description, _TITLE_JSON_CHARS),
            "accounts": artifact.accounts, "ownership": artifact.ownership,
            "first_published": _iso(artifact.first_published), "last_published": _iso(artifact.last_published),
            "publishes": artifact.publishes, "directory": publish.cwd, "project": publish.project,
            "session_id": publish.session_id, "path": publish.path,
            "path_exists": bool(publish.path) and os.path.isfile(publish.path), "audience": publish.audience,
            "resume": _artifact_resume(artifact, by_name)}


def _resume_command(source: _SessionSource, session: sessions.SessionInfo, tilde: bool = False) -> str:
    """续聊命令。Claude 按当前目录找会话，所以先 cd 到会话记录所在项目目录对应的目录；目录未知时只给后半段。

    tilde 为真时把主目录写成 ~，只用于给人看的文本输出；JSON 的 resume 字段保持绝对路径。
    """
    resume = "{} --resume {}".format(source.launcher, session.session_id)  # i18n: keep
    if session.directory is None:
        return resume
    if platform.IS_WINDOWS:
        return _cd_and_run(session.directory, resume)
    target = _tilde_path(session.directory) if tilde else shlex.quote(session.directory)
    return "cd {} && {}".format(target, resume)  # i18n: keep


def _cd_and_run(directory: str, command: str) -> str:
    """先进入 directory 再运行 command 的一行命令。Windows 上写成 PowerShell（单引号串里只有 ' 需要写成 ''）。"""
    if platform.IS_WINDOWS:
        return "Set-Location '{}'; {}".format(directory.replace("'", "''"), command)  # i18n: keep
    return "cd {} && {}".format(shlex.quote(directory), command)  # i18n: keep


def _tilde_path(directory: str) -> str:
    """把主目录之下的目录写成 ~/…，可直接拼在 cd 后面；不在主目录之下时与 shlex.quote 相同。

    按字符串前缀比较，不解析软链：会话里记的是当时的目录原文。
    """
    home = os.path.expanduser("~")
    if not os.path.isabs(home) or home == os.sep:
        return shlex.quote(directory)
    if directory == home:
        return "~"
    if not directory.startswith(home + os.sep):
        return shlex.quote(directory)
    rest = directory[len(home) + 1:]
    # 波浪号必须留在引号外面，放进引号里 shell 不会把它展开成主目录
    return "~/" + shlex.quote(rest) if rest else "~"


# 显示宽度的算法放在 i18n（失败提示、帮助折行也要用），这里沿用原名，调用处不变
_display_width = display_width


def _aligned(rows: List[List[str]]) -> List[str]:
    """按显示宽度对齐各列，返回每行的文字；列间两个空格，最后一列不补空格。"""
    widths = [max(_display_width(row[index]) for row in rows) for index in range(len(rows[0]))]
    lines = []
    for row in rows:
        # str.ljust 按字符数补空格，中文标题会少补；这里按显示宽度补
        cells = [cell + " " * (width - _display_width(cell)) for cell, width in zip(row, widths)]
        lines.append("  ".join(cells).rstrip())
    return lines


def _local_minute(moment: Optional[datetime]) -> str:
    if moment is None:
        return "-"
    try:
        return moment.astimezone().strftime("%Y-%m-%d %H:%M")  # i18n: keep
    except (OverflowError, OSError, ValueError):
        # 会话文件里的时间戳可以是任何合法的 ISO 时间；公元 1 年、9999 年这类值换算成本地时间会越界。
        # 当作没有时间显示，不让一条坏记录中断整张表
        return "-"


def cmd_statusline(action: str, path: str, dry_run: bool) -> int:
    """包装或还原设置文件中的 statusLine 命令。文件不合法时退出 1 且不改动；其它写入错误由 main 统一处理。"""
    try:
        if action == "install":
            # 包装命令里写的是绝对路径：Claude 执行 statusLine 时的 PATH 不一定含 multi-claude 所在目录。
            executable = platform.which(statusline.EXECUTABLE)
            if executable is None:
                error(_("{} is not on PATH; the wrapped statusLine needs its full path").format(statusline.EXECUTABLE),
                      phase="statusline")
                return accounts.EXIT_ERROR
            result = statusline.install(path, executable, dry_run=dry_run)
        else:
            result = statusline.uninstall(path, dry_run=dry_run)
    except statusline.StatuslineError as exc:
        error(str(exc), phase="statusline")
        return accounts.EXIT_ERROR
    changed = result.state in (statusline.WRAPPED, statusline.REWRAPPED, statusline.RESTORED)
    if dry_run and changed:
        info(_("statusline: would be {} {}").format(result.state, result.target))
    else:
        info(_("statusline: {} {}").format(result.state, result.target))
    if result.backup:
        info(_("backup: {}").format(result.backup))
    if changed:
        info(_("command: {}").format(result.command))
    if not dry_run and result.state in (statusline.WRAPPED, statusline.REWRAPPED):
        # 实测（2026-10-01）：包装前就在运行的会话一直不产生快照，新会话收到第一次回复后才有。
        info(_("note: Claude sessions that are already running keep the old status line. Usage is recorded from "
               "sessions started after `install`, once they have had their first reply"))
    return accounts.EXIT_OK


def cmd_doctor(as_json: bool, verbose: bool, network: bool = False) -> int:
    try:
        checks = doctor.run_checks(network)
    except OSError as exc:
        # 意外的读写错误也记成一条检查结果，保证 --json 在任何情况下都输出合法 JSON。
        checks = [doctor.Check("doctor", doctor.LEVEL_ERROR, "-", "{}: {}".format(type(exc).__name__, exc))]
    if as_json:
        _print_json(doctor.to_dict(checks))
    else:
        for line in doctor.format_text(checks, verbose):
            print(line)
    return doctor.exit_code(checks)


if __name__ == "__main__":
    sys.exit(main())
