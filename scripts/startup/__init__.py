"""
The startup script: register a new agent and run it, unattended, until the home jump gate is complete.

    python -m scripts.startup --symbol NEWAGENT --faction COSMIC --token-file tokens/NEWAGENT.token \
        [--db ...] [--report ...] [--config overrides.json] [--serve-hq 8000]

Design. It runs on HQ's runtime **in this process** (the wiring of `hq/services.py` `live_services`:
scheduler, client, store, SQL cache, Supervisor, Dispatcher), not by driving an HQ over HTTP: one process, no port,
no second token holder, and the same commands HQ sends (`Dispatcher.execute`) through the operations interface:
`StartOperation` (the trade pool, the extraction; ships to buy are buy entries), `AddMembers` (also with `buy`),
`RemoveMembers`, `StopOperation`, `UpdateOperation` (labels), the automation rule commands, and `StartActor` only
for what is no operation: one-off reads, the fleet purchases and the gate, which borrows and has no ship to lead it.
Everything the actors do is in the run's database, so a restart (the same command) resumes every actor mid-step, as
HQ does (also a store the controller before step 8 wrote: `tests/test_startup_resume.py`); the database can later be
handed to HQ (`HQ_DB=<db> python -m hq`) to keep the agent running.

The run always serves HQ's HTTP API (`scripts/common/serve.py`: uvicorn in this event loop, `create_app` over this
run's services) and sends every command to it over HTTP (`scripts/common/api/`); `--serve-hq [HOST:]PORT` (local hosts
only; default: any free port) picks where, so other HQ clients, e.g. the MCP server, can watch and command the run. HQ
itself cannot share the database (one process per db).

The controller (`controller.py`) is a front end, not an actor: each tick it observes (`look.py`: asks HQ for the
agent, waypoints, shipyards, gate construction, surveys, the dispatcher's scan and operations, `snapshot.py`), sets the
automation rules the phase wants (`policy.py`, `rules.py`), and takes the phase's decisions (`phases/`, pure functions):

1. BOOT: read the home system's waypoints and shipyards (fetch actors). Contracts start at once (`contract` rule).
2. PROBES: buy probes (BuyShips at a yard where a probe is parked) until one is parked at each shipyard we buy from
   (`stay` rules with `unique`, `buying.park_yards`) plus the scouting probes the system needs (`scouting.py`: the
   fewest whose balanced shares re-read every market within `scout_refresh`; `scout` rule). The base (parked +
   `scout_probes`) is bought first, the rest while credits allow; `phases/topup.py` buys what is still missing in
   every later phase, a resumed run included.
3. TRADE: buy `trade_ships` cargo ships, one at a time, into one trade pool (a `StartOperation` buy entry, then
   `AddMembers` buy entries; the type by credits/h per credit, `cargo.py`). From here the command ship picks
   contracts or trading in the pool by the measured net per hour (`choice.py`, `income.py`, `phases/command.py`).
4. FLEET: buy the extraction fleet in order (2 mining drones, 3 surveyors, 3 siphon drones, the transport), each as
   the budget allows; each surveyor surveys its share of the candidate sites (`survey_sites` rules). The
   command ship (surveyor, 400 fuel, fast) surveys the `command_surveys` most promising sites first, once, at its
   next idle moment (the bought surveyor drifts to its first one; `policy.command_survey_wanted`).
5. EXTRACTION: passes at once. From here the one `extraction` operation (`crew.py`, `phases/extraction.py`) runs in
   the background: started with what can run (the siphon at the best gas giant; the miners with a
   surveyor once a survey is cached, else added to the running operation when one is, `phases/mining.py`), the
   transports shared (all bought; `pool_transports` > 0 takes that many out of the trade pool, which cuts the pool's
   refill target: `Progress.pool_target_cut`).
6. GATE: BuildGate (no ship of its own, borrowing `gate_buyers` pool ships) until the gate is
   complete; without a pool its own shuttles are bought.
7. DONE: the moment the home gate is complete, from any phase, the script ends with no further command
(`finish.py`); what HQ runs is left as it is and resumes with the database.

From FLEET on, the trade pool's size is measured, with no cap (`sizing.py`, `phases/pool_size.py`): the completed
trade rounds of the last `size_window`, best credits per hour first, are dealt out to ships that each trade
`size_busy_share` of the time; a ship is worth having while its share earns at least the floor (`size_floor`, else a
drone's rate, or what one more extraction transport would add if more), within `size_band` either way (hysteresis),
and no more ships than routes earning it. The size moves one ship per `size_interval`. `phases/refill.py` brings the
pool to it: surplus ships finish their round and leave, spare ones feed, join the extraction or buy for a contract,
held ships stay untouched, and one is bought only if it pays back at the measured marginal rate. The extraction's
transports follow their own measured worth (`common/earning/haul.py`, `transports.py`): units the extractors dump at
the site times what they fetch more elsewhere, less price impact and fuel; a spare ship hauls while that beats its
trading.

Phases only go forward; every action and every new reason to wait is a `Decision` in the report (`progress.py`), with
the constants it used (`config.py`, each justified by a live number). The decisions are taken from game state, not
from counters (fleet targets, running actors, the cached construction), so a resumed run never repeats a purchase or
starts a second extraction. The waking (`scripts/common/waker.py`) follows the event bus: at once when a top-level
actor finishes, else every `tick_seconds` of clock time.
"""
from scripts.startup.app import RunHooks, StartupOptions, run_startup
from scripts.startup.config import StartupConfig
from scripts.startup.controller import StartupController
from scripts.startup.progress import Phase, Progress
from scripts.startup.register import RegistrationError, ensure_agent_token

__all__ = [
    "Phase", "Progress", "RegistrationError", "RunHooks", "StartupConfig", "StartupController", "StartupOptions",
    "ensure_agent_token", "run_startup",
]
