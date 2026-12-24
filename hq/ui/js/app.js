// The shell: masthead, the page the route names, toasts, the tour.
import { html, render, useEffect, useErrorBoundary } from './lib.js';
import { Masthead } from './masthead.js';
import Automation from './pages/automation.js';
import Bridge from './pages/bridge.js';
import Fleet from './pages/fleet.js';
import Health from './pages/health.js';
import Markets from './pages/markets.js';
import Money from './pages/money.js';
import Operations from './pages/operations.js';
import Prospects from './pages/prospects.js';
import { Button } from './parts/Button.js';
import { Empty } from './parts/Empty.js';
import { Toasts } from './parts/Toasts.js';
import { useRoute } from './router.js';
import { Tour } from './tour/Tour.js';

const PAGES = {
  bridge: Bridge, fleet: Fleet, operations: Operations, markets: Markets, prospects: Prospects, money: Money,
  automation: Automation, health: Health,
};

function Guarded({ route }) {
  const [error, reset] = useErrorBoundary((e) => console.error(e));
  if (error) {
    return html`<div class="page"><${Empty} title="This page failed to draw" text=${String(error.message || error)}>
      <${Button} onClick=${reset}>Draw it again<//><//></div>`;
  }
  const Page = PAGES[route.page];
  return html`<${Page} route=${route} />`;
}

function App() {
  const route = useRoute();
  useEffect(() => {
    const name = route.page.charAt(0).toUpperCase() + route.page.slice(1);
    document.title = `${route.id ? `${route.id} · ` : ''}${name} · HQ`;
  }, [route.page, route.id]);
  return html`
    <a class="skip" href="#main" onClick=${(e) => { e.preventDefault(); document.getElementById('main').focus(); }}>
      Skip to the page</a>
    <${Tour} />
    <${Masthead} page=${route.page} />
    <main id="main" tabindex="-1"><${Guarded} key=${route.page} route=${route} /></main>
    <${Toasts} />`;
}

render(html`<${App} />`, document.getElementById('app'));
