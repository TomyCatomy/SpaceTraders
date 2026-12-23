// An API error: its text, its fixes and a retry; "not read yet" for data HQ has not fetched.
import { html } from '../lib.js';
import { Button } from './Button.js';
import { FixButtons } from './FixButtons.js';
import { Mark } from './State.js';

export function ErrorNote({ error, onRetry, onDone }) {
  if (!error) return null;
  const unread = error.status === 503 || error.code === 'not_cached';
  return html`<div class="error-note ${unread ? 'unread' : ''}" role=${unread ? 'status' : 'alert'}>
    <p><${Mark} state=${unread ? 'idle' : 'alert'} />
      <span>${unread ? `Not read yet: ${error.message}` : error.message}</span></p>
    <div class="error-actions">
      <${FixButtons} fix=${error.fix} onDone=${onDone ?? onRetry} />
      ${onRetry && html`<${Button} small onClick=${onRetry}>Try again<//>`}
    </div>
  </div>`;
}
