// Fills the board with prices.
import { html } from '../../lib.js';
import { ago, credits, signed, waypoint as short } from '../../format.js';
import { isStale, place } from './data.js';
import { Glyph, SIDE } from './glyph.js';
import { Matrix } from './matrix.js';

function cellOf(cell, row, now) {
  if (!cell) return { body: null };
  const { kind, pay, get } = cell;
  const num = (v, best) => html`<span class=${v === best ? 'best' : ''}>${credits(v)}</span>`;
  const priced = pay != null || get != null;
  const title = `${row.name} at ${short(cell.market)}: ${SIDE[kind].toLowerCase()}${pay != null
    ? `, you pay ${credits(pay)}` : ''}${get != null ? `, you get ${credits(get)}` : ''}${priced
    ? `, read ${ago(cell.at, now)}` : ', price not read yet'}`;
  const body = html`<span class="markets-cell"><${Glyph} kind=${kind} />
    ${!priced ? html`<span class="dim">?</span>` : html`<span>
      ${pay != null && num(pay, row.heavyBuy)}${pay != null && get != null && html`<i>/</i>`}${
        get != null && num(get, row.heavySell)}</span>`}</span>`;
  return { body, title, class: priced && isStale(cell.at, now) ? 'stale' : '' };
}

function age(view, now) {
  if (!view.prices_at) return 'no prices';
  const text = ago(view.prices_at, now).replace(' ago', '');
  return isStale(view.prices_at, now) ? `old: ${text}` : text;
}

export function PriceMatrix({ rows, markets, system, link, good, waypoint, now }) {
  const columns = markets.map((m) => ({
    key: m.symbol,
    class: `${m.symbol === waypoint ? 'on' : ''} ${isStale(m.prices_at, now) ? 'stale' : ''}`,
    head: html`<a href=${link(m.symbol)} title=${`${m.symbol}: prices ${age(m, now)}`}>${short(m.symbol)}</a>
      <small>${age(m, now)}</small>`,
  }));
  const old = (row, market) => isStale(row.cells.get(market)?.at, now);
  const route = (row, spread) => html`<b class=${old(row, spread.from) || old(row, spread.to) ? 'stale' : ''}>${
    signed(spread.value)}</b><span class="markets-route">
    <a href=${link(spread.from)}>${place(spread.from, system)}</a> → <a href=${link(spread.to)}>${
      place(spread.to, system)}</a>${(old(row, spread.from) || old(row, spread.to))
      && html` <span class="dim">old</span>`}</span>`;
  const lines = rows.map((r) => ({
    key: r.symbol,
    class: r.symbol === good ? 'on' : '',
    head: html`<a href=${link(null, { good: r.symbol })}>${r.name}</a>`,
    open: () => { location.hash = link(null, { good: r.symbol }); },
    cells: markets.map((m) => cellOf(r.cells.get(m.symbol), r, now)),
    last: r.spread && r.spread.value > 0 ? route(r, r.spread) : html`<span class="dim">none</span>`,
  }));
  return html`<${Matrix} label=${`Prices in ${system}`} corner="Good" columns=${columns} rows=${lines}
    last="Best spread a unit" variant=${markets.length <= 6 ? 'roomy' : ''} />`;
}
