"""The kinds' limits (`KindInfo.limits`): checked when an operator starts an actor, refused with the limit's code."""
from collections.abc import Iterable
from typing import Any

from actors.operations.kinds import KINDS, operation_kind
from runtime.control import Conflict, request
from runtime.state import BaseState


class LimitReached(Conflict):
    """A kind's limit refuses another operation: `blocked_by` are the running ones, `fix` stops them."""


def check_limits(state: BaseState, running: Iterable[BaseState]) -> None:
    """Raise `LimitReached` if starting `state` would break a limit of its operation kind (`limit_one_running`: one
    running operation of the kind; `limit_one_per_site`: one per value of the `per` param, e.g. `params.gate`)."""
    kind = operation_kind(state)
    others = [s for s in running if s.parent_id is None and not s.finished and operation_kind(s) == kind]
    for limit in KINDS[kind].limits if kind in KINDS else ():
        same = [s.actor_id for s in others if _same(limit, state, s)]
        if same:
            raise LimitReached(f"a {kind} operation is already running ({', '.join(same)}): {limit['code']}",
                               limit["code"], same, [request("stop it", "POST", f"/actors/{a}/cancel")
                                                     for a in same])


def _same(limit: dict[str, Any], new: BaseState, other: BaseState) -> bool:
    per = limit.get("per", "").removeprefix("params.")
    return not per or getattr(new, per, None) == getattr(other, per, None)
