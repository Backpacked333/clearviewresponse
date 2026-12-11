import { bbox, computeWalls, dist, labelPoint, spanAt, stairPolygon, type BBox, type WallPiece } from './geometry';
import { CALLER_COLOR, STATUS_COLORS, STATUS_LABELS } from './incident';
import type { Building, Floor, IncidentState, Point, Room, Stair } from './types';

const NS = 'http://www.w3.org/2000/svg';
const LOW_CONF = 0.5;
const MARKER_COLORS: Record<string, string> = { victim: '#ec4899', hazard: '#f97316', crew: '#60a5fa', note: '#e2e8f0' };
let uid = 0;

export interface Plan2DOptions {
  /** Caller view: no statuses, hazards or entries; bigger labels; fit to the floor shown. */
  simple?: boolean;
  onRoomClick?: (roomId: string) => void;
}

const P = (p: Point) => `${p[0].toFixed(3)},${(-p[1]).toFixed(3)}`;

function esc(s: string): string {
  return s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!);
}

function short(label: string): string {
  return label.replace(/\s*\([^)]*\)\s*/g, ' ').trim();
}

/** Split a label in two lines at the space closest to the middle. */
function split(label: string): string[] {
  const spaces = [...label.matchAll(/ /g)].map((m) => m.index!);
  if (!spaces.length) return [label];
  const mid = label.length / 2;
  const at = spaces.reduce((b, i) => (Math.abs(i - mid) < Math.abs(b - mid) ? i : b), spaces[0]);
  return [label.slice(0, at), label.slice(at + 1)];
}

/** Room-by-room SVG floor plan. The street (front of the house) is at the bottom. */
export class Plan2D {
  readonly el: HTMLDivElement;
  private svg: SVGSVGElement;
  private floorId: string;
  private incident: IncidentState | null = null;
  private selected: string | null = null;
  private walls = new Map<string, WallPiece[]>();
  private readonly id = `p${++uid}`;
  private readonly all: BBox;

  constructor(
    container: HTMLElement,
    private readonly building: Building,
    private readonly opts: Plan2DOptions = {},
  ) {
    this.el = document.createElement('div');
    this.el.className = `cv-plan${opts.simple ? ' simple' : ''}`;
    this.svg = document.createElementNS(NS, 'svg');
    this.svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
    this.el.appendChild(this.svg);
    container.appendChild(this.el);
    this.all = bbox(building.floors.flatMap((f) => f.rooms.flatMap((r) => r.polygon)));
    const ground = [...building.floors].sort((a, b) => Math.abs(a.level) - Math.abs(b.level))[0];
    this.floorId = ground?.id ?? '';
    this.svg.addEventListener('click', (e) => {
      const t = (e.target as Element).closest('[data-room]');
      if (t) this.opts.onRoomClick?.(t.getAttribute('data-room')!);
    });
    this.render();
  }

  get floor(): Floor | undefined {
    return this.building.floors.find((f) => f.id === this.floorId);
  }

  setFloor(id: string): void {
    this.floorId = id;
    this.render();
  }

  setIncident(state: IncidentState | null): void {
    this.incident = state;
    this.render();
  }

  setSelected(id: string | null): void {
    this.selected = id;
    this.render();
  }

  destroy(): void {
    this.el.remove();
  }

  private wallsOf(floor: Floor): WallPiece[] {
    let w = this.walls.get(floor.id);
    if (!w) {
      w = computeWalls(floor, this.stairsOn(floor));
      this.walls.set(floor.id, w);
    }
    return w;
  }

  private stairsOn(floor: Floor): Stair[] {
    return this.building.stairs.filter((s) => s.from_floor === floor.id || s.to_floor === floor.id);
  }

