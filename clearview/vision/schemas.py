"""Structured outputs Claude returns when reading listing photos and floor-plan images.

These are deliberately plain (no numeric constraints, no recursion) so they work as strict JSON
schemas for structured outputs. Guidance lives in the field descriptions.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from ..model import EntryType, NoteCategory, RoomType

FloorName = Literal["basement", "main", "upper", "third", "attic", "unknown"]
Side = Literal["front", "back", "left", "right", "front_left", "front_right", "back_left", "back_right", "center", "unknown"]


# ---------------------------------------------------------------- per-photo observations


class OpeningSeen(BaseModel):
    type: Literal["door", "doorway", "window", "sliding_door", "garage_door", "stairs_up", "stairs_down"]
    where_in_photo: Literal["left", "center", "right"]
    leads_to: str = Field(description="What is visible through it or where it most likely leads: 'hallway', 'back yard', 'dining room', 'unknown'.")


class TacticalSeen(BaseModel):
    category: NoteCategory
    text: str = Field(description="One short factual sentence a firefighter or officer could act on.")


class PhotoObservation(BaseModel):
    photo_id: str = Field(description="The id given for the photo, copied exactly.")
    scene: Literal["interior", "exterior_front", "exterior_rear", "exterior_side", "aerial", "floor_plan", "site_plan", "other"]
    room_type: RoomType | None = Field(description="Room type for interior photos; null for exteriors and plans.")
    room_label: str | None = Field(description="Natural name, e.g. 'Primary bedroom', 'Kitchen', 'Basement rec room'.")
    floor: FloorName = Field(description="Which floor the photo was taken on.")
    floor_evidence: str = Field(description="Why you chose the floor (e.g. 'window wells at ceiling height', 'view over the roof of the porch'), or 'no evidence'.")
    approx_width_m: float | None = Field(description="Rough room width in meters if furniture/doors make it estimable, else null.")
    approx_depth_m: float | None = Field(description="Rough room depth in meters if estimable, else null.")
    openings: list[OpeningSeen]
    adjacent_spaces: list[str] = Field(description="Other rooms visible from this one and how they connect, e.g. 'kitchen through wide opening on the right'.")
    distinguishing_features: list[str] = Field(description="Fixed features a resident might use to name the room: 'bay window', 'fireplace', 'sloped ceiling', 'balcony'. No furniture brands or personal items.")
    tactical: list[TacticalSeen] = Field(description="Hazards, access/egress obstacles, utility shutoffs and structural concerns visible in the photo.")
    confidence: float = Field(description="0 to 1: how sure you are of room_type and floor.")


class PhotoBatch(BaseModel):
    photos: list[PhotoObservation]


# ---------------------------------------------------------------- house-level room program


class ProgramRoomOut(BaseModel):
    key: str = Field(description="Short unique key, e.g. 'bed_upper_front_left'.")
    type: RoomType
    label: str = Field(description="Name a resident would use: 'Primary bedroom', 'Bedroom 2', 'Kitchen'.")
    floor: FloorName
    approx_area_m2: float | None
    side: Side = Field(description="Where the room is, as seen from the street looking at the front door.")
    attached_to: str | None = Field(description="Key of the room this one opens into (en-suite bath, walk-in closet), else null.")
    features: list[str]
    evidence_photo_ids: list[str]
    confidence: float = Field(description="0 to 1: how sure you are that this room exists on this floor.")


class EntryOut(BaseModel):
    type: EntryType
    side: Side
    floor: FloorName
    description: str
    evidence_photo_ids: list[str]


class HazardOut(BaseModel):
    type: str = Field(description="gas_meter, electrical_panel, solar_pv, propane, oxygen, pool, wood_stove, window_bars, dog, other")
    label: str
    floor: FloorName
    evidence_photo_ids: list[str]


class NoteOut(BaseModel):
    category: NoteCategory
    text: str
    evidence_photo_ids: list[str]


class HouseProgram(BaseModel):
    stories_above_grade: int
    has_basement: bool
    basement_finished: bool | None
    garage_spaces: int
    garage_side: Literal["left", "right", "none", "unknown"]
    rooms: list[ProgramRoomOut] = Field(description="Every room you believe exists, including ones only implied by the facts (mark those with low confidence and no evidence). Do not list hallways or stairs.")
    entries: list[EntryOut]
    hazards: list[HazardOut]
    notes: list[NoteOut]
    summary: str = Field(description="Two sentences on the layout for a crew about to enter.")


# ---------------------------------------------------------------- floor-plan images


class PixelPoint(BaseModel):
    x: float = Field(description="Pixels from the left edge of the image.")
    y: float = Field(description="Pixels from the top edge of the image.")


class PlanRoom(BaseModel):
    label: str = Field(description="Room name as printed on the plan (numbered if the same name appears twice on this floor), or a descriptive name if unlabeled.")
    type: RoomType
    polygon: list[PixelPoint] = Field(description="Room outline corners in order, along the wall centerlines, in absolute pixels of the image you were given.")
    dimensions_text: str | None = Field(description="Dimension label exactly as printed, e.g. 12'4\" x 11'0\" or 3.7 x 3.4 m; null if none.")
    dim_a_m: float | None = Field(description="First printed dimension converted to meters, or null.")
    dim_b_m: float | None = Field(description="Second printed dimension converted to meters, or null.")


class PlanOpening(BaseModel):
    type: Literal["door", "opening", "sliding_door", "garage_door", "window"]
    a: PixelPoint
    b: PixelPoint
    between: list[str] = Field(description="Labels of the two rooms it connects, or a room label and 'exterior'.")


class PlanStair(BaseModel):
    polygon: list[PixelPoint]
    marked: Literal["up", "down", "unknown"] = Field(description="Arrow or UP/DN marking on this floor's plan.")


class PlanFloor(BaseModel):
    name: str = Field(description="Floor name as printed, e.g. 'Main Level'.")
    floor: FloorName
    rooms: list[PlanRoom]
    openings: list[PlanOpening]
    stairs: list[PlanStair]
    front_edge: Literal["bottom", "top", "left", "right", "unknown"] = Field(description="Image edge the front door / street side is on.")


class FloorPlanReading(BaseModel):
    is_floor_plan: bool
    floors: list[PlanFloor]
    total_area_text: str | None
    notes: str = Field(description="Anything unreadable or ambiguous that a person should check.")
