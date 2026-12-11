from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from clearview.server import create_app
from clearview.server.audit import AuditLog
from clearview.server.store import BuildingStore, normalize_address


def token_of(link: str) -> str:
    url = urlparse(link)
    assert "token" not in parse_qs(url.query)  # never in the part of the URL a server sees
    return parse_qs(url.fragment)["token"][0]


def auth(link: str) -> dict:
    return {"Authorization": f"Bearer {token_of(link)}"}




@pytest.fixture
def client(data_dir, tmp_path):
    app = create_app(data_dir=data_dir, web_dist=tmp_path / "no-dist", demo=True, secret="test-secret", agency_key="agency-123")
    with TestClient(app) as c:
        yield c


@pytest.fixture
def demo(client):
    r = client.post("/api/demo/incident")
    assert r.status_code == 200
    return r.json()


def test_health(client):
    assert client.get("/api/health").json()["buildings"] == 1


def test_dispatcher_sees_everything(client, demo):
    r = client.get(f"/api/incidents/{demo['incident_id']}", headers=auth(demo["links"]["dispatcher"]))
    body = r.json()
    assert r.status_code == 200 and body["role"] == "dispatcher"
    assert body["building"]["hazards"] and body["building"]["entries"]


def test_caller_gets_only_the_plain_plan(client, demo):
    body = client.get(f"/api/incidents/{demo['incident_id']}", headers=auth(demo["links"]["caller"])).json()
    assert body["role"] == "caller"
    assert "hazards" not in body["building"] and "notes" not in body["building"]
    assert "rooms" not in body["incident"] and "log" not in body["incident"]


def test_tokens_are_bound_to_one_incident(client, demo):
    other = client.post("/api/demo/incident").json()
    r = client.get(f"/api/incidents/{other['incident_id']}", headers=auth(demo["links"]["dispatcher"]))
    assert r.status_code == 401
    assert client.get(f"/api/incidents/{demo['incident_id']}").status_code == 401
    assert client.get("/api/incidents/inc-nope", headers=auth(demo["links"]["dispatcher"])).status_code == 404


def test_rest_events_and_permissions(client, demo):
    iid = demo["incident_id"]
    r = client.post(f"/api/incidents/{iid}/events", json={"type": "room_status", "room_id": "1-kitchen", "status": "clear"}, headers=auth(demo["links"]["responder"]))
    assert r.status_code == 200 and r.json()["event"]["seq"] == 1
    r = client.post(f"/api/incidents/{iid}/events", json={"type": "room_status", "room_id": "1-kitchen", "status": "clear"}, headers=auth(demo["links"]["caller"]))
    assert r.status_code == 400
    r = client.post(f"/api/incidents/{iid}/caller-link", json={}, headers=auth(demo["links"]["responder"]))
    assert r.status_code == 403


def test_live_updates_reach_other_clients_and_callers_see_only_their_events(client, demo):
    iid = demo["incident_id"]
    with client.websocket_connect(f"/ws/incidents/{iid}") as disp, client.websocket_connect(f"/ws/incidents/{iid}") as caller:
        disp.send_json({"type": "auth", "token": token_of(demo["links"]["dispatcher"])})
        caller.send_json({"type": "auth", "token": token_of(demo["links"]["caller"])})
        assert disp.receive_json()["type"] == "snapshot"
        snap = caller.receive_json()
        assert snap["role"] == "caller" and "rooms" not in snap["incident"]

        disp.send_json({"type": "room_status", "room_id": "2-bed2", "status": "searching"})
        ev = disp.receive_json()
        assert ev["type"] == "event" and ev["event"]["room_id"] == "2-bed2"

        caller.send_json({"type": "caller_location", "state": "in_room", "room_id": "2-bed3"})
        ev = caller.receive_json()  # the caller's own report comes back; the room_status above did not
        assert ev["event"]["type"] == "caller_location"
        assert disp.receive_json()["event"]["room_id"] == "2-bed3"

        caller.send_json({"type": "room_status", "room_id": "2-bed2", "status": "clear"})
        assert caller.receive_json()["type"] == "error"


def test_close_revokes_everything_and_is_audited(client, demo, data_dir):
    iid = demo["incident_id"]
    client.get(f"/api/incidents/{iid}", headers=auth(demo["links"]["responder"]))
    assert client.post(f"/api/incidents/{iid}/close", headers=auth(demo["links"]["responder"])).status_code == 403
    assert client.post(f"/api/incidents/{iid}/close", headers=auth(demo["links"]["dispatcher"])).status_code == 200
    assert client.get(f"/api/incidents/{iid}", headers=auth(demo["links"]["dispatcher"])).status_code == 410
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect(f"/ws/incidents/{iid}") as ws:
            ws.send_json({"type": "auth", "token": token_of(demo["links"]["dispatcher"])})
            ws.receive_json()
    assert closed.value.code == 4410
    actions = [e["action"] for e in AuditLog(data_dir / "audit" / "audit.jsonl").entries()]
    assert actions == ["incident_opened", "building_viewed", "incident_closed"]


def test_agency_endpoint_needs_key_and_finds_building(client):
    body = {"address": "318 Larkspur Ct, Fairview ST 00000", "cad_ref": "F24-001"}
    assert client.post("/api/incidents", json=body).status_code == 401
    assert client.post("/api/incidents", json=body, headers={"X-Agency-Key": "wrong"}).status_code == 401
    r = client.post("/api/incidents", json=body, headers={"X-Agency-Key": "agency-123"})
    assert r.status_code == 200 and r.json()["building_found"]
    r = client.post("/api/incidents", json={"address": "1 Nowhere Rd"}, headers={"X-Agency-Key": "agency-123"})
    assert r.status_code == 200 and not r.json()["building_found"]


def test_demo_endpoint_can_be_disabled(data_dir, tmp_path):
    app = create_app(data_dir=data_dir, web_dist=tmp_path / "x", demo=False, secret="s")
    with TestClient(app) as c:
        assert c.post("/api/demo/incident").status_code == 404
        assert c.post("/api/incidents", json={"address": "x"}, headers={"X-Agency-Key": ""}).status_code == 401


def test_address_matching(data_dir):
    store = BuildingStore(data_dir / "buildings")
    assert normalize_address("318 Larkspur Court") == "318 larkspur ct"
    assert store.find("318 LARKSPUR CT.") is not None
    assert store.find("318 Larkspur Ct Apt 2, Fairview") is not None
    assert store.find("31 Larkspur Ct") is None
    assert store.find("318 Larkspur Ctr") is None


def test_websocket_rejects_bad_or_missing_auth(client, demo):
    iid = demo["incident_id"]
    for hello in ({"type": "auth", "token": "forged.token"}, {"type": "room_status"}, ["not", "an", "object"]):
        with pytest.raises(WebSocketDisconnect) as closed:
            with client.websocket_connect(f"/ws/incidents/{iid}") as ws:
                ws.send_json(hello)
                ws.receive_json()
        assert closed.value.code == 4401
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect("/ws/incidents/inc-nope") as ws:
            ws.send_json({"type": "auth", "token": token_of(demo["links"]["dispatcher"])})
            ws.receive_json()
    assert closed.value.code == 4404
