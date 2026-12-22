# app-host

Manages self-hosted Docker apps on a Debian 13 VM: installs them, updates them
from their GitHub releases and backs up their SQLite databases to a NAS share.
Runs directly as a systemd service, not as a container, with a web UI on port 8090.

- `specification.md`: requirements (German). What app-host must do.
- `architecture.md`: how it does it (German). Directories, formats, flows.
- `plan.md`: implementation steps (German). Read it when picking up work; tick
  off items and steps when they are done, in the same commit.

## Layout

- `src/app_host/`: the service (package `app-host`)
- `client/app_host_client/`: shared code for the apps (package `app-host-client`,
  its own wheel, no dependency on the service or FastAPI)
- `client/app_host_client/schemas/`: JSON Schemas of `app.yaml` and `status.json`,
  the contract with the apps. The service depends on `app-host-client` and uses its
  code for both formats instead of keeping its own.
- `ci/`: scripts the CI runs (`check_pr_title.py`); `deploy/`: `install.sh` and the systemd unit
- `tests/`: pytest suite for both packages; `tests/browser/` tests `warning.js` in
  Chromium; `tests/integration/` runs `tests/test-app` with real Docker

## Development

```bash
python3.13 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]" -e client
python -m playwright install chromium   # for the browser tests
python -m pytest -q                  # unit and browser tests
python -m pytest -q -m integration   # needs a running Docker daemon
```

The browser tests (`tests/browser/`, Playwright) use the Chromium Playwright
installs; set `CHROMIUM_PATH` to use another one.

Python 3.13 only (the Python of Debian 13). Both packages take their version from
git with setuptools-scm, so both wheels of a release carry the same version.

## Releases and installation

- **release-please** (`.github/workflows/release-please.yml`, config in
  `release-please-config.json`, last version in `.release-please-manifest.json`)
  keeps a release pull request open on `main`: the next version and
  `CHANGELOG.md`, computed from the commits on `main` since the last release. Its branch
  isn't `claude/*`, so it never merges by itself: the owner merges it (also from
  the GitHub app) when a release is wanted. Agents never merge it.
- Merging it creates the tag `v<x.y.z>` and the GitHub release. The tag runs
  `.github/workflows/release.yml`: both wheels and `install.sh` (built by
  `deploy/build_install.py`, with the systemd unit inside) are attached. A tag
  pushed by hand works the same way.
- The secret `RELEASE_PLEASE_TOKEN`: a fine-grained token of the owner for
  this repository with "Contents" and "Pull requests" read and write.
  GitHub starts no workflows for what the default `GITHUB_TOKEN` does, so
  release-please uses it (or the release PR would get no CI and the tag no
  release workflow), and `auto-merge.yml` turns auto-merge on with it (or the
  merge would start no CI and no release-please on `main`). The release PR
  can also be updated by hand: Actions → "Release PR" → "Run workflow".
- On the VM: `sudo ./install.sh` installs or updates (see "Installation" in
  `architecture.md`). After that the UI updates app-host itself
  (`self_update.py`, `app-host-update` on the command line): pip into the running
  venv, `--check-start`, exit and systemd restarts; on failure the previous
  version's kept wheels go back in.
- `install.sh` is checked by shellcheck and run for real in the "Install test" CI job.

## Commit messages and versions

PRs are squash-merged: the PR title becomes the one commit on `main`, with no
body. release-please computes the next version and the changelog from these
commits, so **the PR title** is a Conventional Commit in English. The commits
on the branch don't count (keep them tidy anyway). The CI job "Commit
messages" (`.github/workflows/pr-title.yml`) checks the form of the title,
again whenever it is edited; the review checks that the type fits the change.

