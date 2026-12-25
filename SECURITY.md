# Security Policy

## Supported versions

Only the latest release receives security fixes.

## Reporting a vulnerability

Please report vulnerabilities privately through
[GitHub Security Advisories](https://github.com/jakoes-wu/multi-claude/security/advisories/new)
instead of opening a public issue. Include the version, your platform and the
steps to reproduce. You should receive a reply within a week.

## Scope notes

- multi-claude never copies, exports or deletes Claude Code credentials
  (keychain items or `.credentials.json`).
- One command writes a credential: when an account's access token has
  expired, `multi-claude list` renews it. It takes the locks Claude Code
  uses (`<config dir>/.oauth_refresh.lock` and `<config dir>.lock`), posts
  the refresh token to `https://platform.claude.com/v1/oauth/token`, and
  saves the new tokens where the old ones were (`security -i` with the
  content on stdin on macOS, an atomic replace of `.credentials.json`
  elsewhere), leaving every other field untouched. It writes only if the
  stored refresh token is still the one it sent. `list --no-refresh` and
  `list --offline` never write.
- One command reads a credential: `multi-claude list` reads each account's
  OAuth access token (`security find-generic-password -a <user> -w -s
  <service>` on macOS, `.credentials.json` elsewhere) and sends it in one
  `GET https://api.anthropic.com/api/oauth/profile` request to look up the
  account's plan. Tokens are kept in memory only, are never logged or
  printed, go to no host other than these two, and travel through the
  account's configured proxy; a failing proxy is never bypassed. Expired
  access tokens are not sent. `list --offline` and `list --names` read no
  token and make no request.
- `multi-claude doctor --network` connects, only when that option is given,
  to `https://api.anthropic.com/` and `https://platform.claude.com/` through
  each account's proxy (from its launcher settings and the `env` of its
  `settings.json`; addresses covered by `NO_PROXY` are reached directly) and
  sends one `HEAD /` per address and proxy, plus one retry if it fails, with
  no Claude credential, cookie or account data. A user name and password
  written in the proxy URL go only to that proxy, in `Proxy-Authorization`. It reads no token; from
  `settings.json` it reads only proxy, `NO_PROXY`, `NODE_EXTRA_CA_CERTS`,
  `ANTHROPIC_BASE_URL` and provider-selection variables. Proxy URLs are
  shown as host and port only.
- The pre-launch network check (`multi-claude netcheck`, off by default)
  runs only for accounts where it was turned on, when their launcher,
  `claude-auto`, `run`, `login` or `code` starts, and for `netcheck NAME`.
  It opens a TCP connection to the proxy Claude Code would use (worked out
  as for `doctor --network`), and at the `strict` level fetches
  `https://api.anthropic.com/cdn-cgi/trace` directly and through that proxy,
  with no Claude credential, cookie or account data; a proxy user name and
  password go only to that proxy, in `Proxy-Authorization`. The Clash checks
  send `GET /configs` to the Clash / mihomo controller set with
  `multi-claude clash-api` (a TCP address, a unix socket or a named pipe;
  `clash-api auto` only picks addresses on this machine), with its secret as a
  bearer token. The secret is read from
  standard input only, stored in `config.json` (mode 0600), never printed
  (`clash-api` only says whether one is set) and sent nowhere else.
  `clash-api auto` reads the command lines of running processes and the
  Clash configuration files it finds, and tries only addresses on this
  machine. `MULTI_CLAUDE_SKIP_NETCHECK=1` skips the check for one launch.
- One command prints conversation content: `multi-claude sessions` reads the
  start and the end of each session file (`projects/*/*.jsonl`), and the
  rest of a file only to find the directory it belongs to when neither end
  shows it. It prints each session's title, or the beginning of its first
  prompt when it has no title, to the terminal (or to stdout with
  `--json`). With `--cmd` or `--json` it also prints the directory to
  resume in and the directory the session was started in. Control characters
  are removed before printing. Nothing is saved or sent anywhere; no
  credential is read.
- `multi-claude artifacts` reads the session files of every account and
  prints the title, description, URL and local source path of each
  artifact published from them. Control characters are removed before
  printing. Nothing is sent anywhere and no credential is read. To skip
  unchanged files next time, it keeps a scan cache at
  `~/.config/multi-claude/artifacts-cache.json` (mode 0600): for each
  session file, its full path, size, modification time, how far it was
  read and two SHA-256 hashes; the description of every Artifact call in
  it, including failed ones; and the title, URL, source path, working
  directory and time of each artifact published from it. Delete the file
  at any time; it is rebuilt.
- `multi-claude handoff` appends one line per copy to
  `~/.config/multi-claude/handoffs.jsonl` (mode 0600): the session id,
  the project folder name, the two account directories, and the size and
  SHA-256 hash of each copied file. No conversation content is stored.
- Every other command only checks whether a login exists
  (`security find-generic-password -a <user> -s <service>` without `-w` or
  `-g`) and makes no network connection.
- Credential-like environment variables (API keys, tokens, secrets,
  passwords) are rejected by `multi-claude env`, because launchers and
  `config.json` are plain files.
- Generated launchers are world-readable; proxy URLs with credentials are
  rejected for that reason.
- New account directories are created with mode `0700`.
- On Windows, mode bits do not apply: account directories inherit the access
  rules of `%USERPROFILE%`, which by default only you, administrators and the
  system can read. Launchers (`.cmd`) contain only the account name and
  paths; proxies, variables and arguments are read from `config.json` at
  start. The busy check for `migrate-default` and `restore` only reads the
  process list and never signals another process.
