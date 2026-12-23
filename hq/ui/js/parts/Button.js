// The button: plain, primary (inverted, one per view) or quiet; with href it is a link.
import { html } from '../lib.js';

export function Button({ kind = 'plain', small, busy, disabled, href, onClick, type = 'button', children, ...rest }) {
  const cls = `button button-${kind} ${small ? 'button-small' : ''}`;
  if (href && !disabled) return html`<a class=${cls} href=${href} ...${rest}>${children}</a>`;
  return html`<button class=${cls} type=${type} disabled=${disabled || busy} aria-busy=${busy ? 'true' : null}
    onClick=${onClick} ...${rest}>${children}</button>`;
}
