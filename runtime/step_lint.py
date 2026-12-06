"""
Static checks for actor step functions (run by tests/test_step_lint.py).

A step should make at most one API call and must not await inside a loop, so that a crash can lose at most one
request and every step can be resumed from the state. The runner already guarantees that locals never outlive a
step; this catches steps that are too big to be safely retried.

Step functions are found as the values of a `steps = {...}` dict in a class body. Put `# step-lint: allow` on a
step's `def` line to exempt it (say why in a comment).
"""
import ast
from dataclasses import dataclass
from pathlib import Path

ALLOW_MARKER = "# step-lint: allow"


@dataclass(frozen=True)
class Violation:
    path: str
    line: int
    function: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: step {self.function}: {self.message}"


def _dotted(node: ast.AST) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _is_api_await(node: ast.AST) -> bool:
    return (isinstance(node, ast.Await) and isinstance(node.value, ast.Call)
            and "api" in _dotted(node.value.func).split("."))


def _step_names(tree: ast.Module) -> set[str]:
    names = set()
    for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
        for stmt in cls.body:
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target] if isinstance(
                stmt, ast.AnnAssign) else []
            if any(isinstance(t, ast.Name) and t.id == "steps" for t in targets) and isinstance(stmt.value, ast.Dict):
                names.update(v.id for v in stmt.value.values if isinstance(v, ast.Name))
    return names


def lint_source(source: str, path: str = "<source>") -> list[Violation]:
    tree = ast.parse(source)
    lines = source.splitlines()
    functions = {f.name: f for f in ast.walk(tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
    violations = []
    for name in sorted(_step_names(tree)):
        func = functions.get(name)
        if func is None or ALLOW_MARKER in lines[func.lineno - 1]:
            continue
        api_calls = [n for n in ast.walk(func) if _is_api_await(n)]
        if len(api_calls) > 1:
            violations.append(Violation(path, func.lineno, name,
                                        f"makes {len(api_calls)} API calls; split it into one step per call"))
        loops = (ast.For, ast.AsyncFor, ast.While, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
        for loop in (n for n in ast.walk(func) if isinstance(n, loops)):
            if any(isinstance(n, ast.Await) for n in ast.walk(loop)):
                violations.append(Violation(path, loop.lineno, name,
                                            "awaits inside a loop; keep the loop position on the state and "
                                            "do one iteration per step"))
                break
    return violations


def lint_paths(*roots: Path) -> list[Violation]:
    violations = []
    for root in roots:
        for file in sorted(root.rglob("*.py")):
            violations.extend(lint_source(file.read_text(), str(file)))
    return violations
