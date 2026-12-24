// How hard we are pressing the API: the latest minute against the limit, in words, and the minutes behind it.
import { credits, time, until } from '../../format.js';
import { useNow } from '../../clock.js';
import { html, useState } from '../../lib.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { useResource } from '../../store.js';
import { Switch } from '../money/Switch.js';
import { Chart } from './Chart.js';

const many = (n, word) => `${credits(n)} ${word}${n === 1 ? '' : 's'}`;

function Words({ summary, scheduler, window }) {
  const now = useNow();
  const paused = scheduler?.paused_until && Date.parse(scheduler.paused_until) > now;
  const waits = summary.wait_p95_at_most;
  return html`<div class="health-words">
    <p class="health-lead">${Math.round(summary.limit_share_avg * 100)}% of the limit on average over the last ${window}.</p>
    <p>${summary.peak_minute ? `The busiest minute, ${time(summary.peak_minute)}, sent ${summary.per_minute_peak}. ` : ''}
      ${summary.rate_limited ? `${many(summary.rate_limited, 'request')} refused as too fast (and sent again).`
        : 'None refused as too fast.'} ${summary.errors ? `${many(summary.errors, 'other error')}.` : ''}</p>
    <p>${waits != null ? `19 in 20 requests waited ${waits} s or less for their turn`
      : 'More than 1 in 20 requests waited over a minute for their turn'}; the longest ${summary.wait_max.toFixed(1)} s.</p>
    ${scheduler && html`<p>${paused ? `Paused by the server, resumes ${until(scheduler.paused_until, now)}. ` : ''}
      ${scheduler.queued ? `${many(scheduler.queued, 'request')} waiting now, the oldest for
        ${scheduler.oldest_wait_seconds.toFixed(1)} s.` : 'Nothing is waiting now.'}</p>`}
  </div>`;
}

export function Load({ minutes, setMinutes }) {
  const series = useResource('/requests', { minutes }, { every: 10000 });
  const summary = useResource('/requests/summary', { minutes }, { every: 10000 });
  const scheduler = useResource('/health', null, { every: 5000 }).data?.scheduler;
  const points = series.data?.minutes || [];
  const latest = points.at(-2) || points.at(-1); // the last whole minute
  const limit = summary.data?.limit_per_minute ?? 120;
  const window = minutes === 60 ? 'hour' : '2 hours';
  const error = series.error || summary.error;
  return html`<section class="health-load" data-tour="load" aria-label="API load">
    <${ErrorNote} error=${error} onRetry=${() => { series.reload(); summary.reload(); }} />
    ${(series.loading || summary.loading) && html`<p class="muted">Reading request counts.</p>`}
    ${latest && summary.data && html`<div class="health-head">
      <div><p class="figure-label">Requests in the last full minute</p>
        <p class="health-hero"><b>${latest.requests}</b> <span>of ${limit}</span></p></div>
      <${Words} summary=${summary.data} scheduler=${scheduler} window=${window} />
      <${Switch} label="Period" value=${minutes} onChange=${setMinutes}
        options=${[{ value: 60, label: '1 hour' }, { value: 120, label: '2 hours' }]} />
    </div>`}
    ${points.length > 0 && (series.data.total.requests ? html`<${Chart} minutes=${points} limit=${limit} />
      <p class="hint">Short bursts may pass the limit: the server allows 30 extra requests a minute.</p>`
      : html`<p class="chart-empty">No requests in this period.</p>`)}
  </section>`;
}
