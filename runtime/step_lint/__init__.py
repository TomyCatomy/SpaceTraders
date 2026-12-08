"""
Static checks for actor code (run by tests/test_step_lint.py).

Rules:
1. Every API call is made directly in a step (or an actor's `reconcile`): written in the step's own body as
   `await <...>.api.<...>(...)`. Using the API anywhere else fails: in a helper function, in a function nested in a
   step, through an alias (`fleet = ctx.api.fleet`), or passed along (`await helper(ctx.api)`).
2. A step makes at most one API call.
3. A step does not `await` inside a loop or comprehension.

Together these mean a crash loses at most one request, and every API call is visible where the state changes.

Steps are the values of a `steps = {...}` dict in a class body, defined in the same module or imported from another
linted module; `reconcile` is a method of such a class. Put
`# step-lint: allow` on a function's `def` line to exempt it from every rule (say why in a comment).
"""
from runtime.step_lint.paths import lint_paths
from runtime.step_lint.rules import Violation, lint_source

__all__ = [
    "Violation", "lint_paths", "lint_source",
]
