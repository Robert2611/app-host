import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("check_pr_title", Path(__file__).parent.parent / "ci" / "check_pr_title.py")
check_pr_title = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_pr_title)


@pytest.mark.parametrize("title", [
    "feat: install.sh and the self-update",
    "fix(web): verify answers 404",
    "feat!: new config.json format",
    "refactor(self_update)!: drop app-host-update --check",
    "chore(main): release 0.2.0",  # release-please's own pull request
    "revert: feat: something",
])
def test_good(title):
    assert check_pr_title.problem(title) is None


@pytest.mark.parametrize(("title", "why"), [
    ("Update install.sh", "expected '<type>: <description>'"),
    ("feature: more", "unknown type 'feature'"),
    ("Fix: something", "the type is lowercase"),
    ("fix:no space", "expected"),
    ("fix: ", "expected"),
    ("fix(Web): x", "expected"),
    ("", "expected"),
])
def test_bad(title, why):
    assert why in check_pr_title.problem(title)


def test_main(monkeypatch, capsys):
    monkeypatch.setenv("PR_TITLE", "feat: x")
    assert check_pr_title.main() == 0
    monkeypatch.setenv("PR_TITLE", "Merge stuff")
    assert check_pr_title.main() == 1
    assert "::error::PR title 'Merge stuff'" in capsys.readouterr().out
