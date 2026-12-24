// The chart's corners: system tabs, zoom and scale, the key to signals and symbols.
import { html, useState } from '../../lib.js';
import { Glyph, SHIPS } from './glyphs.js';
import { TYPES } from './words.js';

export function Systems({ systems, system, onSelect }) {
  if (!system) return null;
  return html`<div class="chart-systems" role="group" aria-label="System">
    ${systems.map((s) => html`<button key=${s.symbol} type="button" aria-pressed=${s.symbol === system}
      onClick=${() => onSelect({ sys: s.symbol })}>
      <span class="sys-name">${s.symbol}</span><span class="sys-count">${s.count} ${s.count === 1 ? 'ship' : 'ships'}</span>
    </button>`)}
  </div>`;
}

export function Zoom({ zoom, fit, mode, onMode }) {
  return html`<div class="chart-zoom">
    <div role="group" aria-label="Scale">
      ${[['compressed', 'Compressed'], ['true', 'True scale']].map(([id, label]) => html`<button key=${id} type="button"
        aria-pressed=${mode === id} onClick=${() => onMode(id)}>${label}</button>`)}
    </div>
    <div role="group" aria-label="Zoom">
      <button type="button" aria-label="Zoom out" onClick=${() => zoom(1 / 1.5)}>−</button>
      <button type="button" aria-label="Zoom in" onClick=${() => zoom(1.5)}>+</button>
      <button type="button" onClick=${fit}>Fit</button>
    </div>
  </div>`;
}

const SIGNALS = [['working', 'Working'], ['incoming', 'Incoming'], ['held', 'Held'], ['alert', 'Failing'], ['idle', 'Idle']];

export function Key() {
  const [open, setOpen] = useState(false);
  return html`<div class="chart-key">
    ${open && html`<div class="key-panel" id="chart-key">
      <ul>${SIGNALS.map(([tone, label]) => html`<li key=${tone}><svg class="tone-${tone}" viewBox="-7 -7 14 14">
        <path class="chevron" d=${SHIPS[tone]} /></svg>${label}</li>`)}
        <li><svg viewBox="-7 -7 14 14" class="tone-working"><path class="track done" d="M-7 4 0 0" />
          <path class="track todo" d="M0 0 7 -4" /></svg>Flown, to fly</li>
        <li><svg viewBox="-7 -7 14 14"><path class="key-cool" d="M-7 4H7M0 4V-3" /></svg>Cooldown ends (horizon)</li></ul>
      <ul class="key-bodies">${Object.entries(TYPES).map(([type, label]) => html`<li key=${type}>
        <svg viewBox="-11 -11 22 22"><${Glyph} type=${type} /></svg>${label}</li>`)}
        <li><svg viewBox="-11 -11 22 22"><${Glyph} type="JUMP_GATE" building=${true} /></svg>Gate being built</li>
        <li><svg viewBox="-11 -11 22 22"><circle class="g-body" r="4" /><path class="market" d="M-3 7h6" /></svg>
          Has a market</li></ul>
      <p>Rings are distances from the star. Compressed scale widens the inner system.</p>
    </div>`}
    <button type="button" data-tour="key" aria-expanded=${open} aria-controls="chart-key" onClick=${() => setOpen(!open)}>
      Key</button>
  </div>`;
}
