# 提示文字可切换为中文

> 2026-12-18 注记：方案已定（设计评审 7 轮收敛：第 7 轮 0 高 0 中），代码待落地。
>
> 2026-12-19 落地注记：设计评审 7 轮收敛，代码评审 2 轮（第 8、9 轮）可合并；已随 v0.24.0 发布（PR #79 合入 main `170b016`）。取语言与 `_()` / `_n()` 在 `src/multi_claude/i18n.py`，对照表 `src/multi_claude/zh.py`（`ZH` 916 条、`ZH_ARGPARSE` 43 条），`lang` 命令为 `cli.py` 的 `cmd_lang`，`i18n.setup()` 在 `cli.main` 的钩子分支之后；失败提示按显示宽度对齐在 `launchgate.py` 的 `failure_text` / `_short_row`。与 §4 的出入：`tests/test_packaging.py` 不导入 `multi_claude`，未加 `import helpers`；`platform.LINK_PERMISSION_HINT` 改为函数 `link_permission_hint()`（顶层不得调 `_()`），`shared.py` 同步改调用。

## 1. 背景

multi-claude 所有面向用户的文字（报错、警告、命令输出、`--help` 说明、启动前网络检查的失败提示等）目前只有英文。用户要求加中文：默认仍是英文，可用设置项或环境变量切成中文，并且这次把面向用户的提示全部翻完（2026-12-18 用户选定“一次全部翻完”“设置项 + 环境变量，默认英文”）。

现状（origin/main `c4cbbe7`，v0.23.0）：

- 源码 `src/multi_claude/` 共 34 个模块（`ls src/multi_claude/*.py | wc -l`）。按语法树统计，除文档字符串外、含字母且含空格的字符串常量共 1342 个（`cli.py` 649、`launchgate.py` 123、`config.py` 86、`migrate.py` 67、`completion.py` 57、`bundle.py` 48，其余分散）；其中写进文件的脚本与标记、JSON 键、正则等不翻，翻译对象估计约 1000 条，以实施时的抽取结果为准。
- f-string 0 处（语法树 `ast.JoinedStr` 计数）；没有 `%` 格式化；拼接写法有 `"...".format()`、`+`、条件表达式、相邻字面量。
- 输出入口：`actions.py:51` `info`、`:55` `warn`、`:59` `error`（加 `[multi-claude]` 前缀与 `warning` / `error phase=...` 标签）；直接 `print`；约 20 处 `sys.stderr.write`（`cli.py:1379` 等、`hook.py:34` 等、`netcheck.py:134`、`_entry.py:37`、`__main__.py:14`）；包装函数 `_find_note`（`cli.py:1682`）、`_print_stderr`（`launchgate.py:463`）；先返回或收集字符串再输出的函数（`_unknown_command` `cli.py:1818`、`item_label` `launchgate.py:316`、`failure_text` `:279`、`clashfind.py:125` 的 `notes`）。错误多以 11 个自定义异常抛出，在 `cli.py:705` `main` 里转成 `error(...)`。没有 `input()` 交互确认（`cli.py:1704` 只从标准输入读 secret）。
- 参考实现：agent-net-guard 的 `MSGS` 表（每条提示起键名，表里放英、中两句），语言按“环境变量 > 用户文件 > 英文”取，取中文失败退回英文。

## 2. 目标 / 非目标

目标：

1. 面向用户的文字全部有中文：报错、警告、普通输出、`--help`（含 argparse 自带的标题与报错）、启动前网络检查的失败提示与 `netcheck` 诊断、`doctor` 检查说明、`clash-api auto` 的候选说明。
2. 语言切换：新命令 `multi-claude lang [en|zh]` 写入设置；环境变量 `MULTI_CLAUDE_LANG=en|zh` 临时覆盖；都没有时英文。不跟随系统语言。
3. 英文输出逐字不变：默认语言下现有测试断言不改即通过。

非目标：

- 不跟随系统 `LANG` / `LC_*` 自动切换（用户定）。
- 不翻“机器读”的东西：`--json` 的键名与代码字段（`status`、`reason` 码、`level`、`id`）；表格表头与格子里的状态取值（如 `LOGIN`、`keychain`、`token expired`、`list` 的问题列 `directory missing` / `launcher stale` / `not logged in`，`cli.py:2399` `_status_cell`）；命令名、选项名、环境变量名、路径、账号名、退出码。
- 不翻写进文件的内容：启动命令脚本（`launcher.py`，含 4 句兜底报错，§5.1.8）、shell 配置标记块与补全脚本（`shellrc.py`、`completion.py`）、迁移记录、交接记录、各类缓存与状态文件。
- 不改判定、退出码、输出结构，只替换文字；唯一例外是 §5.1.6 对齐方式与 §5.1.7 复数写法的等价改写。
- 前缀与级别词保持英文：`[multi-claude]`、`multi-claude:`、`warning`、`error phase=...`，以及 argparse 的 `%(prog)s: error: %(message)s` 里的 `error:`。
- 失败提示首行的 `network check failed` 保持英文子串（README 约定，§5.1.5）。

