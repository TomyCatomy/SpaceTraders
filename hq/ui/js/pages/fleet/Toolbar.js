// Search, grouping and the commands for the selected ships.
import { send } from '../../api.js';
import { html } from '../../lib.js';
import { Button } from '../../parts/Button.js';
import { ConfirmButton } from '../../parts/ConfirmButton.js';

const GROUPS = [['operation', 'Operation'], ['state', 'State'], ['none', 'None']];

function Selected({ ships, picked, setPicked }) {
  const chosen = ships.filter((s) => picked.has(s.symbol));
  const idle = chosen.filter((s) => s.state === 'idle').map((s) => s.symbol);
  const held = chosen.filter((s) => s.state === 'held').map((s) => s.symbol);
  const run = (verb, list) => async () => {
    await send('POST', `/fleet/ships/${verb}`, { ships: list });
    setPicked(new Set());
  };
  const n = (list) => `${list.length} ship${list.length === 1 ? '' : 's'}`;
  return html`<div class="fleet-selected" role="group" aria-label="Selected ships">
    <span><b>${chosen.length}</b> selected</span>
    ${idle.length > 0 && html`<${ConfirmButton} small label=${`Hold ${n(idle)}`} onConfirm=${run('hold', idle)}
      done="Ships held" />`}
    ${held.length > 0 && html`<${ConfirmButton} small label=${`Release ${n(held)}`} onConfirm=${run('release', held)}
      done="Ships released" />`}
    <${Button} small href=${`#/operations?start=1&ships=${chosen.map((s) => s.symbol).join(',')}`}>
      Start an operation<//>
    <${Button} small kind="quiet" onClick=${() => setPicked(new Set())}>Clear<//>
  </div>`;
}

export function Toolbar({ search, setSearch, group, setGroup, ships, picked, setPicked }) {
  return html`<div class="fleet-toolbar" data-tour="fleet-find">
    <input type="search" class="fleet-search" aria-label="Search ships" placeholder="Search ship, place or job"
      value=${search} onInput=${(e) => setSearch(e.target.value)} />
    <div class="fleet-groups" role="group" aria-label="Group by"><span class="dim">Group by</span>
      ${GROUPS.map(([key, label]) => html`<button type="button" key=${key} aria-pressed=${group === key ? 'true' : 'false'}
        onClick=${() => setGroup(key)}>${label}</button>`)}
    </div>
    ${picked.size > 0 && html`<${Selected} ships=${ships} picked=${picked} setPicked=${setPicked} />`}
  </div>`;
}
