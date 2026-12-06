from pathlib import Path

from runtime.step_lint import lint_paths, lint_source

REPO = Path(__file__).resolve().parent.parent


def test_actor_steps_pass_lint():
    violations = lint_paths(REPO / "actors", REPO / "tests")
    assert not violations, "\n".join(map(str, violations))


BAD = '''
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
    return await ctx.api.fleet.dock(s.ship)

async def not_a_step(s, ctx):
    await ctx.api.fleet.orbit(s.ship)
    await ctx.api.fleet.dock(s.ship)

class Bad:
    steps = {"A": two_calls, "B": looping, "C": allowed, "D": fine}
'''


def test_lint_flags_multiple_calls_and_awaits_in_loops():
    found = {(v.function, v.message.split(";")[0]) for v in lint_source(BAD)}
    assert found == {("two_calls", "makes 2 API calls"), ("looping", "awaits inside a loop")}
