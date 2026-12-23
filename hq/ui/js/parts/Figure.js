// A labelled figure that ticks when its value changes.
import { html, useEffect, useRef, useState } from '../lib.js';

export function Figure({ label, value, sub, big = false, href, title }) {
  const last = useRef(value);
  const [ticks, setTicks] = useState(0);
  useEffect(() => {
    if (last.current !== value && last.current !== undefined && last.current !== '—') setTicks((n) => n + 1);
    last.current = value;
  }, [value]);
  const Tag = href ? 'a' : 'div';
  return html`<${Tag} class="figure ${big ? 'big' : ''}" href=${href} title=${title}>
    <span class="figure-label">${label}</span>
    <span key=${ticks} class="figure-value ${ticks ? 'ticked' : ''}">${value}</span>
    ${sub && html`<span class="figure-sub">${sub}</span>`}
  <//>`;
}
