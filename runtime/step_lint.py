"""
Static checks for actor code (run by tests/test_step_lint.py).

Rules:
1. Every API call is made directly in a step (or an actor's `reconcile`): written in the step's own body as
   `await <...>.api.<...>(...)`. Using the API anywhere else fails: in a helper function, in a function nested in a
   step, through an alias (`fleet = ctx.api.fleet`), or passed along (`await helper(ctx.api)`).
2. A step makes at most one API call.
3. A step does not `await` inside a loop or comprehension.

Together these mean a crash loses at most one request, and every API call is visible where the state changes.

Steps are the values of a `steps = {...}` dict in a class body; `reconcile` is a method of such a class. Put
`# step-lint: allow` on a function's `def` line to exempt it from every rule (say why in a comment).
"""
import ast
from dataclasses import dataclass
from pathlib import Path

ALLOW_MARKER = "# step-lint: allow"

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
_LOOPS = (ast.For, ast.AsyncFor, ast.While, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


@dataclass(frozen=True)
class Violation:
    path: str
    line: int
    function: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.function}: {self.message}"


def _is_api_ref(node: ast.AST) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "api") or (isinstance(node, ast.Name) and node.id == "api")


def _chain(node: ast.AST) -> list[ast.AST]:
    """`a.b.c` -> [a.b.c, a.b, a]."""
    out = [node]
    while isinstance(node, ast.Attribute):
        node = node.value
        out.append(node)
    return out


def _direct_api_call_refs(await_node: ast.Await) -> list[ast.AST]:
    """The api reference(s) in `await <...>.api.<...>(...)`, or [] if this await is not such a call."""
    call = await_node.value
    if not isinstance(call, ast.Call):
        return []
    return [n for n in _chain(call.func) if _is_api_ref(n)]


def _step_like_functions(tree: ast.Module) -> dict[ast.AST, str]:
    """Step functions and `reconcile` methods, mapped to a display name."""
    module_functions = {f.name: f for f in tree.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
    found: dict[ast.AST, str] = {}
    for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
        step_names = set()
        for stmt in cls.body:
            if isinstance(stmt, ast.Assign):
                targets = stmt.targets
            elif isinstance(stmt, ast.AnnAssign):
                targets = [stmt.target]
            else:
                targets = []
            if any(isinstance(t, ast.Name) and t.id == "steps" for t in targets) and isinstance(stmt.value, ast.Dict):
                step_names.update(v.id for v in stmt.value.values if isinstance(v, ast.Name))
        if not step_names:
            continue
        for name in step_names:
            if name in module_functions:
                found[module_functions[name]] = f"step {name}"
        for stmt in cls.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and stmt.name == "reconcile":
                found[stmt] = f"{cls.name}.reconcile"
    return found


def lint_source(source: str, path: str = "<source>") -> list[Violation]:
    tree = ast.parse(source)
    lines = source.splitlines()
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    step_like = _step_like_functions(tree)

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


def lint_paths(*roots: Path) -> list[Violation]:
    violations = []
    for root in roots:
        for file in sorted(root.rglob("*.py")):
            violations.extend(lint_source(file.read_text(), str(file)))
    return violations
