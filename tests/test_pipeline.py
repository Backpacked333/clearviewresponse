"""Ingest (local folder, RESO) through to a building model, with Claude replaced by a fake."""

import json

import httpx
from PIL import Image
from test_floorplan import READING, SIZE

from clearview.ingest import load_folder
from clearview.ingest.base import ListingRoom
from clearview.ingest.reso import ResoClient, record_from_reso
from clearview.model import Facts
from clearview.pipeline import build
from clearview.programs import program_from_house, program_from_listing
from clearview.synthesize import synthesize
from clearview.validate import validate
from clearview.vision.schemas import HouseProgram


def write_folder(tmp_path, with_plan=True):
    meta = {
        "address": {"line1": "2 Plan St", "city": "Fairview", "state": "ST", "postal_code": "00000"},
        "facts": {"stories": 2, "beds": 3, "baths_full": 1},
        "captions": {"kitchen.jpg": "Kitchen with island"},
        "sources": [{"kind": "resident_upload", "ref": "upload-1", "license": "owner consent"}],
    }
    (tmp_path / "property.json").write_text(json.dumps(meta))
    for name in ["kitchen.jpg", "front.jpg"] + (["floor-plan.png"] if with_plan else []):
        Image.new("RGB", (40, 30), (200, 200, 200)).save(tmp_path / name)
    return tmp_path


class FakeVision:
    model = "fake"

    def __init__(self):
        self.calls = []

    def observe_photos(self, photos, facts):
        self.calls.append(("observe", [p.id for p in photos]))
        from test_vision import obs

        return [obs(p.id) for p in photos]

    def read_floor_plan(self, photo):
        self.calls.append(("plan", photo.id))
        return READING, SIZE


def test_folder_with_floor_plan_builds_a_measured_model(tmp_path):
    record = load_folder(write_folder(tmp_path))
    assert [p.id for p in record.floor_plans()] == ["floor-plan"]
    assert record.regular_photos()[1].caption == "Kitchen with island"
    v = FakeVision()
    b = build(record, v, log=lambda m: None)
    assert v.calls == [("observe", ["front", "kitchen"]), ("plan", "floor-plan")]
    assert b.method == "floorplan" and validate(b) == []
    assert b.id == "2-plan-st-00000"
    assert any("kitchen" in r.evidence for r in b.all_rooms())


def test_folder_without_vision_falls_back_to_inference(tmp_path):
    b = build(load_folder(write_folder(tmp_path, with_plan=False)), None, log=lambda m: None)
    assert b.method == "inferred" and validate(b) == []
    assert b.sources[0].kind == "resident_upload"


def test_listing_rooms_steer_the_program():
    rooms = [
        ListingRoom(type="Primary Bathroom", level="Upper"),
        ListingRoom(type="Primary Bedroom", level="Upper", length_m=5.0, width_m=4.2),
        ListingRoom(type="Bedroom", level="Main"),
        ListingRoom(type="Den", level="Main"),
        ListingRoom(type="Garden", level="Main"),  # not a room type we place
    ]
    p = program_from_listing(rooms, Facts(stories=2, beds=3, baths_full=2))
    primary = [r for r in p.rooms if r.label == "Primary bedroom"]
    assert len(primary) == 1 and primary[0].target_area == 21.0 and primary[0].level == 1
    assert any(r.type == "bathroom" and r.label == "Primary bath" for r in p.rooms)
    assert any(r.type == "bedroom" and r.level == 0 for r in p.rooms)  # the main-floor bedroom moved down
    assert sum(1 for r in p.rooms if r.type == "bedroom") == 3
    b = synthesize(p, building_id="t", address=record_from_reso(RESO).address, facts=Facts(stories=2, beds=3))
    assert validate(b) == []


