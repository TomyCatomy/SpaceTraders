"""The gate plan: the builder (pure), the PLAN phase's decisions, and a run that stores the plan."""
from datetime import UTC, datetime, timedelta

from support.startup import AGENT, GATE, hooks, options, world
from support.startup_obs import NOW, observation, progress

from models.systems.supply_chain import SupplyChain
from runtime.store import StateStore
from scripts.startup import Phase, StartupConfig, run_startup
from scripts.startup.phases import decide
from scripts.startup.plan import BUY, EXTRACT, GatePlan, Maker, build_plan, pick_maker, wanted_goods
from scripts.startup.progress import Progress, load_progress

CHAIN = SupplyChain(exportToImportMap={"FAB_MATS": ["IRON", "QUARTZ_SAND"], "IRON": ["IRON_ORE"]})


def test_a_maker_is_the_best_supplied_then_the_cheapest_exporter():
    low, high, cheap = Maker(market="A", supply="LIMITED", price=10), Maker(market="B", supply="HIGH", price=90), \
        Maker(market="C", supply="HIGH", price=50)
    assert pick_maker([low, high, cheap]) is cheap and pick_maker([Maker(market="Z"), low]) is low
    assert pick_maker([]) is None


def test_the_plan_names_each_materials_maker_and_its_inputs_by_source():
    plan = build_plan(NOW, GATE, {"FAB_MATS": 100, "ADVANCED_CIRCUITRY": 5}, CHAIN,
                      {"FAB_MATS": [Maker(market="F52", supply="MODERATE", price=1400)]}, {"FAB_MATS": 1391})
    fab, circuits = plan.materials
    assert fab.maker.market == "F52" and fab.resting == 1391 and fab.units == 100
    assert {i.good: i.source for i in fab.inputs} == {"IRON": BUY, "QUARTZ_SAND": EXTRACT}  # raw sand: only mining
    assert circuits.maker is None and circuits.inputs == [] and plan.unknown_makers() == ["ADVANCED_CIRCUITRY"]
    assert GatePlan.model_validate_json(plan.model_dump_json()) == plan  # it survives a restart


def _plan_obs(**kwargs):
    return observation(gate_needs={"FAB_MATS": 20}, chain=CHAIN, **kwargs)


def test_plan_phase_reads_what_is_missing_then_waits_for_the_makers_then_builds_anyway():
    cfg = StartupConfig(plan_wait=600.0)
    first = decide(Phase.PLAN, observation(), progress(Phase.PLAN), cfg)
    assert {a.key for a in first if a.key.startswith("fetch:") and a.key != "fetch:agent"} == {
        "fetch:gate", "fetch:supply_chain"}
    waits = decide(Phase.PLAN, _plan_obs(), progress(Phase.PLAN), cfg)
    assert any(a.waiting and a.key == "plan" for a in waits)
    late = _plan_obs(now=NOW + timedelta(seconds=601))
    built = next(a for a in decide(Phase.PLAN, late, progress(Phase.PLAN), cfg) if a.plan)
    assert built.plan.unknown_makers() == ["FAB_MATS"] and "no maker known" in built.text
    known = _plan_obs(makers={"FAB_MATS": [Maker(market="M1", supply="HIGH")]})
    actions = decide(Phase.PLAN, known, progress(Phase.PLAN), cfg)
    assert any(a.plan and a.plan.materials[0].maker.market == "M1" for a in actions)
    assert any(a.advance is Phase.TRADE for a in actions)


def test_a_stored_plan_or_no_gate_leaves_plan_at_once():
    stored = progress(Phase.PLAN)
    stored.plan = build_plan(NOW, GATE, {"FAB_MATS": 1}, CHAIN, {}, {})
    for obs, prog in [(observation(), stored), (observation(gate=None), progress(Phase.PLAN)),
                      (observation(gate_complete=True), progress(Phase.PLAN))]:
        actions = decide(Phase.PLAN, obs, prog, StartupConfig())
        assert any(a.advance is Phase.TRADE for a in actions) and not any(a.plan for a in actions)


async def test_a_run_stores_the_plan_with_the_maker_found_by_the_scouts(tmp_path):
    progress_ = await run_startup(options(tmp_path, target_credits=300_000), hooks(world(), StateStore.in_memory()))
    plan = load_progress(tmp_path / "progress.json").plan if (tmp_path / "progress.json").exists() else progress_.plan
    assert isinstance(progress_, Progress) and plan is not None and plan.gate == GATE
    assert {m.good: m.maker.market for m in plan.materials if m.maker} == {
        "FAB_MATS": "X1-TEST-M1", "ADVANCED_CIRCUITRY": "X1-TEST-M1"}
    assert AGENT and any(d.key == "plan" and d.text.startswith("gate plan:") for d in progress_.decisions)


def test_raw_goods_the_chain_lists_as_made_from_explosives_are_extracted():
    """The live chain lists every ore as an export of EXPLOSIVES."""
    chain = SupplyChain(exportToImportMap={"FAB_MATS": ["IRON", "QUARTZ_SAND"], "IRON": ["IRON_ORE"],
                                           "IRON_ORE": ["EXPLOSIVES"], "QUARTZ_SAND": ["EXPLOSIVES"]})
    plan = build_plan(datetime(2026, 1, 1, tzinfo=UTC), "X1-A-G", {"FAB_MATS": 10}, chain, {}, {})

    assert {i.good: i.source for i in plan.materials_inputs()} == {"IRON": "buy", "QUARTZ_SAND": "extract"}
    assert wanted_goods(plan, chain) == ["QUARTZ_SAND", "IRON_ORE"]
