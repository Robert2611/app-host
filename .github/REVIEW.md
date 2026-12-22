# Review rules for the automatic PR review

The "Claude review" workflow (`.github/workflows/claude-review.yml`) gives
these rules to an independent Claude that reviews every pull request from a
branch of this repository. Change this file to make the review stricter or more
lenient.

## What to read

- The diff (`gh pr diff`) and the PR description (`gh pr view`).
- `CLAUDE.md`: the project's rules.
- `specification.md`, `architecture.md` and `plan.md` where the diff touches
  what they describe. They are in German.
- The surrounding code of every changed function, not only the changed lines.
- The PR title: the PR is squash-merged with it as the commit message, and
  release-please makes the next version and the changelog from it.
- Earlier review comments on this PR: verify that each earlier finding is
  fixed or answered convincingly. Don't repeat a finding that was answered
  with a good reason, and don't invent new nits on unchanged code.

## Blocking findings (the check fails)

Only these block the merge:

1. **Correctness bugs** in the change: wrong behaviour, crashes, data loss,
   race conditions, resource leaks, broken error handling. Describe a concrete
   input or situation that goes wrong.
2. **Contract breakage:** a change to a format in `client/app_host_client/schemas/`
   (description file
   `app.yaml`, status file `status.json`) without a new `format_version`, the
   old status format no longer written while apps may still read it, or the
   service and `app_host_client` disagreeing about a format.
3. **Backup safety:** anything that can lose or silently skip a backup, for
   example:
   - a backup file on the NAS deleted or overwritten
   - a file written in place instead of under a temporary name and then renamed
   - a backup written without checking the marker file on the NAS
   - an update that goes ahead although the backup before it failed
   - a backup recorded as done without `integrity_check` and checksum
4. **Broken project rules** from `CLAUDE.md`, for example:
   - text shown in the UI not in German, code or comments not in English
   - a finished step or item not ticked off in `plan.md`
   - code that contradicts `specification.md` or `architecture.md` without
     changing them in the same PR
   - tests that touch the real `/var/lib/app-host`, `/etc/app-host` or a
     real NAS mount
5. **Missing tests** for changed behaviour, or tests weakened, skipped or
   deleted to get green.
6. **Security problems:**
   - secrets in the repository, or credentials written to `config.json`,
     a backup or the NAS
   - Docker or other commands built as shell strings instead of argument lists
   - values from images, tags, description files or logs rendered as HTML in
     the UI instead of text
   - a state-changing request without the `Origin` check or without auth
   - workflows that run untrusted code with secrets, injection of PR text into
     shell commands
7. **Release breakage:** changes that would break the wheels, the release
   workflow, `install.sh` or the self-update.
8. **A PR title whose type doesn't fit the whole change** (see "Commit
   messages and versions" in `CLAUDE.md`). The CI job "Commit messages" only
   checks the form; you check the meaning:
   - new or changed behaviour a user or an app notices labelled `fix:`,
     `refactor:` or `chore:` instead of `feat:`
   - a bug fix labelled `feat:`, or labelled `chore:`/`refactor:` so it is
     missing from the changelog
   - a breaking change without `!`, for example:
     a new `format_version` that apps or old app-host versions can't read,
     `config.json` or `secrets.env` an older app-host can't read after going
     back, a removed setting, API route or command, `install.sh` that needs
     new answers or steps on an existing VM
   - a `!` on a change that breaks nothing (a needless major step)

   Post it as an inline comment on the first changed line of the file the
   change is mostly about, naming the title it should have. The fix is an
   edited title, no push.

## Non-blocking findings (posted, but the check passes)

Style, naming, readability, small simplifications, documentation wording,
ideas for later. Mark them as `Nit:` at the start of the comment. Don't post
more than five nits per round.

## How to report

- Post every finding as an inline comment on the line it is about, with
  `confirmed: true`. Start with **Blocking:** or **Nit:**, say what is wrong,
  why, and what a fix looks like.
- Then post one summary comment with `gh pr comment` (format in the workflow
  prompt).
- Be specific and verifiable. If you aren't sure something is a bug, check the
  code; if you still aren't sure, it's a nit, not a blocker.
- Never approve, merge, push or change the PR. You only comment.
