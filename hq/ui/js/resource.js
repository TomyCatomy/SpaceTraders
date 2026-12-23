// One URL's data for store.js: its users, its polling timer and its reloads.
const DEBOUNCE = 400;

function wants(on, event) {
  if (!on) return false;
  if (typeof on === 'function') return on(event);
  return [on].flat().some((t) => (t.endsWith('*') ? event.type.startsWith(t.slice(0, -1)) : event.type === t));
}

export class Resource {
  constructor(read) {
    Object.assign(this, { read, data: null, error: null, at: 0, busy: null, again: false, users: new Set() });
    this.reload = () => this.load();
  }

  view() {
    const { data, error, reload } = this;
    const unread = !!error && (error.status === 503 || (error.status === 404 && error.code === 'not_cached'));
    return { data, error, unread, loading: !data && !error, reload };
  }

  load() {
    if (this.busy) {
      this.again = true; // something changed while reading: read once more
      return this.busy;
    }
    this.busy = this.read()
      .then((data) => { this.data = data; this.error = null; })
      .catch((error) => { this.error = error; if (error.status === 404) this.data = null; })
      .finally(() => {
        this.busy = null;
        this.at = Date.now();
        this.users.forEach((user) => user.changed());
        if (this.again) { this.again = false; this.soon(); }
      });
    return this.busy;
  }

  soon() {
    if (this.pending || document.hidden) return;
    this.pending = setTimeout(() => { this.pending = null; this.load(); }, DEBOUNCE);
  }

  event(event) {
    if ([...this.users].some((user) => wants(user.on, event))) this.soon();
  }

  use(user) {
    this.users.add(user);
    this.load();
    this.schedule();
    return () => {
      this.users.delete(user);
      this.schedule();
    };
  }

  schedule() {
    const every = Math.min(...[...this.users].map((u) => u.every || Infinity));
    if (every === this.every && this.timer) return;
    clearInterval(this.timer);
    this.every = every;
    this.timer = Number.isFinite(every) && !document.hidden ? setInterval(() => this.load(), every) : null;
  }

  visibility() {
    if (document.hidden) {
      clearInterval(this.timer);
      this.timer = null;
    } else {
      this.every = null;
      this.schedule();
      this.load(); // events may have been skipped while hidden
    }
  }
}
