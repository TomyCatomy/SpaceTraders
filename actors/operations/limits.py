"""The kinds' limits (`KindInfo.limits`): checked when an operator starts an operation, refused with its code."""
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from actors.operations.kinds import OPERATION_KINDS, operation_kind
from actors.operations.limit_values import limit_value, same_limit_value
from actors.operations.pending import PendingStart
from runtime.control import Conflict, request
from runtime.state import BaseState


class LimitReached(Conflict):
    """A kind's limit refuses another operation: `blocked_by` are the running ones, `fix` stops them."""


def check_limits(state: BaseState, running: Iterable[BaseState], pending: Mapping[str, PendingStart] | None = None,
                 reader: Any = None) -> None:
    """Raise `LimitReached` if starting `state` would break a limit of its operation kind (`limit_one_running`: one
    running operation of the kind; `limit_one_per_site`: one per value of the `per` param, e.g. `params.gate`).
    Operations still waiting for their first ship (`pending`) count as running. Limit values are compared resolved
    (`limit_value`, with the cache `reader`): a gate left unset is its system's."""
    check_kind_limits(operation_kind(state), lambda per: getattr(state, per, None), running, pending or {},
                      getattr(state, "system", None), reader)


def check_kind_limits(kind: str, value_of: Callable[[str], Any], running: Iterable[BaseState],
                      pending: Mapping[str, PendingStart], system: str | None = None, reader: Any = None) -> None:
    """`check_limits` for a new operation of `kind` in `system` whose value for a limit's `per` field is
    `value_of(field)`."""
    same_kind = [s for s in running if s.parent_id is None and not s.finished and operation_kind(s) == kind]
    for limit in OPERATION_KINDS[kind].limits if kind in OPERATION_KINDS else ():
        per = limit.get("per", "").removeprefix("params.")
        want = limit_value(per, value_of(per), system, reader)

        def same_value(value: Any, where: str | None) -> bool:
            return not per or same_limit_value(per, limit_value(per, value, where, reader), want)
        same = [s.actor_id for s in same_kind if same_value(getattr(s, per, None), getattr(s, "system", None))]
        same += [i for i, p in pending.items() if p.kind == kind and same_value(p.params.get(per), p.system)]
        if same := list(dict.fromkeys(same)):  # a pending start whose actor exists already counts once
            raise LimitReached(f"a {kind} operation is already running ({', '.join(same)}): {limit['code']}",
                               limit["code"], same, [request("stop it", "DELETE", f"/operations/{a}")
                                                     for a in same])
