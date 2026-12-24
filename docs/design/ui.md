# HQ's web UI

HQ serves it at `/ui/` (`/` redirects there). It is a client of the HTTP API only. No build step: ES modules, Preact +
htm (vendored in `hq/ui/vendor/`), plain CSS, one self-hosted font. Works offline on localhost; loads nothing from
other hosts.

## The idea

A flight controller's plotting table. The system's star chart is the first thing on screen and it is alive: real
waypoint coordinates, ships creeping along their transit lines. Below it runs the **horizon**, a time axis from now
into the next hour on which every arrival and cooldown is a mark sliding left towards "now". Everything in this game is
waiting for something; the horizon shows for what. Those two are the signature. Everything else stays quiet.

## Look

- **Ground** petrol (`--void`), **ink** warm bone. Never pure black or white, no gradients on UI, no glow, no blur or
  glass, no drop shadows, no neon, no starfield wallpaper, no emoji, no icon font. The only stars are on the chart.
- **Selection inverts**: the selected tab, row or chart label is bone with petrol ink. That is the one loud gesture;
  use it for selection and the primary button only.
- **Structure is ruled, not boxed.** Sections are separated by 1px `--rule` lines and space, as on a printed chart
  plate. No cards, no rounded tiles, no nested panels. Radius is 0, except ships and stars, which are round.
- **Signals mean state**: working green, incoming blue, held amber, alert coral, idle grey. Always with a shape or a
  word, never colour alone. Never use them for headings, links or decoration.
- **Type**: Saira only; its *width* carries the hierarchy (`font-stretch`). Wide (125%) for the agent callsign, page
  titles and the few big figures; normal for prose and controls; narrow (78%) for tables, symbols and chart labels, so
  long symbols such as `X1-DH7-B15E` fit. Tables and figures use tabular numerals. Sentence case everywhere: no
  all-caps labels, no letterspaced eyebrows over headings, no `01 / 02` numbering, no "SYS.STATUS" pretend jargon.
- **Motion** only shows real change: ships move by real time, a changed figure ticks, a new event slides in. No entrance
  animations. `prefers-reduced-motion` stops all of it but position updates.
- **Copy** is plain: a control says what it does ("Hold ship", "Stop and release ships"), the toast repeats the verb
  ("Ship held"). An empty state says what would fill it and offers that action. An error shows the API's `error`
  text and its `fix` requests as buttons.
- Dense but legible: 13px minimum, table rows 32px. Contrast at least 4.5:1 for text. Visible focus (2px bone outline).
  Everything works by keyboard. From 1440px down to 390px wide: tables scroll inside their own region or drop columns,
  the page never scrolls sideways.

## Layout

A 64px masthead: callsign (wide) and headquarters; page tabs; at the right credits, net per hour, an attention count
and the connection state. Pages (hash routes):

| Route | Page | Answers |
|---|---|---|
| `#/` | Bridge | what is happening now: chart (fills the view), attention and operations beside it, horizon below |
| `#/fleet[/{ship}]` | Fleet | where each ship is, what it does, what I can do with it |
| `#/operations[/{id}]` | Operations | each running business, its ships, money and history; start one |
| `#/markets[/{waypoint}]` | Markets | where goods are cheap and dear; price history; shipyards |
| `#/prospects` | Prospects | what would earn most, and start it |
| `#/money` | Money | where credits came from and went; what is reserved |
| `#/automation` | Automation | the rules that give idle ships work |
| `#/health` | Health | API load, stalled actors, the event log |

A list page is a table; opening a row shows its detail in a pane at the right (full width on a phone), and the URL
names it.

## Code

`hq/ui/`: `index.html`, `css/` (`tokens.css`, `base.css`, `parts.css`, one file per page), `js/`. Files at most 150
lines, one concern each, like the rest of the repository. Every raw colour is in `tokens.css`.

- `js/lib.js`: re-exports `html`, `render` and the hooks from the vendored module.
- `js/api.js`: `get(path, params)`, `send(method, path, body)`: throw `ApiError {status, code, message, fix, blockedBy}`.
- `js/store.js`: `useResource(path, params, {every, on})` → `{data, error, loading, reload}`: shared per URL, polled
  while used and while the tab is visible, reloaded on matching live events (debounced), keeps old data while loading.
- `js/live.js`: the one `EventSource('/events')`; `useEvents()` (the last 300), `useConnection()`, `onEvent(fn)`.
- `js/router.js`: `useRoute()` → `{page, id, query}`; `go(path)`, `href(...)`.
- `js/format.js`: credits, rates, ages, countdowns, symbols, good and kind names in words.
- `js/clock.js`: `useNow(ms)`: the server's time (offset from the `Date` header), shared ticker.
- `js/parts/`: shared components: `Table`, `Pane`, `State` (dot shape + word), `Figure`, `Button`, `ConfirmButton`
  (second click confirms; for anything that stops, sells or buys), `FixButtons` (runs `RequestView`s: a GET opens its
  page, a DELETE asks first), `Toasts` (`toast(text, tone)`), `Empty`, `ErrorNote`, `Field`s, `SchemaForm`, `LineChart`.
- `js/pages/<page>.js` (or a folder of that name), default export a component taking `{route}`.

## The tour

`js/tour/` walks a new user through the pages; it only points at things and calls nothing itself.

- A first visit (nothing under `hq.tour` in `localStorage`) gets a small offer, docked and not modal, early in the Tab order and announced politely; answering it in one tab
  withdraws it in the others. The masthead's
  Tour button opens the tour at any time: at the step it was left on (with "Start over"), else at step 1. Storage that
  fails or holds rubbish counts as seen. Storage is read again before each write: tabs share it.
- A step goes to its route (replacing the history entry), waits up to 2.5 s for its target, then its fallback, then
  marks nothing. The rest of the page is veiled and `inert`; the veil takes every click. Left and right arrows step, up and down scroll a long
  text, Escape leaves;
  leaving returns to the route, its scroll position and the Tour button. Browser Back ends the tour where it lands.
- The panel stands beside the target (right, left, below, above); when none has room it takes the bottom right corner
  and a tall mark is cut short above it. On a phone it is docked at the bottom, at most 45% of the height (75% in a
  window under 500px). The panel is always wholly inside the window, over the masthead if need be: only its text
  scrolls, and in a window that short the words come before the mark.
- **To add a step**, add an entry to `js/tour/steps.js` (`route`, `target`, optional `fallback`, `title`, `text`; a text that speaks of
  something that may be missing has a `fallbackText`, used when `needs`, else the target, is not there) and
  put `data-tour="name"` on the element it marks. The tour finds elements by `data-tour` only, never by class; where a
  page draws a different element on a phone, both carry the name. `tests/test_hq_ui.py` checks every name exists.
