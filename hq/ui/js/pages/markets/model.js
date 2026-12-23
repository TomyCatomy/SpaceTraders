// From a system's markets to the board: one row per good with each market's price, the best places and the spread.
import { good as goodName, waypoint } from '../../format.js';

export const KINDS = { EXPORT: 'export', IMPORT: 'import', EXCHANGE: 'exchange' };

function cellsOf(view) {
  const cells = new Map();
  const { market } = view;
  for (const [key, kind] of [['exports', 'export'], ['imports', 'import'], ['exchange', 'exchange']]) {
    for (const g of market[key] || []) cells.set(g.symbol, { kind, market: view.symbol, pay: null, get: null });
  }
  for (const t of market.tradeGoods || []) {
    const kind = KINDS[t.type] || 'exchange';
    cells.set(t.symbol, {
      kind, market: view.symbol, pay: kind === 'import' ? null : t.purchasePrice,
      get: kind === 'export' ? null : t.sellPrice, at: view.prices_at,
    });
  }
  return cells;
}

function spreadOf(cells) {
  let best = null;
  for (const from of cells) {
    for (const to of cells) {
      if (from.pay == null || to.get == null || from.market === to.market) continue;
      const value = to.get - from.pay;
      if (!best || value > best.value) best = { value, from: from.market, to: to.market };
    }
  }
  return best;
}

/** {markets: views ordered by waypoint (fuel-only stops last), rows: [{symbol, name, cells, buy, sell, spread}]}. */
export function board(views) {
  const size = (v) => ['exports', 'imports', 'exchange'].reduce((n, k) => n + (v.market[k] || []).length, 0);
  const markets = [...views].sort((a, b) => (size(a) < 2) - (size(b) < 2)
    || waypoint(a.symbol).localeCompare(waypoint(b.symbol), 'en', { numeric: true }));
  const bySymbol = new Map();
  for (const view of markets) {
    for (const [symbol, cell] of cellsOf(view)) {
      if (!bySymbol.has(symbol)) bySymbol.set(symbol, new Map());
      bySymbol.get(symbol).set(view.symbol, cell);
    }
  }
  const rows = [...bySymbol].map(([symbol, cells]) => {
    const all = [...cells.values()];
    const pays = all.map((c) => c.pay).filter((v) => v != null);
    const gets = all.map((c) => c.get).filter((v) => v != null);
    const buy = pays.length ? Math.min(...pays) : null;
    const sell = gets.length ? Math.max(...gets) : null;
    const spread = spreadOf(all);
    const pays2 = spread?.value > 0 || Math.max(...pays) > buy; // emphasis only where there is something to choose
    const gets2 = spread?.value > 0 || Math.min(...gets) < sell;
    return {
      symbol, name: goodName(symbol), cells, buy, sell, spread,
      buyAt: all.find((c) => c.pay === buy && buy != null)?.market,
      sellAt: all.find((c) => c.get === sell && sell != null)?.market,
      heavyBuy: pays2 ? buy : null, heavySell: gets2 ? sell : null,
    };
  });
  return { markets, rows };
}

export function sortRows(rows, by) {
  const name = (a, b) => a.name.localeCompare(b.name);
  if (by === 'name') return [...rows].sort(name);
  return [...rows].sort((a, b) => (b.spread?.value ?? -Infinity) - (a.spread?.value ?? -Infinity) || name(a, b));
}
