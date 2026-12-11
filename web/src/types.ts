// Mirrors clearview/model.py (Building) and clearview/incident.py (live incident protocol).

export type Point = [number, number];

export type RoomType =
  | 'living'
  | 'family'
  | 'dining'
  | 'kitchen'
  | 'bedroom'
  | 'bathroom'
  | 'half_bath'
  | 'foyer'
  | 'hallway'
  | 'closet'
  | 'laundry'
  | 'utility'
  | 'garage'
  | 'office'
  | 'rec_room'
  | 'storage'
  | 'mudroom'
  | 'pantry'
  | 'sunroom'
  | 'unfinished'
  | 'attic'
  | 'other';

export type Source = 'scan' | 'agency' | 'tour3d' | 'floorplan' | 'photos' | 'inferred' | 'manual' | 'synthetic';
export type Method = 'scan' | 'agency' | 'tour3d' | 'floorplan' | 'photos' | 'inferred' | 'synthetic';

export interface Address {
  line1: string;
  city: string;
  state: string;
  postal_code: string;
}

export interface Facts {
  stories?: number | null;
  basement?: boolean | null;
  basement_finished?: boolean | null;
  living_area_m2?: number | null;
  beds?: number | null;
  baths_full?: number | null;
  baths_half?: number | null;
  year_built?: number | null;
  garage_spaces?: number | null;
  construction?: string | null;
}

export interface Room {
  id: string;
  type: RoomType;
  label: string;
  polygon: Point[];
  confidence: number;
  source: Source;
  evidence: string[];
  features: string[];
  area_m2?: number | null;
  descriptor?: string | null;
}

export type OpeningType = 'door' | 'opening' | 'sliding_door' | 'garage_door' | 'window';

export interface Opening {
  id: string;
  type: OpeningType;
  a: Point;
  b: Point;
  rooms: string[];
  confidence: number;
}

export interface Floor {
  id: string;
  name: string;
  level: number;
  elevation: number;
  height: number;
  rooms: Room[];
  openings: Opening[];
}

export interface Stair {
  id: string;
  from_floor: string;
  to_floor: string;
  start: Point;
  end: Point;
  width: number;
  confidence: number;
}

export type EntryType = 'front_door' | 'rear_door' | 'side_door' | 'garage_door' | 'patio_door' | 'window_egress' | 'other';

export interface Entry {
  id: string;
  type: EntryType;
  floor: string;
  position: Point;
  label: string;
  confidence: number;
}

export interface Hazard {
  id: string;
  type: string;
  label: string;
  floor?: string | null;
  position?: Point | null;
  source: Source;
  evidence: string[];
}

export type NoteCategory = 'hazard' | 'access' | 'egress' | 'utility' | 'structure' | 'occupant' | 'other';

export interface TacticalNote {
  category: NoteCategory;
  text: string;
  source: Source;
  evidence: string[];
}

export interface DataSource {
  kind: string;
  ref?: string | null;
  captured_at?: string | null;
  license?: string | null;
  notes?: string | null;
}

/** Callers receive a redacted building: no entries, hazards, notes, sources, warnings, facts or location. */
export interface Building {
  schema_version: string;
  id: string;
  address: Address;
  location?: { lat: number; lon: number } | null;
  front_side?: 'south' | 'north' | 'east' | 'west' | null;
  facts?: Facts;
  floors: Floor[];
  stairs: Stair[];
  entries?: Entry[];
  hazards?: Hazard[];
  notes?: TacticalNote[];
  sources?: DataSource[];
  method: Method;
  generated_at: string;
  overall_confidence: number;
  warnings?: string[];
}

// ---------------------------------------------------------------- live incident

export type Role = 'dispatcher' | 'responder' | 'caller';
export type RoomStatus = 'unsearched' | 'searching' | 'clear' | 'victim' | 'hazard' | 'threat' | 'blocked';
export type CallerState = 'in_room' | 'unsure' | 'outside';
export type MarkerType = 'victim' | 'hazard' | 'crew' | 'note';

export interface RoomState {
  status: RoomStatus;
  by: string;
  at: string;
}

export interface CallerLocation {
  state: CallerState;
  room_id: string | null;
  note: string | null;
  source: Role;
  by: string;
  at: string;
}

export interface CallerMessage {
  text: string;
  by: string;
  at: string;
}

export interface Marker {
  id: string;
  type: MarkerType;
  floor_id: string;
  position: Point;
  label: string;
  by: string;
  at: string;
}

export interface LogEntry {
  seq: number;
  at: string;
  by: string;
  role: Role;
  text: string;
}

/** The caller's view only carries id, address, status, caller and caller_message. */
export interface IncidentState {
  id: string;
  address: string;
  building_id?: string | null;
  cad_ref?: string | null;
  created_at?: string;
  status: 'active' | 'closed';
  rooms: Record<string, RoomState>;
  caller: CallerLocation | null;
  caller_message: CallerMessage | null;
  markers: Marker[];
  log: LogEntry[];
  seq: number;
}

/** Events a client sends. */
export type OutEvent =
  | { type: 'room_status'; room_id: string; status: RoomStatus }
  | { type: 'caller_location'; state: CallerState; room_id?: string | null; note?: string | null }
  | { type: 'caller_message'; text: string }
  | { type: 'marker_add'; marker_type: MarkerType; floor_id: string; position: Point; label?: string }
  | { type: 'marker_remove'; marker_id: string }
  | { type: 'note'; text: string };

/** An event after the server validated and stamped it. */
export interface StampedEvent {
  type: string;
  seq: number;
  at: string;
  by: string;
  role: Role;
  log?: string;
  room_id?: string | null;
  status?: RoomStatus;
  state?: CallerState;
  note?: string | null;
  text?: string;
  marker?: Marker;
  marker_id?: string;
}

export interface Snapshot {
  role: Role;
  you: string;
  incident: Partial<IncidentState> & { id: string; address: string; status: 'active' | 'closed' };
}

export type ServerMessage =
  | ({ type: 'snapshot' } & Snapshot)
  | { type: 'event'; event: StampedEvent }
  | { type: 'error'; message: string }
  | { type: 'closed' };
