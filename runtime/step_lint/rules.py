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
    lint = _ModuleLint(source, path, steps_elsewhere)
    for func, name in lint.step_like.items():
        lint.check_step(func, name)
    lint.check_other_api_uses()
    return sorted(lint.violations, key=lambda v: (v.path, v.line, v.message))


class _ModuleLint:
    """One module being linted: its tree, its steps, and the violations found so far."""

    def __init__(self, source: str, path: str, steps_elsewhere: frozenset[str]):
        self.tree = ast.parse(source)
        self.lines = source.splitlines()
        self.path = path
        self.parents = {child: parent for parent in ast.walk(self.tree) for child in ast.iter_child_nodes(parent)}
        self.step_like = _step_like_functions(self.tree, steps_elsewhere)
        self.direct_refs: set[ast.AST] = set()  # the api references of direct calls in steps (rule 1 skips them)
        self.violations: set[Violation] = set()

    def check_step(self, func: ast.AST, name: str) -> None:
        """Rules 2 and 3: at most one API call, and no await inside a loop."""
        if not self.allowed(func):
            self.check_calls(func, name)
            self.check_loops(func, name)

    def check_calls(self, func: ast.AST, name: str) -> None:
        calls = [a for a in self.own(func, ast.Await) if _direct_api_call_refs(a)]
        for call in calls:
            self.direct_refs.update(_direct_api_call_refs(call))
        if len(calls) > 1:
            self.add(func.lineno, name, f"makes {len(calls)} API calls; split it into one step per call")

    def check_loops(self, func: ast.AST, name: str) -> None:
        loop = next((n for n in self.own(func, _LOOPS) if any(isinstance(a, ast.Await) for a in ast.walk(n))), None)
        if loop is not None:
            self.add(loop.lineno, name, "awaits inside a loop; keep the loop position on the state and do one "
                                        "iteration per step")

    def check_other_api_uses(self) -> None:
        """Rule 1: every other use of the API is outside a step."""
        for node in ast.walk(self.tree):
            if _is_api_ref(node) and node not in self.direct_refs:
                func = self.enclosing_function(node)
                if not self.allowed(func):
                    self.add(node.lineno, self.name_of(func), _outside_message(func in self.step_like))

    def own(self, func: ast.AST, types: type | tuple[type, ...]) -> list[ast.AST]:
        """The nodes of these types in `func` itself (not in functions nested in it)."""
        return [n for n in ast.walk(func) if isinstance(n, types) and self.enclosing_function(n) is func]

    def enclosing_function(self, node: ast.AST) -> ast.AST | None:
        node = self.parents.get(node)
        while node is not None and not isinstance(node, _FUNCTIONS):
            node = self.parents.get(node)
        return node

    def allowed(self, func: ast.AST | None) -> bool:
        return (isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef))
                and ALLOW_MARKER in self.lines[func.lineno - 1])

    def name_of(self, func: ast.AST | None) -> str:
        if func is None:
            return "<module>"
        return self.step_like.get(func) or getattr(func, "name", "<lambda>")

    def add(self, line: int, function: str, message: str) -> None:
        self.violations.add(Violation(self.path, line, function, message))


def _outside_message(in_step: bool) -> str:
    if in_step:
        return "uses the API other than in a direct `await ...api...(...)` call"
    return "uses the API outside a step; make the call directly in a step (or reconcile)"
