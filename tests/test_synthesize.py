import pytest

from clearview import geometry as g
from clearview.model import Address, Facts
from clearview.synthesize import default_program, synthesize
from clearview.validate import validate

CASES = {
    "colonial, finished basement, garage": Facts(stories=2, beds=4, baths_full=2, baths_half=1, basement=True, basement_finished=True, garage_spaces=2, living_area_m2=210),
    "colonial": Facts(stories=2, beds=3, baths_full=2, baths_half=1),
    "ranch with basement": Facts(stories=1, beds=3, baths_full=2, basement=True, garage_spaces=1),
    "small ranch": Facts(stories=1, beds=2, baths_full=1),
    "big ranch": Facts(stories=1, beds=4, baths_full=2, baths_half=1, garage_spaces=2),
    "three storey": Facts(stories=3, beds=5, baths_full=3, baths_half=1, basement=True),
    "narrow two storey": Facts(stories=2, beds=3, baths_full=1, living_area_m2=110),
    "facts unknown": Facts(),
}


def make(f: Facts):
    return synthesize(default_program(f), building_id="t", address=Address(line1="1 Test St"), facts=f)


@pytest.mark.parametrize("name", CASES)
def test_inferred_layout_is_consistent(name):
    f = CASES[name]
    b = make(f)
    assert validate(b) == []  # no overlaps, stairs land in rooms, every room reachable from a door
    assert b.method == "inferred"
    assert all(r.confidence <= 0.5 and r.source == "inferred" for r in b.all_rooms())
    assert "INFERRED" in b.warnings[0]
    beds = [r for r in b.all_rooms() if r.type == "bedroom"]
    assert len(beds) == (f.beds if f.beds is not None else 3)
    assert any(e.type == "front_door" for e in b.entries)
    assert all(r.descriptor for r in b.all_rooms())


def test_stairs_stack_between_floors():
    b = make(CASES["colonial, finished basement, garage"])
    assert [s.from_floor + ">" + s.to_floor for s in b.stairs] == ["B>1", "1>2"]
    assert len({(s.start, s.end) for s in b.stairs}) == 1  # stacked in the same place
    floors = [f.elevation for f in sorted(b.floors, key=lambda f: f.level)]
    assert floors == sorted(floors)


def test_garage_is_outside_the_house_rectangle_on_the_main_floor():
    b = make(CASES["big ranch"])
    garage = next(r for r in b.all_rooms() if r.type == "garage")
    house = [r for r in b.floor("1").rooms if r.type != "garage"]
    gx0 = g.bbox(garage.polygon)[0]
    hx1 = g.bbox(p for r in house for p in r.polygon)[2]
    assert gx0 >= hx1 - 1e-6
    assert any(o.type == "garage_door" for o in b.floor("1").openings)
