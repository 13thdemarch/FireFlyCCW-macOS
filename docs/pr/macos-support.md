## Title

feat(macos): add first-class macOS support (platform layer, screen capture, packaging)

## Summary

- Adds a platform layer that selects the coding shell (`/bin/sh` on macOS, PowerShell on Windows), reveals files through Finder/Explorer, resolves the application icon per platform, and finds `officecli` in the macOS app locations.
- Runs the desktop pet and bubble above other apps on macOS and reads foreground context (app name, window title, bounds) through Cocoa/Quartz.
- Gates screen capture behind the macOS Screen Recording permission, explains the denial, and opens System Settings › Privacy & Security › Screen Recording.
- Ships a double-clickable unsigned `FireFlyCCW.app` / `FireFlyCCW.dmg` built from the existing uv-based runtime, plus `start-fireflyccw.command` for source checkouts.
- Adds macOS-native shortcuts (⌘N, ⌘↩), a login item backed by LaunchAgents, and a menu-bar icon; CI now runs a Windows + macOS matrix, verifies the packaged app, and publishes the DMG.

## What changed

### Platform layer

- `src/fireflyccw/platform_support.py` exposes `IS_MACOS`, `shell_spec()`, `shell_flavor_note()`, `reveal_in_file_manager()` and `app_icon_path()`. Windows behaviour is unchanged; macOS uses `/bin/sh -c` (so `&&`, pipes and heredocs work) and `open -R` for reveal.
- Coding prompts and tool docs no longer assume PowerShell; the shell note is chosen at runtime.
- `officecli` lookup checks the macOS-specific install locations in addition to the previous candidates.
- `src/fireflyccw/conversation/web/platform.js` carries the platform from the session payload to the page so shortcut labels use the right modifier without user-agent sniffing.

### Windows and pet behaviour

- `desktop.py`, the pet window and the bubble keep visible/focusable window flags stable across focus changes on macOS.
- `macos_desktop.py` reads the frontmost application, window title, window bounds, fullscreen state, idle time, and captures the main display as PNG. Multi-monitor setups capture the main display only.

### Capture permission

- `screen_companion.py` checks `has_screen_recording_permission()` before capturing, notifies once when access is missing, requests access, and opens the Screen Recording settings pane. Before authorization the companion only sees the foreground app name, not window content.

### Packaging

- `scripts/build_macos_release.py` assembles an unsigned `.app` and `.dmg`: standalone CPython 3.12, a bundled `uv`, the application wheel and `requirements.lock.txt`; `packaging/macos/runtime-launcher.sh` creates a private venv on first launch; the packaged app logs to `~/.fireflycw/logs/launcher.log`, while the source launcher `start-fireflyccw.command` writes to `~/Library/Logs/FireFlyCCW/launcher.log` (falling back to `$TMPDIR`), so neither writes into the checkout or the bundle.
- The build refuses non-Apple-Silicon hosts instead of publishing a mislabelled artifact.
- `packaging/macos/Info.plist` declares macOS 14+, `firefly.icns` is generated from the existing avatar, and `start-fireflyccw.command` runs `uv sync --locked --inexact --extra macos --python 3.12` without installing `uv` silently, and keeps its log outside the repository.
- `pyproject.toml` gains a `macos` extra (`pyobjc-framework-cocoa`, `pyobjc-framework-quartz`) with a matching `uv.lock`.

### CI

- `ci.yml` runs a `windows-latest` / `macos-latest` matrix. The macOS job installs `--extra dev --extra macos`, runs the platform and macOS test files plus `check_package.py`, then builds the unsigned `.app`/`.dmg` as a smoke test and asserts both artifacts exist; it publishes nothing.
- `release.yml` adds a macOS job that builds the DMG, verifies the package, and attaches it to the GitHub release with first-launch quarantine instructions.

### Docs and tests

- `docs/TESTING-macos.md` is a hands-on checklist for source launch, DMG install, permissions and data directories; the macOS section of `docs/DEPLOYMENT.md` covers the release side.
- New tests: `test_platform_support.py`, `test_desktop_macos_windows.py`, `test_macos_desktop.py`, `test_macos_gui.py`, `test_screen_companion_permission.py`, `test_coding_shell_platform.py`, `test_review_platform_paths.py`, `test_macos_native.py`, `test_build_macos_release.py`, `test_autostart.py`, plus `tests/platform_check.cjs`.

