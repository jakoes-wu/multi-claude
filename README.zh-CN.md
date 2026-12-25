# multi-claude

[English](README.md) | **简体中文**

[![Release](https://img.shields.io/github/v/release/jakoes-wu/multi-claude)](https://github.com/jakoes-wu/multi-claude/releases)
[![CI](https://github.com/jakoes-wu/multi-claude/actions/workflows/ci.yml/badge.svg)](https://github.com/jakoes-wu/multi-claude/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/multi-claude-cli)](https://pypi.org/project/multi-claude-cli/)
![Python](https://img.shields.io/badge/python-3.8%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
![Platform](https://img.shields.io/badge/platform-macOS%20%7C%20Linux%20%7C%20Windows-lightgrey)

在一台机器上同时使用多个 [Claude Code](https://code.claude.com/docs) 账号。每个账号有自己的登录、设置和历史记录，还可以有自己的代理，不用再反复退出、重新登录。

它从不复制或导出你的登录信息，只为 Tab 补全改 shell 配置文件，而且只改带标记的那一段，fish 则用一个单独的补全文件（见[诊断与补全](#诊断与补全)）。只有 `list` 会读取账号的访问令牌并联网，向 Anthropic 查询当前套餐（令牌过期时先续期）；`list --offline` 完全不做这些。`doctor --network` 和可选的[启动前网络检查](#启动前网络检查)也会联网，但只在你主动要求时，且不带任何登录信息。

```sh
claude-work        # 用工作账号运行 Claude Code
claude-personal    # 在另一个终端里，同时用个人账号运行
multi-claude       # 查看你的账号、登录状态和用量
```

![multi-claude 演示：新增两个账号并查看](https://raw.githubusercontent.com/jakoes-wu/multi-claude/main/docs/assets/demo.gif)

<sub>演示中的账号均为示例。</sub>

## 工作原理

Claude Code 把设置、登录和历史记录放在 `CLAUDE_CONFIG_DIR` 指定的目录里（默认 `~/.claude`），官方文档给出的多账号做法就是“每个账号一个目录”。multi-claude 替你管理这些目录，并为每个账号生成独立的启动命令，可以分别设置代理、额外环境变量和固定参数：

```text
claude-work       -> CLAUDE_CONFIG_DIR=~/.cc/work      HTTPS_PROXY=http://127.0.0.1:7901
claude-personal   -> CLAUDE_CONFIG_DIR=~/.cc/personal  （沿用当前 shell 的代理设置）
claude-main       -> 原来的 ~/.claude 账号，登录不失效
claude            -> 行为不变
```

启动命令是普通的 shell 脚本，即使卸载了 multi-claude 也能继续使用。

## 功能

- **登录信息只属于你**：从不复制或导出登录信息。只有一个命令会动它：`list` 取各账号的访问令牌（macOS 在钥匙串，Linux 在 `.credentials.json`），向 Anthropic 查询该账号的套餐；访问令牌过期时，按 Claude Code 自己的方式续期，并把新令牌存回原处。令牌只留在内存里，只发往 Anthropic（`api.anthropic.com`，续期时是 `platform.claude.com`），并且走该账号自己的代理。`list --no-refresh` 不写入，`list --offline` 什么都不读。其余命令只查询登录是否存在。`migrate-default` 和 `restore` 会整体搬动账号目录，Linux 上凭据文件随目录一起移动，内容不会被打开。
- **只有 `list`、`doctor --network` 与网络检查联网**：`list` 的套餐查询（每个账号一次请求，令牌过期时多一次续期请求）、`doctor --network` 的连通检查（每条代理线路向 `api.anthropic.com`、`platform.claude.com` 各发一次不带凭据的 `HEAD /`，失败时重试一次），以及你为账号开启的[启动前网络检查](#启动前网络检查)（连一次代理端口、不带凭据地请求 `api.anthropic.com` 的 `GET /cdn-cgi/trace`、读 `clash-api` 设置的 Clash / mihomo 控制接口）是 multi-claude 仅有的网络连接，没有统计上报，也不检查更新；`list --offline` 完全不联网。只有安装脚本、pipx 或 Homebrew 会下载安装包。
- **不改你的 shell**：需要修改 `PATH` 时，只打印要加的那一行，不会改 `~/.zshrc` 或 `~/.bashrc`。
- **只改你要它改的**：它只写自己的配置与状态文件、启动命令、账号目录（包括 `code` 放在 `<root>/.apps` 里的 VS Code 数据）和共享软链。Claude Code 的设置文件只在两种情况下被修改：`statusline install`（你指定的文件，会先备份）和 `add --config-from`（新账号的 `settings.json`）。
- **迁移默认账号**：把已有的 `~/.claude` 移进账号根目录，登录不失效，直接运行 `claude` 的行为与之前完全一致。
- **新增账号**：创建账号目录和 `claude-<名称>` 启动命令，或把已有目录登记为账号。
- **每个账号单独设置代理**：本地端口、HTTP(S) 代理地址、`off` 或 `inherit`。
- **额外环境变量与固定参数**：全局默认值加账号级设置，例如 `--settings`、`--permission-mode`。
- **一键部署**：`install.sh --config accounts.json` 装好工具并创建文件里的全部账号。
- **幂等**：所有命令都可以放心重复执行。写命令只输出有变化的项（加 `--verbose` 列出全部）；与不归 multi-claude 管理的文件冲突时只报告、不做任何修改；迁移中断后重跑会从实际状态继续。
- **可选的共享资源**：把一个共享目录里的 `CLAUDE.md`、`skills`、`agents`、`commands` 软链到指定账号。

## 前置条件

**服务器**：不需要。multi-claude 只在你自己的电脑上运行；仅有的网络请求是 `list` 向 Anthropic 查询套餐和续期令牌、`doctor --network` 的连通检查，以及可选的启动前网络检查，都发往 Anthropic（Clash 检查另外读 `clash-api` 设置的 Clash / mihomo 控制接口）。

**你的电脑**：

| | 必需 | 可选 |
| ---- | ---- | ---- |
| 操作系统 | macOS、Linux（WSL 按 Linux 算）或 Windows | 无 |
| 工具 | Python 3.8+（`python3`，只用标准库）；Claude Code（`claude`）；安装脚本需要 `curl` 或 `wget`，以及 `tar` | `pipx` 或 Homebrew：从 PyPI 或 tap 安装时用；`lsof`：`migrate-default` 和 `restore` 用它查找占用 `~/.claude` 的进程（Linux 上没有时改读 `/proc`）；VS Code 的 `code` 命令：`multi-claude code` 时用 |

缺什么装什么：

```sh
# macOS（需要 Homebrew，https://brew.sh）；curl、tar、lsof 系统自带
brew install python
curl -fsSL https://claude.ai/install.sh | bash    # 还没装 Claude Code 时

# Debian / Ubuntu / WSL
sudo apt update
sudo apt install -y python3 curl tar lsof
curl -fsSL https://claude.ai/install.sh | bash    # 还没装 Claude Code 时
```

Windows 上先从 https://www.python.org/downloads/windows/ 或微软商店安装 Python 3.8+，再在 PowerShell 中运行：

```powershell
irm https://claude.ai/install.ps1 | iex    # Claude Code，还没装的话
python -m pip install --user pipx
python -m pipx ensurepath                  # 然后新开一个终端
```

Claude Code 的其它安装方式：https://code.claude.com/docs/en/setup

## 安装

从克隆的仓库安装：

```sh
git clone https://github.com/jakoes-wu/multi-claude.git
cd multi-claude
./install.sh
```

或直接安装：

```sh
curl -fsSL https://raw.githubusercontent.com/jakoes-wu/multi-claude/main/install.sh | sh
```

工具装到 `~/.local/share/multi-claude`，`multi-claude` 命令装到 `~/.local/bin`。用 `--prefix DIR` 可以装到别处。请确认 `~/.local/bin` 在 `PATH` 中；这一点安装脚本只给出提示。Tab 补全则由安装脚本直接装好：它在 `~/.zshrc`、`~/.bashrc`（macOS 上是 `~/.bash_profile`）里加一段带标记的设置，fish 则写一个补全文件；这段设置每次打开终端时现场生成补全，所以升级后自动跟上。不想让它改 shell 配置文件，就加 `--no-completion`（或设 `MULTI_CLAUDE_NO_COMPLETION=1`）；`./install.sh --uninstall` 会删掉这一段。用 pipx 或 Homebrew 安装的，自己运行一次 `multi-claude completion --install`。

`multi-claude` 命令用安装时 `PATH` 上找到的 `python3` 运行。若它是版本管理器的 shim（pyenv、asdf、mise），安装脚本会改写成它背后的真实解释器：shim 每次启动要多花几十毫秒，装了状态栏钩子后每次刷新状态栏都要启动一次。以后卸载了这个 Python 版本，请重新运行安装脚本。

也可以从 PyPI 安装：`pipx install multi-claude-cli`（升级用 `pipx upgrade multi-claude-cli`），命令仍是 `multi-claude`。pipx 和安装脚本二选一，不要同时用：两者都把同一个命令放进 `~/.local/bin`。

用 Homebrew：`brew install jakoes-wu/tap/multi-claude`（升级用 `brew upgrade multi-claude`）。它装在 Homebrew 自己的目录里，先卸掉其它方式装的版本，免得 `PATH` 上有两个 `multi-claude` 命令。

**下载校验**：从 v0.4.0 起，每个 release 都附带 `multi-claude-<tag>.tar.gz` 和 `SHA256SUMS`。远程安装会下载这个包，先校验 SHA-256，不一致就停止安装。安装分支或更早的版本时没有校验，安装脚本会明确提示；设置 `MULTI_CLAUDE_REQUIRE_CHECKSUM=1` 可以拒绝这种安装。校验和与安装包放在同一个 release 里，只能发现下载过程中的损坏或篡改，不能防范 GitHub 账号本身被攻破。

`./install.sh --help` 列出全部选项。

### Windows

Windows 支持是新加的。用 pipx 安装；安装脚本只用于 macOS 和 Linux。还没装 pipx 时，在 cmd 或 PowerShell 里依次运行
（需要 Python 3.8 或更高版本；没有 Python 启动器 `py` 时把 `py` 换成 `python`）：

```
py -m pip install --user pipx
py -m pipx ensurepath
py -m pipx install multi-claude-cli
```

然后新开一个终端让 `PATH` 生效，用 `multi-claude --version` 确认。pipx 已经在 `PATH` 里时，直接 `pipx install multi-claude-cli`
即可。上面的用法都一样，区别如下：

- 启动命令是 `%USERPROFILE%\.local\bin` 里的 `claude-<名称>.cmd` 和 `claude-auto.cmd`（`pipx ensurepath` 会把这个目录加进
  `PATH`），PowerShell 和 cmd 里都能直接运行。它们每次启动时从配置读取代理、环境变量和固定参数，所以改了这些不用再 `apply`。
- 账号目录在 `%USERPROFILE%\.cc`，配置在 `%APPDATA%\multi-claude`。
- 共享目录用目录联接（junction）链接，不需要特殊权限。共享单个文件（如 `CLAUDE.md`）要建文件符号链接，需要打开开发者模式
  （设置 > 系统 > 开发者选项）或在管理员终端里运行；没有权限时 `add`、`apply` 会停下并说明原因。用 `--shared-exclude`
  排除这个文件，其余内容照常共享。
- 只要还有任何 Claude 进程在运行，`migrate-default` 就拒绝迁移：Windows 上看不到其它进程用的是哪个账号。先关闭所有 Claude
  窗口、终端和 IDE。
- `statusline` 需要安装 Git for Windows：Claude Code 用其中的 Git Bash 执行状态栏命令。`statusLine` 设置里写了
  `"shell": "powershell"` 的无法包装。
- 路径中含 `"`、`%` 或 `!` 时无法写进 `.cmd` 启动命令，`apply` 会把这个账号报为冲突。
- cmd 按控制台代码页读取 `.cmd` 文件，所以启动命令里不写非 ASCII 字符。Python 或安装路径里有中文（如中文用户名）时，
  启动命令写成 `%USERPROFILE%\...`（或 `%LOCALAPPDATA%`、`%APPDATA%`）开头，不行再用 8.3 短名；两种写法都不成立
  （如路径不在这几个目录下、又没有短名）时，`apply` 报为冲突。
- 退出 Claude（Ctrl+C 或 `/exit`）时，cmd 可能一闪而过“终止批处理操作吗(Y/N)?”：启动命令是批处理文件。提示会自己消失，
  此时 Claude 已正常退出，不丢任何内容。
- `multi-claude completion --install` 给本机装了的每个 PowerShell（5.1 和 7）的 profile 加上 Tab 补全，保持 profile
  原来的编码。UTF-16 的 profile（Windows PowerShell 5.1 用 `>>` 写出的就是）会报错并保持不变，请先另存为 UTF-8。
  还没有 profile、而执行策略不允许运行脚本时，不新建 profile。

持续集成在 Windows 上运行 Windows 专属测试（`tests/test_windows.py`）；其余测试只在 macOS 和 Linux 上运行。

## 快速开始

### 1. 每个登录建一个账号

```sh
multi-claude add work --proxy 7901   # 新建账号 work 及其启动命令，走本地 7901 端口代理
multi-claude add personal            # 再建一个，沿用 shell 的代理设置
```

### 2. 每个账号登录一次

```sh
multi-claude login work              # 以该账号的身份运行 `claude auth login`
multi-claude login personal
```

### 3. 用启动命令代替 `claude`

```sh
claude-work                          # 在一个终端里
claude-personal                      # 在另一个终端里，同时运行
```

### 4. 检查一切是否正常

```sh
multi-claude                         # 账号、登录、用量，以及有没有问题
multi-claude doctor                  # 完整检查，每个问题都给出修复方法
```

### 已经在用 Claude Code？

已有的 `~/.claude` 不会被改动，直接运行 `claude` 照常使用它。想把它也作为账号管理，见[迁移 `~/.claude`](#迁移-claude)（可选；需在关闭所有 Claude 会话后、在普通终端里运行）。

## 常见操作

下面各节彼此独立，按需查看。完整选项见[命令参考](#命令)。

### 代理取值

| 取值 | 启动命令中的行为 |
| ---- | ---- |
| `inherit`（默认） | 不动任何代理变量，沿用当前 shell 的值 |
| `off` | 清除 `HTTPS_PROXY`、`HTTP_PROXY`、`ALL_PROXY`、`NO_PROXY` 及其小写形式 |
| `7901` | 等同于 `http://127.0.0.1:7901` |
| `http://主机:端口`、`https://主机:端口` | 设置 `HTTPS_PROXY`/`HTTP_PROXY`（大小写都设）；清除继承来的 `ALL_PROXY`（Claude Code 自己调用 git 时会退而使用它）；在原有 `NO_PROXY` 后追加 `localhost,127.0.0.1,::1` |

SOCKS 地址一律拒绝：[Claude Code 不支持 SOCKS 代理](https://code.claude.com/docs/en/network-config)。代理地址不能带用户名和密码，因为启动命令是所有人可读的明文文件。

**settings 文件优先。** 账号的 `settings.json`、`.claude.json` 或 `--settings` 指定的文件里，如果 `env` 中设置了代理变量，Claude Code 以它为准，启动命令设的值会被覆盖。multi-claude 发现这种情况会告警（只读取变量名，不读取值）。管理员下发的托管设置不检查。

**后台会话。** 每个账号的后台 supervisor 继承第一个启动它的 shell 的环境。需要后台会话稳定走代理时，把代理写进该账号自己的 `settings.json` 的 `env`，并把 multi-claude 中该账号的代理设为 `inherit`，避免两处设置互相覆盖。

`CLAUDE_CODE_HTTP_PROXY` 和 `CLAUDE_CODE_HTTPS_PROXY` 不受启动命令影响，`off` 也不清除它们；设置了这两个变量时 `list` 会提示。

### 启动前网络检查

默认关闭，按账号设置。开启后，`claude-<名称>`、`claude-auto`、`run`、`login` 与 `code` 会先检查网络，任一项不通过就不启动 Claude Code（退出码 5）。`mcp` 不检查。

| 设置 | 检查内容 |
| ---- | ---- |
| `multi-claude netcheck 名称 basic` | Claude Code 将要使用的代理端口能建立 TCP 连接（超时 3 秒）。 |
| `multi-claude netcheck 名称 strict [--country 国家代码]` | 先查端口，再分别不设代理（开着 Clash TUN 时这次请求通常经 TUN 出去）和经代理请求 `https://api.anthropic.com/cdn-cgi/trace`：两次的 `loc` 都必须等于指定国家（默认 `US`）。连接中途被断开或代理回 502/503/504 时再试一次（超时不重试）。这一档只支持 `http://` 代理。 |
| `multi-claude netcheck 名称 --clash-tun on` | Clash / mihomo 开着 TUN 且不在 `direct` 模式，经其外部控制接口的 `GET /configs` 读取。与档位无关。 |
| `multi-claude netcheck 名称 --clash-global on` | Clash / mihomo 处于全局模式。不同时开 `--clash-tun on` 时只能管住发往代理端口的流量，会打印警告。 |
| `multi-claude netcheck 名称 --clash on` | 两项 Clash 检查一起开（上面两项的简写；`--clash off` 两项都关）。 |
| `multi-claude netcheck 名称 off --clash off` | 关闭检查。 |

```sh
multi-claude proxy work 7901
multi-claude netcheck work strict              # 开启
multi-claude netcheck work                     # 显示设置并立即逐项检查（退出码 0 或 5）
multi-claude clash-api auto                    # 找到正在运行的 Clash / mihomo 控制接口
multi-claude clash-api 127.0.0.1:9097 --secret-stdin < secret.txt   # 或手动设置
```

“Claude Code 将要使用的代理”与 `doctor --network` 的算法相同：启动命令的代理设置（`inherit` 时为终端里的代理变量），再被账号 `settings.json` 的 `env` 覆盖。该文件读不出、没有生效的代理、代理是 SOCKS 或写错了、或 `NO_PROXY` 覆盖了 `api.anthropic.com` 时，检查不通过并说明原因。设置档位时若此刻算不出代理只打印警告，因为启动时代理可能来自终端。请求不发往 `api.anthropic.com` 的账号（设了 `ANTHROPIC_BASE_URL`，或用 Bedrock、Vertex、Foundry）照样按 `api.anthropic.com` 检查，结果行里会说明。

`clash-api` 接受 `主机:端口`、`unix:/路径`（macOS、Linux）或 `\\.\pipe\名称`（Windows）；secret 只从标准输入读取，保存在配置文件里。`clash-api auto` 从正在运行的 Clash / mihomo 进程的启动参数及其配置文件（macOS 与 Windows 上还有 Clash Verge 的 `config.yaml`）里找控制接口，逐个用 `GET /configs` 试，保存第一个能应答的；只采用本机地址。开启 Clash 检查而还没设置接口时，会自动做同样的查找。`clash_api` 是本机设置，`apply -f` 会忽略文件里的这一项。

通过时向 stderr 打印一行，如 `multi-claude: network check passed for account work (strict, US; 812 ms)`。不通过时（提示为英文）先说明 Claude Code 没有启动，再写哪一项失败、原因、这类失败的可能原因与修法，然后列出逐项检查的命令（`multi-claude netcheck 名称`，每个失败项下同样列出可能原因与修法）、已通过的项、本次跳过的写法和关闭检查的命令：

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

“the node itself is not tested”的意思是：Clash 一项只从控制接口读 Clash 的设置（TUN、模式），节点不通时它照样通过。不建议跳过检查：跳过后，没有任何东西确认 Claude Code 走的是你预期的线路；确需跳过时运行 `MULTI_CLAUDE_SKIP_NETCHECK=1 claude-work`（PowerShell：`try { $env:MULTI_CLAUDE_SKIP_NETCHECK=1; claude-work } finally { Remove-Item Env:MULTI_CLAUDE_SKIP_NETCHECK }`）。只有值为 `1` 才跳过。启动 Claude Code 前这个变量会被删掉，所以在 Claude Code 里再启动的会话照样检查；`multi-claude env` 不允许设置它。

局限：

- **只在启动时查一次。** Claude Code 运行期间代理或 Clash 断了，Claude Code 可能直连出去。要杜绝这种情况，请用防火墙只允许 Claude Code 经代理联网。
- **不覆盖 VS Code 扩展和直接运行的 `claude`。** `multi-claude code` 在打开 VS Code 前查一次。
- **只读启动命令与账号的 `settings.json`。** 固定参数或命令行里的 `--settings`、托管设置（managed settings）、项目里的 `.claude/settings*.json` 都可能改掉代理，检查感知不到。写进设置文件 `env` 里的 `MULTI_CLAUDE_SKIP_NETCHECK` 会传给 Claude Code，multi-claude 删不掉它。
- POSIX 上开启检查的启动命令会先（在 `/` 下）运行 `multi-claude netgate 名称`，所以 `multi-claude` 必须在 `PATH` 里（否则退出 127），且启动命令运行时才读 `config.json`：`XDG_CONFIG_HOME` 不同时会报账号未登记。升级后请新开终端：`PATH` 里排在前面的旧版 `multi-claude` 不认识 `netgate`，开启检查的启动命令会以退出码 2 拒绝启动。
- 退出码 5 也可能来自 Claude Code 本身；看 stderr 里有没有 `network check failed`（提示切成中文时这几个词仍是英文）。

### 环境变量与参数

```sh
multi-claude args --defaults -- --ide --permission-mode acceptEdits \
  --allowedTools "Bash(git status),Read" \
  --settings ~/.claude-shared/settings.json
multi-claude env --defaults CLAUDE_CODE_PLUGIN_CACHE_DIR=~/.claude-shared/plugins
multi-claude env work MAX_THINKING_TOKENS=8000 --unset OLD_VAR
```

- 账号的值覆盖同名的默认值；参数顺序为默认参数、账号参数，运行 `claude-<名称>` 时传入的内容永远在最后。
- 值恰好是 `~` 或以 `~/` 开头时展开成绝对路径，其它值原样写入（不做 `$` 展开）。`--settings=~/x` **不会**展开，请写成 `--settings ~/x`。
- 决定使用哪个登录的变量（`CLAUDE_CONFIG_DIR`、`CLAUDE_SECURESTORAGE_CONFIG_DIR`、`CLAUDE_CODE_CUSTOM_OAUTH_URL`、`HOME`、`USER`）、代理变量（请用 `proxy`）以及凭据（API key、token、secret、password 之类）一律拒绝。凭据请写进账号 `settings.json` 的 `env` 或使用 `apiKeyHelper`。
- `args` 必须显式写 `--`。`--allowedTools`、`--add-dir` 这类取多个值的选项会吞掉后面所有不以 `-` 开头的参数；如果它是固定参数里的最后一个选项，运行启动命令时传入的提示词会被它吞掉，multi-claude 会告警。请在它后面再放一个选项（如上例的 `--settings`）。
- 启动命令一律清除 `ANTHROPIC_API_KEY`、`ANTHROPIC_AUTH_TOKEN`、`CLAUDE_CODE_OAUTH_TOKEN`、`CLAUDE_CODE_OAUTH_REFRESH_TOKEN`：这些变量在 shell 里导出后，会让所有账号改用同一份凭据、绕过各自的登录。直接运行 `claude` 不受影响。

### 共享资源

```sh
multi-claude add work --shared              # 从 ~/.claude-shared（或已设置的共享目录）共享
multi-claude set work --shared ~/claude-common  # 把 ~/claude-common 设为所有账号的共享目录
```

把希望所有账号都能看到的 `agents`、`commands`、`skills` 或 `CLAUDE.md` 放进共享目录；multi-claude 不会创建或填充它，里面一项都没有时会提示。用 `--shared DIR`（或 `init --shared-dir DIR`）更换目录时，所有开启共享的账号的链接都会跟着改。

默认条目为 `agents`、`commands`、`skills`、`CLAUDE.md`，只链接 `shared.items` 中列出的条目。multi-claude 只创建缺少的软链，并记住哪些是它建的。关闭共享时只删除这些软链，你自己建的软链保持不动。软链位置上已有真实文件或目录时判为冲突，绝不覆盖。

如果之前已经手工把账号链接到了共享目录，`multi-claude add 名称 --shared --adopt` 会接管这些软链，不重建。

想让某个账号单独不共享某一项（例如用它自己的 `skills`）：

```sh
multi-claude set work --shared-exclude skills    # 删除 multi-claude 建立的 skills 软链
multi-claude set work --shared-include skills    # 重新链接
```

其它项照常共享，共享目录不受影响；你自己在那个位置放的目录或软链不会被动。`list` 显示 `yes (not: skills)`。用 `apply -f` 时，文件里没写 `shared_exclude` 的账号会恢复共享全部项。

保存账号自身状态的条目不能共享：`.credentials.json`、`.claude.json`、`settings.local.json`、`projects`、`history.jsonl`、`file-history`、`sessions`、`session-env`、`shell-snapshots`、`todos`（不区分大小写）。`shared.items` 里出现其中任何一项，配置都会被拒绝。

**`skills/synced/`。** Claude Code 把从 claude.ai 同步来的技能存放在 `skills/synced/` 下，按组织和账号分桶。账号的 `skills` 是真实目录时，开启共享判为冲突，multi-claude 不移动任何内容。你可以自己把该账号的 `skills/synced/<桶>` 移进共享目录的 `skills/synced/`：不同账号的桶名不同，不会互相覆盖；但此后这个账号同步下来的技能也会写进共享目录。

### 导出与导入设置

```sh
multi-claude export work ~/work-settings.tar.gz     # 在这台机器上导出
multi-claude import ~/work-settings.tar.gz client   # 导入到另一个（已创建的）账号，本机或别的机器都可以
```

`export` 把账号的 `settings.json`、`CLAUDE.md`、`agents`、`commands`、`skills`、`output-styles`，以及 `.claude.json` 里的 MCP 服务器（只取 `mcpServers` 一项）写进一个只有你能读的 `.tar.gz`。登录信息、`.claude.json` 的其它内容、会话、历史和插件缓存一律不包含。是软链的条目（共享条目）会被跳过。`settings.json` 或 MCP 配置里有 `API_KEY`、`Authorization` 这类名字下的值时，`export` 会列出这些名字（不显示值）：请像对待密码一样保管这个文件。

`import` 把这些条目复制到一个已用 `add` 创建的账号，并把 MCP 服务器加进它的 `.claude.json`。已存在且内容不同的条目或 MCP 服务器算冲突：什么都不改，并列出全部冲突。加 `--force` 时，每一项先改名为 `<名称>.multi-claude-bak.<时间>` 再替换。是共享软链的条目永远不会被替换，请先对它取消共享。`--dry-run` 只显示计划。导入 MCP 服务器后，请重启该账号正在运行的 Claude 会话：它们持有自己的 `.claude.json` 副本，可能把改动覆盖掉。

插件的选择记在 `settings.json`（`enabledPlugins`、`extraKnownMarketplaces`）里，会随之一起导入；Claude Code 会在新账号里重新下载插件。

### 让所有账号共用 MCP 服务器、插件和设置

共享软链只能共享文件和目录。所有账号都要有的设置和 MCP 服务器，改为加在每个启动命令的参数里：

```sh
multi-claude args --defaults -- --mcp-config ~/.claude-shared/mcp.json --settings ~/.claude-shared/settings.json
multi-claude env --defaults CLAUDE_CODE_PLUGIN_CACHE_DIR=~/.claude-shared/plugins
```

- `--settings` 与每个账号自己的 `settings.json` 合并：共享文件里有的键以它为准，其它键保留。`enabledPlugins`、`extraKnownMarketplaces`、`permissions`、`env` 都可以放在这里。
- `--mcp-config` 从 JSON 文件（`{"mcpServers": {...}}`）加载 MCP 服务器，与每个账号自己的服务器一起生效。它接受多个值，所以后面要再跟一个选项（如上面的 `--settings`）；否则 multi-claude 会提示。
- `CLAUDE_CODE_PLUGIN_CACHE_DIR` 改变插件目录（插件市场与插件缓存），插件只需为所有账号下载一次。

### 按目录选账号

```sh
multi-claude route ~/work work           # ~/work 下的任何目录都用 claude-work
multi-claude route ~/work/client-a ca    # 多条规则命中时取最长的目录
multi-claude route --default main        # 可选：没有规则命中时使用
claude-auto                              # 用当前目录对应的账号启动 Claude Code
multi-claude which                       # 只显示会选哪个账号，不启动
```

规则存在 `config.json` 里，并生成 `~/.local/bin/claude-auto`。比较的是物理路径（软链会被解析），所以 `~/work` 不会匹配 `~/workshop`；规则目录不存在时该规则被忽略。没有规则命中、也没设默认账号时，`claude-auto` 直接运行 `claude`。参数原样传递：`claude-auto -p "hello"`。

由于 `claude-auto` 本身是一个启动命令名，有规则时不能有名为 `auto` 的账号；账号仍被规则引用时也不能删除（都判为冲突，退出码 3）。`claude-auto` 不改动你的 shell 配置；想让裸 `claude` 也按规则选账号，可以自己加 `alias claude=claude-auto`。

降级到不支持路由的版本时，配置仍能读取，但下一次写命令会丢掉 `routes`，`claude-auto` 也会留在原处；降级前请先删除规则（或手工删除 `claude-auto`）。

### 用量

```sh
multi-claude usage
```

```text
NAME   5H         7D       UPDATED
work   23% 14:00  41% Fri  12m ago
home   -          -        no data (start claude-home once)
```

数值是 Claude Code 自己缓存在该账号 `.claude.json`（default 身份为 `~/.claude.json`）里的最近一次结果。`usage` 不读凭据、不联网，所以数据可能已经过时：`UPDATED` 显示数据年龄，超过一小时标注 `stale`。这份缓存由 Claude Code 自己写入，何时刷新未见官方说明。已过重置时间的窗口显示 `reset`。

想要更新的数值，可以让状态栏顺带记录。Claude Code 每次重绘状态栏时，会把 5 小时与 7 天用量交给 `statusLine` 命令（仅 Pro / Max，且会话收到第一次回复之后才有）。包装实际生效的那份设置文件里的 `statusLine` 命令：

```sh
multi-claude statusline install ~/.claude/settings.json
```

命令会变成 `<multi-claude 路径> statusline-hook '<原命令>'`。钩子按 `CLAUDE_CONFIG_DIR` 认出当前账号，把用量存进 `~/.config/multi-claude/usage/`，再用 `/bin/sh -c` 执行原命令，状态栏的显示与行为不变。只保存百分比与重置时间，状态栏数据里的其它内容不落盘。之后 `usage` 取缓存与状态栏两者中较新的一份，后者标注 `(statusline)`；`--json` 有 `source` 字段。

- 只能包装已有 `"type": "command"` 状态栏的文件；每次改动前在同目录备份（`*.multi-claude-bak.*`），只改 `statusLine.command`。文件是软链时改它指向的文件。
- 已经在运行的 Claude 会话仍用旧的状态栏；`install` 之后新开的会话收到第一次回复后，才开始记录用量。
- 多个设置文件都定义了 `statusLine` 时，包装生效的那份（例如启动命令固定参数里用 `--settings` 传入的文件）。
- 卸载 multi-claude 前先运行 `multi-claude statusline uninstall 文件`，否则包装命令找不到可执行文件，状态栏会变空。multi-claude 换了位置后再运行一次 `install` 即可更新路径。

#### token 用量历史

```sh
multi-claude usage --history                   # 所有账号最近 7 天每天的 token 用量
multi-claude usage --history work --days 30 --by model
```

```text
work:
  DATE        INPUT   OUTPUT  CACHE READ  CACHE WRITE  REPLIES
  2026-10-01  1,246  499,681  273,254,361   5,926,527      612
```

`--history` 统计本机上该账号会话记录（`projects/**/*.jsonl`，含子代理）里的回复：按天（本地时间）或按模型汇总输入、输出、缓存读、缓存写 token。只读这几项计数，对话里的其它内容既不输出也不保存，也不发往任何地方。其它机器上的会话和已删除的会话不计入。用 `handoff` 复制过的会话在两个账号里都会出现，`TOTAL` 一段里每条回复只算一次。`--json` 输出同样的数字，供脚本使用。

`list` 会显示每个账号最近一次使用的时间（`LAST USED`），取自账号目录里最新的会话文件或输入历史；`handoff` 复制到某个账号也算一次使用。

#### 套餐与付款渠道

```text
NAME  LOGIN     PLAN           BILLING  LOGIN ENDS     PROXY                  SHARED  5H         7D       LAST USED  STATUS
work  keychain  max (5x)       stripe   11-24 (25d)    http://127.0.0.1:7890  no      23% 14:00  41% Fri  5m ago     ok
home  keychain  pro            apple    11-04 (5d!)    inherit                no      -          -        2d ago     ok
old   keychain  token expired  -        10-20 (ended)  inherit                no      -          -        9d ago     ok
```

`PLAN` 和 `BILLING` 不是缓存：每次运行 `list` 都用账号自己的访问令牌向 Anthropic 查询（`GET https://api.anthropic.com/api/oauth/profile`，与 Claude Code 自己发的请求相同）。`PLAN` 是订阅的套餐：`pro`、`max (5x)`、`max (20x)`、`team`、`enterprise`。`BILLING` 是付款渠道：`stripe`（claude.ai 官网）、`apple`（App Store）、`google-play`、`aws-marketplace` 等。

- 请求按该账号的代理设置发出，与它的启动命令一致：配置了地址就走该代理，`inherit` 用当前 shell 的代理变量，`off` 不用代理。配置了代理而代理不通时，查询直接失败，不会改走直连。查询只支持 `http://` 代理。
- 访问令牌只有几小时有效期。过期时 `list` 先续期：取与 Claude Code 相同的锁（账号目录里的 `.oauth_refresh.lock`），把刷新令牌发到 `https://platform.claude.com/v1/oauth/token`，再把新令牌存回原处，登录信息里的其它内容原样保留。正在运行的 Claude 会话会自己用上新令牌。如果别的进程刚刚续期过，`list` 直接采用那个结果，不写入；如果别的进程正持有锁，`list` 不等待，这一次显示 `token expired`。这套做法依据的是 Claude Code 2.1.295 的实际行为，不是公开的接口。
- `token expired` 表示访问令牌已过期且没能续期，订阅本身不受影响。原因打印在 stderr（如 `token refresh failed for work: lock_busy`）。启动一次 `claude-名称`，再运行 `list` 即可；原因是 `refresh_rejected` 或 `no_refresh_token` 时，需要用 `multi-claude login 名称` 重新登录。`list --no-refresh` 不续期，也不写登录信息。
- `-` 表示该账号没有 OAuth 登录，`rejected` 表示服务端拒绝了这个令牌。
- `error` 的原因打印在 stderr，例如 `plan lookup failed for work: timeout (via 127.0.0.1:7890, 10.01s)`。`tls_failed` 通常是运行 multi-claude 的 Python 没有根证书（python.org 的安装包带有 `Install Certificates.command`）。
- `list --offline` 跳过查询：不读令牌、不发请求，表格里没有这两列，也没有 `LOGIN ENDS`。`list --json` 在每个账号的 `plan` 对象里给出同样的数据（`refresh` 字段说明是否续期过），脚本应读它而不是解析表格。查询通常多花一秒左右，最多 15 秒；已经开始的续期会先等它完成（第一次 Ctrl-C 只打印提示），以免新的登录信息丢失。

#### 登录到期日

Claude Code 的登录有固定期限，到期后这个账号要重新登录才能用；访问令牌按时续期并不会让它顺延。`list` 查套餐时本来就要读一次登录信息，`LOGIN ENDS` 列直接取其中的到期时刻（与 Claude Code 2.1.318 起 `claude auth status --json` 给出的 `loginExpiresAt` 相同），不多发请求，也不另外读登录信息（本次刚续期的账号除外，要读续期后的新值）。

- `11-24 (25d)` 表示还有 25 天，`11-04 (5d!)` 表示 10 天以内，`10-30 (today!)` 表示今天晚些时候到期，`10-20 (ended)` 表示已经到期。不在今年的日期写全。天数按本机时区计算，“已到期”按到期时刻判断。
- 10 天以内或已到期时，`list` 在 stderr 提醒，如 `login of home ends on 2026-11-04 (5 days left); run multi-claude login home to sign in again`。用 `multi-claude login 名称` 重新登录即可。续期已被拒的账号只出现原有的 `token refresh failed … run multi-claude login` 提示，不重复。
- 取不到到期日（没登录、只用 API key、登录信息里没有这一项）时显示 `-`；所有账号都取不到时不加这一列。`list --offline` 不读登录信息，没有这一列。
- `list --json` 中每个账号带 `"login_ends": {"at": "2026-11-04T09:30:00Z", "days_left": 5, "ended": false}`（`at` 为 UTC；`days_left` 按本机日期，过了日期为负数），取不到为 `null`；`--offline` 时没有这个键。

#### 续费日

Anthropic 的接口不提供订阅的续费日期；按接口数据推算出的日期，对中途停订后又重新订阅的账号是错的。所以续费日改为照着商店的订阅页面（App Store 或 Google Play）手动填写：

```sh
multi-claude set work --renews 2026-11-10   # 商店页面显示的日期
multi-claude set work --renews off          # 清除
```

只要有一个账号填了日期，`list` 就多出一列 `RENEWS`（`--offline` 时也有，因为不需要联网）：`11-10 (25d)` 表示还有 25 天，`10-19 (3d!)` 表示 3 天以内，`10-16 (today!)` 表示就是今天，`10-10 (6d ago)` 表示已经过了。不在今年的日期写全，如 `2027-01-05 (81d)`。天数按本机时区计算。日期已过（通常是商店已自动续费）时，`list` 在 stderr 提醒你去查新的续费日。没填的账号显示 `-`；所有账号都没填时，表格与原来相同。

`list --json` 中每个账号带 `"renews": {"date": "2026-11-10", "days_left": 25}`（日期已过时 `days_left` 为负数），没填为 `null`。日期保存在 `config.json` 账号的 `renews` 键里；`apply -f 文件` 把它当作普通账号设置，文件里没写 `renews` 的账号，续费日会被清除。

### 查找会话

记不清某条会话是在哪个账号、哪个目录下开的？`sessions` 列出所有账号、所有项目目录下的会话，最近更新的在前；加 `--cmd` 再附上每条会话的续聊命令：

```sh
multi-claude sessions
# TITLE             ACCOUNT  CREATED           UPDATED           SESSION ID
# Fix the importer  work     2026-10-11 16:05  2026-10-11 17:42  3c588340-1219-48df-a231-509866789487
multi-claude sessions work            # 只看一个账号
multi-claude sessions --grep importer # 名称、目录或会话 ID 里含这段文字
multi-claude sessions --grep importer --cmd
# TITLE             ACCOUNT  CREATED           UPDATED           CMD
# Fix the importer  work     2026-10-11 16:05  2026-10-11 17:42  cd ~/project && claude-work --resume 3c588340-1219-48df-a231-509866789487
```

- 加 `--cmd` 时，整张表放得下终端宽度，续聊命令就放在 `CMD` 列；放不下，每条命令单独一行，排在对应会话下面。命令末尾已有会话 ID，所以不再显示 `SESSION ID` 列。主目录写成 `~`。输出接管道时宽度按 80 列算，除非设了 `COLUMNS`。
- 默认显示最近的 30 条；`--limit N` 可以改，`--limit 0` 显示全部。`--json` 输出全部匹配的会话和完整字段（`directory`、`created`、`updated`、`title_source`、`file`、`resume`、`start_directory`、`copy`、`size`）。`conversations` 是同一个命令的另一个名字。
- 名称是会话在 Claude Code 里的标题；没有标题的会话显示首条提问的开头，连提问都没有的显示 `-`。时间是本地时间，`UPDATED` 是最后一条消息的时间，会话里没有时间戳时用文件的修改时间。
- 还没有迁移成账号的 `~/.claude` 显示为 `default`。
- 用 `handoff` 复制过的会话，在每个有副本的账号里各列一行。
- 会话换到别的目录续聊时，Claude Code 会把会话文件复制到新目录的项目目录里，原处留下一份旧副本。每份各列一行，续聊命令进入它自己对应的目录；同一账号里有多份时，`NOTE` 列标出 `newest copy`（最新）或 `old copy`（旧副本），按 `UPDATED` 判断，并附文件大小。误在旧副本里续聊过，它的时间可能反而最新，可以看大小辨认。加 `--cmd` 时，启动目录与续聊目录不同的还会显示 `started in 目录`。没有要说明的会话时不显示这一列。
- 这个命令只读，只在本机运行：它读每个会话文件的开头和结尾（两处都看不出文件属于哪个目录时才读其余部分），把名称（你对话内容的一小段）打印到终端，不保存也不发往任何地方。不列子代理记录。
- 会话文件对应的目录已经不存在时，续聊命令里的 `cd` 会失败；`claude --resume` 只能在那个目录里找到它。

### 查找 artifact

在某个账号里发布过 artifact，却记不清是哪个账号、源文件在哪？`artifacts` 列出本机所有账号的 Claude 会话里发布过的 artifact，最近发布的在前：

```sh
multi-claude artifacts
# TITLE           ACCOUNT  UPDATED           URL
# Release notes   work     2026-10-15 09:12  https://claude.ai/artifact/9GwmwTUZsiSYKj4fLD7XdB
multi-claude artifacts work               # 只看某个账号名下的
multi-claude artifacts --grep release     # 标题、说明、URL、目录、源文件或会话 ID 含这段文字
multi-claude artifacts --grep release --cmd   # 每条下面再附续聊命令
multi-claude artifacts --path             # 每条下面附发布时的本地源文件
# Release notes   work     2026-10-15 09:12  https://claude.ai/artifact/9GwmwTUZsiSYKj4fLD7XdB
#   /private/tmp/claude-501/…/scratchpad/notes.html  (missing)
multi-claude artifacts --json             # 全部匹配：源文件（path、path_exists）、会话、发布次数等
```

- 账号指发布这个 artifact 的会话所在的账号。用 `handoff` 复制过的会话，复制前的发布在两个账号里都有；所以 `handoff` 每复制一次都记入 `~/.config/multi-claude/handoffs.jsonl`（文件名、大小和 SHA-256，不含内容），`artifacts` 据此把这些发布归回来源账号。
- `a,b ?` 表示判断不出所有者：会话是在 multi-claude 开始记录交接之前复制的（0.12.0 之前，或升级后第一次 `handoff` 之前），或者记录没能写入，或者副本开头已不是当初复制过去的内容。这样的 artifact 在每个有副本的账号下都会列出。
- 只能找到本机 Claude Code 会话里发布的：在 claude.ai 网页或桌面端发布的、会话已删的都找不到。不读 `handoff --force` 留下的备份。`migrate-default` 之前对 `~/.claude` 的交接记录，迁移后对应不上新账号。
- 源文件通常在 Claude 的临时 scratchpad 里，常常已经不在：`--path` 会标出 `(missing)`，`--json` 的 `path_exists` 同样说明。发布时没有本地文件的显示 `(no source file)`。`--path` 与 `--cmd` 同时给时，路径在前。
- 默认显示最近的 30 条；`--limit N` 可以改，`--limit 0` 显示全部。列出只在本机运行：它读会话文件，把会话里的标题、说明和路径打印出来，不发往任何地方。第一次运行读全部会话文件，之后只读新增的部分，靠的是缓存 `~/.config/multi-claude/artifacts-cache.json`（权限 0600，存着会话文件路径，以及会话里每次 Artifact 调用的说明、每次发布的标题、URL、源文件路径、工作目录和时间）。删掉缓存只会让下一次重新慢一回。

#### 留在本机的页面

没有发布、只存成本地文件的页面，也可以列进同一张表：用一个 JSON 清单记下它们，登记一次即可：

```bash
multi-claude artifacts --add-index ~/notes/_index/artifacts.json   # 报告清单里有几个页面
multi-claude artifacts --grep replay
# Replay comparison   local    2026-12-07        ~/notes/robot/replays.html
multi-claude artifacts --indexes          # 已登记的清单、各自的页面数和读取错误
multi-claude artifacts --remove-index ~/notes/_index/artifacts.json
multi-claude artifacts --no-local         # 这次不列本地页面
```

清单只读不写，只用下面这些键，其余一律忽略：

```json
{
  "base": "..",
  "items": [
    {"title": "Replay comparison", "entry": "robot/replays.html", "date": "2026-12-07",
     "desc": "five replays side by side", "tags": ["robot"], "project": "robot", "task": "replays"}
  ]
}
```

- `title` 和 `entry` 必填，缺了的条目跳过并警告。`entry` 可以是绝对路径、`~/` 开头的路径，或相对 `base` 的路径。`base` 缺省为清单文件所在的文件夹；`base` 是相对路径时同样相对这个文件夹。
- 本地页面的账号列写 `local`，时间列写 `date`，与已发布的 artifact 一起按时间排序；没有合法 `date` 的排在最后。文件已经不在的标 `(missing)`。`--grep` 还会搜 `desc`、`tags`、`project` 和 `task`。
- `--add-index` 拒绝不存在的文件和不符合上述格式的文件。同一个文件再登记一次不改任何东西，只报告页面数，所以生成清单的脚本可以每次都运行它。相对路径会存成绝对路径。
- 登记的清单存在 `config.json` 的 `local_artifacts` 下，属于本机设置：`apply -f` 保留当前的，忽略文件里的这个键。更早的 multi-claude 版本不认这个键，下次写配置时会把它丢掉；降级后要重新登记。
- 读不了的清单只打印警告，其余照常列出。`artifacts 名称` 不列本地页面，因为它们不属于任何账号。`--json` 里本地页面单独放在 `local` 列表并附 `local_total`；`artifacts` 和 `total` 仍只计已发布的，但 `--limit` 把本地页面也算在内，所以给了限制时 `artifacts` 里的条数可能变少。

### 把会话交给另一个账号

每个账号的会话各自存放，在一个账号里 `claude --resume` 看不到另一个账号的会话。`handoff` 把一条会话（`.jsonl` 文件以及旁边存放子代理记录和工具输出的同名目录）复制到另一个账号的同一项目目录下：

```sh
# 在账号 work 的 Claude 会话里：
! multi-claude handoff home
# [multi-claude] continue with: cd '/path/to/project' && claude-home --resume 0f3c…
```

- 在 Claude 会话里用 `!` 运行时，复制的是当前账号的当前会话；在普通终端里需要用 `--from` 指定账号，复制当前目录里最新的一条会话。`--session ID` 可指定别的会话。
- 不移动、不删除任何东西，来源账号只读；还在写入的半行不会复制。来源账号之后的新消息不会同步过去。
- 目标里已有内容不同的同一会话时，`handoff` 以退出码 3 停下；加 `--force` 会先把已有的那份改名为 `*.multi-claude-bak.*` 再复制，之前请先关掉目标账号里的这条会话。
- 不复制 `/rewind` 用的快照（`file-history`）和项目记忆。
- 每次复制都记入 `~/.config/multi-claude/handoffs.jsonl`，供 `artifacts` 判断谁发布了什么。记录写不进去时 `handoff` 照样成功，只打印警告。

### 改名与管理 MCP

```sh
multi-claude rename work client-a          # claude-work 变成 claude-client-a；~/.cc/work 不变
multi-claude mcp client-a add --scope user github -- npx -y @modelcontextprotocol/server-github
multi-claude mcp client-a list
```

`rename` 保留账号目录，登录不受影响，路由规则会跟着改名。你自己的别名或脚本里用到旧启动命令名的，需要自行更新。存在改过名的账号时不要降级后执行写命令：旧版本会报冲突，不会改写启动命令。

`mcp` 用该账号的配置目录、代理和额外环境变量运行 `claude mcp ...`，但不带它的固定参数（否则 `--allowedTools` 这类选项会把 `mcp` 子命令吞掉）。服务器配置由 Claude Code 自己写入。希望该账号所有项目都能用的服务器，请加 `--scope user`。

### 以账号身份运行其它命令

```sh
multi-claude run work -- claude --version    # 任意命令，环境与 claude-work 完全相同
multi-claude run work                        # 等同于 claude-work
multi-claude run -- env                      # 不给账号名：用 claude-auto 在这里会选的账号
cd "$(multi-claude path work)"               # 账号目录
multi-claude add client-b --config-from work # 新账号 client-b 复制一份 work 的 settings.json
```

`run` 设置与启动命令相同的 `CLAUDE_CONFIG_DIR`、代理和额外环境变量；第一个 `--` 之后的内容原样运行，退出码与该命令相同。不给命令时运行 `claude`，带上账号的固定参数。不给账号名时按 `claude-auto` 的路由选账号，并在 stderr 上注明选了哪个；没有匹配的路由也没有默认账号时，要求给出账号名。账号目录不存在时 `path` 以 1 退出。

`--config-from` 只复制一次 `settings.json`，之后两份互不影响。新账号里已有内容不同的 `settings.json`，或者这个账号共享了 `settings.json`，都算冲突，不做任何修改。希望所有账号保持一致的设置，请用[共享资源](#共享资源)。

### 按账号打开 VS Code（实验功能）

```sh
multi-claude code work ~/projects/app             # 以 work 账号打开一个独立的 VS Code 窗口
multi-claude code personal . -- --disable-gpu     # -- 之后的参数交给 VS Code
```

VS Code 里的 Claude Code 扩展只认 VS Code 启动时环境中的 `CLAUDE_CONFIG_DIR`，所以从 Dock 打开的 VS Code 总是用 `~/.claude`。`code` 以账号的环境（与 `run` 相同）和独立的用户数据目录 `<root>/.apps/<账号目录名>/vscode` 启动 VS Code。用户数据目录必须分开：否则 VS Code 会把请求转给已经在运行的实例，用的是那个实例的环境。每个账号的实例第一次打开时是 VS Code 的默认设置；扩展装在 `~/.vscode/extensions`，各实例共用。

注意：

- 该账号的实例已在运行时，请求会转给它；之后修改的代理或环境变量，要等它退出后才生效。
- 在这个实例里把扩展设置 `claudeCode.environmentVariables` 中的 `CLAUDE_CONFIG_DIR` 设成别的值，会覆盖账号。
- macOS 上 `code` 命令把整个环境交给 `open --env`，这些值会短暂出现在进程列表里。
- 已在 macOS 上用 VS Code 1.139.1 和 Claude Code 扩展 2.1.286 验证；它依赖未公开的行为，运行时会打印提示。需要 `code` 命令在 `PATH` 上（在 VS Code 里运行 “Shell Command: Install 'code' command in PATH”）。

### 提示语言

提示、帮助和报错默认是英文。`multi-claude lang zh` 把本机之后运行的命令都切成中文，`multi-claude lang en` 切回英文，`multi-claude lang` 显示当前语言和由谁决定。环境变量 `MULTI_CLAUDE_LANG=en` 或 `zh` 优先于这个设置，可只对一条命令或一个终端生效。不跟随系统语言。

以下内容保持英文：表头、状态取值、`--json` 的键名（`doctor --json` 的 `message` 跟随语言，按 `id`、`level` 判断的脚本不受影响）、写进文件的内容（启动命令、shell 配置文件、`config.json`）、`multi-claude` 本身运行不了时启动命令打印的报错，以及启动前网络检查失败提示里的 `network check failed` 字样（方便脚本照旧查找）。

```sh
multi-claude lang zh                       # 以后都用中文
MULTI_CLAUDE_LANG=en multi-claude doctor   # 只这一条命令用英文
multi-claude lang                          # 显示当前语言和来源
```

### 诊断与补全

`multi-claude doctor` 只读检查：配置与未完成的迁移；`claude` 和启动命令目录是否在 `PATH` 中；每个启动命令是否最新、有没有被同名文件遮住；账号目录是否存在、权限是否为 `0700`；默认账号的软链；断开的共享软链；是否有登录；以及 `ANTHROPIC_API_KEY` 这类会覆盖账号登录的变量。每个问题都附修复命令。有错误时退出码为 1；`--json` 输出供脚本使用。

`multi-claude doctor --network` 另外检查每个账号能否经它启动时用的代理（含其 `settings.json` 里 `env` 的设置）连上 `api.anthropic.com` 与 `platform.claude.com`。它分步建立连接，连不上时说明卡在哪一步：代理没开、代理连不出去、域名解析失败、加密连接被掐断、证书无法验证、超时，或 `NO_PROXY` 让账号绕过了代理。Claude Code 不支持的 SOCKS 代理和写错的代理地址直接报出，不去连接；https 代理不检查。每个地址每条代理线路发一次 `HEAD /`（失败时重试一次），不带登录信息或令牌；被 `NO_PROXY` 覆盖的地址直接连接检查。

```sh
multi-claude completion --install          # 按 $SHELL 判断 shell；Windows 上是 PowerShell
multi-claude completion --install bash     # 也可以指明：bash、zsh、fish、powershell
multi-claude completion --uninstall
```

补全覆盖子命令、选项、账号名，以及选项和参数的取值（例如 `netcheck` 的档位、`--clash` 之后的 `on`/`off`、`--shared-exclude` 之后的共享项名）。

`--install` 在 `~/.zshrc`（`$ZDOTDIR/.zshrc`）、`~/.bashrc`（macOS 上是 `~/.bash_profile`）或每个 PowerShell profile 里加一段 `# >>> multi-claude completion >>>` 到 `# <<< multi-claude completion <<<` 之间的设置，fish 则写 `~/.config/fish/completions/multi-claude.fish`。这段设置每次打开终端时现场生成补全（约 0.08 秒；fish 是在第一次补全 `multi-claude` 时生成），所以不论怎样升级都会自动跟上。改动已有文件前先在旁边备份（`.multi-claude-bak.<时间>`）；profile 是符号链接时链接保留。安装脚本会替你执行这一步；执行过 `--uninstall` 之后安装脚本不再加回，直到你再次运行 `--install`。bin 目录还不在 `PATH` 里时，先把它加进 `PATH` 再手动运行 `--install`，或者把 `PATH` 那一行放在这段设置之前。

以前版本保存的补全脚本（`multi-claude completion zsh > ...` 写出的文件、粘贴进配置文件的整段脚本）可以删掉：zsh 和 bash 里这段设置会覆盖它们；PowerShell 里粘贴进 profile 的整段脚本请在运行 `--install` 之前删掉。`multi-claude completion bash|zsh|fish|powershell` 仍然输出补全脚本。

## 迁移 `~/.claude`

默认账号由三部分组成，Claude Code 只有在**未设置** `CLAUDE_CONFIG_DIR` 时才会找到它们：目录 `~/.claude`、文件 `~/.claude.json`，以及（macOS 上）钥匙串条目 `Claude Code-credentials`。macOS 上其它账号的钥匙串条目与 `CLAUDE_CONFIG_DIR` 的路径字符串一一对应，所以不能简单地让默认账号改用新路径。

因此 `multi-claude migrate-default main` 会（不给名称时，用 `~/.claude.json` 里登录账号的邮箱作为名称）：

1. 把 `~/.claude` 移到 `~/.cc/main`（同一文件系统上直接改名；否则复制、逐个文件校验 SHA-256，再把原目录改名为 `~/.claude.multi-claude-bak.<时间戳>`）；
2. 在原处留下软链 `~/.claude -> ~/.cc/main`；
3. 以 *default 身份* 登记 `main`：它的启动命令**不**设置 `CLAUDE_CONFIG_DIR`，所以 `claude-main` 与直接运行的 `claude` 使用同一个目录、同一个 `~/.claude.json` 和同一个登录，与迁移前一致。

`~/.claude.json` 留在原处，所以默认账号的数据分在两个地方，`list` 会注明位置。这个账号只能用 `claude` 或 `claude-main` 启动：`CLAUDE_CONFIG_DIR=~/.cc/main claude` 会去找另一个登录和另一个 `.claude.json`，表现得像一个全新账号。

**迁移前请关闭所有账号的全部 Claude Code 会话。** 不论 `CLAUDE_CONFIG_DIR` 是什么，所有账号都会写 `~/.claude`（IDE 锁、bridge 和状态文件）。请在普通终端里运行，不要在 Claude Code 会话里运行。发现以下情况时 multi-claude 拒绝开始（退出码 4）：

- 有进程在 `~/.claude` 内打开文件、以它为工作目录或从中执行程序；
- 有在你的家目录下运行的 Claude Code 进程，包括后台会话（报错会按每个配置目录给出对应的 `claude daemon stop --any` 命令）；
- 有进程的 `CLAUDE_CONFIG_DIR` 指向 `~/.claude`；
- `~/.claude/ide/` 中有仍然存活的 IDE 扩展锁；
- 安装了后台服务：macOS 上是 `~/Library/LaunchAgents/com.anthropic.claude-daemon.plist`，Linux 上是 `${XDG_CONFIG_HOME:-~/.config}/systemd/user/com.anthropic.claude-daemon.service`（先运行 `claude daemon uninstall`，迁移完成后可再安装）；
- 本工具自身环境里有 `CLAUDE_CODE_CHILD_SESSION`，说明它运行在某个 Claude Code 会话中。如果确认不是（这个变量可能经 screen、tmux 或由 Claude Code 启动的程序继承下来），可以用 `env -u CLAUDE_CODE_CHILD_SESSION multi-claude ...`。

同时请退出 Claude 桌面应用。macOS 上 Apple 自带程序（例如系统自带的 shell）不向其它进程公开环境变量，所以在这类 shell 里导出的 `CLAUDE_CONFIG_DIR` 检测不到；迁移时会输出有多少个进程无法检查。`--skip-process-check` 跳过以上全部检查，风险自负。但它不跳过一项预检：运行 multi-claude 的 shell 里 `CLAUDE_CONFIG_DIR` 指向 `~/.claude` 时，请先 `unset CLAUDE_CONFIG_DIR`。

进度记录在 `~/.config/multi-claude/migrate-journal.json`。迁移中断后重跑同一条命令，会从磁盘上的实际状态继续。迁移未完成期间，其它写命令拒绝执行。

复制模式下不复制 socket 和 FIFO。macOS 上复制模式不保留扩展属性。

### 手工撤销迁移

`multi-claude restore main` 可以撤销迁移：删除软链，把 `~/.cc/main` 移回 `~/.claude`，并注销这个账号（删除它的启动命令；目录里的共享软链保留）。它和 `migrate-default` 一样检查是否有 Claude Code 会话在运行（`--skip-process-check` 跳过），中断后可以重跑。路由仍在使用这个账号、`~/.claude` 指向别处、或两个目录不在同一文件系统时，它拒绝执行，不做任何修改。手工做的话，步骤如下：

```sh
rm ~/.claude                     # 删除软链（只删软链）
mv ~/.cc/main ~/.claude          # 把数据移回来
multi-claude remove main         # 注销账号
```

其它都不用改：登录和 `~/.claude.json` 从未被动过。复制模式下用了 `--keep-backup` 时，原目录保留在 `~/.claude.multi-claude-bak.<时间戳>`。

迁移报错停下、想放弃时：报错信息会写明完整数据在哪里，把它移回 `~/.claude`，再删除 `~/.config/multi-claude/migrate-journal.json`。

## 常见问题

### 怎么升级 multi-claude？

用 pipx 安装的，运行 `pipx upgrade multi-claude-cli`；用 Homebrew 安装的，运行 `brew upgrade multi-claude`；用 `multi-claude completion --install` 装的 Tab 补全会自动跟上。否则重新运行安装脚本：`curl -fsSL https://raw.githubusercontent.com/jakoes-wu/multi-claude/main/install.sh | sh`，或在更新后的克隆目录里运行 `./install.sh`。它只替换工具本身，配置、账号和启动命令都保留。新版本改变了启动命令的内容时，`multi-claude doctor` 会报告启动命令已过期，运行 `multi-claude apply` 即可重写。

### 直接运行 `claude` 用的是哪个账号？

和以前一样，用 `~/.claude`：multi-claude 不会改变它。[迁移 `~/.claude`](#迁移-claude) 之后就是迁移出来的那个账号。想按目录自动选账号，用 `claude-auto`，见[按目录选账号](#按目录选账号)。

没有“切换直接运行 `claude` 所用账号”的命令。除了 `~/.claude`，直接运行的 `claude` 还会读钥匙串里的登录（macOS）和 `~/.claude.json`，这两样都不会跟着切换，结果是两个账号的东西混在一起。请用各账号的启动命令（如 `claude-work`），或者 `multi-claude route --default work` 后运行 `claude-auto`。

### 某条会话是在哪个账号、哪个目录下开的？

`multi-claude sessions --grep 文字` 在所有账号的会话里按名称、目录和会话 ID 查找，加 `--cmd` 再给出每条匹配会话的续聊命令。见[查找会话](#查找会话)。

### 怎么把对话交给另一个账号继续？

在 Claude 会话里运行 `! multi-claude handoff 另一个账号`，再在新终端里运行它打印出的命令。见[把会话交给另一个账号](#把会话交给另一个账号)。

### 为什么 `usage` 显示的数字是旧的？

默认情况下，数字来自 Claude Code 写在 `.claude.json` 里的缓存，可能已经过了好几个小时。运行 `multi-claude statusline install 文件` 后，每个新会话都会从状态栏记录最新的数字，见[用量](#用量)。

### 怎么让所有账号共用 skills 和 `CLAUDE.md`？

`multi-claude set 名称 --shared` 会从 `~/.claude-shared`（或你设置的共享目录）链接过来。见[共享资源](#共享资源)。

### multi-claude 会读取或复制我的登录信息吗？

它从不复制、导出、上传或备份登录信息。只有一个命令会动它：`list` 取各账号的访问令牌，向 Anthropic 查询套餐；访问令牌过期时先续期，并把新令牌存回原处（见[套餐与付款渠道](#套餐与付款渠道)）。令牌只留在内存里，只发往 Anthropic。`list --no-refresh` 不写入，`list --offline` 不读取。其余命令只查询登录是否存在。`migrate-default` 和 `restore` 会整体搬动账号目录；Linux 上凭据文件就在目录里，会随目录一起移动（复制模式下随整个目录一起复制、校验，然后删除原目录，除非加了 `--keep-backup`），内容同样不会被打开。macOS 上登录与账号目录的路径绑定，所以 `rename` 不会改动目录。

## 参考

### 命令

每个命令的 `--help` 末尾都列有可直接照抄的示例，覆盖该命令的选项，例如 `multi-claude route --help`。

| 命令 | 作用 |
| ---- | ---- |
| `multi-claude init [--root DIR] [--bin-dir DIR] [--shared-dir DIR] [--shared-items A,B]` | 创建或修改全局设置 |
| `multi-claude migrate-default [名称] [--copy] [--keep-backup] [--proxy P] [--skip-process-check]` | 把 `~/.claude` 变成一个账号；不给名称时用其登录邮箱 |
| `multi-claude restore 名称 [--skip-process-check] [--dry-run]` | 撤销 `migrate-default`：把账号移回 `~/.claude` 并注销，登录保持不变 |
| `multi-claude export 名称 文件` | 把账号的设置、`CLAUDE.md`、agents、commands、skills、output styles 和 MCP 服务器写进文件；不含登录与会话 |
| `multi-claude import 文件 名称 [--force] [--dry-run]` | 把这样的文件导入已有账号；有冲突时拒绝，除非加 `--force`（会先备份） |
| `multi-claude add 名称 [--proxy P] [--shared [目录] \| --no-shared] [--adopt] [--shared-exclude 项] [--shared-include 项] [--renews 日期\|off] [--config-from 其它账号]` | 新增账号、登记已有目录或修改其选项；`--config-from` 从另一个账号复制一次 `settings.json`；`--renews` 记录续费日（见[续费日](#续费日)）；`--shared 目录` 同时把它设为所有账号的共享目录（默认 `~/.claude-shared`）；`--shared-exclude` 让这个账号不共享某一项，`--shared-include` 撤销 |
| `multi-claude set 名称 [--proxy P] [--shared [目录] \| --no-shared] [--shared-exclude 项] [--shared-include 项] [--renews 日期\|off]` | 修改已有账号，选项同 `add`（没有 `--adopt`）；账号未登记时返回 1 |
| `multi-claude proxy 名称 端口\|URL\|off\|inherit` | 设置账号代理 |
| `multi-claude netcheck 名称 [off\|basic\|strict] [--country 国家代码] [--clash on\|off] [--clash-tun on\|off] [--clash-global on\|off]` | 设置账号的[启动前网络检查](#启动前网络检查)；只给名称时显示设置并立即检查 |
| `multi-claude clash-api [地址\|auto\|off] [--secret-stdin]` | 显示或设置 `netcheck` 的 Clash 检查所用的 Clash / mihomo 控制接口；`auto` 自动查找正在运行的那个 |
| `multi-claude env (名称 \| --defaults) [K=V ...] [--unset K ...]` | 设置或删除额外环境变量 |
| `multi-claude args (名称 \| --defaults) -- [参数 ...]` | 整体替换固定参数；`--` 后面为空表示清空 |
| `multi-claude remove 名称` | 注销账号并删除其启动命令。**账号目录和登录都会保留** |
| `multi-claude apply [-f 文件]` | 按配置（或 `文件`）收敛全部账号 |
| `multi-claude list [--verbose \| --json \| --names] [--no-refresh] [--offline]` | 列出账号、启动命令、登录状态，以及向 Anthropic 查询到的套餐与付款渠道；`--json` 额外包含用量，供脚本使用；`--names` 只输出名称；`--no-refresh` 不续期过期的访问令牌（不写登录信息）；`--offline` 跳过套餐查询（不读令牌、不联网）；填过续费日时多一列 `RENEWS`（`--json` 中为 `renews` 键）；查套餐时还显示登录到期日 `LOGIN ENDS`（`--json` 中为 `login_ends` 键） |
| `multi-claude usage [名称] [--json]` | 显示各账号最近一次已知的 5 小时 / 7 天用量 |
| `multi-claude usage --history [名称] [--days N] [--by day\|model] [--json]` | 按天或按模型统计本机会话记录里的 token 用量（默认 7 天） |
| `multi-claude doctor [--json] [--verbose] [--network]` | 检查配置、启动命令、账号目录、共享软链、登录与环境变量；`--network` 另查每个账号到 Anthropic 的连接 |
| `multi-claude route 目录 名称`、`route 目录 --remove`、`route --default 名称`、`route --no-default` | 为 `claude-auto` 设置按目录选账号的规则 |
| `multi-claude which [目录]` | 显示 `claude-auto` 在该目录（默认当前目录）会用哪个账号 |
| `multi-claude rename 旧名 新名` | 给账号及其启动命令改名，目录与登录不变 |
| `multi-claude login 名称 [参数 ...]` | 登录该账号（以它的身份运行 `claude auth login 参数 ...`；账号名形如邮箱时会用 `--email` 预填） |
| `multi-claude mcp 名称 [参数 ...]` | 以该账号的身份运行 `claude mcp 参数 ...` |
| `multi-claude run [名称] [-- 命令 ...]` | 以启动命令的环境运行命令（默认运行带固定参数的 `claude`）；不给名称时用 `claude-auto` 会选的账号 |
| `multi-claude path 名称` | 打印账号目录 |
| `multi-claude code 名称 [路径] [-- 参数 ...]` | 以账号环境打开一个独立的 VS Code 实例（实验功能） |
| `multi-claude handoff 目标 [--from 名称] [--session ID] [--force]` | 把一条会话复制到另一个账号，并打印在那边续聊的命令 |
| `multi-claude sessions [名称] [--grep 文字] [--limit N] [--cmd] [--json]` | 列出所有账号、所有目录下的会话，最近更新的在前；加 `--cmd` 再附续聊命令；也可写成 `conversations` |
| `multi-claude artifacts [名称] [--grep 文字] [--limit N] [--path] [--cmd] [--no-local] [--json]` | 列出所有账号的会话里发布过的 artifact，最近的在前，并标出所属账号；`--path` 附本地源文件，`--cmd` 附续聊命令。登记过的本地清单里的页面一并列出，`--no-local` 时不列 |
| `multi-claude artifacts --add-index 文件 \| --remove-index 文件 \| --indexes` | 登记、撤销或查看 `artifacts` 要列出页面的本地清单 |
| `multi-claude statusline install\|uninstall 文件` | 包装设置文件里的 statusLine 命令，让 `usage` 拿到更新的数值；或还原它 |
| `multi-claude lang [en\|zh]` | 显示或设置提示语言（见[提示语言](#提示语言)） |
| `multi-claude completion --install\|--uninstall [SHELL]` | 往 shell 配置文件加上 Tab 补全（升级后自动跟上），或删掉 |
| `multi-claude completion bash\|zsh\|fish\|powershell` | 输出 shell 补全脚本 |

所有写命令都支持 `--dry-run`，并且只输出有变化的项；加 `--verbose` 会同时列出已是最新的项。不带参数运行 `multi-claude` 会显示上手说明或账号列表。`env`、`args`、`proxy` 和 `usage 名称` 对未登记的账号返回 1。

### 默认位置

| 项目 | 默认值 |
| ---- | ---- |
| 账号目录 | `~/.cc/<名称>` |
| 启动命令 | `~/.local/bin/claude-<名称>` |
| 配置文件 | `~/.config/multi-claude/config.json`（设置了 `XDG_CONFIG_HOME` 时以它为准）；Windows 上是 `%APPDATA%\multi-claude\config.json` |

账号名可以包含字母、数字和 `._@+-`，必须以字母或数字开头，不区分大小写（`Work` 与 `work` 是同一个账号），可以直接用邮箱。根目录下以 `.` 开头的条目不会被当成账号。

### 用 `apply` 声明式配置

参见 [`examples/config.example.json`](examples/config.example.json)：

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
# 或在新机器上一步完成：
./install.sh --config accounts.json
```

`apply -f` 用文件内容替换整个配置。文件中没有的账号会被注销（目录保留）。只要有冲突，就什么都不写。

`identity` 是工具内部状态，只能由 `migrate-default` 改变。已登记账号在文件里写的 `identity` 一律忽略。尚未登记、但写了 `"identity": "default"` 的账号会被跳过并给出提示：请在那台机器上运行 `multi-claude migrate-default <名称>`，再重新设置它的代理、环境变量、参数和共享。引用该账号的路由（含默认账号）也会一并跳过并逐条提示，之后用 `multi-claude route` 重新设置。

### 登录与账号路径

macOS 上，用 `add` 建立的账号，其登录存放在钥匙串里、名称由账号路径计算得出（`list --verbose` 可以看到）。所以 multi-claude 从不改变已登记账号的路径：

- 已有账号时修改根目录：冲突；
- `rename 旧名 新名` 只改账号名与启动命令名，目录不变，所以登录不受影响（`list --verbose` 显示实际目录）；只改大小写的改名不支持，账号名也不能等于另一个账号的目录；
- 已有启动命令里的账号路径会被改成另一个值（例如配置目录和启动命令目录写的是绝对路径，而 `HOME` 变了）：冲突；
- 在大小写不敏感的文件系统上，磁盘上的目录是 `Work`，却执行 `add work`：冲突，请用 `Work` 登记。

用 `add` 登记已有目录时，multi-claude 会只读地检查这个路径下是否有登录记录，没有时给出警告。如果以前用另一种路径写法（例如经过软链）登录过，请保持同一写法。

#### 手工搬动账号目录

自己搬动账号目录后，它的启动命令会报“账号目录不存在”。macOS 上需要在新路径重新 `/login`。旧的钥匙串条目可以用 `security delete-generic-password -s 'Claude Code-credentials-<旧后缀>'` 删除（搬动前用 `list --verbose` 记下名称）。Linux 上登录是目录里的 `.credentials.json`，会随目录一起移动。

### 退出码

| 退出码 | 含义 |
| ---- | ---- |
| 0 | 成功，或已是目标状态 |
| 1 | 运行错误（读写失败、配置文件不合法、校验失败、另一条命令持有锁、账号未登记） |
| 2 | 命令行参数不合法 |
| 3 | 与不归 multi-claude 管理的文件冲突，或改动会让登录失效；未做任何修改 |
| 4 | 要迁移或恢复的目录正被占用 |
| 5 | 启动前网络检查不通过，未启动任何程序（`claude-<名称>`、`claude-auto`、`run`、`login`、`code`、`netcheck 名称`） |

## 卸载

```sh
./install.sh --uninstall
```

只删除工具本身。配置、账号目录（包括 `code` 在 `<root>/.apps` 下建的 VS Code 数据）、登录和 `claude-<名称>` 启动命令都会保留；启动命令不依赖 multi-claude，可以继续使用。包装过状态栏的，先运行 `multi-claude statusline uninstall 文件`。

## 参与贡献

参见 [CONTRIBUTING.md](CONTRIBUTING.md)。运行测试：

```sh
python3 -m unittest discover -s tests -t tests
```

## 许可证

[MIT](LICENSE)
