import type { Floor, OpeningType, Point, Stair } from './types';

export const EPS = 1e-9;

export function signedArea(poly: Point[]): number {
  let s = 0;
  for (let i = 0; i < poly.length; i++) {
    const [x0, y0] = poly[i];
    const [x1, y1] = poly[(i + 1) % poly.length];
    s += x0 * y1 - x1 * y0;
  }
  return s / 2;
}

export const area = (poly: Point[]) => Math.abs(signedArea(poly));

export function centroid(poly: Point[]): Point {
  const a = signedArea(poly);
  if (Math.abs(a) < EPS) {
    const n = poly.length;
    return [poly.reduce((s, p) => s + p[0], 0) / n, poly.reduce((s, p) => s + p[1], 0) / n];
  }
  let cx = 0;
  let cy = 0;
  for (let i = 0; i < poly.length; i++) {
    const [x0, y0] = poly[i];
    const [x1, y1] = poly[(i + 1) % poly.length];
    const c = x0 * y1 - x1 * y0;
    cx += (x0 + x1) * c;
    cy += (y0 + y1) * c;
  }
  return [cx / (6 * a), cy / (6 * a)];
}

export interface BBox {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

export function bbox(points: Iterable<Point>): BBox {
  let x0 = Infinity;
  let y0 = Infinity;
  let x1 = -Infinity;
  let y1 = -Infinity;
  for (const [x, y] of points) {
    x0 = Math.min(x0, x);
    y0 = Math.min(y0, y);
    x1 = Math.max(x1, x);
    y1 = Math.max(y1, y);
  }
  return { x0, y0, x1, y1 };
}

export function pointInPolygon([x, y]: Point, poly: Point[]): boolean {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i];
    const [xj, yj] = poly[j];
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

export const dist = (a: Point, b: Point) => Math.hypot(b[0] - a[0], b[1] - a[1]);
export const lerp = (a: Point, b: Point, t: number): Point => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];

export function pointSegmentDistance(p: Point, a: Point, b: Point): number {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const L2 = dx * dx + dy * dy;
  if (L2 < EPS) return dist(p, a);
  const t = Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2));
  return dist(p, [a[0] + t * dx, a[1] + t * dy]);
}

/**
 * A good place to put a room's label: the centroid when it falls inside the room, otherwise the
 * interior point farthest from the walls (matters for L- and C-shaped halls).
 */
export function labelPoint(poly: Point[]): Point {
  const c = centroid(poly);
  const clearance = (p: Point) => {
    let d = Infinity;
    for (let i = 0; i < poly.length; i++) d = Math.min(d, pointSegmentDistance(p, poly[i], poly[(i + 1) % poly.length]));
    return d;
  };
  if (pointInPolygon(c, poly) && clearance(c) > 0.6) return c;
  const b = bbox(poly);
  const step = Math.max(0.1, Math.min(b.x1 - b.x0, b.y1 - b.y0) / 12);
  let best: Point = c;
  let bestD = pointInPolygon(c, poly) ? clearance(c) : -1;
  for (let y = b.y0 + step / 2; y < b.y1; y += step) {
    for (let x = b.x0 + step / 2; x < b.x1; x += step) {
      const p: Point = [x, y];
      if (!pointInPolygon(p, poly)) continue;
      const d = clearance(p);
      if (d > bestD + 1e-6) {
        best = p;
        bestD = d;
      }
    }
  }
  return best;
}

/** Width of the room around its label point, along x, used to size labels. */
export function spanAt(poly: Point[], p: Point): number {
  const xs: number[] = [];
  for (let i = 0; i < poly.length; i++) {
    const [x0, y0] = poly[i];
    const [x1, y1] = poly[(i + 1) % poly.length];
    if (y0 > p[1] !== y1 > p[1]) xs.push(x0 + ((p[1] - y0) * (x1 - x0)) / (y1 - y0));
  }
  xs.sort((a, b) => a - b);
  for (let i = 0; i + 1 < xs.length; i += 2) if (xs[i] <= p[0] && p[0] <= xs[i + 1]) return xs[i + 1] - xs[i];
  const b = bbox(poly);
  return b.x1 - b.x0;
}

export function stairPolygon(s: Stair): Point[] {
  const [ax, ay] = s.start;
  const [bx, by] = s.end;
  const L = Math.max(dist(s.start, s.end), 1e-6);
  const ux = (bx - ax) / L;
  const uy = (by - ay) / L;
  const nx = (-uy * s.width) / 2;
  const ny = (ux * s.width) / 2;
  return [
    [ax + nx, ay + ny],
    [bx + nx, by + ny],
    [bx - nx, by - ny],
    [ax - nx, ay - ny],
  ];
}

// ------------------------------------------------------------------------------------- walls

export interface WallOpening {
  id: string;
  type: OpeningType;
  /** Distances along the wall piece from `a`, in meters. */
  t0: number;
  t1: number;
}

export interface WallPiece {
  a: Point;
  b: Point;
  length: number;
  rooms: string[];
  /** Outside wall (one room on one side, open air on the other). */
  exterior: boolean;
  /** Wall beside a stairwell or other non-room space on this floor. */
  stairwell: boolean;
  openings: WallOpening[];
}

const key = (p: Point) => `${Math.round(p[0] * 100)},${Math.round(p[1] * 100)}`;

