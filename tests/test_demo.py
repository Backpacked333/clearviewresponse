from clearview.validate import validate


def test_demo_building_is_valid_and_labelled(demo_building):
    b = demo_building
    assert validate(b) == []
    assert any("DEMO" in w for w in b.warnings)
    assert [f.id for f in b.floors] == ["B", "1", "2"]
    assert len(b.all_rooms()) >= 20


def test_demo_descriptors_help_a_caller_pick_a_room(demo_building):
    d = {r.id: r.descriptor for r in demo_building.all_rooms()}
    assert d["2-hall"].startswith("Upstairs") and "top of the stairs" in d["2-hall"]
    assert "basement stairs" in d["1-rear-hall"]
    assert "bottom of the stairs" in d["B-rec"]
    assert "above the garage" not in d["2-primary"]  # the garage is single storey


def test_rendered_plan_and_self_score(demo_building):
    from clearview.evaluate import render_plan, score

    img = render_plan(demo_building)
    assert img.width <= 2576 and img.height < img.width  # fits Claude's high-res limit without resizing
    s = score(demo_building, demo_building)
    assert s["room_recall"] == 1.0 and s["mean_iou"] >= 0.99 and s["extra_rooms"] == 0
    assert s["connections_found"] == "21/21"


def test_score_penalises_a_misplaced_room(demo_building):
    from clearview.evaluate import score

    moved = demo_building.model_copy(deep=True)
    bed = moved.room("2-bed2")
    bed.polygon = [(x + 3.0, y + 4.0) for x, y in bed.polygon]
    s = score(demo_building, moved)
    miss = next(r for r in s["rooms"] if r["room"] == "2-bed2")
    assert not miss["found"] and s["room_recall"] < 1.0
