// The Operations page: every running business, one operation in full, or starting a new one.
import { html } from '../lib.js';
import { Detail } from './operations/Detail.js';
import { List } from './operations/List.js';
import { Start } from './operations/start/Start.js';

export default function Operations({ route }) {
  if (route.query.start) return html`<${Start} key=${route.query.kind || ''} query=${route.query} />`;
  if (route.id) return html`<${Detail} key=${route.id} id=${route.id} />`;
  return html`<${List} route=${route} />`;
}
