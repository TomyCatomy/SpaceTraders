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
    imports: dict[str, tuple[str, str]] = {}  # local name -> (module, name there)
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom) and stmt.module and not stmt.level:
            for alias in stmt.names:
                imports[alias.asname or alias.name] = (stmt.module, alias.name)
    found: dict[Path, set[str]] = {}
    for _, step_names in _steps_dicts(tree):
        for name in step_names & imports.keys():
            module, original = imports[name]
            # Modules are named from the parent of the linted root, so match an import by its dotted suffix too
            # (tests import `harness.x` for `tests/harness/x.py`).
            for dotted, file in modules.items():
                if dotted == module or dotted.endswith("." + module):
                    found.setdefault(file, set()).add(original)
    return found


def lint_paths(*roots: Path) -> list[Violation]:
    """Lint every file under `roots`. A step may be defined in another linted module than the class whose `steps`
    dict names it (imported with `from <module> import <step>`); it is checked as a step there."""
    files = {file: root for root in roots for file in sorted(root.rglob("*.py"))}
    sources = {file: file.read_text() for file in files}
    modules = {_dotted(file, root): file for file, root in files.items()}
    steps_elsewhere: dict[Path, set[str]] = {}
    for file, source in sources.items():
        for target, names in _imported_steps(ast.parse(source), modules).items():
            steps_elsewhere.setdefault(target, set()).update(names)
    violations = []
    for file, source in sources.items():
        violations.extend(lint_source(source, str(file), frozenset(steps_elsewhere.get(file, ()))))
    return violations