## 3. 假设与约束

- Python 3.8+ 标准库，不引入 `.mo` 编译（安装是复制源码，无构建步骤）。
- 语言在进程内只取一次（首次调用 `_()` 时，通常在模块导入期），运行中改设置下次运行生效。模块级常量在导入时就按该语言翻好，这与“只取一次”一致。
- argparse 在 3.8–3.13 都是模块级 `from gettext import gettext as _, ngettext`，调用时按模块全局名查找，替换模块属性即可接管。已核：3.8.20 `argparse.py:92`（`~/.local/share/uv/python/cpython-3.8.20-macos-aarch64-none`）、3.10.16 `:92`、3.11.9 `:94`、3.12.11 `:94`（uv 同目录）、3.13.4 `:92`。帮助标题与默认 help 在构造解析器时取值（3.13 `argparse.py:1800-1801`、`:1816`），`setup()` 在 `build_parser()`（`cli.py:743`）之前，能接管。3.14 及以后若改写法，接管不到就是英文，不报错。

## 4. 涉及模块

| 区域 | 行号锚点（origin/main `c4cbbe7`） | 改动类型 | 改动点 |
| ---- | ---- | ---- | ---- |
| `src/multi_claude/i18n.py` | 新文件 | 新增 | 语言解析、`_()` / `_n()`、`display_width()` / `pad()` / `wrap()`、argparse 接管与复原、输出流防乱码、测试用 `set_lang()` / `reset()` |
| `src/multi_claude/zh.py` | 新文件 | 新增 | `ZH`（本仓库文字）与 `ZH_ARGPARSE`（argparse 自带文字）两张对照表、词表注释 |
| `src/multi_claude/cli.py` | `:47` `COMMAND_GROUPS`、`:99` `_help_epilog`、`:125` 折行、`:207` 帮助示例表、`:330` `build_parser`、`:705` `main`、`:1566` 诊断对齐、`:2278` / `:2630` 复数、`:3158` `_display_width` 及全部提示 | 修改 | 新增 `lang` 子命令；`main` 调 `i18n.setup()`；提示套 `_()`；`_display_width` 迁到 `i18n` 并在原处改为引用；对齐与折行改按显示宽度 |
| `src/multi_claude/launchgate.py` | `:99` `CheckFailure`、`:279`–`:307` `failure_text`、`:292` 对齐、`:311` / `:313` 常量、`:316` `item_label`、`:349` `hint_lines`、`:463` `_print_stderr`、`:768` / `:780` Clash 消息 | 修改 | 提示套 `_()`；`failure_text` 标签改“（标签, 正文）”列表按显示宽度对齐；前缀移出模板 |
| `src/multi_claude/clashfind.py` | `:125`–`:144` | 修改 | 说明文字套 `_()`；`_describe` 拆分逻辑不变，依赖 §5.1.5 的模板约束 |
| `src/multi_claude/netcheck.py` | `:134` 及各说明 | 修改 | 提示套 `_()`；`account(s)` 改 `_n()` |
| `src/multi_claude/config.py`、`migrate.py`、`bundle.py`、`platform.py`、`restore.py`、`accounts.py`、`doctor.py`、`sessions.py`、`artifacts.py`、`plan.py`、`shellrc.py`、`statusline.py`、`completion.py`、`lock.py`、`fsutil.py` 等 | 各模块的提示字面量 | 修改 | 提示套 `_()`（写文件的内容不动） |
| `src/multi_claude/actions.py` | `:51`–`:66` | 不改 | 前缀与级别词英文；正文由调用方翻译 |
| `src/multi_claude/launcher.py` | `:181`、`:195`、`:215`、`:231` | 不改 | 脚本里的兜底报错保持英文 |
| `src/multi_claude/hook.py` | `:34`、`:56`、`:116`、`:125` | 不改 | stderr 输出只进 Claude 的调试日志（`hook.py:31`），保持英文；整函数白名单 |
| `tests/test_i18n.py` | 新文件 | 新增 | §8 的检查与冒烟 |
| `tests/helpers.py` | 文件顶部 import 区 | 修改 | 导入时 `os.environ["MULTI_CLAUDE_LANG"] = "en"`，进程内测试固定英文 |
| `tests/test_fsutil.py`、`test_packaging.py`、`test_platform.py` | import 区 | 修改 | 补 `import helpers`（这三个原来没导入），放在任何 `multi_claude` 导入之前 |
| `tests/test_config.py` | `:10`、`:12` | 修改 | 把 `import helpers`（`:12`）挪到 `multi_claude` 导入（`:10`）之前；只调顺序，不改断言 |
| `README.md` / `README.zh-CN.md` | “Diagnostics and completion”节、Commands 表、网络检查节 `:261` / `:252` | 修改 | 介绍 `lang` 与 `MULTI_CLAUDE_LANG`；注明 `network check failed` 在中文下仍保留 |
| `CHANGELOG.md` | `[Unreleased]` | 修改 | `### Added` 一条 |
| `CONTRIBUTING.md` | 开发约定 | 修改 | 新提示必须套 `_()` 并在 `zh.py` 补中文 |

