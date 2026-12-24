// The masthead's Tour button, and the line from it to the tour.
import { html } from '../lib.js';

let listener = () => {};

export function onOpen(fn) {
  listener = fn;
}

export const focusOpener = () => document.querySelector('.tour-open')?.focus({ preventScroll: true });

export function TourButton() {
  return html`<button type="button" class="tour-open" onClick=${() => listener()}>Tour</button>`;
}
