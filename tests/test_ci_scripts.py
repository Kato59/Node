"""The helper scripts that CI/CD runs (``scripts/commit_lint.py``), exercised as CI runs them."""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
COMMIT_LINT = ROOT / "scripts" / "commit_lint.py"


def _lint(*args: str, stdin: str = "", cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(COMMIT_LINT), *args],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=cwd,
        timeout=60,
        check=False,
    )


@pytest.mark.parametrize(
    "subject",
    [
        "feat: add GET /version",
        "fix(storage): retry on busy",
        "docs(adr): add 0006 cicd and staging hosting",
        "ci: add commits job",
        "feat(api)!: drop legacy field",
        "revert: feat: add GET /version",
        "docs: update spec.md for task 4",
    ],
)
def test_conventional_subjects_pass(subject: str) -> None:
    assert _lint(stdin=subject + "\n").returncode == 0


@pytest.mark.parametrize(
    "subject",
    [
        "wip test",  # the audit commit of Task 4
        "Add version endpoint",
        "feat:missing space",
        "feat(API): uppercase scope",
        "feature: unknown type",
        "fix: trailing period.",
        "fixup! feat: add GET /version",
        "feat: " + "x" * 100,
    ],
)
def test_non_conventional_subjects_fail(subject: str) -> None:
    result = _lint(stdin=subject + "\n")

    assert result.returncode == 1
    assert "::error::" in result.stdout


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def test_range_mode_checks_each_commit_and_skips_merges(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "chore: base")
    base = _git(tmp_path, "rev-parse", "HEAD")
    _git(tmp_path, "checkout", "-q", "-b", "pr")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "feat: good")
    _git(tmp_path, "checkout", "-q", "main")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "chore: on main")
    _git(tmp_path, "checkout", "-q", "pr")
    _git(tmp_path, "merge", "-q", "--no-ff", "main", "-m", "Merge branch 'main' into pr")

    assert _lint(f"{base}..HEAD", cwd=tmp_path).returncode == 0

    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "wip test")
    failed = _lint(f"{base}..HEAD", cwd=tmp_path)

    assert failed.returncode == 1
    assert "'wip test'" in failed.stdout
    assert "3 checked, 1 failed" in failed.stdout  # merge commit not counted
