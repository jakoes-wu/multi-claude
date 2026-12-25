# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.25.0] - 2026-12-24

### Added

- `sessions` shows a `NOTE` column when one account has several files of the
  same session (`newest copy` / `old copy` with the file size) and, with
  `--cmd`, when a session was started in another directory. `--json` adds
  `start_directory`, `copy` and `size`; `--grep` also matches the directory
  the session was started in.

### Fixed

- `sessions --cmd` and `artifacts --cmd` (and `directory` of `sessions --json`
  and `resume` of both) use the directory the session file belongs to. A
  session continued in another directory got a command for the directory it
  was started in, which opened the old copy left there.

## [0.24.0] - 2026-12-19

### Added

- Messages, help and errors can be shown in Chinese: `multi-claude lang zh` (or
  `MULTI_CLAUDE_LANG=zh` for one command); English stays the default and the
  system language is not used. Column headers, status values, `--json` keys,
  file contents and the `network check failed` phrase stay in English. Help
  text and the network check failure message are aligned by display width.

## [0.23.0] - 2026-12-18

### Changed

- When the pre-launch network check refuses a launch, the message is easier to read: the first line says that
  Claude Code was not started; the failed check has a plain name (for example "exit country through the proxy"
  instead of `proxy-country`) and a short reason that keeps only the exception class name; a "likely" and a "fix"
  line follow for each kind of network or Clash failure (connection cut off, timeout, wrong country, certificate,
  DNS, proxy port, Clash controller, TUN off, wrong mode; a proxy setting error already says what to change); a
  "check all" line points to `multi-claude netcheck NAME`. The request made without a proxy is no longer called
  "direct" (with Clash TUN on it usually goes through TUN), a retry that failed the same way is written once, the passed
  Clash check says the node itself is not tested, and "skip once" is marked "not recommended". `multi-claude
  netcheck NAME` uses the same names and prints the likely cause and fix under each failed check. The pass/refuse
  decision, the order of checks, the retry rule and exit code 5 are unchanged.

## [0.22.1] - 2026-12-13

### Changed

- The `strict` pre-launch network check now tries the `/cdn-cgi/trace` request once more when the connection is
  cut off midway (TLS handshake ended by the other side, connection reset, or the proxy answering `CONNECT` with
  502/503/504). A shared relay hop dropping about 3% of new connections used to refuse a launch now and then; a
  second attempt makes that rare. Timeouts, a wrong country, certificate errors, and other replies still fail at
  once. `multi-claude netcheck NAME` shows `passed on retry after: ...` when the second attempt was needed.

## [0.22.0] - 2026-12-11

### Added

- `multi-claude list` shows when each account's login ends, in a `LOGIN ENDS` column and as `login_ends` in
  `--json`. The date comes from the login that `list` already reads for the plan lookup (the same value as
  `loginExpiresAt` in `claude auth status --json`), so nothing extra is sent. Within ten days of the end, or
  once it has passed, `list` reminds you on stderr to run `multi-claude login NAME`. The column is left out with
  `--offline` and when no account has a date.

## [0.21.0] - 2026-12-07

### Changed

- `multi-claude artifacts` keeps a scan cache at `~/.config/multi-claude/artifacts-cache.json` (mode 0600) and,
  from the second run on, reads only what was added to each session file since the last run. On a machine with
  about 5 GB of session files a run went from about 12 seconds to about 0.4 seconds. A file that was replaced,
  shortened, or rewritten at its start or just before the point last read is read in full again. Deleting the
  cache file makes the next run read everything again.

## [0.20.0] - 2026-12-07

### Added

- `multi-claude artifacts` also lists the pages of local JSON indexes, for pages kept as local files instead of
  being published. Register an index with `artifacts --add-index FILE`, remove it with `--remove-index FILE`,
  and see the registered ones with `--indexes`; `--no-local` leaves the pages out once. Registering the same
  file again only reports its page count. Local pages show `local` as the account and are sorted with the
  published artifacts; `--json` lists them in a separate `local` list with `local_total`.

### Changed

