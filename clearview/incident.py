"""Live incident state shared by dispatch, responders and the caller.

State is the fold of an append-only event log. Clients send small events ("room 2-bed2 is
clear", "caller is in 2-bed3"); the server checks the sender's role, stamps the event (sequence
number, time, sender) and broadcasts it. The web client applies the same reducer, so a client can
also run without a server (demo / offline mode) and stay consistent with it.

Roles:
  dispatcher: everything, plus messages to the caller
  responder:  room status, caller location, markers, notes
  caller:     their own location only, and sees nothing but the plain floor plan
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

from .model import Building

ROOM_STATUSES = ("unsearched", "searching", "clear", "victim", "hazard", "threat", "blocked")
STATUS_LABELS = {
    "unsearched": "Not searched",
    "searching": "Searching",
    "clear": "Clear",
    "victim": "Victim found",
    "hazard": "Hazard",
    "threat": "Threat reported",
    "blocked": "Blocked / no access",
}
MARKER_TYPES = ("victim", "hazard", "crew", "note")
CALLER_STATES = ("in_room", "unsure", "outside")
Role = Literal["dispatcher", "responder", "caller"]

PERMISSIONS: dict[str, set[str]] = {
    "dispatcher": {"room_status", "caller_location", "caller_message", "marker_add", "marker_remove", "note"},
    "responder": {"room_status", "caller_location", "marker_add", "marker_remove", "note"},
    "caller": {"caller_location"},
}
CALLER_VISIBLE_EVENTS = {"caller_location", "caller_message", "incident_closed"}
MAX_TEXT = 500


class RoomState(BaseModel):
    status: str
    by: str
    at: str


class CallerLocation(BaseModel):
    state: Literal["in_room", "unsure", "outside"]
    room_id: str | None = None
    note: str | None = None
    source: Role
    by: str
    at: str


class CallerMessage(BaseModel):
    text: str
    by: str
    at: str


class Marker(BaseModel):
    id: str
    type: Literal["victim", "hazard", "crew", "note"]
    floor_id: str
    position: tuple[float, float]
    label: str = ""
    by: str
    at: str


class LogEntry(BaseModel):
    seq: int
    at: str
    by: str
    role: Role
    text: str


class IncidentState(BaseModel):
    id: str
    address: str
    building_id: str | None = None
    cad_ref: str | None = None
    created_at: str
    status: Literal["active", "closed"] = "active"
    rooms: dict[str, RoomState] = Field(default_factory=dict)
    caller: CallerLocation | None = None
    caller_message: CallerMessage | None = None
    markers: list[Marker] = Field(default_factory=list)
    log: list[LogEntry] = Field(default_factory=list)
    seq: int = 0


class EventError(ValueError):
    pass


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_incident(address: str, building_id: str | None, cad_ref: str | None = None) -> IncidentState:
    return IncidentState(
        id="inc-" + uuid.uuid4().hex[:10],
        address=address,
        building_id=building_id,
        cad_ref=cad_ref,
        created_at=now(),
    )


def _text(v: Any, field: str, required: bool = True) -> str | None:
    if v is None or v == "":
        if required:
            raise EventError(f"{field} is required")
        return None
    if not isinstance(v, str):
        raise EventError(f"{field} must be a string")
    v = v.strip()
    if len(v) > MAX_TEXT:
        raise EventError(f"{field} is longer than {MAX_TEXT} characters")
    return v


def _room_label(building: Building | None, room_id: str) -> str:
    if building is None:
        return room_id
    floor = building.room_floor(room_id)
    return f"{building.room(room_id).label} ({floor.name.lower()})"


def apply_event(state: IncidentState, event: dict, *, role: Role, by: str, building: Building | None) -> dict:
    """Validate `event` for `role`, apply it to `state`, and return the stamped event to broadcast."""
    if state.status != "active":
        raise EventError("incident is closed")
    etype = event.get("type")
    if etype not in PERMISSIONS.get(role, set()):
        raise EventError(f"{role} may not send {etype!r}")
    room_ids = {r.id for r in building.all_rooms()} if building else None
    floor_ids = {f.id for f in building.floors} if building else None
    at = now()
    seq = state.seq + 1  # committed only once the event has been validated and applied
    stamped: dict[str, Any] = {"type": etype, "seq": seq, "at": at, "by": by, "role": role}

    if etype == "room_status":
        room_id, status = event.get("room_id"), event.get("status")
        if room_ids is not None and room_id not in room_ids:
            raise EventError("unknown room")
        if status not in ROOM_STATUSES:
            raise EventError("unknown status")
        state.rooms[room_id] = RoomState(status=status, by=by, at=at)
        stamped.update(room_id=room_id, status=status)
        text = f"{_room_label(building, room_id)}: {STATUS_LABELS[status]}"
    elif etype == "caller_location":
        cstate = event.get("state", "in_room")
        if cstate not in CALLER_STATES:
            raise EventError("unknown caller state")
        room_id = event.get("room_id") if cstate == "in_room" else None
        if cstate == "in_room" and (not room_id or (room_ids is not None and room_id not in room_ids)):
            raise EventError("unknown room")
        note = _text(event.get("note"), "note", required=False)
        state.caller = CallerLocation(state=cstate, room_id=room_id, note=note, source=role, by=by, at=at)
        stamped.update(state=cstate, room_id=room_id, note=note)
        where = {
            "in_room": _room_label(building, room_id) if room_id else "",
            "unsure": "location unsure",
            "outside": "outside the building",
        }[cstate]
        who = "Caller reports" if role == "caller" else f"Caller location set by {by}:"
        text = f"{who} {where}" + (f' - "{note}"' if note else "")
    elif etype == "caller_message":
        msg = _text(event.get("text"), "text")
        state.caller_message = CallerMessage(text=msg, by=by, at=at)
        stamped.update(text=msg)
        text = f'Message to caller: "{msg}"'
    elif etype == "marker_add":
        mtype, floor_id, pos = event.get("marker_type"), event.get("floor_id"), event.get("position")
        if mtype not in MARKER_TYPES:
            raise EventError("unknown marker type")
        if floor_ids is not None and floor_id not in floor_ids:
            raise EventError("unknown floor")
        if not (isinstance(pos, (list, tuple)) and len(pos) == 2 and all(isinstance(v, (int, float)) for v in pos)):
            raise EventError("position must be [x, y]")
        label = _text(event.get("label"), "label", required=False) or ""
        marker = Marker(id="m-" + uuid.uuid4().hex[:8], type=mtype, floor_id=floor_id, position=(float(pos[0]), float(pos[1])), label=label, by=by, at=at)
        state.markers.append(marker)
        stamped.update(marker=marker.model_dump(mode="json"))
        text = f"Marker: {mtype}" + (f" - {label}" if label else "")
    elif etype == "marker_remove":
        mid = event.get("marker_id")
        before = len(state.markers)
        state.markers = [m for m in state.markers if m.id != mid]
        if len(state.markers) == before:
            raise EventError("unknown marker")
        stamped.update(marker_id=mid)
        text = "Marker removed"
    elif etype == "note":
        note = _text(event.get("text"), "text")
        stamped.update(text=note)
        text = note or ""
    else:  # pragma: no cover - guarded by PERMISSIONS
        raise EventError(f"unknown event type {etype!r}")

    state.seq = seq
    state.log.append(LogEntry(seq=seq, at=at, by=by, role=role, text=text))
    stamped["log"] = text  # the human-readable log line; clients append it verbatim
    return stamped


def view_for(state: IncidentState, role: Role) -> dict:
    """The incident state a given role may see."""
    data = state.model_dump(mode="json")
    if role == "caller":
        return {k: data[k] for k in ("id", "address", "status", "caller", "caller_message")}
    return data


def building_view_for(building: Building | None, role: Role) -> dict | None:
    """Callers get only the plain floor plan of the building they are in: no hazards, notes,
    sources or entry points."""
    if building is None:
        return None
    data = building.model_dump(mode="json")
    if role == "caller":
        for key in ("hazards", "notes", "sources", "entries", "warnings", "facts", "location"):
            data.pop(key, None)
    return data


def event_visible_to(event: dict, role: Role) -> bool:
    return role != "caller" or event.get("type") in CALLER_VISIBLE_EVENTS
