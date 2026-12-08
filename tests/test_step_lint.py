from pathlib import Path

from runtime.step_lint import lint_paths, lint_source

REPO = Path(__file__).resolve().parent.parent


def test_actor_code_passes_lint():
    violations = lint_paths(REPO / "actors", REPO / "tests")
    assert not violations, "\n".join(map(str, violations))


def found(source: str) -> set[tuple[str, str]]:
    return {(v.function, v.message.split(";")[0]) for v in lint_source(source)}


STEPS = '''
async def two_calls(s, ctx):
    await ctx.api.fleet.orbit(s.ship)
    await ctx.api.fleet.navigate(s.ship, s.dest)

async def looping(s, ctx):
    for wp in s.route:
        await ctx.api.fleet.navigate(s.ship, wp)

async def allowed(s, ctx):  # step-lint: allow (reads two endpoints that never change state)
    await ctx.api.fleet.get_ship(s.ship)
    await ctx.api.agent.get_my_agent()

async def fine(s, ctx):
    await ctx.clock.sleep(1)
    return (await ctx.api.fleet.dock(s.ship)).nav

class Bad:
    steps = {"A": two_calls, "B": looping, "C": allowed, "D": fine}

    @staticmethod
    async def reconcile(s, ctx):
        await ctx.api.fleet.get_ship(s.ship)
'''


def test_lint_flags_multiple_calls_and_awaits_in_loops():
    assert found(STEPS) == {("step two_calls", "makes 2 API calls"), ("step looping", "awaits inside a loop")}


OUTSIDE = '''
async def helper(ctx, ship):
    return await ctx.api.fleet.orbit(ship)

async def passes_api(s, ctx):
    return await refresh(ctx.api, s.ship)

async def aliases(s, ctx):
    fleet = ctx.api.fleet
    return await fleet.dock(s.ship)

async def nested(s, ctx):
    async def inner():
        return await ctx.api.fleet.dock(s.ship)
    return await inner()

async def via_helper(s, ctx):
    return await helper(ctx, s.ship)

async def task(s, ctx):
    asyncio.create_task(ctx.api.fleet.dock(s.ship))

async def allowed_helper(ctx):  # step-lint: allow (startup only)
    return await ctx.api.agent.get_my_agent()

class Actorish:
    steps = {"A": passes_api, "B": aliases, "C": nested, "D": via_helper, "E": task}

    async def other_method(self, ctx):
        await ctx.api.fleet.get_ship("X")
'''


def test_lint_flags_api_use_outside_steps():
    assert found(OUTSIDE) == {
        ("helper", "uses the API outside a step"),
        ("step passes_api", "uses the API other than in a direct `await ...api...(...)` call"),
        ("step aliases", "uses the API other than in a direct `await ...api...(...)` call"),
        ("inner", "uses the API outside a step"),
        ("step task", "uses the API other than in a direct `await ...api...(...)` call"),
        ("other_method", "uses the API outside a step"),
    }


def test_api_use_at_module_level_is_flagged():
    assert found("client = make_client()\nagent = asyncio.run(client.api.agent.get_my_agent())\n") == {
        ("<module>", "uses the API outside a step")}


def test_steps_imported_from_another_module_are_checked_as_steps(tmp_path):
    package = tmp_path / "actors" / "demo"
    package.mkdir(parents=True)
    (package / "steps.py").write_text(
        "async def go(s, ctx):\n"
        "    await ctx.api.fleet.orbit(s.ship)\n"
        "    await ctx.api.fleet.dock(s.ship)\n\n\n"
        "async def fine(s, ctx):\n"
        "    return await ctx.api.fleet.dock(s.ship)\n")
    (package / "actor.py").write_text(
        "from actors.demo.steps import fine, go\n\n\n"
        "class Demo:\n"
        "    steps = {'A': go, 'B': fine}\n")
    found = {(Path(v.path).name, v.function, v.message.split(";")[0]) for v in lint_paths(tmp_path / "actors")}
    assert found == {("steps.py", "step go", "makes 2 API calls")}
