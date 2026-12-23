"""The demo's game: a DemoServer with two systems, their markets and shipyards, the HALCYON fleet and a contract."""
from scripts.ui_demo.world.build import build_world
from scripts.ui_demo.world.geography import GATE, HOME, OTHER, RESTRICTED
from scripts.ui_demo.world.server import AGENT, DemoServer

__all__ = ["AGENT", "GATE", "HOME", "OTHER", "RESTRICTED", "DemoServer", "build_world"]
