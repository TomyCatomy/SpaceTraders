// The ranked list: credits an hour, a bar against the best, then what it is.
import { html, useState } from '../../lib.js';
import { compact } from '../../format.js';
import { Empty } from '../../parts/Empty.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { Button } from '../../parts/Button.js';
import { namer } from './words.js';

const HEADS = {
  trade: ['A round', 'Profit a round', 'Prices read'],
  extraction: ['Yield', 'Drone', 'Prices read'],
  all: ['A round, or yield', 'Profit, or payback', 'Prices read'],
};

function Item({ item, name, best, link, selected, top }) {
  const share = best > 0 ? Math.max(0, item.rate / best) : 0;
  return html`<li class="prospects-item ${top ? 'top' : ''} ${selected ? 'selected' : ''}">
    <a class="prospects-open" href=${link(item.key)} aria-current=${selected ? 'true' : null}>
      <span class="prospects-rate"><b>${item.rate < 0 ? '−' : ''}${compact(Math.abs(item.rate))}</b>
        ${top && html`<small>credits ${item.unit}</small>`}</span>
      <span class="prospects-what">
        <span class="prospects-title">${item.title(name)}${item.notes.map((n) => html`<small key=${n}>${n}</small>`)}</span>
        <span class="prospects-bar" aria-hidden="true"><i style=${`width:${share * 100}%`}></i></span>
      </span>
      <span class="prospects-cells">${item.cells.map((c, i) => html`<span key=${i}>${c}</span>`)}</span>
    </a>
  </li>`;
}

export function Ranked({ data, tab, ship, link, selected }) {
  const [count, setCount] = useState(20);
  const { items, loading, errors, unsurveyed, unflyable } = data;
  const best = items[0]?.rate;
  const shown = items.slice(0, count);
  const name = namer(shown.flatMap((i) => i.markets));
  const heads = HEADS[tab] || HEADS.all;
  if (loading && !items.length) return html`<p class="muted">Working out what would pay…</p>`;
  return html`
    ${errors.map((e) => html`<${ErrorNote} key=${e.message} error=${e} onRetry=${data.reload} />`)}
    ${!items.length && !errors.length && html`<${Empty} title="Nothing to rank yet" text=${tab === 'extraction'
      ? 'Sites are ranked once their markets are read and asteroids surveyed.'
      : 'Routes are ranked from prices our ships have read. Scout a system to fill the list.'} />`}
    ${items.length > 0 && html`<div class="prospects-cols" aria-hidden="true">
        <span>Credits an hour</span><span></span>
        <span class="prospects-cells">${heads.map((h) => html`<span key=${h}>${h}</span>`)}</span>
      </div>
      <ol class="prospects-list" data-tour="prospects-list">
        ${shown.map((item, i) => html`<${Item} key=${item.key} item=${item} name=${name} best=${best} top=${i === 0}
          link=${link} selected=${selected === item.key} />`)}
      </ol>`}
    <div class="prospects-foot">
      ${items.length > count && html`<${Button} onClick=${() => setCount(count + 30)}>
        Show more (${items.length - count} left)<//>`}
      ${unsurveyed > 0 && html`<p class="dim">${unsurveyed} asteroids are not surveyed, so their value is unknown.</p>`}
      ${unflyable > 0 && html`<p class="dim">${unflyable} routes to systems with no open gate are left out.</p>`}
      ${ship && tab === 'all' && html`<p class="dim">${ship} changes the trade figures only; extraction is per drone.</p>`}
    </div>`;
}
