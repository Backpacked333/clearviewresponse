"""Build the demo building: a fictional two-storey house with a finished basement and garage.

The demo mimics what the pipeline produces for a typical listing: main and upper floors read
from a listing floor-plan image (high confidence), the basement placed from photos (lower
confidence). Run:  python scripts/make_demo.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from clearview import geometry as g  # noqa: E402
from clearview.describe import enrich  # noqa: E402
from clearview.model import (  # noqa: E402
    Address,
    Building,
    DataSource,
    Entry,
    Facts,
    Floor,
    Hazard,
    Opening,
    Room,
    Stair,
    TacticalNote,
)
from clearview.validate import validate  # noqa: E402


def room(id, type, label, rects, conf, source, evidence=(), features=()):
    return Room(
        id=id,
        type=type,
        label=label,
        polygon=g.rect_union_outline(rects),
        confidence=conf,
        source=source,
        evidence=list(evidence),
        features=list(features),
    )


def op(id, type, a, b, rooms, conf):
    return Opening(id=id, type=type, a=a, b=b, rooms=rooms, confidence=conf)


FP = "floorplan"

basement = Floor(
    id="B",
    name="Basement",
    level=-1,
    elevation=-2.55,
    height=2.3,
    rooms=[
        room("B-rec", "rec_room", "Rec room", [(0, 0, 6.6, 2.6), (0, 2.6, 5.6, 5.0)], 0.55, "photos", ["p14", "p15"], ["carpet", "wet bar"]),
        room("B-bed4", "bedroom", "Bedroom 4", [(0, 5.0, 4.2, 8.5)], 0.5, "photos", ["p16"], ["egress window in a window well"]),
        room("B-storage", "storage", "Storage", [(4.2, 5.0, 5.6, 8.5), (5.6, 6.2, 6.6, 8.5)], 0.35, "inferred"),
        room("B-unfinished", "unfinished", "Unfinished storage", [(6.6, 0, 11, 4.2)], 0.45, "photos", ["p17"]),
        room("B-utility", "utility", "Utility room", [(6.6, 4.2, 11, 8.5)], 0.55, "photos", ["p18"], ["gas furnace", "water heater", "electrical panel"]),
    ],
    openings=[
        op("B-o1", "door", (2.4, 5.0), (3.25, 5.0), ["B-rec", "B-bed4"], 0.4),
        op("B-o2", "door", (4.5, 5.0), (5.3, 5.0), ["B-rec", "B-storage"], 0.35),
        op("B-o3", "door", (6.6, 0.8), (6.6, 1.65), ["B-rec", "B-unfinished"], 0.4),
        op("B-o4", "door", (8.0, 4.2), (8.85, 4.2), ["B-unfinished", "B-utility"], 0.45),
        op("B-w1", "window", (1.5, 0), (2.4, 0), ["B-rec", "exterior"], 0.4),
        op("B-w2", "window", (0, 6.2), (0, 7.2), ["B-bed4", "exterior"], 0.6),
        op("B-w3", "window", (8.5, 0), (9.3, 0), ["B-unfinished", "exterior"], 0.4),
        op("B-w4", "window", (11, 6.0), (11, 6.8), ["B-utility", "exterior"], 0.4),
    ],
)

main = Floor(
    id="1",
    name="Main floor",
    level=0,
    elevation=0.0,
    height=2.7,
    rooms=[
        room("1-foyer", "foyer", "Foyer", [(4.2, 0, 6.6, 2.6)], 0.85, FP, ["p02", "fp1"]),
        room("1-hall", "hallway", "Hall", [(4.2, 2.6, 5.6, 6.2)], 0.85, FP, ["fp1"]),
        room("1-rear-hall", "hallway", "Rear hall", [(4.2, 6.2, 6.6, 7.0)], 0.8, FP, ["fp1"]),
        room("1-half-bath", "half_bath", "Half bath", [(4.2, 7.0, 6.6, 8.5)], 0.8, FP, ["fp1", "p11"]),
        room("1-living", "living", "Living room", [(0, 0, 4.2, 5.0)], 0.85, FP, ["fp1", "p03", "p04"], ["fireplace", "bay window facing the street"]),
        room("1-family", "family", "Family room", [(0, 5.0, 4.2, 8.5)], 0.85, FP, ["fp1", "p05"], ["sliding door to the back deck"]),
        room("1-dining", "dining", "Dining room", [(6.6, 0, 11, 4.2)], 0.85, FP, ["fp1", "p06"]),
        room("1-kitchen", "kitchen", "Kitchen", [(6.6, 4.2, 11, 8.5)], 0.85, FP, ["fp1", "p07", "p08"], ["island", "gas range"]),
        room("1-garage", "garage", "Garage", [(11, 0, 17, 6.5)], 0.7, "photos", ["p01", "assessor"], ["2-car"]),
    ],
    openings=[
        op("1-o1", "door", (5.0, 0), (5.9, 0), ["1-foyer", "exterior"], 0.85),
        op("1-o2", "opening", (4.2, 0.6), (4.2, 2.2), ["1-foyer", "1-living"], 0.8),
        op("1-o3", "opening", (6.6, 0.6), (6.6, 2.2), ["1-foyer", "1-dining"], 0.8),
        op("1-o4", "opening", (4.2, 2.6), (6.6, 2.6), ["1-foyer", "1-hall"], 0.8),
        op("1-o5", "opening", (4.2, 6.2), (5.6, 6.2), ["1-hall", "1-rear-hall"], 0.8),
        op("1-o6", "door", (5.7, 6.2), (6.5, 6.2), ["1-rear-hall"], 0.6),  # door to the basement stair
        op("1-o7", "door", (6.6, 6.25), (6.6, 6.95), ["1-rear-hall", "1-kitchen"], 0.8),
        op("1-o8", "door", (4.8, 7.0), (5.55, 7.0), ["1-rear-hall", "1-half-bath"], 0.8),
        op("1-o9", "opening", (1.0, 5.0), (3.2, 5.0), ["1-living", "1-family"], 0.8),
        op("1-o10", "door", (4.2, 5.2), (4.2, 6.0), ["1-family", "1-hall"], 0.75),
        op("1-o11", "opening", (7.4, 4.2), (9.2, 4.2), ["1-dining", "1-kitchen"], 0.8),
        op("1-o12", "door", (11, 5.1), (11, 5.95), ["1-kitchen", "1-garage"], 0.75),
        op("1-o13", "door", (9.6, 8.5), (10.5, 8.5), ["1-kitchen", "exterior"], 0.8),
        op("1-o14", "sliding_door", (1.2, 8.5), (3.0, 8.5), ["1-family", "exterior"], 0.8),
        op("1-o15", "garage_door", (11.8, 0), (16.2, 0), ["1-garage", "exterior"], 0.85),
        op("1-o16", "door", (17, 4.8), (17, 5.65), ["1-garage", "exterior"], 0.6),
        op("1-w1", "window", (0.8, 0), (3.2, 0), ["1-living", "exterior"], 0.8),
        op("1-w2", "window", (0, 1.5), (0, 3.5), ["1-living", "exterior"], 0.7),
        op("1-w3", "window", (0, 5.8), (0, 7.6), ["1-family", "exterior"], 0.7),
        op("1-w4", "window", (7.4, 0), (10.2, 0), ["1-dining", "exterior"], 0.8),
        op("1-w5", "window", (7.4, 8.5), (9.0, 8.5), ["1-kitchen", "exterior"], 0.8),
        op("1-w6", "window", (5.0, 8.5), (5.6, 8.5), ["1-half-bath", "exterior"], 0.6),
        op("1-w7", "window", (17, 1.5), (17, 2.5), ["1-garage", "exterior"], 0.5),
    ],
)

upper = Floor(
    id="2",
    name="Upstairs",
    level=1,
    elevation=2.95,
    height=2.5,
    rooms=[
        room("2-bed2", "bedroom", "Bedroom 2", [(0, 0, 4.2, 4.0)], 0.85, FP, ["fp1", "p12"], ["windows on the front and side"]),
        room("2-bed3", "bedroom", "Bedroom 3", [(0, 4.0, 4.2, 8.5)], 0.85, FP, ["fp1", "p13"], ["window over the back yard"]),
        room("2-linen", "closet", "Linen closet", [(4.2, 0, 6.6, 1.4)], 0.8, FP, ["fp1"]),
        room("2-hall", "hallway", "Hall", [(4.2, 1.4, 6.6, 2.6), (4.2, 2.6, 5.6, 6.2), (4.2, 6.2, 6.6, 7.0)], 0.85, FP, ["fp1"]),
        room("2-hall-bath", "bathroom", "Hall bath", [(4.2, 7.0, 6.6, 8.5)], 0.8, FP, ["fp1"]),
        room("2-primary", "bedroom", "Primary bedroom", [(6.6, 0, 11, 4.6)], 0.85, FP, ["fp1", "p09"], ["en-suite bath", "walk-in closet"]),
        room("2-wic", "closet", "Walk-in closet", [(6.6, 4.6, 8.4, 8.5)], 0.8, FP, ["fp1"]),
        room("2-primary-bath", "bathroom", "Primary bath", [(8.4, 4.6, 11, 8.5)], 0.8, FP, ["fp1", "p10"], ["jetted tub"]),
    ],
    openings=[
        op("2-o1", "door", (4.2, 2.2), (4.2, 3.0), ["2-bed2", "2-hall"], 0.8),
        op("2-o2", "door", (4.2, 5.0), (4.2, 5.8), ["2-bed3", "2-hall"], 0.8),
        op("2-o3", "door", (4.7, 1.4), (5.4, 1.4), ["2-linen", "2-hall"], 0.75),
        op("2-o4", "door", (4.6, 7.0), (5.4, 7.0), ["2-hall", "2-hall-bath"], 0.8),
        op("2-o5", "door", (6.6, 1.6), (6.6, 2.45), ["2-hall", "2-primary"], 0.8),
        op("2-o6", "door", (7.1, 4.6), (7.85, 4.6), ["2-primary", "2-wic"], 0.8),
        op("2-o7", "door", (9.3, 4.6), (10.1, 4.6), ["2-primary", "2-primary-bath"], 0.8),
        op("2-o8", "opening", (5.6, 6.2), (6.6, 6.2), ["2-hall"], 0.8),  # top of the main stair
        op("2-w1", "window", (1.0, 0), (3.0, 0), ["2-bed2", "exterior"], 0.8),
        op("2-w2", "window", (0, 1.4), (0, 2.6), ["2-bed2", "exterior"], 0.7),
        op("2-w3", "window", (0, 5.5), (0, 6.7), ["2-bed3", "exterior"], 0.7),
        op("2-w4", "window", (1.2, 8.5), (2.8, 8.5), ["2-bed3", "exterior"], 0.8),
        op("2-w5", "window", (7.4, 0), (10.2, 0), ["2-primary", "exterior"], 0.8),
        op("2-w6", "window", (11, 1.2), (11, 3.0), ["2-primary", "exterior"], 0.7),
        op("2-w7", "window", (9.2, 8.5), (10.0, 8.5), ["2-primary-bath", "exterior"], 0.6),
        op("2-w8", "window", (5.0, 8.5), (5.6, 8.5), ["2-hall-bath", "exterior"], 0.6),
    ],
)

building = Building(
    id="demo-318-larkspur",
    address=Address(line1="318 Larkspur Court", city="Fairview", state="ST", postal_code="00000"),
    front_side="south",
    facts=Facts(
        stories=2,
        basement=True,
        basement_finished=True,
        living_area_m2=228,
        beds=4,
        baths_full=2,
        baths_half=1,
        year_built=1994,
        garage_spaces=2,
        construction="wood frame",
    ),
    floors=[basement, main, upper],
    stairs=[
        Stair(id="stair-B-1", from_floor="B", to_floor="1", start=(6.1, 2.6), end=(6.1, 6.2), width=1.0, confidence=0.5),
        Stair(id="stair-1-2", from_floor="1", to_floor="2", start=(6.1, 2.6), end=(6.1, 6.2), width=1.0, confidence=0.85),
    ],
    entries=[
        Entry(id="e-front", type="front_door", floor="1", position=(5.45, 0), label="Front door", confidence=0.9),
        Entry(id="e-rear", type="rear_door", floor="1", position=(10.05, 8.5), label="Rear door (kitchen)", confidence=0.8),
        Entry(id="e-patio", type="patio_door", floor="1", position=(2.1, 8.5), label="Sliding door (family room to deck)", confidence=0.8),
        Entry(id="e-garage", type="garage_door", floor="1", position=(14.0, 0), label="Garage door", confidence=0.9),
        Entry(id="e-garage-side", type="side_door", floor="1", position=(17, 5.2), label="Garage side door", confidence=0.6),
        Entry(id="e-egress", type="window_egress", floor="B", position=(0, 6.7), label="Egress window (basement bedroom)", confidence=0.6),
    ],
    hazards=[
        Hazard(id="h-gas", type="gas_meter", label="Gas meter + shutoff (outside rear wall)", floor="1", position=(8.9, 8.8), source="photos", evidence=["p22"]),
        Hazard(id="h-panel", type="electrical_panel", label="Main electrical panel", floor="B", position=(10.6, 7.8), source="photos", evidence=["p18"]),
        Hazard(id="h-furnace", type="gas_appliance", label="Gas furnace + water heater", floor="B", position=(9.2, 6.4), source="photos", evidence=["p18"]),
        Hazard(id="h-solar", type="solar_pv", label="Rooftop solar (south roof)", source="photos", evidence=["p01"]),
    ],
    notes=[
        TacticalNote(category="hazard", text="Rooftop solar panels on the south roof slope: treat the roof as energized; vertical ventilation is obstructed.", source="photos", evidence=["p01"]),
        TacticalNote(category="structure", text="Built 1994, wood frame: engineered I-joist floors are likely. Expect faster floor failure under fire.", source="inferred"),
        TacticalNote(category="access", text="Pet door in the rear kitchen door: a dog may be inside.", source="photos", evidence=["p08"]),
        TacticalNote(category="egress", text="Basement bedroom has an egress window in a window well on the west side.", source="photos", evidence=["p16"]),
        TacticalNote(category="utility", text="Gas meter and shutoff on the rear exterior wall, behind the kitchen.", source="photos", evidence=["p22"]),
    ],
    sources=[
        DataSource(kind="mls_listing", ref="DEMO-MLS-0001 (fictional)", captured_at="2021-05-14", license="demo", notes="31 photos and 1 floor plan image (main and upper floors)"),
        DataSource(kind="assessor", ref="Parcel 000-000-000 (fictional)", captured_at="2025-01-01", license="public record"),
        DataSource(kind="synthetic_demo", notes="Fictional property for demonstration only. Not a real address."),
    ],
    method="floorplan",
    generated_at="2026-12-01T09:00:00+00:00",
    overall_confidence=0.72,
    warnings=[
        "DEMO DATA: fictional property.",
        "Main and upper floors come from a 2021 listing floor plan. Renovations since then are not reflected.",
        "Basement layout was placed from listing photos (no basement plan in the listing).",
    ],
)

if __name__ == "__main__":
    enrich(building)
    problems = validate(building)
    if problems:
        sys.exit("demo building failed validation:\n  " + "\n  ".join(problems))
    out = ROOT / "data" / "buildings" / f"{building.id}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(building.model_dump(mode="json"), indent=1) + "\n")
    print(f"wrote {out.relative_to(ROOT)}")
    for f in building.floors:
        for r in f.rooms:
            print(f"  {r.id:16s} {r.area_m2:5.1f} m2  {r.descriptor}")