- `fix:` a bug fix → patch (0.3.1 → 0.3.2)
- `feat:` new or changed behaviour a user or an app notices → minor (0.3.1 → 0.4.0)
- `!` after the type (`feat!:`): something that stops working without action
  (a `BREAKING CHANGE:` footer doesn't survive the squash, so only `!` counts) → major; before 1.0 only minor
  (`bump-minor-pre-major`). Examples: a `format_version` apps can't read, a
  `config.json` older versions can't read, a removed setting or API route,
  `install.sh` needing new steps on an existing VM
- one PR, one type: a PR that adds a feature and fixes a bug is a `feat:`;
  if it breaks something, it gets the `!`
- `perf:` and `revert:` appear in the changelog; `docs:`, `refactor:`,
  `test:`, `ci:`, `build:`, `chore:` and `style:` don't, and alone they make no
  release
- an optional scope in lowercase: `fix(web): …`

A wrong type is fixed by editing the PR title before the merge
(`gh api -X PATCH repos/{owner}/{repo}/pulls/<n> -f title=…`); no push is needed.

## Conventions

- Code, comments, file, field and command names are in English. Only text shown
  in the UI is German.
- Commit messages use Conventional Commits in English (see "Commit messages
  and versions").
- Every step of `plan.md` ends with green CI. A new kind of check goes into
  `.github/workflows/ci.yml`.
- Changing a format in `client/app_host_client/schemas/` is a contract change: bump its
  `format_version` and keep writing the old status format (see `architecture.md`).
- Docker commands are always argument lists, never shell strings. Values from
  images, tags or logs are rendered as text in the UI, never as HTML.
- `main` is the main branch. Never push directly to `main`: push a branch and
  open a pull request against `main`.

## Automatic review and merge

Pull requests from `claude/*` branches merge without a human review:

0. **Branch:** agents push their work to a `claude/<topic>` branch and open
   the pull request from there, even when the session names another branch
   (cloud sessions get one like `ccr-…`). This rule is the permission to push
   there. A PR from any other branch misses the automatic merge.
1. **Review:** `.github/workflows/claude-review.yml` runs an independent Claude
   on every push to a PR from a branch of this repository (never forks). It
   follows `.github/REVIEW.md`, posts inline comments (**Blocking:** or **Nit:**)
   and a summary comment. The "Claude review" check fails if anything blocks.
2. **Fixing:** the agent that opened the PR subscribes to its activity and
   handles every review comment:
   - fix it and push, or reply why not
   - resolve the thread once it's handled, including nits
   - never skip or weaken a test to get green
   Each push starts the next review round.
3. **Merging:** `.github/workflows/auto-merge.yml` turns on GitHub auto-merge
   (squash) for `claude/*` PRs. GitHub merges once every required check is
   green and every conversation is resolved. Agents never merge or approve.
4. **Round limit:** after 3 rounds without passing, the review check stays red
   and the PR gets the label `needs-human`. A human then reviews and merges by
   hand.
5. **Changes to the reviewer:** the review action only runs when
   `claude-review.yml` is identical to the version on `main`. A PR that
   changes it gets a red check and `needs-human`, so a PR can never change its
   own reviewer.

PRs from other branches get the review too, but are merged by hand. Only
release-please's PR (branch `release-please--…`) skips the review: it changes
nothing but `CHANGELOG.md` and the version. Merging is
not releasing: a release needs the owner to merge the release PR (see
"Releases and installation").

**One-time setup (repository settings, done by the owner):**
- Secret `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`).
- Settings → General → Pull Requests: "Allow auto-merge"; only "Allow squash
  merging", with "Pull request title" as the default commit message (merge
  commits and rebase merging off).
- A ruleset (or branch protection) for `main`:
  - require status checks: "Commit messages", "Python tests", "Integration tests", "Install test" and "Claude review"
    (add new CI jobs here when they are added to `ci.yml`)
  - require conversation resolution before merging
  - no required approvals: agents never approve, and the owner can't approve PRs
    opened under their own account

  The auto-merge workflow refuses to run while `main` doesn't require these checks.
