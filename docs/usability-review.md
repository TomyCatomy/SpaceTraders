# HQ usability review (suggestions only, 2026-12-15)

Question: could a human make sense of HQ's functional blocks without mastering them first, given a reasonable UI on
top of the API? Basis: CLAUDE.md, docs/code-map.md, docs/hq-operator.md, hq/routes/*, the dispatcher policy model, ~62 OpenAPI paths.

## Verdict

Not as it stands, but yes with a thin layer of nouns and read-models on top; no functionality needs to go. The read
side (markets, prospects, ledger, requests) is flat and answers concrete questions. The write side is the problem:

1. **Many ways to make ships do X**: `POST /ships/{ship}/assign`, `POST /actors`, policy rules (`PUT /policy`),
   `/pools*`, `/extractions/{id}/ships`, `POST /ships/buy` with `then`, `POST /commands`. Some kinds are jobs, some
   only actors; held/busy ships need `replace: true`.
2. **Overlapping nouns**: job, actor, pool, extraction, order, station, stay, scout probe all mean "what a ship is
   doing", but only pools and extractions are listed with ids. Held / reserved / leased / claimed / idle overlap.
3. **Names that leak implementation**: actor_id, lease, rescan, handover, HAND, max_age, pipeline, drift_escape.
   `PUT /policy` replaces the whole rules document.
4. **Ids the user cannot find**: actor/pool/extraction/order ids come only from earlier responses; finished actors
   have no history list; job `params` have no schema in `/jobs`; no `/systems` list.
5. **Inconsistent shapes and verbs**: removal via `POST .../remove`, never DELETE; 201 vs 200; `/ships/hold` (command)
   next to `/ships/orders` (read); prospects at three levels; money over `/agent`, `/ledger`, `/earnings`,
   `/earnings/rates`; errors give a message but no machine-readable fix.
6. **Hidden prerequisites** (scouted markets, a ship present for prices) surface as 422/503, not as a next step.

## Mental model: six nouns

**Fleet** (ships, what each does, buy/hold; Automation = policy as a sub-page), **Operations** (every running
business with one lifecycle), **Markets** (prices, shipyards, systems, gates, coverage), **Opportunities** (ranked
prospects), **Money** (credits, ledger, earnings), **Health** (stalled, API load, events).

| Route | Home |
|---|---|
| `GET /ships`, `/ships/hold`, `/ships/release`, `/ships/{ship}/assign`, `/ships/buy`, `/ships/orders` | Fleet |
| `/policy`, `/jobs`, `/dispatcher/rescan` | Fleet > Automation |
| `/actors*`, `/commands`, `/pools*`, `/extractions*`, `/explore` | Operations |
| `/health`, `/actors/stalled`, `/requests*`, `/events`, `/leases` | Health |
| `/markets/*`, `/goods/{g}/prices`, `/price-history`, `/shipyards/*`, `/ship-types/{t}/prices`, `/systems/{s}/waypoints`, `/jump-gate`, `/construction`, `/scouting` | Markets |
| `/prospects*`, `/systems/{s}/prospects`, `/extraction-sites`, `/survey-candidates`, `/surveys` | Opportunities |
| `/agent`, `/ledger`, `/earnings`, `/earnings/rates` | Money |

## Simplifications (all additive: old routes keep working)

1. **`GET /overview`** (small–medium): credits and net/h, ships by state, operations with status, stalled/parked
   counts, open orders, top 3 opportunities, and an `attention` list where each item carries a suggested action
   (method + route + prefilled body). Composes existing views.
2. **`GET /operations`, `/operations/{id}`** (medium): one read-only list over actors, pools, extractions, explore,
   orders, station and stay: id, kind, human title, one status enum, ships, net/h, waiting_on, links to legal
   actions; finished ones kept as history.
3. **`POST /operations {type, ships, params}`** (medium): one start door mapping to assign / actors / pools / buy;
   `GET /operation-types` with a JSON Schema per type and its prerequisites, so a UI can render forms; `replace`
   becomes an explicit confirmation in the error.
4. **Ship-centred actions** (small): `actions` and `operation_id` per ship on `GET /ships`; `POST /ships/{ship}/stop`
   for any holder type.
5. **Vocabulary pass with aliases** (small): operation id, one "manual (held)" state, "claimed by", "assigned on
   arrival", "re-evaluate"; per-rule policy editing (`/policy/rules/{n}`) with a match preview.
6. **Consistent verbs and errors** (small): DELETE mirrors of the remove routes; uniform `{ok, error_kind, message,
   next}`; `hint`/`fix` on 409/422; `blocked_by` for prerequisites.
7. **Opportunities hierarchy** (small): `/prospects` as the one entry, others as detail; an `act` link per prospect
   with a prefilled start body; data age badge.
8. **Discovery** (small–medium): `GET /systems` (coverage, gate status) and `GET /search?q=` for autocomplete.
9. **`GET /money`** (small): credits, net/h over windows, top earners and spenders, links to drill-downs.
10. **Intent layer** (large, defer): goals the dispatcher keeps true; that is the roadmap's utility allocator.

Unify `Operation` as a read-model plus a creation door only, not the runtime types (pools, extractions and job actors
have different internals). Order: (1) and (2) first, then (4) and (6), then (3) and (5); defer (10).

## First screen of a minimal UI

Header (credits, net/h, API load, attention count) · Attention list with one-click fixes · Operations table (title,
status, ships, net/h, waiting on; pause/resume/stop/open) · Fleet table (location, state, operation, allowed
actions) · Top 3 opportunities with "start" · Buttons: Buy ships, Start operation, Edit automation. A second tab
holds markets, shipyards, systems, ledger and request log.
