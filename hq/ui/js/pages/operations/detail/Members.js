// The ships by role, each with site, state and place; removing and adding where the role is live.
import { send } from '../../../api.js';
import { waypoint, words } from '../../../format.js';
import { html, useState } from '../../../lib.js';
import { ConfirmButton } from '../../../parts/ConfirmButton.js';
import { ErrorNote } from '../../../parts/ErrorNote.js';
import { CheckField } from '../../../parts/Fields.js';
import { State } from '../../../parts/State.js';
import { href } from '../../../router.js';
import { useResource } from '../../../store.js';
import { changes } from '../data.js';
import { byShip, shortShip } from '../words.js';
import { AddShips } from './AddShips.js';
import { friendly } from '../words.js';

function Member({ m, op, live, release, onError }) {
  const remove = async () => {
    onError(null);
    try {
      await send('POST', `/operations/${op.id}/ships/remove`, { ships: [m.ship], release });
    } catch (error) {
      onError(error);
      throw error;
    }
  };
  const loan = m.lent_from ? 'borrowed' : m.lent_to ? 'lent out' : null;
  return html`<li class="ops-member">
    <a href=${href('fleet', m.ship)} title=${m.ship}>${shortShip(m.ship)}</a>
    ${m.state ? html`<${State} state=${m.state} />` : html`<span></span>`}
    <span class="ops-member-place">${m.location ? waypoint(m.location.waypoint) : ''}
      ${m.site && m.site !== m.location?.waypoint && html`<span class="dim"> works ${waypoint(m.site)}</span>`}
      ${loan && html`<span class="dim">, ${loan}</span>`}</span>
    ${live && !m.lent_to && html`<${ConfirmButton} small kind="quiet" label="Remove"
      confirm=${`Remove ${shortShip(m.ship)}`} onConfirm=${remove} done="Ship removed" />`}
  </li>`;
}

export function Members({ op, kind, over }) {
  const list = useResource(over ? null : `/operations/${op.id}/ships`, null, { every: 10000, on: changes });
  const [release, setRelease] = useState(false);
  const [error, setError] = useState(null);
  const members = over ? op.ships : list.data;
  const roles = [...new Set([...Object.keys(kind?.roles || {}), ...(members || []).map((m) => m.role)])];
  const anyLive = !over && Object.values(kind?.roles || {}).some((r) => r.live);
  return html`<section class="section">
    <h2>Ships</h2>
    <${ErrorNote} error=${list.error} onRetry=${list.reload} />
    <${ErrorNote} error=${friendly(error)} onDone=${() => setError(null)} />
    ${members && roles.map((role) => {
      const spec = kind?.roles?.[role];
      const own = members.filter((m) => m.role === role).sort((a, b) => byShip(a.ship, b.ship));
      const live = !over && spec?.live;
      return html`<div class="ops-role" key=${role}>
        ${!(role === 'ship' && roles.length === 1) && html`<h3>${words(role)} <span class="dim">${own.length}</span>
          ${!over && spec && !spec.live && html`<span class="dim">fixed while it runs</span>`}</h3>`}
        ${own.length ? html`<ul class="ops-members">${own.map((m) => html`<${Member} key=${m.ship} m=${m} op=${op}
          live=${live} release=${release} onError=${setError} />`)}</ul>` : html`<p class="dim">No ship in this role.</p>`}
        ${live && html`<${AddShips} op=${op} role=${role} spec=${spec} />`}
      </div>`;
    })}
    ${anyLive && html`<${CheckField} label="Release removed ships to automation (otherwise they are held)"
      checked=${release} onInput=${setRelease} />`}
  </section>`;
}
