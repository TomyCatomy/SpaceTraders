# HQ's web UI: the shared parts

For page-builders; the design is `ui.md`. Paths are under `hq/ui/`; imports are relative with `.js`
(`'../parts/Table.js'` from `js/pages/`). Verify with `python -m scripts.ui_demo --port N`.

**Yours:** `js/pages/<page>.js` (default export, gets `{route}`; submodules in `js/pages/<page>/`) and
`css/<page>.css` (already linked; `@import` for more). Prefix your classes with the page's name. Files ≤150 lines, no raw
colours (tokens only), no remote URLs. Root element: `<div class="page">` (the masthead is sticky, `--masthead` high:
a full-view page uses `calc(100dvh - var(--masthead))`).

## Modules

- `js/lib.js`: `html, render, h, Component, createContext`, `useState, useEffect, useLayoutEffect, useMemo, useRef,
  useCallback, useReducer, useContext, useErrorBoundary`. No `Fragment`: return several roots. Components:
  `` html`<${X} a=${1}>…<//>` ``.
- `js/api.js`: `get(path, params)`, `send(method, path, body)` (reloads every used resource afterwards, also on
  refusal), `url(path, params)` (array = repeated key; null/'' left out). Both throw `ApiError {status, code, message,
  fix, blockedBy}`; status 0 / code `unreachable`: no HQ. A body with `ok: false` throws too.
- `js/store.js`: `useResource(path, params, {every, on})` → `{data, error, unread, loading, reload}`. `path` null: idle.
  `every`: ms (stops while the tab is hidden). `on`: event types (`'actor.step'`, `'dispatcher.*'`) or `(event) => bool`;
  debounced. `unread`: 404 `not_cached` or 503, a normal "not read yet" state. `loading`: no data and no error yet.
  Data is kept over reloads and failures (dropped on 404). `invalidate(prefix)` reloads by URL prefix.
- `js/live.js`: `useEvents()` (last 300, **newest first**, no snapshots), `useConnection()`
  (`'live'|'reconnecting'|'offline'`), `onEvent(fn)` → unsubscribe (also gets `snapshot {seq, actors}`, `lagged`).
  An event: `{type, at, actor_id, kind, phase, status, summary, detail, …}` (runtime/events/types.py).
- `js/router.js`: `useRoute()` / `route` → `{page, id, query}`; `href(page, id?, query?)` → `'#/fleet/X?a=1'`;
  `go(path, {replace})` takes that or `'/fleet/X'`; `PAGES`.
- `js/format.js` (`—` for missing): `credits` 1,234,567; `compact` 1.23M; `signed(n, short)` +12 / −12; `rate(n, short)`
  +12/h; `duration(s)`; `ago(at)` "3 min ago"; `until(at)` "in 4 min 10 s"; `time(at, seconds)`; `dateTime(at)`;
  `words`/`good`/`kind` (IRON_ORE → Iron ore); `shipType` (SHIP_LIGHT_HAULER → Light hauler); `waypoint` (→ B15E);
  `system`; `toMs(at)`; `DASH`, `MINUS`.
- `js/tour/`: the tour (`ui.md`, "The tour"): `Tour.js` (mounted in `app.js`), `opener.js` (the masthead's button),
  `steps.js` (mark a target with `data-tour="name"`), `css/tour.css`.
- `js/clock.js`: `useNow(ms=1000)` → server time in ms (use it for countdowns: `until(at, useNow())`), `serverNow()`.

## Parts (`js/parts/`, named exports)

- `Page.js`: `PageHead {title, sub, children: actions}`; `Split {pane, children}` (list; pane at the right, over the page
  when narrow). `pane=${route.id && html`<${Pane} …/>`}`.
- `Pane.js`: `Pane {title, sub, closeHref | onClose, actions, children}`; Escape closes.
- `Table.js`: `Table {columns, rows, rowKey='id'|fn, href(row), selected: key, groupBy(row), groupLabel(key, rows),
  empty: vnode, initialSort: {key, dir:'asc'|'desc'}, label}`. Column: `{key, label, align:'right', render(row),
  sort: true|fn(row), width:'8rem', hide:'phone'}`. `rows` null: nothing; `[]`: `empty`. With `href` the first cell is
  the link (don't put controls in it); Up/Down move, Enter opens. Scrolls in its own region.
- `State.js`: `State {state, label}`: `working|incoming|held|alert|idle`, or an operation status (running, starting,
  waiting, paused, done, failed, stopped); label defaults to the word. `Mark {state}` (shape only; needs a word beside
  it), `signalOf(state)`.
- `Figure.js`: `Figure {label, value, sub, big, href, title}`; flashes when `value` (a string) changes.
- `Button.js`: `Button {kind:'plain'|'primary'|'quiet', small, busy, disabled, href, onClick, type, children}`.
- `ConfirmButton.js`: `ConfirmButton {label, confirm, onConfirm (async), done: toast, kind, small, disabled}`; second
  click runs, errors toast. For anything that stops, sells or buys.
- `FixButtons.js`: `FixButtons {fix: [RequestView], small=true, onDone(fix)}`: GET opens its page; DELETE, buy, sell,
  remove, move, stop, take ask first. `fixes.js`: `pageFor(apiPath)`, `destructive(fix)`.
- `Toasts.js`: `toast(text, tone='working')` (tone `alert` for errors). `<Toasts>` is already mounted.
- `Empty.js`: `Empty {title, text, children: actions}`.
- `ErrorNote.js`: `ErrorNote {error, onRetry, onDone}`: text, fixes, retry; "Not read yet" for unread; null: nothing.
- `Fields.js`: `TextField, NumberField, TextAreaField {label, hint, error, value, onInput(value), …attrs}`
  (NumberField gives number|null); `SelectField {…, options: [string|{value,label}], empty: label of a null option}`;
  `CheckField {label, checked, onInput(bool)}`; `Field {id, label, hint, error, children}`, `useId()`.
- `SchemaForm.js`: `SchemaForm {schema, values, only: [names], onSubmit(changed), submitLabel, disabled, onChange(changed,
  {valid, errors}), children}`. `changed` holds only what differs from `values`, else the schema's default; a cleared
  nullable is `null`; a changed nested object comes whole. With `onSubmit` it is a `<form>` with its button (let it
  throw, then show the `ApiError` yourself); without, fields only, for your own form (use `onChange`). For PATCH:
  `only=${kind.live_params}` (filter on `x-live`), `values=${operation.params}`. Unions and dicts are JSON textareas.
  Give it a `key` when switching between subjects.
- `LineChart.js`: `LineChart {series: [{name, tone, points: [[date, number]]}], height=220, step, zero, format=compact,
  label, empty}`. Tones: `bone, working, incoming, held, alert, idle, extra` (state colours only for states; a lone
  neutral series: `bone`). Crosshair by pointer or arrow keys, legend for 2+, end labels if they fit.

## CSS classes (`css/base.css`)

`.page`, `.section` (ruled top; `h2`/`h3` inside), `.columns` (auto grid), `.row`, `.stack`, `.figures`, `dl.facts`,
`ul.list`, `.muted`, `.dim`, `.narrow`, `.wide`, `.num`, `.nowrap`, `.tone-<signal>` (sets `--tone`, used by marks and
chart keys; it does not colour text), `.button` / `.link`. Selection: bone background, `color: var(--ink)`.
