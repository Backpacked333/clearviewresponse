import { bbox, computeWalls, dist, labelPoint, pointInPolygon, spanAt, stairPolygon, type BBox, type WallPiece } from './geometry';
import { CALLER_COLOR, STATUS_COLORS, STATUS_LABELS } from './incident';
import type { Building, Floor, IncidentState, Point, Room, Stair } from './types';

const NS = 'http://www.w3.org/2000/svg';
const LOW_CONF = 0.5;
const MARKER_COLORS: Record<string, string> = { victim: '#ec4899', hazard: '#f97316', crew: '#60a5fa', note: '#e2e8f0' };
const CHAR_W = 0.58; // average glyph width of the bold UI font, in em
let uid = 0;

export interface Plan2DOptions {
  /** Caller view: no statuses, hazards or entries; bigger labels. */
  simple?: boolean;
  /** 'floor' fits the floor shown; 'building' keeps every floor at the same scale and position. */
  fit?: 'floor' | 'building';
  /** Small multiples: icons only for entries, hazards and markers. */
  compact?: boolean;
  onRoomClick?: (roomId: string) => void;
}

/** A box in SVG coordinates (x right, y down = toward the street). */
type Box = { x0: number; y0: number; x1: number; y1: number };

const P = (p: Point) => `${p[0].toFixed(3)},${(-p[1]).toFixed(3)}`;
const f2 = (v: number) => v.toFixed(2);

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

const overlap = (a: Box, b: Box) => Math.max(0, Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0)) * Math.max(0, Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0));
const boxAt = (cx: number, cy: number, w: number, h: number): Box => ({ x0: cx - w / 2, y0: cy - h / 2, x1: cx + w / 2, y1: cy + h / 2 });

interface LabelLayout {
  lines: string[];
  fs: number;
  chip: string | null;
  w: number;
  h: number;
}