/** Distance along a->b of the projection of p, plus its perpendicular offset. */
function project(a: Point, b: Point, p: Point): { t: number; off: number } {
  const L = dist(a, b);
  const ux = (b[0] - a[0]) / L;
  const uy = (b[1] - a[1]) / L;
  const dx = p[0] - a[0];
  const dy = p[1] - a[1];
  return { t: dx * ux + dy * uy, off: Math.abs(dx * uy - dy * ux) };
}

/**
 * Unique wall pieces of a floor: every room edge, split where other rooms' corners touch it
 * (T-junctions), shared edges merged, then cut by the doors, openings and windows on it.
 */
export function computeWalls(floor: Floor, stairs: Stair[] = []): WallPiece[] {
  const tol = 0.03;
  const vertices: Point[] = [];
  for (const r of floor.rooms) for (const p of r.polygon) vertices.push(p);

  const pieces = new Map<string, { a: Point; b: Point; rooms: Set<string> }>();
  for (const r of floor.rooms) {
    const poly = r.polygon;
    for (let i = 0; i < poly.length; i++) {
      const a = poly[i];
      const b = poly[(i + 1) % poly.length];
      const L = dist(a, b);
      if (L < tol) continue;
      const cuts = [0, L];
      for (const v of vertices) {
        const { t, off } = project(a, b, v);
        if (off < tol && t > tol && t < L - tol) cuts.push(t);
      }
      cuts.sort((x, y) => x - y);
      for (let k = 0; k + 1 < cuts.length; k++) {
        if (cuts[k + 1] - cuts[k] < tol) continue;
        const p = lerp(a, b, cuts[k] / L);
        const q = lerp(a, b, cuts[k + 1] / L);
        const kp = key(p);
        const kq = key(q);
        const id = kp < kq ? `${kp}|${kq}` : `${kq}|${kp}`;
        const existing = pieces.get(id);
        if (existing) existing.rooms.add(r.id);
        else pieces.set(id, { a: kp < kq ? p : q, b: kp < kq ? q : p, rooms: new Set([r.id]) });
      }
    }
  }

  const stairPolys = stairs.map(stairPolygon);
  const out: WallPiece[] = [];
  for (const { a, b, rooms } of pieces.values()) {
    const length = dist(a, b);
    let exterior = false;
    let stairwell = false;
    if (rooms.size === 1) {
      // Probe both sides of the piece; the side not inside the owning room tells what is there.
      const [rid] = rooms;
      const room = floor.rooms.find((r) => r.id === rid)!;
      const m = lerp(a, b, 0.5);
      const nx = -(b[1] - a[1]) / length;
      const ny = (b[0] - a[0]) / length;
      const p1: Point = [m[0] + nx * 0.25, m[1] + ny * 0.25];
      const p2: Point = [m[0] - nx * 0.25, m[1] - ny * 0.25];
      const other = pointInPolygon(p1, room.polygon) ? p2 : p1;
      if (stairPolys.some((sp) => pointInPolygon(other, sp))) stairwell = true;
      else if (!floor.rooms.some((r) => r.id !== rid && pointInPolygon(other, r.polygon))) exterior = true;
    }
    const openings: WallOpening[] = [];
    for (const o of floor.openings) {
      const pa = project(a, b, o.a);
      const pb = project(a, b, o.b);
      if (pa.off > 0.06 || pb.off > 0.06) continue;
      const t0 = Math.max(0, Math.min(pa.t, pb.t));
      const t1 = Math.min(length, Math.max(pa.t, pb.t));
      if (t1 - t0 > 0.05) openings.push({ id: o.id, type: o.type, t0, t1 });
    }
    openings.sort((x, y) => x.t0 - y.t0);
    out.push({ a, b, length, rooms: [...rooms], exterior, stairwell, openings });
  }
  return out;
}

export interface WallSpan {
  t0: number;
  t1: number;
  /** Bottom and top of the solid part, meters above the floor. */
  z0: number;
  z1: number;
  kind: 'wall' | 'glass';
}

export const DOOR_HEAD = 2.05;
export const GARAGE_HEAD = 2.2;
export const SILL = 0.9;
export const WINDOW_HEAD = 2.1;

/** Break a wall piece into solid spans (and glass panes) for a wall of height `h`. */
export function wallSpans(piece: WallPiece, h: number): WallSpan[] {
  const spans: WallSpan[] = [];
  let cur = 0;
  for (const o of piece.openings) {
    if (o.t0 > cur + 0.01) spans.push({ t0: cur, t1: o.t0, z0: 0, z1: h, kind: 'wall' });
    const t0 = Math.max(o.t0, cur);
    const t1 = o.t1;
    if (t1 > t0 + 0.01) {
      if (o.type === 'window') {
        spans.push({ t0, t1, z0: 0, z1: Math.min(SILL, h), kind: 'wall' });
        if (h > SILL) spans.push({ t0, t1, z0: SILL, z1: Math.min(WINDOW_HEAD, h), kind: 'glass' });
        if (h > WINDOW_HEAD + 0.02) spans.push({ t0, t1, z0: WINDOW_HEAD, z1: h, kind: 'wall' });
      } else {
        const head = o.type === 'garage_door' ? GARAGE_HEAD : DOOR_HEAD;
        if (h > head + 0.02) spans.push({ t0, t1, z0: head, z1: h, kind: 'wall' });
      }
    }
    cur = Math.max(cur, t1);
  }
  if (piece.length > cur + 0.01) spans.push({ t0: cur, t1: piece.length, z0: 0, z1: h, kind: 'wall' });
  return spans;
}
