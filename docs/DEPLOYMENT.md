# 部署与发布检查

日期：2026-11-29（Asia/Shanghai）

项目位置：当前仓库目录。

## 当前发布护栏（2026-12-07）

安装包中的可变配置、会话、缓存和附件必须写入用户数据目录，不得写入
Python 的 `site-packages`。源码 checkout 继续使用项目 `.fireflycw/`；安装包按平台使用
`%APPDATA%\FireFlyCCW\.fireflycw\`、`~/Library/Application Support/FireFlyCCW/.fireflycw/`
或 `$XDG_STATE_HOME/FireFlyCCW/.fireflycw/`。`FIREFLY_DATA_DIR` 可覆盖应用数据根目录，
`FIREFLY_ENV_FILE` 可覆盖 `.env` 文件位置。

发布前执行：

```powershell
uv sync --locked --extra dev
uv run --locked python scripts/check_package.py --source-root .
uv run --locked fireflyccw check
uv build --out-dir dist --no-sources
uv run --locked python scripts/check_package.py --source-root . `
  --archive (Get-ChildItem dist\*.whl).FullName `
  --archive (Get-ChildItem dist\*.tar.gz).FullName
```

轻量检查会确认前端、Live2D、角色资料、coding skill、academic skill 和第三方说明文件
存在于源码及构建产物中，也会拒绝把本机绝对路径留在公开文档里。

## macOS 发布与运行（2026-12-08）

macOS 目标是 macOS 14+ / Apple Silicon。Windows 构建与发布流程保持不变，macOS 是附加目标。

### 构建未签名 `.dmg`

```bash
uv sync --locked --extra dev
uv run --locked python scripts/build_macos_release.py --dist-dir dist
```

脚本仅在 macOS 上运行，产出 `dist/FireFlyCCW.app` 和 `dist/FireFlyCCW.dmg`（UDZO），并打印 DMG 的 SHA-256。发布包必须在 Apple Silicon（arm64）上构建：bundle 嵌入构建机的独立 Python，Intel 主机只能产出 Intel-only 包，脚本会拒绝构建，除非显式传 `--allow-x86_64`。脚本本身不会签名、公证或上传；GitHub Actions 的 `build-macos` 任务构建未签名产物，上传为 `fireflyccw-macos-dmg` artifact，并附加到对应的 GitHub Release（Release 不存在时创建）。可选参数：`--app-dir`（指定 `.app` 输出位置）、`--python-version`（默认 3.12）、`--allow-x86_64`（在 Intel 主机上继续构建）、`--dry-run`（只打印计划）。

### 应用图标

`src/fireflyccw/conversation/web/assets/firefly_avatar.icns` 是 macOS 风格的圆角（squircle）图标：824 px 画面居中于 1024 px 画布，带柔和阴影和 1 px 内描边，附带 16–512@2x 共 10 档尺寸。它由脚本从 `firefly_avatar.png` 重新生成，改图后执行：

```bash
.venv/bin/python scripts/make_macos_icon.py
```

脚本仅支持 macOS，依赖 PyObjC（`uv sync --extra macos`），会覆盖同名 `.icns` 并在用时删除临时 `.iconset`。构建脚本优先把该文件复制为 `Resources/firefly.icns`；只有文件缺失时才回退到用 `sips` + `iconutil` 从 PNG 重新渲染方形图标。

`.app` 内容布局：

```text
FireFlyCCW.app/
  Contents/
    Info.plist                 # bundle id com.fireflyccw.app，最低系统 14.0
    MacOS/FireFlyCCW           # packaging/macos/runtime-launcher.sh
    Resources/
      firefly.icns
      runtime/uv               # 内置 uv
      runtime/python/          # 独立 Python 3.12
      wheel/fireflyccw-*.whl
      requirements.lock.txt
      package-stamp.txt        # 与 venv 内 stamp 比对，过期时重建环境
