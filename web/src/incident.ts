// Client side of the live incident protocol. Mirrors clearview/incident.py exactly so the
// browser can also run without a server (demo / offline mode) and stay consistent with it.

import type {
  Building,
  CallerState,
  IncidentState,
  MarkerType,
  OutEvent,
  Role,
  RoomStatus,
  ServerMessage,
  StampedEvent,
} from './types';

export const ROOM_STATUSES: RoomStatus[] = ['unsearched', 'searching', 'clear', 'victim', 'hazard', 'threat', 'blocked'];

export const STATUS_LABELS: Record<RoomStatus, string> = {
  unsearched: 'Not searched',
  searching: 'Searching',
  clear: 'Clear',
  victim: 'Victim found',
  hazard: 'Hazard',
  threat: 'Threat reported',
  blocked: 'Blocked / no access',
};

export const STATUS_COLORS: Record<RoomStatus, string> = {
  unsearched: '#7c8aa0',
  searching: '#f59e0b',
  clear: '#22c55e',
  victim: '#ec4899',
  hazard: '#f97316',
  threat: '#ef4444',
  blocked: '#a855f7',
};

export const CALLER_COLOR = '#22d3ee';

export const MARKER_TYPES: MarkerType[] = ['victim', 'hazard', 'crew', 'note'];
export const CALLER_STATES: CallerState[] = ['in_room', 'unsure', 'outside'];

export const PERMISSIONS: Record<Role, Set<string>> = {
  dispatcher: new Set(['room_status', 'caller_location', 'caller_message', 'marker_add', 'marker_remove', 'note']),
  responder: new Set(['room_status', 'caller_location', 'marker_add', 'marker_remove', 'note']),
  caller: new Set(['caller_location']),
};

export const CALLER_VISIBLE_EVENTS = new Set(['caller_location', 'caller_message', 'incident_closed']);
const MAX_TEXT = 500;

export class EventError extends Error {}

export function nowIso(): string {
  return new Date().toISOString().replace(/\.\d{3}Z$/, '+00:00');
}

export function emptyIncident(id: string, address: string, buildingId: string | null = null): IncidentState {
  return {
    id,
    address,
    building_id: buildingId,
    cad_ref: null,
    created_at: nowIso(),
    status: 'active',
    rooms: {},
    caller: null,
    caller_message: null,
    markers: [],
    log: [],
    seq: 0,
  };
}

/** Fill in fields a (possibly role-filtered) snapshot leaves out. */
export function normalizeIncident(s: Partial<IncidentState> & { id: string; address: string }): IncidentState {
  return {
    id: s.id,
    address: s.address,
    building_id: s.building_id ?? null,
    cad_ref: s.cad_ref ?? null,
    created_at: s.created_at,
    status: s.status ?? 'active',
    rooms: { ...(s.rooms ?? {}) },
    caller: s.caller ?? null,
    caller_message: s.caller_message ?? null,
    markers: [...(s.markers ?? [])],
    log: [...(s.log ?? [])],
    seq: s.seq ?? 0,
  };
}

/** Apply a stamped event (from the server or a LocalServer). Mutates and returns `state`. */
export function applyStamped(state: IncidentState, ev: StampedEvent): IncidentState {
  if (ev.seq && state.seq && ev.seq <= state.seq) return state; // already applied (e.g. after a snapshot)
  switch (ev.type) {
    case 'room_status':
      if (ev.room_id && ev.status) state.rooms[ev.room_id] = { status: ev.status, by: ev.by, at: ev.at };
      break;
    case 'caller_location':
      state.caller = {
        state: ev.state ?? 'in_room',
        room_id: ev.room_id ?? null,
        note: ev.note ?? null,
        source: ev.role,
        by: ev.by,
        at: ev.at,
      };
      break;
    case 'caller_message':
      state.caller_message = { text: ev.text ?? '', by: ev.by, at: ev.at };
      break;
    case 'marker_add':
      if (ev.marker) state.markers.push(ev.marker);
      break;
    case 'marker_remove':
      state.markers = state.markers.filter((m) => m.id !== ev.marker_id);
      break;
    case 'incident_closed':
      state.status = 'closed';
      break;
    default:
      break;
  }
  if (ev.log !== undefined) state.log.push({ seq: ev.seq, at: ev.at, by: ev.by, role: ev.role, text: ev.log });
  if (ev.seq) state.seq = Math.max(state.seq, ev.seq);
  return state;
}

/** The incident a role may see (callers: only their own location and dispatcher messages). */
export function viewFor(state: IncidentState, role: Role): Partial<IncidentState> & { id: string; address: string; status: 'active' | 'closed' } {
  const copy = JSON.parse(JSON.stringify(state)) as IncidentState;
  if (role !== 'caller') return copy;
  return { id: copy.id, address: copy.address, status: copy.status, caller: copy.caller, caller_message: copy.caller_message };
}

/** Callers get only the plain floor plan (mirrors building_view_for in incident.py). */
export function redactForCaller(b: Building): Building {
  const copy = JSON.parse(JSON.stringify(b)) as Building;
  delete copy.hazards;
  delete copy.notes;
  delete copy.sources;
  delete copy.entries;
  delete copy.warnings;
  delete copy.facts;
  delete copy.location;
  return copy;
}

export function eventVisibleTo(ev: StampedEvent, role: Role): boolean {
  return role !== 'caller' || CALLER_VISIBLE_EVENTS.has(ev.type);
}

