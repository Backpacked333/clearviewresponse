// The caller's phone page. Plain language, big targets, nothing but "where are you?".
// It never shows room statuses, hazards or other responders' activity (the server does not send them).

import { applyStamped, normalizeIncident } from './incident';
import { Plan2D } from './plan2d';
import type { ConnStatus, Transport } from './transport';
import type { Building, CallerLocation, Floor, IncidentState, OutEvent, Room } from './types';
import { ago, esc, position } from './util';

type Step = 'floor' | 'room' | 'confirm' | 'sent' | 'closed';
type Special = 'outside' | 'unsure' | 'unsure-room' | null;

export interface CallerOptions {
  building: Building;
  transport: Transport;
}

export class CallerApp {
  private step: Step = 'floor';
  private floor: Floor | null = null;
  private room: Room | null = null;
  private special: Special = null;
  private state: IncidentState | null = null;
  private plan: Plan2D | null = null;
  private conn: ConnStatus = 'connecting';
  private sending = false;
  private error = '';
  private first = true;
  private timer: number;
  private readonly floors: Floor[];

  constructor(
    private readonly root: HTMLElement,
    private readonly o: CallerOptions,
  ) {
    this.floors = [...o.building.floors].sort((a, b) => b.level - a.level);
    root.classList.add('cc-root');
    root.innerHTML = `
      <div class="cc">
        <header class="cc-top">
          <div>
            <div class="cc-title">Show responders where you are</div>
            <div class="cc-addr" data-k="addr"></div>
          </div>
          <div class="cc-conn" data-k="conn"><i></i><span>Connecting…</span></div>
        </header>
        <div class="cc-msg" data-k="msg" hidden role="status" aria-live="polite"></div>
        <main class="cc-body" data-k="body"></main>
      </div>`;
    root.addEventListener('click', (e) => this.onClick(e));
    this.render();
    o.transport.connect({
      onSnapshot: (s) => {
        this.state = normalizeIncident(s.incident);
        if (this.state.status === 'closed') this.step = 'closed';
        else if (this.first && this.state.caller?.source === 'caller') this.step = 'sent';
        else if (!this.state.caller && this.step === 'sent') this.restart();
        this.first = false;
        this.render();
      },
      onEvent: (ev) => {
        if (!this.state) return;
        applyStamped(this.state, ev);
        const before = this.step;
        if (ev.type === 'incident_closed') this.step = 'closed';
        if (ev.type === 'caller_location' && this.sending && ev.role === 'caller') {
          this.sending = false;
          this.step = 'sent';
        }
        // Re-render the step only when it changed (or shows live data), so typing is never lost.
        if (this.step !== before || this.step === 'sent') this.render();
        this.renderMsg(ev.type === 'caller_message');
      },
      onError: (m) => {
        if (this.sending) {
          this.sending = false;
          this.error = `Not sent. Please try again. (${m})`;
          this.render();
        }
      },
      onStatus: (s) => {
        this.conn = s;
        this.renderConn();
      },
      onClosed: () => {
        this.step = 'closed';
        this.render();
      },
    });
    this.timer = window.setInterval(() => {
      this.renderMsg(false);
      if (this.step === 'sent') this.render();
    }, 15000);
  }

  dispose(): void {
    window.clearInterval(this.timer);
    this.plan?.destroy();
    this.o.transport.close();
    this.root.innerHTML = '';
  }

  private q<T extends Element = HTMLElement>(k: string): T {
    return this.root.querySelector(`[data-k="${k}"]`) as T;
  }

  private restart(): void {
    this.step = 'floor';
    this.floor = null;
    this.room = null;
    this.special = null;
    this.error = '';
    this.sending = false;
  }

