"""Finding steps (and `reconcile` methods) and the API calls in them."""
import ast

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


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


def _steps_dicts(tree: ast.Module) -> list[tuple[ast.ClassDef, set[str]]]:
    """Each class with a `steps = {...}` dict, with the names of the functions in it."""
    found = []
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
        if step_names:
            found.append((cls, step_names))
    return found


def _step_like_functions(tree: ast.Module, steps_elsewhere: frozenset[str]) -> dict[ast.AST, str]:
    """Step functions and `reconcile` methods, mapped to a display name. `steps_elsewhere`: names of this module's
    functions that a class in another module uses as steps."""
    module_functions = {f.name: f for f in tree.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
    found: dict[ast.AST, str] = {}
    for name in steps_elsewhere:
        if name in module_functions:
            found[module_functions[name]] = f"step {name}"
    for cls, step_names in _steps_dicts(tree):
        for name in step_names:
            if name in module_functions:
                found[module_functions[name]] = f"step {name}"
        for stmt in cls.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and stmt.name == "reconcile":
                found[stmt] = f"{cls.name}.reconcile"
    return found
