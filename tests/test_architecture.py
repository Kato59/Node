"""Enforces the dependency rules from spec.md / ADR-0002 via static import analysis."""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "fintrack"
STORE_SRC = ROOT / "packages" / "fintrack-store" / "src" / "fintrack_store"

FORBIDDEN: dict[str, tuple[str, ...]] = {
    "domain": (
        "fastapi",
        "starlette",
        "pydantic",
        "sqlite3",
        "fintrack.api",
        "fintrack.storage",
        "fintrack_store",
    ),
    "api": ("sqlite3", "fintrack.storage", "fintrack_store"),
    "storage": ("fastapi", "starlette", "fintrack.api"),
}
# ADR-0007: objects of fintrack_store are assembled in the composition root only.
STORE_CONSTRUCTORS = {"Store", "SqliteConnector", "RetryPolicy"}  # Transaction: Store.transaction()
COMPOSITION_ROOT = SRC / "main.py"


def _imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


@pytest.mark.parametrize("layer", sorted(FORBIDDEN))
def test_layer_dependencies(layer: str) -> None:
    violations = [
        f"{path.relative_to(SRC)} imports {name}"
        for path in sorted((SRC / layer).rglob("*.py"))
        for name in _imports(path)
        if any(name == bad or name.startswith(bad + ".") for bad in FORBIDDEN[layer])
    ]

    assert not violations, violations


def test_fintrack_uses_only_the_public_api_of_fintrack_store() -> None:
    violations = [
        f"{path.relative_to(SRC)} imports {name}"
        for path in sorted(SRC.rglob("*.py"))
        for name in _imports(path)
        if name.startswith("fintrack_store._")
    ]

    assert not violations, violations


def test_fintrack_store_does_not_depend_on_fintrack() -> None:
    violations = [
        f"{path.relative_to(STORE_SRC)} imports {name}"
        for path in sorted(STORE_SRC.rglob("*.py"))
        for name in _imports(path)
        if name == "fintrack" or name.startswith("fintrack.")
    ]

    assert not violations, violations


def test_fintrack_store_has_no_module_level_state() -> None:
    """No module-level assignments except constants (UPPER_CASE/_PRIVATE_UPPER), type aliases
    and ``__all__``/``__version__``: every dependency comes through a constructor."""
    allowed = {"__all__", "__version__"}
    violations = []
    for path in sorted(STORE_SRC.rglob("*.py")):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            targets = [
                t.id
                for t in (node.targets if isinstance(node, ast.Assign) else [])
                if isinstance(t, ast.Name)
            ]
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                targets.append(node.target.id)
            violations += [
                f"{path.name}: {name}"
                for name in targets
                if name not in allowed and name.lstrip("_") != name.lstrip("_").upper()
            ]

    assert not violations, violations


def test_store_objects_are_built_only_in_the_composition_root() -> None:
    violations = [
        f"{path.relative_to(SRC)}:{node.lineno} builds {node.func.id}"
        for path in sorted(SRC.rglob("*.py"))
        if path != COMPOSITION_ROOT
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in STORE_CONSTRUCTORS
    ]

    assert not violations, violations
