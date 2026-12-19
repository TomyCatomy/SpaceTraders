"""Targets: setting an operation's target ship count (`UpdateOperation.target`) and showing it in its view."""
from typing import Any

from pydantic import ValidationError

from actors.automation import Target, TargetSpec, view
from actors.dispatcher.fill import incoming
from actors.dispatcher.join import default_role
from actors.dispatcher.operation_ops import _OperationOps
from actors.operations import shipyard_need
from runtime.control import CommandResult, ErrorKind, UpdateOperation, failure
from runtime.state import BaseState


class _Targets(_OperationOps):
    """Dispatcher layer: `_set_target` and `_target_view`. A target is kept in `DispatcherState.targets` while the
    operation runs; the dispatcher fills it on each scan (actors/dispatcher/fill.py)."""

    async def _set_target(self, command: UpdateOperation) -> CommandResult | None:
        """Check and store the target (`{}` removes it); the refusal, or None when it was set. Nothing changes on a
        refusal."""
        operation = command.operation_id
        state = self._supervisor.get(operation)
        if operation not in self._records_by_id():
            return failure(f"unknown operation {operation}", ErrorKind.NOT_FOUND, code="unknown_operation",
                           actor_id=operation)
        if state is None or state.finished:
            return failure(f"operation {operation} is not running: it takes no target", ErrorKind.CONFLICT,
                           code="not_running", actor_id=operation)
        try:
            spec = TargetSpec.model_validate(command.target)
            self._check_target(state, spec)
        except ValidationError as error:
            return failure(error, ErrorKind.INVALID, code="bad_target", actor_id=operation)
        except (ValueError, LookupError) as error:
            return self._refuse(error, command, ErrorKind.INVALID if isinstance(error, _BadTarget)
                                else ErrorKind.CONFLICT, actor_id=operation)
        await self._change_dispatcher(_store(operation, spec))
        self._supervisor.nudge(self.actor_id)
        return None

    def _check_target(self, state: BaseState, spec: TargetSpec) -> None:
        """Roles must exist and take ships while running (`role_not_live`); a buying target needs a known yard."""
        roles = state.roles()
        unknown = sorted(set(spec.roles) - set(roles))
        if unknown:
            raise _BadTarget(f"{state.kind} has no role(s) {unknown}; it has {sorted(roles)}")
        wanted = set(spec.roles) | ({default_role(state) or ""} if spec.ships is not None else set())
        fixed = sorted(r for r in wanted if r not in roles or not roles[r].live)
        if fixed:
            raise _NotLive(f"{state.kind} takes no ships while running ({fixed or 'no role'}): a target cannot fill it")
        if spec.buy is not None and spec.buy.shipyard is None:
            reader = getattr(self._supervisor.ctx.cache, "reader", None)
            need = shipyard_need(reader, spec.buy.ship_type, spec.buy.system)
            if not need.ok:
                raise need.refusal()

    def _target_view(self, operation: str) -> dict[str, Any] | None:
        target = self._dispatcher_state().targets.get(operation)
        state = self._supervisor.get(operation)
        if target is None or state is None or state.finished:
            return None
        role = default_role(state) or ""
        return view(target, state.members(), incoming(self._dispatcher_state(), operation, role), role)


class _BadTarget(ValueError):
    code = "bad_target"


class _NotLive(ValueError):
    code = "role_not_live"


def _store(operation: str, spec: TargetSpec):
    def change(d) -> None:
        old = d.targets.get(operation)
        if spec.empty:
            d.targets.pop(operation, None)
        else:
            target = Target.of(spec)
            target.order = old.order if old else None
            d.targets[operation] = target
    return change


