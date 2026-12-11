import { LocalServer, EventError } from './incident';
import type { OutEvent, Role, ServerMessage, Snapshot, StampedEvent } from './types';

export type ConnStatus = 'connecting' | 'live' | 'offline' | 'closed';

export interface TransportHandlers {
  onSnapshot(s: Snapshot): void;
  onEvent(ev: StampedEvent): void;
  onError(message: string): void;
  onStatus(status: ConnStatus): void;
  onClosed?(): void;
}

export interface Transport {
  /** True when events are handled in this browser (demo / offline mode). */
  readonly local: boolean;
  connect(h: TransportHandlers): void;
  send(ev: OutEvent): void;
  close(): void;
}

/** URL relative to the page, so the app also works when served from a subpath. */
export function relUrl(path: string): URL {
  return new URL(path, document.baseURI);
}

export async function api<T = unknown>(path: string, token: string | null, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (token) headers.set('Authorization', `Bearer ${token}`);
  if (init.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
  const res = await fetch(relUrl(path), { ...init, headers });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body?.detail) detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* not JSON */
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

/** Live connection to the incident server, with automatic reconnect and a REST fallback for sends. */
export class WsTransport implements Transport {
  readonly local = false;
  private ws: WebSocket | null = null;
  private h: TransportHandlers | null = null;
  private retry = 0;
  private timer: number | undefined;
  private stopped = false;
  /** True once the server accepted our auth message and sent a snapshot. */
  private authed = false;

  constructor(
    private readonly incidentId: string,
    private readonly token: string,
  ) {}

  connect(h: TransportHandlers): void {
    this.h = h;
    this.open();
  }

  private open(): void {
    if (this.stopped || !this.h) return;
    const h = this.h;
    h.onStatus('connecting');
    this.authed = false;
    // No token in the URL (URLs end up in access logs): it goes in the first message instead.
    const url = relUrl(`ws/incidents/${encodeURIComponent(this.incidentId)}`);
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
    let ws: WebSocket;
    try {
      ws = new WebSocket(url);
    } catch {
      this.scheduleReconnect();
      return;
    }
    this.ws = ws;
    ws.onopen = () => {
      ws.send(JSON.stringify({ type: 'auth', token: this.token }));
    };
    ws.onmessage = (e) => {
      let msg: ServerMessage;
      try {
        msg = JSON.parse(String(e.data));
      } catch {
        return;
      }
      if (msg.type === 'snapshot') {
        // Live only once the server has accepted the token and sent the current state.
        this.authed = true;
        this.retry = 0;
        h.onStatus('live');
        h.onSnapshot(msg);
      } else if (msg.type === 'event') {
        h.onEvent(msg.event);
        if (msg.event.type === 'incident_closed') this.finish();
      } else if (msg.type === 'error') h.onError(msg.message);
      else if (msg.type === 'closed') this.finish();
    };
    ws.onclose = (e) => {
      this.ws = null;
      this.authed = false;
      if (this.stopped) return;
      // 4401/4403/4404/4410: the token is no longer valid or the incident is gone; don't retry.
      if (e.code >= 4400 && e.code < 4500) {
        this.finish(e.reason || 'This incident link is no longer valid.');
        return;
      }
      this.scheduleReconnect();
    };
  }

  private finish(reason?: string): void {
    this.stopped = true;
    this.h?.onStatus('closed');
    if (reason) this.h?.onError(reason);
    this.h?.onClosed?.();
    this.ws?.close();
  }

  private scheduleReconnect(): void {
    if (this.stopped) return;
    this.h?.onStatus('offline');
    const delay = Math.min(15000, 1000 * 2 ** this.retry++);
    window.clearTimeout(this.timer);
    this.timer = window.setTimeout(() => this.open(), delay);
  }

  send(ev: OutEvent): void {
    if (this.ws && this.ws.readyState === WebSocket.OPEN && this.authed) {
      this.ws.send(JSON.stringify(ev));
      return;
    }
    // Socket down (or not yet authenticated): post over HTTP and apply the stamped event locally.
    api<{ ok: boolean; event: StampedEvent }>(`api/incidents/${encodeURIComponent(this.incidentId)}/events`, this.token, {
      method: 'POST',
      body: JSON.stringify(ev),
    })
      .then((r) => r.event && this.h?.onEvent(r.event))
      .catch((err: Error) => this.h?.onError(`Not sent: ${err.message}`));
  }

  close(): void {
    this.stopped = true;
    window.clearTimeout(this.timer);
    this.ws?.close();
  }
}

/** In-browser transport bound to a LocalServer (demo and offline use). */
export class LocalTransport implements Transport {
  readonly local = true;
  private h: TransportHandlers | null = null;
  private unsub: (() => void) | null = null;

  constructor(
    private readonly server: LocalServer,
    private readonly role: Role,
    private readonly you: string,
  ) {}

  connect(h: TransportHandlers): void {
    this.h = h;
    h.onStatus('live');
    this.unsub = this.server.subscribe(this.role, this.you, (msg) => {
      if (msg.type === 'snapshot') h.onSnapshot({ role: this.role, you: this.you, incident: msg.incident });
      else if (msg.type === 'event') h.onEvent(msg.event);
      else if (msg.type === 'error') h.onError(msg.message);
    });
  }

  send(ev: OutEvent): void {
    try {
      this.server.handle(ev, this.role, this.you);
    } catch (e) {
      this.h?.onError(e instanceof EventError ? e.message : String(e));
    }
  }

  close(): void {
    this.unsub?.();
    this.h?.onStatus('closed');
  }
}