def test_photo_program_places_rooms_by_side():
    hp = HouseProgram.model_validate(
        {
            "stories_above_grade": 2, "has_basement": False, "basement_finished": None, "garage_spaces": 2, "garage_side": "left",
            "rooms": [
                {"key": "k", "type": "kitchen", "label": "Kitchen", "floor": "main", "approx_area_m2": 18, "side": "back_right",
                 "attached_to": None, "features": ["island"], "evidence_photo_ids": ["p4"], "confidence": 0.9},
                {"key": "o", "type": "office", "label": "Office", "floor": "main", "approx_area_m2": None, "side": "front_left",
                 "attached_to": None, "features": [], "evidence_photo_ids": [], "confidence": 0.5},
            ],
            "entries": [], "hazards": [{"type": "solar_panels", "label": "Roof solar", "floor": "unknown", "evidence_photo_ids": ["p1"]}],
            "notes": [], "summary": "",
        }
    )  # fmt: skip
    p = program_from_house(hp, Facts(beds=3, baths_full=2))
    assert p.garage_side == "left" and p.garage_spaces == 2
    kitchen = next(r for r in p.rooms if r.type == "kitchen")
    assert kitchen.zone == "right" and kitchen.evidence == ["p4"] and abs(kitchen.confidence - 0.54) < 1e-9
    office = next(r for r in p.rooms if r.type == "office")
    assert office.zone == "left" and office.level == 0
    b = synthesize(p, building_id="t", address=record_from_reso(RESO).address, facts=Facts(stories=2, beds=3, garage_spaces=2))
    assert validate(b) == []
    garage = next(r for r in b.all_rooms() if r.type == "garage")
    house_x0 = min(x for r in b.floor("1").rooms if r.type != "garage" for x, _ in r.polygon)
    assert max(x for x, _ in garage.polygon) <= house_x0 + 1e-6  # garage on the left as seen from the street


RESO = {
    "ListingKey": "abc123",
    "UnparsedAddress": "2 Plan St",
    "City": "Fairview",
    "StateOrProvince": "ST",
    "PostalCode": "00000",
    "LivingArea": 2000,
    "LivingAreaUnits": "Square Feet",
    "StoriesTotal": 2,
    "Basement": ["Finished", "Walk-Out Access"],
    "BedroomsTotal": 4,
    "BathroomsFull": 2,
    "BathroomsHalf": 1,
    "GarageSpaces": 2.0,
    "ConstructionMaterials": ["Wood Siding", "Brick"],
    "Latitude": 40.0,
    "Longitude": -75.0,
    "ModificationTimestamp": "2024-03-01T12:00:00Z",
    "Media": [
        {"MediaKey": "m2", "Order": 2, "MediaURL": "https://media.example/2.jpg", "MediaCategory": "Floor Plan"},
        {"MediaKey": "m1", "Order": 1, "MediaURL": "https://media.example/1.jpg", "MediaCategory": "Photo", "ShortDescription": "Front"},
        {"MediaKey": "m3", "Order": 3, "MediaURL": "https://media.example/tour", "MediaCategory": "Video"},
    ],
    "Rooms": [{"RoomType": "Primary Bedroom", "RoomLevel": "Upper", "RoomLength": 16, "RoomWidth": 14, "RoomLengthWidthUnits": "Feet"}],
}


def test_reso_mapping():
    r = record_from_reso(RESO)
    assert r.address.one_line().startswith("2 Plan St")
    assert abs(r.facts.living_area_m2 - 185.8) < 0.1
    assert r.facts.basement and r.facts.basement_finished and r.facts.garage_spaces == 2
    assert r.facts.construction == "Wood Siding, Brick"
    assert [(p.id, p.category) for p in r.photos] == [("m1", "photo"), ("m2", "floor_plan")]
    assert r.rooms[0].length_m == 4.88 and r.rooms[0].width_m == 4.27
    assert r.sources[0].ref == "abc123" and r.sources[0].captured_at == "2024-03-01"
    assert record_from_reso({**RESO, "Basement": ["None"]}).facts.basement is False


def test_reso_client_queries():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/Property"):
            return httpx.Response(200, json={"value": [RESO]})
        return httpx.Response(200, json=RESO)

    http = httpx.Client(transport=httpx.MockTransport(handler), headers={"Authorization": "Bearer t"})
    c = ResoClient("https://reso.example/odata/", "t", client=http)
    assert c.get_listing("abc'123").address.city == "Fairview"
    assert seen[0].url.path == "/odata/Property('abc''123')"  # OData string escaping
    found = c.find_by_address("2", "Plan", "00000")
    assert len(found) == 1
    assert "StreetNumber eq '2'" in str(seen[1].url.params["$filter"])
    assert seen[1].headers["Authorization"] == "Bearer t"

