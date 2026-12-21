"""A start request, checked and sorted (pure): the kind, its params, the ships by role and the ships to buy."""
from collections import Counter
from dataclasses import dataclass
from typing import Any

from actors.operations.errors import RoleFull
from actors.operations.kinds import OPERATION_KINDS, KindInfo
from actors.operations.sites import check_site_specs
from runtime.control import BuyDetail, BuyEntry, StartOperation
from runtime.state.members import AllocationError, RoleNotLive, UnknownKind


@dataclass(frozen=True)
class Slot:
    """A ship of ours in a role (at a site, where the role has one)."""
    ship: str
    site: str | None = None
    mode: str | None = None


@dataclass(frozen=True)
class Buy:
    """Ships to buy into a role."""
    role: str
    detail: BuyDetail

    @property
    def order_key(self) -> tuple:
        """What makes two entries one ship order (the same ships from the same yard, bought alike)."""
        d = self.detail
        return (d.type, d.shipyard, d.system, d.delivery, d.deliver_to, d.time_value, d.credit_reserve, d.max_price)


def order_groups(buys: list[Buy]) -> list[list[Buy]]:
    """The entries grouped into ship orders, in order. Entries that are bought alike (two single-ship entries of one
    type, say) share one order, each ship going to its own entry. Only one ship order runs at a time, so the
    dispatcher places the groups one after another."""
    groups: dict[tuple, list[Buy]] = {}
    for buy in buys:
        groups.setdefault(buy.order_key, []).append(buy)
    return list(groups.values())


@dataclass
class Plan:
    kind: KindInfo
    params: dict[str, Any]  # as the operator gave them, validated
    slots: dict[str, list[Slot]]
    buys: list[Buy]

    @property
    def ships(self) -> list[str]:
        return [slot.ship for slots in self.slots.values() for slot in slots]

    def buy_system(self) -> str | None:
        """The system its bought ships are expected to work in: the first entry's `system`, else its yard's or
        `deliver_to`'s."""
        for buy in self.buys:
            where = buy.detail.system or buy.detail.shipyard or buy.detail.deliver_to
            if where:
                return "-".join(where.split("-")[:2])
        return None

    def bought(self, role: str) -> int:
        return sum(b.detail.count for b in self.buys if b.role == role)


def make_plan(command: StartOperation) -> Plan:
    """Check everything a start request says without the world: the kind, params, roles, counts. Raises an
    AllocationError (`unknown_kind`, `bad_params`, `role_full`, `role_not_live`)."""
    kind = OPERATION_KINDS.get(command.kind)
    if kind is None or kind.internal or not kind.startable or kind.params is None:
        raise UnknownKind(f"no operation kind {command.kind!r} to start (GET /operations/kinds)")
    params = kind.params.model_validate(command.params).model_dump(exclude_unset=True)
    if kind.name == "extraction":
        check_site_specs(params)
    plan = Plan(kind, params, {}, [])
    for role, entries in command.ships.items():
        if role not in kind.roles:
            raise AllocationError(f"{kind.name} has no role {role!r}; its roles: {sorted(kind.roles)}")
        for entry in entries:
            if isinstance(entry, BuyEntry):
                plan.buys.append(Buy(role, entry.buy))
            else:
                slot = Slot(entry) if isinstance(entry, str) else Slot(entry.ship, entry.site, entry.mode)
                plan.slots.setdefault(role, []).append(slot)
    _check_counts(plan)
    if not plan.ships:  # the first ship delivered builds the operation: the first order buys a role every run needs
        plan.buys.sort(key=lambda b: not kind.roles[b.role].min)
    return plan


def _check_counts(plan: Plan) -> None:
    kind = plan.kind
    twice = [s for s, n in Counter(plan.ships).items() if n > 1]
    if twice:
        raise AllocationError(f"a ship is listed twice: {twice}")
    for role, info in kind.roles.items():
        have = len(plan.slots.get(role, [])) + plan.bought(role)
        if info.max is not None and have > info.max:
            raise RoleFull(f"{kind.name} takes at most {info.max} ship(s) as {role}, not {have}")
        if info.min and have < info.min and (plan.ships or plan.buys):
            raise AllocationError(f"{kind.name} needs at least {info.min} ship(s) as {role}")
    if not plan.ships and not plan.buys:
        raise AllocationError(f"give at least one ship (or a buy entry) to start a {kind.name}")
    _check_buys(plan)


def _check_buys(plan: Plan) -> None:
    """Ships bought into a role that cannot take ships once running (`live` false) are only possible as the whole
    start (nothing running to add them to); a start with no ship of ours only buys the roles every run needs."""
    for buy in plan.buys:
        info = plan.kind.roles[buy.role]
        if not plan.ships and not info.min and not info.live:
            raise AllocationError(f"nothing runs yet: buy the first ship as one of {_required(plan.kind)}, then "
                                  f"add {buy.role} ships once it runs")
        if plan.ships and not info.live:
            raise RoleNotLive(f"{buy.role} ships cannot join a running {plan.kind.name}: list ships of ours, or "
                              f"start it with only what is to be bought")
        if not info.live and plan.bought(buy.role) > 1:
            raise RoleNotLive(f"a {plan.kind.name} takes one ship as {buy.role} and none later")


def _required(kind: KindInfo) -> list[str]:
    return [role for role, info in kind.roles.items() if info.min]
