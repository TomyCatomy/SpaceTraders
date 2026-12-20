"""
In-memory SpaceTraders for tests. Implements only the endpoints actors use so far; extend it with each new actor.

Rules mirror the real API where it matters to actors (orbit/dock/navigate preconditions, fuel use, arrival time,
refuel cost; contracts, market listings and prices, buying cargo). Fuel use and flight time use the same formulas as
the planner (actors/routing.py), in the ship's flight mode, which persists across navigates and is set with PATCH
nav (refused here while in transit; the real API's behaviour there is unchecked and no actor does it). Ships in
transit arrive lazily when a request observes them after arrival.

Fuel: refuel buys from the market (to a full tank) where fuel is sold; FUEL can also be bought as cargo there
(`fuel_price` per unit, at most `fuel_volume` units per purchase), and `refuel` with `fromCargo` moves it into the tank
anywhere the ship is docked (each started 100 ship fuel takes one unit).

Markets: a waypoint's `goods` are listed as exports / exchange / imports; like the real API, prices (`tradeGoods`)
are only shown while one of the agent's ships is at the waypoint. Only exported and exchanged goods can be bought
here (whether the real API sells imports is an open question, see docs/architecture.md). A purchase is limited to
the good's `volume` (tradeVolume) and raises its price by `price_step`, so a repeated purchase shows in `snapshot()`.
Any listed good can be sold, `volume` units at most per sale; each sale lowers its sell price by `sell_step` (shown in
`snapshot()["sell_prices"]`), so a repeated sale shows too.
Prices can also drift with time: every `drift_period` of the server's clock adds each good's `drift` to its price
(at least 1), deterministically, so tests can watch fresh prices reach the cache (actors/scout.py).
`freeze()` stops that drift (the live game's simulation was once frozen), `unfreeze()` resumes it from
now; trades still move prices.

Surveys: `add_asteroid` adds a surveyable waypoint (type ASTEROID etc., deposit traits, the goods its surveys may
find). A ship with surveyor mounts (`mounts=["MOUNT_SURVEYOR_I"]`, strength 1/2/3 for I/II/III) in orbit there gets
one survey per point of strength, generated deterministically from the waypoint and its survey count, and a reactor
cooldown of `survey_cooldown`; a survey (or extraction) during the cooldown answers 409 / 4000 like the real API.
`GET /my/ships/{ship}/cooldown` answers 204 when there is none. `surveys` keeps every survey handed out.

Mining: a ship with mining lasers (`MOUNT_MINING_LASER_I/II/III`) in orbit at an asteroid with `deposits` extracts
`LASER_YIELD` units per laser (summed, capped at the hold's free room; a full hold answers 4228) and gets a reactor
cooldown of the longest `LASER_COOLDOWN` of its lasers. The good is deterministic: the waypoint's deposits in turn
(`extracted` counts extractions there). Extracting with a survey (`POST .../extract/survey`, the survey verbatim)
draws from the survey's deposits in turn instead; a survey not handed out by this server or changed answers 4220,
an expired one 4221, one used `SURVEY_USES[size]` times 4224 (exhausted), one of another waypoint 4270.
Siphoning (`add_gas_giant`, `POST .../siphon`): a ship with `MOUNT_GAS_SIPHON_I/II/III` in orbit at a GAS_GIANT gets
`SIPHON_YIELD` units per siphon of the giant's gases in turn, and a `SIPHON_COOLDOWN`; no surveys.
Transfers (`POST .../transfer`) need both ships at the same waypoint (4234) and both docked or both in orbit (4271),
the units in the sender's hold (4218 / 4219) and room in the receiver's (4217); the response shows both holds, as the
real API's `cargo` and `targetCargo`. Jettison removes units anywhere.

Shipyards (`add_shipyard`): a waypoint with ship types for sale has the SHIPYARD trait. Like the real API, a shipyard
read always lists `shipTypes`, and `ships` (prices and specs) only while one of the agent's ships is there. Buying
(`POST /my/ships`) needs one of our ships at the shipyard and the credits; the new ship appears docked there, named
`<agent>-<n>`, built from the type's spec, and the type's price rises by its `price_step`, so a repeated purchase shows
in `snapshot()` (the fleet and `ship_prices`).

Jump gates (`add_gate`, gates.py): connections and, with `materials`, a construction site. Supplying it (`POST
.../construction/supply`) needs the ship at the site (4802) and docked (4244), a required material (4800), no more
than still required (4801) and the units aboard (4219); `snapshot()["construction"]` shows each site's materials.
Jumps (`POST .../jump`, jumps.py): from a built gate the ship orbits (4214 in transit, 4236 not in orbit, 4254 not at
a gate, 4256 origin under construction) to a connected (4255), built (4262) gate, outside a cooldown (409 / 4000),
with the credits (4600) for one ANTIMATTER at the origin gate (its listing's price, else `antimatter_price`); the
ship is in orbit there at once with a `jump_cooldown`; `jumps` logs them. Navigating to another system answers 4202.

Registering (`POST /register`, register.py): needs a Bearer (account) token (401 without), refuses a symbol already
registered (409 / 4111), and needs a contract offer, which becomes the starting contract. The new agent's symbol
(`agent_symbol`, default TESTER) names its bought ships; the world's ships are its starting fleet.
"""
from harness.fake_server.server import FakeServer

__all__ = [
    "FakeServer",
]
