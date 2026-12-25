# multi-claude 升级路线

> 2026-10-02：v0.2–v0.4 三组全部完成，随 v0.2.0、v0.2.1 发布；降低上手门槛的三批改进随 v0.3.0 发布（§2.4）。各项的设计见对应的 `docs/feature/` 文档。

## 1. 原则

- 不复制、不导出凭据（钥匙串条目、`.credentials.json`、OAuth 令牌）。唯一的读取是 `list` 用访问令牌向服务端查询套餐（2026-10-11 起，见 `docs/feature/feature-live-plan.md`；`list --offline` 不读）；唯一的写入是 `list` 在访问令牌过期时刷新并写回（见 `docs/feature/feature-token-refresh.md`；`list --no-refresh` 不写）。
- 不写 Claude Code 自己管理的文件（`.claude.json`、钥匙串）。需要改变 Claude 的行为时，优先用启动参数和环境变量。
- 每项都保持幂等、可 `--dry-run`、可回滚。

以下做法与这些原则冲突，不做：

| 做法 | 理由 |
| ---- | ---- |
| 在同一个 `~/.claude` 里切换凭据 | 会影响所有正在运行的会话，还要和 Claude 的令牌刷新抢锁，与本项目多账号并行的模型相反 |
| 复制、导出凭据，或把凭据读出后写到别处 | 违反上面的凭据原则 |
| 自行刷新 OAuth 令牌 | 会与 Claude Code 本体争抢刷新，可能导致刷新令牌轮换失效 |
| 额度用尽时自动轮换账号 | 依赖读写凭据；用轮换账号规避用量限制违反使用政策 |
| 伪装 Claude Code 的请求特征 | 刻意规避服务端识别 |
| 运行远程脚本、把凭据上传到云端 | 安全风险 |
| 安装时静默写入权限放行规则 | 改动用户的安全设置且不告知 |

## 2. 路线与完成情况

§2.1–§2.3 的“v0.2 / v0.3 / v0.4”是规划时的分组，不是版本号：三组全部随 v0.2.0、v0.2.1 发布。实际版本号见各表的“发布”列。

### 2.1 v0.2：可见性与诊断

| 项 | 实现 | 设计文档 | 发布 |
| ---- | ---- | ---- | ---- |
| 用量 | `usage` 命令；`list --json` 带用量；只读 `.claude.json` 的用量缓存 | `feature-visibility-diagnostics.md` | v0.2.0（PR #4） |
| 诊断 | `doctor`，只读，`--json`，有错误时退出 1 | 同上 | v0.2.0（PR #4） |
| 网络自检 | `doctor --network`：按每个账号的代理分步连 `api.anthropic.com`、`platform.claude.com`，报告卡在哪一步 | `feature-network-check.md` | v0.16.0（PR #59） |
| 启动前网络检查 | `netcheck NAME off\|basic\|strict`、Clash TUN / 全局两项检查、`clash-api ADDRESS\|auto\|off`；不通过时各启动入口退出 5 | `feature-launch-gate.md` | v0.17.0（PR #61） |
| 补全参数取值 | 四种 shell 补全选项与参数的取值：`netcheck --clash*` 的 on/off、`usage --by` 的 day/model、`--shared-exclude/--shared-include` 的共享项名；argparse `choices` 自动读取 | `feature-completion-values.md` | v0.18.0（PR #63） |
| 安装后自动装补全 | `completion --install/--uninstall` 在 shell 配置文件里加带标记的块，每次开终端现场生成补全，升级后自动跟上；`install.sh` 默认执行（`--no-completion` 关闭），卸载时删除 | `feature-auto-completion.md` | v0.19.0（PR #65） |
| 列出本机交互页 | `artifacts --add-index/--remove-index/--indexes` 登记本地清单，本机页面与已发布 artifact 同表按时间列出（`--no-local` 隐藏，JSON 加 `local`/`local_total`）；`apply -f` 保留本机登记 | `feature-local-artifacts.md` | v0.20.0（PR #68） |
| artifacts 扫描缓存 | `artifacts` 在状态目录存扫描缓存（0600），第二次起每个会话文件只读新增部分；文件被替换、截短或改写时整份重读 | `feature-artifacts-cache.md` | v0.21.0（PR #70） |
| list 显示登录到期日 | `list` 加 `LOGIN ENDS` 列与 `--json` 的 `login_ends`，取登录信息里的 `refreshTokenExpiresAt`（与 `claude auth status` 的 `loginExpiresAt` 相同），不多联网；剩 10 天内或已到期时 stderr 提醒重新登录；续期后重读以显示新日期 | `feature-login-expiry.md` | v0.22.0（PR #72） |
| 查国家断线重试一次 | strict 启动前检查查出口国家时，连接被对方中途断开（含代理回 502/503/504）立即重试一次；超时、国家不符、证书错误仍立即失败；`netcheck NAME` 显示第一次失败原因 | `feature-netgate-retry.md` | v0.22.1（PR #74） |
| 启动被拒提示改可读 | strict 启动前检查失败时，首行直说 Claude Code 没有启动及原因，按失败类别给可能原因与修法和 `netcheck NAME` 诊断命令；检查项改用好懂的名字，开着 Clash TUN 时不再写 direct；原始报错只留异常类名；跳过一次标“不建议”；`netcheck NAME` 输出同步 | `feature-netgate-readable.md` | v0.23.0（PR #76） |
| 提示可切中文 | 提示、帮助、报错可切中文（`multi-claude lang` / `MULTI_CLAUDE_LANG`，默认英文、不跟随系统语言）；帮助与网络检查失败提示按显示宽度对齐；表头、状态取值、`--json` 键名、写进文件的内容保持英文 | `feature-i18n-zh.md` | v0.24.0（PR #79） |
| 续聊命令进对目录 | 会话中途换过目录时，`sessions --cmd`、`artifacts --cmd` 进入会话记录所在的目录；同一账号里的多份记录标出最新与旧副本（`NOTE` 列），`--json` 加 `start_directory`、`copy`、`size` | `fix-sessions-resume-dir.md` | v0.25.0（PR #81） |
| 补全与 JSON | `completion bash/zsh/fish`；`list --json`、`list --names` | 同上 | v0.2.0（PR #4） |
| 清除鉴权覆盖变量 | 启动命令默认 `unset` 四个鉴权变量 | 同上 | v0.2.0（PR #4） |

