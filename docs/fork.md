# Maintaining this fork

This checkout is the `13thdemarch/FireFlyCCW-macOS` fork of
[whereareme/FireFlyCCW](https://github.com/whereareme/FireFlyCCW). `origin`
is the fork; `upstream` is the original project. This document covers the
repeatable maintenance work: syncing an upstream release, the conflict policy,
versioning, the update feed and local builds.

## What the fork changes

- **macOS port.** Native menu bar, shortcuts, login item, menu-bar icon and
  the unsigned `.dmg` build (`packaging/macos/`, `scripts/build_macos_release.py`,
  `src/fireflyccw/macos_desktop.py`, `start-fireflyccw.command`).
- **English UI.** User-visible strings go through `tr()` with the Chinese text
  as the catalogue key; `src/fireflyccw/i18n/en-US.json` holds the English
  values and the webview uses the same catalogue through the Qt bridge.
  `scripts/check_i18n.py` is the gate. See [i18n.md](i18n.md).
- **Fork update feed.** `src/fireflyccw/updater.py` points at the fork's
  releases by default (`13thdemarch/FireFlyCCW-macOS`) instead of upstream.
- **README language.** `README.md` is English and `README-CN.md` is the
  upstream Chinese text; both start with a note that this checkout is the macOS
  fork. Keep them in sync when features change.
- **Windows packaging** still follows upstream. A fork release of the Windows
  artifacts must pass `--release-base-url` to `scripts/build_windows_release.py`;
  the script's default still points at upstream.

## Syncing an upstream release

Run from a clean `main` with the `upstream` remote configured:

```bash
git remote add upstream https://github.com/whereareme/FireFlyCCW.git  # once
git switch main
.venv/bin/python scripts/sync_upstream.py v0.3.0 --dry-run   # inspect the plan
.venv/bin/python scripts/sync_upstream.py v0.3.0             # do the sync
```

The script:

1. refuses a dirty tree or a missing `upstream` remote, then runs
   `git fetch upstream --tags`;
2. reports “already merged; nothing to do” when the tag is an ancestor of
   `main` (this is what `--dry-run` on `v0.2.0` does today);
3. creates `sync/<tag>` from `main` and runs `git merge --no-ff <tag>`;
4. on a conflict, groups the conflicted paths by layer, leaves the merge in
   progress and exits with code `2` — it never resolves anything;
5. after a clean merge, bumps `pyproject.toml` and `uv.lock` to
   `<upstream-version>.postN`, runs `scripts/check_i18n.py`,
   `scripts/check_package.py --source-root .`, both node i18n harnesses and
   the full pytest suite with the Qt offscreen flags;
6. prints the review → merge → build → tag → release checklist.

Useful flags:

- `--dry-run` prints the plan, including the version bump and gates, and
  changes nothing. It still refuses a dirty tree or a missing remote.
- `--no-tests` skips the node harnesses and pytest; the i18n and package
  checkers still run.

The script never pushes. Review the branch before merging it:

```bash
git diff main...sync/v0.3.0
git switch main && git merge --no-ff sync/v0.3.0
```

### Conflict policy

Take the **upstream file as the base**, then re-apply the fork changes on top.
Do not resolve a conflict by keeping the fork side wholesale; upstream fixes
and new strings are usually inside the same hunks.

- `src/fireflyccw/updater.py` is the known conflict. Re-apply the `tr()`
  wrappers (50 call sites as of v0.2.0) and the fork feed constants
  (`UPDATE_REPO`, `FIREFLY_UPDATE_REPO`, `_MIRRORED_REPO_PREFIXES`). Keep the
  legacy `whereareme` prefix only for mirrored asset URLs covered by tests.
- macOS files (`packaging/macos/`, `src/fireflyccw/macos_desktop.py`,
  `scripts/build_macos_release.py`, `start-fireflyccw.command`, macOS tests)
  keep the fork's native integration. Port upstream behavior changes into the
  macOS path instead of dropping either side.
- `src/fireflyccw/i18n/en-US.json`: take upstream's catalogue, then add the
  fork's new keys. Run `scripts/check_i18n.py`; it reports missing keys,
  orphans, placeholder mismatches and untranslated sinks.
- Everything else: prefer upstream, then re-apply any fork-specific block.

If the direction is unclear, abort with `git merge --abort` rather than
committing a half-resolved merge.

### Pytest baseline

The full suite has pre-existing failures on some hosts (notably Windows
launcher and Inno Setup checks). Before syncing, record the failing node ids in
`.superpowers/sdd/<task>/baseline.txt`, one `FAILED <node-id>` per line. The
sync script uses the newest matching file and only fails on failures outside
that set. The directory is gitignored, so the baseline is local to a maintainer
machine; without it every failure counts as new.

## Versioning

The fork publishes `<upstream-version>.postN`:

| upstream tag | fork version | fork tag |
| --- | --- | --- |
| `v0.3.0` | `0.3.0.post1` | `v0.3.0.post1` |
| `v0.3.0.post1` | `0.3.0.post2` | `v0.3.0.post2` |

The first sync of a new upstream version gets `.post1`; each later fork-only
release on the same upstream version increments the post number. The script
derives the number from the upstream tag, not from the previous local version.

## Update feed

The in-app updater reads `latest.json` from
`https://github.com/<repo>/releases/latest/download/latest.json` and downloads
the wheel assets named there. The default repo is
`13thdemarch/FireFlyCCW-macOS`. To point a build at another channel without a
code edit:

```bash
FIREFLY_UPDATE_REPO=owner/repo uv run --locked fireflyccw desktop
```

The value is a GitHub `owner/repo` pair, not a URL. A release for the fork must
publish `latest.json`, the wheel and the Windows/macOS artifacts referenced by
that manifest. Release publishing is manual; CI only builds and uploads the
unsigned `.dmg` as a workflow artifact.

## Building locally

macOS, matching CI:

```bash
uv sync --locked --extra dev
uv run --locked python scripts/build_macos_release.py --dist-dir dist
```

The result is `dist/FireFlyCCW.app` and `dist/FireFlyCCW.dmg`. The script
prints the DMG SHA-256 and never signs, notarizes or uploads. The
`macos-bundle` job in `.github/workflows/ci.yml` runs the i18n/package gates,
the node harnesses, the macOS build and uploads `FireFlyCCW.dmg` as
`FireFlyCCW-dmg`.

Before any commit, the local gates are:

```bash
.venv/bin/python scripts/check_i18n.py
.venv/bin/python scripts/check_package.py --source-root .
node tests/i18n_switch_check.cjs
node tests/i18n_web_check.cjs
QT_QPA_PLATFORM=offscreen \
QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --no-sandbox" \
.venv/bin/python -m pytest -q
```
