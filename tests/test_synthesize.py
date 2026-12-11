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


def test_random_programs_always_produce_valid_layouts():
    """Every inferred layout must be overlap-free and fully reachable, whatever the facts say."""
    import random

    from clearview.ingest.base import ListingRoom
    from clearview.programs import program_from_listing

    rng = random.Random(3)
    for _ in range(150):
        f = Facts(
            stories=rng.choice([None, 1, 1.5, 2, 2.5, 3, 4]),
            basement=rng.choice([None, True, False]),
            basement_finished=rng.choice([None, True, False]),
            living_area_m2=rng.choice([None, 45, 80, 120, 180, 260, 400]),
            beds=rng.choice([None, 0, 1, 2, 3, 4, 5, 6, 8]),
            baths_full=rng.choice([None, 0, 1, 2, 3, 4, 6]),
            baths_half=rng.choice([None, 0, 1, 2]),
            garage_spaces=rng.choice([None, 0, 1, 2, 3]),
        )
        rooms = [ListingRoom(type=rng.choice(["Primary Bedroom", "Bedroom", "Den", "Office", "Primary Bathroom", "Bonus Room"]), level=rng.choice(["Main", "Upper", "Lower", None])) for _ in range(rng.randint(0, 4))]
        program = program_from_listing(rooms, f) if rooms else default_program(f)
        b = synthesize(program, building_id="t", address=Address(line1="1 Test St"), facts=f, width=rng.choice([None, 8.0, 14.0]), depth=rng.choice([None, 7.0, 10.0]))
        assert validate(b) == [], f.model_dump(exclude_none=True)


def test_footprint_too_small_for_the_program_is_not_used():
    f = Facts(stories=1, beds=5, baths_full=3, garage_spaces=2)
    b = synthesize(default_program(f), building_id="t", address=Address(line1="1 Test St"), facts=f, width=8, depth=7)
    assert validate(b) == []
    assert any("too small" in w for w in b.warnings)
    assert min(g.area(r.polygon) for r in b.all_rooms() if r.type == "bedroom") > 6
