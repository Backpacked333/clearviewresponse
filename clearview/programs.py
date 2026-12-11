"""Build a room program for layout synthesis from the best evidence available.

Start from what the property facts imply (default_program), then overlay rooms the listing
lists (RESO room data) or Claude identified in the photos: those replace the matching implied
room (same type, same floor), carry their evidence and confidence, and steer which side of the
house the room goes on.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .ingest.base import ListingRoom
from .model import Facts, Hazard, TacticalNote
from .synthesize import Program, ProgramRoom, default_program
from .vision.schemas import HouseProgram

LEVEL_OF_FLOOR = {"basement": -1, "main": 0, "unknown": 0, "upper": 1, "third": 2, "attic": 2}
FLOOR_ID = {-1: "B", 0: "1", 1: "2", 2: "3"}
LEFT = {"left", "front_left", "back_left"}
RIGHT = {"right", "front_right", "back_right"}
FRONT = {"front", "front_left", "front_right"}
BACK = {"back", "back_left", "back_right"}
DEFAULT_AREA = {
    "living": 20, "family": 18, "dining": 14, "kitchen": 16, "bedroom": 12, "bathroom": 5, "half_bath": 3,
    "foyer": 6, "closet": 3, "laundry": 4, "utility": 10, "garage": 40, "office": 10, "rec_room": 28,
    "storage": 8, "mudroom": 5, "pantry": 3, "sunroom": 14, "unfinished": 40, "attic": 30, "other": 10,
}  # fmt: skip


@dataclass
class Item:
    type: str
    label: str
    level: int
    area: float | None = None
    side: str = "unknown"
    attach_to: str | None = None
    confidence: float = 0.35
    evidence: list[str] = field(default_factory=list)
    features: list[str] = field(default_factory=list)


def _wing_area(p: Program, level: int, zone: str) -> float:
    return sum(r.target_area for r in p.rooms if r.level == level and r.zone == zone)


def apply_items(p: Program, items: list[Item]) -> Program:
    claimed: set[int] = set()
    side_rank: dict[int, int] = {}

    def take(pred) -> ProgramRoom | None:
        for r in p.rooms:
            if id(r) not in claimed and pred(r):
                claimed.add(id(r))
                return r
        return None

    for it in items:
        same_label = lambda r: r.type == it.type and r.level == it.level and r.label.lower() == it.label.lower()  # noqa: E731
        r = take(same_label) or take(lambda r: r.type == it.type and r.level == it.level)
        if r is None:
            r = take(lambda r: r.type == it.type and r.zone != "garage")
            if r is not None:
                r.level = it.level
                if it.level < 0 or r.zone in ("spine_front", "spine_back"):
                    r.zone = None
        if r is None:
            r = ProgramRoom(it.type, it.label, it.level, it.area or DEFAULT_AREA.get(it.type, 10), zone=None)
            p.rooms.append(r)
            claimed.add(id(r))
        r.label = it.label
        if it.area:
            r.target_area = it.area
        r.confidence = max(r.confidence, it.confidence)
        r.evidence = list(dict.fromkeys(r.evidence + it.evidence))
        r.features = list(dict.fromkeys(r.features + it.features))
        if it.attach_to:
            r.attach_to = it.attach_to
        if r.type == "garage":
            r.zone = "garage"
        elif it.side in LEFT:
            r.zone = "left"
        elif it.side in RIGHT:
            r.zone = "right"
        side_rank[id(r)] = 0 if it.side in FRONT else (2 if it.side in BACK else 1)

    # Rooms with no zone go to the lighter wing on their floor.
    for r in p.rooms:
        if r.zone is None:
            r.zone = "left" if _wing_area(p, r.level, "left") <= _wing_area(p, r.level, "right") else "right"
    # Front rooms first, back rooms last, within each wing (layout places rooms front to back).
    order = {id(r): i for i, r in enumerate(p.rooms)}
    p.rooms.sort(key=lambda r: (r.level, r.zone or "", side_rank.get(id(r), 1), order[id(r)]))
    return p


def _merged_facts(facts: Facts, hp: HouseProgram) -> Facts:
    f = facts.model_copy()
    f.stories = f.stories or hp.stories_above_grade
    if f.basement is None:
        f.basement = hp.has_basement
    if f.basement_finished is None:
        f.basement_finished = hp.basement_finished
    if f.garage_spaces is None:
        f.garage_spaces = hp.garage_spaces
    return f


def program_from_house(hp: HouseProgram, facts: Facts) -> Program:
    """Room program from Claude's reading of the listing photos (plus the facts)."""
    f = _merged_facts(facts, hp)
    p = default_program(f)
    if hp.garage_side in ("left", "right"):
        p.garage_side = hp.garage_side
    stories = p.levels_above_grade
    labels = {r.key: r.label for r in hp.rooms}
    items = []
    for r in hp.rooms:
        if r.type == "hallway":
            continue
        level = LEVEL_OF_FLOOR[r.floor]
        level = min(level, stories - 1) if level >= 0 else (-1 if p.basement else 0)
        items.append(
            Item(
                type=r.type,
                label=r.label,
                level=level,
                area=r.approx_area_m2,
                side=r.side,
                attach_to=labels.get(r.attached_to or ""),
                confidence=max(0.1, min(r.confidence, 1.0)) * (0.6 if r.evidence_photo_ids else 0.4),
                evidence=r.evidence_photo_ids,
                features=r.features,
            )
        )
    apply_items(p, items)
    for n in hp.notes:
        p.notes.append(TacticalNote(category=n.category, text=n.text, source="photos", evidence=n.evidence_photo_ids))
    for i, h in enumerate(hp.hazards):
        lvl = LEVEL_OF_FLOOR.get(h.floor, 0)
        p.hazards.append(
            Hazard(id=f"h{i + 1}", type=h.type, label=h.label, floor=FLOOR_ID.get(lvl) if h.floor != "unknown" else None, source="photos", evidence=h.evidence_photo_ids)
        )
    return p


