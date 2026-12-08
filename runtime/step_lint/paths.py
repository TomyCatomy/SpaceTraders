"""Linting every module under some roots, with steps imported from another module."""
import ast
from pathlib import Path

from runtime.step_lint.rules import Violation, lint_source
from runtime.step_lint.steps import _steps_dicts


def _dotted(file: Path, root: Path) -> str:
    """`actors/trade/steps.py` under the parent of `root` -> `actors.trade.steps` (a package: its `__init__`)."""
    parts = file.relative_to(root.parent).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _imported_steps(tree: ast.Module, modules: dict[str, Path]) -> dict[Path, set[str]]:
    """Steps that this module's classes import from other linted modules: file -> names of functions there."""
    imports = _from_imports(tree)
    found: dict[Path, set[str]] = {}
    for _, step_names in _steps_dicts(tree):
        for name in step_names & imports.keys():
            module, original = imports[name]
            for file in _files_of(module, modules):
                found.setdefault(file, set()).add(original)
    return found


def _from_imports(tree: ast.Module) -> dict[str, tuple[str, str]]:
    """Local name -> (module, name there), for the module's absolute `from ... import ...` statements."""
    return {alias.asname or alias.name: (stmt.module, alias.name) for stmt in tree.body
            if isinstance(stmt, ast.ImportFrom) and stmt.module and not stmt.level for alias in stmt.names}


def _files_of(module: str, modules: dict[str, Path]) -> list[Path]:
    """Modules are named from the parent of the linted root, so an import matches by its dotted suffix too (tests
    import `harness.x` for `tests/harness/x.py`)."""
    return [file for dotted, file in modules.items() if dotted == module or dotted.endswith("." + module)]


def lint_paths(*roots: Path) -> list[Violation]:
    """Lint every file under `roots`. A step may be defined in another linted module than the class whose `steps`
    dict names it (imported with `from <module> import <step>`); it is checked as a step there."""
    files = {file: root for root in roots for file in sorted(root.rglob("*.py"))}
    sources = {file: file.read_text() for file in files}
    steps_elsewhere = _steps_elsewhere(sources, {_dotted(file, root): file for file, root in files.items()})
    return [violation for file, source in sources.items()
            for violation in lint_source(source, str(file), frozenset(steps_elsewhere.get(file, ())))]


def _steps_elsewhere(sources: dict[Path, str], modules: dict[str, Path]) -> dict[Path, set[str]]:
    """File -> names of its functions that classes in other files use as steps."""
    found: dict[Path, set[str]] = {}
    for source in sources.values():
        for target, names in _imported_steps(ast.parse(source), modules).items():
            found.setdefault(target, set()).update(names)
    return found
