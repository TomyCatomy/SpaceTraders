// Operations that run without getting anywhere, and ships nothing uses; parked ones kept quiet.
import { ago } from '../../format.js';
import { useNow } from '../../clock.js';
import { html } from '../../lib.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { Mark } from '../../parts/State.js';
import { href } from '../../router.js';
import { useResource } from '../../store.js';
import { plain, useOperations } from '../money/text.js';
import { kindName } from './words.js';

function Actor({ a, byId, now, tone }) {
  const op = byId.get(a.actor_id) || byId.get(a.parent_id);
  return html`<li><${Mark} state=${tone} />
    <span class="health-who">${op ? html`<a href=${href('operations', op.id)}>${op.title}</a>` : kindName(a.kind)}
      ${a.ships.length > 0 && html` <span class="dim">${a.ships.join(', ')}</span>`}</span>
    <span class="health-why">${plain(a.reason)}</span>
    <span class="health-since">${tone === 'idle' ? '' : `no progress since ${ago(a.since, now)}`}</span></li>`;
}

export function Stalled() {
  const { data, error, loading, reload } = useResource('/actors/stalled', null, { every: 30000, on: 'actor.finished' });
  const { byId } = useOperations();
  const now = useNow(30000);
  const quiet = data && !data.actors.length && !data.ships.length;
  return html`<section class="section health-stalled">
    <h2>Stuck or unused <span class="money-total">for ${data?.minutes ?? 20} minutes or more</span></h2>
    <${ErrorNote} error=${error} onRetry=${reload} />
    ${loading && html`<p class="muted">Looking.</p>`}
    ${quiet && html`<p class="health-clear"><${Mark} state="working" /> Nothing is stuck and no ship is lying unused.</p>`}
    ${data && !quiet && html`<ul class="health-list">
      ${data.actors.map((a) => html`<${Actor} key=${a.actor_id} a=${a} byId=${byId} now=${now} tone="alert" />`)}
      ${data.ships.map((s) => html`<li key=${s.ship}><${Mark} state=${s.held ? 'held' : 'idle'} />
        <span class="health-who"><a href=${href('fleet', s.ship)}>${s.ship}</a></span>
        <span class="health-why">${s.held ? 'Held. ' : ''}${plain(s.reason)}</span>
        <span class="health-since">unused since ${ago(s.since, now)}</span></li>`)}
    </ul>`}
    ${data?.parked.length > 0 && html`<details class="health-parked">
      <summary>${data.parked.length} waiting on purpose</summary>
      <ul class="health-list">${data.parked.map((a) => html`<${Actor} key=${a.actor_id} a=${a} byId=${byId} now=${now}
        tone="idle" />`)}</ul></details>`}
  </section>`;
}