LISTING_TYPES = [  # first match wins, so bathrooms are tested before "primary" bedrooms
    (r"half|powder|1/2", "half_bath", None),
    (r"(primary|master|owner).*bath", "bathroom", "Primary bath"),
    (r"bath", "bathroom", None),
    (r"primary|master|owner", "bedroom", "Primary bedroom"),
    (r"bed", "bedroom", None),
    (r"kitchen", "kitchen", None),
    (r"dining", "dining", None),
    (r"living|great", "living", None),
    (r"family|\bden\b", "family", None),
    (r"office|study|library", "office", None),
    (r"laundry", "laundry", None),
    (r"mud", "mudroom", None),
    (r"rec|bonus|game|media", "rec_room", None),
    (r"sun|florida", "sunroom", None),
    (r"utility|mechanical", "utility", None),
    (r"foyer|entry", "foyer", None),
    (r"pantry", "pantry", None),
]


def _listing_level(level: str | None) -> int:
    s = (level or "").lower()
    if any(k in s for k in ("basement", "lower")):
        return -1
    if any(k in s for k in ("third", "3")):
        return 2
    if any(k in s for k in ("upper", "second", "2")):
        return 1
    return 0


def program_from_listing(rooms: list[ListingRoom], facts: Facts) -> Program:
    """Room program from the listing's room table (type, level, dimensions) plus the facts."""
    p = default_program(facts)
    items = []
    for lr in rooms:
        name = lr.type.strip()
        for pattern, rtype, label in LISTING_TYPES:
            if re.search(pattern, name, re.I):
                break
        else:
            continue
        level = _listing_level(lr.level)
        if level < 0 and not p.basement:
            continue
        level = min(level, p.levels_above_grade - 1) if level >= 0 else level
        area = lr.length_m * lr.width_m if lr.length_m and lr.width_m else None
        items.append(Item(type=rtype, label=label or name.title(), level=level, area=area, confidence=0.4, evidence=["listing-rooms"]))
    return apply_items(p, items)
