"""Check that the title of a pull request is a Conventional Commit.

Pull requests are squash-merged with their title as the commit message, and
release-please computes the next version and the changelog from these
messages (fix: patch, feat: minor, ! after the type: major, before 1.0
minor). A title it can't read is left out of the version and the changelog.

    PR_TITLE="feat: ..." python ci/check_pr_title.py
"""

import os
import re
import sys

TYPES = ("feat", "fix", "perf", "revert", "docs", "refactor", "test", "ci", "build", "chore", "style")
TITLE = re.compile(rf"^(?:{'|'.join(TYPES)})(?:\([a-z0-9._/-]+\))?!?: \S.*$")


def problem(title: str) -> str | None:
    """Why a title isn't a Conventional Commit, or None."""
    if TITLE.fullmatch(title):
        return None
    kind = re.sub(r"\(.*\)|!", "", title.split(":", 1)[0])
    if ":" in title and kind.lower() in TYPES and kind != kind.lower():
        return "the type is lowercase"
    if ":" in title and kind not in TYPES:
        return f"unknown type {kind!r} (allowed: {', '.join(TYPES)})"
    return "expected '<type>: <description>', e.g. 'fix: keep the NAS marker'"


def main() -> int:
    title = os.environ.get("PR_TITLE", "")
    why = problem(title)
    if why:
        print(f"::error::PR title {title!r}: {why}. Edit the title; see 'Commit messages and versions' in CLAUDE.md.")
        return 1
    print(f"PR title {title!r} is a Conventional Commit")
    return 0


if __name__ == "__main__":
    sys.exit(main())
