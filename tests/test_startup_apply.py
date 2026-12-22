"""What the controller records when the dispatcher refuses a decision's command."""
from unittest.mock import AsyncMock, Mock

from support.startup import config
from support.startup_obs import NOW, progress

from runtime.control import CommandResult, ErrorKind, StopOperation
from scripts.startup.actions import Action
from scripts.startup.controller import StartupController

REFUSED = CommandResult(ok=False, error="already finished", error_kind=ErrorKind.CONFLICT)


async def applied(command) -> tuple[StartupController, list]:
    """A command with a milestone, refused by the dispatcher."""
    rt = Mock()
    rt.dispatcher.execute = AsyncMock(return_value=REFUSED)
    controller = StartupController(rt, progress(), config())
    await controller.apply(Action("key", "do it", command=command, milestone="did_it"), NOW)
    return controller, [d for d in controller.progress.decisions if d.key == "key"]


async def test_a_refused_command_records_no_milestone():
    controller, [decision] = await applied(Mock())
    assert decision.ok is False and "did_it" not in controller.progress.milestones


async def test_stopping_an_operation_that_ended_meanwhile_counts_as_done():
    controller, [decision] = await applied(StopOperation(operation_id="op"))
    assert decision.ok is True and "did_it" in controller.progress.milestones
