import { applyStamped, normalizeIncident, PERMISSIONS, ROOM_STATUSES, STATUS_COLORS, STATUS_LABELS } from './incident';
import { Plan2D } from './plan2d';
import { resolveRoom } from './resolve';
import { api, relUrl, type ConnStatus, type Transport } from './transport';
import type { Building, Floor, IncidentState, OutEvent, Role, Room, RoomStatus, Source, StampedEvent } from './types';
import { ago, esc, oneLine } from './util';
import { Viewer3D } from './viewer3d';

export interface ConsoleOptions {
  building: Building;
  role: Role;
  you: string;
  transport: Transport;
  incidentId: string;
  token?: string | null;
  /** Offline demo: no links to create; the caller's phone is on the same page. */
  demo?: boolean;
  address?: string;
}

const LOW_CONF = 0.5;

export const SOURCE_TEXT: Record<Source, string> = {
  scan: 'from a resident scan',
  agency: 'from an agency pre-plan',
  tour3d: 'from a 3D tour',
  floorplan: 'from the listing floor plan',
  photos: 'placed from listing photos',
  inferred: 'inferred, unverified',
  manual: 'entered by hand',
  synthetic: 'synthetic demo data',
};

const METHOD_TEXT: Record<string, string> = {
  scan: 'Resident scan',
  agency: 'Agency pre-plan',
  tour3d: '3D tour',
  floorplan: 'Listing floor plan',
  photos: 'Listing photos',
  inferred: 'Inferred layout',
  synthetic: 'Synthetic',
};

const SOURCE_KIND: Record<string, string> = {
  mls_listing: 'Listing (MLS feed)',
  assessor: 'Assessor record',
  synthetic_demo: 'Synthetic demo data',
  agency_preplan: 'Agency pre-plan',
  resident_scan: 'Resident scan',
  footprint: 'Building footprint',
  tour3d: '3D tour',
};

const ROLE_NAME: Record<Role, string> = { dispatcher: 'Dispatcher', responder: 'Responder', caller: 'Caller' };

function clock(iso: string): string {
  const t = Date.parse(iso);
  return Number.isNaN(t) ? '' : new Date(t).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
}

function monthYear(d: string): string {
  const t = Date.parse(d.length === 10 ? `${d}T12:00:00Z` : d);
  return Number.isNaN(t) ? d : new Date(t).toLocaleDateString('en-US', { month: 'short', year: 'numeric', timeZone: 'UTC' });
}

/** Dispatcher / responder console: 3D or 2D map, live room statuses, caller location, tactical data. */
export class IncidentConsole {
  private state: IncidentState;
  private conn: ConnStatus = 'connecting';
  private mode = 'all';
  private view: '3d' | '2d' = '3d';
  private viewer: Viewer3D | null = null;
  private plans: Plan2D[] = [];
  private selected: string | null = null;
  private sheetRoom: string | null = null;
  private picking = false;
  private pending = new Set<string>();
  private timer: number;
  private readonly floorsDesc: Floor[];
  private readonly index = new Map<string, { room: Room; floor: Floor }>();
  private readonly onKey = (e: KeyboardEvent) => {
    if (e.key !== 'Escape') return;
    if (this.sheetRoom) this.closeSheet();
    else if (this.picking) this.setPicking(false);
  };

  constructor(
    private readonly root: HTMLElement,
    private readonly o: ConsoleOptions,
  ) {
    const b = o.building;
    this.floorsDesc = [...b.floors].sort((x, y) => y.level - x.level);
    for (const f of b.floors) for (const r of f.rooms) this.index.set(r.id, { room: r, floor: f });
    this.state = normalizeIncident({ id: o.incidentId, address: o.address ?? oneLine(b.address) });
    root.innerHTML = this.template();
    this.bind();
    this.renderStatic();
    this.init3D();
    this.applyView();
    this.renderAll();
    o.transport.connect({
      onSnapshot: (s) => {
        this.state = normalizeIncident(s.incident);
        this.pending.clear();
        this.renderAll();
      },
      onEvent: (ev) => this.onEvent(ev),
      onError: (m) => {
        this.pending.clear();
        this.renderRooms();
        this.toast(m, 'error');
      },
      onStatus: (s) => {
        this.conn = s;
        this.renderConn();
      },
      onClosed: () => {
        this.state.status = 'closed';
        this.renderAll();
      },
    });
    this.timer = window.setInterval(() => this.renderCaller(), 15000);
    document.addEventListener('keydown', this.onKey);
  }

