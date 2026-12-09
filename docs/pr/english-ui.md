## Title

feat(i18n): add an English UI with a string-as-key catalogue and runtime language switch

## Summary

- Adds a Chinese/English UI language preference (default `zh-CN`) persisted in settings and applied at startup, before any native window is built, so English mode starts in English and does not flash Chinese first.
- Translates the PySide6 windows, the Qt WebEngine chat page, dialogs and notifications with a string-as-key catalogue (`src/fireflyccw/i18n/en-US.json`); the Chinese source string is the key, so no call sites need message IDs.
- Adds a boot gate and repaint hooks so a language switch rebuilds composed surfaces (greeting, history, hints, model labels, shortcut labels, macOS menu-bar actions) without a restart and without flashing untranslated text.
- Makes the assistant answer in the selected language by adding the instruction at request time, and translates bridge/runtime errors that reach the UI.
- Adds `scripts/check_i18n.py`, Python and Node test harnesses, and a CI gate that fails on user-visible strings that bypass the catalogue.

## What changed

### Core

- `src/fireflyccw/i18n/__init__.py` provides `tr()` for Python and the catalogue loader; unknown keys fall back to the Chinese source string.
- `preferences.py`/`settings.py` persist `ui_language` and expose it to both the Python side and the web page.
- `scripts/check_i18n.py` scans Python and JavaScript for the user-visible sinks it knows, requires those literals to pass through `tr()`/`t()`, checks the catalogue for missing/duplicate/orphan keys, and reports `0 sinks` when the scanned codebase is clean. Strings assembled from state and text that reaches the DOM by other routes are covered by the switching tests where they exist, not by the static scan.

### Web runtime

- `conversation/web/i18n.js` translates text nodes and the `data-i18n`, `data-i18n-title`, `data-i18n-placeholder`, `data-i18n-aria` attributes, records misses, and re-applies the catalogue on switch.
- The settings dialog gains a language selector; switching reloads the catalogue and repaints the page behind a boot gate so the first frame is already translated.
- `app.js`, `review.js`, `emoji-picker.js`, `ui-controls.js`, `model-picker.js`, `ui-widgets.js`, `markdown.js`, `code.js`, `workspace.js` and the remaining web modules route their strings through `t()`.

### Python surfaces

- Window chrome, menus, dialogs, tray/menu-bar actions, autostart messages, updater errors and log-facing notifications use `tr()`.
- Exception messages raised for the user (bridge errors, update errors, validation errors) are wrapped so they can be translated at render time.
- The saved language is applied before the main window and menu bar are constructed, and a language switch retranslates the native surfaces that were already built (including the macOS menu-bar actions and shortcut labels).

### Assistant language

- The chat request builder appends a language instruction derived from `ui_language`, so English mode gets English replies without changing the stored conversation.

### Tests and CI

- New tests: `test_i18n_core.py`, `test_i18n_catalog_js.py`, `test_i18n_catalog_web.py`, `test_i18n_web.py`, `test_i18n_switch.py`, `test_i18n_preferences.py`, `test_i18n_sinks.py`, `test_i18n_bridge_errors.py`, `test_i18n_assistant_language.py`, `test_check_i18n.py`.
- Harnesses: `tests/i18n_scan.py`, `tests/i18n_switch_check.cjs`, `tests/i18n_web_check.cjs`.
- The CI macOS job runs the checker and both Node harnesses, and includes the i18n test files in its pytest selection, so a newly hard-coded string that the checker can see fails the build.

## Testing

Run on macOS with `QT_QPA_PLATFORM=offscreen QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --no-sandbox"`:

- `.venv/bin/python scripts/check_i18n.py` — `i18n ok: 2629 keys, 1245 tr() sites, 0 sinks`.
- `.venv/bin/python scripts/check_package.py --source-root .` — `package checks passed`.
- `node tests/i18n_switch_check.cjs` — `PASS i18n switch`.
- `node tests/i18n_web_check.cjs` — `PASS i18n web runtime`.
- `node tests/platform_check.cjs` — `platform checks passed`.
- `.venv/bin/python -m pytest -q` — **39 failed, 986 passed, 19 skipped, 649 subtests passed** (166.28s, 2026-12-09). The failing node ids are exactly the same 39 pre-existing failures seen on `pr/macos-support` and on the fork's `main` (storage cache, code phase 2, background shell, token usage, markdown/workspace, literature search, document export, usage performance).

## Notes for the maintainer

- This PR is stacked on `pr/macos-support` (14 commits) and adds 5 commits across 102 files (+9444/−2315 vs the macOS branch). The suffix fixes from the fork's earlier attempt (`be4d6b7`) and the English limitation sentence from the later docs are folded into the last commit, so the stack is 19 commits in total and every commit is authored by the fork maintainer.
- It can be split on request into: (1) core + catalogue + web runtime + switch, (2) Python-side surfaces, (3) assistant language, (4) checker/CI gate. The catalogue is the bulk of the diff and is mostly data.
- English strings are first-pass translations and worth a native-speaker review; the catalogue is a single JSON file, so wording changes do not touch code.
- Windows behaviour is untouched; the i18n layer is platform-neutral and macOS-specific strings introduced by the base branch are included in the catalogue.
- The Chinese source string is the key by design; renaming a Chinese string means updating the catalogue key in the same commit, which the checker enforces for the sinks it scans.

## 中文说明

- 新增“界面语言”设置（默认简体中文，可切换英文），持久化后启动即生效；启动时在构建原生窗口之前应用已保存的语言，因此英文模式不会先闪出中文。
- 以中文字符串作为 key 建立英文词表，覆盖 PySide6 窗口、WebEngine 聊天页、对话框与通知；无需给调用点编号。
- 切换语言时通过启动遮罩与重绘钩子重建问候语、历史、提示、模型名、快捷键标签与菜单栏动作，无需重启，也不会先闪出未翻译文本。
- 助手按当前界面语言回复：请求时追加语言指令，桥接与运行时错误也会翻译。
- 新增 `scripts/check_i18n.py`、Python/Node 测试与 CI 门禁；检查器覆盖它登记的用户可见字符串入口，无法静态识别的动态文本由切换测试覆盖。
- 本 PR 叠加在 `pr/macos-support`（14 个提交）之上，新增 5 个提交（相对 macOS 分支 102 个文件、+9444/−2315），可按需拆分为“核心+Web 运行时”“Python 界面”“助手语言”“检查器/CI”四个 PR。
