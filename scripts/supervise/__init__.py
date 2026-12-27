"""
The whole run, from a new agent to the server's reset, as one supervised command:

    python -m scripts.supervise --symbol AGENT --faction COSMIC --token-file tokens/AGENT.token

It registers the agent (`scripts.startup --register-only`), keeps HQ (`python -m hq`) up, runs `scripts.startup`
against it until the home gate is complete, does the handover, then keeps `scripts.expand` (which hauls) running
until the reset. A process that ends is started again with a growing pause. The same command resumes: the record says
the phase and the processes left running. A supervisor only: it shares nothing with what it runs but HQ's API.
Submodules: `record`, `process` (one child), `plan` (the commands), `handover`, `run` (`Orchestrator`).
Design: docs/design/supervise.md.
"""
from scripts.supervise.plan import Options
from scripts.supervise.record import Phase, SuperviseRecord
from scripts.supervise.run import Orchestrator

__all__ = ["Options", "Orchestrator", "Phase", "SuperviseRecord"]