## 5. 方案

### 5.1 实现要点

#### 5.1.1 取文字的方式：英文原句当键（gettext 式）

- 代码保留英文原句，外面套 `_()`：`error(_("account {!r} already exists").format(name))`。`_()` 只返回模板，格式化由调用处 `.format()` 做。拼接写法逐段套：`_("a") + _("; b")`；条件表达式两边各套。
- 英文时 `_(text)` 原样返回同一个 `str`。zh 时若 `ZH` 有该句，返回 `_Text`（`str` 子类，带英文原句），否则返回原 `str`。绝不抛异常。
- `_Text` 重写 `format()` 与 `__mod__`：先用中文格式化，抛异常就用英文原句格式化。`+` 拼接、`str()` 等会得到普通 `str`、失去这层防护，所以真正的保证是 §8 的占位符一致检查：检查通过就不会走到退回。
- 立即翻译：模块级常量与表（`CLASH_NOT_TESTED`、`_RULE_NOTE`、`COMMAND_GROUPS`、全部示例表含 `_SUBCOMMAND_EXAMPLES` 字典、图例 `_RENEWS_LEGEND` / `_LOGIN_ENDS_LEGEND`、`_CLAUDE_NOT_FOUND_HINT`）定义处直接写 `_("...")`，需要拼值的照原样 `_("...").format(X)`（如 `cli.py:134` 的 `_("link the shared items (default {})").format(DEFAULT_SHARED_DIR)`、`cli.py:1350`）。表的结构与读法都不变，读这些表的测试（如 `tests/test_help_examples.py:158`）照旧通过。示例表里的命令格子（以 `multi-claude ` 开头）不套 `_()`；`COMMAND_GROUPS`（`cli.py:47-78`）只翻组名与说明格，命令格（如 `"add NAME"`、`"proxy, env, args"`）不翻，所在行标 `# i18n: keep`。
- 由此带来的约束：
  - 防循环导入：`i18n` 解析语言时在函数内部 `from . import platform`；`platform.py`、`fsutil.py` 模块顶层不得调 `_()`（两文件顶层目前没有要翻的句子）。
  - 进程内测试切语言（`set_lang()`）后，已导入模块的常量不会跟着变：`test_i18n` 的进程内用例只测 `_()` / `_n()` / 格式化防护 / argparse 接管；凡涉及模块级常量的中文断言一律走子进程。
- `_Text` 实现约束：不重写 `__eq__` / `__hash__`（相等与哈希按字符串内容，与普通 `str` 相同）；`__new__` 的第二个参数（英文原句）带默认值，`copy` / `pickle` 只传一个参数时不报错；`json.dumps` 按 `str` 子类正常输出。
- 中文模板可以用 `{0}` `{1}` 调换语序；比较占位符时把自动编号换算成序号。

#### 5.1.2 语言解析与设置命令

- 顺序：环境变量 `MULTI_CLAUDE_LANG` > 设置文件 `<状态目录>/lang`（`platform.state_dir()`，`platform.py:77`）> 英文。只认 `en` / `zh`（不分大小写、去首尾空白；文件按 `utf-8-sig` 读，Windows 记事本保存带 BOM 也能认）；其它取值、读失败一律英文，不报错。
- 单独一个文件、不进 `config.json`：配置文件解析出错时的报错也要能显示中文。
- `multi-claude lang`：打印当前语言与来源（`en (default)` / `zh (setting file <路径>)` / `zh (set by MULTI_CLAUDE_LANG)`）。`multi-claude lang en|zh`：`fsutil.atomic_write`（`fsutil.py:71`）写入，再 `i18n.set_lang(新值)`，用新语言打印确认；环境变量正在覆盖时提醒“当前由环境变量决定”。不取锁。
- `lang` 进 `COMMAND_GROUPS` 的“Setup and checks”组和帮助示例表；`choices=["en","zh"]` 自动进补全。

#### 5.1.3 接管 argparse 与输出流

`i18n.setup()` 在 `cli.main` 里、`hook` 快速路径（`cli.py:707`）之后、Windows 启动（`:713`）之前调用一次。语言为 zh 时：

