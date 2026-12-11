import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { CSS2DObject, CSS2DRenderer } from 'three/addons/renderers/CSS2DRenderer.js';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
import { bbox, computeWalls, dist, labelPoint, wallSpans, type WallPiece } from './geometry';
import { CALLER_COLOR, STATUS_COLORS, STATUS_LABELS } from './incident';
import type { Building, Floor, IncidentState, Point, Room, RoomStatus } from './types';

export type FloorMode = 'all' | string;

const SLAB = 0.14;
const CUTAWAY_H = 1.1;
const LOW_CONF = 0.5;
const BG = 0x0b1220;
const MARKER_COLORS: Record<string, string> = { victim: '#ec4899', hazard: '#f97316', crew: '#60a5fa', note: '#e2e8f0' };

interface FloorView {
  floor: Floor;
  group: THREE.Group;
  slabs: Map<string, THREE.Mesh>;
  walls: THREE.Group;
  pieces: WallPiece[];
  stairs: THREE.Group;
  extras: THREE.Group;
  marks: THREE.Group;
  labels: Map<string, CSS2DObject>;
  extraLabels: CSS2DObject[];
  tag: CSS2DObject;
  visible: boolean;
  ghost: boolean;
}

const w = (p: Point, h = 0) => new THREE.Vector3(p[0], h, -p[1]);

function esc(s: string): string {
  return s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!);
}

