# macOS 手工测试清单

适用版本：macOS 14+ / Apple Silicon，2026-12-09。

本清单覆盖自动化测试无法验证的原生窗口、权限和打包行为。每次改动 macOS 窗口层（`desktop.py`、`macos_desktop.py`、`packaging/macos/`）或发布前，至少在真实登录会话中走一遍。

## 1. 环境准备

```bash
# 仓库根目录
uv sync --locked --extra dev --extra macos
uv run --locked fireflyccw check
```

`--extra macos` 安装 PyObjC。CI 的 macOS job 也安装该 extra（`uv sync --locked --extra dev --extra macos`），因此 Cocoa 相关用例会在 CI 中实际执行；本机没有该 extra 时它们会自动跳过。

全量套件实测（2026-12-09，macOS 14+/Apple Silicon，分支 `pr/macos-support` 重建后）：

| branch | command | result | date |
| --- | --- | --- | --- |
| `pr/macos-support` | `QT_QPA_PLATFORM=offscreen QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --no-sandbox" .venv/bin/python -m pytest -q` | 39 failed, 900 passed, 19 skipped（649 subtests passed，157.69s） | 2026-12-09 |

39 个失败与 fork 的 `main` 逐项相同，都是上游既有的 macOS Qt 存储/WebEngine 用例；失败集合比绝对数字更值得比较。上表未加 `-m "not gui"`：`gui` 标记的交互用例在 `offscreen` 下自动 skip，计入 skipped。数量会随 Qt 缓存和运行顺序浮动。

## 2. 自动化测试分层

### T1：平台逻辑（无需窗口）

```bash
uv run --locked pytest tests/test_platform_support.py tests/test_review_platform_paths.py tests/test_coding_shell_platform.py -q
```

### T2：离屏窗口属性

```bash
QT_QPA_PLATFORM=offscreen uv run --locked pytest tests/test_desktop_macos_windows.py tests/test_platform_support.py -m "not gui" -q
```

CI 的 macOS job 运行 T1/T2 中的平台用例，并完成一次未签名 `.app`/`.dmg` 打包冒烟，不启动 GUI。离屏平台下无法验证真实 NSWindow，因此 Cocoa 断言会跳过而不是假通过；真实窗口行为仍需按 T3 在本机验证。

### T3：真实窗口（本机）

```bash
uv run --locked pytest -m gui -v
```

该 lane 需要 `cocoa` 平台、真实登录会话，以及环境准备中 `--extra macos` 安装的 PyObjC；`QT_QPA_PLATFORM=offscreen` 时用例显式 skip。当前包含：

- 桌宠窗口为 floating level，且加入所有 Space、不随应用失活隐藏；
- 气泡输入框可获得焦点并接收键入。

其余交互按下面的清单手工验证。

## 3. 手工检查表

| 编号 | 操作 | 预期 |
| --- | --- | --- |
| M1 | 双击 `start-fireflyccw.command`（源码 checkout） | 终端打开并显示启动进度；依赖同步完成后出现桌宠与对话窗口。应用输出只写入 `~/Library/Logs/FireFlyCCW/launcher.log`（HOME 不可写时回退到 `$TMPDIR/fireflyccw/launcher.log`），不再写入仓库或 `.app` |
| M2 | 在未安装 `uv` 的机器上运行启动器 | 打印官方安装命令并退出，不自动下载安装 |
| M3 | 挂载 `FireFlyCCW.dmg`，把应用拖入“应用程序”后首次打开 | 首次启动创建 `~/.fireflycw/venv` 并安装依赖；日志写入 `~/.fireflycw/logs/launcher.log`；需要联网 |
| M4 | 未移除 quarantine 时直接双击 `.app` | 被 Gatekeeper 拦截；右键“打开”或执行 `xattr -dr com.apple.quarantine /Applications/FireFlyCCW.app` 后可启动 |
| M5 | 拖动桌宠 | 窗口跟随鼠标移动，松开后位置写入设置，重启后保持 |
| M6 | 在桌宠上滚轮 | 以约 1.08 倍缩放，宽度限制在 240–900 之间，重启后保持 |
| M7 | 右键桌宠 | 弹出菜单，菜单项可点击且不抢焦点 |
| M8 | 双击桌宠 | 打开对话窗口，桌宠不因双击被拖走 |
| M9 | 让桌宠保持最前，切换到 Finder/Safari | 桌宠仍可见，不随应用失活隐藏；其他应用可正常获得键盘焦点 |
| M10 | 把桌宠拖到另一个 Space / 全屏应用上 | 桌宠跟随显示，不把用户拉回原 Space |
| M11 | 点击气泡输入框并键入，按 Enter | 输入框获得焦点且可输入；Enter 提交，气泡显示“你：…”回显并发送请求 |
| M12 | 输入时按 Esc | 清空输入并退出编辑态，气泡恢复非激活悬浮 |
| M13 | 点击气泡“接着聊”/快捷回复/静音 | 分别打开会话、发送对应快捷回复、暂停自动看屏 1 小时 |
| M14 | 首次触发看屏（或点击对话窗口的“看看屏幕”） | 弹出屏幕录制授权；拒绝后打开“系统设置 → 隐私与安全性 → 屏幕录制”，气泡给出提示，且只提示一次 |
| M15 | 在系统设置中授权后重启应用再触发看屏 | 能读取窗口标题与画面，看屏结果正常 |
| M16 | 重置权限：`tccutil reset ScreenCapture com.fireflyccw.app` 后重启 | 再次触发时应重新请求权限。源码运行时权限记在启动它的终端/IDE 上，需对相应宿主重置 |
| M17 | 拒绝授权期间使用桌宠聊天 | 聊天、气泡和窗口交互不受影响；仅看屏能力受限 |
| M18 | 从 Finder 启动 `.app`，不设置 `FIREFLY_ENV_FILE` | 不读取 `.app` 旁的 `.env`；应用内“设置”中的配置生效 |
| M19 | 设置 `FIREFLY_ENV_FILE=/绝对路径/.env` 后从终端启动 | 读取指定文件；本地设置文件存在时仍以本地设置为准 |
| M20 | 打开 `.app` 后检查 Dock/菜单栏 | 应用有 Dock 图标和菜单栏；关闭主窗口后桌宠行为符合设置，不出现无法退出的残留进程 |
| M21 | 安装 `officecli` 后编辑 DOCX；卸载后再试 | 安装时可编辑；未安装时给出可理解的失败提示，不崩溃 |
| M22 | 在“设置”中切换主题/强调色 | 气泡、桌宠和对话窗口同步换色，无闪烁或残留旧配色 |

## 4. 回归范围

- Windows 安装包/便携包启动、`run_command` PowerShell 行为不变。
- macOS 源码启动与 `.dmg` 启动都走 `fireflyccw desktop`，三模式对话、设置、附件解析不应退化。
- `pip install -e .`（不带 extras）不安装 PyObjC，Cocoa 用例应 skip 而不是报错。

## 5. 记录方式

在 PR 或任务报告中附上：

- macOS 版本、芯片型号、是否 Apple Silicon；
- 执行的命令与通过/失败计数；
- M3/M4/M14/M15 的截图或日志片段；
- 未通过项的复现步骤和 `~/Library/Logs/FireFlyCCW/launcher.log`（源码启动器）或 `~/.fireflycw/logs/launcher.log`（打包启动器）、`desktop-error.log` 的相关行。
