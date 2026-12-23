// Add ships to a live role: free ships that fit, and for a site role the site.
import { send } from '../../../api.js';
import { waypoint, words } from '../../../format.js';
import { html, useState } from '../../../lib.js';
import { Button } from '../../../parts/Button.js';
import { ErrorNote } from '../../../parts/ErrorNote.js';
import { SelectField } from '../../../parts/Fields.js';
import { toast } from '../../../parts/Toasts.js';
import { useResource } from '../../../store.js';
import { needsText } from '../eligible.js';
import { ShipPicker } from '../ShipPicker.js';
import { friendly } from '../words.js';

const SITED = ['extractor', 'store', 'surveyor'];

function Form({ op, role, spec, close }) {
  const fleet = useResource('/fleet/ships', null, { every: 10000 });
  const sited = op.kind === 'extraction' && SITED.includes(role);
  const sites = useResource(sited ? `/operations/${op.id}/sites` : null);
  const [chosen, setChosen] = useState([]);
  const [site, setSite] = useState(null);
  const [error, setError] = useState(null);
  const at = site || (sites.data?.length === 1 ? sites.data[0].waypoint : null);
  const add = async () => {
    setError(null);
    try {
      await send('POST', `/operations/${op.id}/ships`, { role, ships: chosen, ...(at ? { site: at } : {}) });
      toast('Ships added');
      close();
    } catch (e) {
      setError(e);
    }
  };
  const need = needsText(spec.prerequisites);
  return html`<div class="ops-add">
    ${need && html`<p class="dim">Needs ${need}.</p>`}
    ${sited && sites.data && html`<${SelectField} label="Site" value=${at} onInput=${setSite} empty="Choose a site"
      options=${sites.data.map((s) => ({ value: s.waypoint, label: waypoint(s.waypoint) }))} />`}
    ${fleet.data && html`<${ShipPicker} label=${`Ships to add as ${role}`} ships=${fleet.data} spec=${spec}
      chosen=${chosen} onChange=${setChosen} taken=${op.ships.map((s) => s.ship)} />`}
    <${ErrorNote} error=${fleet.error} onRetry=${fleet.reload} />
    <${ErrorNote} error=${friendly(error)} onDone=${close} />
    <div class="row">
      <${Button} kind="primary" disabled=${!chosen.length || (sited && !at)} onClick=${add}>
        ${role === 'ship' ? `Add ${chosen.length || ''} ships`
          : `Add ${chosen.length || ''} as ${words(role).toLowerCase()}`}<//>
      <${Button} onClick=${close}>Cancel<//>
    </div>
  </div>`;
}

export function AddShips(props) {
  const [open, setOpen] = useState(false);
  if (open) return html`<${Form} ...${props} close=${() => setOpen(false)} />`;
  return html`<${Button} small onClick=${() => setOpen(true)}>
    ${props.role === 'ship' ? 'Add ships' : `Add ${words(props.role).toLowerCase()} ships`}<//>`;
}
