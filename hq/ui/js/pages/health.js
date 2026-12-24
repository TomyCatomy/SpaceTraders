// The Health page (docs/design/ui.md): API load against the limit, what is stuck, and the event log.
import { html, useState } from '../lib.js';
import { PageHead } from '../parts/Page.js';
import { Load } from './health/Load.js';
import { Log } from './health/Log.js';
import { Stalled } from './health/Stalled.js';
import { Usage } from './health/Usage.js';

export default function Health({ route }) {
  const [minutes, setMinutes] = useState(60);
  return html`<div class="page health" data-page=${route.page} data-tour="health-page">
    <${PageHead} title="Health" />
    <${Load} minutes=${minutes} setMinutes=${setMinutes} />
    <${Stalled} />
    <${Usage} minutes=${minutes} />
    <${Log} />
  </div>`;
}