- 把 `argparse._`、`argparse.ngettext` 换成查 `ZH_ARGPARSE` 的函数（`ngettext` 先按数量选英文单复数句再查表）；属性不存在就跳过。
- 把 `argparse.HelpFormatter._split_lines` 换成按显示宽度折行的版本，免得中文选项说明按字数折行后宽出一倍。`RawDescriptionHelpFormatter` 的 description / epilog 原样输出，由 §5.1.6 预先折好或手工断行。默认 `HelpFormatter` 的 description 走 `_fill_text`（按字数折行），不接管：用默认格式器的子命令 description 都在 70 字以内，译成中文不会超宽（第 3 轮评审实测）。
- 对 `sys.stdout` / `sys.stderr` 调 `reconfigure(errors="replace")`，用 `getattr` 守护（进程内测试换成 StringIO 时没有这个方法）。避免输出到非 UTF-8 管道 / 文件时抛 `UnicodeEncodeError`。
- `ZH_ARGPARSE` 不含 `'%(prog)s: error: %(message)s\n'`（argparse 原文带结尾换行，3.13 `argparse.py:2658`；保持英文）。

英文时 `setup()` 什么都不改。`i18n.reset()` 复原 argparse 原函数、清掉语言缓存，只给测试用。

#### 5.1.4 翻译范围、白名单与词表

翻译：除文档字符串外，凡是会显示给人看的字符串常量。

不翻（白名单，§8 的扫描按这三类放行，每类写明理由）：

- 整个模块：无（`launcher.py`、`completion.py` 也有要翻的异常文字，不能整模块放行）。
- `cli.py:709` 的 `error("usage: multi-claude {} COMMAND")`（钩子备用分支，在 `setup()` 之前，与 `hook.py:34` 同一句）标 `# i18n: keep`。
- 整个函数：`hook.py` 输出到 stderr 的函数（只进 Claude 调试日志、且在 `setup()` 之前返回，没有 `errors="replace"` 兜底）；生成写入文件内容的函数，如 `launcher.py` 生成脚本的函数、`completion.py` 生成补全脚本与标记块的函数、`shellrc.py` 生成配置块的函数（实施时列出确切函数名）。
- 单行标记：其余确不翻译的常量所在行加注释 `# i18n: keep`，如 JSON 键、正则、命令行参数（示例表里以 `multi-claude ` 开头的命令串整类放行，不必逐行标）、表头与状态取值、地址前缀（`'file:'` `bundle.py:491`/`:503`，`'unix:'` / `'pipe:'` `clashfind.py:59`/`:86`、`config.py:641-656`、`launchgate.py:797-798`）、`_entry.py:37` 与 `__main__.py:14`（在 `main` 之前输出，此时还没有语言）。跨多行的相邻字面量拼接，标在该字符串节点所跨的任一行都算；扫描用 `tokenize` 收集注释所在行号（语法树里没有注释）。

统一词表（`zh.py` 顶部注释全量列出，节选）：account 账号；launcher 启动命令；proxy 代理；network check 网络检查；exit country 出口国家；Clash controller Clash 控制接口；session 会话；artifact 不译；usage 用量；login / sign in 登录；renewal date 续期日；shared items 共享项；route 路由；default account 默认账号；migrate 迁移；restore 还原。

#### 5.1.5 文字被代码或外部约定依赖的位置

| 位置 | 依赖 | 中文模板约束 | 测试 |
| ---- | ---- | ---- | ---- |
| `launchgate.py:286` 首行 | README `:261` 让用户在 stderr 找 `network check failed`（退出码 5 可能来自 Claude Code 本身） | 中文首行必须含英文子串 `network check failed`，如“multi-claude: Claude Code 没有启动：账号 X 的网络检查未通过（network check failed，strict）” | zh 下首行含该子串 |
| `launchgate.py:768` `"Clash controller {}: {}"` | `clashfind.py:138` 按第一个 `": "` 拆出原因 | 中文模板地址后紧跟半角 `": "`，前面不得出现别的 `": "` | zh 下 `clash-api auto` 的不可达候选说明只含原因 |
| `launchgate.py:880` `"Clash controller {}: timed out"`、`:886` `"Clash controller {}: {}"`（Windows 命名管道 `_pipe_get` `:847`，经 `:766` 原样转成 unreachable） | 同 `clashfind.py:138` | 同 `:768`：地址后紧跟半角 `": "`，前面无别的 `": "` | zh 下管道超时的候选说明只含原因 |
| `launchgate.py:780` `"... returned HTTP {}"` | `clashfind.py:142` 取最后一个空格后的状态码 | 中文模板以 `" {}"`（空格 + 状态码）结尾、无句末标点 | zh 下说明为 `HTTP <码>` |

