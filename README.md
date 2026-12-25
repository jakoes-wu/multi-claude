# multi-claude

**English** | [简体中文](https://github.com/jakoes-wu/multi-claude/blob/main/README.zh-CN.md)

[![Release](https://img.shields.io/github/v/release/jakoes-wu/multi-claude)](https://github.com/jakoes-wu/multi-claude/releases)
[![CI](https://github.com/jakoes-wu/multi-claude/actions/workflows/ci.yml/badge.svg)](https://github.com/jakoes-wu/multi-claude/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/multi-claude-cli)](https://pypi.org/project/multi-claude-cli/)
![Python](https://img.shields.io/badge/python-3.8%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](https://github.com/jakoes-wu/multi-claude/blob/main/LICENSE)
![Platform](https://img.shields.io/badge/platform-macOS%20%7C%20Linux%20%7C%20Windows-lightgrey)

Use several [Claude Code](https://code.claude.com/docs) accounts on one machine, at the same time. Each account keeps its own login, settings and history and, if you like, its own proxy. No more logging out and in again.

It never copies or exports your login and edits your shell startup files only to set up tab completion, inside a marked block, or for fish in a completion file of its own ([Diagnostics and completion](#diagnostics-and-completion)). Only `list` reads an account's access token and goes online, to ask Anthropic for the current plan (renewing the token first if it has expired); `list --offline` skips all of that. `doctor --network` and the optional [pre-launch network check](#pre-launch-network-check) also go online, but only when you ask for them and without any login.

```sh
claude-work        # Claude Code with your work account
claude-personal    # Claude Code with your personal account, in another terminal
multi-claude       # your accounts, their logins and usage
```

![multi-claude demo: add two accounts and list them](https://raw.githubusercontent.com/jakoes-wu/multi-claude/main/docs/assets/demo.gif)

<sub>The accounts in the demo are examples.</sub>

## How it works

Claude Code keeps its settings, login and history in the directory named by `CLAUDE_CONFIG_DIR` (default `~/.claude`). The official documentation suggests one directory per account. multi-claude manages those directories for you and gives every account its own launcher command, optionally with its own proxy, environment variables and fixed arguments:

```text
claude-work       -> CLAUDE_CONFIG_DIR=~/.cc/work      HTTPS_PROXY=http://127.0.0.1:7901
claude-personal   -> CLAUDE_CONFIG_DIR=~/.cc/personal  (inherits your shell's proxy settings)
claude-main       -> your original ~/.claude account, still logged in
claude            -> unchanged
```

The launchers are plain shell scripts. They keep working even if you uninstall multi-claude.

## Features

- **Your login stays yours** — logins are never copied or exported. One command touches them: `list` takes each account's access token (from the keychain, or `.credentials.json` on Linux) to ask Anthropic which plan the account is on, and when that token has expired it renews it the way Claude Code does and saves the new one in the same place. Tokens stay in memory and go only to Anthropic (`api.anthropic.com`, and `platform.claude.com` for a renewal), through that account's proxy. `list --no-refresh` never writes, `list --offline` reads nothing. Every other command only checks whether a login exists. `migrate-default` and `restore` move whole account directories, and on Linux the credentials file moves with its directory without being opened.
- **Only `list`, `doctor --network` and the network check go online** — the plan lookup of `list` (one request per account, plus one to renew an expired token), the connection check of `doctor --network` (one `HEAD /` without credentials to `api.anthropic.com` and `platform.claude.com` per proxy, repeated once if it fails) and, for accounts where you turned it on, the [pre-launch network check](#pre-launch-network-check) (a TCP connection to the proxy port, `GET /cdn-cgi/trace` on `api.anthropic.com` without credentials, and the Clash / mihomo controller set with `clash-api`) are the only connections multi-claude makes: no telemetry, no usage reporting, no update checks. `list --offline` makes none. Only the installer, pipx or Homebrew download the package.
- **Leaves your shell alone** — when `PATH` needs a change, it prints the line to add instead of editing `~/.zshrc` or `~/.bashrc`.
- **Changes only what you ask** — it writes its own configuration and state, the launchers, account directories (including the VS Code data that `code` keeps in `<root>/.apps`) and shared links. A Claude Code settings file is changed only by `statusline install` (the file you name, with a backup) and `add --config-from` (the new account's `settings.json`).
- **Migrate the default account** — move your existing `~/.claude` into the account root without logging out. `claude` keeps working exactly as before.
- **Add accounts** — create an account directory and a `claude-<name>` launcher, or adopt a directory you already have.
- **Per-account proxy** — a local port, an HTTP(S) proxy URL, `off`, or `inherit`.
- **Extra environment variables and fixed arguments** — global defaults plus per-account values, for example `--settings` or `--permission-mode`.
- **One-step deployment** — `install.sh --config accounts.json` installs the tool and creates every account in the file.
- **Idempotent** — every command can be re-run safely. Write commands print only what changes (`--verbose` lists everything); conflicts with files multi-claude does not own are reported without changing anything; an interrupted migration resumes where it stopped.
- **Optional shared resources** — link `CLAUDE.md`, `skills`, `agents` and `commands` from one shared directory into selected accounts.

## Prerequisites

**Servers.** None. multi-claude runs only on your own computer; its only network requests are the plan lookups and token renewals of `list`, the connection check of `doctor --network` and the optional pre-launch network check, all sent to Anthropic (plus, for the Clash checks, the Clash / mihomo controller set with `clash-api`).

**Your computer.**

| | Needed | Optional |
| ---- | ---- | ---- |
| Operating system | macOS, Linux (WSL counts as Linux) or Windows | — |
| Tools | Python 3.8+ (`python3`, standard library only); Claude Code (`claude`); `curl` or `wget`, and `tar`, for the installer | `pipx` or Homebrew, to install from PyPI or the tap; `lsof`, so that `migrate-default` and `restore` can find processes using `~/.claude` (Linux falls back to `/proc`); VS Code's `code` command, for `multi-claude code` |

Install what is missing:

```sh
# macOS (with Homebrew, https://brew.sh); curl, tar and lsof come with macOS
brew install python
curl -fsSL https://claude.ai/install.sh | bash    # Claude Code, if you do not have it yet

# Debian / Ubuntu / WSL
sudo apt update
sudo apt install -y python3 curl tar lsof
curl -fsSL https://claude.ai/install.sh | bash    # Claude Code, if you do not have it yet
```

On Windows, install Python 3.8+ from https://www.python.org/downloads/windows/ or the Microsoft Store, then in
PowerShell:

```powershell
irm https://claude.ai/install.ps1 | iex    # Claude Code, if you do not have it yet
python -m pip install --user pipx
python -m pipx ensurepath                  # then open a new terminal
```

Other ways to install Claude Code: https://code.claude.com/docs/en/setup

## Installation

From a clone:

```sh
git clone https://github.com/jakoes-wu/multi-claude.git
cd multi-claude
./install.sh
```

Or directly:

```sh
curl -fsSL https://raw.githubusercontent.com/jakoes-wu/multi-claude/main/install.sh | sh
```

The tool goes to `~/.local/share/multi-claude` and the `multi-claude` command to `~/.local/bin`. Use `--prefix DIR` to install somewhere else. Make sure `~/.local/bin` is on your `PATH`; the installer only prints a hint for that. It does set up tab completion: it adds a marked block to `~/.zshrc`, `~/.bashrc` (`~/.bash_profile` on macOS) or a fish completion file, which generates the completion each time a shell starts, so it stays current after upgrades. Pass `--no-completion` (or set `MULTI_CLAUDE_NO_COMPLETION=1`) to leave your shell profile alone; `./install.sh --uninstall` removes the block. pipx and Homebrew users run `multi-claude completion --install` once.

The `multi-claude` command runs with the `python3` found on `PATH` at install time. If that is a version-manager shim (pyenv, asdf, mise), the installer writes the interpreter behind it instead: a shim adds tens of milliseconds to every start, and with the statusline hook installed that happens on every status-line redraw. Run the installer again after removing that Python version.

Alternatively, from PyPI: `pipx install multi-claude-cli` (upgrade with `pipx upgrade multi-claude-cli`). The command is still `multi-claude`. Use either pipx or the installer, not both: they put the same command in `~/.local/bin`.

With Homebrew: `brew install jakoes-wu/tap/multi-claude` (upgrade with `brew upgrade multi-claude`). It installs into Homebrew's own prefix, so remove other installations first to avoid two `multi-claude` commands on your `PATH`.

**Verified downloads.** From v0.4.0 on, every release publishes `multi-claude-<tag>.tar.gz` and `SHA256SUMS`. The remote installer downloads that archive and checks its SHA-256 before installing anything; a mismatch stops the installation. Branches and older releases are installed unverified (the installer says so); set `MULTI_CLAUDE_REQUIRE_CHECKSUM=1` to refuse them. The checksum is published next to the archive, so it protects against a damaged or altered download, not against a compromised GitHub account.

Run `./install.sh --help` for all options.

### Windows

Windows support is new. Install it with pipx; the installer script is for macOS and Linux only. If `pipx` is not
installed yet, run these in cmd or PowerShell (with Python 3.8 or later; use `python` instead of `py` if you do not
have the Python launcher):

```
py -m pip install --user pipx
py -m pipx ensurepath
py -m pipx install multi-claude-cli
```

Then open a new terminal so the `PATH` change takes effect, and check with `multi-claude --version`. With pipx
already on `PATH`, `pipx install multi-claude-cli` is enough. Everything above works the same way, with these
differences:

- Launchers are `claude-<name>.cmd` and `claude-auto.cmd` in `%USERPROFILE%\.local\bin` (the directory
  `pipx ensurepath` adds to `PATH`), so they run from PowerShell and cmd alike. They read the proxy, variables
  and arguments from the configuration each time they start, so a change takes effect without `apply`.
- Account directories are in `%USERPROFILE%\.cc` and the configuration in `%APPDATA%\multi-claude`.
- Shared directories are linked with directory junctions, which need no special rights. Sharing a single file
  (such as `CLAUDE.md`) needs a file symbolic link, which needs Developer Mode (Settings > System > For
  developers) or an administrator terminal; without it, `add` and `apply` stop and say so. Exclude the file
  with `--shared-exclude` to share the rest.
- `migrate-default` refuses while any Claude process is running: Windows does not let it see which account
  another process uses. Close every Claude window, terminal and IDE first.
- `statusline` needs Git for Windows, whose Git Bash is what Claude Code uses to run the status line. A
  `statusLine` setting with `"shell": "powershell"` cannot be wrapped.
- Paths containing `"`, `%` or `!` cannot be written into a `.cmd` launcher; `apply` reports such an account as
  a conflict.
- cmd reads a `.cmd` file in the console code page, so a launcher never contains non-ASCII characters. When the
  Python or package path has them (for example a Chinese user name), the launcher writes it as
  `%USERPROFILE%\...` (or `%LOCALAPPDATA%`, `%APPDATA%`), or else as its 8.3 short name. A non-ASCII path
  that cannot be written with a variable and has no short name is reported as a conflict.
- When Claude exits (Ctrl+C or `/exit`), cmd may flash "Terminate batch job (Y/N)?" for a moment: the launcher is
  a batch file. It closes by itself; Claude has already exited and nothing is lost.
- `multi-claude completion --install` adds tab completion to the profile of each installed PowerShell (5.1 and 7),
  keeping the profile's encoding. A profile in UTF-16 (what `>>` writes in Windows PowerShell 5.1) is reported and
  left unchanged; save it as UTF-8 first. When there is no profile yet and the execution policy does not allow
  scripts, it is not created.

Continuous integration runs the Windows-specific tests on Windows (`tests/test_windows.py`); the rest of the test
suite runs on macOS and Linux only.

## Quick start

### 1. Create one account per login

```sh
multi-claude add work --proxy 7901   # an account "work" with its own launcher, through a local proxy on port 7901
multi-claude add personal            # another one that uses your shell's proxy settings
```

### 2. Log in once per account

```sh
multi-claude login work              # runs `claude auth login` for that account
multi-claude login personal
```

### 3. Use the launchers instead of `claude`

```sh
claude-work                          # in one terminal
claude-personal                      # in another, at the same time
```

### 4. Check that everything is right

```sh
multi-claude                         # accounts, logins, usage and any problem
multi-claude doctor                  # a full check, with a fix for each problem
```

### Already using Claude Code?

Your existing `~/.claude` is not touched and keeps working as plain `claude`. To manage it as an account too, see [Migrating `~/.claude`](#migrating-claude) (optional; run it from a plain terminal with all Claude sessions closed).

## Everyday tasks

Each section below stands on its own; read the ones you need. The [command reference](#commands) lists every option.

### Proxy values

| Value | Effect in the launcher |
| ---- | ---- |
| `inherit` (default) | Leaves proxy variables exactly as they are in your shell. |
| `off` | Unsets `HTTPS_PROXY`, `HTTP_PROXY`, `ALL_PROXY`, `NO_PROXY` and their lowercase forms. |
| `7901` | Same as `http://127.0.0.1:7901`. |
| `http://host:port`, `https://host:port` | Sets `HTTPS_PROXY`/`HTTP_PROXY` (both cases), removes an inherited `ALL_PROXY` (Claude Code falls back to it for its own git calls), and appends `localhost,127.0.0.1,::1` to your existing `NO_PROXY`. |

SOCKS URLs are rejected: [Claude Code does not support SOCKS proxies](https://code.claude.com/docs/en/network-config). Proxy URLs must not contain a user name or password, because launchers are plain, world-readable files.

**Settings files win.** If an account's `settings.json`, its `.claude.json`, or a file passed with `--settings` sets a proxy variable in its `env` block, Claude Code uses that value instead of the launcher's. multi-claude warns about this (it reads only the variable names, never the values). Managed settings deployed by an administrator are not checked.

**Background sessions.** The background supervisor of an account inherits the environment of the shell that first starts it. If you need background sessions to use a proxy reliably, put the proxy in that account's own `settings.json` `env` block and set the account's proxy in multi-claude to `inherit`, so the two settings do not fight each other.

`CLAUDE_CODE_HTTP_PROXY` and `CLAUDE_CODE_HTTPS_PROXY` are not changed by launchers, not even with `off`; `list` mentions them when they are set.

### Pre-launch network check

Off by default, set per account. When it is on, `claude-<name>`, `claude-auto`, `run`, `login` and `code` check the network first and refuse to start Claude Code when a check fails (exit code 5). `mcp` is not checked.

| Setting | Checks |
| ---- | ---- |
| `multi-claude netcheck NAME basic` | The proxy Claude Code will use accepts a TCP connection (3 s timeout). |
| `multi-claude netcheck NAME strict [--country CC]` | The port, then `https://api.anthropic.com/cdn-cgi/trace` fetched without a proxy (with Clash TUN on, that request usually goes through TUN) and through the proxy: both must report `loc` equal to `CC` (default `US`). If the connection is cut off midway or the proxy answers 502/503/504, the request is tried once more (timeouts are not retried). Only `http://` proxies are supported here. |
| `multi-claude netcheck NAME --clash-tun on` | Clash / mihomo has TUN on and is not in `direct` mode, read from `GET /configs` of its external controller. Independent of the level. |
| `multi-claude netcheck NAME --clash-global on` | Clash / mihomo is in global mode. Without `--clash-tun on` it only covers traffic sent to the proxy port, so a warning is printed. |
| `multi-claude netcheck NAME --clash on` | Both Clash checks (shorthand for the two above; `--clash off` turns both off). |
| `multi-claude netcheck NAME off --clash off` | Turn it off. |

```sh
multi-claude proxy work 7901
multi-claude netcheck work strict              # turn it on
multi-claude netcheck work                     # show the setting and run every check now (exit 0 or 5)
multi-claude clash-api auto                    # find the running Clash / mihomo controller
multi-claude clash-api 127.0.0.1:9097 --secret-stdin < secret.txt   # or set it by hand
```

"The proxy Claude Code will use" is worked out the same way as `doctor --network`: the launcher's proxy setting (or your shell's proxy variables with `inherit`), overridden by the `env` block of the account's `settings.json`. If that file cannot be read, no proxy is in effect, the proxy is SOCKS or malformed, or `NO_PROXY` covers `api.anthropic.com`, the check fails and says why. Setting a level while no proxy is in effect only prints a warning, because the proxy may come from the shell at launch. An account whose requests go elsewhere (`ANTHROPIC_BASE_URL`, Bedrock, Vertex or Foundry) is still checked against `api.anthropic.com`, and the result line says so.

`clash-api` takes `HOST:PORT`, `unix:/PATH` (macOS, Linux) or `\\.\pipe\NAME` (Windows); the secret is read from standard input only and is stored in the configuration file. `clash-api auto` reads the controller from the arguments of running Clash / mihomo processes and their configuration files (and Clash Verge's `config.yaml` on macOS and Windows), tries each one with `GET /configs`, and saves the first that answers; it only uses addresses on this machine. Turning a Clash check on while no controller is set runs the same search. `clash_api` is a setting of this machine: `apply -f` ignores it in the file.

A launch that passes prints one line to stderr, `multi-claude: network check passed for account work (strict, US; 812 ms)`. A failed one says that Claude Code was not started, names the check that failed and why, gives the likely cause and a fix for that kind of failure, and then lists the command that runs every check (`multi-claude netcheck NAME`, which prints the same causes and fixes under each failed check), the checks that passed, how to skip the check once and how to turn it off:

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

"The node itself is not tested": the Clash check only reads Clash's settings (TUN, mode) from its controller, so it can pass while the node is down. Skipping once is not recommended, since nothing then confirms that Claude Code goes out through the line you expect; if you must, run `MULTI_CLAUDE_SKIP_NETCHECK=1 claude-work` (PowerShell: `try { $env:MULTI_CLAUDE_SKIP_NETCHECK=1; claude-work } finally { Remove-Item Env:MULTI_CLAUDE_SKIP_NETCHECK }`). Only the value `1` skips. The variable is removed before Claude Code starts, so a session started from inside Claude Code is checked again; `multi-claude env` refuses to set it.

Limits:

- **It checks once, at launch.** If the proxy or Clash goes down while Claude Code is running, Claude Code may connect directly. To rule that out, block Claude Code from the network in a firewall except through the proxy.
- **The VS Code extension and plain `claude` are not covered.** `multi-claude code` checks once before opening VS Code.
- **Only the launcher and the account's `settings.json` are read.** `--settings` in fixed or command-line arguments, managed settings and a project's `.claude/settings*.json` can change the proxy without the check knowing. A `MULTI_CLAUDE_SKIP_NETCHECK` written into a settings file `env` block reaches Claude Code but is not removed by multi-claude.
- On POSIX the checked launcher runs `multi-claude netgate NAME` first (from `/`), so `multi-claude` must be on `PATH` (exit 127 otherwise) and the launcher reads `config.json` when it runs: with a different `XDG_CONFIG_HOME` it reports that the account is not registered. After upgrading, open a new terminal: an older `multi-claude` still first on `PATH` does not know `netgate`, and a checked launcher then refuses to start with exit code 2.
- Exit code 5 can also come from Claude Code itself; look for `network check failed` on stderr (kept in English when messages are in Chinese).

### Environment variables and arguments

```sh
multi-claude args --defaults -- --ide --permission-mode acceptEdits \
  --allowedTools "Bash(git status),Read" \
  --settings ~/.claude-shared/settings.json
multi-claude env --defaults CLAUDE_CODE_PLUGIN_CACHE_DIR=~/.claude-shared/plugins
multi-claude env work MAX_THINKING_TOKENS=8000 --unset OLD_VAR
```

- Account values override defaults with the same name; arguments are the defaults followed by the account's own, and whatever you type after `claude-<name>` always comes last.
- A value that is exactly `~` or starts with `~/` is expanded to an absolute path. Other values are written literally (no `$` expansion). `--settings=~/x` is **not** expanded; write `--settings ~/x` instead.
- Variables that decide which login is used (`CLAUDE_CONFIG_DIR`, `CLAUDE_SECURESTORAGE_CONFIG_DIR`, `CLAUDE_CODE_CUSTOM_OAUTH_URL`, `HOME`, `USER`), the proxy variables (use `proxy`), and credentials (API keys, tokens, secrets, passwords) are rejected. Put credentials in the account's `settings.json` `env` block or use `apiKeyHelper`.
- `args` needs an explicit `--`. Options that take several values, such as `--allowedTools` or `--add-dir`, swallow every following argument that does not start with `-`. If one of them is the last option in the fixed arguments, it would eat the prompt you pass to the launcher; multi-claude warns about this. Put another option after it (as `--settings` above).
- Launchers always unset `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN` and `CLAUDE_CODE_OAUTH_REFRESH_TOKEN`: exported in a shell, any of them makes every account use that one credential instead of its own login. Running `claude` directly is not affected.

### Shared resources

```sh
multi-claude add work --shared            # share from ~/.claude-shared (or the shared directory already set)
multi-claude set work --shared ~/claude-common  # make ~/claude-common the shared directory for every account
```

Put the `agents`, `commands`, `skills` or `CLAUDE.md` you want every account to see into the shared directory; multi-claude does not create or fill it, and tells you when it has none of them yet. Changing the directory with `--shared DIR` (or `init --shared-dir DIR`) moves the links of every shared account.

The default items are `agents`, `commands`, `skills` and `CLAUDE.md`; only the items listed in `shared.items` are linked. multi-claude creates the missing links and remembers which links it created. Turning sharing off removes only those links; links you made yourself are left alone. A real file or directory at a link location is a conflict and is never overwritten.

If you already linked an account to the shared directory by hand, `multi-claude add NAME --shared --adopt` takes those links over without recreating them.

To keep one item out of a single account, for example so that it has its own `skills`:

```sh
multi-claude set work --shared-exclude skills    # removes the skills link multi-claude created
multi-claude set work --shared-include skills    # links it again
```

The other items stay shared, and the shared directory is not touched. A directory or link you put there yourself is left alone. `list` shows `yes (not: skills)`. With `apply -f`, an account without `shared_exclude` in the file shares every item again.

Items that hold one account's own state cannot be shared: `.credentials.json`, `.claude.json`, `settings.local.json`, `projects`, `history.jsonl`, `file-history`, `sessions`, `session-env`, `shell-snapshots` and `todos` (in any letter case). A configuration that lists one of them in `shared.items` is rejected.

**`skills/synced/`.** Claude Code stores skills synced from claude.ai in `skills/synced/`, one bucket per organization and account. If an account's `skills` is a real directory, turning sharing on is a conflict and multi-claude does not move anything. You may move the account's `skills/synced/<bucket>` into the shared directory's `skills/synced/` yourself: buckets of different accounts have different names and do not collide, but from then on that account's synced skills are written to the shared directory.

### Exporting and importing settings

```sh
multi-claude export work ~/work-settings.tar.gz     # on this machine
multi-claude import ~/work-settings.tar.gz client   # into another (existing) account, here or elsewhere
```

`export` writes `settings.json`, `CLAUDE.md`, `agents`, `commands`, `skills` and `output-styles` of the account, plus the MCP servers from its `.claude.json` (only the `mcpServers` entry), to a `.tar.gz` that only you can read. Logins, the rest of `.claude.json`, sessions, history and the plugin cache are never included. Items that are links (shared items) are skipped. If `settings.json` or the MCP servers contain values under names such as `API_KEY` or `Authorization`, `export` lists those names (not the values): treat the file like a password.

`import` copies the items into an account you created with `add`, and adds the MCP servers to its `.claude.json`. An item or MCP server that already exists with different content is a conflict: nothing is changed and the conflicts are listed. With `--force`, each one is first renamed to `<name>.multi-claude-bak.<timestamp>` and then replaced. An item that is a shared link is never replaced; turn sharing off for it first. `--dry-run` shows the plan. Restart running Claude sessions of the account after importing MCP servers; they keep their own copy of `.claude.json` and may overwrite the change.

Plugin choices travel in `settings.json` (`enabledPlugins`, `extraKnownMarketplaces`); Claude Code downloads the plugins again in the new account.

### Sharing MCP servers, plugins and settings

Shared links cover files and directories. For settings and MCP servers that every account should have, pass them on the command line of every launcher instead:

```sh
multi-claude args --defaults -- --mcp-config ~/.claude-shared/mcp.json --settings ~/.claude-shared/settings.json
multi-claude env --defaults CLAUDE_CODE_PLUGIN_CACHE_DIR=~/.claude-shared/plugins
```

- `--settings` is merged with each account's own `settings.json`: keys in the shared file win, other keys stay. Put `enabledPlugins`, `extraKnownMarketplaces`, `permissions` or `env` there.
- `--mcp-config` loads MCP servers from a JSON file (`{"mcpServers": {...}}`) in addition to each account's own. It takes several values, so keep another option after it (as `--settings` above); multi-claude warns otherwise.
- `CLAUDE_CODE_PLUGIN_CACHE_DIR` moves the plugins directory (marketplaces and the plugin cache), so plugins are downloaded once for all accounts.

### Choosing an account by directory

```sh
multi-claude route ~/work work           # anything under ~/work uses claude-work
multi-claude route ~/work/client-a ca    # the longest matching directory wins
multi-claude route --default main        # optional: used when no route matches
claude-auto                              # start Claude Code with the account for this directory
multi-claude which                       # show the choice without starting anything
```

Routes live in `config.json` and generate `~/.local/bin/claude-auto`. It compares physical paths (symbolic links are resolved), so `~/work` does not match `~/workshop`, and a route whose directory does not exist is ignored. When no route matches and no default is set, `claude-auto` runs plain `claude`. Arguments are passed through: `claude-auto -p "hello"`.

Because `claude-auto` is a launcher name, an account cannot be called `auto` while routes exist, and an account cannot be removed while a route still uses it (both are conflicts, exit code 3). `claude-auto` does not change your shell; add `alias claude=claude-auto` yourself if you want plain `claude` to follow the routes.

Downgrading to a version without routes keeps working with the configuration, but its next write drops the `routes` section and leaves `claude-auto` behind; remove the routes (or delete `claude-auto`) before downgrading.

### Usage

```sh
multi-claude usage
```

```text
NAME   5H         7D       UPDATED
work   23% 14:00  41% Fri  12m ago
home   -          -        no data (start claude-home once)
```

The numbers are the last values Claude Code itself cached in the account's `.claude.json` (for the default identity, `~/.claude.json`). `usage` never reads credentials and never calls the network, so the data can be old: `UPDATED` shows its age, and values older than an hour are marked `stale`. Claude Code writes this cache itself; when it refreshes it is not documented. A window whose reset time has passed shows `reset`.

For fresher numbers, let your status line record them. Claude Code passes the 5-hour and 7-day usage to the `statusLine` command each time it redraws the status line (Pro and Max plans, after the first response of a session). Wrap the `statusLine` command of the settings file that is actually in effect:

```sh
multi-claude statusline install ~/.claude/settings.json
```

The command becomes `<path of multi-claude> statusline-hook '<original command>'`. The hook saves the usage of the account it runs under (recognised by `CLAUDE_CONFIG_DIR`) in `~/.config/multi-claude/usage/` and then runs the original command with `/bin/sh -c`, so the status line looks and behaves the same. Only the percentages and reset times are saved, never the rest of the status-line data. `usage` then shows whichever is newer, the cache or the status line, and marks the latter `(statusline)`; `--json` has a `source` field.

- Only a file with an existing `"type": "command"` status line can be wrapped; the file is backed up next to itself (`*.multi-claude-bak.*`) before every change, and only `statusLine.command` changes. A symlinked file is changed at its target.
- Claude sessions that are already running keep the old status line. Usage is recorded from sessions started after `install`, once they have had their first reply.
- If several settings files define `statusLine`, wrap the one that wins (for example a file passed with `--settings` in the launcher arguments).
- Run `multi-claude statusline uninstall FILE` before uninstalling multi-claude; otherwise the status line stays empty because the wrapped command cannot be found. Running `install` again after multi-claude moves updates the path.

#### Token history

```sh
multi-claude usage --history                   # tokens per day, last 7 days, every account
multi-claude usage --history work --days 30 --by model
```

```text
work:
  DATE        INPUT   OUTPUT  CACHE READ  CACHE WRITE  REPLIES
  2026-10-01  1,246  499,681  273,254,361   5,926,527      612
```

`--history` counts the replies in the account's session files on this machine (`projects/**/*.jsonl`, including subagents): input, output, cache-read and cache-write tokens per day (local time) or per model. Only these counters are read; nothing else from the conversations is printed or stored, and nothing is sent anywhere. Sessions on other machines and deleted sessions are not counted. A session copied with `handoff` appears in both accounts; the `TOTAL` block counts each reply once. `--json` prints the same numbers for scripts.

`list` shows when each account was last used (`LAST USED`), from the newest session file or prompt history in its directory; a `handoff` into an account counts as use.

#### Plan and billing

```text
NAME  LOGIN     PLAN           BILLING  LOGIN ENDS     PROXY                  SHARED  5H         7D       LAST USED  STATUS
work  keychain  max (5x)       stripe   11-24 (25d)    http://127.0.0.1:7890  no      23% 14:00  41% Fri  5m ago     ok
home  keychain  pro            apple    11-04 (5d!)    inherit                no      -          -        2d ago     ok
old   keychain  token expired  -        10-20 (ended)  inherit                no      -          -        9d ago     ok
```

`PLAN` and `BILLING` are not cached values: every `list` asks Anthropic (`GET https://api.anthropic.com/api/oauth/profile`, the request Claude Code itself makes) with the account's own access token. `PLAN` is the subscription — `pro`, `max (5x)`, `max (20x)`, `team`, `enterprise`. `BILLING` is where the subscription is paid: `stripe` (claude.ai), `apple` (App Store), `google-play`, `aws-marketplace` and so on.

- The request uses the account's proxy setting, exactly like its launcher: the configured proxy, the proxy variables of your shell for `inherit`, none for `off`. If a proxy is configured and fails, the lookup fails; it never falls back to a direct connection. Only `http://` proxies work for the lookup.
- Access tokens last a few hours. When one has expired, `list` renews it first: it takes the same lock as Claude Code (`.oauth_refresh.lock` in the account directory), posts the refresh token to `https://platform.claude.com/v1/oauth/token`, and saves the new tokens where the old ones were, keeping everything else in the login untouched. A running Claude session picks the new token up by itself. If another process has just renewed the token, `list` uses that result and writes nothing; if another process holds the lock, `list` does not wait and shows `token expired` this time. This follows what Claude Code 2.1.295 does; it is not a documented interface.
- `token expired` means the access token has run out and could not be renewed; the subscription itself is not affected. The reason is on stderr (`token refresh failed for work: lock_busy`). Start `claude-NAME` once and run `list` again; when the reason is `refresh_rejected` or `no_refresh_token`, log in again with `multi-claude login NAME`. `list --no-refresh` never renews and never writes to a login.
- `-` means the account has no OAuth login, and `rejected` that the server refused the token.
- `error` comes with a reason on stderr, for example `plan lookup failed for work: timeout (via 127.0.0.1:7890, 10.01s)`. `tls_failed` usually means the Python that runs multi-claude has no root certificates (python.org installers ship an `Install Certificates.command`).
- `list --offline` skips the lookup — no token is read, nothing is sent — and prints the table without these columns (nor `LOGIN ENDS`). `list --json` carries the same data in each account's `plan` object (`refresh` tells whether a token was renewed); scripts should use it instead of parsing the table. The lookup adds about a second, at most 15; a renewal that is under way is allowed to finish first (the first Ctrl-C only prints a notice), so that the new login is not lost.

#### Login end date

A Claude Code login lasts for a fixed time; once it ends, the account has to sign in again, and renewing access tokens does not push the date back. `list` already reads each login to look up the plan, and the `LOGIN ENDS` column takes the end date from it (the same value as `loginExpiresAt` in `claude auth status --json`, Claude Code 2.1.318 and later). No request is added and the login is not read again, except right after a renewal, to pick up the new value.

- `11-24 (25d)` is 25 days away, `11-04 (5d!)` ten days or less, `10-30 (today!)` later today, `10-20 (ended)` already over. A date in another year is written in full. Days are counted in your local time zone; "ended" compares the exact time.
- Within ten days, or once ended, `list` reminds you on stderr, for example `login of home ends on 2026-11-04 (5 days left); run multi-claude login home to sign in again`. Run `multi-claude login NAME` to sign in again. An account whose renewal was refused only gets the existing `token refresh failed … run multi-claude login` line, not both.
- `-` means no end date was found (not signed in, API key only, or the login does not carry one); when no account has one, the column is left out. `list --offline` reads no login and has no such column.
- `list --json` gives each account `"login_ends": {"at": "2026-11-04T09:30:00Z", "days_left": 5, "ended": false}` (`at` in UTC; `days_left` by local date, negative once the date has passed), or `null`; with `--offline` the key is absent.

#### Renewal date

Anthropic's interface does not say when a subscription renews, and the date it implies is wrong for an account whose subscription was stopped and started again. Copy the date from the store's subscription page (App Store or Google Play) instead:

```sh
multi-claude set work --renews 2026-11-10   # the date the store shows
multi-claude set work --renews off          # forget it
```

Once any account has a date, `list` adds a `RENEWS` column (also with `--offline`, since nothing is looked up): `11-10 (25d)` is 25 days away, `10-19 (3d!)` three days or less, `10-16 (today!)` today, `10-10 (6d ago)` already passed. A date in another year is written in full, `2027-01-05 (81d)`. Days are counted in your local time zone. When a date has passed — usually because the store renewed the subscription — `list` reminds you on stderr to look up the new date. Accounts without a date show `-`; without any dates the table is unchanged.

`list --json` gives each account `"renews": {"date": "2026-11-10", "days_left": 25}` (`days_left` is negative once the date has passed), or `null`. The date is stored as `renews` in `config.json`; `apply -f FILE` treats it like any other account setting, so an account whose entry in FILE has no `renews` loses its date.

### Finding a session

Forgot which account or which directory a session was started in? `sessions` lists the sessions of every account and every project directory, newest first; `--cmd` adds the command that resumes each one:

```sh
multi-claude sessions
# TITLE             ACCOUNT  CREATED           UPDATED           SESSION ID
# Fix the importer  work     2026-10-11 16:05  2026-10-11 17:42  3c588340-1219-48df-a231-509866789487
multi-claude sessions work            # one account
multi-claude sessions --grep importer # title, directory or session id contains the text
multi-claude sessions --grep importer --cmd
# TITLE             ACCOUNT  CREATED           UPDATED           CMD
# Fix the importer  work     2026-10-11 16:05  2026-10-11 17:42  cd ~/project && claude-work --resume 3c588340-1219-48df-a231-509866789487
```

- `--cmd` puts the resume command in a `CMD` column when the whole table fits the width of the terminal; otherwise each command goes on its own line below its session. The `SESSION ID` column is left out, since each command ends with the session id. The home directory is written as `~`. When the output is piped, the width counts as 80 columns unless `COLUMNS` is set.
- It shows the 30 most recent sessions; `--limit N` changes that and `--limit 0` shows all. `--json` prints every match with the full fields (`directory`, `created`, `updated`, `title_source`, `file`, `resume`, `start_directory`, `copy`, `size`). `conversations` is another name for the same command.
- The title is the session's name in Claude Code; a session without one shows the beginning of its first prompt, and `-` if it has no prompt at all. Times are local. `UPDATED` is the time of the last message, or the file's modification time when the session has no timestamps.
- A `~/.claude` that has not been turned into an account is listed as `default`.
- A session copied with `handoff` appears once per account that has a copy.
- When a session is continued in another directory, Claude Code copies its file to that directory's project folder and leaves an old copy behind. Each file is listed with the command for its own directory, and a `NOTE` column tells the copies in one account apart: `newest copy` or `old copy` (by `UPDATED`), with the file size. If you continued an old copy by mistake, it can become the newest by time; the size helps to tell. With `--cmd` the column also shows `started in DIR` when the session was started in another directory. The column is left out when there is nothing to note.
- The command is read-only and stays on this machine: it reads the start and the end of each session file (and the rest only when neither shows the directory the file belongs to), prints the title (a piece of your conversation) to the terminal, and saves or sends nothing. It does not list subagent transcripts.
- If the directory a session file belongs to no longer exists, the `cd` in the resume command fails; `claude --resume` only finds a session from that directory.

### Finding an artifact

Published an artifact from one of the accounts and cannot remember which one, or where its source file was? `artifacts` lists the artifacts published from the Claude sessions of every account on this machine, newest first:

```sh
multi-claude artifacts
# TITLE           ACCOUNT  UPDATED           URL
# Release notes   work     2026-10-15 09:12  https://claude.ai/artifact/9GwmwTUZsiSYKj4fLD7XdB
multi-claude artifacts work               # only the artifacts owned by one account
multi-claude artifacts --grep release     # title, description, URL, directory, source file or session id
multi-claude artifacts --grep release --cmd   # adds the command that resumes the session below each one
multi-claude artifacts --path             # adds the local file each one was published from
# Release notes   work     2026-10-15 09:12  https://claude.ai/artifact/9GwmwTUZsiSYKj4fLD7XdB
#   /private/tmp/claude-501/…/scratchpad/notes.html  (missing)
multi-claude artifacts --json             # every match: source file (path, path_exists), session, publishes…
```

- The account is the one whose session published the artifact. A session copied with `handoff` holds the publishes made before the copy in both accounts; `handoff` therefore records each copy in `~/.config/multi-claude/handoffs.jsonl` (file names, sizes and SHA-256 hashes, no content), and `artifacts` uses it to give those publishes back to the source account.
- `a,b ?` means the owner is unknown: the session was copied before multi-claude recorded handoffs (before 0.12.0, or before the first `handoff` after upgrading), or the record could not be written, or the copy no longer starts with the bytes that were copied. The artifact is listed under every account that has a copy.
- Only artifacts published from Claude Code sessions on this machine are found: not those made on claude.ai or in the desktop app, and not those whose session was deleted. Backups made by `handoff --force` are not read. A handoff recorded for `~/.claude` before `migrate-default` no longer matches the account it became.
- The source file is usually in Claude's temporary scratchpad and is often gone: `--path` marks it `(missing)`, and `path_exists` in `--json` tells the same. An artifact published without a local file shows `(no source file)`. With both `--path` and `--cmd`, the path comes first.
- It shows the 30 most recent artifacts; `--limit N` changes that and `--limit 0` shows all. Listing stays on this machine: it reads the session files, prints titles, descriptions and paths taken from your sessions, and sends nothing. The first run reads every session file; later runs read only what was added since, using a cache at `~/.config/multi-claude/artifacts-cache.json` (mode 0600; it holds the session file paths and, from the sessions, the description of every Artifact call and the title, URL, source path, working directory and time of each publish). Deleting the cache only makes the next run slow again.

#### Pages kept on this machine

Pages you keep as local files instead of publishing can be listed in the same table. Keep a JSON index of them and register it once:

```bash
multi-claude artifacts --add-index ~/notes/_index/artifacts.json   # reports how many pages it lists
multi-claude artifacts --grep replay
# Replay comparison   local    2026-12-07        ~/notes/robot/replays.html
multi-claude artifacts --indexes          # the registered indexes, page counts and read errors
multi-claude artifacts --remove-index ~/notes/_index/artifacts.json
multi-claude artifacts --no-local         # leave the local pages out this time
```

The index is read, never written. Only these keys are used; any others are ignored:

```json
{
  "base": "..",
  "items": [
    {"title": "Replay comparison", "entry": "robot/replays.html", "date": "2026-12-07",
     "desc": "five replays side by side", "tags": ["robot"], "project": "robot", "task": "replays"}
  ]
}
```

- `title` and `entry` are required; an item without them is skipped with a warning. `entry` is an absolute path, a path starting with `~/`, or a path relative to `base`. `base` defaults to the folder of the index file; a relative `base` is relative to that folder too.
- Local pages show `local` as the account and the `date` as the time, and are sorted together with published artifacts; an item without a valid `date` goes last. A page whose file no longer exists is marked `(missing)`. `--grep` also searches `desc`, `tags`, `project` and `task`.
- `--add-index` refuses a file that does not exist or is not such an index. Registering the same file again changes nothing and only reports its page count, so a script that builds the index can run it every time. A relative path is saved as an absolute path.
- The registered indexes are saved in `config.json` under `local_artifacts` and belong to this machine: `apply -f` keeps the current ones and ignores the key in the file. Older versions of multi-claude ignore the key but drop it the next time they write the configuration; register the index again after a downgrade.
- An index that cannot be read prints a warning and the rest is still listed. `artifacts NAME` lists no local pages, since they belong to no account. In `--json`, local pages are in a separate `local` list with `local_total`; `artifacts` and `total` still count published artifacts only, but `--limit` counts local pages too, so with a limit `artifacts` may hold fewer items.

### Handing a session over to another account

Each account keeps its own sessions, so `claude --resume` in one account cannot see the sessions of another. `handoff` copies one session (its `.jsonl` file and the folder next to it with subagent transcripts and saved tool output) into the same project folder of another account:

```sh
# inside a Claude session of account work:
! multi-claude handoff home
# [multi-claude] continue with: cd '/path/to/project' && claude-home --resume 0f3c…
```

- Inside a Claude session (run with `!`), it copies the current session of the current account. In an ordinary terminal, name the account with `--from`; it then copies the latest session of the current directory. `--session ID` picks another session.
- Nothing is moved or deleted, and the source account is only read. A line that is still being written is left out. Later messages in the source account are not synchronised.
- If the target already has the same session with different content, `handoff` stops with exit code 3. `--force` renames the existing copy to `*.multi-claude-bak.*` and copies again; close that session in the target account first.
- `/rewind` snapshots (`file-history`) and project memory are not copied.
- Each copy is recorded in `~/.config/multi-claude/handoffs.jsonl` so that `artifacts` can tell which account published what. If the record cannot be written, `handoff` still succeeds and prints a warning.

### Renaming accounts and managing MCP servers

```sh
multi-claude rename work client-a          # claude-work becomes claude-client-a; ~/.cc/work stays
multi-claude mcp client-a add --scope user github -- npx -y @modelcontextprotocol/server-github
multi-claude mcp client-a list
```

`rename` keeps the account's directory, so the login is not affected; routes follow the new name. Update your own aliases and scripts that call the old launcher name. Downgrading to a version without `rename` while a renamed account exists is unsafe to write with: the older version reports a conflict instead of changing the launcher.

`mcp` runs `claude mcp ...` with the account's configuration directory, proxy and extra environment variables, but without its fixed arguments (options such as `--allowedTools` would otherwise swallow the `mcp` subcommand). Claude Code itself writes the server configuration. Use `--scope user` for a server that should be available in every project of that account.

### Running other commands as an account

```sh
multi-claude run work -- claude --version    # any command, with exactly the environment of claude-work
multi-claude run work                        # same as claude-work
multi-claude run -- env                      # without NAME: the account claude-auto would use here
cd "$(multi-claude path work)"               # the account's directory
multi-claude add client-b --config-from work # start client-b with a copy of work's settings.json
```

`run` sets the same `CLAUDE_CONFIG_DIR`, proxy and extra variables as the launcher; everything after the first `--` is run unchanged and its exit code is returned. Without a command it runs `claude` with the account's fixed arguments. Without NAME it follows the routes of `claude-auto` and prints the chosen account on stderr; with no route and no default it asks for NAME. `path` exits with 1 if the directory is missing.

`--config-from` copies `settings.json` once; afterwards the two files are independent. A different existing `settings.json` in the new account, or a `settings.json` that the account shares, is a conflict and nothing is changed. Use [shared resources](#shared-resources) for settings that should stay the same in every account.

### Opening VS Code for an account (experimental)

```sh
multi-claude code work ~/projects/app             # a separate VS Code window for work
multi-claude code personal . -- --disable-gpu     # arguments after -- go to VS Code
```

The Claude Code extension uses the `CLAUDE_CONFIG_DIR` of the environment VS Code was started with, so a VS Code opened from the Dock always uses `~/.claude`. `code` starts VS Code with the account's environment (the same as `run`) and a separate user data directory, `<root>/.apps/<account directory>/vscode`. A separate user data directory is required: otherwise VS Code hands the request to the instance that is already running, with its own environment. Each account's instance starts with default VS Code settings; extensions are shared because they live in `~/.vscode/extensions`.

Notes:

- If an instance for the account is already running, the request goes to it; changes to the proxy or environment variables apply after that instance quits.
- Setting `CLAUDE_CONFIG_DIR` in the extension's `claudeCode.environmentVariables` inside that instance overrides the account.
- On macOS the `code` command passes the whole environment to `open --env`, so the values are briefly visible in the process list.
- Verified with VS Code 1.139.1 and Claude Code extension 2.1.286 on macOS; `code` prints a warning because it relies on undocumented behaviour. It needs the `code` command on `PATH` (in VS Code: "Shell Command: Install 'code' command in PATH").

### Language of messages

Messages, help and errors are in English by default. `multi-claude lang zh` switches them to Chinese for every later command on this machine; `multi-claude lang en` switches back, and `multi-claude lang` shows the current language and what set it. `MULTI_CLAUDE_LANG=en` or `zh` overrides the setting for one command or shell. The system language is not used.

Some text stays in English: column headers, status values, `--json` keys (the `message` of `doctor --json` follows the language; scripts that read `id` and `level` are not affected), anything written into files (launchers, shell profiles, `config.json`), the error printed by a launcher when `multi-claude` itself cannot run, and the `network check failed` phrase of the pre-launch network check, so scripts that look for it keep working.

```sh
multi-claude lang zh               # Chinese from now on
MULTI_CLAUDE_LANG=en multi-claude doctor   # English for one command
multi-claude lang                  # show the language and where it comes from
```

### Diagnostics and completion

`multi-claude doctor` checks, without changing anything: the configuration and any unfinished migration, whether `claude` and the launcher directory are on `PATH`, whether each launcher is up to date and not hidden by another file of the same name, whether each account directory exists and is private (`0700`), the default account's link, broken shared links, whether a login exists, and variables such as `ANTHROPIC_API_KEY` that override the accounts' logins. Every problem comes with the command that fixes it. It exits with 1 when there is an error; `--json` prints the results for scripts.

`multi-claude doctor --network` also checks that each account can reach `api.anthropic.com` and `platform.claude.com` through the proxy it starts with (including the `env` of its `settings.json`). It connects step by step and says where it stopped: the proxy is not running, the proxy cannot get through, a name does not resolve, the secure connection was cut, the certificate could not be verified, a timeout, or `NO_PROXY` sends the account around its proxy. SOCKS and malformed proxy URLs, which Claude Code cannot use, are reported without connecting; https proxies are not checked. It sends one `HEAD /` per address and proxy (a second one if the first fails), with no login or token; addresses covered by `NO_PROXY` are checked directly.

```sh
multi-claude completion --install          # the shell in $SHELL; PowerShell on Windows
multi-claude completion --install bash     # or name it: bash, zsh, fish, powershell
multi-claude completion --uninstall
```

Completion covers subcommands, options, account names and the values of options and arguments (for example the `netcheck` levels, `on`/`off` after `--clash`, and the shared item names after `--shared-exclude`).

`--install` adds a block between `# >>> multi-claude completion >>>` and `# <<< multi-claude completion <<<` to `~/.zshrc` (`$ZDOTDIR/.zshrc`), `~/.bashrc` (`~/.bash_profile` on macOS) or each PowerShell profile, and for fish writes `~/.config/fish/completions/multi-claude.fish`. The block generates the completion each time a shell starts (about 0.08 seconds; fish does it the first time you complete `multi-claude`), so it stays current after any upgrade. A changed file is backed up next to it first (`.multi-claude-bak.<time>`); a symlinked profile keeps its link. `install.sh` runs it for you; after `--uninstall` it no longer does, until you run `--install` again. If the bin directory is not on `PATH` yet, add it before running `--install` by hand, or put the `PATH` line above the block.

Completion scripts saved by earlier versions (`multi-claude completion zsh > ...`, a script pasted into a profile) can be deleted; in zsh and bash the block takes precedence over them, in PowerShell delete a pasted script before running `--install`. `multi-claude completion bash|zsh|fish|powershell` still prints the script.

## Migrating `~/.claude`

The default account is made of three parts that Claude Code finds only when `CLAUDE_CONFIG_DIR` is **not** set: the directory `~/.claude`, the file `~/.claude.json`, and (on macOS) the keychain item `Claude Code-credentials`. On macOS, the keychain item of every other account is tied to the exact path string in `CLAUDE_CONFIG_DIR`, so the default account cannot simply be pointed at a new path.

`multi-claude migrate-default main` therefore (without a name it uses the email address of the login in `~/.claude.json`):

1. moves `~/.claude` to `~/.cc/main` (rename on the same file system; otherwise copy, verify every file by SHA-256, and park the original as `~/.claude.multi-claude-bak.<timestamp>`);
2. leaves the link `~/.claude -> ~/.cc/main`;
3. registers `main` with the *default identity*: its launcher does **not** set `CLAUDE_CONFIG_DIR`, so `claude-main` and plain `claude` use the same directory, the same `~/.claude.json` and the same login as before.

`~/.claude.json` stays where it is, so the default account's data lives in two places; `list` shows where. Use only `claude` or `claude-main` for this account: `CLAUDE_CONFIG_DIR=~/.cc/main claude` would look for a different login and a different `.claude.json`, and behave like a new account.

**Before you migrate, close every Claude Code session of every account.** All accounts write to `~/.claude` (IDE locks, bridge and state files), whatever their `CLAUDE_CONFIG_DIR`. Run the command from a plain terminal, not from a Claude Code session. multi-claude refuses to start (exit code 4) when it finds:

- a process with files, its working directory or its executable inside `~/.claude`;
- a Claude Code process running under your home directory, including background sessions (the error lists a `claude daemon stop --any` command for each configuration directory);
- a process whose `CLAUDE_CONFIG_DIR` points to `~/.claude`;
- a live IDE extension lock in `~/.claude/ide/`;
- the installed background service: on macOS `~/Library/LaunchAgents/com.anthropic.claude-daemon.plist`, on Linux `${XDG_CONFIG_HOME:-~/.config}/systemd/user/com.anthropic.claude-daemon.service` (run `claude daemon uninstall` first and install it again afterwards);
- `CLAUDE_CODE_CHILD_SESSION` in its own environment, which means it runs inside a Claude Code session. If you are sure it does not (the variable can leak through screen, tmux or programs started by Claude Code), use `env -u CLAUDE_CODE_CHILD_SESSION multi-claude ...`.

Quit the Claude desktop app as well. On macOS, Apple's own programs (for example the system shells) hide their environment from other processes, so a shell that exports `CLAUDE_CONFIG_DIR` cannot be detected; the migration prints how many processes could not be checked. `--skip-process-check` skips all these checks at your own risk. It does not skip one precheck: if `CLAUDE_CONFIG_DIR` in the shell running multi-claude points to `~/.claude`, run `unset CLAUDE_CONFIG_DIR` first.

Progress is recorded in `~/.config/multi-claude/migrate-journal.json`. If the migration is interrupted, run the same command again and it continues from the actual state on disk. While a migration is unfinished, other write commands refuse to run.

Sockets and FIFOs are not copied in copy mode. On macOS, copy mode does not preserve extended attributes.

### Undoing a migration by hand

`multi-claude restore main` undoes the migration: it removes the link, moves `~/.cc/main` back to `~/.claude` and unregisters the account (its launcher is deleted; shared links inside the directory stay). It checks for running Claude Code sessions like `migrate-default` (`--skip-process-check` skips that) and can be run again if it is interrupted. It refuses, without changing anything, when a route still uses the account, when `~/.claude` points elsewhere, or when the two directories are on different file systems. By hand, the same steps are:

```sh
rm ~/.claude                     # remove the link (only the link)
mv ~/.cc/main ~/.claude          # move the data back
multi-claude remove main         # unregister the account
```

Nothing else needs to change: the login and `~/.claude.json` were never touched. With `--keep-backup` in copy mode, the original directory stays at `~/.claude.multi-claude-bak.<timestamp>`.

If a migration stops with an error and you want to abandon it: the error message says where the complete data is; move it back to `~/.claude` and delete `~/.config/multi-claude/migrate-journal.json`.

## FAQ

### How do I upgrade multi-claude?

With pipx, run `pipx upgrade multi-claude-cli`; with Homebrew, `brew upgrade multi-claude`. Tab completion set up with `multi-claude completion --install` follows the upgrade by itself. Otherwise run the installer again: `curl -fsSL https://raw.githubusercontent.com/jakoes-wu/multi-claude/main/install.sh | sh`, or `./install.sh` from an updated clone. It replaces only the tool; your configuration, accounts and launchers stay. When a release changes what launchers contain, `multi-claude doctor` reports them as stale and `multi-claude apply` rewrites them.

### Which account does plain `claude` use?

The one in `~/.claude`, as before: multi-claude does not change it. After [migrating `~/.claude`](#migrating-claude) it is the migrated account. `claude-auto` picks an account by directory instead; see [Choosing an account by directory](#choosing-an-account-by-directory).

There is no command that switches which account plain `claude` uses. Besides `~/.claude`, plain `claude` reads the login in the keychain (macOS) and `~/.claude.json`, and neither would follow such a switch, so two accounts would get mixed up. Use the launchers (`claude-work`), or `multi-claude route --default work` and start `claude-auto`.

### Which account or directory was that session in?

`multi-claude sessions --grep TEXT` searches the titles, directories and ids of the sessions of all accounts; add `--cmd` to print the command that resumes each match. See [Finding a session](#finding-a-session).

### How do I continue a conversation with another account?

Inside the Claude session, run `! multi-claude handoff OTHER`, then run the command it prints in a new terminal. See [Handing a session over to another account](#handing-a-session-over-to-another-account).

### Why does `usage` show old numbers?

By default the numbers come from the cache that Claude Code writes in `.claude.json`, which can be hours old. `multi-claude statusline install FILE` records fresh numbers from your status line in every new session; see [Usage](#usage).

### How do I share skills and `CLAUDE.md` between accounts?

`multi-claude set NAME --shared` links them from `~/.claude-shared`, or from the shared directory you have set. See [Shared resources](#shared-resources).

### Does multi-claude read or copy my login?

It never copies, exports, uploads or backs up a login. One command touches one: `list` takes each account's access token to ask Anthropic for the account's plan, and renews the token when it has expired, saving the new one where the old one was (see [Plan and billing](#plan-and-billing)). Tokens stay in memory and are sent only to Anthropic. `list --no-refresh` never writes and `list --offline` does not read. All other commands only check whether a login exists. `migrate-default` and `restore` move a whole account directory; on Linux the credentials file is inside it and moves with it (in copy mode it is copied as part of the directory, verified, and the original directory is then removed unless you pass `--keep-backup`), still without being opened. On macOS a login is tied to the account directory's path, which is why `rename` keeps the directory.

## Reference

### Commands

Every command's `--help` ends with examples you can copy, covering its options, e.g. `multi-claude route --help`.

| Command | What it does |
| ---- | ---- |
| `multi-claude init [--root DIR] [--bin-dir DIR] [--shared-dir DIR] [--shared-items A,B]` | Create or change global settings. |
| `multi-claude migrate-default [NAME] [--copy] [--keep-backup] [--proxy P] [--skip-process-check]` | Turn `~/.claude` into an account. Without NAME, the email address of its login is used. |
| `multi-claude restore NAME [--skip-process-check] [--dry-run]` | Undo `migrate-default`: move the account back to `~/.claude` and unregister it. The login is kept. |
| `multi-claude export NAME FILE` | Write the account's settings, `CLAUDE.md`, agents, commands, skills, output styles and MCP servers to FILE. No logins or sessions. |
| `multi-claude import FILE NAME [--force] [--dry-run]` | Import such a file into an existing account; conflicts are refused unless `--force` (which backs up first). |
| `multi-claude add NAME [--proxy P] [--shared [DIR] \| --no-shared] [--adopt] [--shared-exclude ITEM] [--shared-include ITEM] [--renews DATE\|off] [--config-from OTHER]` | Add an account, adopt an existing directory, or change its options. `--config-from` copies `settings.json` from OTHER once. `--renews` records the renewal date (see [Renewal date](#renewal-date)). `--shared DIR` also makes DIR the shared directory for every account (default `~/.claude-shared`). `--shared-exclude` keeps one shared item out of this account; `--shared-include` undoes it. |
| `multi-claude set NAME [--proxy P] [--shared [DIR] \| --no-shared] [--shared-exclude ITEM] [--shared-include ITEM] [--renews DATE\|off]` | Change an existing account; same options as `add` without `--adopt`. Returns 1 for an account that is not registered. |
| `multi-claude proxy NAME PORT\|URL\|off\|inherit` | Set an account's proxy. |
| `multi-claude netcheck NAME [off\|basic\|strict] [--country CC] [--clash on\|off] [--clash-tun on\|off] [--clash-global on\|off]` | Set the [pre-launch network check](#pre-launch-network-check) of an account; with only NAME, show it and run the checks now. |
| `multi-claude clash-api [ADDRESS\|auto\|off] [--secret-stdin]` | Show or set the Clash / mihomo controller used by the Clash checks of `netcheck`; `auto` finds the running one. |
| `multi-claude env (NAME \| --defaults) [K=V ...] [--unset K ...]` | Set or remove extra environment variables. |
| `multi-claude args (NAME \| --defaults) -- [ARG ...]` | Replace the fixed arguments; `--` with nothing after it clears them. |
| `multi-claude remove NAME` | Unregister an account and delete its launcher. **The directory and the login are kept.** |
| `multi-claude apply [-f FILE]` | Converge everything to the configuration (or to `FILE`). |
| `multi-claude list [--verbose \| --json \| --names] [--no-refresh] [--offline]` | Show accounts, launchers, login state and the plan and billing channel looked up from Anthropic. `--json` adds usage and is meant for scripts; `--names` prints only the names; `--no-refresh` does not renew expired access tokens (never writes to a login); `--offline` skips the plan lookup (no token read, no network). A `RENEWS` column (and a `renews` key in `--json`) shows the renewal dates you recorded; with the plan lookup, `LOGIN ENDS` (`login_ends` in `--json`) shows when each login ends. |
| `multi-claude usage [NAME] [--json]` | Show the last known 5-hour and 7-day usage of each account. |
| `multi-claude usage --history [NAME] [--days N] [--by day\|model] [--json]` | Token usage per day or model, counted from the session files on this machine (default: 7 days). |
| `multi-claude doctor [--json] [--verbose] [--network]` | Check the configuration, launchers, account directories, shared links, logins and environment; `--network` also checks each account's connection to Anthropic. |
| `multi-claude route DIR NAME`, `route DIR --remove`, `route --default NAME`, `route --no-default` | Choose an account by directory for `claude-auto`. |
| `multi-claude which [DIR]` | Show which account `claude-auto` would use in `DIR` (default: the current directory). |
| `multi-claude rename OLD NEW` | Rename an account and its launcher. The directory and the login stay. |
| `multi-claude login NAME [ARG ...]` | Sign in to that account (runs `claude auth login ARG ...` as it; an e-mail-like name is pre-filled with `--email`). |
| `multi-claude mcp NAME [ARG ...]` | Run `claude mcp ARG ...` as that account. |
| `multi-claude run [NAME] [-- COMMAND ...]` | Run a command (default: `claude` with the fixed arguments) with the environment of the account's launcher. Without NAME, the account `claude-auto` would use. |
| `multi-claude path NAME` | Print the account's directory. |
| `multi-claude code NAME [PATH] [-- ARGS ...]` | Open a separate VS Code instance with the account's environment (experimental). |
| `multi-claude handoff TARGET [--from NAME] [--session ID] [--force]` | Copy a session to another account and print the command that resumes it there. |
| `multi-claude sessions [NAME] [--grep TEXT] [--limit N] [--cmd] [--json]` | List the sessions of every account and directory, newest first; `--cmd` adds the command that resumes each. Also `conversations`. |
| `multi-claude artifacts [NAME] [--grep TEXT] [--limit N] [--path] [--cmd] [--no-local] [--json]` | List the artifacts published from the sessions of every account, newest first, with the account that owns each; `--path` adds the local source file, `--cmd` the command that resumes the session. Pages of the registered local indexes are listed too, unless `--no-local`. |
| `multi-claude artifacts --add-index FILE \| --remove-index FILE \| --indexes` | Register, unregister or show the local indexes whose pages `artifacts` lists. |
| `multi-claude statusline install\|uninstall FILE` | Wrap the statusLine command in a settings file so that `usage` gets fresh numbers, or restore it. |
| `multi-claude lang [en\|zh]` | Show or set the language of messages (see [Language of messages](#language-of-messages)). |
| `multi-claude completion --install\|--uninstall [SHELL]` | Add tab completion to your shell profile (kept current after upgrades), or remove it. |
| `multi-claude completion bash\|zsh\|fish\|powershell` | Print a shell completion script. |

Every write command accepts `--dry-run`, and prints only what changes; add `--verbose` to also list items that are already up to date. Run `multi-claude` without arguments for a short guide or your account list. `env`, `args`, `proxy` and `usage NAME` return 1 for an account that is not registered.

### Default locations

| Item | Default |
| ---- | ---- |
| Account directories | `~/.cc/<name>` |
| Launchers | `~/.local/bin/claude-<name>` |
| Configuration | `~/.config/multi-claude/config.json` (honours `XDG_CONFIG_HOME`); on Windows `%APPDATA%\multi-claude\config.json` |

Account names may contain letters, digits and `._@+-`, must start with a letter or digit, and are case-insensitive (`Work` and `work` are the same account). An email address works as a name. Entries starting with `.` in the root directory are never treated as accounts.

### Declarative setup with `apply`

See [`examples/config.example.json`](https://github.com/jakoes-wu/multi-claude/blob/main/examples/config.example.json):

```json
{
  "version": 1,
  "root": "~/.cc",
  "bin_dir": "~/.local/bin",
  "shared": {"dir": "~/.claude-shared", "items": ["agents", "commands", "skills", "CLAUDE.md"]},
  "defaults": {"env": {}, "args": []},
  "accounts": {
    "main": {"identity": "default", "proxy": "inherit"},
    "work": {"proxy": "http://127.0.0.1:7901", "shared": true}
  }
}
```

```sh
multi-claude apply -f accounts.json
# or, on a new machine, in one step:
./install.sh --config accounts.json
```

`apply -f` replaces the configuration with the file. Accounts missing from the file are unregistered (their directories are kept). If anything conflicts, nothing is written at all.

`identity` is internal state and only `migrate-default` changes it. For a registered account, `identity` in the file is ignored. An account that is not registered yet but has `"identity": "default"` is skipped with a message: run `multi-claude migrate-default <name>` on that machine, then set its proxy, environment variables, arguments and sharing again. Routes that use the skipped account (including the default route) are skipped as well, each with a message; set them again with `multi-claude route`.

### Logins and account paths

On macOS, the login of an account created with `add` is stored in the keychain under a name derived from the account path (`list --verbose` shows it). Therefore multi-claude never changes the path of a registered account:

- changing the root directory while accounts exist is a conflict;
- `rename OLD NEW` changes only the account name and the launcher name; the directory stays, so the login stays (`list --verbose` shows the directory). Renaming that only changes the letter case is not supported, and an account name cannot be the directory of another account;
- if an existing launcher would get a different account path (for example because `HOME` changed while the configuration and launcher directories are absolute paths), that is a conflict;
- on a case-insensitive file system, adding `work` when the directory on disk is `Work` is a conflict; register it as `Work`.

When you register an existing directory with `add`, multi-claude checks (read-only) whether a login exists for exactly that path and warns if not. If you logged in earlier with a different spelling of the path (for example through a link), keep using that spelling.

#### Moving an account directory by hand

If you move an account directory yourself, its launcher reports that the directory does not exist. On macOS you then need to log in again with `/login` at the new path. The old keychain item can be removed with `security delete-generic-password -s 'Claude Code-credentials-<old suffix>'` (take the name from `list --verbose` before moving). On Linux the login is the `.credentials.json` file inside the directory and moves with it.

### Exit codes

| Code | Meaning |
| ---- | ---- |
| 0 | Success, or already in the desired state |
| 1 | Runtime error (I/O, invalid configuration file, failed verification, lock held by another command, account not registered) |
| 2 | Invalid command-line arguments |
| 3 | Conflict with files multi-claude does not own, or a change that would break a login; nothing was changed |
| 4 | The directory to migrate or restore is in use |
| 5 | The pre-launch network check failed; nothing was started (`claude-<name>`, `claude-auto`, `run`, `login`, `code`, `netcheck NAME`) |

## Uninstalling

```sh
./install.sh --uninstall
```

This removes the tool only. Your configuration, account directories (including the VS Code data in `<root>/.apps` created by `code`), logins and `claude-<name>` launchers stay; the launchers keep working because they do not depend on multi-claude. Run `multi-claude statusline uninstall FILE` first if you wrapped a status line.

## Contributing

See [CONTRIBUTING.md](https://github.com/jakoes-wu/multi-claude/blob/main/CONTRIBUTING.md). Run the tests with:

```sh
python3 -m unittest discover -s tests -t tests
```

## License

[MIT](https://github.com/jakoes-wu/multi-claude/blob/main/LICENSE)