## Testing

Run on macOS 14+ (Apple Silicon) with `QT_QPA_PLATFORM=offscreen QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --no-sandbox"`:

- `.venv/bin/python -m pytest -q` — **39 failed, 900 passed, 19 skipped, 649 subtests passed** (157.69s, 2026-12-09). The same 39 node ids fail on the fork's `main`; they are pre-existing failures in the original repository (storage cache, code phase 2, background shell, token usage, markdown/workspace, literature search, document export, usage performance), not regressions from this branch.
- `scripts/build_macos_release.py --dist-dir /tmp/ffccw-dist` — **not run locally**: the build needs a `uv` binary and `uv` is not installed on this machine (not on `PATH`, nor in `~/.local/bin`, `~/.cargo/bin`, `/opt/homebrew/bin`, `/usr/local/bin`). The CI macOS job now runs exactly this command and fails if `FireFlyCCW.app` or `FireFlyCCW.dmg` is missing, so the first real build happens in this PR's CI run. `tests/test_build_macos_release.py` passes in the suite above.
- `scripts/check_i18n.py` — not run: the checker is introduced by the English-UI PR, and this branch deliberately contains no i18n files.

## Notes for the maintainer

- Windows behaviour is untouched: every macOS code path is gated by `sys.platform`/`IS_MACOS`, and the existing Windows tests keep passing (apart from the pre-existing failures noted above).
- The branch is 13 commits on top of `v0.2.0`, rebuilt for review: the follow-up fixes `7c44370`, `c7c9afa`, `09aa43e` and `4989c6e` are squashed into the commits they fix, and the later macOS work from the fork (launcher log location, architecture guard, `_installed_data_dir` handling, the squircle app icon, officecli locations, native test guard, and this testing checklist) is folded into the relevant commits. It does not include the fork's updater feed, local merge commits or the `.gitignore` chore.
- `src/fireflyccw/i18n/en-US.json` is intentionally absent from this branch. The native strings added here (`autostart.py`, `menu_bar.py`, the ⌘ shortcut labels) are raw Chinese literals and are translated by the stacked English-UI PR, so this branch stays self-contained and reviewable on its own.
- The DMG is unsigned and not notarized; users must right-click → Open or clear the quarantine attribute. Signing/notarization is deliberately out of scope. The package is Apple Silicon only.

## 中文说明

- 新增平台层：macOS 使用 `/bin/sh` 执行命令、Finder 定位文件、按平台选择图标，并检查 macOS 的 `officecli` 安装位置；Windows 行为保持不变。
- 桌面宠物与气泡在 macOS 上可置顶显示，并通过 Cocoa/Quartz 读取前台应用、窗口标题、窗口位置与全屏状态；截图只覆盖主显示器。
- 屏幕截图前检查“屏幕录制”权限；被拒绝时说明原因并打开“系统设置 → 隐私与安全性 → 屏幕录制”，授权前只能看到前台应用名称。
- 提供未签名的 `FireFlyCCW.app` / `.dmg` 打包脚本和源码启动脚本 `start-fireflyccw.command`；源码启动日志写入 `~/Library/Logs/FireFlyCCW/`（HOME 不可写时回退到 `$TMPDIR`），打包应用日志写入 `~/.fireflycw/logs/`；打包仅支持 Apple Silicon。
- CI 增加 Windows + macOS 矩阵：macOS 任务安装 PyObjC、运行平台相关测试，并构建一次未签名安装包做冒烟检查；发布任务负责上传 DMG。
- 新增 macOS 原生快捷键（⌘N、⌘↩）、LaunchAgents 登录项和菜单栏图标；Windows 代码路径全部由 `sys.platform` 隔离。
- 应用图标按 macOS 规范渲染成圆角（squircle）：824 px 画面居中于 1024 px 画布，带柔和阴影与 1 px 内描边，由 `scripts/make_macos_icon.py` 从 `firefly_avatar.png` 重新生成。
- 本分支基于 `v0.2.0`，共 13 个提交；原有后续修复已 squash 进对应提交，不包含 fork 的更新源改动；英文界面由后续 PR 叠加提供。