已双向全量核过（第 3、5 轮评审）：拆提示文字的位置只有 `clashfind.py:138`、`:142`；喂给它们的生产点只有上表 `launchgate.py:768`、`:780`、`:880`、`:886` 与 `:766` 的原样转发；`:773`（secret 一条）属 `other` 类，`clashfind.py:145` 整句原样返回、不拆。编码时新增“拆文字”的写法须同样双向核。

#### 5.1.6 对齐与折行

- `cli.py:3158` 的 `_display_width` 迁到 `i18n.display_width`，`cli.py` 原名改为引用；新增 `pad(text, width)`（按显示宽度补空格，ASCII 下等同 `ljust`）与 `wrap(text, width)`：英文（全 ASCII）直接委托 `textwrap.wrap`，保证逐字相同；含宽字符时按“连续 ASCII 词 + 单个宽字符”切成小段，按显示宽度贪心排行，行首不留空格。
- `failure_text`（`launchgate.py:279`–`:307`）的标签都翻，按英文现有排版分三组对齐：
  - 短标签组 `failed`、`likely`、`fix`、`check all`、`passed`、`turn off`（`:288`、`:290`、`:292`、`:296`、`:307`）：两个空格缩进 + “标签 + 冒号”`pad()` 到 10 个显示宽度 + 一个空格，正文前共 13 个显示宽度（与英文现状相同：`launchgate.py:291` 的 `"  {:<10} {}"`、`:288` `"  failed:    "` 等前缀都是 13 个字符）；
  - Windows 两行 skip once（`:299-301`，PowerShell / cmd）：两行彼此对齐：“标签 + 冒号”`pad()` 到两者中较宽者，再接一个空格（英文 PowerShell 标签 40 个字符、cmd 补到 40，测试 `tests/test_launchgate.py:751-754`）；
  - POSIX skip once（`:302`）：标签后只跟一个空格，不参与对齐。前缀 `"multi-claude: "` 从模板里剥出：`"multi-claude: " + _("Claude Code was not started: ...")`。英文下逐字不变（现有逐字断言守住）。
- `cli.py:1566` netcheck 诊断的 `{:<7}` 改 `pad()`；hint 的 key（likely / fix）翻译。
- `_attach_examples`（`cli.py:125`，全仓唯一的 `textwrap.wrap` 调用）改 `wrap()`。`_help_epilog`（`cli.py:99`）的命令分组本来不折行，不改。
- 凡英文 description 含手动 `\n` 的（`_attach_examples` 遇到这种原样保留，`cli.py:124-125`；含顶层 `cli.py:335` 与 set、list、netcheck、usage、clash-api、route、login、run、code、restore、export、completion、statusline、handoff、sessions、artifacts 等约 17 个，以实施时遍历 `build_parser()` 的结果为准），中文译文手工断行，每行显示宽度不超过 79。argparse 用法行按 `len("用法：")` 计算换行、比显示宽度少算 3 列，影响可忽略。

#### 5.1.7 英文复数

`cli.py:2278`、`cli.py:2630` 的 `day{}` + `"" if n == 1 else "s"`、`netcheck.py:134` 的 `account(s)` 改为 `_n(singular, plural, n)`：英文按 n 选完整句子，中文只有一句。改写后英文输出逐字不变（`account(s)` 处保持原文作为英文单、复数两句，不改成真复数）。`cli.py:3086` 的 `item(s) skipped` 与同列 `"ok"`、`"unreadable: "`（`:3083`）是 `artifacts` 本地索引表 STATUS 列的状态取值，按 §2 不翻，标 `# i18n: keep`。§8 的扫描禁止再出现 `"" if ... else "s"` 这种拼法。

#### 5.1.8 启动命令脚本里的 4 句兜底报错

`launcher.py:181`、`:195`、`:215`、`:231` 是 `apply` 时写进 `claude-<名>` 脚本的固定文字。按语言写入的话，改语言后要重跑 `apply` 才生效，且脚本内容变化会让 `apply` / `doctor` 的“启动命令是否最新”比对报“需要更新”。保持英文，README 说明。

#### 5.1.9 实施步骤

1. 写 `i18n.py`、`zh.py` 骨架与 `tests/test_i18n.py` 的检查。
2. 用一次性改写脚本（不进仓库）按语法树给非白名单的字符串常量套 `_()`，逐文件人工核对 diff，按 §5.1.4 补白名单。
3. 抽取全部 `_()` / `_n()` 字面量，逐条在 `ZH` 写中文；从 3.8 / 3.10 / 3.12 / 3.13 的 argparse 源码抽 `_()` / `ngettext` 字面量写 `ZH_ARGPARSE`。
4. 改对齐、折行、复数（§5.1.6、§5.1.7）。

### 5.2 接口变更