  private onClick(e: Event): void {
    const t = (e.target as Element).closest<HTMLElement>('[data-act]');
    if (!t || !this.root.contains(t) || this.step === 'closed') return;
    switch (t.dataset.act) {
      case 'floor':
        this.floor = this.o.building.floors.find((f) => f.id === t.dataset.floor) ?? null;
        this.special = null;
        this.step = 'room';
        break;
      case 'outside':
      case 'unsure':
        this.special = t.dataset.act === 'outside' ? 'outside' : 'unsure';
        this.floor = null;
        this.room = null;
        this.step = 'confirm';
        break;
      case 'unsure-room':
        this.special = 'unsure-room';
        this.room = null;
        this.step = 'confirm';
        break;
      case 'room':
        this.pickRoom(t.dataset.room!);
        return;
      case 'back':
        this.error = '';
        this.step = this.step === 'confirm' && this.floor && this.special !== 'outside' && this.special !== 'unsure' ? 'room' : 'floor';
        break;
      case 'send':
        this.send();
        return;
      case 'moved':
        this.restart();
        break;
      default:
        return;
    }
    this.render();
    this.root.querySelector('.cc-body')?.scrollTo?.({ top: 0 });
  }

  private pickRoom(id: string): void {
    const room = this.floor?.rooms.find((r) => r.id === id);
    if (!room) return;
    this.room = room;
    this.special = null;
    this.step = 'confirm';
    this.render();
  }

  private send(): void {
    if (this.sending) return;
    const typed = (this.q<HTMLTextAreaElement>('note')?.value ?? '').trim().slice(0, 300);
    let ev: OutEvent;
    if (this.special === 'outside') ev = { type: 'caller_location', state: 'outside', note: typed || null };
    else if (this.special === 'unsure') ev = { type: 'caller_location', state: 'unsure', note: typed || null };
    else if (this.special === 'unsure-room') {
      const auto = `On ${this.floor?.name ?? 'an unknown floor'}, not sure which room`;
      ev = { type: 'caller_location', state: 'unsure', note: typed ? `${auto}. ${typed}` : auto };
    } else if (this.room) ev = { type: 'caller_location', state: 'in_room', room_id: this.room.id, note: typed || null };
    else return;
    this.sending = true;
    this.error = '';
    this.render();
    this.o.transport.send(ev);
  }

  // ------------------------------------------------------------------ rendering

  private renderConn(): void {
    const el = this.q('conn');
    const txt: Record<ConnStatus, string> = { live: 'Connected', connecting: 'Connecting…', offline: 'Reconnecting…', closed: 'Ended' };
    el.className = `cc-conn ${this.conn}`;
    el.querySelector('span')!.textContent = txt[this.conn];
  }

  private renderMsg(fresh: boolean): void {
    const el = this.q('msg');
    const m = this.state?.caller_message;
    el.hidden = !m;
    if (!m) return;
    el.innerHTML = `<div class="cc-msg-h">Message from dispatch <time>${esc(ago(m.at))}</time></div><div class="cc-msg-t">${esc(m.text)}</div>`;
    if (fresh) {
      el.classList.remove('fresh');
      void el.offsetWidth;
      el.classList.add('fresh');
    }
  }

  private where(c: CallerLocation | null): { head: string; sub: string } {
    if (!c) return { head: '', sub: '' };
    if (c.state === 'outside') return { head: 'Outside the building', sub: '' };
    if (c.state === 'unsure') return { head: 'Not sure where you are', sub: c.note ?? '' };
    for (const f of this.o.building.floors) {
      const r = f.rooms.find((x) => x.id === c.room_id);
      if (r) return { head: r.label, sub: [f.name, position(r)].filter(Boolean).join(', ') };
    }
    return { head: 'Location sent', sub: '' };
  }