/** Room-by-room SVG floor plan. The street (front of the house) is at the bottom. */
export class Plan2D {
  readonly el: HTMLDivElement;
  private svg: SVGSVGElement;
  private floorId: string;
  private incident: IncidentState | null = null;
  private selected: string | null = null;
  private walls = new Map<string, WallPiece[]>();
  private ppm = 36;
  private readonly id = `p${++uid}`;
  private readonly all: BBox;
  private ro: ResizeObserver;
  private size = { w: 0, h: 0 };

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
    // Text for entries and hazards is sized in screen pixels, so re-render when the plan is resized.
    this.ro = new ResizeObserver(() => {
      const r = this.el.getBoundingClientRect();
      if (r.width < 10 || r.height < 10) return;
      if (Math.abs(r.width - this.size.w) / (this.size.w || 1) > 0.08 || Math.abs(r.height - this.size.h) / (this.size.h || 1) > 0.08) this.render();
    });
    this.ro.observe(this.el);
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
    this.ro.disconnect();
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
    const compact = !!this.opts.compact;
    const b = this.opts.fit === 'building' ? this.all : bbox(floor.rooms.flatMap((r) => r.polygon));
    const m = simple ? 0.5 : compact ? 1.0 : 1.4;
    const street = simple ? 1.1 : 1.5;
    const vb = { x: b.x0 - m, y: -(b.y1 + m), w: b.x1 - b.x0 + 2 * m, h: b.y1 - b.y0 + 2 * m + street };
    this.svg.setAttribute('viewBox', [vb.x, vb.y, vb.w, vb.h].map(f2).join(' '));
    const view: Box = { x0: vb.x, y0: vb.y, x1: vb.x + vb.w, y1: vb.y + vb.h };
    // Pixels per meter once laid out (a typical value before that).
    const rect = this.el.getBoundingClientRect();
    if (rect.width >= 10 && rect.height >= 10) this.size = { w: rect.width, h: rect.height };
    this.ppm = rect.width >= 10 && rect.height >= 10 ? Math.min(rect.width / vb.w, rect.height / vb.h) : 36;
    const px = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, n / this.ppm));
    const id = this.id;
    const out: string[] = [];
    const placed: Box[] = [];

    out.push(
      `<defs><pattern id="${id}-hatch" patternUnits="userSpaceOnUse" width="0.36" height="0.36" patternTransform="rotate(45)">` +
        `<line x1="0" y1="0" x2="0" y2="0.36" stroke="rgba(2,6,23,0.55)" stroke-width="0.12"/></pattern>` +
        `<marker id="${id}-arrow" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">` +
        `<path d="M0,0 L10,5 L0,10 z" fill="#fde68a"/></marker></defs>`,
    );

    // Street / front of the house.
    const sy = -(b.y0 - m * 0.55);
    const sfs = simple ? 0.42 : px(12, 0.26, 0.42);
    out.push(
      `<line class="street" x1="${f2(view.x0 + 0.3)}" y1="${f2(sy)}" x2="${f2(view.x1 - 0.3)}" y2="${f2(sy)}"/>` +
        `<text class="street-label" x="${f2((b.x0 + b.x1) / 2)}" y="${f2(sy + sfs * 1.6)}" font-size="${sfs}">${
          simple ? 'FRONT OF HOUSE · STREET SIDE' : 'FRONT · STREET'
        }</text>`,
    );

    // Room fills.
    for (const room of floor.rooms) {
      const st = this.incident?.rooms?.[room.id]?.status ?? 'unsearched';
      const low = room.confidence < LOW_CONF;
      const fill = simple ? (room.id === this.selected ? '#0e7490' : '#1c2a44') : STATUS_COLORS[st];
      const op = simple ? 1 : st === 'unsearched' ? 0.3 : 0.62;
      const pts = room.polygon.map(P).join(' ');
      out.push(`<polygon class="room" data-room="${esc(room.id)}" points="${pts}" fill="${fill}" fill-opacity="${op}"><title>${esc(room.label)}</title></polygon>`);
      if (low) out.push(`<polygon class="hatch" points="${pts}" fill="url(#${id}-hatch)"/><polygon class="low-outline" points="${pts}"/>`);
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
    for (const { s, up, dn } of drawn.values()) {
      out.push(this.stairSvg(s, up, dn));
      const sb = bbox(stairPolygon(s));
      placed.push({ x0: sb.x0, y0: -sb.y1, x1: sb.x1, y1: -sb.y0 });
    }

    out.push(this.wallsSvg(floor));

    // Icons for entry points, hazards and live markers (their text is placed after the room labels).
    type Tag = { x: number; y: number; text: string; cls: string; fs: number; prefer: 'out' | 'right' };
    const tags: Tag[] = [];
    if (!simple) {
      for (const e of this.building.entries ?? []) {
        if (e.floor !== floor.id) continue;
        const [x, y] = [e.position[0], -e.position[1]];
        out.push(`<g class="entry"><circle cx="${f2(x)}" cy="${f2(y)}" r="0.24"/></g>`);
        placed.push(boxAt(x, y, 0.56, 0.56));
        tags.push({ x, y, text: short(e.label), cls: 'entry', fs: px(12.5, 0.2, 0.36), prefer: 'out' });
      }
      for (const hz of this.building.hazards ?? []) {
        if (hz.floor !== floor.id || !hz.position) continue;
        const [x, y] = [hz.position[0], -hz.position[1]];
        out.push(
          `<g class="hazard"><path d="M${f2(x)},${f2(y - 0.32)} L${f2(x + 0.32)},${f2(y)} L${f2(x)},${f2(y + 0.32)} L${f2(x - 0.32)},${f2(y)} z"/>` +
            `<text class="bang" x="${f2(x)}" y="${f2(y + 0.13)}" font-size="0.36">!</text></g>`,
        );
        placed.push(boxAt(x, y, 0.7, 0.7));
        tags.push({ x, y, text: short(hz.label), cls: 'hazard', fs: px(12.5, 0.2, 0.36), prefer: 'right' });
      }
      for (const mk of this.incident?.markers ?? []) {
        if (mk.floor_id !== floor.id) continue;
        const [x, y] = [mk.position[0], -mk.position[1]];
        out.push(`<g class="marker"><circle cx="${f2(x)}" cy="${f2(y)}" r="0.26" fill="${MARKER_COLORS[mk.type] ?? '#e2e8f0'}"/></g>`);
        placed.push(boxAt(x, y, 0.6, 0.6));
        tags.push({ x, y, text: mk.label ? `${mk.type}: ${mk.label}` : mk.type, cls: 'marker', fs: px(12, 0.2, 0.34), prefer: 'right' });
      }
    }

    if (this.selected && !simple) {
      const r = floor.rooms.find((x) => x.id === this.selected);
      if (r) out.push(`<polygon class="selected" points="${r.polygon.map(P).join(' ')}"/>`);
    }

    // The caller beacon sits at the room's label point; the room's label moves out of its way.
    const caller = this.incident?.caller;
    const callerRoom = !simple && caller?.state === 'in_room' ? floor.rooms.find((r) => r.id === caller.room_id) : undefined;
    let beacon = '';
    if (callerRoom) {
      const [x, y0] = labelPoint(callerRoom.polygon);
      const y = -y0;
      beacon =
        `<g class="caller" pointer-events="none">` +
        `<circle cx="${f2(x)}" cy="${f2(y)}" r="0.5" fill="none" stroke="${CALLER_COLOR}" stroke-width="0.1">` +
        `<animate attributeName="r" values="0.35;1.5" dur="1.6s" repeatCount="indefinite"/>` +
        `<animate attributeName="opacity" values="0.95;0" dur="1.6s" repeatCount="indefinite"/></circle>` +
        `<circle cx="${f2(x)}" cy="${f2(y)}" r="0.3" fill="${CALLER_COLOR}" stroke="#083344" stroke-width="0.06"/>` +
        `<text class="caller-text" x="${f2(x)}" y="${f2(y + 0.78)}" font-size="0.34">CALLER</text></g>`;
      placed.push({ x0: x - 0.75, y0: y - 0.45, x1: x + 0.75, y1: y + 0.9 });
    }

    // Room labels: at the label point if free, otherwise nudged inside the room.
    for (const room of floor.rooms) {
      const lay = this.layout(room);
      const [lx, ly] = labelPoint(room.polygon);
      const steps: [number, number][] = [[0, 0]];
      for (const d of [0.45, 0.9, 1.35, 1.8]) steps.push([0, d], [0, -d], [d, 0], [-d, 0], [d, d], [-d, d], [d, -d], [-d, -d]);
      let best: Box | null = null;
      let bestCost = Infinity;
      for (const [dx, dy] of steps) {
        const cx = lx + dx;
        const cy = -ly + dy;
        const bx = boxAt(cx, cy, lay.w, lay.h);
        const inside = [
          [bx.x0, bx.y0],
          [bx.x1, bx.y0],
          [bx.x0, bx.y1],
          [bx.x1, bx.y1],
          [cx, cy],
        ].every(([x, y]) => pointInPolygon([x, -y], room.polygon));
        if (!inside && (dx || dy)) continue;
        const cost = placed.reduce((s, p) => s + overlap(bx, p), 0) + Math.hypot(dx, dy) * 0.02;
        if (cost < bestCost) {
          best = bx;
          bestCost = cost;
        }
        if (cost < 0.05) break;
      }
      const bx = best ?? boxAt(lx, -ly, lay.w, lay.h);
      placed.push(bx);
      out.push(this.labelSvg(room, lay, (bx.x0 + bx.x1) / 2, (bx.y0 + bx.y1) / 2));
    }

    // Text for entries, hazards and markers: the free side first, never over a room name if avoidable.
    if (!compact) {
      const c = { x: (b.x0 + b.x1) / 2, y: -(b.y0 + b.y1) / 2 };
      for (const t of tags) {
        const w = t.text.length * t.fs * CHAR_W;
        const h = t.fs * 1.25;
        const gap = 0.42;
        const right = { box: { x0: t.x + gap, y0: t.y - h / 2, x1: t.x + gap + w, y1: t.y + h / 2 }, anchor: 'start' };
        const left = { box: { x0: t.x - gap - w, y0: t.y - h / 2, x1: t.x - gap, y1: t.y + h / 2 }, anchor: 'end' };
        const below = { box: boxAt(t.x, t.y + gap + h / 2, w, h), anchor: 'middle' };
        const above = { box: boxAt(t.x, t.y - gap - h / 2, w, h), anchor: 'middle' };
        let order = [right, left, below, above];
        if (t.prefer === 'out') {
          const dx = t.x - c.x;
          const dy = t.y - c.y;
          const horiz = Math.abs(dx) / (b.x1 - b.x0) > Math.abs(dy) / (b.y1 - b.y0);
          const first = horiz ? (dx > 0 ? right : left) : dy > 0 ? below : above;
          order = [first, ...order.filter((o) => o !== first)];
        }
        let pick = order[0];
        let pickCost = Infinity;
        for (const o of order) {
          const outside = Math.max(0, view.x0 - o.box.x0) + Math.max(0, o.box.x1 - view.x1) + Math.max(0, view.y0 - o.box.y0) + Math.max(0, o.box.y1 - view.y1);
          const cost = placed.reduce((s, p) => s + overlap(o.box, p), 0) + outside * 10;
          if (cost < pickCost - 1e-6) {
            pick = o;
            pickCost = cost;
          }
          if (cost === 0) break;
        }
        placed.push(pick.box);
        const tx = pick.anchor === 'start' ? pick.box.x0 : pick.anchor === 'end' ? pick.box.x1 : (pick.box.x0 + pick.box.x1) / 2;
        const ty = (pick.box.y0 + pick.box.y1) / 2 + t.fs * 0.36;
        out.push(`<text class="tag ${t.cls}" x="${f2(tx)}" y="${f2(ty)}" text-anchor="${pick.anchor}" font-size="${t.fs}">${esc(t.text)}</text>`);
      }
    }

    out.push(beacon);
    this.svg.innerHTML = out.join('');
  }

  private wallsSvg(floor: Floor): string {
    // Solid where there is no door; windows as thin double lines; sliding and garage doors dashed.
    const out: string[] = [];
    const conf = new Map(floor.rooms.map((r) => [r.id, r.confidence]));
    for (const piece of this.wallsOf(floor)) {
      const lowWall = Math.min(...piece.rooms.map((r) => conf.get(r) ?? 1)) < LOW_CONF;
      const thick = piece.exterior ? 0.22 : 0.12;
      const L = piece.length;
      const ux = (piece.b[0] - piece.a[0]) / L;
      const uy = (piece.b[1] - piece.a[1]) / L;
      const at = (t: number, off = 0): Point => [piece.a[0] + ux * t - uy * off, piece.a[1] + uy * t + ux * off];
      const line = (cls: string, p: Point, q: Point, extra = '') =>
        `<line class="${cls}" x1="${p[0].toFixed(3)}" y1="${(-p[1]).toFixed(3)}" x2="${q[0].toFixed(3)}" y2="${(-q[1]).toFixed(3)}"${extra}/>`;
      const solid: [number, number][] = [];
      let cur = 0;
      for (const o of piece.openings) {
        if (o.t0 > cur + 0.01) solid.push([cur, o.t0]);
        const t0 = Math.max(o.t0, cur);
        if (o.t1 > t0) {
          if (o.type === 'window') {
            for (const off of [-thick * 0.38, thick * 0.38]) out.push(line('window', at(t0, off), at(o.t1, off)));
            out.push(line('window-mid', at(t0), at(o.t1)));
          } else if (o.type === 'sliding_door' || o.type === 'garage_door') out.push(line('slider', at(t0), at(o.t1)));
        }
        cur = Math.max(cur, o.t1);
      }
      if (L > cur + 0.01) solid.push([cur, L]);
      for (const [t0, t1] of solid) {
        const e0 = t0 < 0.01 ? -thick / 2 : 0;
        const e1 = t1 > L - 0.01 ? thick / 2 : 0;
        out.push(line(`wall${piece.exterior ? ' ext' : ''}${lowWall ? ' low' : ''}`, at(t0 + e0), at(t1 + e1), ` stroke-width="${thick}"`));
      }
    }
    return out.join('');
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
      parts.push(`<line class="tread" x1="${f2(cx + nx)}" y1="${f2(-(cy + ny))}" x2="${f2(cx - nx)}" y2="${f2(-(cy - ny))}"/>`);
    }
    // The arrow points the way you walk to go up (or down, when the flight only arrives on this floor).
    const [a, z] = up ? [s.start, s.end] : [s.end, s.start];
    const k = 0.25 / L;
    parts.push(
      `<line class="stair-arrow" x1="${f2(a[0] + (z[0] - a[0]) * k)}" y1="${f2(-(a[1] + (z[1] - a[1]) * k))}" x2="${f2(z[0] - (z[0] - a[0]) * k)}" y2="${f2(
        -(z[1] - (z[1] - a[1]) * k),
      )}" marker-end="url(#${this.id}-arrow)"/>`,
    );
    const label = up && dn ? 'UP / DN' : up ? 'UP' : 'DN';
    const mx = (s.start[0] + s.end[0]) / 2;
    const my = (s.start[1] + s.end[1]) / 2;
    let deg = (Math.atan2(-uy, ux) * 180) / Math.PI; // read along the flight
    if (deg > 90) deg -= 180;
    if (deg < -90) deg += 180;
    const fs = Math.min(0.42, (L * 0.8) / (label.length * 0.62));
    parts.push(
      `<text class="stair-label" transform="translate(${f2(mx)} ${f2(-my)}) rotate(${deg.toFixed(1)})" x="0" y="${f2(fs * 0.35)}" font-size="${f2(fs)}">${label}</text></g>`,
    );
    return parts.join('');
  }

  /** Font size, line breaks and block size of a room's label, fitted to the room. */
  private layout(room: Room): LabelLayout {
    const simple = !!this.opts.simple;
    const lp = labelPoint(room.polygon);
    const avail = spanAt(room.polygon, lp) * 0.86;
    const rb = bbox(room.polygon);
    const tall = rb.y1 - rb.y0;
    // Fitted to the room, and at most ~19px on screen so big plans don't shout.
    const base = simple ? 0.62 : Math.min(this.opts.compact ? 0.48 : 0.42, 19 / this.ppm);
    const text = (room.confidence < LOW_CONF && !simple ? '≈ ' : '') + room.label;
    const width = (s: string) => s.length * CHAR_W;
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
    const chip = !simple && st !== 'unsearched' ? STATUS_LABELS[st].toUpperCase() : null;
    const w = Math.max(...lines.map((l) => l.length * fs * CHAR_W), chip ? Math.min(avail + 0.2, chip.length * 0.2 + 0.3) : 0);
    const h = lines.length * fs * 1.12 + (chip ? 0.44 : 0);
    return { lines, fs, chip, w, h };
  }

  private labelSvg(room: Room, lay: LabelLayout, cx: number, cy: number): string {
    const { lines, fs, chip } = lay;
    let y = cy - lay.h / 2 + fs * 0.86;
    const parts = [`<g class="label${room.confidence < LOW_CONF ? ' low' : ''}">`];
    for (const line of lines) {
      parts.push(`<text x="${f2(cx)}" y="${f2(y)}" font-size="${f2(fs)}">${esc(line)}</text>`);
      y += fs * 1.12;
    }
    if (chip) {
      const st = this.incident?.rooms?.[room.id]?.status ?? 'unsearched';
      const w = Math.min(lay.w + 0.1, chip.length * 0.2 + 0.3);
      const top = y - fs * 0.86 + 0.06;
      parts.push(
        `<rect class="chip" x="${f2(cx - w / 2)}" y="${f2(top)}" width="${f2(w)}" height="0.36" rx="0.18" fill="${STATUS_COLORS[st]}"/>` +
          `<text class="chip-text" x="${f2(cx)}" y="${f2(top + 0.26)}" font-size="0.24" textLength="${f2(Math.max(0.2, w - 0.24))}" lengthAdjust="spacingAndGlyphs">${esc(
            chip,
          )}</text>`,
      );
    }
    parts.push('</g>');
    return parts.join('');
  }
}