- 新增子命令 `multi-claude lang [en|zh]`：成功 0；参数不是 `en` / `zh` 由 argparse 报用法错（2）；写设置文件失败 1。
- 新增环境变量 `MULTI_CLAUDE_LANG`（`en` / `zh`）；新增设置文件 `<状态目录>/lang`（一行）。
- 默认英文时输出逐字不变。中文时：人读文字变中文；`doctor --json` 的 `message` 字段跟随语言（`list` / `usage` / `sessions` / `artifacts` 的 `--json` 实施时逐个核对，凡含人读文字的字段同样跟随语言并写进 README）；表头、状态取值、代码字段、前缀、`network check failed` 子串不变。
- 不涉及 `docs/reference/*`。

## 6. 备选方案与决策

- **键名表（agent-net-guard 的 `MSGS`）**：约 1000 条都要起键名、把英文搬离代码，评审时要来回对照键名与原句，也更难证明英文不变。否决。
- **gettext 标准流程（`.po` / `.mo`）**：要编译 `.mo` 并随包分发，安装是复制源码；格式化防护与漏翻检查仍要自写。否决。
- **语言写进 `config.json`**：配置解析出错时读不到语言。否决。
- **只扫“调用点的首个参数”找漏翻**：`.format`、拼接、先收集再输出、`sys.stderr.write` 都会漏。改为反向全量扫描（§8）。

## 7. 影响分析

- **英文输出**：英文下 `_()` 返回原 `str`，`setup()` 不改 argparse 与输出流；`failure_text`、复数、对齐的改写在英文下逐字等价，由现有逐字断言守住。
- **调用路径**：
  - 状态栏钩子的真正快速路径在 `__main__.py:3-8`，只导入 `hook`、不导入 `cli`，不受影响；`cli.py:707` 是备用分支，钩子输出保持英文（白名单）。POSIX 后台采集（`hook.py:95` fork 后导入 `statusline`，再导入 accounts / usage / config 等）会因模块级 `_()` 解析一次语言，zh 下还会导入 `zh.py`；这在后台子进程里，不影响状态栏显示延迟。
  - Windows 启动（`:713`）、`netgate`（`:717`）在 `setup()` 之后，启动被拒提示能显示中文。
  - Windows 采集（`:731`，状态栏每次刷新都会起一次）也在 `setup()` 之后，多读一次几十字节的语言文件，可忽略；它不输出人读文字。
  - `_entry.py:37`、`__main__.py:14` 在 `main` 之前输出，只能英文（白名单）。
- **文字被代码依赖**：§5.1.5 四行，已双向全量核过，以模板约束 + 测试守住。
- **性能**：`zh.py` 只在语言为 zh 时导入（约 1000 条字典，几十 KB）。
- **对齐与折行**：表头与状态取值不翻，表格列宽不受影响；`failure_text`、netcheck 诊断、帮助说明改按显示宽度对齐 / 折行；argparse 选项说明经 §5.1.3 接管折行。
- **编码**：§5.1.3 `errors="replace"` 兜住非 UTF-8 输出；Python 3.8 在 C 区域设置下自动 UTF-8 模式（PEP 540）。
- **测试隔离**：子进程测试的环境由 `tests/helpers.py:181` 全新构造；进程内测试由 `helpers` 导入时固定 `MULTI_CLAUDE_LANG=en`（环境变量优先于语言文件，开发机的语言文件也就不起作用），三个没导入 `helpers` 的测试文件补导入、`test_config.py` 调整导入顺序，保证 `helpers` 先于任何 `multi_claude` 导入（模块级 `_()` 在导入期解析语言）；`test_i18n` 加一条检查：每个测试文件的 `import helpers` 都在 `multi_claude` 导入之前；`test_i18n` 每个切 zh 的用例在 `tearDown` 调 `i18n.reset()` 复原 argparse 与缓存。
- **写文件内容**：启动命令、shell 标记块、补全脚本、迁移记录保持英文；`atomic_write` 调用全集写入的都不是提示文字（评审已核）。
- **对外语义**：`doctor --json` 的 `message` 在中文下变中文；按 `id` / `level` 解析的脚本不受影响。

## 8. 回归测试

