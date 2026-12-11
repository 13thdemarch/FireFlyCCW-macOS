# Upstream PR handoff

Three branches are ready to publish against `whereareme/FireFlyCCW`:

| Branch | Tip | Base | PR text |
| --- | --- | --- | --- |
| `pr/macos-support` | `906c13a` | `v0.2.0` (`8873974`) | [`macos-support.md`](macos-support.md) |
| `pr/english-ui` | `f452073` | `pr/macos-support` (`906c13a`) | [`english-ui.md`](english-ui.md) |
| `pr/tutor-mode` | `e1bd949` | `pr/english-ui` (`f452073`) | [`tutor-mode.md`](tutor-mode.md) |

Both branches were rebuilt from the upstream tag, not from the fork's `main`, so they exclude the fork's
updater feed, the local merge of `v0.1.3`, the `.gitignore` chore and `.superpowers/`. The macOS branch is
14 commits: the follow-up fixes `7c44370`, `c7c9afa`, `09aa43e` and `4989c6e` are squashed into the commits
they fix, and the later macOS work from the fork is folded into the relevant commits. The English branch adds
5 commits: the 25-commit history was regrouped into core/catalogue, web runtime, Python surfaces, switch
fixes and the startup-language fix (`be4d6b7`). Every commit is authored and committed as the fork maintainer,
with no build-machine identity in either range.

## Push

The branches live in this checkout only. From the repository root:

```bash
# origin is the fork (SSH); push both branches there first.
git push -u origin pr/macos-support
git push -u origin pr/english-ui
git push -u origin pr/tutor-mode
```

`origin` must point at the fork (`git remote -v`). Never push to `upstream`; the PR is opened from the fork's
branches. The branches were rebuilt, so pushing them requires `--force-with-lease` if they already exist on
`origin`.

## Open the PRs

1. Open `pr/macos-support` against `whereareme/FireFlyCCW:main` and paste the contents of
   [`macos-support.md`](macos-support.md).
2. Open `pr/english-ui` against `whereareme/FireFlyCCW:main` as well. Because it is stacked, set its base branch
   to `pr/macos-support` in the PR UI if GitHub allows cross-fork branch bases; otherwise state in the body that
   it should be reviewed and merged after the macOS PR. Once the macOS PR merges, retarget the English PR to
   `main` and rebase it (`git rebase --onto upstream/main 906c13a pr/english-ui`) so the diff shrinks to the
   five i18n commits.
3. If upstream has moved past `v0.2.0`, rebase each branch first:
   `git rebase --onto upstream/main v0.2.0 pr/macos-support`, then
   `git rebase --onto pr/macos-support 906c13a pr/english-ui` (or replay the two cherry-pick groups from the
   PR descriptions). Re-run the validation commands in each PR text after rebasing.

## What to expect

- The macOS PR touches 41 files (+3254/−91) and is self-contained: no i18n files, raw Chinese literals where the
  fork had `tr()`. It was rebuilt as 14 commits (13 plus the squircle icon and its build fix), down from 16.
- The English PR adds 5 commits on top (102 files, +9444/−2315 vs the macOS branch; 17 commits and 128 files
  from `v0.2.0`); the catalogue `src/fireflyccw/i18n/en-US.json` is most of the line count and is data, not
  logic. Offer to split it if the maintainer prefers smaller reviews.
- Full pytest reports **39 failed** on the rebuilt macOS branch (**900 passed**, 19 skipped, 649 subtests,
  157.69s) and on the English branch (**986 passed**, 19 skipped, 649 subtests, 166.28s), with the **same 39
  node ids** in both runs and on the fork's `main`; they are pre-existing failures in the original repository,
  not regressions from these branches. Each PR text records the failure areas and the run counts.
- `check_i18n.py` reports `2629 keys, 1245 tr() sites, 0 sinks`; `check_package.py` and the three Node
  harnesses pass on the English branch.
- The macOS build was **not** run locally because `uv` is not installed on the build machine (and the script
  refuses non-Apple-Silicon hosts). CI installs `uv` with `astral-sh/setup-uv`, and the macOS job now runs
  `scripts/build_macos_release.py --dist-dir /tmp/ffccw-dist` and asserts the `.app` and `.dmg` exist, so the
  first real DMG build happens in CI rather than on this machine. The DMG remains unsigned, not notarized and
  Apple Silicon only.

## Where these files live

This `docs/pr/` directory is committed on the local `pr/descriptions` branch (off `main`) so the PR branches stay
clean. It is not part of either upstream PR.