  private render(): void {
    this.renderConn();
    this.renderMsg(false);
    this.q('addr').textContent = this.state?.address?.split(',')[0] ?? '';
    if (this.step !== 'room' && this.plan) {
      this.plan.destroy();
      this.plan = null;
    }
    const body = this.q('body');
    body.dataset.step = this.step;
    switch (this.step) {
      case 'floor':
        body.innerHTML = `
          <h1>Which floor are you on?</h1>
          <p class="cc-lead">Tap your floor. Responders will see it on their map.</p>
          <div class="cc-list">${this.floors
            .map((f) => `<button class="cc-big" data-act="floor" data-floor="${esc(f.id)}">${esc(f.name)}</button>`)
            .join('')}</div>
          <div class="cc-list alt">
            <button class="cc-big alt" data-act="outside">I'm not inside</button>
            <button class="cc-big alt" data-act="unsure">I'm not sure</button>
          </div>`;
        break;
      case 'room': {
        const f = this.floor!;
        body.innerHTML = `
          <button class="cc-back" data-act="back">‹ Back</button>
          <h1>Which room are you in?</h1>
          <p class="cc-lead">${esc(f.name)}. Tap the room on the map or in the list.</p>
          <div class="cc-plan" data-k="plan"></div>
          <div class="cc-list">${f.rooms
            .map(
              (r) =>
                `<button class="cc-big room" data-act="room" data-room="${esc(r.id)}"><b>${esc(r.label)}</b>${
                  position(r) ? `<span>${esc(position(r))}</span>` : ''
                }</button>`,
            )
            .join('')}
            <button class="cc-big alt" data-act="unsure-room">I'm not sure which room</button>
          </div>`;
        this.plan?.destroy();
        this.plan = new Plan2D(this.q('plan'), this.o.building, { simple: true, onRoomClick: (id) => this.pickRoom(id) });
        this.plan.setFloor(f.id);
        break;
      }
      case 'confirm': {
        let head = '';
        let sub = '';
        let lead = "You're in:";
        if (this.special === 'outside') {
          lead = "You're";
          head = 'Outside the building';
        } else if (this.special === 'unsure') {
          lead = "You're";
          head = 'Not sure where you are';
        } else if (this.special === 'unsure-room') {
          lead = "You're on:";
          head = this.floor?.name ?? '';
          sub = 'Not sure which room';
        } else if (this.room) {
          head = this.room.label;
          sub = [this.floor?.name, position(this.room)].filter(Boolean).join(', ');
        }
        body.innerHTML = `
          <button class="cc-back" data-act="back">‹ Back</button>
          <div class="cc-confirm">
            <div class="cc-you">${esc(lead)}</div>
            <div class="cc-where">${esc(head)}</div>
            ${sub ? `<div class="cc-where-sub">${esc(sub)}</div>` : ''}
          </div>
          <label class="cc-note"><span>Anything responders should know? (optional)</span>
            <textarea data-k="note" rows="2" maxlength="300" placeholder="For example: the door is locked, 2 people here"></textarea></label>
          ${this.error ? `<div class="cc-error" role="alert">${esc(this.error)}</div>` : ''}
          <p class="cc-q">Send this to responders?</p>
          <button class="cc-big primary" data-act="send" ${this.sending ? 'disabled' : ''}>${this.sending ? 'Sending…' : 'Send'}</button>
          <button class="cc-big alt" data-act="back">Change</button>`;
        break;
      }
      case 'sent': {
        const c = this.state?.caller ?? null;
        const w = this.where(c);
        const byDispatch = c && c.source !== 'caller';
        body.innerHTML = `
          <div class="cc-done">
            <div class="cc-check" aria-hidden="true">✓</div>
            <h1>Responders can see where you are.</h1>
            ${
              w.head
                ? `<div class="cc-sent-where"><b>${esc(w.head)}</b>${w.sub ? `<span>${esc(w.sub)}</span>` : ''}</div>
                   <div class="cc-sent-time">${byDispatch ? 'Updated by dispatch' : 'Sent'} ${esc(ago(c?.at))}</div>`
                : ''
            }
          </div>
          <p class="cc-lead">If you can, stay on the phone with the dispatcher. If you move, tell us here.</p>
          <button class="cc-big" data-act="moved">I moved</button>`;
        break;
      }
      case 'closed':
        body.innerHTML = `
          <div class="cc-done closed">
            <h1>This call has ended.</h1>
            <p class="cc-lead">Thank you. You can close this page.</p>
          </div>`;
        break;
    }
  }
}