1. 现有全部测试（默认英文）不改断言通过：`python3 -m unittest discover -s tests -t tests`，CI 6 平台。
2. 完整性：语法树抽取全部 `_()` / `_n()` 字面量，每条在 `ZH` 里都有；`ZH` 无多余条目。
3. argparse：从当前解释器的 `argparse` 源码按语法树抽 `_()` / `ngettext` 字面量，除保持英文的 `'%(prog)s: error: %(message)s\n'` 外都在 `ZH_ARGPARSE` 里（CI 的 3.8 / 3.10 / 3.12 与本机 3.13 各自覆盖）；`ZH_ARGPARSE` 里当前版本没有的条目允许存在（别的版本用）。
4. 占位符一致：`{}` 字段（自动编号换算后）与转换符集合相同；`%` 说明符（`%(prog)s`、`%s`、`%%`）集合相同，所有 `help=` 文字与 `ZH_ARGPARSE` 按 `%` 模板比较。
5. 漏翻（反向全量扫描）：除文档字符串外，“含字母且含空格”或“去掉末尾空白后以 `:` 结尾”的字符串常量，必须在 `_()` / `_n()` 里，或在 §5.1.4 白名单里（整函数、`# i18n: keep` 行标记、以 `multi-claude ` 开头的示例命令串）；`_()` 的参数必须是字面量；禁止 `"" if ... else "s"` 拼复数；`platform.py`、`fsutil.py` 模块顶层不得出现 `_()`。扫描抓不到的单个词显示文字（如 `"Examples:"` 以外的单词、放进元组再取出的标签 `launchgate.py:292`、`cli.py:1566`）靠实施时人工逐文件核对。
6. 语言解析：环境变量 > 文件 > 英文；非法值、读失败、大小写、空白；进程内只取一次；`reset()` 后 argparse 复原。
7. `lang` 命令：三种来源的显示；设 zh / en 写入内容；环境变量覆盖时的提醒；非法参数退出码 2；Windows 文件在 `%APPDATA%\multi-claude\lang`。
8. 中文冒烟（子进程，`MULTI_CLAUDE_LANG=zh`，`COLUMNS=80`）：`--help` 与子命令 `--help`（argparse 标题中文；argparse 折行的选项说明行，以及遍历 `build_parser()` 全部解析器（含顶层）的 `description` 逐行，显示宽度都不超过 80；不折行的命令分组与示例段不设此限，英文现在就有 85 列、115 列的行）、缺参数报错（中文、`error:` 仍英文）、`add` 重名、配置文件损坏、`doctor`、`netcheck` 关闭提示、启动被拒提示（复用 `test_launchgate` 的假服务；首行含 `network check failed`；短标签组正文前都是 13 个显示宽度、Windows 两行 skip once 的正文起始显示宽度相同（POSIX 上对 `platform.IS_WINDOWS` 打桩）、POSIX skip once 标签后一个空格；退出码与英文相同）。
9. §5.1.5：zh 下 `clashfind._describe` 对不可达（含管道超时 `:880` 与管道错误 `:886` 两条消息）、HTTP 错误的说明正确。
10. 格式化防护：放一条占位符写错的中文，`_().format()` 与 `_() % ...` 退回英文、不抛异常。
11. 前缀不变：zh 下 `error` / `warn` / `sys.stderr.write` 输出仍以 `[multi-claude]` / `multi-claude:` 开头。
12. 编码：`PYTHONIOENCODING=ascii` 下中文输出不崩溃。
13. 写文件内容不变：zh 下 `apply` 生成的启动命令、`completion --install` 写入的块与英文逐字节相同。
14. 复数：英文 `1 day left` / `2 days left`、`account(s)` 与原来逐字相同。

## 9. 日志 / 观测点

- `multi-claude lang` 显示当前语言与来源。
- 本工具没有运行日志文件；写文件内容保持英文。
- `test_i18n` 的完整性与反向扫描在 CI 上持续生效：新增英文提示忘了翻、或忘了标白名单，CI 失败。

---

修订说明（第 1 轮 → 第 2 轮）：

- D1：漏翻检查改为反向全量扫描（§5.1.4 白名单三类、§8-5），补列 `sys.stderr.write`、包装函数、先收集再输出的入口（§1）；删去不存在的“交互确认提示”。
- D2：`network check failed` 保留英文子串（§2、§5.1.5、§8-8），README 同步说明。
- D3：新增 §5.1.5 “文字被代码依赖的位置”表，`clashfind` 两处模板约束与测试（§8-9）。
- D4：argparse 文字单独 `ZH_ARGPARSE`、从当前解释器 argparse 源码抽取比对（§8-3）；`_Text` 加 `__mod__`；`error:` 保持英文；补核 3.8.20 路径与 3.12.11（§3）。
- D5：`helpers` 导入时固定英文、三个测试文件补导入、`reset()` 复原（§4、§7）。
- D6：新增 `_n()`，复数改写（§5.1.7、§8-14）。
- D7：`failure_text` 标签列表化、按显示宽度对齐，前缀移出模板，hint key 翻译（§5.1.6、§8-11）。
- D8：复用迁移 `_display_width`；`list` 问题列归为状态取值不翻（§2）。
- D9：模块数 34、f-string 0，写明计数方法（§1）。
- D10：英文返回原 `str`、zh 返回 `_Text`，拼接靠占位符检查兜底（§5.1.1）。
- D11：`reconfigure` 用 `getattr` 守护、Windows 采集路径、`_entry` / `__main__` 白名单（§5.1.3、§7）。
- D12：帮助折行按显示宽度（§5.1.3 接管 `_split_lines`、§5.1.6 `wrap()`、§8-8）。

