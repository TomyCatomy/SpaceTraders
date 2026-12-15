"""The kinds' limits (`KindInfo.limits`): checked when an operator starts an operation, refused with its code."""
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from actors.operations.kinds import OPERATION_KINDS, operation_kind
from actors.operations.pending import PendingStart
from runtime.control import Conflict, request
from runtime.state import BaseState


class LimitReached(Conflict):
    """A kind's limit refuses another operation: `blocked_by` are the running ones, `fix` stops them."""


def check_limits(state: BaseState, running: Iterable[BaseState], pending: Mapping[str, PendingStart] | None = None
                 ) -> None:
    """Raise `LimitReached` if starting `state` would break a limit of its operation kind (`limit_one_running`: one
    running operation of the kind; `limit_one_per_site`: one per value of the `per` param, e.g. `params.gate`).
    Operations still waiting for their first ship (`pending`) count as running."""
    check_kind_limits(operation_kind(state), lambda per: getattr(state, per, None), running, pending or {})


def check_kind_limits(kind: str, value_of: Callable[[str], Any], running: Iterable[BaseState],
                      pending: Mapping[str, PendingStart]) -> None:
    """`check_limits` for a new operation of `kind` whose value for a limit's `per` field is `value_of(field)`."""
    same_kind = [s for s in running if s.parent_id is None and not s.finished and operation_kind(s) == kind]
    for limit in OPERATION_KINDS[kind].limits if kind in OPERATION_KINDS else ():
        per = limit.get("per", "").removeprefix("params.")
        same = [s.actor_id for s in same_kind if not per or getattr(s, per, None) == value_of(per)]
        same += [i for i, p in pending.items() if p.kind == kind and (not per or p.params.get(per) == value_of(per))]
        if same:
            raise LimitReached(f"a {kind} operation is already running ({', '.join(same)}): {limit['code']}",
                               limit["code"], same, [request("stop it", "DELETE", f"/operations/{a}")
                                                     for a in same])
