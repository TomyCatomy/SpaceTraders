// The star chart of one system: plate, waypoints, ships, with its controls and the readout of a selection.
import { html, useEffect, useMemo, useRef, useState } from '../../lib.js';
import { useNow } from '../../clock.js';
import { ErrorNote } from '../../parts/ErrorNote.js';
import { Bodies } from './Bodies.js';
import { berthKey, berthsOf } from './berths.js';
import { Key, Systems, Zoom } from './Controls.js';
import { useSystem } from './data.js';
import { Labels, occupied } from './Labels.js';
import { layout } from './layout.js';
import { courses } from './legs.js';
import { Plate, ringLabels } from './Plate.js';
import { projection } from './projection.js';
import { Readout } from './Readout.js';
import { ShipLayer } from './ShipLayer.js';
import { Tracks } from './Tracks.js';
import { useView } from './useView.js';

function useSize(ref) {
  const [size, setSize] = useState({ width: 0, height: 0 });
  useEffect(() => {
    const seen = new ResizeObserver(([e]) => setSize({ width: e.contentRect.width, height: e.contentRect.height }));
    seen.observe(ref.current);
    return () => seen.disconnect();
  }, []);
  return size;
}

export function Chart({ data, system, sel, hover, onHover, onSelect }) {
  const box = useRef(null);
  const size = useSize(box);
  const [mode, setMode] = useState('compressed');
  const { waypoints, markets, gate } = useSystem(system);
  const picked = (e) => {
    const hit = e.target.closest('[data-pick]');
    onSelect(hit ? { [hit.dataset.pick]: hit.dataset.id } : null);
  };
  const { view, zoom, fit, handlers } = useView(box, picked, system);
  const list = waypoints.data || [];
  const rmax = useMemo(() => Math.max(1, ...list.map((w) => Math.hypot(w.x, w.y))), [waypoints.data]);
  const proj = useMemo(() => projection(size, view, rmax, mode), [size, view, rmax, mode]);
  const places = useMemo(() => layout(list, proj), [waypoints.data, proj]);
  const ships = useMemo(() => data.ships.filter((s) => s.system === system), [data.ships, system]);
  const now = useNow(1000);
  const berths = berthsOf(ships, places, now, view.k);
  const key = berthKey(berths);
  const building = gate.data?.under_construction;
  const lit = useMemo(() => new Set(hover?.ships || (hover?.ship ? [hover.ship] : [])), [hover]);
  const legs = useMemo(() => courses(ships, proj, places), [ships, places]);
  const boxes = useMemo(() => occupied(places, proj, berths), [places, key]);
  const rings = useMemo(() => ringLabels(proj, boxes), [boxes]);
  const bodies = useMemo(() => html`<${Bodies} places=${places} proj=${proj} building=${building} sel=${sel}
    onSelect=${onSelect} onHover=${onHover} />`, [places, building, sel.at]);
  const taken = useMemo(() => [...boxes, ...rings.map((l) => [l.x - 11, l.y - 6, l.x + 11, l.y + 6])], [rings]);
  const ready = size.width > 0 && list.length > 0;

  return html`<section class="bridge-chart" data-tour="chart" aria-label=${`Star chart of ${system || 'the system'}`}
    onKeyDown=${(e) => e.key === 'Escape' && onSelect(null)}>
    <div class="chart-stage">
    <div class="chart-surface ${view.k > 1.05 ? 'zoomed' : ''}" ref=${box} tabindex="0" ...${handlers}
      aria-label="Chart. Plus and minus zoom, arrow keys move, 0 fits.">
      ${ready && html`<svg class="starchart" data-tour="starchart" width=${size.width} height=${size.height}>
        <${Plate} proj=${proj} labels=${rings} />
        <${Tracks} ships=${ships} legs=${legs} sel=${sel} lit=${lit} />${bodies}
        <${Labels} places=${places} proj=${proj} sel=${sel} hover=${hover} taken=${taken} ships=${ships} legs=${legs}
          berthKey=${key} />
        <${ShipLayer} ships=${ships} legs=${legs} proj=${proj} berths=${berths} sel=${sel} lit=${lit} onSelect=${onSelect}
          onHover=${onHover} />
      </svg>`}
      ${!ready && html`<div class="chart-note">
        ${data.fleet.error && !data.fleet.data ? html`<${ErrorNote} error=${data.fleet.error} onRetry=${data.fleet.reload} />`
    : waypoints.error ? html`<${ErrorNote} error=${waypoints.error} onRetry=${waypoints.reload} />`
      : data.fleet.data && !system ? 'No ships yet. The chart draws the system your ships are in.'
        : waypoints.data && !list.length ? `The chart of ${system} has not been read yet. It appears once a ship or probe has read it.`
          : 'Reading the chart…'}</div>`}
    </div>
    <${Systems} systems=${data.systems} system=${system} onSelect=${onSelect} />
    ${ready && html`<${Zoom} zoom=${zoom} fit=${fit} mode=${mode} onMode=${setMode} />`}
    ${ready && html`<${Key} />`}
    </div>
    <${Readout} sel=${sel} data=${data} waypoints=${list} markets=${markets} building=${building} ships=${ships}
      onSelect=${onSelect} />
  </section>`;
}
