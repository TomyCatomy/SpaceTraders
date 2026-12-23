// The live event log, newest first: what happened in words; routine steps hidden unless asked for.
import { time } from '../../format.js';
import { html, useState } from '../../lib.js';
import { Button } from '../../parts/Button.js';
import { CheckField, SelectField } from '../../parts/Fields.js';
import { Mark } from '../../parts/State.js';
import { useConnection } from '../../live.js';
import { href } from '../../router.js';
import { useOperations } from '../money/text.js';
import { useLog } from './buffer.js';
import { kindName, what, who } from './words.js';

const TYPES = [{ value: 'life', label: 'Starts and endings' }, { value: 'problem', label: 'Problems' },
  { value: 'auto', label: 'Automation' }];
const IS = {
  life: (e) => ['actor.started', 'actor.finished', 'actor.cancelled', 'actor.paused', 'actor.resumed'].includes(e.type),
  problem: (e, tone) => tone === 'alert' || tone === 'held',
  auto: (e) => e.type.startsWith('dispatcher.'),
};

/** Neighbouring steps of one actor, or one change to an operation and its parts, become one line with a count. */
function folded(events) {
  const key = (e) => (e.type === 'actor.step' ? `${e.type} ${e.actor_id}`
    : e.type.startsWith('actor.') && e.type !== 'actor.finished' ? `${e.type} ${e.parent_id || e.actor_id}` : e.seq);
  return events.reduce((out, e) => {
    const last = out.at(-1);
    if (last && key(last.e) === key(e)) last.n += 1;
    else out.push({ e, n: 1 });
    return out;
  }, []);
}

function Line({ e, n, byId }) {
  const [text, tone] = what(e, byId);
  const from = who(e, byId);
  return html`<li class=${e.type === 'actor.step' && !tone ? 'routine' : ''}>
    <time>${time(e.at, true)}</time>
    <span class="health-mark">${tone && html`<${Mark} state=${tone} />`}</span>
    <span class="health-who">${from.op ? html`<a href=${href('operations', from.op.id)}>${from.name}</a>` : from.name}
      ${from.ships.length > 0 && html` <span class="dim">${from.ships.join(', ')}</span>`}</span>
    <span class="health-why">${text}${n > 1 && html` <span class="dim">${e.type === 'actor.step' ? `and ${n - 1} steps before` : `${n} parts`}</span>`}</span>
  </li>`;
}

export function Log() {
  const live = useLog();
  const connection = useConnection();
  const { byId } = useOperations();
  const [type, setType] = useState(null);
  const [kind, setKind] = useState(null);
  const [steps, setSteps] = useState(false);
  const [frozen, setFrozen] = useState(null);
  const source = frozen || live;
  const all = steps ? [...source.notable, ...source.steps].sort((a, b) => b.seq - a.seq) : source.notable;
  const kinds = [...new Set([...live.notable, ...live.steps].map((e) => e.kind).filter(Boolean))].sort();
  const shown = folded(all.filter((e) => (!kind || e.kind === kind) && (!type || IS[type](e, what(e, byId)[1]))))
    .slice(0, 200);
  const newer = frozen ? [...live.notable].filter((e) => e.seq > (frozen.notable[0]?.seq ?? frozen.at)).length : 0;
  const pause = () => setFrozen(frozen ? null : { ...live, at: Math.max(0, live.steps[0]?.seq ?? 0) });
  return html`<section class="section health-log">
    <div class="money-bar"><h2>Events <span class="money-total">since you opened this page</span></h2>
      ${newer > 0 && html`<span class="dim">${newer} new</span>`}
      <${Button} small onClick=${pause} aria-pressed=${frozen ? 'true' : 'false'}>${frozen ? 'Resume' : 'Pause'}<//></div>
    <div class="health-filters">
      <${SelectField} label="Show" empty="Everything" value=${type} options=${TYPES} onInput=${setType} />
      <${SelectField} label="From" empty="Any kind" value=${kind} onInput=${setKind}
        options=${kinds.map((k) => ({ value: k, label: kindName(k) }))} />
      <${CheckField} label="Routine steps" checked=${steps} onInput=${setSteps} />
    </div>
    ${connection !== 'live' && html`<p class="health-clear"><${Mark} state="held" /> The live connection is down; new
      events show when it is back.</p>`}
    ${!shown.length ? html`<p class="chart-empty">${type || kind ? 'No event matches.'
      : 'Nothing notable yet. Starts, endings, failures and automation appear here; tick Routine steps to watch the rest.'}
      </p>`
      : html`<ol class="health-events" aria-label="Events, newest first" tabindex="0">
        ${shown.map(({ e, n }) => html`<${Line} key=${e.seq} e=${e} n=${n} byId=${byId} />`)}</ol>`}
  </section>`;
}
