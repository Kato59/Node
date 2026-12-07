"""Cross-platform task runner: setup, lint, test, check.

Usage:  python scripts/check.py {setup|lint|test|check}

All tools run from the project's .venv, so the same command works in PowerShell,
cmd, Git Bash and the pre-commit hook.
"""

import os
import subprocess
import sys
import venv
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv"
VENV_PY = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

LINT_STEPS: list[tuple[str, list[str]]] = [
    ("ruff format --check", ["-m", "ruff", "format", "--check", "."]),
    ("ruff check", ["-m", "ruff", "check", "."]),
    ("mypy --strict", ["-m", "mypy"]),
]
TEST_STEPS: list[tuple[str, list[str]]] = [
    ("import fintrack", ["-c", "import fintrack, fintrack.main; print(fintrack.__version__)"]),
    ("pytest", ["-m", "pytest", "-q"]),
]


def _run(title: str, args: list[str]) -> bool:
    print(f"==> {title}", flush=True)
    ok = subprocess.run(args, cwd=ROOT, check=False).returncode == 0
    print(f"    {'OK' if ok else 'FAILED'}: {title}", flush=True)
    return ok


def _python() -> str:
    if not VENV_PY.exists():
        sys.exit(f"{VENV_PY} not found. Run: python scripts/check.py setup")
    return str(VENV_PY)


def _run_steps(steps: list[tuple[str, list[str]]]) -> int:
    py = _python()
    # Run every step (no fail-fast) so one run reports all problems.
    failed = [title for title, args in steps if not _run(title, [py, *args])]
    if failed:
        print(f"\nFAILED: {', '.join(failed)}", file=sys.stderr)
        return 1
    print("\nAll checks passed.")
    return 0


def setup() -> int:
    if not VENV_PY.exists():
        print(f"==> creating {VENV}")
        venv.create(VENV, with_pip=True)
    steps = [
        ("upgrade pip", [str(VENV_PY), "-m", "pip", "install", "-q", "--upgrade", "pip"]),
        ("install fintrack[dev]", [str(VENV_PY), "-m", "pip", "install", "-q", "-e", ".[dev]"]),
        ("enable git hooks", ["git", "config", "core.hooksPath", ".githooks"]),
    ]
    return 0 if all(_run(title, args) for title, args in steps) else 1


def lint() -> int:
    return _run_steps(LINT_STEPS)


def test() -> int:
    return _run_steps(TEST_STEPS)


def check() -> int:
    return _run_steps(LINT_STEPS + TEST_STEPS)


COMMANDS: dict[str, Callable[[], int]] = {
    "setup": setup,
    "lint": lint,
    "test": test,
    "check": check,
}


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in COMMANDS:
        print(f"usage: python scripts/check.py {{{'|'.join(COMMANDS)}}}", file=sys.stderr)
        return 2
    return COMMANDS[argv[0]]()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