- The configuration gains a `local_artifacts` key once an index is registered. Versions before this one ignore
  it, but drop it the next time they write the configuration; register the index again after a downgrade.

## [0.19.0] - 2026-11-05

### Added

- `multi-claude completion --install [SHELL]` and `--uninstall [SHELL]` add or remove a marked block in
  `~/.zshrc`, `~/.bashrc` (`~/.bash_profile` on macOS) or each PowerShell profile, and for fish the file
  `~/.config/fish/completions/multi-claude.fish`. The block generates the completion when a shell starts, so it
  stays current after upgrades with any installer. Changed files are backed up first; symlinks, permissions,
  BOMs and CRLF line endings are kept, and files that are not UTF-8 are left unchanged.

### Changed

- `install.sh` now sets up tab completion by default (`completion --install --auto`) and removes it on
  `--uninstall`. Opt out with `--no-completion` or `MULTI_CLAUDE_NO_COMPLETION=1`; after
  `multi-claude completion --uninstall` the installer leaves completion off. For zsh users without a
  completion system, the block runs `compinit -i`.

## [0.18.0] - 2026-11-05

### Added

- Shell completion now completes option and argument values in bash, zsh, fish and PowerShell: `on`/`off`
  after `netcheck --clash`, `--clash-tun` and `--clash-global`, `day`/`model` after `usage --by`, and the
  configured shared item names after `--shared-exclude` and `--shared-include`. Values declared as argparse
  `choices` are read when the script is generated, so new commands get them without changes to the
  completion code. Completion scripts are saved copies: run the install command again after upgrading.

## [0.17.0] - 2026-11-05

### Added

- Pre-launch network check, per account and off by default: `multi-claude netcheck NAME basic` requires
  the proxy Claude Code will use (the launcher's proxy, overridden by the `env` of the account's
  `settings.json`) to accept connections; `strict [--country CC]` also requires
  `https://api.anthropic.com/cdn-cgi/trace` to report that country (default `US`), directly and through
  the proxy. `--clash-tun on` requires Clash / mihomo TUN on and a mode other than direct,
  `--clash-global on` requires global mode, `--clash on` sets both. When a check fails,
  `claude-<name>`, `claude-auto`, `run`, `login` and `code` exit with the new code 5 without starting
  anything; `MULTI_CLAUDE_SKIP_NETCHECK=1` skips it once. `netcheck NAME` shows the setting and runs the
  checks now.
- `multi-claude clash-api ADDRESS|auto|off [--secret-stdin]` sets the Clash / mihomo controller used by
  the Clash checks; `auto` finds the running one from process arguments and configuration files.
- Older versions do not know these settings: they launch without the check, and their next write drops
  `net_check` and `clash_api` from the configuration. Do not mix versions on one machine while a check
  is on.

## [0.16.0] - 2026-11-03

### Added

- `multi-claude doctor --network` checks, for every account, that `api.anthropic.com` and
  `platform.claude.com` can be reached through the proxy the account starts with, and says where a
  failed connection stopped (proxy not running, proxy cannot get through, DNS, TLS, certificate,
  timeout, or `NO_PROXY` bypassing the proxy). It sends one `HEAD /` without credentials per address
  and proxy (retried once on failure), and only when `--network` is given.

### Changed

- README: the Windows section shows how to install pipx first.

## [0.15.0] - 2026-11-03

### Added

- Native Windows support (install with `pipx install multi-claude-cli`). Launchers are `claude-<name>.cmd`
  and `claude-auto.cmd`; shared directories use junctions; `migrate-default` and `restore` work and refuse
  while any Claude process is running; `completion powershell` is new. See the README's Windows section for
  the differences. CI runs `tests/test_windows.py` on Windows; the rest of the suite runs on macOS and Linux.
  Tested on a Windows 11 machine (Windows PowerShell 5.1, npm-installed Claude Code). Known: exiting Claude
  from a launcher briefly flashes cmd's "Terminate batch job (Y/N)?", which closes by itself. Not tested on a
  real machine: Claude Code logins kept in Windows Credential Manager, the Claude desktop app, and file
  symbolic links without administrator rights or Developer Mode.

### Changed

