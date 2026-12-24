// The masthead: callsign, page tabs, credits, net per hour, attention and the connection.
import { compact, credits, rate } from './format.js';
import { html, useEffect, useRef } from './lib.js';
import { useConnection } from './live.js';
import { Figure } from './parts/Figure.js';
import { Mark } from './parts/State.js';
import { PAGES, href } from './router.js';
import { useResource } from './store.js';
import { TourButton } from './tour/opener.js';

const CHANGES = ['actor.started', 'actor.finished', 'actor.updated', 'actor.paused', 'actor.resumed', 'dispatcher.*'];
const CONNECTION = { live: ['working', 'Live'], reconnecting: ['held', 'Reconnecting'], offline: ['alert', 'Offline'] };

function Tabs({ page }) {
  const nav = useRef(null);
  useEffect(() => {
    const current = nav.current.querySelector('[aria-current]');
    if (current) nav.current.scrollLeft = current.offsetLeft - (nav.current.clientWidth - current.offsetWidth) / 2;
  }, [page]);
  return html`<nav class="tabs" aria-label="Pages" ref=${nav}>
    ${PAGES.map((p) => html`<a key=${p} href=${href(p)} aria-current=${p === page ? 'page' : null}>
      ${p.charAt(0).toUpperCase() + p.slice(1)}</a>`)}
    <${TourButton} />
  </nav>`;
}

const amount = (long, short) => html`<span class="long">${long}</span><span class="short">${short}</span>`;

export function Masthead({ page }) {
  const agent = useResource('/agent', null, { every: 15000, on: 'actor.finished' }).data?.agent;
  const overview = useResource('/overview', null, { every: 15000, on: CHANGES }).data;
  const [tone, word] = CONNECTION[useConnection()];
  const cash = agent?.credits ?? overview?.credits;
  const net = overview?.net_per_hour?.last_hour;
  const attention = overview?.attention.length;
  return html`<header class="masthead">
    <a class="callsign" href=${href('bridge')}>
      <span class="callsign-name">${agent?.symbol ?? 'HQ'}</span>
      <span class="callsign-hq">${agent?.headquarters ?? 'Agent not read yet'}</span>
    </a>
    <${Tabs} page=${page} />
    <div class="readouts">
      <${Figure} label="Credits" value=${cash == null ? '—' : amount(credits(cash), compact(cash))} />
      <${Figure} label="Net per hour" value=${net == null ? '—' : amount(rate(net), rate(net, true))} />
      <${Figure} label="Attention" href=${href('bridge')} title="Open the Bridge"
        value=${attention == null ? '—' : html`<span class="attention">
          <${Mark} state=${attention ? 'alert' : 'idle'} />${attention}</span>`} />
      <div class="connection" role="status"><${Mark} state=${tone} /><span>${word}</span></div>
    </div>
  </header>`;
}
