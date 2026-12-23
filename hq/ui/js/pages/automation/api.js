// Read-only POSTs (previews): unlike send(), they must not reload every resource.
import { ApiError } from '../../api.js';
import { useCallback, useEffect, useState } from '../../lib.js';

export async function ask(path, body) {
  let response;
  try {
    response = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: body ? JSON.stringify(body) : null });
  } catch {
    throw new ApiError(0);
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) throw new ApiError(response.status, data || {});
  return data;
}

/** The preview of the stored rules on today's idle ships, again every 10 s and after a change. */
export function usePreview() {
  const [state, setState] = useState({ data: null, error: null });
  const load = useCallback(() => ask('/automation/rules/preview')
    .then((data) => setState({ data, error: null }))
    .catch((error) => setState((s) => ({ ...s, error }))), []);
  useEffect(() => {
    load();
    const timer = setInterval(() => !document.hidden && load(), 10000);
    const changed = () => setTimeout(load, 500);
    window.addEventListener('hq:changed', changed);
    return () => { clearInterval(timer); window.removeEventListener('hq:changed', changed); };
  }, []);
  return { ...state, reload: load };
}