- `env` and `apply` reject `USERPROFILE`, `HOMEDRIVE`, `HOMEPATH`, `APPDATA` and `LOCALAPPDATA` as account
  variables on every platform, as they already did `HOME`: on Windows they decide where Claude Code keeps its
  data. A configuration that sets one of them now fails with the key named.
- `completion` lists `powershell` among the shells in the bash, zsh and fish scripts.

- README: links in `README.md` are full URLs so they work on the PyPI project page (CI now checks
  this), and a platform badge (macOS | Linux) was added.

## [0.14.0] - 2026-10-17

### Added

- Every command's `--help` now ends with examples that cover its options and
  values (before, only `add`, `set` and `list` had them). A test parses every
  example the way `multi-claude` does and runs most of them in a sandbox.

## [0.13.0] - 2026-10-17

### Added

- `add` and `set` take `--renews YYYY-MM-DD` (or `--renews off`) to record
  the renewal date shown on the store's subscription page; Anthropic's
  interface does not provide it. Once any account has a date, `list` shows a
  `RENEWS` column with the days left, `list --json` gives each account a
  `renews` object (or `null`), and a date that has passed is reported on
  stderr. Installing an older version and then changing any setting drops
  the dates, because older versions do not know the `renews` key.
- `set --help`, `add --help` and `list --help` end with examples covering
  every option.

## [0.12.1] - 2026-10-16

### Fixed

- Renewing a token in `list` could delete a lock that another process had
  just taken over, on file systems such as ext4 that reuse the directory's
  inode: the lock directory's modification time is now set from a fine
  clock when the lock is taken and kept alive, so a re-created directory no
  longer looks like ours.

## [0.12.0] - 2026-10-15

### Added

- `artifacts` lists the artifacts published from the Claude sessions of every
  account, newest first, with the owning account and the session that
  published each (`--grep`, `--limit`, `--json`). `--path` adds the local
  file each one was published from, marked `(missing)` when it is gone;
  `--cmd` adds the command that resumes the session.
- `handoff` records each copy in `~/.config/multi-claude/handoffs.jsonl` so
  that `artifacts` can give publishes made before the copy back to the
  source account. Sessions copied before this version show the owner as
  unknown.

## [0.11.1] - 2026-10-13

### Changed

- `sessions --cmd` no longer shows the `SESSION ID` column: the resume
  command already ends with the session id. Without `--cmd` the column stays.

## [0.11.0] - 2026-10-13

### Changed

- `sessions` prints one line per session with the columns `TITLE`, `ACCOUNT`,
  `CREATED`, `UPDATED`, `SESSION ID`, aligned by display width so that CJK
  titles keep the columns straight. The resume command is no longer printed
  by default: `sessions --cmd` adds it, as a `CMD` column when the table fits
  the terminal and as a line below each session otherwise, with the home
  directory written as `~`. `--json` is unchanged.

## [0.10.0] - 2026-10-11

### Added

- `sessions [NAME] [--grep TEXT] [--limit N] [--json]` (also `conversations`)
  lists the Claude sessions of every account and every project directory,
  newest first: account, last update, creation time, session id and title,
  each followed by the command that resumes it. A `~/.claude` that is not an
  account yet is listed as `default`. Read-only; it prints session titles
  (or the beginning of the first prompt) to the terminal and saves or sends
  nothing.

## [0.9.1] - 2026-10-11

### Added

- `list` renews an expired access token before looking up the plan, the way
  Claude Code does (same lock, same token endpoint, the new tokens saved in
  place), so accounts that have not been started for a few hours show their
  plan too. `list --no-refresh` keeps the previous read-only behaviour, and
  `list --json` reports the outcome in `plan.refresh`.

### Changed

- The `PLAN` cell of an account whose access token has run out reads
  `token expired` instead of `expired`, and the hint says that the
  subscription is not affected. `plan.status` in `list --json` is unchanged.

### Security

- `list` may now write to a login: it saves the renewed tokens to the
  keychain item or `.credentials.json` they came from. Nothing else is
  changed in the login, and no other command writes to it.

## [0.9.0] - 2026-10-11

