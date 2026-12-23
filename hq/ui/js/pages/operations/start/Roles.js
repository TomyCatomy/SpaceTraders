// Ships per role: how many it takes, what a ship needs, and the site for an extraction.
import { compact, waypoint, words } from '../../../format.js';
import { html } from '../../../lib.js';
import { SelectField } from '../../../parts/Fields.js';
import { useResource } from '../../../store.js';
import { needsText } from '../eligible.js';
import { ShipPicker } from '../ShipPicker.js';

const count = (r) => (r.max === r.min ? `exactly ${r.min}` : r.min ? `at least ${r.min}` : 'optional');

function Site({ fleet, form, set }) {
  const system = fleet?.[0]?.location.system;
  const found = useResource(system ? `/systems/${system}/extraction-sites` : null, { mode: form.mode });
  const options = (found.data || []).map((s) => ({ value: s.waypoint,
    label: `${waypoint(s.waypoint)}, ${words(s.type).toLowerCase()}${s.credits_per_hour
      ? `, about ${compact(s.credits_per_hour)}/h per drone` : ''}` }));
  if (form.site && !options.some((o) => o.value === form.site)) options.push({ value: form.site, label: form.site });
  return html`<section class="section"><h2>Site</h2><div class="ops-site-pick">
    <${SelectField} label="Work" value=${form.mode} onInput=${(mode) => set({ mode, site: null })}
      options=${[{ value: 'MINE', label: 'Mine an asteroid' }, { value: 'SIPHON', label: 'Siphon a gas giant' }]} />
    <${SelectField} label="Where" value=${form.site} onInput=${(site) => set({ site })} empty="Choose a site"
      options=${options} />
    <${SelectField} label="Selling" value=${form.sale} onInput=${(sale) => set({ sale })}
      options=${[{ value: 'transport', label: 'Transports haul and sell' }, { value: 'here', label: 'Sell on the spot' },
        { value: 'auto', label: 'Whichever pays more' }]} />
  </div></section>`;
}

export function Roles({ kind, form, set, fleet }) {
  const taken = Object.values(form.ships).flat();
  return html`
    ${kind.kind === 'extraction' && html`<${Site} fleet=${fleet} form=${form} set=${set} />`}
    ${Object.entries(kind.roles).map(([role, spec]) => {
      const chosen = form.ships[role] || [];
      const need = needsText(spec.prerequisites);
      return html`<section class="section" key=${role}>
        <h2>${words(role)} <span class="dim">${count(spec)}${chosen.length ? `, ${chosen.length} chosen` : ''}</span></h2>
        ${need && html`<p class="dim">Needs ${need}.</p>`}
        ${fleet ? html`<${ShipPicker} label=${`${role} ships`} ships=${fleet} spec=${spec} chosen=${chosen} busy
          max=${spec.max} taken=${taken.filter((s) => !chosen.includes(s))}
          onChange=${(next) => set({ ships: { ...form.ships, [role]: next } })} />`
          : html`<p class="dim">Reading the fleet…</p>`}
      </section>`;
    })}`;
}
