import pytest

from clearview.incident import EventError, apply_event, building_view_for, event_visible_to, new_incident, view_for


@pytest.fixture
def inc(demo_building):
    return new_incident(demo_building.address.one_line(), demo_building.id)


def test_room_status_is_stamped_and_logged(inc, demo_building):
    ev = apply_event(inc, {"type": "room_status", "room_id": "2-bed2", "status": "clear"}, role="responder", by="Engine 7", building=demo_building)
    assert ev["seq"] == 1 and ev["by"] == "Engine 7" and ev["role"] == "responder"
    assert inc.rooms["2-bed2"].status == "clear"
    assert inc.log[-1].text == ev["log"]
    assert "Clear" in ev["log"] and "(upstairs)" in ev["log"]


def test_rejected_events_change_nothing(inc, demo_building):
    for bad in (
        {"type": "room_status", "room_id": "nope", "status": "clear"},
        {"type": "room_status", "room_id": "2-bed2", "status": "on fire"},
        {"type": "caller_location", "state": "in_room"},  # which room?
        {"type": "marker_add", "marker_type": "victim", "floor_id": "9", "position": [1, 1]},
        {"type": "note", "text": "x" * 501},
        {"type": "teleport"},
    ):
        with pytest.raises(EventError):
            apply_event(inc, bad, role="dispatcher", by="Dispatch", building=demo_building)
    assert inc.seq == 0 and inc.log == [] and inc.rooms == {}
    ok = apply_event(inc, {"type": "note", "text": "Two crews on scene"}, role="dispatcher", by="Dispatch", building=demo_building)
    assert ok["seq"] == 1  # no gaps from the rejected events


def test_caller_can_only_report_their_location(inc, demo_building):
    with pytest.raises(EventError):
        apply_event(inc, {"type": "room_status", "room_id": "2-bed2", "status": "clear"}, role="caller", by="Caller", building=demo_building)
    with pytest.raises(EventError):
        apply_event(inc, {"type": "caller_message", "text": "hi"}, role="caller", by="Caller", building=demo_building)
    ev = apply_event(inc, {"type": "caller_location", "state": "in_room", "room_id": "2-bed3", "note": "under the bed"}, role="caller", by="Caller", building=demo_building)
    assert inc.caller.room_id == "2-bed3" and inc.caller.source == "caller"
    assert ev["log"].startswith("Caller reports") and "under the bed" in ev["log"]


def test_responders_cannot_message_the_caller(inc, demo_building):
    with pytest.raises(EventError):
        apply_event(inc, {"type": "caller_message", "text": "Stay put"}, role="responder", by="Engine 7", building=demo_building)
    apply_event(inc, {"type": "caller_message", "text": "Stay put, help is coming"}, role="dispatcher", by="Dispatch", building=demo_building)
    assert inc.caller_message.text == "Stay put, help is coming"


def test_markers_add_and_remove(inc, demo_building):
    ev = apply_event(inc, {"type": "marker_add", "marker_type": "hazard", "floor_id": "B", "position": [2, 3], "label": "Oxygen tanks"}, role="responder", by="Engine 7", building=demo_building)
    mid = ev["marker"]["id"]
    assert inc.markers[0].label == "Oxygen tanks"
    apply_event(inc, {"type": "marker_remove", "marker_id": mid}, role="responder", by="Engine 7", building=demo_building)
    assert inc.markers == []
    with pytest.raises(EventError):
        apply_event(inc, {"type": "marker_remove", "marker_id": mid}, role="responder", by="Engine 7", building=demo_building)


def test_closed_incident_rejects_events(inc, demo_building):
    inc.status = "closed"
    with pytest.raises(EventError):
        apply_event(inc, {"type": "note", "text": "late"}, role="dispatcher", by="Dispatch", building=demo_building)


def test_caller_view_is_redacted(inc, demo_building):
    apply_event(inc, {"type": "room_status", "room_id": "2-bed2", "status": "threat"}, role="responder", by="Engine 7", building=demo_building)
    v = view_for(inc, "caller")
    assert set(v) == {"id", "address", "status", "caller", "caller_message"}
    b = building_view_for(demo_building, "caller")
    for hidden in ("hazards", "notes", "sources", "entries", "warnings", "facts", "location"):
        assert hidden not in b
    assert b["floors"] and building_view_for(demo_building, "responder")["hazards"]
    assert not event_visible_to({"type": "room_status"}, "caller")
    assert event_visible_to({"type": "caller_message"}, "caller")