### Added

- `list` shows two new columns, `PLAN` (for example `pro`, `max (5x)`) and
  `BILLING` (the payment channel: `stripe`, `apple`, `google-play`, …). They
  are looked up live from Anthropic with each account's own access token,
  through that account's proxy; `list --json` carries them in a `plan` object.
  `list --offline` skips the lookup and prints the previous output.

### Security

- `list` now reads each account's access token and makes one request per
  account to `api.anthropic.com`. Until now multi-claude never read credentials and never
  connected to the network; every other command still does neither. Tokens are
  never written, refreshed, logged or sent anywhere else.

### Changed

- README: a Prerequisites section (no server needed; required and optional
  tools; one-line install commands for macOS and Debian / Ubuntu / WSL)
  replaces Requirements.

## [0.8.0] - 2026-10-03

### Added

- `export NAME FILE` writes an account's settings, `CLAUDE.md`, agents,
  commands, skills, output styles and MCP servers (only `mcpServers` from
  `.claude.json`) to a private `.tar.gz`; logins and sessions are never
  included. `import FILE NAME [--force] [--dry-run]` imports it into an
  existing account; conflicts are refused unless `--force`, which backs up
  first.
- README: how to share MCP servers, plugins and settings between all accounts
  with `--mcp-config`, `--settings` and `CLAUDE_CODE_PLUGIN_CACHE_DIR`.

## [0.7.0] - 2026-10-03

### Added

- `usage --history [NAME] [--days N] [--by day|model] [--json]`: token usage
  per day or model, counted from the session files on this machine (only the
  counters are read; each reply is counted once).
- `list` shows `LAST USED` for each account (`last_used` in `--json`).
- When `claude` is not on `PATH`, the errors of `login`, `mcp`, `run` and
  `doctor` show the official install command.

### Changed

- README: the privacy properties (never reads logins, no network, no shell
  edits, changes only what you ask) are listed first. The FAQ no longer says
  that credentials are never copied: `migrate-default` in copy mode copies
  the account directory, which on Linux contains the credentials file.
- README FAQ: why there is no command that switches the account of plain
  `claude`, and what to use instead.

## [0.6.0] - 2026-10-03

### Added

- `code NAME [PATH] [-- ARGS ...]` (experimental) opens a separate VS Code
  instance with the account's environment and its own user data directory
  (`<root>/.apps/<account directory>/vscode`), so the Claude Code extension
  uses that account.

## [0.5.0] - 2026-10-02

### Added

- `run [NAME] [-- COMMAND ...]` runs any command with the environment of an
  account's launcher (without a command: `claude` with the fixed arguments;
  without NAME: the account `claude-auto` would use).
- `path NAME` prints an account's directory.
- `restore NAME` undoes `migrate-default`: it moves the account back to
  `~/.claude` and unregisters it; the login is kept. It can be rerun after an
  interruption.
- `migrate-default` without a name uses the email address of the login in
  `~/.claude.json`.
- `add NAME --config-from OTHER` copies `settings.json` from another account
  once.

### Changed

- README: install from PyPI with `pipx install multi-claude-cli`, and a PyPI
  badge.
- README: install with Homebrew, `brew install jakoes-wu/tap/multi-claude`.

## [0.4.0] - 2026-10-02

### Added

- Every release publishes `multi-claude-<tag>.tar.gz` and `SHA256SUMS`
  (workflow `release.yml`, which also checks that `__version__` matches the
  tag). `install.sh` downloads that archive and verifies its SHA-256 before
  installing; releases without it, and branches, are installed with a note
  that they are unverified. New variables: `MULTI_CLAUDE_SHA256`,
  `MULTI_CLAUDE_REQUIRE_CHECKSUM=1`, `MULTI_CLAUDE_CODELOAD`.
- The package is published to PyPI as `multi-claude-cli` (workflow
  `pypi.yml`); the command is still `multi-claude`.
- The README opens with a short example and a demo animation, has a
  four-step quick start and an FAQ. `scripts/make-assets.py` regenerates the
  animation and the social preview image in a temporary HOME;
  `docs/assets/` is left out of release archives.

