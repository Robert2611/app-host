"""Check that every commit of a pull request is a Conventional Commit.

release-please computes the next version from these messages (fix: patch,
feat: minor, ! or a BREAKING CHANGE footer: major, before 1.0 minor), so a
commit it can't read is left out of the version and the changelog.
Merge commits are skipped: release-please ignores them too.

    python ci/check_commits.py <base sha> <head sha>
"""

import re
import subprocess
import sys

TYPES = ("feat", "fix", "perf", "revert", "docs", "refactor", "test", "ci", "build", "chore", "style")
SUBJECT = re.compile(rf"^(?:{'|'.join(TYPES)})(?:\([a-z0-9._/-]+\))?!?: \S.*$")


def problem(subject: str) -> str | None:
    """Why a commit subject isn't a Conventional Commit, or None."""
    if SUBJECT.fullmatch(subject):
        return None
    head = subject.split(":", 1)[0]
    kind = re.sub(r"\(.*\)|!", "", head)
    if ":" in subject and kind.lower() in TYPES and kind != kind.lower():
        return "the type is lowercase"
    if ":" in subject and kind not in TYPES:
        return f"unknown type {kind!r} (allowed: {', '.join(TYPES)})"
    return "expected '<type>: <description>', e.g. 'fix: keep the NAS marker'"


def commits(base: str, head: str) -> list[tuple[str, str]]:
    out = subprocess.run(["git", "log", "--no-merges", "--format=%h%x00%s", f"{base}..{head}"],
                         capture_output=True, text=True, check=True).stdout
    return [tuple(line.split("\0", 1)) for line in out.splitlines() if line]


def main(argv: list[str]) -> int:
    base, head = argv
    found = commits(base, head)
    bad = [(sha, subject, why) for sha, subject in found if (why := problem(subject))]
    for sha, subject, why in bad:
        print(f"::error::{sha} {subject!r}: {why}")
    if bad:
        print("Fix the message on your branch (git commit --amend, or git rebase with reword) and push "
              "with --force-with-lease. See 'Commit messages and versions' in CLAUDE.md.")
        return 1
    print(f"{len(found)} commits are Conventional Commits")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
