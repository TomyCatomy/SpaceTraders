# HQ operator cheat sheet

Short recipes for driving a live agent through HQ (`python -m hq`, `localhost:8000`, docs at `/docs`). Prefer these
routes over reading the cache database by hand.

## Ships
- Where a ship is and what holds it: `GET /ships` (each entry's `dispatcher`: `waypoint`, `nav_status`, `arrival`,
  `held_by` = actor ids holding its lease, `assignment.actor_id` / `assignment.job`). No need to search `/actors`.
- Take a ship away from the dispatcher: `POST /ships/hold {"ships": [...]}`; give it back: `POST /ships/release`.
- Start a job on a ship: `POST /ships/{ship}/assign {"job": ..., "params": {...}}`. The ship must be free: cancel the
  actor in `assignment.actor_id` first (`POST /actors/{id}/cancel`); ships in a pool or extraction leave through
  that actor's `.../ships/remove` route instead.
- Trips: job `station` `{waypoint, dock, jump}` (another system needs `jump: true`). When the trip ends the ship is
  idle and the dispatcher may give it a job at once; hold it first if it must wait there.

## Buying ships
- `POST /ships/buy {ship_type, count, shipyard, credit_reserve, max_price, then}`; `then` = `{job, params}`,
  `{hold: true}`, or a running pool / extraction role. The bought ships never sit idle in between.
- Leave `ship` (the presence ship) out when one of our ships is already docked at the shipyard (e.g. a `stay` probe):
  naming a ship another actor holds fails with a lease conflict.
- Progress: `GET /ships/orders` (`?finished=true` for done ones): phase, spent, each bought ship and where it went.

## Market and shipyard data
- A good everywhere: `GET /goods/{good}/prices`. One market: `GET /markets/{waypoint}`; a system's:
  `GET /systems/{s}/markets`. History: `GET /price-history?good=`.
- Shipyards of a system (ship types even without a ship there): `GET /systems/{s}/shipyards`; one yard with prices
  (only after a ship of ours docked there): `GET /shipyards/{waypoint}`; a type everywhere: `GET /ship-types/{t}/prices`.
- Gates: `GET /systems/{s}/jump-gate` (connections, built or not, jump prices); unknown links: `POST /actors
  {"kind": "fetch_jump_gate", "system", "waypoint", "max_age": null}` or `{"kind": "prospect", "system"}`.
- Scouting progress: `GET /systems/{s}/scouting` (`first_read.complete`, unread markets and shipyards, probe shares).

## Money and load
- Credits: `GET /agent`. Ledger: `GET /ledger`; per ship or job: `GET /earnings`, `GET /earnings/rates`.
- API usage: `GET /requests/summary`; health and scheduler: `GET /health`.

## Extraction
- `GET /extractions/{id}`: sites, extractors with measured `rate_per_hour`, transports, `transports_needed`.
- Add ships by role: `POST /extractions/{id}/ships {"role": extractor|store|surveyor|transport, "ships": [...],
  "site"}`; remove (after their cycle): `.../ships/remove {ships, hold}`; move extractors: `.../ships/move`.

## Deploying code (live runs)
- `bash live/deploy_hq.sh` (holds the watchdog off, stops HQ cleanly, restarts it, prints health). Stored actors
  resume.