function hatchTexture(): THREE.Texture {
  const c = document.createElement('canvas');
  c.width = c.height = 64;
  const g = c.getContext('2d')!;
  g.fillStyle = '#ffffff';
  g.fillRect(0, 0, 64, 64);
  g.strokeStyle = '#5b6575';
  g.lineWidth = 9;
  for (let i = -64; i <= 128; i += 32) {
    g.beginPath();
    g.moveTo(i, 64);
    g.lineTo(i + 64, 0);
    g.stroke();
  }
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.repeat.set(1.6, 1.6);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

function setBaseOpacity(m: THREE.Material, o: number) {
  m.userData.baseOpacity = o;
  m.opacity = o;
  m.transparent = true;
}

export interface Viewer3DOptions {
  onRoomClick?: (roomId: string) => void;
}

/** Dollhouse view of a building: stacked floors, walls cut for doors and windows, live statuses. */
export class Viewer3D {
  readonly el: HTMLElement;
  private renderer: THREE.WebGLRenderer;
  private labelRenderer: CSS2DRenderer;
  private scene = new THREE.Scene();
  private camera = new THREE.PerspectiveCamera(42, 1, 0.1, 500);
  private controls: OrbitControls;
  private floors: FloorView[] = [];
  private hatch = hatchTexture();
  private mode: FloorMode = 'all';
  private explode = 2.5;
  private cutaway = true;
  private incident: IncidentState | null = null;
  private selected: string | null = null;
  private selection: THREE.LineLoop | null = null;
  private beacon: THREE.Group | null = null;
  private beaconPulse: THREE.Mesh | null = null;
  private raf = 0;
  private ro: ResizeObserver;
  private tween: { p0: THREE.Vector3; t0: THREE.Vector3; p1: THREE.Vector3; t1: THREE.Vector3; start: number; dur: number } | null = null;
  private grid: THREE.GridHelper;
  private street: CSS2DObject;
  private down: { x: number; y: number } | null = null;
  private t0 = performance.now();
  private scratch = new THREE.Vector3();

  constructor(
    container: HTMLElement,
    private readonly building: Building,
    private readonly opts: Viewer3DOptions = {},
  ) {
    this.el = document.createElement('div');
    this.el.className = 'cv-3d';
    container.appendChild(this.el);

    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: 'high-performance' });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setClearColor(BG, 1);
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.el.appendChild(this.renderer.domElement);

    this.labelRenderer = new CSS2DRenderer();
    this.labelRenderer.domElement.className = 'cv-3d-labels';
    this.el.appendChild(this.labelRenderer.domElement);

    this.scene.add(new THREE.HemisphereLight(0xe2e8f0, 0x1e293b, 2.2));
    const sun = new THREE.DirectionalLight(0xffffff, 1.6);
    sun.position.set(12, 30, 18);
    this.scene.add(sun);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.08;
    this.controls.maxPolarAngle = Math.PI * 0.495;
    this.controls.minDistance = 3;
    this.controls.maxDistance = 120;
    this.controls.addEventListener('start', () => (this.tween = null));

    const minElev = Math.min(...building.floors.map((f) => f.elevation + f.level * this.explode));
    this.grid = new THREE.GridHelper(80, 80, 0x1f2b44, 0x152036);
    this.grid.position.y = minElev - SLAB - 0.4;
    this.scene.add(this.grid);

    for (const floor of [...building.floors].sort((a, b) => a.level - b.level)) this.floors.push(this.buildFloor(floor));

    const all = this.allRoomPoints();
    const bb = bbox(all);
    const streetDiv = document.createElement('div');
    streetDiv.className = 'cv-street-tag';
    streetDiv.textContent = '▼ STREET / FRONT';
    this.street = new CSS2DObject(streetDiv);
    this.street.position.copy(w([(bb.x0 + bb.x1) / 2, bb.y0 - 1.8], 0));
    this.scene.add(this.street);

    this.rebuildStairs();
    this.applyVisibility();

    this.renderer.domElement.addEventListener('pointerdown', this.onDown);
    this.renderer.domElement.addEventListener('pointerup', this.onUp);
    this.renderer.domElement.addEventListener('pointermove', this.onMove);

    this.ro = new ResizeObserver(() => this.resize());
    this.ro.observe(this.el);
    this.resize();
    this.frame(false);
    this.loop();
  }

  // ------------------------------------------------------------------ public API

  setIncident(state: IncidentState | null): void {
    this.incident = state;
    for (const fv of this.floors) {
      for (const room of fv.floor.rooms) {
        const mesh = fv.slabs.get(room.id)!;
        const mat = mesh.material as THREE.MeshStandardMaterial;
        mat.color.set(STATUS_COLORS[this.statusOf(room.id)]);
        this.updateLabel(fv, room);
      }
      this.buildMarkers(fv);
    }
    this.updateBeacon();
    this.applyVisibility();
  }

  setFloorMode(mode: FloorMode, animate = true): void {
    this.mode = mode;
    this.applyVisibility();
    this.frame(animate);
  }

  setExplode(meters: number): void {
    this.explode = meters;
    for (const fv of this.floors) fv.group.position.y = fv.floor.elevation + fv.floor.level * meters;
    const minElev = Math.min(...this.floors.map((f) => f.group.position.y));
    this.grid.position.y = minElev - SLAB - 0.4;
    this.rebuildStairs();
  }

  setCutaway(on: boolean): void {
    this.cutaway = on;
    for (const fv of this.floors) this.buildWalls(fv);
    this.applyVisibility();
  }

  select(roomId: string | null): void {
    this.selected = roomId;
    if (this.selection) {
      this.selection.parent?.remove(this.selection);
      this.selection.geometry.dispose();
      (this.selection.material as THREE.Material).dispose();
      this.selection = null;
    }
    for (const fv of this.floors) for (const r of fv.floor.rooms) this.updateLabel(fv, r);
    if (!roomId) return this.applyVisibility();
    const fv = this.floors.find((f) => f.slabs.has(roomId));
    if (!fv) return;
    const room = fv.floor.rooms.find((r) => r.id === roomId)!;
    const geo = new THREE.BufferGeometry().setFromPoints(room.polygon.map((p) => w(p, 0.06)));
    const mat = new THREE.LineBasicMaterial({ color: 0xfde047, depthTest: false, transparent: true });
    this.selection = new THREE.LineLoop(geo, mat);
    this.selection.renderOrder = 20;
    fv.group.add(this.selection);
    this.applyVisibility();
  }

  focusRoom(roomId: string): void {
    const fv = this.floors.find((f) => f.slabs.has(roomId));
    if (fv && this.mode !== 'all' && this.mode !== fv.floor.id) this.setFloorMode(fv.floor.id);
  }

  resetView(): void {
    this.frame(true);
  }

  topView(): void {
    const { pos, target } = this.fit(new THREE.Vector3(0, 1, 0.0005).normalize());
    this.animateTo(pos, target);
  }

  dispose(): void {
    cancelAnimationFrame(this.raf);
    this.ro.disconnect();
    this.controls.dispose();
    this.scene.traverse((o) => {
      const mesh = o as THREE.Mesh;
      if (mesh.geometry) mesh.geometry.dispose();
      const m = mesh.material as THREE.Material | THREE.Material[] | undefined;
      if (Array.isArray(m)) m.forEach((x) => x.dispose());
      else m?.dispose();
    });
    this.scene.traverse((o) => {
      if (o instanceof CSS2DObject) o.element.remove();
    });
    this.hatch.dispose();
    this.renderer.dispose();
    this.el.remove();
  }

  // ------------------------------------------------------------------ construction

  private allRoomPoints(): Point[] {
    return this.building.floors.flatMap((f) => f.rooms.flatMap((r) => r.polygon));
  }

  private statusOf(roomId: string): RoomStatus {
    return this.incident?.rooms?.[roomId]?.status ?? 'unsearched';
  }

  private buildFloor(floor: Floor): FloorView {
    const group = new THREE.Group();
    group.position.y = floor.elevation + floor.level * this.explode;
    this.scene.add(group);
    const fv: FloorView = {
      floor,
      group,
      slabs: new Map(),
      walls: new THREE.Group(),
      pieces: computeWalls(floor, this.building.stairs.filter((s) => s.from_floor === floor.id || s.to_floor === floor.id)),
      stairs: new THREE.Group(),
      extras: new THREE.Group(),
      marks: new THREE.Group(),
      labels: new Map(),
      extraLabels: [],
      tag: new CSS2DObject(document.createElement('div')),
      visible: true,
      ghost: false,
    };
    group.add(fv.walls, fv.stairs, fv.extras, fv.marks);

    for (const room of floor.rooms) {
      const shape = new THREE.Shape(room.polygon.map(([x, y]) => new THREE.Vector2(x, y)));
      const geo = new THREE.ExtrudeGeometry(shape, { depth: SLAB, bevelEnabled: false });
      geo.rotateX(-Math.PI / 2);
      const low = room.confidence < LOW_CONF;
      const mat = new THREE.MeshStandardMaterial({
        color: STATUS_COLORS.unsearched,
        roughness: 0.85,
        metalness: 0,
        map: low ? this.hatch : null,
      });
      setBaseOpacity(mat, low ? 0.78 : 0.97);
      const mesh = new THREE.Mesh(geo, mat);
      mesh.position.y = -SLAB;
      mesh.userData.roomId = room.id;
      group.add(mesh);
      fv.slabs.set(room.id, mesh);

      if (low) {
        const pts = [...room.polygon, room.polygon[0]].map((p) => w(p, 0.03));
        const lg = new THREE.BufferGeometry().setFromPoints(pts);
        const lm = new THREE.LineDashedMaterial({ color: 0xfbbf24, dashSize: 0.35, gapSize: 0.22, transparent: true });
        setBaseOpacity(lm, 0.95);
        const line = new THREE.Line(lg, lm);
        line.computeLineDistances();
        group.add(line);
      }

      const div = document.createElement('div');
      div.className = 'cv-label';
      const label = new CSS2DObject(div);
      const lp = labelPoint(room.polygon);
      label.position.copy(w(lp, 0.25));
      group.add(label);
      fv.labels.set(room.id, label);
      this.updateLabel(fv, room);
    }

    const tagDiv = fv.tag.element;
    tagDiv.className = 'cv-floor-tag';
    tagDiv.textContent = floor.name;
    const fb = bbox(floor.rooms.flatMap((r) => r.polygon));
    fv.tag.position.copy(w([fb.x1 + 0.5, (fb.y0 + fb.y1) / 2], 0.2));
    fv.tag.center.set(0, 0.5);
    group.add(fv.tag);

    this.buildWalls(fv);
    this.buildExtras(fv);
    return fv;
  }

  private buildWalls(fv: FloorView): void {
    for (const c of [...fv.walls.children]) {
      fv.walls.remove(c);
      (c as THREE.Mesh).geometry?.dispose();
      ((c as THREE.Mesh).material as THREE.Material)?.dispose();
    }
    const h = this.cutaway ? Math.min(CUTAWAY_H, fv.floor.height) : fv.floor.height;
    const conf = new Map(fv.floor.rooms.map((r) => [r.id, r.confidence]));
    const buckets: Record<'ext' | 'int' | 'low' | 'glass', THREE.BufferGeometry[]> = { ext: [], int: [], low: [], glass: [] };
    for (const piece of fv.pieces) {
      const minConf = Math.min(...piece.rooms.map((r) => conf.get(r) ?? 1));
      const thick = piece.exterior ? 0.2 : 0.11;
      const ang = Math.atan2(piece.b[1] - piece.a[1], piece.b[0] - piece.a[0]);
      for (const span of wallSpans(piece, h)) {
        const ext0 = span.t0 < 0.01 && span.kind === 'wall' ? thick / 2 : 0;
        const ext1 = span.t1 > piece.length - 0.01 && span.kind === 'wall' ? thick / 2 : 0;
        const len = span.t1 - span.t0 + ext0 + ext1;
        const geo = new THREE.BoxGeometry(len, span.z1 - span.z0, span.kind === 'glass' ? 0.04 : thick);
        const mid = (span.t0 - ext0 + span.t1 + ext1) / 2 / piece.length;
        const m = [piece.a[0] + (piece.b[0] - piece.a[0]) * mid, piece.a[1] + (piece.b[1] - piece.a[1]) * mid] as Point;
        const mat4 = new THREE.Matrix4().compose(
          w(m, (span.z0 + span.z1) / 2),
          new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 1, 0), ang),
          new THREE.Vector3(1, 1, 1),
        );
        geo.applyMatrix4(mat4);
        const bucket = span.kind === 'glass' ? 'glass' : minConf < LOW_CONF ? 'low' : piece.exterior ? 'ext' : 'int';
        buckets[bucket].push(geo);
      }
    }
    const mats: Record<string, [string, number]> = {
      ext: ['#c3cede', 0.96],
      int: ['#e6edf6', 0.93],
      low: ['#a3afc2', 0.5],
      glass: ['#7dd3fc', 0.38],
    };
    for (const [k, geos] of Object.entries(buckets)) {
      if (!geos.length) continue;
      const merged = mergeGeometries(geos, false);
      geos.forEach((g) => g.dispose());
      if (!merged) continue;
      const [color, opacity] = mats[k];
      const mat = new THREE.MeshStandardMaterial({ color, roughness: k === 'glass' ? 0.1 : 0.9, metalness: 0 });
      setBaseOpacity(mat, opacity);
      if (k === 'glass' || k === 'low') mat.depthWrite = false;
      const mesh = new THREE.Mesh(merged, mat);
      fv.walls.add(mesh);
      if (k !== 'glass') {
        const edges = new THREE.LineSegments(
          new THREE.EdgesGeometry(merged, 30),
          (() => {
            const lm = new THREE.LineBasicMaterial({ color: 0x334155, transparent: true });
            setBaseOpacity(lm, k === 'low' ? 0.35 : 0.55);
            return lm;
          })(),
        );
        fv.walls.add(edges);
      }
    }
    if (fv.ghost || !fv.visible) this.applyVisibility();
  }

  private buildExtras(fv: FloorView): void {
    const fid = fv.floor.id;
    for (const e of this.building.entries ?? []) {
      if (e.floor !== fid) continue;
      const mat = new THREE.MeshStandardMaterial({ color: '#22c55e', emissive: '#14532d', roughness: 0.5 });
      setBaseOpacity(mat, 1);
      const m = new THREE.Mesh(new THREE.SphereGeometry(0.2, 16, 12), mat);
      m.position.copy(w(e.position, 1.0));
      fv.extras.add(m);
      const div = document.createElement('div');
      div.className = 'cv-entry-label';
      div.textContent = e.label;
      const l = new CSS2DObject(div);
      l.position.copy(w(e.position, 1.3));
      l.userData.kind = 'entry';
      fv.extras.add(l);
      fv.extraLabels.push(l);
    }
    for (const h of this.building.hazards ?? []) {
      if (h.floor !== fid || !h.position) continue;
      const mat = new THREE.MeshStandardMaterial({ color: '#f97316', emissive: '#7c2d12', roughness: 0.5 });
      setBaseOpacity(mat, 1);
      const m = new THREE.Mesh(new THREE.OctahedronGeometry(0.24), mat);
      m.position.copy(w(h.position, 1.4));
      fv.extras.add(m);
      const div = document.createElement('div');
      div.className = 'cv-hazard-label';
      div.textContent = `⚠ ${h.label}`;
      const l = new CSS2DObject(div);
      l.position.copy(w(h.position, 1.75));
      l.userData.kind = 'hazard';
      fv.extras.add(l);
      fv.extraLabels.push(l);
    }
  }

  private buildMarkers(fv: FloorView): void {
    for (const c of [...fv.marks.children]) {
      fv.marks.remove(c);
      (c as THREE.Mesh).geometry?.dispose();
      ((c as THREE.Mesh).material as THREE.Material)?.dispose();
    }
    for (const mk of this.incident?.markers ?? []) {
      if (mk.floor_id !== fv.floor.id) continue;
      const mat = new THREE.MeshStandardMaterial({ color: MARKER_COLORS[mk.type] ?? '#e2e8f0', emissive: '#111827' });
      setBaseOpacity(mat, 1);
      const m = new THREE.Mesh(new THREE.SphereGeometry(0.22, 16, 12), mat);
      m.position.copy(w(mk.position, 0.4));
      fv.marks.add(m);
      const div = document.createElement('div');
      div.className = 'cv-marker-label';
      div.textContent = mk.label ? `${mk.type}: ${mk.label}` : mk.type;
      const l = new CSS2DObject(div);
      l.position.copy(w(mk.position, 0.8));
      fv.marks.add(l);
    }
  }

  private rebuildStairs(): void {
    for (const fv of this.floors) {
      for (const c of [...fv.stairs.children]) {
        fv.stairs.remove(c);
        (c as THREE.Mesh).geometry?.dispose();
        ((c as THREE.Mesh).material as THREE.Material)?.dispose();
      }
    }
    for (const s of this.building.stairs) {
      const from = this.floors.find((f) => f.floor.id === s.from_floor);
      const to = this.floors.find((f) => f.floor.id === s.to_floor);
      if (!from || !to) continue;
      const rise = to.group.position.y - from.group.position.y;
      const baseRise = to.floor.elevation - from.floor.elevation;
      const L = Math.max(dist(s.start, s.end), 0.5);
      const n = Math.max(4, Math.round(baseRise / 0.19));
      const ux = (s.end[0] - s.start[0]) / L;
      const uy = (s.end[1] - s.start[1]) / L;
      const ang = Math.atan2(uy, ux);
      const geos: THREE.BufferGeometry[] = [];
      for (let i = 0; i < n; i++) {
        const t = ((i + 0.5) / n) * L;
        const top = ((i + 1) / n) * rise;
        const g = new THREE.BoxGeometry(L / n + 0.02, 0.07, s.width);
        const p: Point = [s.start[0] + ux * t, s.start[1] + uy * t];
        g.applyMatrix4(
          new THREE.Matrix4().compose(
            w(p, top - 0.035),
            new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 1, 0), ang),
            new THREE.Vector3(1, 1, 1),
          ),
        );
        geos.push(g);
      }
      // Stringers along both sides of the flight: yaw to the run direction, then pitch up the slope.
      const slen = Math.hypot(L, rise);
      const q = new THREE.Quaternion()
        .setFromAxisAngle(new THREE.Vector3(0, 1, 0), ang)
        .multiply(new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 0, 1), Math.atan2(rise, L)));
      for (const side of [-1, 1]) {
        const g = new THREE.BoxGeometry(slen, 0.16, 0.05);
        const off: Point = [-uy * (s.width / 2) * side, ux * (s.width / 2) * side];
        const mid: Point = [(s.start[0] + s.end[0]) / 2 + off[0], (s.start[1] + s.end[1]) / 2 + off[1]];
        g.applyMatrix4(new THREE.Matrix4().compose(w(mid, rise / 2), q, new THREE.Vector3(1, 1, 1)));
        geos.push(g);
      }
      const merged = mergeGeometries(geos, false);
      geos.forEach((g) => g.dispose());
      if (!merged) continue;
      const mat = new THREE.MeshStandardMaterial({ color: '#fcd34d', roughness: 0.7 });
      setBaseOpacity(mat, 0.95);
      const mesh = new THREE.Mesh(merged, mat);
      from.stairs.add(mesh);
    }
    this.applyVisibility();
  }

  private updateLabel(fv: FloorView, room: Room): void {
    const label = fv.labels.get(room.id);
    if (!label) return;
    const status = this.statusOf(room.id);
    const low = room.confidence < LOW_CONF;
    const isCaller = this.incident?.caller?.state === 'in_room' && this.incident.caller.room_id === room.id;
    const el = label.element;
    el.className = `cv-label${low ? ' low' : ''}${room.id === this.selected ? ' sel' : ''}${isCaller ? ' caller' : ''}`;
    el.innerHTML =
      `<span class="n">${low ? '≈ ' : ''}${esc(room.label)}</span>` +
      (status !== 'unsearched' ? `<span class="s" style="--c:${STATUS_COLORS[status]}">${esc(STATUS_LABELS[status])}</span>` : '');
    label.userData.important = status !== 'unsearched' || isCaller || room.id === this.selected;
  }

  private updateBeacon(): void {
    if (this.beacon) {
      this.beacon.parent?.remove(this.beacon);
      this.beacon.traverse((o) => {
        const m = o as THREE.Mesh;
        m.geometry?.dispose();
        (m.material as THREE.Material)?.dispose();
        if (o instanceof CSS2DObject) o.element.remove();
      });
      this.beacon = null;
      this.beaconPulse = null;
    }
    const c = this.incident?.caller;
    if (!c || c.state !== 'in_room' || !c.room_id) return;
    const fv = this.floors.find((f) => f.slabs.has(c.room_id!));
    if (!fv) return;
    const room = fv.floor.rooms.find((r) => r.id === c.room_id)!;
    const p = labelPoint(room.polygon);
    const g = new THREE.Group();
    g.position.copy(w(p, 0));
    const basic = (opacity: number) =>
      new THREE.MeshBasicMaterial({ color: CALLER_COLOR, transparent: true, opacity, depthTest: false, depthWrite: false, side: THREE.DoubleSide });
    const ring = new THREE.Mesh(new THREE.RingGeometry(0.32, 0.5, 48), basic(0.95));
    ring.rotation.x = -Math.PI / 2;
    ring.position.y = 0.05;
    ring.renderOrder = 30;
    const pulse = new THREE.Mesh(new THREE.RingGeometry(0.42, 0.55, 48), basic(0.8));
    pulse.rotation.x = -Math.PI / 2;
    pulse.position.y = 0.05;
    pulse.renderOrder = 30;
    const beam = new THREE.Mesh(new THREE.CylinderGeometry(0.09, 0.09, 3.2, 16, 1, true), basic(0.5));
    beam.position.y = 1.6;
    beam.renderOrder = 30;
    const div = document.createElement('div');
    div.className = 'cv-caller-tag';
    div.innerHTML = `<b>CALLER</b> ${esc(room.label)}`;
    const tag = new CSS2DObject(div);
    tag.position.y = 3.45;
    g.add(ring, pulse, beam, tag);
    for (const m of [ring.material, pulse.material, beam.material] as THREE.Material[]) m.userData.baseOpacity = m.opacity;
    fv.group.add(g);
    this.beacon = g;
    this.beaconPulse = pulse;
  }

  // ------------------------------------------------------------------ visibility & camera

  private applyVisibility(): void {
    const focus = this.mode === 'all' ? null : this.floors.find((f) => f.floor.id === this.mode) ?? null;
    for (const fv of this.floors) {
      const visible = !focus || fv.floor.level <= focus.floor.level;
      const ghost = !!focus && fv !== focus;
      fv.visible = visible;
      fv.ghost = ghost;
      fv.group.visible = visible;
      fv.group.traverse((o) => {
        const mats = (o as THREE.Mesh).material as THREE.Material | THREE.Material[] | undefined;
        if (!mats) return;
        for (const m of Array.isArray(mats) ? mats : [mats]) {
          const base = m.userData.baseOpacity ?? 1;
          m.opacity = ghost ? base * 0.1 : base;
          m.transparent = true;
          if (m instanceof THREE.MeshStandardMaterial) m.depthWrite = !ghost && base > 0.9;
        }
      });
      // All floors: only rooms worth attention get a label; one floor: every room does.
      for (const label of fv.labels.values()) label.visible = visible && !ghost && (focus !== null || !!label.userData.important);
      for (const l of fv.extraLabels) l.visible = visible && !ghost && focus !== null;
      for (const c of fv.marks.children) c.visible = visible && !ghost;
      fv.tag.visible = visible && !focus;
      for (const c of fv.extras.children) if (!(c instanceof CSS2DObject)) c.visible = visible && !ghost;
    }
    if (this.beacon) {
      const fv = this.floors.find((f) => f.group === this.beacon!.parent);
      const show = !!fv && fv.visible && !fv.ghost;
      this.beacon.visible = show;
      for (const c of this.beacon.children) c.visible = show;
    }
    // "Street" sits in front of the lowest floor in view.
    const shown = this.floors.filter((f) => f.visible && !f.ghost);
    this.street.position.y = shown.length ? Math.min(...shown.map((f) => f.group.position.y)) : 0;
  }

  /** World-space box of what the current mode should show. */
  private focusBox(): THREE.Box3 {
    const focus = this.mode === 'all' ? null : this.floors.find((f) => f.floor.id === this.mode);
    const views = focus ? [focus] : this.floors;
    const b = bbox(views.flatMap((v) => v.floor.rooms.flatMap((r) => r.polygon)));
    const box = new THREE.Box3();
    for (const v of views) {
      const y = v.group.position.y;
      box.expandByPoint(new THREE.Vector3(b.x0, y - SLAB, -b.y1));
      box.expandByPoint(new THREE.Vector3(b.x1, y + (this.cutaway ? CUTAWAY_H : v.floor.height), -b.y0));
    }
    if (!focus) box.max.x += 2.4; // floor name tags
    const c = this.incident?.caller;
    const cf = c?.state === 'in_room' ? views.find((v) => v.slabs.has(c.room_id ?? '')) : undefined;
    if (cf) box.max.y = Math.max(box.max.y, cf.group.position.y + 3.8); // caller tag above the beam
    return box;
  }

  /** Camera position and target that fit the focus box, seen from `dir`, clear of the overlays. */
  private fit(dir: THREE.Vector3): { pos: THREE.Vector3; target: THREE.Vector3 } {
    this.resize();
    const box = this.focusBox();
    const corners: THREE.Vector3[] = [];
    for (const x of [box.min.x, box.max.x]) for (const y of [box.min.y, box.max.y]) for (const z of [box.min.z, box.max.z]) corners.push(new THREE.Vector3(x, y, z));
    const cam = this.camera.clone();
    const target = box.getCenter(new THREE.Vector3());
    const lim = { x: 0.9, top: 0.8, bottom: -0.8 };
    const v = new THREE.Vector3();
    const measure = (d: number) => {
      cam.position.copy(target).addScaledVector(dir, d);
      cam.lookAt(target);
      cam.updateMatrixWorld(true);
      const r = { x0: Infinity, x1: -Infinity, y0: Infinity, y1: -Infinity, behind: false };
      for (const c of corners) {
        v.copy(c).project(cam);
        if (v.z > 1 || v.z < -1) r.behind = true;
        r.x0 = Math.min(r.x0, v.x);
        r.x1 = Math.max(r.x1, v.x);
        r.y0 = Math.min(r.y0, v.y);
        r.y1 = Math.max(r.y1, v.y);
      }
      return r;
    };
    let d = 30;
    for (let iter = 0; iter < 5; iter++) {
      let lo = 0.5;
      let hi = 400;
      for (let i = 0; i < 40; i++) {
        const mid = (lo + hi) / 2;
        const r = measure(mid);
        if (!r.behind && r.x0 >= -lim.x && r.x1 <= lim.x && r.y0 >= lim.bottom && r.y1 <= lim.top) hi = mid;
        else lo = mid;
      }
      d = hi;
      if (iter === 4) break;
      // Re-center the target on the projected box, then fit again.
      const r = measure(d);
      const hh = d * Math.tan(THREE.MathUtils.degToRad(cam.fov) / 2);
      const right = new THREE.Vector3().setFromMatrixColumn(cam.matrixWorld, 0);
      const up = new THREE.Vector3().setFromMatrixColumn(cam.matrixWorld, 1);
      target.addScaledVector(right, ((r.x0 + r.x1) / 2) * hh * cam.aspect).addScaledVector(up, ((r.y0 + r.y1) / 2 - (lim.top + lim.bottom) / 2) * hh);
    }
    return { pos: target.clone().addScaledVector(dir, d), target };
  }

  private frame(animate: boolean): void {
    const dir = new THREE.Vector3(0.42, this.mode === 'all' ? 0.62 : 0.95, 1).normalize();
    const { pos, target } = this.fit(dir);
    if (animate) this.animateTo(pos, target);
    else {
      this.camera.position.copy(pos);
      this.controls.target.copy(target);
      this.controls.update();
    }
  }

  private animateTo(pos: THREE.Vector3, target: THREE.Vector3): void {
    this.tween = {
      p0: this.camera.position.clone(),
      t0: this.controls.target.clone(),
      p1: pos,
      t1: target,
      start: performance.now(),
      dur: 550,
    };
  }

  private resize(): void {
    const r = this.el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return; // hidden: keep the last size
    const wdt = Math.floor(r.width);
    const hgt = Math.floor(r.height);
    this.renderer.setSize(wdt, hgt, false);
    this.renderer.domElement.style.width = `${wdt}px`;
    this.renderer.domElement.style.height = `${hgt}px`;
    this.labelRenderer.setSize(wdt, hgt);
    this.camera.aspect = wdt / hgt;
    this.camera.updateProjectionMatrix();
  }

  private loop = (): void => {
    this.raf = requestAnimationFrame(this.loop);
    if (this.el.clientWidth === 0) return; // hidden (2D view): don't render
    const t = (performance.now() - this.t0) / 1000;
    if (this.tween) {
      const k = Math.min(1, (performance.now() - this.tween.start) / this.tween.dur);
      const e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
      this.camera.position.lerpVectors(this.tween.p0, this.tween.p1, e);
      this.controls.target.lerpVectors(this.tween.t0, this.tween.t1, e);
      if (k >= 1) this.tween = null;
    }
    if (this.beaconPulse) {
      const k = (t % 1.6) / 1.6;
      this.beaconPulse.scale.setScalar(1 + k * 2.6);
      (this.beaconPulse.material as THREE.MeshBasicMaterial).opacity = 0.85 * (1 - k);
    }
    this.controls.update();
    this.renderer.render(this.scene, this.camera); // also refreshes world matrices
    this.keepLabelsInView();
    this.labelRenderer.render(this.scene, this.camera);
  };

  /**
   * Slide each tag along its anchor so it stays inside the view: a hazard or
   * door near the edge of the frame would otherwise be cut off. The anchor
   * point always stays within the tag, so the tag still touches its marker.
   * Sizes are read before this frame's label writes, so this costs no extra
   * layout.
   */
  private keepLabelsInView(): void {
    const { width: W, height: H } = this.labelRenderer.getSize();
    const m = 6;
    const v = this.scratch;
    this.scene.traverseVisible((o) => {
      if (!(o instanceof CSS2DObject)) return;
      const c0 = (o.userData.center0 ??= o.center.clone()) as THREE.Vector2;
      const w = o.element.offsetWidth;
      const h = o.element.offsetHeight;
      if (!w || !h) {
        o.center.copy(c0);
        return;
      }
      v.setFromMatrixPosition(o.matrixWorld).project(this.camera);
      const px = (v.x * 0.5 + 0.5) * W;
      const py = (-v.y * 0.5 + 0.5) * H;
      const fit = (c: number, p: number, size: number, span: number) =>
        Math.min(1, Math.max(0, Math.min((p - m) / size, Math.max(c, 1 - (span - m - p) / size))));
      o.center.set(fit(c0.x, px, w, W), fit(c0.y, py, h, H));
    });
  }

  // ------------------------------------------------------------------ picking

  private onDown = (e: PointerEvent) => {
    this.down = { x: e.clientX, y: e.clientY };
  };

  private onUp = (e: PointerEvent) => {
    if (!this.down) return;
    const moved = Math.hypot(e.clientX - this.down.x, e.clientY - this.down.y);
    this.down = null;
    if (moved > 6) return;
    const id = this.pick(e);
    if (id) this.opts.onRoomClick?.(id);
  };

  private onMove = (e: PointerEvent) => {
    if (e.buttons) return;
    this.renderer.domElement.style.cursor = this.pick(e) ? 'pointer' : 'grab';
  };

  private pick(e: PointerEvent): string | null {
    const r = this.renderer.domElement.getBoundingClientRect();
    const ndc = new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
    const ray = new THREE.Raycaster();
    ray.setFromCamera(ndc, this.camera);
    const targets = this.floors.filter((f) => f.visible && !f.ghost).flatMap((f) => [...f.slabs.values()]);
    const hit = ray.intersectObjects(targets, false)[0];
    return (hit?.object.userData.roomId as string) ?? null;
  }
}