  dispose(): void {
    window.clearInterval(this.timer);
    document.removeEventListener('keydown', this.onKey);
    this.o.transport.close();
    this.viewer?.dispose();
    this.plans.forEach((p) => p.destroy());
    this.root.innerHTML = '';
  }

  // ------------------------------------------------------------------ helpers

  private q<T extends Element = HTMLElement>(k: string): T {
    return this.root.querySelector(`[data-k="${k}"]`) as T;
  }

  /**
   * An input + button row: Enter in the input or a click on the button runs `run`. Deliberately not
   * a form element: in a sandboxed frame without allow-forms (an embedded console, a hosted demo)
   * the browser blocks submission before the submit event fires, so a form handler would do nothing.
   */
  private onEnter(k: string, run: () => void): void {
    const row = this.root.querySelector<HTMLElement>(`[data-k="${k}"]`);
    if (!row) return;
    row.querySelector('button')?.addEventListener('click', run);
    row.querySelector('input')?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.isComposing) {
        e.preventDefault();
        run();
      }
    });
  }

  private can(type: string): boolean {
    return PERMISSIONS[this.o.role].has(type) && this.state.status === 'active';
  }

  private statusOf(id: string): RoomStatus {
    return this.state.rooms[id]?.status ?? 'unsearched';
  }

  private callerRoom(): string | null {
    const c = this.state.caller;
    return c && c.state === 'in_room' ? c.room_id : null;
  }

  private send(ev: OutEvent): void {
    if (this.state.status !== 'active') {
      this.toast('This incident is closed.', 'error');
      return;
    }
    this.o.transport.send(ev);
  }

  private toast(msg: string, kind: 'error' | 'info' = 'info'): void {
    const t = document.createElement('div');
    t.className = `cv-toast ${kind}`;
    t.setAttribute('role', kind === 'error' ? 'alert' : 'status');
    t.textContent = msg;
    this.q('toasts').appendChild(t);
    window.setTimeout(() => t.remove(), kind === 'error' ? 7000 : 3500);
  }

  // ------------------------------------------------------------------ layout

  private template(): string {
    const b = this.o.building;
    const role = this.o.role;
    const oldest = (b.sources ?? [])
      .map((s) => s.captured_at)
      .filter((d): d is string => !!d)
      .sort()[0];
    const conf = b.overall_confidence;
    const dq = conf >= 0.8 ? 'good' : conf >= 0.6 ? 'fair' : 'poor';
    const floors = this.floorsDesc
      .map(
        (f) =>
          `<button class="cv-floor-btn" data-act="floor" data-floor="${esc(f.id)}" aria-pressed="false" title="${esc(f.name)}"><span class="big">${esc(
            f.id,
          )}</span><span class="small">${esc(f.name)}</span><span class="cv-caller-dot" aria-label="caller is on this floor"></span></button>`,
      )
      .join('');
    const legend = ROOM_STATUSES.map((s) => `<span><i style="background:${STATUS_COLORS[s]}"></i>${esc(STATUS_LABELS[s])}</span>`).join('');
    const dispatcher = role === 'dispatcher';
    return `
<div class="cv-console${this.o.demo ? ' demo' : ''}">
  <header class="cv-top">
    <div class="cv-brand"><span class="cv-logo" aria-hidden="true"></span>ClearView</div>
    <div class="cv-conn" data-k="conn" role="status"><span class="dot"></span><span class="txt">CONNECTING</span></div>
    <div class="cv-inc"><div class="cv-inc-id">Incident ${esc(this.o.incidentId)}</div><div class="cv-inc-addr" data-k="addr">${esc(
      this.state.address,
    )}</div></div>
    <div class="cv-dq ${dq}" title="How the floor plan was built, how sure it is, and how old the oldest source is">
      <span class="m">${esc(METHOD_TEXT[b.method] ?? b.method)}</span>
      <span class="c">${Math.round(conf * 100)}% confidence</span>
      ${oldest ? `<span class="d">source from ${esc(monthYear(oldest))}</span>` : ''}
    </div>
    <div class="cv-me"><span class="r">${esc(ROLE_NAME[role])}</span><span class="n">${esc(this.o.you)}</span></div>
  </header>
  <div class="cv-closed" data-k="closed" hidden>This incident is closed. View only.</div>
  <div class="cv-main">
    <nav class="cv-rail" aria-label="Map controls">
      <div class="cv-rail-label">Floor</div>
      <button class="cv-floor-btn" data-act="floor" data-floor="all" aria-pressed="true"><span class="big">All</span><span class="small">floors</span></button>
      ${floors}
      <div class="cv-rail-label">View</div>
      <div class="cv-seg" role="group" aria-label="View">
        <button data-act="view" data-view="3d" aria-pressed="true">3D</button><button data-act="view" data-view="2d" aria-pressed="false">2D</button>
      </div>
      <label class="cv-explode" data-k="explodeWrap"><span>Spread</span><input type="range" min="0" max="6" step="0.1" value="2.5" data-k="explode" aria-label="Floor spread"></label>
      <button class="cv-rail-btn" data-act="cutaway" data-k="cutaway" aria-pressed="true">Cutaway</button>
      <button class="cv-rail-btn" data-act="reset" data-k="resetBtn">Reset view</button>
      <button class="cv-rail-btn" data-act="top" data-k="topBtn">Top view</button>
    </nav>
    <section class="cv-view" data-k="view">
      <div class="cv-3d-host" data-k="host3d"></div>
      <div class="cv-2d-host" data-k="host2d" hidden></div>
      <div class="cv-pickbar" data-k="pickbar" hidden><span>Tap the room the caller is in</span><button class="cv-btn" data-act="cancel-pick">Cancel</button></div>
      <div class="cv-legend" aria-label="Legend">${legend}<span><i class="caller"></i>Caller</span><span><i class="low"></i>Low confidence</span></div>
      <div class="cv-hint" data-k="hint"></div>
    </section>
    <aside class="cv-panel" aria-label="Incident details">
      <section class="cv-card cv-caller-card" data-k="callerCard">
        <h2>Caller</h2>
        <div data-k="callerBody"></div>
        ${
          dispatcher
            ? `<div class="cv-tools">
          <button class="cv-btn wide" data-act="pick-caller" data-k="pickBtn" aria-pressed="false">Set caller location from map</button>
          <label class="cv-field"><span>Find room from what the caller says</span>
            <input type="search" data-k="resolveInput" placeholder="e.g. kid's room upstairs at the back" autocomplete="off" maxlength="200"></label>
          <div class="cv-cands" data-k="cands"></div>
          <div class="cv-inline" data-k="msgForm">
            <label class="cv-field"><span>Message to the caller's phone</span><input data-k="msgInput" maxlength="500" placeholder="e.g. Stay where you are. Help is on the way." autocomplete="off" enterkeyhint="send"></label>
            <button class="cv-btn primary" type="button">Send</button>
          </div>
          <div class="cv-lastmsg" data-k="lastMsg"></div>
          ${
            this.o.demo
              ? `<div class="cv-demo-note">Demo: the caller's phone is live on this page. Anything the caller sends shows up here.</div>`
              : `<div class="cv-links">
            <button class="cv-btn" data-act="caller-link">Create caller link</button>
            <div data-k="callerLinkOut"></div>
            <div class="cv-inline" data-k="respForm">
              <label class="cv-field"><span>Responder link</span><input data-k="respName" maxlength="60" placeholder="Unit or name, e.g. Engine 7" enterkeyhint="go"></label>
              <button class="cv-btn" type="button">Create</button>
            </div>
            <div data-k="respLinkOut"></div>
          </div>`
          }
        </div>`
            : ''
        }
      </section>
      <section class="cv-card"><h2>Rooms <span class="cv-sum" data-k="roomSum"></span></h2><div data-k="rooms"></div></section>
      <section class="cv-card"><h2>Tactical</h2><div data-k="tactical"></div></section>
      <section class="cv-card"><h2>Data</h2><div data-k="data"></div></section>
      <section class="cv-card"><h2>Log</h2>
        ${
          this.can('note')
            ? `<div class="cv-inline" data-k="noteForm"><input data-k="noteInput" maxlength="500" placeholder="Add a note to the log" aria-label="Add a note to the log" autocomplete="off" enterkeyhint="done"><button class="cv-btn" type="button">Add</button></div>`
            : ''
        }
        <ol class="cv-log" data-k="log"></ol>
      </section>
    </aside>
  </div>
  <div class="cv-sheet-wrap" data-k="sheetWrap" hidden><div class="cv-sheet" role="dialog" aria-modal="true" aria-labelledby="cv-sheet-title" tabindex="-1" data-k="sheet"></div></div>
  <div class="cv-toasts" data-k="toasts" aria-live="polite"></div>
</div>`;
  }

  private bind(): void {
    this.root.addEventListener('click', (e) => {
      const t = (e.target as Element).closest<HTMLElement>('[data-act]');
      if (!t || !this.root.contains(t)) return;
      const act = t.dataset.act!;
      switch (act) {
        case 'floor':
          this.setMode(t.dataset.floor!);
          break;
        case 'view':
          this.setView(t.dataset.view as '3d' | '2d');
          break;
        case 'cutaway': {
          const on = t.getAttribute('aria-pressed') !== 'true';
          t.setAttribute('aria-pressed', String(on));
          this.viewer?.setCutaway(on);
          break;
        }
        case 'reset':
          this.viewer?.resetView();
          break;
        case 'top':
          this.viewer?.topView();
          break;
        case 'room':
          this.roomClicked(t.dataset.room!);
          break;
        case 'status':
          this.setStatus(t.dataset.status as RoomStatus);
          break;
        case 'set-caller':
          if (this.sheetRoom) this.send({ type: 'caller_location', state: 'in_room', room_id: this.sheetRoom });
          this.closeSheet();
          break;
        case 'close-sheet':
          this.closeSheet();
          break;
        case 'pick-caller':
          this.setPicking(!this.picking);
          break;
        case 'cancel-pick':
          this.setPicking(false);
          break;
        case 'cand': {
          const input = this.q<HTMLInputElement>('resolveInput');
          const said = input.value.trim().slice(0, 160);
          this.send({ type: 'caller_location', state: 'in_room', room_id: t.dataset.room!, note: said ? `Caller said: ${said}` : null });
          input.value = '';
          this.renderCands();
          break;
        }
        case 'show-caller':
          this.showCaller();
          break;
        case 'caller-link':
          void this.createCallerLink();
          break;
        case 'copy':
          void this.copy(t.dataset.copy!);
          break;
      }
    });
    this.q<HTMLElement>('sheetWrap').addEventListener('click', (e) => {
      if (e.target === e.currentTarget) this.closeSheet();
    });
    this.q<HTMLInputElement>('explode').addEventListener('input', (e) => this.viewer?.setExplode(Number((e.target as HTMLInputElement).value)));
    this.q<HTMLInputElement>('resolveInput')?.addEventListener('input', () => this.renderCands());
    this.onEnter('msgForm', () => {
      const input = this.q<HTMLInputElement>('msgInput');
      const text = input.value.trim();
      if (!text) return;
      this.send({ type: 'caller_message', text });
      input.value = '';
    });
    this.onEnter('noteForm', () => {
      const input = this.q<HTMLInputElement>('noteInput');
      const text = input.value.trim();
      if (!text) return;
      this.send({ type: 'note', text });
      input.value = '';
    });
    this.onEnter('respForm', () => void this.createResponderLink());
  }

  private init3D(): void {
    try {
      this.viewer = new Viewer3D(this.q('host3d'), this.o.building, { onRoomClick: (id) => this.roomClicked(id) });
    } catch (err) {
      console.warn('3D view unavailable, using the 2D plan', err);
      this.viewer = null;
      this.view = '2d';
      const b3 = this.root.querySelector<HTMLButtonElement>('[data-view="3d"]')!;
      b3.disabled = true;
      b3.title = '3D is not available on this device';
    }
  }

  // ------------------------------------------------------------------ map modes

  private setMode(mode: string): void {
    this.mode = mode;
    this.applyView();
  }

  private setView(v: '3d' | '2d'): void {
    if (v === '3d' && !this.viewer) return;
    this.view = v;
    this.applyView();
  }

  private applyView(): void {
    for (const btn of this.root.querySelectorAll<HTMLElement>('[data-act="floor"]')) btn.setAttribute('aria-pressed', String(btn.dataset.floor === this.mode));
    for (const btn of this.root.querySelectorAll<HTMLElement>('[data-act="view"]')) btn.setAttribute('aria-pressed', String(btn.dataset.view === this.view));
    const is3d = this.view === '3d' && !!this.viewer;
    this.q('host3d').hidden = !is3d;
    this.q('host2d').hidden = is3d;
    this.q<HTMLInputElement>('explode').disabled = !is3d || this.mode !== 'all';
    this.q('explodeWrap').classList.toggle('off', !is3d || this.mode !== 'all');
    for (const k of ['cutaway', 'resetBtn', 'topBtn']) (this.q(k) as HTMLButtonElement).disabled = !is3d;
    if (is3d) {
      this.viewer!.setFloorMode(this.mode);
      this.plans.forEach((p) => p.destroy());
      this.plans = [];
    } else this.buildPlans();
    this.q('hint').textContent = is3d
      ? this.mode === 'all'
        ? 'Pick a floor to see every room name. Tap a room to update it.'
        : 'Drag to turn, scroll to zoom. Tap a room to update it.'
      : 'Tap a room to update it.';
  }

  private buildPlans(): void {
    this.plans.forEach((p) => p.destroy());
    this.plans = [];
    const host = this.q('host2d');
    host.innerHTML = '';
    const floors = this.mode === 'all' ? this.floorsDesc : this.o.building.floors.filter((f) => f.id === this.mode);
    host.classList.toggle('grid', floors.length > 1);
    host.style.setProperty('--n', String(floors.length));
    for (const f of floors) {
      const cell = document.createElement('div');
      cell.className = 'cv-2d-cell';
      host.appendChild(cell);
      if (floors.length > 1) {
        const cap = document.createElement('div');
        cap.className = 'cv-2d-cap';
        cap.textContent = f.name;
        cell.appendChild(cap);
      }
      const many = floors.length > 1;
      const p = new Plan2D(cell, this.o.building, { fit: many ? 'building' : 'floor', compact: many, onRoomClick: (id) => this.roomClicked(id) });
      p.setFloor(f.id);
      p.setIncident(this.state);
      p.setSelected(this.selected);
      this.plans.push(p);
    }
  }

  private select(id: string | null): void {
    this.selected = id;
    this.viewer?.select(id);
    this.plans.forEach((p) => p.setSelected(id));
    this.renderRooms();
  }

  private roomClicked(id: string): void {
    if (this.picking) {
      this.setPicking(false);
      if (this.can('caller_location')) this.send({ type: 'caller_location', state: 'in_room', room_id: id });
      return;
    }
    this.openSheet(id);
  }

  private setPicking(on: boolean): void {
    this.picking = on;
    this.q('pickbar').hidden = !on;
    this.q('view').classList.toggle('picking', on);
    this.q('pickBtn')?.setAttribute('aria-pressed', String(on));
  }

  private showCaller(): void {
    const id = this.callerRoom();
    if (!id) return;
    const where = this.index.get(id);
    if (!where) return;
    this.setMode(where.floor.id);
    this.select(id);
  }

  // ------------------------------------------------------------------ action sheet

  private openSheet(id: string): void {
    const where = this.index.get(id);
    if (!where) return;
    // Showing one floor: switch to the room's floor so the selected room is on screen.
    if (this.mode !== 'all' && this.mode !== where.floor.id) this.setMode(where.floor.id);
    this.sheetRoom = id;
    this.select(id);
    this.renderSheet();
    this.q('sheetWrap').hidden = false;
    this.q('sheet').focus({ preventScroll: true });
  }

  private closeSheet(): void {
    if (!this.sheetRoom) return;
    this.sheetRoom = null;
    this.q('sheetWrap').hidden = true;
    this.select(null);
  }

  private setStatus(status: RoomStatus): void {
    const id = this.sheetRoom;
    if (!id) return;
    // The map only changes when the server's stamped event comes back.
    this.pending.add(id);
    this.closeSheet();
    this.send({ type: 'room_status', room_id: id, status });
    this.renderRooms();
  }

  private renderSheet(): void {
    const id = this.sheetRoom;
    if (!id) return;
    const { room, floor } = this.index.get(id)!;
    const st = this.state.rooms[id];
    const cur = st?.status ?? 'unsearched';
    const low = room.confidence < LOW_CONF;
    const canStatus = this.can('room_status');
    const isCaller = this.callerRoom() === id;
    this.q('sheet').innerHTML = `
      <div class="cv-sheet-head">
        <div>
          <div class="cv-sheet-title" id="cv-sheet-title">${esc(room.label)}${isCaller ? ' <span class="cv-tag caller">CALLER</span>' : ''}</div>
          <div class="cv-sheet-sub">${esc(room.descriptor ?? floor.name)}</div>
        </div>
        <button class="cv-x" data-act="close-sheet" aria-label="Close">×</button>
      </div>
      <div class="cv-conf${low ? ' low' : ''}">${low ? '⚠ ' : ''}${Math.round(room.confidence * 100)}% confidence · ${esc(SOURCE_TEXT[room.source] ?? room.source)}${
        low ? '. Layout may be wrong here: verify on entry.' : ''
      }</div>
      ${room.features.length ? `<div class="cv-feats">${room.features.map((f) => `<span>${esc(f)}</span>`).join('')}</div>` : ''}
      <div class="cv-cur">Now: <b style="color:${STATUS_COLORS[cur]}">${esc(STATUS_LABELS[cur])}</b>${
        st ? ` · ${esc(st.by)} · ${esc(ago(st.at))}` : ''
      }</div>
      ${
        canStatus
          ? `<div class="cv-status-grid">${ROOM_STATUSES.map(
              (s) =>
                `<button class="cv-status-btn${s === cur ? ' on' : ''}" data-act="status" data-status="${s}" style="--c:${STATUS_COLORS[s]}" aria-pressed="${
                  s === cur
                }"><i></i>${esc(STATUS_LABELS[s])}</button>`,
            ).join('')}</div>`
          : ''
      }
      ${this.can('caller_location') ? `<button class="cv-btn caller wide" data-act="set-caller">Set as caller location</button>` : ''}
      <button class="cv-btn ghost wide" data-act="close-sheet">Close</button>`;
  }

  // ------------------------------------------------------------------ live updates

  private onEvent(ev: StampedEvent): void {
    applyStamped(this.state, ev);
    if (ev.type === 'room_status' && ev.room_id) this.pending.delete(ev.room_id);
    this.renderAll();
    if (ev.type === 'caller_location') {
      const card = this.q('callerCard');
      card.classList.remove('flash');
      void card.offsetWidth;
      card.classList.add('flash');
    }
  }

  private renderAll(): void {
    this.renderConn();
    this.q('addr').textContent = this.state.address;
    this.q('closed').hidden = this.state.status !== 'closed';
    this.renderCaller();
    this.renderRooms();
    this.renderLog();
    this.renderRail();
    this.viewer?.setIncident(this.state);
    this.plans.forEach((p) => p.setIncident(this.state));
    if (this.sheetRoom) this.renderSheet();
  }

  private renderConn(): void {
    const el = this.q('conn');
    const st = this.state.status === 'closed' ? 'closed' : this.conn;
    el.className = `cv-conn ${st}`;
    const txt: Record<string, string> = {
      live: this.o.transport.local ? 'LIVE · DEMO' : 'LIVE',
      connecting: 'CONNECTING',
      offline: 'OFFLINE · RECONNECTING',
      closed: 'CLOSED',
    };
    el.querySelector('.txt')!.textContent = txt[st] ?? st.toUpperCase();
  }

  private renderRail(): void {
    const id = this.callerRoom();
    const fid = id ? this.index.get(id)?.floor.id : null;
    for (const btn of this.root.querySelectorAll<HTMLElement>('.cv-floor-btn')) btn.classList.toggle('has-caller', !!fid && btn.dataset.floor === fid);
  }

  private renderCaller(): void {
    const c = this.state.caller;
    const body = this.q('callerBody');
    if (!c) {
      body.innerHTML = `<div class="cv-empty">No caller location yet</div>`;
    } else {
      let head = '';
      let sub = '';
      if (c.state === 'in_room' && c.room_id && this.index.has(c.room_id)) {
        const { room, floor } = this.index.get(c.room_id)!;
        head = esc(room.label);
        sub = esc(room.descriptor ?? floor.name);
      } else if (c.state === 'outside') head = 'Outside the building';
      else head = 'Not sure where they are';
      const src = c.source === 'caller' ? 'Reported by the caller' : `Set by ${esc(c.by)}`;
      body.innerHTML = `
        <div class="cv-caller-main ${c.state}">
          <div class="cv-caller-room"><span class="cv-pulse" aria-hidden="true"></span>${head}</div>
          ${sub ? `<div class="cv-caller-sub">${sub}</div>` : ''}
          ${c.note ? `<div class="cv-caller-note">“${esc(c.note)}”</div>` : ''}
          <div class="cv-caller-meta">${src} · <time datetime="${esc(c.at)}">${esc(ago(c.at))}</time></div>
          ${c.state === 'in_room' ? `<button class="cv-btn" data-act="show-caller">Show on map</button>` : ''}
        </div>`;
    }
    const last = this.q('lastMsg');
    if (last) {
      const m = this.state.caller_message;
      last.innerHTML = m ? `Last message sent ${esc(ago(m.at))}: “${esc(m.text)}”` : '';
    }
  }

  private renderCands(): void {
    const box = this.q('cands');
    if (!box) return;
    const text = this.q<HTMLInputElement>('resolveInput').value;
    if (!text.trim()) {
      box.innerHTML = '';
      return;
    }
    const cands = resolveRoom(text, this.o.building);
    box.innerHTML = cands.length
      ? `<div class="cv-cands-h">Tap to set as the caller's location</div>` +
        cands
          .map(
            (c) =>
              `<button class="cv-cand" data-act="cand" data-room="${esc(c.room.id)}"><b>${esc(c.room.label)}</b> <span class="f">${esc(
                c.floor.name,
              )}</span><span class="why">${esc(c.reason)}</span></button>`,
          )
          .join('')
      : `<div class="cv-empty small">No matching room. Try a room name, a floor or a side (front, back, left, right).</div>`;
  }

  private renderRooms(): void {
    const callerRoom = this.callerRoom();
    const counts = new Map<RoomStatus, number>();
    for (const id of this.index.keys()) counts.set(this.statusOf(id), (counts.get(this.statusOf(id)) ?? 0) + 1);
    const total = this.index.size;
    const sum = [`<span class="ok">${counts.get('clear') ?? 0}/${total} clear</span>`];
    for (const s of ['victim', 'threat', 'hazard', 'blocked', 'searching'] as RoomStatus[]) {
      const n = counts.get(s);
      if (n) sum.push(`<span style="color:${STATUS_COLORS[s]}">${n} ${esc(STATUS_LABELS[s].toLowerCase())}</span>`);
    }
    this.q('roomSum').innerHTML = sum.join(' · ');
    this.q('rooms').innerHTML = this.floorsDesc
      .map((f) => {
        const rows = f.rooms
          .map((r) => {
            const s = this.statusOf(r.id);
            const low = r.confidence < LOW_CONF;
            return `<button class="cv-room-row${r.id === this.selected ? ' sel' : ''}" data-act="room" data-room="${esc(r.id)}">
              <i class="sw" style="background:${STATUS_COLORS[s]}"></i>
              <span class="nm">${low ? '<span class="low" title="Low confidence">≈</span> ' : ''}${esc(r.label)}</span>
              ${r.id === callerRoom ? '<span class="cv-tag caller">CALLER</span>' : ''}
              <span class="st" style="color:${s === 'unsearched' ? 'var(--muted)' : STATUS_COLORS[s]}">${
                this.pending.has(r.id) ? 'sending…' : esc(STATUS_LABELS[s])
              }</span>
            </button>`;
          })
          .join('');
        return `<div class="cv-rooms-floor"><h3>${esc(f.name)}</h3>${rows}</div>`;
      })
      .join('');
  }

  private renderLog(): void {
    const items = [...this.state.log].reverse();
    this.q('log').innerHTML = items.length
      ? items
          .map(
            (l) =>
              `<li class="${esc(l.role)}"><time datetime="${esc(l.at)}">${esc(clock(l.at))}</time><b>${esc(l.by)}</b><span>${esc(l.text)}</span></li>`,
          )
          .join('')
      : `<li class="cv-empty">Nothing logged yet</li>`;
  }

  private renderStatic(): void {
    const b = this.o.building;
    const fname = (id?: string | null) => b.floors.find((f) => f.id === id)?.name ?? '';
    const hazards = (b.hazards ?? [])
      .map((h) => `<li class="hz"><i aria-hidden="true">!</i><span>${esc(h.label)}</span><em>${esc(fname(h.floor) || 'Whole building')}</em></li>`)
      .join('');
    const entries = (b.entries ?? [])
      .map((e) => `<li class="en"><i aria-hidden="true"></i><span>${esc(e.label)}</span><em>${esc(fname(e.floor))}</em></li>`)
      .join('');
    const notes = (b.notes ?? []).map((n) => `<li><span class="cat ${esc(n.category)}">${esc(n.category)}</span>${esc(n.text)}</li>`).join('');
    this.q('tactical').innerHTML = `
      <h3>Hazards</h3><ul class="cv-list">${hazards || '<li class="cv-empty">None on file</li>'}</ul>
      <h3>Entry points</h3><ul class="cv-list">${entries || '<li class="cv-empty">None on file</li>'}</ul>
      <h3>Notes</h3><ul class="cv-list notes">${notes || '<li class="cv-empty">None on file</li>'}</ul>`;

    const lowRooms = b.floors.flatMap((f) => f.rooms.filter((r) => r.confidence < LOW_CONF).map((r) => `${r.label} (${f.name.toLowerCase()})`));
    const warns = [
      ...(lowRooms.length
        ? [`${lowRooms.length} area${lowRooms.length > 1 ? 's are' : ' is'} inferred or low-confidence (hatched, dashed outline): ${lowRooms.join(', ')}. Verify on entry.`]
        : []),
      ...(b.warnings ?? []),
    ];
    const sources = (b.sources ?? [])
      .map(
        (s) =>
          `<li><b>${esc(SOURCE_KIND[s.kind] ?? s.kind.replace(/_/g, ' '))}</b>${s.ref ? ` <span class="ref">${esc(s.ref)}</span>` : ''}${
            s.captured_at ? ` <span class="date">captured ${esc(monthYear(s.captured_at))}</span>` : ''
          }${s.notes ? `<div class="sn">${esc(s.notes)}</div>` : ''}</li>`,
      )
      .join('');
    const f = b.facts;
    const facts = f
      ? [
          f.beds != null ? `${f.beds} bed` : '',
          f.baths_full != null ? `${f.baths_full} bath${f.baths_half ? ` + ${f.baths_half} half` : ''}` : '',
          f.living_area_m2 ? `${Math.round(f.living_area_m2)} m²` : '',
          f.year_built ? `built ${f.year_built}` : '',
          f.construction ?? '',
        ]
          .filter(Boolean)
          .join(' · ')
      : '';
    this.q('data').innerHTML = `
      <div class="cv-dq-row"><b>${esc(METHOD_TEXT[b.method] ?? b.method)}</b> · overall confidence ${Math.round(b.overall_confidence * 100)}%</div>
      ${warns.length ? `<ul class="cv-warns">${warns.map((w) => `<li>${esc(w)}</li>`).join('')}</ul>` : ''}
      <h3>Sources</h3><ul class="cv-list sources">${sources || '<li class="cv-empty">None listed</li>'}</ul>
      ${facts ? `<div class="cv-facts">${esc(facts)}</div>` : ''}`;
  }

  // ------------------------------------------------------------------ links

  private async createCallerLink(): Promise<void> {
    const out = this.q('callerLinkOut');
    out.textContent = 'Creating…';
    try {
      const r = await api<{ url: string; sms?: string }>(`api/incidents/${encodeURIComponent(this.o.incidentId)}/caller-link`, this.o.token ?? null, {
        method: 'POST',
        body: JSON.stringify({}),
      });
      out.innerHTML = this.linkHtml(relUrl(r.url).toString(), r.sms);
    } catch (e) {
      out.textContent = `Could not create the link: ${(e as Error).message}`;
    }
  }

  private async createResponderLink(): Promise<void> {
    const out = this.q('respLinkOut');
    const name = this.q<HTMLInputElement>('respName').value.trim();
    if (!name) {
      out.textContent = 'Enter a unit or name first.';
      return;
    }
    out.textContent = 'Creating…';
    try {
      const r = await api<{ url: string }>(`api/incidents/${encodeURIComponent(this.o.incidentId)}/responder-link`, this.o.token ?? null, {
        method: 'POST',
        body: JSON.stringify({ name }),
      });
      out.innerHTML = this.linkHtml(relUrl(r.url).toString());
    } catch (e) {
      out.textContent = `Could not create the link: ${(e as Error).message}`;
    }
  }

  private linkHtml(url: string, sms?: string): string {
    return `<div class="cv-link"><input readonly value="${esc(url)}" aria-label="Link"><button class="cv-btn" data-act="copy" data-copy="${esc(
      url,
    )}">Copy</button></div>${sms ? `<div class="cv-sms">Text message: ${esc(sms)}</div>` : ''}`;
  }

  private async copy(text: string): Promise<void> {
    try {
      await navigator.clipboard.writeText(text);
      this.toast('Link copied');
    } catch {
      this.toast('Copy failed: select the link and copy it by hand.', 'error');
    }
  }
}

