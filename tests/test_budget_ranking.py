"""The budget's rules (runtime/budget/ranking.py) and its reservations (book.py), without actors."""
from datetime import timedelta

from runtime.budget import LAPSE, Budget, ClaimKind, budget_view, ship_score
from runtime.clock import FakeClock
from runtime.store import StateStore

C, S, G, T = ClaimKind.CONTRACT, ClaimKind.SHIP, ClaimKind.GATE, ClaimKind.TRADE


def make(working_cash: int = 0) -> tuple[Budget, FakeClock]:
    clock = FakeClock()
    return Budget(StateStore.in_memory().engine, clock, working_cash=working_cash), clock


def test_a_claim_is_granted_what_the_credits_pay():
    budget, _ = make()
    grant = budget.ask("s1", S, credits=10_000, need=4_000)
    assert grant.ok and grant.amount == 4_000 and budget.reserved() == 4_000


def test_two_spenders_never_count_the_same_credits():
    budget, _ = make()
    assert budget.ask("s1", S, credits=5_000, need=4_000).ok
    second = budget.ask("s2", S, credits=5_000, need=4_000)  # 1,000 are free, 4,000 are reserved by s1
    assert not second.ok and second.amount == 0 and "4000 reserved by others" in second.waiting


def test_asking_again_tops_up_and_never_doubles_a_reservation():
    budget, _ = make()
    budget.ask("s1", S, credits=5_000, need=4_000)
    again = budget.ask("s1", S, credits=5_000, need=4_000)  # e.g. a step replayed after a crash
    assert again.amount == 4_000 and budget.reserved() == 4_000


def test_contract_goods_rank_before_ships_and_a_ship_waits():
    budget, _ = make()
    budget.ask("c1", C, credits=3_000, need=2_400, want=0)  # registered, not asking yet
    ship = budget.ask("s1", S, credits=3_000, need=2_000)
    assert not ship.ok and "behind" in ship.waiting
    assert budget.ask("c1", C, credits=3_000, need=2_400).amount == 2_400  # the contract takes its goods
    budget.release("c1")
    assert budget.ask("s1", S, credits=600, need=500).ok


def test_ships_rank_by_expected_payback_per_credit_then_age():
    budget, clock = make()
    budget.ask("slow", S, credits=1_000, need=900, want=0, score=1.0)
    clock.advance(1)
    budget.ask("fast", S, credits=1_000, need=900, want=0, score=3.0)
    assert [c.key for c in budget.claims()] == ["fast", "slow"]
    assert not budget.ask("slow", S, credits=1_000, need=900, score=1.0).ok  # behind fast's 900
    assert budget.ask("fast", S, credits=1_000, need=900, score=3.0).ok


def test_gate_ranks_after_ships_and_contracts_first():
    budget, _ = make()
    budget.ask("g", G, credits=100, need=50, want=0)
    budget.ask("s", S, credits=100, need=50, want=0)
    budget.ask("c", C, credits=100, need=50, want=0)
    assert [c.key for c in budget.claims()] == ["c", "s", "g"]


def test_a_contract_short_of_cash_buys_only_above_the_working_cash():
    budget, _ = make(working_cash=1_000)
    grant = budget.ask("c", C, credits=1_500, need=2_400, want=600, minimum=60)
    assert grant.amount == 500  # 1,500 less the 1,000 trading compounds from
    budget.release("c")
    funded = budget.ask("c2", C, credits=3_000, need=2_400)  # the cash pays for all of it: no floor
    assert funded.amount == 2_400


def test_other_spenders_keep_their_own_floor_and_the_working_cash():
    budget, _ = make(working_cash=1_000)
    assert not budget.ask("s", S, credits=10_000, need=5_000, keep=6_000).ok  # leaves 5,000 < keep
    assert budget.ask("s", S, credits=10_000, need=5_000, keep=5_000).ok
    assert not budget.ask("g", G, credits=1_200, need=500).ok  # would leave 700 < working cash