修订说明（第 2 轮 → 第 3 轮）：

- D13：§5.1.5 表补 `launchgate.py:880`、`:886` 两条管道消息；末尾核对改为“读的一方 + 反查全部生产点”双向；§8-9 补用例。
- D14：§8-8 宽度判据限定为 argparse 折行的选项说明与经 `wrap()` 的 description，不折行的分组与示例段不设限。
- D15：§8-5 扫描规则扩到以 `:` 结尾的字符串与传给 `pad()` 的标签，其余单词人工核。
- D16：§5.1.4 跨行字面量的标记规则与 `tokenize` 收集。
- D17：§8-5 禁止 `_()` 出现在模块顶层、类体、参数默认值。
- D18：§5.1.6 `add` / `set` / `list` 的 description 中文手工断行。

修订说明（第 3 轮 → 第 4 轮）：

- D19：§5.1.6 手工断行范围改为“凡英文 description 含手动 `\n` 的（含顶层，约 17 个）”；§8-8 改为遍历全部解析器的 description 逐行查宽度。
- D20：§5.1.1 规定 `N_()` 文字在模块顶层不得再 `.format` / `%` / `+`，点名 `cli.py:134`、`:1350`；§8-5 加检查。
- D21：§5.1.1 与 §8-5 放行“遍历 `N_()` 标记的模块级表（含嵌套）所得的 `for` 目标变量”。
- D22：§8-5 “以 `:` 结尾”先去末尾空白；§5.1.4 白名单点名地址前缀。
- D23：§5.1.6 只写 `_attach_examples`（`cli.py:125`）改 `wrap()`。
- D24：§5.1.3 写明默认格式器的 description 不接管及理由。

修订说明（第 4 轮 → 第 5 轮）：

- D25：改为统一的 `i18n.table()`（`N_()` 返回 `_Mark`，只翻标记格子），撤销“遍历模块级表的 for 目标变量”放行规则；§8-5 改为 `table()` 第一个参数必须是模块级名、示例表命令格子按二元组结构放行。
- D26：`_SET_EXAMPLES` 的占位符改具名 `{shared}`，由 `table(..., shared=...)` 填；`_CLAUDE_NOT_FOUND_HINT` 在使用处格式化。
- D27：图例同样经 `table()`，不需要推导式放行。

修订说明（第 5 轮 → 第 6 轮）：

- 根本处置（第 5 轮复盘）：改为立即翻译，删掉 `N_()` / `_Mark` / `i18n.table()` 及其放行规则；模块级常量直接 `_()`，需拼值照原样 `.format`（§5.1.1）；补防循环导入、测试导入顺序、进程内测试边界三条约束（§5.1.1、§4、§7）。同时解决 D28（test_e6 不再受影响）、D29（字典表无需特殊处理）。
- D30：`failure_text` 按三组对齐（§5.1.6），§8-8 判据同步。
- D31：`hook.py` stderr 输出整函数白名单、保持英文（§4、§5.1.4、§7）。
- D32：argparse 报错模板补 `\n`（§5.1.3、§8-3）。
- D33：§4 `:121` 改 `:125`。
- D34：`wrap()` 的断行算法（§5.1.6）。
- D35：`lang` 写入后 `set_lang` 再用新语言确认（§5.1.2）。
- D36：语言文件按 `utf-8-sig` 读（§5.1.2）。
- D37：`_Text` 实现约束（§5.1.1）。
- D38：§5.1.5 的双向核对结论写定（§5.1.5、§7）。
- 补充：`cli.py:3086` 的 `item(s) skipped` 同 `account(s)` 处理（§5.1.7）（第 7 轮 D40 已撤销：改为状态值不翻）。

修订说明（第 6 轮 → 第 7 轮）：

- D39：短标签组改为“`pad()` 到 10 + 一个空格，正文前共 13 个显示宽度”；Windows 组补“再接一个空格”；§8-8 同口径（§5.1.6、§8-8）。
- D40：`cli.py:3086` `item(s) skipped` 按 §2 归为状态取值不翻，删出 §5.1.7、标 `# i18n: keep`。
- D41：§7 钩子快速路径改为 `__main__.py:3-8`，补后台采集子进程导入 `zh.py` 的说明。
- D42：`cli.py:709` 标 `# i18n: keep`（§5.1.4）。
- D43：`COMMAND_GROUPS` 只翻组名与说明格，命令格标 keep（§5.1.1）。
