"""What a claim is for, and the numbers of the budget (each justified here)."""
from datetime import timedelta
from enum import StrEnum


class ClaimKind(StrEnum):
    CONTRACT = "CONTRACT"  # the goods of an accepted contract: near-certain payment, always first
    SHIP = "SHIP"  # buying a ship: an investment, ranked by expected payback per credit
    GATE = "GATE"  # jump gate materials: a long-term investment, after the ships
    TRADE = "TRADE"  # a trade round's working cash: it comes back with the sale, never ranked
    FEED = "FEED"  # the goods of a feed to a gate material's maker
    JUMP = "JUMP"  # a jump's ANTIMATTER: small, and it unblocks a ship already bound somewhere


# Rank order of the kinds; TRADE is not in the order (it compounds the cash and is never made to wait for a claim
# that the cash cannot pay in full anyway: ranking.py).
TIERS = {ClaimKind.JUMP: 0, ClaimKind.CONTRACT: 1, ClaimKind.SHIP: 2, ClaimKind.GATE: 3}

# A claim nobody asked for in this long is dropped (and its reservation freed). Waiting askers re-ask about every
# minute (BuyGood: CREDITS_WAIT), a trip to a market takes minutes, so half an hour only catches the forgotten.
LAPSE = timedelta(minutes=30)

# Expected net credits per hour of one ship when nothing measured exists yet (a ship's score = rate / price): the
# order of magnitude of what a trade or mining ship made in the live runs (docs/live-runs/).
DEFAULT_RATE_PER_HOUR = 3_000.0