### 2.2 v0.3：日常便利

| 项 | 实现 | 设计文档 | 发布 |
| ---- | ---- | ---- | ---- |
| 按目录选账号 | 路由规则 + 生成的 `claude-auto` 入口；`route`、`which`；不装 cd 钩子 | `feature-directory-routing.md` | v0.2.0（PR #5） |
| 改名不动目录 | 账号新增 `dir` 字段；`rename` 只改账号名与启动命令名 | `feature-rename-mcp.md` | v0.2.0（PR #6） |
| 按账号管理 MCP | `mcp NAME ...` 以该账号的身份运行 `claude mcp`，不写 `.claude.json` | 同上 | v0.2.0（PR #6） |

### 2.3 v0.4：进阶

| 项 | 实现 | 设计文档 | 发布 |
| ---- | ---- | ---- | ---- |
| 状态栏实时用量 | `statusline install/uninstall` 包装现有 statusLine；钩子记录 `rate_limits` 快照，`usage` 取较新的一份 | `feature-statusline-usage.md` | v0.2.0（PR #7） |
| 钩子提速 | 先 exec 原命令、采集放到后台进程；安装脚本遇到版本管理器的 shim 时写入真实解释器 | `feature-hook-latency.md` | v0.2.1（PR #11） |
| 会话交接 | `handoff TARGET`：把一条会话复制到另一个账号，打印续聊命令 | `feature-session-handoff.md` | v0.2.0（PR #8） |
| 共享项按账号退出 | `add --shared-exclude/--shared-include`；禁止共享账号私有状态 | `feature-shared-exclude.md` | v0.2.0（PR #9） |

### 2.4 降低上手门槛

| 项 | 实现 | 设计文档 | 发布 |
| ---- | ---- | ---- | ---- |
| 第一批 | 无参数时的上手说明或账号表；拼错命令的建议；`login`；`add` 后的下一步提示；代理报错可读；写命令只打印变化 | `feature-easier-onboarding.md` | v0.3.0（PR #15） |
| 第二批 | 帮助分组与示例；`list` 简表（`--verbose` 为完整输出）；按 shell 给出 PATH 命令；README 重排 | `feature-clearer-help.md` | v0.3.0（PR #16） |
| 第三批 | `set` 命令；`--shared [DIR]` 与默认 `~/.claude-shared`；空共享目录提示 | `feature-set-command.md` | v0.3.0（PR #17） |
| 小改进 | 本文档补 v0.3.0；包装状态栏后提示新开会话；账号名写在选项后面时的报错 | `feature-usability-fixes.md` | v0.3.1（PR #19） |
| 子命令帮助示例 | 每个子命令的 `--help` 末尾都有覆盖全部选项的示例 | `feature-help-examples.md` | v0.14.0（PR #53） |

### 2.5 常用命令（v0.5.0）

| 项 | 实现 | 设计文档 | 发布 |
| ---- | ---- | ---- | ---- |
| 以账号身份运行 | `run [NAME] [-- COMMAND ...]`、`path NAME` | `feature-everyday-commands.md` | v0.5.0（PR #26） |
| 撤销迁移 | `restore NAME`：按实际状态续跑，登录不变 | 同上 | v0.5.0（PR #26） |
| 两处便利 | `migrate-default` 名称可省（取登录邮箱）；`add --config-from` 复制 `settings.json` | 同上 | v0.5.0（PR #26） |

