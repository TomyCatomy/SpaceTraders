"""Short errors for wrong tool arguments: which names are unknown or missing, never pydantic's full dump."""
from typing import Any

from pydantic import ValidationError

from mcp_server.compact import dump

MAX_PROBLEMS = 4
TAGS = ("ship", "slot", "buy")
EXAMPLES = {
    "start_operation": 'ships = role -> list of symbols, e.g. kind="extraction", ships={"extractor": [{"ship": "M1", '
                       '"site": "X1-A-B"}], "transport": ["T1"]}',
    "add_ships": 'e.g. operation_id="op-1", ships=["M2"], role="extractor", site="X1-A-B"',
}


def _where(loc: tuple[Any, ...]) -> str:
    """The path of an error without union tags (the name after a list index: `ships.miner.0.buy.type`)."""
    kept = [p for i, p in enumerate(loc) if not (i > 0 and isinstance(loc[i - 1], int) and p in TAGS)]
    return ".".join(str(p) for p in kept)


def short_problems(exc: ValidationError, given: dict[str, Any], takes: list[str],
                   tool: str | None = None) -> dict[str, Any]:
    """`{ok, code: bad_arguments, error}`: unknown names (with what the tool takes) and the first few bad values."""
    unknown = sorted(set(given) - set(takes))
    problems: list[str] = []
    for err in exc.errors():
        loc = tuple(err["loc"])
        text = "missing" if err["type"] == "missing" else str(err["msg"])
        problem = f"{_where(loc)}: {text}"
        if problem not in problems:
            problems.append(problem)
    cut = problems[:MAX_PROBLEMS] + ([f"+{len(problems) - MAX_PROBLEMS} more"] if len(problems) > MAX_PROBLEMS else [])
    error = "; ".join(([f"unknown argument {', '.join(unknown)}"] if unknown else []) + cut)
    hint = f". {EXAMPLES[tool]}" if tool in EXAMPLES else ""
    return {"ok": False, "code": "bad_arguments", "error": f"{error}. Takes: {', '.join(takes)}{hint}"}


def render_problems(exc: ValidationError, given: dict[str, Any], takes: list[str], tool: str | None = None) -> str:
    return dump(short_problems(exc, given, takes, tool))
