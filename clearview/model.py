"""The building model: the one data structure every part of ClearView shares.

Geometry is in meters, in a plan frame tied to the street:
  * y = 0 is the street-facing (front) side of the building and +y points toward the back;
  * x increases left to right as seen from the street, looking at the front door.
`front_side` records which compass side the front faces, when that is known.

Every room, opening and stair carries a confidence (0..1) and a source, because a map that
looks certain but is wrong is more dangerous to a crew than no map. The UI must render
low-confidence geometry differently and never present an inferred layout as verified.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

SCHEMA_VERSION = "0.1"

Point = tuple[float, float]

RoomType = Literal[
    "living",
    "family",
    "dining",
    "kitchen",
    "bedroom",
    "bathroom",
    "half_bath",
    "foyer",
    "hallway",
    "closet",
    "laundry",
    "utility",
    "garage",
    "office",
    "rec_room",
    "storage",
    "mudroom",
    "pantry",
    "sunroom",
    "unfinished",
    "attic",
    "other",
]

ROOM_TYPES: tuple[str, ...] = RoomType.__args__  # type: ignore[attr-defined]

# Where a piece of geometry came from, roughly from most to least trustworthy.
Source = Literal[
    "scan",  # resident or agency LiDAR scan (e.g. a phone room-scan export)
    "agency",  # pre-incident plan drawn by the agency
    "tour3d",  # licensed 3D tour / measured floor plan
    "floorplan",  # extracted from a floor plan image in a licensed listing
    "photos",  # placed using evidence from listing photos
    "inferred",  # placed by the layout model from property facts only
    "manual",  # edited by a person in the field
    "synthetic",  # demo data
]

CIRCULATION_TYPES = {"foyer", "hallway", "mudroom"}
HABITABLE_TYPES = {"living", "family", "dining", "kitchen", "bedroom", "office", "rec_room", "sunroom"}
WET_TYPES = {"bathroom", "half_bath", "laundry"}


class Address(BaseModel):
    line1: str
    city: str = ""
    state: str = ""
    postal_code: str = ""

    def one_line(self) -> str:
        parts = [self.line1, self.city, " ".join(p for p in (self.state, self.postal_code) if p)]
        return ", ".join(p for p in parts if p)


class Location(BaseModel):
    lat: float
    lon: float


class Facts(BaseModel):
    """Property facts, typically from the assessor or a licensed listing."""

    stories: float | None = None
    basement: bool | None = None
    basement_finished: bool | None = None
    living_area_m2: float | None = None
    beds: int | None = None
    baths_full: int | None = None
    baths_half: int | None = None
    year_built: int | None = None
    garage_spaces: int | None = None
    construction: str | None = None  # e.g. "wood frame", "masonry"


class Room(BaseModel):
    id: str
    type: RoomType
    label: str
    polygon: list[Point]
    confidence: float = Field(ge=0.0, le=1.0)
    source: Source
    evidence: list[str] = Field(default_factory=list, description="Photo or document ids that support this room.")
    features: list[str] = Field(default_factory=list, description="Things a caller might use to describe the room.")
    # Filled in by clearview.describe.enrich():
    area_m2: float | None = None
    descriptor: str | None = None


OpeningType = Literal["door", "opening", "sliding_door", "garage_door", "window"]


class Opening(BaseModel):
    """A door, window or open passage on a wall segment from a to b."""

    id: str
    type: OpeningType
    a: Point
    b: Point
    rooms: list[str] = Field(description='Room ids on either side; "exterior" for the outside.')
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)


class Floor(BaseModel):
    id: str
    name: str
    level: int = Field(description="-1 basement, 0 ground floor, 1 second floor, ...")
    elevation: float = Field(description="Finished floor height above grade, meters.")
    height: float = Field(default=2.5, description="Floor-to-ceiling height, meters.")
    rooms: list[Room] = Field(default_factory=list)
    openings: list[Opening] = Field(default_factory=list)


class Stair(BaseModel):
    """A straight flight from `start` (foot, on from_floor) to `end` (head, on to_floor)."""

    id: str
    from_floor: str
    to_floor: str
    start: Point
    end: Point
    width: float = 1.0
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)


EntryType = Literal["front_door", "rear_door", "side_door", "garage_door", "patio_door", "window_egress", "other"]


class Entry(BaseModel):
    id: str
    type: EntryType
    floor: str
    position: Point
    label: str
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)


class Hazard(BaseModel):
    id: str
    type: str = Field(description="e.g. gas_meter, electrical_panel, solar_pv, propane, oxygen, pool, wood_stove, window_bars, dog")
    label: str
    floor: str | None = None
    position: Point | None = None
    source: Source = "photos"
    evidence: list[str] = Field(default_factory=list)


NoteCategory = Literal["hazard", "access", "egress", "utility", "structure", "occupant", "other"]


class TacticalNote(BaseModel):
    category: NoteCategory
    text: str
    source: Source = "photos"
    evidence: list[str] = Field(default_factory=list)


class DataSource(BaseModel):
    kind: str = Field(description="e.g. mls_listing, assessor, footprint, resident_scan, agency_preplan, synthetic_demo")
    ref: str | None = None
    captured_at: str | None = Field(default=None, description="ISO date the underlying data was captured.")
    license: str | None = None
    notes: str | None = None


Method = Literal["scan", "agency", "tour3d", "floorplan", "photos", "inferred", "synthetic"]


class Building(BaseModel):
    schema_version: str = SCHEMA_VERSION
    id: str
    address: Address
    location: Location | None = None
    front_side: Literal["south", "north", "east", "west"] | None = None
    facts: Facts = Field(default_factory=Facts)
    floors: list[Floor]
    stairs: list[Stair] = Field(default_factory=list)
    entries: list[Entry] = Field(default_factory=list)
    hazards: list[Hazard] = Field(default_factory=list)
    notes: list[TacticalNote] = Field(default_factory=list)
    sources: list[DataSource] = Field(default_factory=list)
    method: Method
    generated_at: str
    overall_confidence: float = Field(ge=0.0, le=1.0)
    warnings: list[str] = Field(default_factory=list)

    def floor(self, floor_id: str) -> Floor:
        for f in self.floors:
            if f.id == floor_id:
                return f
        raise KeyError(floor_id)

    def room(self, room_id: str) -> Room:
        for f in self.floors:
            for r in f.rooms:
                if r.id == room_id:
                    return r
        raise KeyError(room_id)

    def room_floor(self, room_id: str) -> Floor:
        for f in self.floors:
            if any(r.id == room_id for r in f.rooms):
                return f
        raise KeyError(room_id)

    def all_rooms(self) -> list[Room]:
        return [r for f in self.floors for r in f.rooms]
