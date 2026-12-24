// The rules in the order they are tried, and moving them.
import { send } from '../../api.js';
import { html } from '../../lib.js';
import { Button } from '../../parts/Button.js';
import { Empty } from '../../parts/Empty.js';
import { toast } from '../../parts/Toasts.js';
import { href } from '../../router.js';
import { Rule } from './Rule.js';

export function Rules({ rules, selected, titles, operations }) {
  const move = async (index, by) => {
    const ids = rules.map((r) => r.id);
    [ids[index], ids[index + by]] = [ids[index + by], ids[index]];
    try {
      await send('POST', '/automation/rules/order', { ids });
      toast('Rules reordered');
    } catch (e) { toast(e.message, 'alert'); }
  };
  const add = html`<${Button} kind="primary" href=${href('automation', 'new')}>Add a rule<//>`;
  return html`<section class="section automation-rules" data-tour="rules">
    <div class="automation-bar"><div><h2>Rules</h2>
      <p class="muted">Tried from the top for each idle ship. The first rule that can act on it wins; a rule that
        cannot (no room, a limit reached) passes the ship on.</p></div>${rules.length > 0 && add}</div>
    ${!rules.length ? html`<${Empty} title="No rules yet" text="Without a rule idle ships stay idle.">${add}<//>`
      : html`<ol data-tour="rule-list">${rules.map((r, i) => html`<${Rule} key=${r.id} rule=${r} index=${i} last=${i === rules.length - 1}
          selected=${r.id === selected} onMove=${move} titles=${titles} operations=${operations} />`)}</ol>`}
  </section>`;
}
