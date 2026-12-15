"""A snapshot of the startup controller as it was before operations step 8 (SetPolicy, StartPool, AssignJob,
StartActor(BuildGate), BuyShipsOrder, AddShips / RemoveShips), kept only so a test can build a store the way the live
runs did and resume it with the new controller (tests/test_startup_resume.py). It shares everything unchanged with
scripts/startup. Removed with the old commands in step 9."""
from support.old_startup.app import run_startup

__all__ = ["run_startup"]
