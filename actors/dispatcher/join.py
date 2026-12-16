"""Finding the running operation an idle ship may join (a rule's `join`, a target's shortfall)."""
from collections.abc import Iterable

from actors.automation import Rule, shortfalls
from actors.dispatcher.policy import DispatcherState
from actors.jobs import ShipInfo
from actors.members import MembersControl
from actors.operations import operation_kind
from actors.operations.kinds import POOL_KINDS
from runtime.state import BaseState
from runtime.state.members import AllocationError
from runtime.supervisor import Supervisor


def default_role(state: BaseState) -> str | None:
    """The operation's first live role (where a ship with no role goes), else its first role."""
    roles = state.roles()
    return next((name for name, spec in roles.items() if spec.live), next(iter(roles), None))


def operations_of(supervisor: Supervisor) -> list[BaseState]:
    """The running, unpaused top-level actors that have committed a step (one still starting spawns its parts, and
    ships added meanwhile would race with that), and pools, which give a ship added before their first step its copy
    there (so a rule's `else_start` of a pool is joined by the next ship at once)."""
    return [st for st in supervisor.running() if st.parent_id is None and not st.finished and not st.paused
            and (st.progress_at is not None or st.kind in POOL_KINDS)]


def can_take(s: DispatcherState, supervisor: Supervisor, state: BaseState, role: str | None, ship: str) -> bool:
    """The operation's own members protocol would accept `ship` in `role` now."""
    try:
        MembersControl(supervisor, lambda: s.ships).check_add(state.actor_id, role, [ship])
    except AllocationError:
        return False
    return True


def below_target(s: DispatcherState, state: BaseState) -> int:
    """How many ships the operation's target is short (0: none or met)."""
    target = s.targets.get(state.actor_id)
    role = default_role(state)
    return sum(shortfalls(target, state.members(), {}, role or "").values()) if target and role else 0


def find_join(s: DispatcherState, supervisor: Supervisor, rule: Rule, ship: ShipInfo) -> tuple[str, str | None] | None:
    """(operation id, role) of the best operation the rule's `join` names that takes `ship`: the one furthest below
    its target first, then the smallest. None when none does."""
    join = rule.do.join
    wanted = [st for st in operations_of(supervisor)
              if st.actor_id == join.operation or (join.kind is not None and operation_kind(st) == join.kind)]
    fits = [st for st in wanted if _fits(s, supervisor, rule, st, ship)]
    best = min(fits, key=lambda st: (-below_target(s, st), len(st.members()), st.actor_id), default=None)
    return None if best is None else (best.actor_id, join.role or default_role(best))


def _fits(s: DispatcherState, supervisor: Supervisor, rule: Rule, state: BaseState, ship: ShipInfo) -> bool:
    join, cap = rule.do.join, rule.limits.max_members
    if cap is not None and len(state.members()) >= cap:
        return False
    if join.same_system and not _in_system(s, state, ship.system):
        return False
    return can_take(s, supervisor, state, join.role or default_role(state), ship.symbol)


def _in_system(s: DispatcherState, state: BaseState, system: str) -> bool:
    systems: Iterable[str | None] = (s.ships[m.ship].system if m.ship in s.ships else None for m in state.members())
    return system in systems or getattr(state, "system", None) == system
