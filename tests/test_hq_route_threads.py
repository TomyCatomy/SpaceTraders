"""HQ's sync routes run in worker threads while the loop changes what the dispatcher holds: none may read it."""
import ast
from pathlib import Path

HQ = Path(__file__).parents[1] / "hq"
LIVE = ("hq.dispatcher", "hq.supervisor", "hq.timed", "hq.budget")
HELPERS = {"_timed", "_budget", "get_usage",  # only hand out the object, or are called by async routes
           "list_kinds", "get_kind"}  # operation_kinds reads the registry and the cache only


def reads_live(source: str) -> list[str]:
    found = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef) and node.name not in HELPERS:
            body = ast.get_source_segment(source, node)
            found += [node.name] if any(name in body for name in LIVE) else []
    return found


def test_no_sync_route_or_dependency_reads_the_dispatcher():
    files = [*HQ.glob("routes/*.py"), *HQ.glob("*_bodies.py")]
    assert {f.name: names for f in files if (names := reads_live(f.read_text()))} == {}


def test_the_lint_sees_a_sync_reader():
    assert reads_live("def health(hq):\n    return hq.dispatcher.actors()\n") == ["health"]