  private render(): void {
    const floor = this.floor;
    if (!floor) {
      this.svg.innerHTML = '';
      return;
    }
    const simple = !!this.opts.simple;
    const b = simple ? bbox(floor.rooms.flatMap((r) => r.polygon)) : this.all;
    const m = simple ? 0.5 : 1.1;
    const street = simple ? 1.1 : 1.5;
    const vb = [b.x0 - m, -(b.y1 + m), b.x1 - b.x0 + 2 * m, b.y1 - b.y0 + 2 * m + street];
    this.svg.setAttribute('viewBox', vb.map((v) => v.toFixed(2)).join(' '));
    const id = this.id;
    const out: string[] = [];

    out.push(
      `<defs><pattern id="${id}-hatch" patternUnits="userSpaceOnUse" width="0.36" height="0.36" patternTransform="rotate(45)">` +
        `<rect width="0.36" height="0.36" fill="transparent"/><line x1="0" y1="0" x2="0" y2="0.36" stroke="rgba(2,6,23,0.55)" stroke-width="0.12"/></pattern>` +
        `<marker id="${id}-arrow" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">` +
        `<path d="M0,0 L10,5 L0,10 z" fill="#fde68a"/></marker></defs>`,
    );

    // Street / front of the house.
    const sy = -(b.y0 - m * 0.55);
    out.push(
      `<line class="street" x1="${(vb[0] + 0.3).toFixed(2)}" y1="${sy.toFixed(2)}" x2="${(vb[0] + vb[2] - 0.3).toFixed(2)}" y2="${sy.toFixed(2)}"/>` +
        `<text class="street-label" x="${((b.x0 + b.x1) / 2).toFixed(2)}" y="${(sy + (simple ? 0.62 : 0.72)).toFixed(2)}" font-size="${simple ? 0.42 : 0.42}">${
          simple ? 'FRONT OF HOUSE · STREET SIDE' : 'FRONT · STREET'
        }</text>`,
    );

    // Room fills.
    for (const room of floor.rooms) {
      const st = this.incident?.rooms?.[room.id]?.status ?? 'unsearched';
      const low = room.confidence < LOW_CONF;
      const fill = simple ? (room.id === this.selected ? '#0e7490' : '#1c2a44') : STATUS_COLORS[st];
      const op = simple ? 1 : st === 'unsearched' ? 0.3 : 0.62;
      out.push(
        `<polygon class="room" data-room="${esc(room.id)}" points="${room.polygon.map(P).join(' ')}" fill="${fill}" fill-opacity="${op}"><title>${esc(room.label)}</title></polygon>`,
      );
      if (low) {
        out.push(`<polygon class="hatch" points="${room.polygon.map(P).join(' ')}" fill="url(#${id}-hatch)"/>`);
        out.push(`<polygon class="low-outline" points="${room.polygon.map(P).join(' ')}"/>`);
      }
    }

    // Stairs (stacked flights sharing a footprint are drawn once).
    const drawn = new Map<string, { s: Stair; up: boolean; dn: boolean }>();
    for (const s of this.stairsOn(floor)) {
      const k = [s.start, s.end].map((p) => p.map((v) => v.toFixed(2)).join(',')).sort().join('|');
      const e = drawn.get(k) ?? { s, up: false, dn: false };
      if (s.from_floor === floor.id) {
        e.up = true;
        e.s = s;
      } else e.dn = true;
      drawn.set(k, e);
    }
    for (const { s, up, dn } of drawn.values()) out.push(this.stairSvg(s, up, dn));

    // Walls: solid where there is no door; windows as thin double lines; sliding and garage doors dashed.
    const conf = new Map(floor.rooms.map((r) => [r.id, r.confidence]));
    for (const piece of this.wallsOf(floor)) {
      const lowWall = Math.min(...piece.rooms.map((r) => conf.get(r) ?? 1)) < LOW_CONF;
      const thick = piece.exterior ? 0.22 : 0.12;
      const L = piece.length;
      const ux = (piece.b[0] - piece.a[0]) / L;
      const uy = (piece.b[1] - piece.a[1]) / L;
      const at = (t: number, off = 0): Point => [piece.a[0] + ux * t - uy * off, piece.a[1] + uy * t + ux * off];
      const solid: [number, number][] = [];
      let cur = 0;
      for (const o of piece.openings) {
        if (o.t0 > cur + 0.01) solid.push([cur, o.t0]);
        const t0 = Math.max(o.t0, cur);
        if (o.t1 > t0) {
          if (o.type === 'window') {
            for (const off of [-thick * 0.38, thick * 0.38])
              out.push(`<line class="window" x1="${at(t0, off)[0]}" y1="${-at(t0, off)[1]}" x2="${at(o.t1, off)[0]}" y2="${-at(o.t1, off)[1]}"/>`);
            out.push(`<line class="window-mid" x1="${at(t0)[0]}" y1="${-at(t0)[1]}" x2="${at(o.t1)[0]}" y2="${-at(o.t1)[1]}"/>`);
          } else if (o.type === 'sliding_door' || o.type === 'garage_door') {
            out.push(`<line class="slider" x1="${at(t0)[0]}" y1="${-at(t0)[1]}" x2="${at(o.t1)[0]}" y2="${-at(o.t1)[1]}"/>`);
          }
        }
        cur = Math.max(cur, o.t1);
      }
      if (L > cur + 0.01) solid.push([cur, L]);
      for (const [t0, t1] of solid) {
        const e0 = t0 < 0.01 ? -thick / 2 : 0;
        const e1 = t1 > L - 0.01 ? thick / 2 : 0;
        const p = at(t0 + e0);
        const q = at(t1 + e1);
        out.push(
          `<line class="wall${piece.exterior ? ' ext' : ''}${lowWall ? ' low' : ''}" x1="${p[0].toFixed(3)}" y1="${(-p[1]).toFixed(3)}" x2="${q[0].toFixed(3)}" y2="${(-q[1]).toFixed(3)}" stroke-width="${thick}"/>`,
        );
      }
    }

    if (!simple) {
      // Entry points, hazards and live markers.
      const c: Point = [(b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2];
      for (const e of this.building.entries ?? []) {
        if (e.floor !== floor.id) continue;
        const dx = e.position[0] - c[0];
        const dy = e.position[1] - c[1];
        const horiz = Math.abs(dx) / (b.x1 - b.x0) > Math.abs(dy) / (b.y1 - b.y0);
        const lp: Point = horiz ? [e.position[0] + Math.sign(dx) * 0.45, e.position[1]] : [e.position[0], e.position[1] + Math.sign(dy) * 0.6];
        const anchor = horiz ? (dx > 0 ? 'start' : 'end') : 'middle';
        out.push(
          `<g class="entry"><circle cx="${e.position[0]}" cy="${-e.position[1]}" r="0.24"/>` +
            `<text x="${lp[0].toFixed(2)}" y="${(-lp[1] + 0.14).toFixed(2)}" text-anchor="${anchor}" font-size="0.36">${esc(short(e.label))}</text></g>`,
        );
      }
      for (const hz of this.building.hazards ?? []) {
        if (hz.floor !== floor.id || !hz.position) continue;
        const [x, y] = hz.position;
        out.push(
          `<g class="hazard"><path d="M${x},${-y - 0.32} L${x + 0.32},${-y} L${x},${-y + 0.32} L${x - 0.32},${-y} z"/>` +
            `<text class="bang" x="${x}" y="${-y + 0.13}" font-size="0.36">!</text>` +
            `<text x="${x + 0.45}" y="${-y + 0.13}" font-size="0.34">${esc(short(hz.label))}</text></g>`,
        );
      }
      for (const mk of this.incident?.markers ?? []) {
        if (mk.floor_id !== floor.id) continue;
        const [x, y] = mk.position;
        out.push(
          `<g class="marker"><circle cx="${x}" cy="${-y}" r="0.26" fill="${MARKER_COLORS[mk.type] ?? '#e2e8f0'}"/>` +
            `<text x="${x + 0.4}" y="${-y + 0.12}" font-size="0.32">${esc(mk.label ? `${mk.type}: ${mk.label}` : mk.type)}</text></g>`,
        );
      }
    }

    if (this.selected && !simple) {
      const r = floor.rooms.find((x) => x.id === this.selected);
      if (r) out.push(`<polygon class="selected" points="${r.polygon.map(P).join(' ')}"/>`);
    }

    // Labels, and the caller beacon.
    const caller = this.incident?.caller;
    const callerRoom = caller?.state === 'in_room' ? caller.room_id : null;
    for (const room of floor.rooms) out.push(this.labelSvg(room, room.id === callerRoom && !simple));
    if (callerRoom && !simple) {
      const r = floor.rooms.find((x) => x.id === callerRoom);
      if (r) out.push(this.callerSvg(r));
    }

    this.svg.innerHTML = out.join('');
  }

  private stairSvg(s: Stair, up: boolean, dn: boolean): string {
    const poly = stairPolygon(s);
    const L = dist(s.start, s.end);
    const ux = (s.end[0] - s.start[0]) / L;
    const uy = (s.end[1] - s.start[1]) / L;
    const nx = -uy * (s.width / 2);
    const ny = ux * (s.width / 2);
    const parts = [`<g class="stair"><polygon points="${poly.map(P).join(' ')}"/>`];
    const n = Math.max(3, Math.round(L / 0.28));
    for (let i = 1; i < n; i++) {
      const t = (i / n) * L;
      const cx = s.start[0] + ux * t;
      const cy = s.start[1] + uy * t;
      parts.push(`<line class="tread" x1="${cx + nx}" y1="${-(cy + ny)}" x2="${cx - nx}" y2="${-(cy - ny)}"/>`);
    }
    // Arrow points the way you walk to go up (or down when the flight only arrives here).
    const [a, z] = up ? [s.start, s.end] : [s.end, s.start];
    const inset = 0.25;
    const ax = a[0] + (z[0] - a[0]) * (inset / L);
    const ay = a[1] + (z[1] - a[1]) * (inset / L);
    const zx = z[0] - (z[0] - a[0]) * (inset / L);
    const zy = z[1] - (z[1] - a[1]) * (inset / L);
    parts.push(`<line class="stair-arrow" x1="${ax}" y1="${-ay}" x2="${zx}" y2="${-zy}" marker-end="url(#${this.id}-arrow)"/>`);
    const label = up && dn ? 'UP / DN' : up ? 'UP' : 'DN';
    const mx = (s.start[0] + s.end[0]) / 2;
    const my = (s.start[1] + s.end[1]) / 2;
    // Read along the flight when it is longer than it is wide.
    let deg = (Math.atan2(-uy, ux) * 180) / Math.PI;
    if (deg > 90) deg -= 180;
    if (deg < -90) deg += 180;
    const fs = Math.min(0.42, (L * 0.8) / (label.length * 0.62));
    parts.push(
      `<text class="stair-label" transform="translate(${mx} ${-my}) rotate(${deg.toFixed(1)})" x="0" y="${(fs * 0.35).toFixed(2)}" font-size="${fs.toFixed(2)}">${label}</text></g>`,
    );
    return parts.join('');
  }

  private labelSvg(room: Room, shiftForCaller: boolean): string {
    const simple = !!this.opts.simple;
    const lp = labelPoint(room.polygon);
    const avail = spanAt(room.polygon, lp) * 0.86;
    const rb = bbox(room.polygon);
    const tall = rb.y1 - rb.y0;
    const base = simple ? 0.62 : 0.44;
    const text = (room.confidence < LOW_CONF && !simple ? '≈ ' : '') + room.label;
    const width = (s: string) => s.length * 0.56;
    let lines = [text];
    let fs = Math.min(base, avail / width(text));
    if (fs < base * 0.8 && text.includes(' ')) {
      const two = split(text);
      const fs2 = Math.min(base, avail / Math.max(...two.map(width)));
      if (fs2 > fs * 1.15) {
        lines = two;
        fs = fs2;
      }
    }
    fs = Math.max(0.2, Math.min(fs, (tall * 0.7) / (lines.length * 1.15)));
    const st = this.incident?.rooms?.[room.id]?.status ?? 'unsearched';
    const chip = !simple && st !== 'unsearched';
    const lineH = fs * 1.12;
    const chipH = 0.36;
    const blockH = lines.length * lineH + (chip ? chipH + 0.08 : 0);
    let cy = -lp[1] - blockH / 2 + fs * 0.82;
    if (shiftForCaller) cy -= Math.min(0.75, tall * 0.18);
    const parts = [`<g class="label${room.confidence < LOW_CONF ? ' low' : ''}" data-room="${esc(room.id)}">`];
    for (const line of lines) {
      parts.push(`<text x="${lp[0].toFixed(2)}" y="${cy.toFixed(2)}" font-size="${fs.toFixed(2)}">${esc(line)}</text>`);
      cy += lineH;
    }
    if (chip) {
      const t = STATUS_LABELS[st].toUpperCase();
      const w = Math.min(avail + 0.2, t.length * 0.2 + 0.3);
      const y = cy - fs * 0.82 + 0.06;
      parts.push(
        `<rect class="chip" x="${(lp[0] - w / 2).toFixed(2)}" y="${y.toFixed(2)}" width="${w.toFixed(2)}" height="${chipH}" rx="0.18" fill="${STATUS_COLORS[st]}"/>` +
          `<text class="chip-text" x="${lp[0].toFixed(2)}" y="${(y + chipH * 0.72).toFixed(2)}" font-size="0.24" textLength="${Math.max(0.2, w - 0.24).toFixed(2)}" lengthAdjust="spacingAndGlyphs">${esc(t)}</text>`,
      );
    }
    parts.push('</g>');
    return parts.join('');
  }

  private callerSvg(room: Room): string {
    const lp = labelPoint(room.polygon);
    const rb = bbox(room.polygon);
    const tall = rb.y1 - rb.y0;
    const x = lp[0];
    const y = -lp[1] + Math.min(0.85, tall * 0.2);
    return (
      `<g class="caller" pointer-events="none">` +
      `<circle cx="${x}" cy="${y}" r="0.5" fill="none" stroke="${CALLER_COLOR}" stroke-width="0.1">` +
      `<animate attributeName="r" values="0.35;1.5" dur="1.6s" repeatCount="indefinite"/>` +
      `<animate attributeName="opacity" values="0.95;0" dur="1.6s" repeatCount="indefinite"/></circle>` +
      `<circle cx="${x}" cy="${y}" r="0.3" fill="${CALLER_COLOR}" stroke="#083344" stroke-width="0.06"/>` +
      `<text class="caller-text" x="${x}" y="${y + 0.75}" font-size="0.34">CALLER</text></g>`
    );
  }
}
