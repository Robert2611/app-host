import importlib.util
import subprocess
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("check_commits", Path(__file__).parent.parent / "ci" / "check_commits.py")
check_commits = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_commits)


@pytest.mark.parametrize("subject", [
    "feat: install.sh and the self-update",
    "fix(web): verify answers 404",
    "feat!: new config.json format",
    "refactor(self_update)!: drop app-host-update --dev",
    "chore(main): release 0.2.0",  # release-please's own commit
    "revert: feat: something",
])
def test_good(subject):
    assert check_commits.problem(subject) is None


@pytest.mark.parametrize(("subject", "why"), [
    ("Update install.sh", "expected '<type>: <description>'"),
    ("feature: more", "unknown type 'feature'"),
    ("Fix: something", "the type is lowercase"),
    ("fix:no space", "expected"),
    ("fix: ", "expected"),
    ("fix(Web): x", "expected"),
])
def test_bad(subject, why):
    assert why in check_commits.problem(subject)


def git(repo, *args):
    subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True)


def test_range_skips_merges(tmp_path, capsys, monkeypatch):
    repo = str(tmp_path)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.org")
    git(repo, "config", "user.name", "t")
    git(repo, "commit", "-q", "--allow-empty", "-m", "chore: start")
    base = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    git(repo, "checkout", "-q", "-b", "side")
    git(repo, "commit", "-q", "--allow-empty", "-m", "Merge-like wording but no merge")
    git(repo, "checkout", "-q", "main")
    git(repo, "commit", "-q", "--allow-empty", "-m", "feat: a")
    git(repo, "merge", "-q", "--no-ff", "-m", "Merge branch 'side'", "side")
    monkeypatch.chdir(repo)
    assert check_commits.main([base, "HEAD"]) == 1
    out = capsys.readouterr().out
    assert "'Merge-like wording but no merge'" in out
    assert "Merge branch 'side'" not in out  # the merge commit itself is skipped