def test_trading_gets_the_cash_a_hopeless_claim_cannot_use_and_leaves_what_a_fundable_one_needs():
    budget, _ = make()
    budget.ask("c", C, credits=1_500, need=100_000, want=0)
    assert budget.room("t", T, 1_500) == 1_500  # the contract is out of reach: trading compounds the cash
    budget.release("c")
    budget.ask("c", C, credits=1_500, need=1_000, want=0)
    assert budget.room("t", T, 1_500) == 500  # 1,000 stay for the contract it can pay in full


def test_a_trade_reservation_is_seen_by_the_others_and_given_back_as_spent():
    budget, _ = make()
    budget.ask("t", T, credits=5_000, need=3_000, minimum=0)
    assert budget.room("s", S, 5_000) == 2_000
    budget.spent("t", 3_000)  # bought: the credits left the account
    assert budget.reserved() == 0 and budget.room("s", S, 2_000) == 2_000


def test_reservations_lapse_and_are_freed_with_their_owner():
    budget, clock = make()
    budget.ask("a", S, credits=5_000, need=2_000, owner="actor-1")
    budget.ask("b", S, credits=5_000, need=1_000, owner="actor-2")
    assert budget.sweep({"actor-2"}) == ["a"]  # actor-1 no longer runs (a crash): its credits come back
    assert budget.reserved() == 1_000
    clock.advance(LAPSE.total_seconds() + 1)
    assert budget.claims() == [] and budget.ask("c", S, credits=5_000, need=100).ok  # nobody asked for LAPSE
    assert budget.release_owner("nobody") == 0


def test_a_claim_keeps_what_it_holds_when_the_cash_shrinks():
    budget, _ = make()
    budget.ask("s", S, credits=5_000, need=4_000)
    assert budget.ask("s", S, credits=3_000, need=4_000).amount == 4_000  # granted once: still held


def test_the_view_lists_claims_in_rank_order_with_reasons():
    budget, _ = make(working_cash=500)
    budget.ask("c", C, credits=1_000, need=5_000, want=300, minimum=300, reason="contract goods")
    budget.ask("t", T, credits=1_000, need=200, minimum=0, reason="trade round")
    view = budget_view(budget, 1_000)
    assert [(c.rank, c.key) for c in view.claims] == [(1, "c"), (None, "t")]
    assert view.credits == 1_000 and view.reserved == 500 and view.free == 500 and view.working_cash == 500
    assert view.claims[0].waiting is None and view.claims[0].reason == "contract goods"


def test_ship_scores_use_the_measured_rate_else_the_documented_default():
    class Entry:
        def __init__(self, at, amount, ship, kind):
            self.at, self.amount, self.ship, self.actor_kind = at, amount, ship, kind

    class Reader:
        def __init__(self, entries):
            self.entries = entries

        def ledger(self, since, limit=None):
            return self.entries

    now = FakeClock().now()
    default, note = ship_score(Reader([]), now, 30_000)
    assert default == 3_000 / 30_000 and "assumed" in note
    entries = [Entry(now - timedelta(hours=1), 1_000, "S1", "trade") for _ in range(6)]
    score, note = ship_score(Reader(entries), now, 30_000, "trade")
    assert score == 6_000 / 30_000 and "measured for trade" in note
    assert ship_score(Reader(entries), now, 30_000, "extraction")[1] == "6000 credits/h measured fleet-wide"


def test_the_trading_budget_is_kept_from_ships_and_the_gate_but_not_from_trading_or_contracts():
    budget, _ = make(working_cash=10)
    budget.trade_floor = 6_000
    ship = budget.ask("s1", S, credits=10_000, need=5_000)
    assert not ship.ok and budget.room("g", G, 10_000) == 0  # the unfunded ship is ahead of the gate
    assert budget.room("t", T, 10_000) == 6_000  # trading has its budget although a ship waits ahead
    assert budget.ask("c1", C, credits=10_000, need=20_000, want=8_000).amount == 8_000  # contracts share it
    assert budget.room("s1", S, 30_000) == 30_000 - 8_000 - 12_000  # contracts first; the budget is filled by them