### Changed

- `MULTI_CLAUDE_REF=vX.Y.Z` fails when the release cannot be read, instead
  of falling back to an unverified download.

## [0.3.1] - 2026-10-02

### Changed

- `statusline install` and the README say that running sessions keep the
  old status line; usage is recorded from new sessions after their first
  reply.
- `add --shared NAME` (account name after the options) gets an error that
  says to put the name first, instead of "name is required".
- `docs/analysis/roadmap.md` records the v0.3.0 changes and explains that
  its v0.2/v0.3/v0.4 groups are not release numbers.

## [0.3.0] - 2026-10-02

### Added

- `set NAME ...`: change an existing account (proxy, sharing, shared-item
  opt-outs); unlike `add` it never creates one.
- `--shared` uses `~/.claude-shared` when no shared directory is set, and
  `--shared DIR` makes DIR the shared directory for every account. A note
  says when the shared directory has none of the shared items yet.
- `login NAME [ARG ...]`: sign in to an account by running `claude auth login`
  with its environment; an e-mail-like account name is passed as `--email`.
- Running `multi-claude` without arguments prints a short guide (no
  configuration yet) or the account list.
- A mistyped command gets a suggestion (`did you mean 'list'?`).
- After `add`, an account without a login gets a hint to run `login`.

### Changed

- Write commands print only the items that change, or `nothing to change`;
  `--verbose` lists everything as before, including shared items that are
  missing from the shared directory.
- A proxy value that is neither a port nor a URL gets an error that shows
  the accepted forms.
- README: the quick start begins with `add` and `login`; migrating
  `~/.claude` is described as optional. The rest is grouped into everyday
  tasks, migration and a reference section.
- `--help` lists the commands by purpose, with examples; each command's
  `--help` starts with what it does.
- `list` shows a short table (login, proxy, sharing, 5-hour and 7-day usage
  and any problem); `list --verbose` shows the previous full listing.
- When the launcher directory is not on `PATH`, `install.sh`, `add` and
  `doctor` print the exact line to add for zsh, bash or fish.

## [0.2.2] - 2026-10-01

### Changed

- Documentation only: `docs/analysis/roadmap.md` now records the upgrade
  plan and what each release delivered; design documents point to it.

## [0.2.1] - 2026-10-01

### Changed

- The statusline hook starts the original status-line command right after
  reading its input and records usage in a detached background process, so
  the status line no longer waits for the capture. The hook path loads only a
  small module before handing over. Measured overhead compared with running
  the status-line command directly: about 30 ms, down from about 120 ms.
- `install.sh` writes the interpreter behind a pyenv, asdf or mise shim into
  the launcher instead of the shim itself. Run the installer again to pick
  this up.

## [0.2.0] - 2026-10-01

### Added

- `usage`: the last known 5-hour and 7-day usage of each account, read from
  Claude Code's own cache in `.claude.json`, with the data's age. Never reads
  credentials or calls the network.
- `doctor`: read-only checks of the configuration, unfinished migrations,
  `PATH`, launchers, account directories, shared links, logins and
  login-overriding variables, with a fix for each problem; `--json` output.
- `completion bash|zsh|fish`.
- `list --json` (includes usage) and `list --names`.
- `route` and `which`: choose an account by directory. Routes generate
  `claude-auto`, which starts the account of the longest matching directory
  (physical paths), falls back to an optional default account and then to
  plain `claude`. `list`, `doctor` and completion cover routes.
- `rename OLD NEW`: rename an account and its launcher while keeping its
  directory (accounts gain an optional `dir` field), so the login stays;
  routes follow the new name.
- `mcp NAME [ARG ...]`: run `claude mcp` with the account's environment
  (configuration directory, proxy, extra variables) but without its fixed
  arguments.
- `statusline install|uninstall FILE`: wrap an existing `statusLine` command
  so that each redraw records the account's 5-hour and 7-day usage from the
  status-line data; the original command still produces the output. `usage`
  and `list --json` use whichever is newer, the cache or the status line, and
  report it in a new `source` field.