### 2.6 按账号打开 VS Code（v0.6.0）

| 项 | 实现 | 设计文档 | 发布 |
| ---- | ---- | ---- | ---- |
| `code NAME [PATH]` | 以账号环境与独立的用户数据目录启动 VS Code；扩展按该账号的 `CLAUDE_CONFIG_DIR` 工作（已实测） | `feature-vscode-launch.md` | v0.6.0（PR #28） |

### 2.7 本地用量历史（v0.7.0）

| 项 | 实现 | 设计文档 | 发布 |
| ---- | ---- | ---- | ---- |
| token 用量历史 | `usage --history`：只读扫描本机会话记录，按回复 ID 去重，按天或模型汇总 | `feature-usage-history.md` | v0.7.0（PR #32） |
| 最近使用时间 | `list` 的 `LAST USED` | 同上 | v0.7.0（PR #32） |
| 安装提示 | 找不到 claude 时给出官方安装命令 | 同上 | v0.7.0（PR #32） |

### 2.8 配置导出与导入（v0.8.0）

| 项 | 实现 | 设计文档 | 发布 |
| ---- | ---- | ---- | ---- |
| 不含凭据的配置包 | `export` / `import`：白名单条目 + `mcpServers`；冲突默认拒绝，`--force` 先备份 | `feature-config-bundle.md` | v0.8.0（PR #34） |
| 共用 MCP、插件、设置 | README 写法：`--mcp-config`、`--settings`、`CLAUDE_CODE_PLUGIN_CACHE_DIR` | 同上 | v0.8.0（PR #34） |

### 2.9 套餐与付款渠道（v0.9.0）

| 项 | 实现 | 设计文档 | 发布 |
| ---- | ---- | ---- | ---- |
| list 的 PLAN、BILLING 两列 | 用各账号的访问令牌向服务端实时查询，走该账号的代理；`list --offline` 不查 | `feature-live-plan.md` | v0.9.0（PR #37） |
| 过期令牌自动刷新 | 访问令牌过期时按 Claude Code 的方式刷新并写回；没刷新成显示 `token expired`；`list --no-refresh` 不写 | `feature-token-refresh.md`、`fix-lock-owner-stamp.md` | v0.9.1（PR #39）；ext4 上锁归属误判修复 v0.12.1（PR #49） |
| list 的 RENEWS 列（手填续费日） | 服务端接口没有续费日，`add` / `set --renews YYYY-MM-DD\|off` 照商店订阅页手填；`list` 显示剩余天数，已过期在 stderr 提醒；`--json` 带 `renews`；`set` / `add` / `list --help` 附示例 | `feature-renewal-date.md` | v0.13.0（PR #51） |

### 2.10 查找会话

| 项 | 实现 | 设计文档 | 发布 |
| ---- | ---- | ---- | ---- |
| 跨账号、跨目录的会话列表 | `sessions [NAME]`（别名 `conversations`）：只读列出各账号各目录的会话，加 `--cmd` 附续聊命令（v0.10.0 时默认就附），含未迁移的 `~/.claude` | `feature-session-list.md`、`feature-sessions-cmd-column.md` | v0.10.0（PR #41）；排版与 `--cmd` v0.11.0（PR #43）；`--cmd` 不再显示 SESSION ID 列：v0.11.1（PR #45） |
| 跨账号查 artifact 的归属与源文件 | `artifacts [NAME]`：离线扫描各账号会话记录里的发布，列出标题、所属账号、发布时间、URL，`--path` 附本地源文件，`--cmd` 附续聊命令；`handoff` 写交接记录供归属判定 | `feature-artifact-list.md` | v0.12.0（PR #47）；`--online` 联网核对：未排期 |
| 原生 Windows 支持 | pipx 安装；`.cmd` 启动命令与 `claude-auto`；目录联接共享；`migrate-default` / `restore`；状态栏包装、PowerShell 补全 | `feature-windows-support.md` | v0.15.0（PR #56） |

## 3. 待定（未排期）

- `use NAME`（切换 `~/.claude` 指向的账号）：**不做**（用户 2026-10-03 决定）。直接运行 `claude` 时钥匙串登录（macOS）、`~/.claude.json` 与 default 账号启动命令的指向检查都不跟着 `~/.claude` 走，切换后会混用两个账号的状态；改用各账号的启动命令，或 `route --default NAME` 加 `claude-auto`。见 `feature-everyday-commands.md` §6、§10。

- TUI 选择器、菜单栏：可以基于 `list --json` 由外部工具实现。
- VS Code `processWrapper` 入口：配合 `claude-auto`，让从图形界面启动的 IDE 也能按项目选账号；需要先确认 VS Code 扩展的配置项。
- 非凭据备份：导出 settings、skills、项目记忆。
- 新账号预填 `.claude.json` 白名单项，跳过首次引导。
