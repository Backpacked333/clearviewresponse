import type { Address, Room } from './types';

export function esc(v: unknown): string {
  return String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!);
}

export function oneLine(a: Address): string {
  return `${a.line1}, ${a.city}, ${a.state} ${a.postal_code}`.trim();
}

export function ago(iso: string | null | undefined): string {
  if (!iso) return '';
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return '';
  const s = Math.max(0, (Date.now() - t) / 1000);
  if (s < 10) return 'just now';
  if (s < 60) return `${Math.floor(s)} s ago`;
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(t).toLocaleDateString();
}

/** Position part of a room descriptor: "Upstairs · back-left corner · above …" -> "back-left corner". */
export function position(room: Room): string {
  const parts = (room.descriptor ?? '').split('·').map((s) => s.trim());
  return parts[1] ?? '';
}

export interface Credentials {
  incident: string | null;
  token: string | null;
}

/**
 * Incident id from the query string, token from the URL fragment (fragments are never sent to
 * servers, so tokens stay out of access logs). The token is remembered in sessionStorage for
 * reloads and scrubbed from the address bar; `?incident=` stays. Old `?token=` links still work.
 */
export function readCredentials(): Credentials {
  const search = new URLSearchParams(window.location.search);
  const hash = new URLSearchParams(window.location.hash.replace(/^#/, ''));
  const incident = search.get('incident') ?? hash.get('incident');
  let token = hash.get('token') ?? search.get('token');
  if (incident) {
    const key = `cv-token-${incident}`;
    try {
      if (token) sessionStorage.setItem(key, token);
      else token = sessionStorage.getItem(key);
    } catch {
      /* storage blocked: keep the token in memory only */
    }
  }
  if (window.location.hash || search.has('token')) {
    const url = new URL(window.location.href);
    url.hash = '';
    url.searchParams.delete('token');
    if (incident && !url.searchParams.has('incident')) url.searchParams.set('incident', incident);
    history.replaceState(history.state, '', url.toString());
  }
  return { incident, token };
}

/** Link to another page of the app for the same incident, with the token in the fragment. */
export function pageLink(page: string, incident: string, token: string): string {
  return `${page}?incident=${encodeURIComponent(incident)}#token=${encodeURIComponent(token)}`;
}
