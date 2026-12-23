// A thin inline gauge with its numbers: fuel and cargo.
import { credits } from '../../format.js';
import { html } from '../../lib.js';

export function Meter({ label, now, max }) {
  if (!max) return html`<span class="dim">none</span>`;
  return html`<span class="fleet-meter" title=${`${label} ${now} of ${max}`}>
    <span class="fleet-meter-track" aria-hidden="true"><i style=${`width:${Math.min(100, (100 * now) / max)}%`}></i></span>
    <span>${credits(now)}<span class="dim"> / ${credits(max)}</span></span>
  </span>`;
}
