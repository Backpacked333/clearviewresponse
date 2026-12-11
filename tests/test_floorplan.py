"""Floor-plan reading -> measured building model, using a reading shaped like Claude's output."""

from clearview import geometry as g
from clearview.floorplan import attach_photo_evidence, reading_to_building
from clearview.model import Address, Facts
from clearview.validate import validate
from clearview.vision.schemas import FloorPlanReading, PhotoObservation, TacticalSeen

PX = 40  # pixels per meter in the synthetic plan image
SIZE = (1000, 420)


def px(x_off: float, pts: list[tuple[float, float]], jitter: float = 0.0):
    """Plan meters (y up, front at y=0) -> image pixels (y down, front at the bottom)."""
    out = []
    for i, (x, y) in enumerate(pts):
        j = jitter if i % 2 else -jitter
        out.append({"x": x_off + x * PX + j, "y": 50 + (8 - y) * PX - j})
    return out


def rect(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def room(x_off, label, type_, pts, dims=None):
    return {
        "label": label,
        "type": type_,
        "polygon": px(x_off, pts, jitter=2.0),
        "dimensions_text": None,
        "dim_a_m": dims[0] if dims else None,
        "dim_b_m": dims[1] if dims else None,
    }


def opening(x_off, type_, a, b, between):
    pa, pb = px(x_off, [a, b])
    return {"type": type_, "a": pa, "b": pb, "between": between}


MAIN, UP = 50, 550
READING = FloorPlanReading.model_validate(
    {
        "is_floor_plan": True,
        "total_area_text": None,
        "notes": "",
        "floors": [
            {
                "name": "MAIN LEVEL",
                "floor": "main",
                "front_edge": "bottom",
                "rooms": [
                    room(MAIN, "LIVING", "living", rect(0, 0, 4, 5), (4.0, 5.0)),
                    room(MAIN, "FOYER", "foyer", rect(4, 0, 6, 3)),
                    room(MAIN, "DINING", "dining", rect(6, 0, 10, 4), (4.0, 4.0)),
                    room(MAIN, "KITCHEN", "kitchen", rect(6, 4, 10, 8)),
                    room(MAIN, "FAMILY", "family", rect(0, 5, 4, 8)),
                    room(MAIN, "HALL", "hallway", [(4, 3), (5, 3), (5, 7), (6, 7), (6, 8), (4, 8)]),
                ],
                "openings": [
                    opening(MAIN, "door", (4.6, 0), (5.4, 0), ["FOYER", "exterior"]),
                    opening(MAIN, "opening", (4, 0.8), (4, 2.2), ["FOYER", "LIVING"]),
                    opening(MAIN, "opening", (6, 0.8), (6, 2.2), ["FOYER", "DINING"]),
                    opening(MAIN, "opening", (4, 3), (5, 3), ["FOYER", "HALL"]),
                    opening(MAIN, "door", (4, 5.5), (4, 6.3), ["HALL", "FAMILY"]),
                    opening(MAIN, "door", (6, 7.1), (6, 7.9), ["HALL", "KITCHEN"]),
                    opening(MAIN, "opening", (7, 4), (9, 4), ["DINING", "KITCHEN"]),
                    opening(MAIN, "door", (8.5, 8), (9.4, 8), ["KITCHEN", "exterior"]),
                    opening(MAIN, "window", (1, 0), (3, 0), ["LIVING", "exterior"]),
                ],
                "stairs": [{"polygon": px(MAIN, rect(5, 3, 6, 7)), "marked": "up"}],
            },
            {
                "name": "UPPER LEVEL",
                "floor": "upper",
                "front_edge": "bottom",
                "rooms": [
                    room(UP, "BEDROOM 1", "bedroom", rect(0, 0, 4, 5), (4.0, 5.0)),
                    room(UP, "BEDROOM 2", "bedroom", rect(6, 0, 10, 4), (4.0, 4.0)),
                    room(UP, "BATH", "bathroom", rect(6, 4, 10, 8)),
                    room(UP, "BEDROOM 3", "bedroom", rect(0, 5, 4, 8)),
                    room(UP, "HALL", "hallway", [(4, 0), (6, 0), (6, 3), (5, 3), (5, 7), (6, 7), (6, 8), (4, 8)]),
                ],
                "openings": [
                    opening(UP, "door", (4, 1.0), (4, 1.8), ["HALL", "BEDROOM 1"]),
                    opening(UP, "door", (4, 6.0), (4, 6.8), ["HALL", "BEDROOM 3"]),
                    opening(UP, "door", (6, 1.0), (6, 1.8), ["HALL", "BEDROOM 2"]),
                    opening(UP, "door", (6, 7.1), (6, 7.9), ["HALL", "BATH"]),
                ],
                "stairs": [{"polygon": px(UP, rect(5, 3, 6, 7)), "marked": "down"}],
            },
        ],
    }
)


def build():
    return reading_to_building([(READING, SIZE)], building_id="fp", address=Address(line1="2 Plan St"), facts=Facts(stories=2, beds=3))


def test_plan_is_scaled_snapped_and_valid():
    b = build()
    assert b.method == "floorplan"
    assert [f.id for f in b.floors] == ["1", "2"]
    assert validate(b) == []
    living = next(r for r in b.floor("1").rooms if r.type == "living")
    assert abs(living.area_m2 - 20.0) < 0.6  # 4 m x 5 m despite pixel jitter
    assert living.label == "Living"  # ALL-CAPS plan labels are title-cased
    assert all(r.confidence == 0.8 for r in b.all_rooms())  # scale came from printed dimensions


def test_stair_connects_foyer_to_upper_hall():
    b = build()
    (s,) = b.stairs
    assert (s.from_floor, s.to_floor) == ("1", "2")
    assert s.start[1] < s.end[1]  # foot on the foyer side, head toward the back
    hall = next(r for r in b.floor("2").rooms if r.type == "hallway")
    assert "top of the stairs" in hall.descriptor


def test_entries_and_descriptors():
    b = build()
    types = sorted(e.type for e in b.entries)
    assert types == ["front_door", "rear_door"]
    bed1 = next(r for r in b.floor("2").rooms if r.label == "Bedroom 1")
    assert bed1.descriptor.startswith("Upstairs · front-left corner · above the living")


def test_photo_evidence_attaches_to_unique_room():
    b = build()
    obs = PhotoObservation(
        photo_id="p07",
        scene="interior",
        room_type="kitchen",
        room_label="Kitchen",
        floor="main",
        floor_evidence="",
        approx_width_m=None,
        approx_depth_m=None,
        openings=[],
        adjacent_spaces=[],
        distinguishing_features=["island"],
        tactical=[TacticalSeen(category="hazard", text="Gas range.")],
        confidence=0.9,
    )
    attach_photo_evidence(b, [obs])
    kitchen = next(r for r in b.all_rooms() if r.type == "kitchen")
    assert "p07" in kitchen.evidence and "island" in kitchen.features
    assert any(n.text == "Gas range." for n in b.notes)


def test_scale_falls_back_to_living_area():
    stripped = READING.model_copy(deep=True)
    for f in stripped.floors:
        for r in f.rooms:
            r.dim_a_m = r.dim_b_m = None
    b = reading_to_building([(stripped, SIZE)], building_id="fp", address=Address(line1="2 Plan St"), facts=Facts(living_area_m2=160))
    total = sum(g.area(r.polygon) for r in b.all_rooms())
    assert abs(total - 160) < 3
    assert any("living area" in w for w in b.warnings)