```

### 启动器与首次运行

- 源码启动器 `start-fireflyccw.command` 要求本机已安装 `uv`，不会自动安装；日志写入 `~/Library/Logs/FireFlyCCW/launcher.log`（HOME 不可写时回退到 `$TMPDIR/fireflyccw/launcher.log`，不再写入仓库或 `.app`），执行 `uv sync --locked --inexact --extra macos --python 3.12` 后启动 `fireflyccw desktop`。
- 打包启动器使用内置 `runtime/uv` 与 `runtime/python`，首次运行在 `~/.fireflycw/venv` 安装 `requirements.lock.txt` 与 wheel，之后复用；环境 stamp 不匹配时自动重建。日志为 `~/.fireflycw/logs/launcher.log`，该目录不可写时回退到 `$TMPDIR/fireflyccw-logs/launcher.log`。
- `FIREFLY_DATA_DIR` 同时影响启动器与 Python 应用数据：设置后启动器在 `$FIREFLY_DATA_DIR/.fireflycw/venv` 建环境、日志写入 `$FIREFLY_DATA_DIR/.fireflycw/logs/launcher.log`，Python 数据也落在 `$FIREFLY_DATA_DIR/.fireflycw/`。未设置时启动器使用 `~/.fireflycw/`，安装包的应用数据默认 `~/Library/Application Support/FireFlyCCW/.fireflycw/`，源码 checkout 默认仓库内 `.fireflycw/`。

### 配置与 `.env`

Finder 双击 `.app` 时工作目录不是应用目录，应用不会读取 `.app` 旁边的 `.env`。桌面端请在“设置”中配置模型与凭据；CLI/自动化场景可用 `FIREFLY_ENV_FILE` 指向 `.env` 的绝对路径。未设置该变量时，若从源码 checkout 运行（仓库根存在 `pyproject.toml`），读取仓库根目录的 `.env`；否则读取当前工作目录的 `.env`。环境变量只作为本地设置文件缺失时的迁移/回退值。

### 屏幕录制权限

屏幕伴侣在 macOS 上截图前会检查 Screen Recording 权限。未授权时只发送一次提示，并：

1. 调用系统 API 请求权限；
2. 在气泡中提示“系统设置 → 隐私与安全性 → 屏幕录制”；
3. 打开对应的系统设置面板；
4. 通过 `macos_desktop.notify` 发送系统通知。

授权前隐私过滤只能拿到前台应用名称，拿不到窗口标题和屏幕内容；授权后需要重启应用。`trigger_now()` 同样经过该门禁。

### macOS 上的 CLI

源码环境中的命令与 Windows 相同（注意没有 `repl` 子命令）：

```bash
uv run --locked fireflyccw check
uv run --locked fireflyccw desktop
uv run --locked fireflyccw chat --message '你好'
uv run --locked fireflyccw writing --project my-paper
uv run --locked fireflyccw code --project my-project --workspace .
```

打包后的 `.app` 只通过启动器进入 `desktop`；需要 CLI 时使用源码环境或安装 wheel。

### 已知限制

- 未签名、未公证：分发时需用户右键“打开”或移除 quarantine 属性。
- DOCX 编辑依赖外部的 `officecli`；未安装时相关格式化能力不可用。
- Windows DWM 深色标题栏不适用于 macOS 原生窗口。
- 授权屏幕录制前，关键词过滤只看到应用名称。
- CI 不启动 GUI：macOS runner 以 offscreen 平台运行平台/窗口属性测试，交互式窗口检查在本地 `gui` lane 手工执行（见 `docs/TESTING-macos.md`）。

## 第三方资源限制

`src/fireflyccw/live2d/ATTRIBUTION.md` 和 `UPSTREAM-LICENSE` 必须随发布物保留。
其中的 Firefly 模型按上游说明仅限个人学习和技术研究用途，禁止商业用途；Live2D
Cubism Core 使用专有软件许可；PixiJS、`pixi-live2d-display` 和 PaperRefine 资料
各自保留上游许可与署名。需要商业分发时，应替换受限模型并重新核对资源清单。

## 当前系统状态摘要（2026-12-06）

当前交付能力包括：

- 聊天、写作、编程（`code`）三种模式。
- Desktop Live2D 与三模式对话窗口、设置中心和审视工作区。
- `api-settings.json` v3 的聊天、写作、编程、图片和桌面伴侣分模式模型选择。
- PNG/JPEG/WebP/GIF、PDF、DOCX、UTF-8/GB18030 文本/代码/Markdown/CSV 附件解析，并在发送时交给配置的模型 API。
- 文献搜索、开放全文与 PDF 阅读、学术/小说写作工具。
- 聊天网络记忆、写作账本和编程账本组成的双记忆加代码记忆系统。
- Review diff workspace，用于展示实际文件和文档格式变化。

### 编程模式与安全边界

`fireflyccw code` 和桌面编程模式在 Windows 上使用 PowerShell `run_command`，在 macOS 上使用 `/bin/sh -c`。默认通过 `request_review` / 权限策略在执行前请求 HITL 人工审批。工作区路径检查与审批提示是应用层控制，不是 OS 级沙箱；当前没有容器、受限 token 或 Windows Job Object 隔离。

## 历史部署检查点（归档记录，仅代表当时状态）

下方按时间记录 2026-11-29 至 2026-12-01 的部署检查点；其中的“尚未实现”或“未接入终端执行”只代表当时状态。

## 首轮 Harness 部署

先写入项目说明与部署计划，再通过 `uv sync` 安装本地 SDK，并根据已安装 SDK 的实际函数签名完成命令行入口。

| 组件 | 实际安装版本 |
| --- | --- |
| Python | 3.12.10 |
| uv | 0.11.21 |
| Deep Agents | 0.7.43 |
| LangGraph | 1.2.24 |
| LangChain OpenAI | 1.8.5 |
| LangChain Anthropic | 1.7.13 |
| LangGraph SQLite Checkpointer | 3.1.3 |

虚拟环境位于项目 `.venv/`；全部解析结果固定在 `uv.lock`。直接使用的 Deep Agents、Provider 集成和 SQLite checkpoint 包同时在 `pyproject.toml` 中固定版本。

首轮部署形式是**本地 Python SDK 和命令行应用**，当时未包含桌面 UI。后续 Live2D 接入见本文末尾。无需为当前入口部署 Docker、LangSmith 服务或独立数据库服务器。

## 最小验证结果

执行：

```powershell
Set-Location .\FireFlyCCW
uv run --locked fireflyccw check
uv run --locked fireflyccw --help
uv pip check
```

结果：

- Deep Agent 通过离线假模型发起 `write_file` 调用，真实文件工具完成写入，然后继续返回回复。
- `write_todos` 和 `task` 工具已注册；本次没有执行多模型规划或子 Agent 委派质量测试。
- 关闭并重开 SQLite checkpoint 后，原会话消息仍然存在。
- 聊天、写作项目和不同聊天会话之间没有出现检查记录或工具文件串用。
- 同一论文项目的不同会话使用不同消息记录，共享该项目的工具文件。
- OpenAI 与 Anthropic 适配器可用离线占位参数完成构造，没有发送网络请求。
- 缺少模型配置时，CLI 返回退出码 2 并提示需要填写的配置项。
- 不合法的项目/会话目录标识被拒绝。
- `uv pip check`：65 个已安装包依赖兼容。

离线检查使用临时目录，结束后清理检查数据，不写入真实用户会话。

## 尚未验证或实现

初次部署时尚未配置凭据，没有验证真实推理。2026-11-29 已完成接口接入和真实工具调用验证，见本文末尾记录。

已有 SQLite checkpoint 只覆盖会话执行状态；完整长期记忆系统未实现。当前 CLI 也没有提供人工审批后的任务恢复界面，不能将框架具备的能力描述为产品功能已全部落地。

后续仍需接入文献搜索、浏览器、上传与解析、正文编辑和审阅、桌面模式切换及语音。

## 下一步使用

```powershell
Set-Location .\FireFlyCCW
Copy-Item -LiteralPath .env.example -Destination .env
notepad .env
uv run --locked fireflyccw chat --message '你好，介绍一下自己。'
uv run --locked fireflyccw writing --project my-paper
```

只在首次配置时复制模板；已有 `.env` 时直接编辑，避免覆盖已填写的模型配置。

## Live2D 接入（2026-11-29）

已安装并锁定 PySide6 6.10.3，增加 `fireflyccw desktop` 和 `start-live2d.cmd`。

模型、贴图、11 个表情及本地 Cubism / Pixi 运行库已复制到新包内。独立清单模块解析了 23 个去重引用资源，无缺失资源。没有运行时指向旧项目的路径。

桌面窗口透明置顶，支持左键拖动、滚轮缩放、鼠标跟随、右键表情切换和退出，位置和大小保存到 `.fireflycw/desktop.ini`。

渲染资源由随机端口的本机回环 HTTP 服务提供，只映射包内 `web/` 和 `assets/`。退出时关闭服务。该服务不是 Agent API。

实际执行：

```powershell
uv run --locked fireflyccw desktop --check --screenshot .fireflycw/live2d-check.png
```

验证通过：

- `ready=true`、`webgl=true`，采样时渲染了 57 帧。
- 开心表情应用成功，视线指令生效。
- 输入口型值 0.65，实际参数约 0.65。
- 截图包含可见角色像素，角落 alpha 为 0，确认为透明背景。
- 资源端点拒绝私有配置和目录越界访问。

当前桌面入口不要求 API Key。已提供表情和口型接口，尚未接入 Agent 回复、TTS 或桌面聊天 UI。

## 简易双模式对话窗口（2026-11-29 后续接入）

参考用户截图，新增左侧历史、顶部聊天/写作切换、中央空状态和底部输入区域。使用已有 Qt WebEngine 及 QWebChannel，不增加前端构建依赖。

新增 `conversation/store.py`、`conversation/window.py`、`conversation/web/` 和 `start-fireflyccw.cmd`。`desktop` 现在同时显示 Live2D 和对话窗口。双击 Live2D 或使用右键入口可以恢复隐藏的对话窗口。

后台 QThread 调用现有 `open_agent`，按模式及会话确定 checkpoint 范围。桌面写作会话默认各自对应独立项目。显示消息存于 `.fireflycw/conversations.sqlite`。当前显示完整回复，不提供流式 token 或中止操作。

本次最小离线验证通过：
- 实际 Qt 页面和 QWebChannel 通信；
- 聊天/写作切换、分别保留草稿；
- 通过假模型驱动真实 Harness，发送后切换模式仍将回复写回原会话；
- 两种模式分别产生 checkpoint，SQLite 重开后显示消息保持；
- 未配置模型时显示错误并保留未发送输入；
- 800×600 窗口无横向溢出；
- 空状态、聊天及写作状态已截图检查。

测试消息只写入临时目录，没有伪造真实用户历史。此阶段的离线检查之后，已完成下述真实接口接入。

## 真实模型接入（2026-11-29）

已将用户提供的凭据写入被 Git 忽略的本地 `.env`，不在文档中记录密钥。接口使用 OpenAI 兼容端点，`/v1/models` 实际返回可用模型列表；聊天和写作暂共用所选模型，继续使用各自的人格及独立 checkpoint。

该模型通道拒绝 `system` 消息，返回 `System messages are not allowed`。实际验证 `developer` 角色可用，因此增加可选 `FIREFLY_OPENAI_SYSTEM_ROLE=developer`：在 OpenAI Chat Completions 出站请求中转换指令角色，保留指令内容，覆盖主 Agent 及使用同一模型实例的子任务。其他接口默认使用原有 `system` 角色。

使用项目现有 `open_agent` 在临时目录完成真实验证：
- 聊天模式通过 `write_file` 写入指定文件，核对内容为 `connection-ok`，最终回复“连接成功”。
- 写作模式完成一句中文学术表达改写并返回非空文本。
- 测试数据未进入正式聊天历史。

这一阶段修改配置后通过“重载配置”生效；后续已升级为下述应用内设置面板。

## API 与模型设置（2026-11-29）

桌面左下角新增“设置”，输入框中的模型名称也可打开同一面板。首个分类为“API 与模型”，使用现有本地 Qt WebEngine / QWebChannel，不增加前端依赖。

支持协议选择（OpenAI 兼容、Anthropic）、基础地址、API 密钥、默认模型、聊天/写作模型覆盖以及 OpenAI 指令角色。OpenAI 仅填写域名时补全 `/v1`；错误操作路径、非 HTTP 地址及控制字符会被拒绝。

“获取模型列表”及“测试连接”在独立 QThread 中执行，使用当前未保存表单，不修改进程配置或聊天历史。连接测试验证普通真实回复和指令角色，不将其描述为完整工具兼容验证。相同模型只请求一次，两个不同模式模型分别请求。

“保存设置”先生成完整临时配置，再原子替换 `.env`，成功后更新进程环境；新请求立即生效，已有请求仍使用其创建时的模型。密钥不在快照或日志中回显，留空沿用当前协议密钥；另一协议的密钥独立保留。临时配置文件也在 `.gitignore` 范围内。

实际验证：
- 真实 Qt 页面加载、打开/关闭设置、保留聊天草稿、协议切换、800×600 布局无横向溢出且操作按钮可见。
- 临时 `.env` 保存/重读，保留原有注释和无关字段，密钥留空保持、模式模型覆盖正确。
- 无效地址显示错误且不落盘，密钥不出现在前端快照。
- 使用当前已授权接口成功获取 11 个模型，并通过设置面板收到真实模型回复。
- 测试只写入临时配置和临时会话库，未修改正式 API 配置或写入正式对话记录。

截图：`.fireflycw/settings-api.png` 与 `.fireflycw/settings-api-small.png`。Anthropic 已接入现有 SDK，但当前没有对应凭据，未进行该协议的在线验证。

## 模型选择菜单修正（2026-11-29）

根据用户反馈，移除“默认模型”字段和原生 datalist，改为参考图三的可点击浮层菜单。聊天、写作模型各自选择；菜单提供选中勾、搜索、键盘导航、刷新和手动 ID。输入框旁的模型按钮现在直接展开当前模式菜单，选中即保存，不再跳转整个设置面板。

接口已返回的 11 个模型在实际 Qt 页面中全部形成列表项；打开列表时不会被当前输入值过滤。列表按连接配置在进程中缓存，保存和重新打开不丢失。更换协议、地址或密钥后不复用其他连接的列表。已有通用模型配置在读取时转换成两个模式的当前选择，保存时写入明确模式模型并清空旧通用项。

最小验证脚本 `.fireflycw/verify-model-picker.py` 通过：真实模型列表、选中状态、搜索和键盘选择、两模式独立持久化与运行时模型构造、快捷切换、缓存重开、聊天草稿、无效地址错误及 800×600 可视边界。验证修复了快速关闭/重开时旧 close 事件清空新菜单状态的问题。测试保存只操作临时目录。

## 设置请求等待修复（2026-11-29）

用户报告卡死时，现有进程的 Win32 消息响应正常，日志没有崩溃信息。目标窗口截图显示连接超时；只读 Python 栈显示主线程在 Qt 事件循环、无在途模型线程。实际鼠标消息可关闭设置并恢复聊天视图。无法据此确认发生过进程死锁，但原设置逻辑确实会在请求期间禁用关闭按钮并拦截 Escape。

将设置请求改为 QThread 内异步网络调用，增加可取消任务及整次请求截止时间：模型列表 15 秒，连接测试 45 秒。关闭菜单、关闭设置或点击“取消请求”可以取消在途请求；不强制终止线程。超时和取消均通过原完成路径恢复控件。

`.fireflycw/verify-settings-cancel.py` 使用本机故意不响应的 HTTP 接口和实际 Qt 鼠标点击验证：菜单关闭后约 0.08 秒取消列表请求，设置关闭后约 0.09 秒取消测试请求；界面心跳继续运行，整次超时恢复控件，随后再次获取列表和测试成功。测试只使用临时配置和虚拟本机密钥。

原 `.fireflycw/verify-model-picker.py` 再次通过，包括当前已授权接口真实返回 11 个模型及分模式切换。此次没有修改普通聊天回复的执行策略或承诺实现停止生成。

## 多 API 与持久模型缓存（2026-11-29）

设置面板新增 API 配置选择、添加、名称与删除；每组连接独立保存协议、地址、密钥、指令角色和模型列表。聊天与写作分别记录 `{profile_id, model}`，运行时模型及界面标签均从同一配置仓库读取。同一个模型 ID 在不同 API 中不会混用密钥或路由。

本地配置迁入 `.fireflycw/api-settings.json`（已忽略），通过临时文件加原子替换保存。首次读取已有环境配置，保留现有模式模型；原 `.env` 不覆盖。桌面端与命令行优先读取新仓库。密钥不返回给网页，新增 API 不继承其他 API 的密钥。

模型菜单顶部可选择 API，切换及重启直接使用持久缓存。仅手动刷新联网；失败或取消保留原列表。改名、模式选择不失效；更换连接信息仅清空该连接的缓存。进行中的回复使用已创建的模型快照。

定向验证：
- `.fireflycw/verify-multi-api.py`：两个本地 HTTP API 返回同名模型，分别验证聊天/写作实际请求的地址与 Authorization；反复切换和重新创建窗口/读取文件，无新增列表请求。
- 同脚本验证失败刷新保留旧缓存、密钥不回显、单接口缓存失效、使用中的 API 不可删除、760×560 菜单边界。
- `.fireflycw/verify-settings-cancel.py`：真实停滞 HTTP 请求的取消、截止时间和后续恢复通过，取消约 0.06 秒。
- 现有已授权接口成功刷新并持久缓存 11 个模型；未发送正式聊天消息。
- 实际 Qt 截图 `.fireflycw/multi-api-settings.png`、`.fireflycw/multi-api-picker.png` 已检查。

此前的单 API `verify-model-picker.py` 使用旧桥接数据结构，不再用于当前版本；以上两个定向脚本覆盖此次改动。

## 提供商卡片与统一模型（2026-11-29）

按用户参考图将设置首页简化为单列提供商卡片，移除设置侧栏和直接铺开的表单；首页只保留名称、类型标签、配置状态点、编辑/删除和虚线添加按钮。点击编辑进入第二层表单，模型与协议兼容项默认折叠。返回保留本次窗口内的编辑草稿，保存返回列表。状态点仅表示密钥已配置，不虚构登录或在线测试状态。

用户进一步要求取消聊天/写作模型区分：配置仓库升级为 version 2，只保存一个 `selection`；v1 自动迁移，优先沿用原聊天选择，再回退原写作选择。API、密钥和缓存原样保留。界面只有一个模型按钮，桌面与命令行两个模式使用同一 API 和模型，人格、会话及项目隔离继续由各模式负责。

定向验证使用原多 API 脚本更新后的界面路径：提供商卡片、单模型编辑、保存返回、草稿返回、删除、同名模型选择、两模式实际请求都使用统一地址和密钥、磁盘迁移及持久缓存均通过。请求取消脚本通过，实测取消约 0.06 秒。没有运行全量测试或调用正式模型推理。

## 完整设置中心（2026-11-29）

修正设置入口：模型提供商卡片不再占据整个设置入口。设置恢复为左侧分类导航，当前提供四个分类：常规、模型服务、桌面角色、数据与存储。

常规支持默认启动模式（聊天/写作）和发送方式（Enter 或 Ctrl+Enter）；发送规则同步更新输入框提示，Shift+Enter 始终换行。桌面角色支持始终置顶、角色大小滑块和重置位置，并通过 Live2D 窗口实际生效和持久保存。数据与存储展示数据目录并可直接打开。模型服务进入原有简洁的提供商卡片和编辑页，不改变多 API、缓存或统一模型选择。

新增 `src/fireflyccw/preferences.py`，偏好与 API 密钥/模型缓存分离存储。真实 Qt + Live2D 定向验证 `.fireflycw/verify-app-settings.py` 通过：设置分类、持久化、发送快捷键、角色大小/置顶/位置、数据目录、编辑草稿、重启后启动模式、760×560 小窗口布局。多 API 与取消请求验证仍通过；未调用正式模型推理。

## 本地文件附件（2026-11-29）

聊天和写作共用附件按钮及拖拽上传。文件先复制到当前会话的本地附件目录，在输入框上方显示缩略图或文件卡片；发送后附件绑定到对应消息，并随消息传给模型，不会混入下一条消息。

附件记录保存在 `.fireflycw/conversations.sqlite` 的 `attachments` 表，文件保存于：

```text
.fireflycw/attachments/<conversation_id>/
```

单个文件和单次附件合计上限为 50 MB。支持 PNG、JPEG、WebP、GIF 图片、PDF，以及 UTF-8 / GB18030 编码的纯文本、Markdown、代码和 CSV 等文本文件；其他格式会保留在本地并提示转换。聊天会话和写作项目仍按现有会话 ID 隔离，重启后会从 SQLite 恢复附件列表。发送失败时可在原消息上重试，附件不会丢失。

## 会话归档与删除（2026-11-29）

左侧会话记录支持归档、恢复和永久删除。默认列表只显示未归档会话；点击“已归档”可以查看并恢复已归档记录。

归档只改变会话状态，保留消息、附件、Agent checkpoint 和写作项目文件。永久删除会清理会话数据库记录、附件文件，以及对应的 `chat/<conversation_id>/` 或 `writing/<conversation_id>/` 运行目录；正在生成回复的会话不能归档或删除。

定向验证脚本 `.fireflycw/verify-conversation-lifecycle.py` 覆盖旧数据库迁移、列表筛选、归档恢复、忙碌保护和目录清理。

## 写作模式变更审视（2026-11-29）

重做右上角入口为“审视”。它不再调用模型生成“问题、严重程度、建议”列表，而是在每次写作 Agent 请求开始前记录 writing/<project>/files/ 快照，请求执行期间定时扫描，完成后保存最终结果。

审视工作区现在显示：
- 哪些项目文件被新增、删除或修改；
- 修改前和修改后的文本、逐段差异和行号位置；
- 原句、新句、增加内容和删减内容；
- DOCX 可读取的段落样式、字体、字号、粗体、斜体、颜色、对齐、间距等格式差异；
- 每次写作请求的变更记录，可切换查看历史结果。

导入的 Markdown、TXT、LaTeX 和 DOCX 会复制到项目的 `files/documents/`，让写作 Agent 能直接修改项目内副本；原始附件不覆盖。相关数据保存在项目自己的 `reviews.sqlite`，只记录快照和差异，不把文档内容发送给审阅模型。

定向验证通过：
- Markdown 修改显示原文、新文、增加/删除内容和行号；
- 新增文件和删除文件可单独显示；
- DOCX 正文变化与段落格式变化可同时识别；
- Python compileall、前端 `node --check` 和 git diff --check 通过。

## Word 附件发送修复（2026-11-30）

聊天和写作消息现在支持发送 .docx 附件。发送时从 DOCX 的正文 XML 提取段落和表格文字，作为带文件名标记的资料文本传给模型，文档内容仍按附件资料处理，不执行其中的指令；不依赖 OfficeCLI，因此仅发送 Word 附件时不会因为审视功能的工具依赖而失败。原始 DOCX 仍保存在会话附件目录。

已用项目内 DOCX 附件验证正文成功进入消息内容，并通过现有 Qt 会话验证、Python 编译检查和 git diff --check。

## 学术编辑工作流与真实文档修改（2026-11-30）

采用现有写作模型 + PaperRefine 编辑规则的路线。固定参考提交
`b531d3b5a12653f467ee0e1f551f46fd9bb34ecb`，五份参考资料和 MIT 许可随包分发。
本地 Skill 增加中文写作默认保留、文档工具流程与格式能力说明；没有安装专用模型。

写作 Agent 新增 `inspect_document` / `revise_document`。读取段落、节、格式与
SHA-256 后提交批量修改。DOCX 使用 OfficeCLI 的 batch，在临时副本上修改、
关闭后核验正文、格式读回值与 OpenXML，再检查原文件版本并原子替换项目副本。
文字格式支持段落样式、字体字号、对齐、段落间距、行距、首行缩进；
节支持纸张大小、四边页边距。TXT/Markdown/LaTeX 使用原编码精确替换。

附件在请求前进入项目副本，并把对应虚拟路径交给 Agent。附件 ID 到项目路径
映射持久化，重试/打开审视不覆盖已修改副本。请求结束按原项目收尾，
切换到聊天也不会遗漏最终扫描；上下文压缩不建立文件修改记录。
审视跳过内置 Skill，跳过未变化文件版本的重复解析，格式标签改为可读数值，
新增节页面差异和“打开项目文件夹”入口。

本次定向验证：

- `.fireflycw/verify-writing-tools.py` 通过：版本冲突、不唯一引文拒绝写入、
  CRLF 保留、项目范围检查；Qt 附件发送 → 真实 Deep Agents 工具循环 →
  DOCX 改写与格式修改 → 切换模式后的最终审视；重复导入不产生第二份原稿。
- 使用已配置模型对合成英文 Word 样例实际调用工具。原文由 14 天、
  去除率 41% 至 56%、n=3 推出“总是消除所有污染物”；模型写回更克制的
  受实验条件限定表述，保留上述数字；正文 12pt、1.5 倍行距、段后 6pt，
  左边距 2.5cm 均读回确认，原始文件未被覆盖。
- 实测模型读取 Skill 和参考资料，调用 inspect_document、两批成功的
  revise_document 并读回；最终审视记录一份文档的正文和格式变化。
- 已查看 Qt 审视截图与 OfficeCLI HTML 渲染的 DOCX 样例截图；
  这不是 Word 原生分页验收。样例仅验证一条工作路径，不代表学科基准质量。

当前没有跨段 Word 重排、复杂表格布局、图片/公式编辑、原生 Track Changes
或自动 Word 分页视觉验收。更新 Python 代码后需要重新启动桌面进程。

## 从零撰写与分节续写（2026-12-01）

新增 `draft_document`，写作模式可直接创建 DOCX、Markdown、TXT 初稿，
或读取当前版本后在草稿末尾添加标题和正文。DOCX 使用 OfficeCLI 创建/
批量添加/关闭，读回核对全文顺序、标题样式和 OpenXML 后才发布文件；
新建通过排他发布拒绝覆盖同名目标，追加沿用 SHA-256 校验与原子保存。
空白 Word 现在可以作为附件发送、读取并填写，审视能比较空白基线与新增正文。

新增 `drafting-workflow.md`：根据论文、综述、开题/计划的不同任务组织结构；
长文保存 `/writing/brief.md` 和 `/writing/outline.md`，记录要求、证据出处、
术语与章节进度，按需分节起草和核对；短段落不强制建项目资料。
新建、续写和修改共用现有项目文件与变更审视。欢迎区和写作设置说明同步更新。

定向检查：

- 临时目录中的真实 DOCX 新建/标题层级、追加章节和前文保留通过；
  同名覆盖、旧版本重复追加、越界路径和多行 block 被拒绝。
- 空白 DOCX 附件进入消息、读取空段落列表、追加正文及审视差异通过。
- Markdown 新建结构和 CRLF 文件追加通过，已有字节前缀与换行保留。
- 当前配置模型在无原稿条件下保存写作要求/提纲，再生成中文开题简稿；
  第二轮追加“可行性与下一步”并更新章节状态。检查点读回两次成功回执：
  create 7 块、append 2 块；审视分别记录新增和修改文件。
- 已查看样例的 OfficeCLI HTML 渲染截图，标题层级和正文可读，无溢出；
  Python 编译、app.js 语法和 scoped diff 检查通过。

样例位于 `.fireflycw/drafting-validation/4cbb0c28/`，仅用于工具与工作流验证。
模型样例有将“未提供实验资料”写成“实验尚未开展”的不严谨推断，已进一步
在系统规范和撰写流程中明确禁止；没有据此宣称该类问题已被彻底消除。
仍未进行长文/学科质量基准测试。该工具不支持在已有 Word 中部原位插入
整节、章节重排、复杂表格生成或自动文献检索。
