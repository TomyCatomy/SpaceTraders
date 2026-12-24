"""The scripts reach the runtime only through HQ's HTTP API (they import nothing of it but the entries below), share
code only through `scripts/common/`, and never import one another."""
import ast
from pathlib import Path

import pytest

BANNED = ("actors", "client", "hq", "models", "runtime")
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
PACKAGES = ("common", "startup", "expand")
ALLOWED = {
    # The launcher starts HQ, in its own process, through HQ's one entry point; then it is an HTTP client like any.
    ("common/serve.py", "hq.launch"),
    ("startup/serve.py", "hq.launch"),
    # Registering comes before there is an agent for HQ to run: it calls the game itself.
    ("startup/register.py", "client.client"),
    ("startup/register.py", "client.httpx_wrapping.internal_client"),
}


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            assert not node.level, f"{path}: import absolutely"
            found |= {f"{node.module}.{alias.name}" if node.module == "scripts" else node.module or ""
                      for alias in node.names}
        elif isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
    return found


def _of(package: str) -> list[tuple[str, str]]:
    return [(path.relative_to(SCRIPTS).as_posix(), module) for path in (SCRIPTS / package).rglob("*.py")
            for module in _imports(path)]


def test_the_scripts_import_the_runtime_only_where_justified():
    found = {(path, module) for package in PACKAGES for path, module in _of(package)
             if module.split(".")[0] in BANNED}
    assert sorted(found - ALLOWED) == [], "go through HQ's HTTP API instead"
    assert sorted(ALLOWED - found) == [], "drop the stale entry from ALLOWED"


@pytest.mark.parametrize("package", PACKAGES)
def test_a_script_imports_only_itself_and_what_is_common(package):
    other = [(path, module) for path, module in _of(package) if module.split(".")[0] == "scripts"
             and module.split(".")[:2] not in (["scripts", package], ["scripts", "common"])]
    assert sorted(other) == [], "move what both need to scripts/common/"
