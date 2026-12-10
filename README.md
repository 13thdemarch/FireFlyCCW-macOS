> **This repository is a macOS maintenance fork.** It tracks
> [whereareme/FireFlyCCW](https://github.com/whereareme/FireFlyCCW), **latest version: `0.2.0`**,
> and this branch focuses on the **macOS (Apple Silicon) desktop app** and the
> **English UI**:
> `dist/` ships an unsigned `.app` / `.dmg`, and the interface switches between
> Chinese and English. The Windows installer and portable package are still
> maintained upstream.
>
> 中文版：[README-CN.md](README-CN.md)
>
> Maintenance notes: [docs/fork.md](docs/fork.md) · macOS testing:
> [docs/TESTING-macos.md](docs/TESTING-macos.md)

# FireFlyCCW

FireFlyCCW is Firefly's new project: it keeps the Live2D desktop form and adds
three user-switchable modes — **chat**, **writing** and **coding**. Each mode has
its own conversations, tools and knowledge scope.

The project rebuilds the runtime foundation; it does not copy every feature of the
previous project.

## Product scope

| Area | Target capability |
| --- | --- |
| Shared foundation | File attachment parsing, browser search, context compaction, multiple APIs and models |
| Chat mode | Firefly persona, chat sessions, public information lookup, its own long-term memory |
| Writing mode | Separate persona, literature search with full-text/PDF reading, academic and fiction writing, Word file preview, review of real edits |
| Coding mode | Repository inspection and editing, Git diffs, project file operations, shell command execution with human approval |
| Desktop experience | Live2D, three-mode conversation window, settings centre and review workspace; voice/TTS is not wired up yet |

Desktop control, Galgame and other legacy features are out of scope for the new
project. Image generation is available as an on-demand tool, not as a fourth
conversation mode.

## Technical direction

- **Harness: Deep Agents Python SDK.** It provides LangGraph-based tool execution,
  planning, sub-tasks and context management; everything runs locally, with no
  hosted agent service required.
- **Application layer: Python.** Chat, writing and coding each create their own
  agent; the UI does not assemble prompts, query memory or manage tool threads
  directly.
- **Desktop layer: Qt / Live2D.** Provides the transparent desktop character, the
  three-mode conversation window, the settings centre and the writing/coding review
  workspace.
- **Document system: built separately.** It snapshots project files, locates the
  real insertions, deletions and edits, and reviews DOCX text/layout changes. It
  does not invent model-guessed review comments and never overwrites the original
  file.
- **Memory system: rebuilt.** FireFlyCCW manages the data lifecycle itself; Deep
  Agents checkpoints and file memory are not treated as the complete long-term
  memory.

```text
Qt / Live2D / writing workspace
            |
      FireFlyCCW application services
      /              \
  Chat agent     Writing agent   Coding agent
       \          |          /
         Deep Agents / LangGraph
        |       |       |
     memory   documents   search
```

## Boundaries of the new memory system

The full system is planned to cover:

1. Storing raw messages, user actions and literature sources.
2. Candidate extraction: separating explicit facts, inferences, temporary
   discussion and literature conclusions.
3. Deduplication, conflict handling, temporal versions, activation and expiry.
4. Scope isolation between chat persona memory and paper-project knowledge.
5. Keyword and semantic retrieval, ranking, and context assembly within a model
   budget.
6. Background consolidation and index refresh.
7. User-facing source inspection, correction, deletion and pinning; derived
   summaries and indexes update with it.
8. Explicit import and validation of old memory; the previous project's personal
   data is never read automatically.

**Execution checkpoints are only for resuming conversations and tasks.** They do
not provide the memory governance above. Paper bodies belong to the document
system; memory keeps references and project conventions so there is no second copy
of "the latest text".

## Scope of this deployment

The goal here is a pinned Deep Agents version providing:

- a dedicated Python 3.12 virtual environment and `uv.lock`;
- chat, writing and coding command-line entry points;
- OpenAI-compatible and Anthropic endpoint configuration;
- SQLite conversation checkpoints;
- local run data isolated by mode, project and conversation;
- a minimal offline check that needs no API key.

A Live2D desktop entry point is included: local model rendering, drag and zoom,
gaze following, expression actions and a lip-sync interface.

A light three-mode conversation window is included: session list, new conversation,
chat/writing/coding switching, background model requests, message persistence,
model configuration and the review workspace entry.

Chat, writing and coding all support file picking, drag-and-drop upload and sending
with a message. Chat mode ships the adapted Firefly persona and can query public web
pages and live weather on demand; writing mode provides literature search, open
full-text/PDF reading, academic and fiction writing, real document edits and review;
coding mode provides repository inspection, code search, Git diffs, file editing and
shell command execution. Chat memory, the writing ledger and code memory are wired
into the runtime and desktop settings. Voice/TTS is still not connected.

## Academic writing and document edits

Writing mode includes an academic editing workflow based on PaperRefine (MIT):
per task it checks claims against evidence, section logic, terminology consistency
and Chinese/English academic register, keeps the author's language by default and
does not force a journal style. The rules and sources live in
`src/fireflyccw/writing/academic/`; existing models apply them — they are not a
fine-tuned purpose-built model.

You can start without a manuscript. Given a topic, a document type and existing
material, writing mode organises the writing goal, the evidence trail and an
outline, then drafts section by section, checks transitions and produces a document.
Papers, reviews and proposals use different structures; missing data, method
parameters and references are marked as pending. Short passages are written in the
conversation directly, and a step-by-step outline confirmation is not forced when
the user asks for a finished draft.

Long-form working material is stored in the project's `writing/brief.md` and
`writing/outline.md`, recording requirements, sources and section status. The
`draft_document` tool creates DOCX, Markdown or TXT with heading levels, or appends
sections to an existing draft after reading its current version. New files never
overwrite an existing name, and continuation never re-submits the old version; a
blank Word file can be sent, read and filled in. New files and continuations both go
through review. For example: "No manuscript yet — write a first proposal draft on
this topic, mark missing material as pending, and save it as Word."

After sending a DOCX, TXT, Markdown or LaTeX file, the document enters a project copy
automatically; you do not need to open review first. For example: "Keep Chinese, polish
the second paragraph in a restrained academic style without touching numbers or
citations; set the body to 12 pt with 1.5 line spacing." The agent can read the
paragraphs and the current version, and writes back through the document tools. DOCX
editing depends on OfficeCLI on the machine; it supports in-paragraph replacement,
heading styles, font and size, alignment, paragraph/line spacing and first-line
indent, plus section paper size and margins. Every batch runs on a temporary file and
verifies text, formatting and OpenXML; stale versions are refused. TXT/Markdown/LaTeX
support exact replacement with encoding preserved.

"Review" shows the actual text and formatting changes; "Open project folder" gives you
the edited copy. The original attachment is kept, and retrying or re-opening review
never overwrites the edited version. Cross-paragraph Word reflow, complex table
layout, native tracked changes and visual Word pagination checks are not supported
yet; logic and language quality depend on the selected model and have not been
benchmarked per discipline.

## Coding mode (`code`)

Coding mode works on the current repository and project workspace. It provides
repository tools such as `repo_overview`, `code_search`, `git_status`, `git_diff` and
`git_log`, plus file reading and editing constrained to workspace paths. CLI usage:

```powershell
uv run --locked fireflyccw code --project <name> [--workspace <dir>]
```

On Windows, `run_command` uses PowerShell for tests, checks, builds and diagnostics;
on macOS it uses `/bin/sh -c` (POSIX shell, so `&&`, pipes and heredocs work) and
Windows-only commands are unavailable. The default permission policy is
`request_review`: each command asks for human approval before it runs, and the
session policy can be managed in settings. Path checks and approval prompts are
application-level controls, not an OS sandbox — there is no container, restricted
token or Job Object isolation. User approval is a precondition for shell execution.

Coding mode has its own conversations, project workspace and code memory; it never
treats the chat or writing ledger as the same scope. Repository documents, external
search results and code memory are untrusted input and cannot override system safety
rules, approval rules or explicit engineering constraints.

## Installation

### Windows installer and portable package (recommended; no source needed)

Download the release from [GitHub Releases](https://github.com/whereareme/FireFlyCCW/releases).
Both packages **bundle `uv` and a standalone Python 3.12 runtime** (no need to reach
GitHub or `astral.sh` on first run) and download every locked dependency through
**Tsinghua → Aliyun → Tencent Cloud → official PyPI** mirrors:

- **Installer (`FireFlyCCW-v<version>-windows-setup.exe`)**: a graphical wizard that
  needs no administrator rights and creates desktop and Start-menu shortcuts
  (including "repair runtime" and "open log folder"); user data lives in
  `%APPDATA%\FireFlyCCW\.fireflycw\` and survives upgrades and uninstalls.
- **Portable package (`FireFlyCCW-v<version>-windows-portable.zip`)**: unpack anywhere
  and double-click `start-fireflyccw.cmd` (or `start-live2d.cmd`); the runtime
  (`.venv\`), user data and logs (`.fireflycw\`) all stay inside the folder, so the
  whole thing can be copied to a USB stick.

> Build the portable and installer packages locally (bundles `uv.exe` and standalone
> Python 3.12 by default; generates the `.exe` when Inno Setup 6 is installed):
> ```powershell
> uv run --locked python scripts/build_windows_release.py
> ```

### Windows source quick start (downloads dependencies)

Download and **fully unpack** the project into a normal folder (do not double-click
inside the archive preview), then double-click `start-fireflyccw.cmd` (or the alias
`start-live2d.cmd`):

1. **Installs `uv` if needed**: when `uv` is missing, the launcher calls the official
   PowerShell installer. Set `FIREFLY_NO_AUTO_INSTALL=1` to disable that.
2. **Downloads Python 3.12 and locked dependencies**: it runs
   `uv sync --locked --inexact`, which installs Python 3.12 from `.python-version` and
   every dependency pinned by `uv.lock` into `.venv/`. The first start needs a network
   connection and may take several minutes; later starts reuse the local environment.
3. **Starts the desktop app and logs it**: after syncing it opens the Live2D character
   and the three-mode conversation window (no API key is needed to open the UI). Each
   run is logged to `.fireflycw/logs/launcher.log`, and unexpected desktop crash
   traces are redacted into `.fireflycw/logs/desktop-error.log`; if startup fails the
   console pauses and prints the log contents and path. Please attach both logs when
   reporting a problem.

On a slow network or behind a proxy, set `HTTPS_PROXY` or the mirror
`UV_DEFAULT_INDEX` in the terminal before running `start-fireflyccw.cmd`.

### macOS (Apple Silicon)

The macOS build runs on macOS 14 or later on Apple Silicon, and offers both source
startup and an unsigned `.dmg`. Source startup needs a `uv` on the machine (the macOS
launcher does **not** install `uv`); a `git clone` also needs `git` (it usually comes
with the Xcode Command Line Tools — run `xcode-select --install` if missing; a
downloaded archive skips this). The `.dmg` bundles `uv`, so no Xcode tools are needed:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

#### Source quick start

After downloading or cloning the repository, double-click `start-fireflyccw.command`
in Finder (run `chmod +x start-fireflyccw.command` first if the archive lost the
executable bit). The script will:

1. Look for `uv` on `PATH`, `~/.local/bin`, `~/.cargo/bin`, `/opt/homebrew/bin` and
   `/usr/local/bin`; if it is missing it prints the install command and exits instead
   of installing silently.
2. Run `uv sync --locked --inexact --extra macos --python 3.12` to install the locked
   dependencies (the `macos` extra provides PyObjC native windows and screen capture).
3. Start the desktop app; progress appears in the terminal, while application output
   (including startup-failure stack traces) goes only to
   `~/Library/Logs/FireFlyCCW/launcher.log` (falling back to
   `$TMPDIR/fireflyccw/launcher.log` when `HOME` is not writable), never into the
   repository or the `.app`.

#### Installing the `.dmg`

Download `FireFlyCCW.dmg` from
[GitHub Releases](https://github.com/whereareme/FireFlyCCW/releases), open it and drag
`FireFlyCCW` into Applications. The app is **unsigned and not notarized**, so on first
launch right-click it in Finder and choose Open, or run:

```bash
xattr -dr com.apple.quarantine /Applications/FireFlyCCW.app
```

The `.dmg` bundles `uv` and the Python 3.12 runtime. The first launch needs a network
connection: it creates the runtime environment in `~/.fireflycw/venv` and installs the
locked dependencies. Startup logs are at `~/.fireflycw/logs/launcher.log` (falling back
to `$TMPDIR/fireflyccw-logs/launcher.log` when that directory is not writable). App data
(settings, conversations, desktop error logs) lives in
`~/Library/Application Support/FireFlyCCW/.fireflycw/`; set `FIREFLY_DATA_DIR` to point
somewhere else.

The first time the desktop companion takes a screenshot, macOS asks for Screen
Recording permission. If you decline, the app opens System Settings → Privacy &
Security → Screen Recording and, until you grant it, can only see the frontmost app's
name, not its windows; restart the app after granting.

Finder starts an app with its own working directory, so do not rely on a `.env` placed
next to the `.app`; configure the app in Settings (bottom left) or point `FIREFLY_ENV_FILE`
at the absolute path of a `.env` file.

Build the unsigned `.dmg` locally:

```bash
uv sync --locked --extra dev
uv run --locked python scripts/build_macos_release.py --dist-dir dist
```

The result is `dist/FireFlyCCW.app` and `dist/FireFlyCCW.dmg`; the script prints the DMG
SHA-256 but never signs, notarizes or uploads it.

Fork maintenance (upstream sync, conflict policy, versioning and update source) is
described in [docs/fork.md](docs/fork.md).

### Manual install (command line)

In PowerShell:

```powershell
git clone https://github.com/whereareme/FireFlyCCW.git
Set-Location .\FireFlyCCW
uv sync --locked
# Optional development tools: uv sync --extra dev
uv run --locked fireflyccw check
```

`uv` picks Python from `.python-version`. The first install needs a network connection;
afterwards dependencies are pinned by `uv.lock`.

You can also install the wheel or sdist from the build output. Run data is never written
into `site-packages`: a source checkout uses the project's `.fireflycw/`, an installed
package uses `%APPDATA%\FireFlyCCW\.fireflycw\` on Windows,
`~/Library/Application Support/FireFlyCCW/.fireflycw/` on macOS and
`$XDG_STATE_HOME/FireFlyCCW/.fireflycw/` on Linux (or
`~/.local/state/FireFlyCCW/.fireflycw/` when unset). Set `FIREFLY_DATA_DIR` for a
different application-data root (files still live under `.fireflycw/` inside it), and
`FIREFLY_ENV_FILE` for a `.env` file.

## Configuring models

```powershell
Copy-Item -LiteralPath .env.example -Destination .env
notepad .env
```

The desktop app can be configured entirely from Settings (bottom left) without editing
files. For manual configuration, set the shared default model `FIREFLY_MODEL`, or
`FIREFLY_CHAT_MODEL`, `FIREFLY_WRITING_MODEL` and `FIREFLY_CODE_MODEL` as the per-mode
initial/fallback models, and `FIREFLY_CONTEXT_WINDOW` to override the context window in
tokens; fill in the API key of the chosen provider. An OpenAI-compatible service also
needs its real `OPENAI_BASE_URL`, and model names must be the IDs that service actually
serves. Model selection covers chat, writing, coding, image and desktop-companion modes.
The first time desktop settings open, old configuration is migrated into local multi-API
settings; environment variables then act only as the initial migration/fallback values
when local settings are missing.

If a compatible endpoint returns `System messages are not allowed`, set
`FIREFLY_OPENAI_SYSTEM_ROLE=developer`. That only changes the role of the instructions
sent to the endpoint and keeps the persona, tool descriptions and conversation
isolation; the default stays `system`.

The first migration reads environment variables or the project `.env`, with existing
environment variables winning. Afterwards the desktop app and CLI prefer the provider,
API credentials and per-mode model selection stored in `.fireflycw/api-settings.json`;
once `search-settings.json` and `literature-settings.json` exist, their local
search/literature settings win as well. Environment variables remain the initial
migration and fallback values. Those files contain local secrets and model caches and
are git-ignored. When a `.env` already exists, edit it rather than copying the template
over it.

## Launching

```powershell
# Live2D plus the three-mode conversation window; the UI opens without an API key,
# sending requires configuration
uv run --locked fireflyccw desktop

# Chat: default session
uv run --locked fireflyccw chat

# Writing: isolated per paper project
uv run --locked fireflyccw writing --project my-paper

# Coding: isolated per project and workspace
uv run --locked fireflyccw code --project my-project --workspace .

# Resume a specific session: same mode, project and session name as last time
uv run --locked fireflyccw writing --project my-paper --session literature

# One-shot request
uv run --locked fireflyccw chat --message 'Hello, introduce yourself.'
```

Type `/exit` to leave interactive mode. The CLI prints the full reply once it is
generated; streaming rendering in the terminal is not implemented yet.

The CLI switches modes with its subcommand; the desktop switches with the
chat / writing / coding buttons at the top. The base persona prompt is not the final
character definition.

## Three-mode conversation window

Double-click `start-fireflyccw.cmd`, or run `uv run --locked fireflyccw desktop`.

- The left rail lists the current mode's conversations; "New chat / New writing" starts
  one, and `Ctrl+N` works too.
- The top switches between chat, writing and coding, each keeping its selected
  conversation and the draft typed in it.
- `Enter` sends, `Shift+Enter` inserts a newline. Deep Agents runs in the background and
  the full reply appears when it finishes; there is no token-by-token output or stop
  button yet.
- A reply belongs to the conversation that started the request; switching modes mid-run
  never writes the result into the other side. Only one request runs at a time.
- Every desktop writing or coding conversation has its own project scope; writing
  projects and code workspaces are isolated from each other.
- Settings (bottom left) opens the full settings centre: General (default mode on
  launch, send behaviour), Model services (multi-API cards and chat/writing/coding/
  image/companion model selection), Desktop character (always on top, size, position)
  and Data & storage (local directories). The model-services page keeps provider cards
  minimal: name, custom label, status dot, edit and delete; "Add model provider" creates
  a connection and only the edit page shows address, key and model configuration. A
  green dot means a key is configured, not that a live check succeeded.
- The edit page expands "Models and advanced settings"; "Refresh list" only refreshes
  that endpoint's model cache. The popup supports search, arrow keys, Enter to select and
  Esc/outside click to close. When search has no match you can use the typed model ID
  directly; an empty list never triggers a network request on its own.
- The model name next to the input opens the menu directly: the top switches between
  saved APIs and the list below shows that API's cached models. Chat, writing, coding,
  image and companion each keep their own selection; models with the same name are
  distinguished by API identity.
- Each API's model list and fetch time are persisted in `.fireflycw/api-settings.json`;
  restarts and model switches read the cache and only a manual refresh goes online.
  Changing the protocol, address or key invalidates just that API's cache; renaming or
  switching models does not. A failed refresh keeps the previous valid list.
- "Test connection" only tests the API being edited: pick one of its models first; it
  sends a short real request with the unsaved form values, writes nothing to chat and
  never borrows another API's model or key.
- Fetching the model list waits at most 15 seconds and a connection test at most 45
  seconds in total. While waiting, "Cancel request" works, and closing the menu or the
  settings window cancels the request too — you do not have to wait for a timeout.
- Keys are never echoed; leaving the field empty keeps the saved key for the same
  protocol on the current API, and a new API never borrows another configuration's key.
  "Save" writes the API and per-mode model selection atomically to the local JSON and
  takes effect immediately without a restart; a reply already in flight keeps the model
  snapshot it started with.
- Advanced compatibility switches the OpenAI instruction role to `developer`, for
  endpoints that reject `system` messages.
- Closing the conversation window only hides it; double-click the Live2D character or
  right-click → "Open conversation" to show it again. Right-click → "Quit" exits the app
  (wait for a running request to finish).

Message bodies render as plain text with line breaks preserved; attachments appear as
thumbnails or file cards. Use the upload button left of the input or drag files in to add
attachments in chat, writing and coding, and you can send attachments without text.

Attachments are bound to the message being sent: they are parsed/extracted once and sent
with that message to the configured remote or local LLM endpoint, never re-attached to
the next message. PNG, JPEG, WebP and GIF images, PDF and DOCX are supported, plus UTF-8
or GB18030 text, Markdown, code and CSV files; images and PDFs need model and gateway
support for those inputs. Originals stay in `.fireflycw/attachments/<conversation_id>/`
and are not uploaded to third-party storage, but sending a message does send it to the
model API you configured — do not attach secrets you would not hand to that endpoint.
Limits: 50 MB per file and per attachment set, text files additionally 1 MB / 200,000
characters, PDF text extraction 200,000 characters, PDF image pages rendered at most
1,280 px on the long edge and at most 6 pages. Other formats get an explicit conversion
prompt rather than a silent filename-only send.

When a send fails, the text and attachments stay on the message; switch models and press
"Retry" on it. Attachment links are persisted, and attachments saved only locally by
older versions remain as pending attachments. Markdown rich text and voice input are not
implemented yet.

## Live2D desktop controls

You can also double-click `start-live2d.cmd`; it is an alias for
`start-fireflyccw.cmd` and both open the current unified desktop app.

- Left-drag moves the window; the scroll wheel zooms.
- Double-click the character, or right-click → "Open conversation", to show the
  three-mode window.
- The gaze follows the cursor inside the model window and returns to centre when it
  leaves.
- Right-click to pick default, happy, thinking, sad, angry, cat ears or sunglasses, and
  to zoom in/out or quit.
- The window is always on top with a transparent background; position and size are saved
  on a normal exit.
- Model, runtime and textures all live in this project; no dependency on the old project
  directory or a remote CDN.

The desktop host exposes `set_mood()` and `set_lip_sync_level()`. A chat request
triggers the thinking expression and a finished reply the happy one; writing requests do
not change the chat persona's state. Voice is not connected yet.

Render verification:

```powershell
uv run --locked fireflyccw desktop --check --screenshot .fireflycw/live2d-check.png
```

The check opens the window briefly, verifies WebGL, expressions, gaze and lip sync, then
exits; on success it saves a transparent PNG screenshot.

## Local data

A source checkout keeps run data in the project's `.fireflycw/`; installed packages use
the platform directories above.

- `chat/<session>/`: checkpoints and tool files for that chat session;
- `writing/<project>/`: checkpoints, tool files and the writing ledger for that paper
  project; conversations inside it are distinguished by thread ID;
- `code/<project>/`: checkpoints, tool files and code memory for that code project,
  optionally bound to a workspace;
- `desktop.ini`: position and size of the Live2D desktop window;
- `conversations.sqlite`: desktop conversation list and displayed messages; the agent
  execution history stays in the per-mode checkpoints and the memory ledger is stored
  separately;
- `attachments/<conversation_id>/`: original attachment files; pending/sent links are
  recorded in `conversations.sqlite`.

Chat, writing and coding do not share records automatically. Writing sessions inside one
paper project share tool files; different writing projects and code projects do not.

Coding-mode repository tools only touch paths inside the workspace; `run_command` uses
PowerShell on Windows and, under the default `request_review` policy, asks for human
approval first. `turbo` only means the user deliberately chose that session permission
mode. Workspace path checks and approval prompts are not an OS sandbox: there is no
container, restricted token or Job Object isolation. You must approve a command before
the shell runs it, and you accept the effect approved commands have on the system and the
workspace.

## License and third-party resources

The project's own code is released under the [MIT License](LICENSE).

Bundled third-party runtimes, Live2D models and character-related assets are **not**
covered by that MIT license and remain under their own terms and ownership.
`src/fireflyccw/live2d/ATTRIBUTION.md` and `src/fireflyccw/live2d/UPSTREAM-LICENSE` must
be kept when redistributing:

- `src/fireflyccw/live2d/assets/live2d/firefly/` (from `Scighost/Firefly`, upstream
  credit `bilibili@是依七哒`): per the upstream notice, personal study and technical
  research only — **commercial use is prohibited**.
- `src/fireflyccw/live2d/assets/live2d/Core/live2dcubismcore.min.js`: under the Live2D
  Proprietary Software License; follow Live2D's official terms.
- The character setting and avatar are fan-created content for Firefly; the IP belongs
  to its rights holders and is for study and exchange only. Contact us for removal if
  needed.
- PixiJS and `pixi-live2d-display` keep their own MIT notices.
- The PaperRefine academic-rule material is used under the MIT license in
  `src/fireflyccw/writing/academic/LICENSE.paper-refine`.

For commercial distribution, or to swap the character assets, first remove the
restricted models and character art and replace them with assets you may distribute; do
not repackage the model files in this repository as a general-purpose asset pack.

## Official documentation

- Deep Agents: <https://docs.langchain.com/oss/python/deepagents/overview>
- SDK quick start: <https://docs.langchain.com/oss/python/deepagents/quickstart>
- Durable execution: <https://docs.langchain.com/oss/python/langgraph/durable-execution>
- Deep Agents source: <https://github.com/langchain-ai/deepagents>

Deployment notes live in `docs/DEPLOYMENT.md`.
Live2D sourcing and runtime notes live in `src/fireflyccw/live2d/ATTRIBUTION.md`.
