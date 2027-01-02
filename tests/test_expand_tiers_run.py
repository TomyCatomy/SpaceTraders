"""A whole expand run: the exploration is told its refresh tiers, and `tiers.json` switches them off."""
import json

import pytest
from support.expand import hooks, options, world

from runtime.store import StateStore
from scripts.expand import ExpandPhase, run_expand


@pytest.mark.parametrize("enabled", [True, False])
async def test_the_exploration_is_told_its_tiers_unless_they_are_off(tmp_path, enabled):
    server, store = world(), StateStore.in_memory()
    run = options(tmp_path)
    (tmp_path / "tiers.json").write_text(json.dumps({"enabled": enabled}))
    progress = await run_expand(run, hooks(server, store))

    assert progress.phase == ExpandPhase.DONE and not [d for d in progress.decisions if d.ok is False]
    [state] = [s for s in store.load() if s.kind == "explore"]
    assert state.market_age_default == (14400 if enabled else 0)
    assert progress.tiers == "off" if not enabled else "slow" in progress.tiers
