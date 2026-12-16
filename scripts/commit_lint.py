"""Conventional Commits check for the commits of a pull request (CI job ``commits``).

Usage:
    python scripts/commit_lint.py BASE..HEAD   # every non-merge commit in the range (git log)
    git log --format=%s | python scripts/commit_lint.py   # subjects from stdin, one per line

Format (standards/checks.md): ``<type>(<scope>)?!?: <subject>``. Merge commits are skipped
(GitHub creates them when ``main`` is merged into the branch). Exit code 1 if any commit fails.
"""

import re
import subprocess
import sys

TYPES = (
    "feat",
    "fix",
    "docs",
    "style",
    "refactor",
    "perf",
    "test",
    "build",
    "ci",
    "chore",
    "revert",
)
HEADER = re.compile(rf"^(?:{'|'.join(TYPES)})(?:\([a-z0-9._/-]+\))?!?: \S.*$")
MAX_HEADER = 100


def problem(subject: str) -> str | None:
    """Why ``subject`` is not a Conventional Commits header, or ``None`` if it is."""
    if not HEADER.fullmatch(subject):
        return f"expected '<{'|'.join(TYPES)}>(<scope>)?: <subject>'"
    if len(subject) > MAX_HEADER:
        return f"header longer than {MAX_HEADER} characters"
    if subject.endswith("."):
        return "header ends with a period"
    return None


def _commits(rev_range: str) -> list[tuple[str, str]]:
    out = subprocess.run(
        ["git", "log", "--no-merges", "--format=%h%x1f%s", rev_range],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout
    parts = (line.partition("\x1f") for line in out.splitlines())
    return [(sha, subject) for sha, _, subject in parts]


def main(argv: list[str]) -> int:
    if len(argv) > 1:
        print("usage: python scripts/commit_lint.py [BASE..HEAD]", file=sys.stderr)
        return 2
    if argv:
        commits = _commits(argv[0])
    else:
        commits = [("stdin", line) for line in sys.stdin.read().splitlines() if line.strip()]
    failures = [(sha, subject, why) for sha, subject in commits if (why := problem(subject))]
    for sha, subject, why in failures:
        print(f"::error::{sha} {subject!r}: {why}")
    print(f"commit_lint: {len(commits)} checked, {len(failures)} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
