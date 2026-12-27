"""`--hq`: the startup script drives an HQ that already runs, as the supervisor keeps it; `--register-only` registers
and ends."""
from support.hq import on_loop
from support.startup import InProcessHQ, config, hooks, options, world

from runtime.store import StateStore
from scripts.common.serve import Launch, running_hq
from scripts.startup import run_startup
from scripts.startup.app import register
from scripts.startup.progress import Phase


async def test_it_runs_against_an_hq_that_already_runs(tmp_path):
    server, store, apps = world(credits=1_000_000), StateStore.in_memory(), []
    run = options(tmp_path)
    run_hooks = hooks(server, store)
    token = await register(run, run_hooks)
    assert token and run.token_file.read_text().strip() == token

    def served(app):
        apps.append(app)
        return InProcessHQ(app)
    launch = Launch(str(run.db), token, run_hooks.base_url, {"rules": [], "rescan_seconds": 600},
                    transport=server.transport(), clock=server.clock, store=store, rate_limited=False,
                    hq_transport=served)
    with on_loop():
        async with running_hq(launch):
            run.hq_url = "http://hq"
            run_hooks.client_transport = InProcessHQ(apps[0])
            run_hooks.store = None  # nothing of its own
            run.config = config()
            progress = await run_startup(run, run_hooks)
    assert progress.phase is Phase.DONE