function text(v: unknown, field: string, required = true): string | null {
  if (v === undefined || v === null || v === '') {
    if (required) throw new EventError(`${field} is required`);
    return null;
  }
  if (typeof v !== 'string') throw new EventError(`${field} must be a string`);
  const t = v.trim();
  if (t.length > MAX_TEXT) throw new EventError(`${field} is longer than ${MAX_TEXT} characters`);
  return t;
}

export function roomLabel(building: Building | null, roomId: string): string {
  if (!building) return roomId;
  for (const f of building.floors) {
    const r = f.rooms.find((x) => x.id === roomId);
    if (r) return `${r.label} (${f.name.toLowerCase()})`;
  }
  return roomId;
}

type Subscriber = { role: Role; cb: (msg: ServerMessage) => void };

/**
 * An in-browser stand-in for the incident server: validates, stamps and broadcasts events with
 * the same rules as clearview/incident.py apply_event().
 */
export class LocalServer {
  state: IncidentState;
  private subs = new Set<Subscriber>();
  private readonly initial: IncidentState;

  constructor(
    readonly building: Building,
    incident: IncidentState,
  ) {
    this.initial = JSON.parse(JSON.stringify(incident));
    this.state = JSON.parse(JSON.stringify(incident));
  }

  subscribe(role: Role, you: string, cb: (msg: ServerMessage) => void): () => void {
    const sub = { role, cb };
    this.subs.add(sub);
    cb({ type: 'snapshot', role, you, incident: viewFor(this.state, role) });
    return () => this.subs.delete(sub);
  }

  reset(): void {
    this.state = JSON.parse(JSON.stringify(this.initial));
    this.state.created_at = nowIso();
    for (const s of this.subs) s.cb({ type: 'snapshot', role: s.role, you: '', incident: viewFor(this.state, s.role) });
  }

  handle(event: OutEvent, role: Role, by: string): StampedEvent {
    const stamped = this.apply(event as unknown as Record<string, unknown>, role, by);
    for (const s of this.subs) {
      if (eventVisibleTo(stamped, s.role)) s.cb({ type: 'event', event: JSON.parse(JSON.stringify(stamped)) });
    }
    return stamped;
  }

  private apply(event: Record<string, unknown>, role: Role, by: string): StampedEvent {
    const state = this.state;
    const building = this.building;
    if (state.status !== 'active') throw new EventError('incident is closed');
    const etype = String(event.type);
    if (!PERMISSIONS[role]?.has(etype)) throw new EventError(`${role} may not send '${etype}'`);
    const roomIds = new Set(building.floors.flatMap((f) => f.rooms.map((r) => r.id)));
    const floorIds = new Set(building.floors.map((f) => f.id));
    const at = nowIso();
    const seq = state.seq + 1;
    const stamped: StampedEvent = { type: etype, seq, at, by, role };
    let logText = '';

    if (etype === 'room_status') {
      const roomId = event.room_id as string;
      const status = event.status as RoomStatus;
      if (!roomIds.has(roomId)) throw new EventError('unknown room');
      if (!ROOM_STATUSES.includes(status)) throw new EventError('unknown status');
      Object.assign(stamped, { room_id: roomId, status });
      logText = `${roomLabel(building, roomId)}: ${STATUS_LABELS[status]}`;
    } else if (etype === 'caller_location') {
      const cstate = (event.state ?? 'in_room') as CallerState;
      if (!CALLER_STATES.includes(cstate)) throw new EventError('unknown caller state');
      const roomId = cstate === 'in_room' ? ((event.room_id as string) ?? null) : null;
      if (cstate === 'in_room' && (!roomId || !roomIds.has(roomId))) throw new EventError('unknown room');
      const note = text(event.note, 'note', false);
      Object.assign(stamped, { state: cstate, room_id: roomId, note });
      const where = cstate === 'in_room' ? roomLabel(building, roomId!) : cstate === 'unsure' ? 'location unsure' : 'outside the building';
      const who = role === 'caller' ? 'Caller reports' : `Caller location set by ${by}:`;
      logText = `${who} ${where}` + (note ? ` - "${note}"` : '');
    } else if (etype === 'caller_message') {
      const msg = text(event.text, 'text')!;
      Object.assign(stamped, { text: msg });
      logText = `Message to caller: "${msg}"`;
    } else if (etype === 'marker_add') {
      const mtype = event.marker_type as MarkerType;
      const floorId = event.floor_id as string;
      const pos = event.position as unknown;
      if (!MARKER_TYPES.includes(mtype)) throw new EventError('unknown marker type');
      if (!floorIds.has(floorId)) throw new EventError('unknown floor');
      if (!Array.isArray(pos) || pos.length !== 2 || !pos.every((v) => typeof v === 'number')) throw new EventError('position must be [x, y]');
      const label = text(event.label, 'label', false) ?? '';
      const marker = {
        id: 'm-' + Math.random().toString(16).slice(2, 10),
        type: mtype,
        floor_id: floorId,
        position: [pos[0], pos[1]] as [number, number],
        label,
        by,
        at,
      };
      Object.assign(stamped, { marker });
      logText = `Marker: ${mtype}` + (label ? ` - ${label}` : '');
    } else if (etype === 'marker_remove') {
      const id = event.marker_id as string;
      if (!state.markers.some((m) => m.id === id)) throw new EventError('unknown marker');
      Object.assign(stamped, { marker_id: id });
      logText = 'Marker removed';
    } else if (etype === 'note') {
      const note = text(event.text, 'text')!;
      Object.assign(stamped, { text: note });
      logText = note;
    } else {
      throw new EventError(`unknown event type '${etype}'`);
    }
    stamped.log = logText;
    applyStamped(state, stamped);
    return stamped;
  }
}
