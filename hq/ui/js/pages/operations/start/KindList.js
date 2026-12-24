// The kinds that can be started: what each does, and what it still needs.
import { html } from '../../../lib.js';
import { FixButtons } from '../../../parts/FixButtons.js';
import { Mark } from '../../../parts/State.js';
import { href } from '../../../router.js';

const fixesOf = (need) => (need.fix && !JSON.stringify(need.fix.body || {}).includes('<')
  ? [need.fix] : []);

/** The description's first sentence: the rest is written for API users. */
const blurb = (text) => text.split(/(?<=\.)\s+(?=[A-Z])/)[0].replace(/`/g, '');

export function KindList({ kinds, selected, query }) {
  return html`<ul class="ops-kinds" data-tour="kinds">${kinds.map((k) => {
    const unmet = k.needs.filter((n) => !n.ok);
    const on = k.kind === selected;
    const link = href('operations', null, { ...query, start: 1, kind: k.kind, params: on ? query.params : null });
    return html`<li key=${k.kind} class=${on ? 'on' : ''}>
      <a href=${link} aria-current=${on ? 'true' : null}><b>${k.title}</b>
        <span>${blurb(k.description)}</span></a>
      ${unmet.map((n) => html`<p class="ops-need" key=${n.what}><${Mark} state="held" />
        <span>Needs ${n.what}${n.fix ? `: ${n.fix.label}` : ''}</span><${FixButtons} fix=${fixesOf(n)} /></p>`)}
    </li>`;
  })}
  ${selected && html`<li class="ops-other"><a href=${href('operations', null, { ...query, start: 1, kind: null,
    params: null })}>Choose another kind</a></li>`}</ul>`;
}
