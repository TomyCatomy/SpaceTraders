"""The startup script is to reach the runtime only through HQ's HTTP API. Until the switch is done, the direct imports
it still has are listed in `support/startup_imports.json`; the list may only shrink."""
import ast
import json
from pathlib import Path

BANNED = ("actors", "client", "models", "runtime")
ROOT = Path(__file__).resolve().parents[1] / "scripts" / "startup"
ALLOWED = Path(__file__).parent / "support" / "startup_imports.json"


def _modules(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and not node.level:
            found.add(node.module or "")
        elif isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
    return {name for name in found if name.split(".")[0] in BANNED}


def _direct_imports() -> set[tuple[str, str]]:
    return {(path.relative_to(ROOT).as_posix(), module) for path in ROOT.rglob("*.py") for module in _modules(path)}


def _allowed() -> set[tuple[str, str]]:
    listed = json.loads(ALLOWED.read_text(encoding="utf-8"))
    return {(file, module) for file, modules in listed.items() for module in modules.split()}


def test_the_startup_script_gains_no_direct_runtime_import():
    assert sorted(_direct_imports() - _allowed()) == [], "go through HQ's HTTP API instead"


def test_the_list_of_remaining_direct_imports_holds_no_stale_entry():
    assert sorted(_allowed() - _direct_imports()) == [], "remove them from support/startup_imports.json"