- `handoff TARGET [--from NAME] [--session ID] [--force]`: copy a session
  (its `.jsonl` and the folder next to it) to the same project of another
  account and print `cd … && claude-<target> --resume <id>`. Inside a
  Claude session it takes the current session; a different copy already in
  the target is refused (exit 3) unless `--force` backs it up first.
- `add NAME --shared-exclude ITEM` / `--shared-include ITEM`: keep a shared
  item out of one account (the link multi-claude made is removed) or undo
  it. Accounts gain an optional `shared_exclude`; `list` shows it.

### Changed

- Launchers unset `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`,
  `CLAUDE_CODE_OAUTH_TOKEN` and `CLAUDE_CODE_OAUTH_REFRESH_TOKEN`, so a
  credential exported in the shell no longer replaces every account's login.
  Run `multi-claude apply` after upgrading to regenerate existing launchers.
- `shared.items` and `init --shared-items` reject items that hold one
  account's own state: `.credentials.json`, `.claude.json`,
  `settings.local.json`, `projects`, `history.jsonl`, `file-history`,
  `sessions`, `session-env`, `shell-snapshots` and `todos`. Remove such an
  item from `config.json` if an older version accepted it.

## [0.1.0] - 2026-09-30

First release (macOS and Linux).

### Added

- `migrate-default`: turn the default `~/.claude` into a named account without
  losing its login. The account keeps the "default" identity: its launcher
  does not set `CLAUDE_CONFIG_DIR`, so Claude Code still uses `~/.claude` (now a
  link), `~/.claude.json` and the unsuffixed keychain item. The migration has a
  resumable journal, rename or copy-and-verify modes, and refuses to run while
  any Claude Code process, IDE lock or background service could write to
  `~/.claude`.
- `init`, `add`, `proxy`, `env`, `args`, `remove`, `apply`, `list` commands;
  every write command is idempotent and supports `--dry-run`.
- Per-account proxy settings (`inherit`, `off`, port or HTTP(S) URL). SOCKS
  proxies are rejected because Claude Code does not support them.
- Extra environment variables and fixed arguments for launchers, as global
  defaults and per account. Credential-like variables are rejected.
- Warnings when settings files override a launcher's proxy, and when a fixed
  argument would swallow the arguments passed to the launcher.
- `list` shows each account's identity and whether a login exists (read-only
  keychain or credentials-file check).
- Optional shared resources linked from one directory into selected accounts,
  including `--adopt` for links made by hand.
- `install.sh` with `--config`, `--prefix` and `--uninstall`.

### Fixed (before release)

- The busy check recognizes processes started by the npm-installed native
  program (`.../@anthropic-ai/claude-code/bin/claude.exe`) and the Linux
  systemd user service of the background supervisor.

[Unreleased]: https://github.com/jakoes-wu/multi-claude/compare/v0.25.0...HEAD
[0.25.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.24.0...v0.25.0
[0.24.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.23.0...v0.24.0
[0.23.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.22.1...v0.23.0
[0.22.1]: https://github.com/jakoes-wu/multi-claude/compare/v0.22.0...v0.22.1
[0.22.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.21.0...v0.22.0
[0.21.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.20.0...v0.21.0
[0.20.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.19.0...v0.20.0
[0.19.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.18.0...v0.19.0
[0.18.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.17.0...v0.18.0
[0.17.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.15.0...v0.16.0
[0.15.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.14.0...v0.15.0
[0.14.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.12.1...v0.13.0
[0.12.1]: https://github.com/jakoes-wu/multi-claude/compare/v0.12.0...v0.12.1
[0.12.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.11.1...v0.12.0
[0.11.1]: https://github.com/jakoes-wu/multi-claude/compare/v0.11.0...v0.11.1
[0.11.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.9.1...v0.10.0
[0.9.1]: https://github.com/jakoes-wu/multi-claude/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/jakoes-wu/multi-claude/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.2.2...v0.3.0
[0.2.2]: https://github.com/jakoes-wu/multi-claude/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/jakoes-wu/multi-claude/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/jakoes-wu/multi-claude/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/jakoes-wu/multi-claude/releases/tag/v0.1.0
