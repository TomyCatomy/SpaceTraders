"""The startup script reaches the runtime only through HQ's HTTP API: it imports nothing of it but the two entries
below."""
import ast
from pathlib import Path

BANNED = ("actors", "client", "hq", "models", "runtime")
ROOT = Path(__file__).resolve().parents[1] / "scripts" / "startup"
ALLOWED = {
    # The launcher starts HQ, in its own process, through HQ's one entry point; then it is an HTTP client like any.
    ("serve.py", "hq.launch"),
    # Registering comes before there is an agent for HQ to run: it calls the game itself.
    ("register.py", "client.client"),
    ("register.py", "client.httpx_wrapping.internal_client"),
}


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


def test_the_startup_script_imports_the_runtime_only_where_justified():
    assert sorted(_direct_imports() - ALLOWED) == [], "go through HQ's HTTP API instead"
    assert sorted(ALLOWED - _direct_imports()) == [], "drop the stale entry from ALLOWED"
