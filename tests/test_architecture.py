"""Enforces the dependency rules from spec.md / ADR-0002 via static import analysis."""

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "fintrack"

FORBIDDEN: dict[str, tuple[str, ...]] = {
    "domain": ("fastapi", "starlette", "pydantic", "sqlite3", "fintrack.api", "fintrack.storage"),
    "api": ("sqlite3", "fintrack.storage"),
    "storage": ("fastapi", "starlette", "fintrack.api"),
}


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
