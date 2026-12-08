"""The rules, checked over one module's source."""
import ast
from dataclasses import dataclass

from runtime.step_lint.steps import _FUNCTIONS, _direct_api_call_refs, _is_api_ref, _step_like_functions

ALLOW_MARKER = "# step-lint: allow"


_LOOPS = (ast.For, ast.AsyncFor, ast.While, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


@dataclass(frozen=True)
class Violation:
    path: str
    line: int
    function: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.function}: {self.message}"


def lint_source(source: str, path: str = "<source>", steps_elsewhere: frozenset[str] = frozenset()) -> list[Violation]:
    tree = ast.parse(source)
    lines = source.splitlines()
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    step_like = _step_like_functions(tree, steps_elsewhere)

    def enclosing_function(node: ast.AST) -> ast.AST | None:
        node = parents.get(node)
        while node is not None and not isinstance(node, _FUNCTIONS):
            node = parents.get(node)
        return node

    def allowed(func: ast.AST | None) -> bool:
        return isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)) and ALLOW_MARKER in lines[func.lineno - 1]

    def name_of(func: ast.AST | None) -> str:
        if func is None:
            return "<module>"
        return step_like.get(func) or getattr(func, "name", "<lambda>")

    violations: set[Violation] = set()

    # Rules 2 and 3, per step.
    direct_refs: set[ast.AST] = set()
    for func, name in step_like.items():
        if allowed(func):
            continue
        calls = [a for a in ast.walk(func) if isinstance(a, ast.Await) and enclosing_function(a) is func
                 and _direct_api_call_refs(a)]
        for call in calls:
            direct_refs.update(_direct_api_call_refs(call))
        if len(calls) > 1:
            violations.add(Violation(path, func.lineno, name,
                                     f"makes {len(calls)} API calls; split it into one step per call"))
        for loop in (n for n in ast.walk(func) if isinstance(n, _LOOPS) and enclosing_function(n) is func):
            if any(isinstance(n, ast.Await) for n in ast.walk(loop)):
                violations.add(Violation(path, loop.lineno, name, "awaits inside a loop; keep the loop position "
                                                                  "on the state and do one iteration per step"))
                break

    # Rule 1: every other use of the API is outside a step.
    for node in ast.walk(tree):
        if not _is_api_ref(node) or node in direct_refs:
            continue
        func = enclosing_function(node)
        if allowed(func):
            continue
        if func in step_like:
            message = "uses the API other than in a direct `await ...api...(...)` call"
        else:
            message = "uses the API outside a step; make the call directly in a step (or reconcile)"
        violations.add(Violation(path, node.lineno, name_of(func), message))

    return sorted(violations, key=lambda v: (v.path, v.line, v.message))
