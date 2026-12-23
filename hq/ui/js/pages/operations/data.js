// Operations and their money, as the list and the detail read them.
import { toMs } from '../../format.js';
import { useMemo } from '../../lib.js';
import { useResource } from '../../store.js';

export const changes = (e) => e.type.startsWith('dispatcher.') || e.type.startsWith('operation.');

/** operation id -> net credits, over the last `hours` (all time without). */
export function useNets(hours) {
  const ledger = useResource('/ledger', { group: 'operation_id', hours }, { every: 20000 });
  const nets = useMemo(() => ledger.data && new Map(ledger.data.rows.map((r) => [r.keys.operation_id, r.net])),
    [ledger.data]);
  return { nets, total: ledger.data?.total?.net, ledger };
}

export const useKinds = () => useResource('/operations/kinds', { include: 'internal' });

export const age = (op, now) => {
  const from = op.started_at;
  if (!from) return null;
  return (((op.finished_at ? toMs(op.finished_at) : now) - toMs(from)) / 1000);
};

/** 3900 -> "1 h 5 min", without seconds past a minute. */
export function span(seconds) {
  if (seconds === null || seconds === undefined) return '—';
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  const [d, h, m] = [Math.floor(s / 86400), Math.floor(s / 3600) % 24, Math.floor(s / 60) % 60];
  if (d) return h ? `${d} d ${h} h` : `${d} d`;
  return h ? (m ? `${h} h ${m} min` : `${h} h`) : `${m} min`;
}
