# Upstream PR handoff

Two branches are ready to publish against `whereareme/FireFlyCCW`:

| Branch | Tip | Base | PR text |
| --- | --- | --- | --- |
| `pr/macos-support` | `a1b999c` | `v0.2.0` (`8873974`) | [`macos-support.md`](macos-support.md) |
| `pr/english-ui` | `48b6d2f` | `pr/macos-support` | [`english-ui.md`](english-ui.md) |

Both branches were rebuilt from the upstream tag, not from the fork's `main`, so they exclude the fork's
updater feed, the local merge of `v0.1.3`, the `.gitignore` chore and `.superpowers/`.

## Push

The branches live in this checkout only. From the repository root:

```bash
# origin is the fork (SSH); push both branches there first.
git push -u origin pr/macos-support
git push -u origin pr/english-ui
```

`origin` must point at the fork (`git remote -v`). Never push to `upstream`; the PR is opened from the fork's
branches.

## Open the PRs

1. Open `pr/macos-support` against `whereareme/FireFlyCCW:main` and paste the contents of
   [`macos-support.md`](macos-support.md).
2. Open `pr/english-ui` against `whereareme/FireFlyCCW:main` as well. Because it is stacked, set its base branch
   to `pr/macos-support` in the PR UI if GitHub allows cross-fork branch bases; otherwise state in the body that
   it should be reviewed and merged after the macOS PR. Once the macOS PR merges, retarget the English PR to
   `main` and rebase it (`git rebase --onto main a1b999c pr/english-ui`) so the diff shrinks to the i18n commits.
3. If upstream has moved past `v0.2.0`, rebase each branch first:
   `git rebase --onto upstream/main v0.2.0 pr/macos-support`, then
   `git rebase --onto pr/macos-support a1b999c pr/english-ui` (or replay the two cherry-pick groups from the
   PR descriptions). Re-run the validation commands in each PR text after rebasing.

## What to expect

- The macOS PR touches 40 files (+2988/−83) and is self-contained: no i18n files, raw Chinese literals where the
  fork had `tr()`.
- The English PR adds 25 commits on top (101 files, +9135/−2268 vs the macOS branch); the catalogue
  `src/fireflyccw/i18n/en-US.json` is most of the line count and is data, not logic. Offer to split it if the
  maintainer prefers smaller reviews.
- Full pytest reports **39 failed** on every branch **and on the fork's `main`**; they are pre-existing failures
  in the original repository, not regressions from these branches. The exact node ids are listed in the PR texts.
- The macOS build was skipped locally because `uv` is not installed on the build machine; CI installs it with
  `astral-sh/setup-uv`. Verify `scripts/build_macos_release.py --dist-dir dist` in CI or on a machine with `uv`
  before publishing a release.

## Where these files live

This `docs/pr/` directory is committed on the local `pr/descriptions` branch (off `main`) so the PR branches stay
clean. It is not part of either upstream PR.
