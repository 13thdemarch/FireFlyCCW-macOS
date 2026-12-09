## Title

feat(i18n): add an English UI with a string-as-key catalogue and runtime language switch

## Summary

- Adds a Chinese/English UI language preference (default `zh-CN`) persisted in settings and applied at startup.
- Translates the PySide6 windows, the Qt WebEngine chat page, dialogs and notifications with a string-as-key catalogue (`src/fireflyccw/i18n/en-US.json`); the Chinese source string is the key, so no call sites need message IDs.
- Adds a boot gate and repaint hooks so a language switch rebuilds composed surfaces (greeting, history, hints, model labels, shortcut labels) without a restart and without flashing untranslated text.
- Makes the assistant answer in the selected language by adding the instruction at request time, and translates bridge/runtime errors that reach the UI.
- Adds `scripts/check_i18n.py`, Python and Node test harnesses, and a CI gate that fail when a user-visible string is not translatable.

## What changed

### Core

- `src/fireflyccw/i18n/__init__.py` provides `tr()` for Python and the catalogue loader; unknown keys fall back to the Chinese source string.
- `preferences.py`/`settings.py` persist `ui_language` and expose it to both the Python side and the web page.
- `scripts/check_i18n.py` scans Python and JavaScript for user-visible sinks, requires every literal to pass through `tr()`/`t()`, checks the catalogue for missing/duplicate/orphan keys, and reports `0 sinks` when the codebase is clean.

### Web runtime

- `conversation/web/i18n.js` translates text nodes and the `data-i18n`, `data-i18n-title`, `data-i18n-placeholder`, `data-i18n-aria` attributes, records misses, and re-applies the catalogue on switch.
- The settings dialog gains a language selector; switching reloads the catalogue and repaints the page behind a boot gate so the first frame is already translated.
- `app.js`, `review.js`, `emoji-picker.js`, `ui-controls.js`, `model-picker.js`, `ui-widgets.js`, `markdown.js`, `code.js`, `workspace.js` and the remaining web modules route their strings through `t()`.

### Python surfaces

- Window chrome, menus, dialogs, tray/menu-bar actions, autostart messages, updater errors and log-facing notifications use `tr()`.
- Exception messages raised for the user (bridge errors, update errors, validation errors) are wrapped so they can be translated at render time.

### Assistant language

- The chat request builder appends a language instruction derived from `ui_language`, so English mode gets English replies without changing the stored conversation.

### Tests and CI

- New tests: `test_i18n_core.py`, `test_i18n_catalog_js.py`, `test_i18n_catalog_web.py`, `test_i18n_web.py`, `test_i18n_switch.py`, `test_i18n_preferences.py`, `test_i18n_sinks.py`, `test_i18n_bridge_errors.py`, `test_i18n_assistant_language.py`, `test_check_i18n.py`.
- Harnesses: `tests/i18n_scan.py`, `tests/i18n_switch_check.cjs`, `tests/i18n_web_check.cjs`.
- `ci.yml` runs the checker and the harnesses so a new hard-coded string fails CI.

## Testing

Run on macOS with `QT_QPA_PLATFORM=offscreen QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --no-sandbox"`:

- `python scripts/check_i18n.py` — `i18n ok: 2629 keys, 1248 tr() sites, 0 sinks`.
- `python scripts/check_package.py --source-root .` — `package checks passed`.
- `node tests/i18n_switch_check.cjs` — `PASS i18n switch`.
- `node tests/i18n_web_check.cjs` — `PASS i18n web runtime`.
- `node tests/platform_check.cjs` — `platform checks passed`.
- `pytest -q` — **39 failed, 972 passed, 19 skipped, 649 subtests passed** (163.19s). The failing node ids are exactly the same 39 pre-existing failures seen on `pr/macos-support` and on `main` (storage cache, code phase 2, background shell, token usage, markdown/workspace, literature search, document export, usage performance).

## Notes for the maintainer

- This PR is stacked on `pr/macos-support` and is large (~9k added lines across 101 files, 25 commits). It can be split on request into: (1) core + catalogue + web runtime + switch, (2) Python-side surfaces, (3) assistant language, (4) checker/CI gate. The catalogue is the bulk of the diff and is mostly data.
- English strings are first-pass translations and worth a native-speaker review; the catalogue is a single JSON file, so wording changes do not touch code.
- Windows behaviour is untouched; the i18n layer is platform-neutral and macOS-specific strings introduced by the base branch are included in the catalogue.
- The Chinese source string is the key by design; renaming a Chinese string means updating the catalogue key in the same commit, which the checker enforces.

## 中文说明

- 新增“界面语言”设置（默认简体中文，可切换英文），持久化后启动即生效。
- 以中文字符串作为 key 建立英文词表，覆盖 PySide6 窗口、WebEngine 聊天页、对话框与通知；无需给调用点编号。
- 切换语言时通过启动遮罩与重绘钩子重建问候语、历史、提示、模型名与快捷键标签，无需重启，也不会先闪出未翻译文本。
- 助手按当前界面语言回复：请求时追加语言指令，桥接与运行时错误也会翻译。
- 新增 `scripts/check_i18n.py`、Python/Node 测试与 CI 门禁，出现未走 `t()`/`tr()` 的用户可见字符串即失败。
- 本 PR 叠加在 `pr/macos-support` 之上、体量较大（约 9000 行、25 个提交），可按需拆分为“核心+Web 运行时”“Python 界面”“助手语言”“检查器/CI”四个 PR。
