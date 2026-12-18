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


def _imported_names(source: str) -> set[str]:
    """Modules and ``module.name`` for every ``from module import name``, so that
    ``from fintrack_store import _store`` shows up as ``fintrack_store._store``."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def _imports(path: Path) -> set[str]:
    return _imported_names(path.read_text(encoding="utf-8"))


def _store_constructions(source: str) -> list[tuple[int, str]]:
    """Calls that build a ``STORE_CONSTRUCTORS`` object: by bare name, under an alias
    (``from fintrack_store import Store as S``) or through a module (``fs.Store(...)``)."""
    tree = ast.parse(source)
    local = {name: name for name in STORE_CONSTRUCTORS}
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("fintrack_store"):
            for alias in node.names:
                if alias.name in STORE_CONSTRUCTORS:
                    local[alias.asname or alias.name] = alias.name
                else:  # a submodule, e.g. ``from fintrack_store import _store``
                    modules.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            modules.update(
                (alias.asname or alias.name).split(".")[0]
                for alias in node.names
                if alias.name.startswith("fintrack_store")
            )
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id in local:
            found.append((node.lineno, local[func.id]))
        elif (
            isinstance(func, ast.Attribute)
            and func.attr in STORE_CONSTRUCTORS
            and isinstance(func.value, ast.Name)
            and func.value.id in modules
        ):
            found.append((node.lineno, func.attr))
    return found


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
        f"{path.relative_to(SRC)}:{line} builds {name}"
        for path in sorted(SRC.rglob("*.py"))
        if path != COMPOSITION_ROOT
        for line, name in _store_constructions(path.read_text(encoding="utf-8"))
    ]

    assert not violations, violations


def test_boundary_checks_catch_indirect_imports_and_constructions() -> None:
    """The rules above must not be bypassed by aliases or submodule imports (Task 5 audit)."""
    source = (
        "import fintrack_store as fs\n"
        "from fintrack_store import _store\n"
        "from fintrack_store import Store as S, RetryPolicy\n"
        "a = fs.Store(None)\n"
        "b = S(None)\n"
        "c = _store.SqliteConnector(':memory:')\n"
        "d = RetryPolicy()\n"
        "e = fs.Transaction  # not built here\n"
    )

    assert "fintrack_store._store" in _imported_names(source)
    assert _store_constructions(source) == [
        (4, "Store"),
        (5, "Store"),
        (6, "SqliteConnector"),
        (7, "RetryPolicy"),
    ]
    assert _store_constructions((COMPOSITION_ROOT).read_text(encoding="utf-8")), (
        "the composition root must still be recognised as building the store"
    )
