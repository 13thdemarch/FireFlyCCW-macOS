## Title

feat(tutor): add an opt-in Tutor Mode for language-learning topics

## Summary

A switch and a free-text instruction in Settings › Chat mode. When the switch is on and the text is non-empty,
the chat system prompt gains one delimited section after the existing persona; every other mode and every empty
state is byte-identical to today.

```text
src/fireflyccw/tutor/
├── store.py     # read/write ~/.fireflycw/tutor-settings.json (atomic, defensive)
├── prompt.py    # build the block; append only when enabled
└── bridge.py    # QWebChannel object: load() / save(enabled, prompt)
```

```diff
 runtime.py
   _prompts()["chat"]
-    build_chat_persona_core() + …
+    build_chat_persona_core() + … + tutor_suffix()

 conversation/window.py
   self.preferences = PreferencesBridge(self)
+  self.tutor = TutorBridge(self)
   channel.registerObject("preferences", self.preferences)
+  channel.registerObject("tutor", self.tutor)

 conversation/web/index.html
   #chat-settings
+    tutor-enabled   (switch)
+    tutor-prompt    (textarea, 20000-char cap enforced on save)
+    tutor-counter   (87 / 20000)
+    tutor-save      (disabled until the bridge has loaded)
+    tutor-status    (role="status" aria-live="polite")
```

The block is a suffix, never a prefix: the persona, the hard boundaries and every mode-specific entry keep
their position and text. The block itself states that boundaries and identity win over the user's instruction,
and that non-language topics are answered in character.

## Evidence

- **Before:** pasting 20 001 characters saved silently and truncated the text to 20 000.
  **After:** the save is refused, the editor keeps all 20 001 characters, and the counter turns red:

  ```text
  CDP, real window: tutor-counter "0 / 20000"
                    after paste  "20001 / 20000" (is-over)
                    save         "家教设定最多 20000 个字符。"   textarea still 20001 chars
  ```

- **Before:** a settings path frozen at import made `--data-dir` / `FIREFLY_DATA_DIR` a silent no-op.
  **After:** `tutor_suffix()` resolves `store_path()` per call; regression test asserts the module constant is
  `None` by default and that a later environment change is honoured.

- Test results on the stacked branch: **41 passed** for the tutor and i18n guard suites; on `main`
  (fork) **63 passed** for the same set plus the web-syntax gate. `check_i18n.py` reports
  `2645 keys, 1251 tr() sites, 0 sinks` on the PR branch.
- Manual run of the rebuilt `.app`: save → `家教设定已保存`, store `{"enabled": true, "prompt": "…"}`, English UI
  shows "Tutor mode" / "Tutor instruction" / "Save".

## Merge Danger

**Door:** two-way. The feature ships off by default, the setting is one JSON file, and deleting it restores the
previous prompt exactly.

**Blast Radius:** chat prompt only, and only while enabled. Code, writing, screen companion and CLI entry points
keep their current text; the diff outside `src/fireflyccw/tutor/` is 9 lines.

## What changed

- `src/fireflyccw/tutor/store.py` — `TutorSettings`, `store_path()` (mirrors the other `.fireflycw` files and
  honours `FIREFLY_DATA_DIR`), `load_settings()` falling back to "off" on any corruption, `save_settings()`
  rejecting prompts over `MAX_PROMPT_CHARS = 20000` and writing through a temp file + `os.replace`.
- `src/fireflyccw/tutor/prompt.py` — `build_tutor_block()` (Chinese source text wrapped in `tr()`) and
  `tutor_suffix()` returning `""` unless the store says enabled with a non-empty prompt.
- `src/fireflyccw/tutor/bridge.py` — `TutorBridge(QObject)` with `load()` / `save(enabled, prompt)` returning
  `{ok, enabled, prompt, message}`; store and OS errors become translated messages rather than exceptions.
- `src/fireflyccw/runtime.py` — one import, one `+ tutor_suffix()` at the end of the chat entry.
- `src/fireflyccw/conversation/window.py` — registers the bridge next to `preferences`.
- `conversation/web/{index.html,app.js,style.css}` — the settings group, the counter, the dirty indicator, and a
  save path that never overwrites what the user typed when the save fails.
- `src/fireflyccw/i18n/en-US.json` — 14 new keys.
- `tests/test_tutor_{store,prompt,prompt_injection,bridge,ui}.py` — 36 tests covering persistence, corruption,
  the length rule, prompt ordering, the bridge contract and the JS wiring.

## Stacked base

Tutor Mode needs `tr()` and the `en-US` catalogue, so this branch sits on top of `pr/english-ui` (which sits on
`pr/macos-support`). It was replayed onto `f452073` with no conflicts; the tutor commits are the only content,
nine commits, 20 files, +627/−1. If those two PRs are merged differently, rebase with
`git rebase --onto upstream/main <old-base> pr/tutor-mode` and re-run the four tutor test files.

## 中文摘要

在「设置 › 聊天模式」里新增「家教模式」开关和一个自由文本设定框。开启且文本非空时，聊天系统提示词末尾
追加一段带分隔符的家教设定；其他模式、空设定、开关关闭时提示词与现状逐字节一致。设定中明确要求身份与
安全边界优先，且非语言学习话题仍以流萤身份自然回复。设定保存在 `~/.fireflycw/tutor-settings.json`，
上限 20000 字符，超长时拒绝保存并保留已输入内容。该分支依赖 `pr/english-ui`（需要 `tr()` 与英文词表），
在其之上叠加 9 个提交。
