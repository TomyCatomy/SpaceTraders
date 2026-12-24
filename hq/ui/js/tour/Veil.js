// Dims all but the marked target and takes every click and tap, the target's too.
import { html } from '../lib.js';

const box = (left, top, width, height) => `left:${left}px;top:${top}px;width:${width}px;height:${height}px`;

/** `hole`: [left, top, right, bottom]; without one the page is dimmed only while the target is looked for. */
export function Veil({ hole, seeking }) {
  const hold = (e) => e.preventDefault(); // keeps the focus in the panel
  if (!hole) return html`<div class="tour-veil ${seeking ? 'tour-dim' : ''}" onPointerDown=${hold}></div>`;
  const [left, top, right, bottom] = hole;
  const [width, height] = [right - left, bottom - top];
  return html`<div class="tour-veil" onPointerDown=${hold}>
    <i class="tour-dim" style=${`left:0;top:0;right:0;height:${top}px`}></i>
    <i class="tour-dim" style=${`left:0;top:${bottom}px;right:0;bottom:0`}></i>
    <i class="tour-dim" style=${box(0, top, left, height)}></i>
    <i class="tour-dim" style=${`left:${right}px;top:${top}px;right:0;height:${height}px`}></i>
    <i class="tour-mark" style=${box(left, top, width, height)}></i>
  </div>`;
}
