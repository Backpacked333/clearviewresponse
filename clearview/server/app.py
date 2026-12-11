"""HTTP + WebSocket server for live incidents.

Run:  clearview serve            (or: uvicorn clearview.server.app:create_app --factory)

Environment:
  CLEARVIEW_DATA          data directory (buildings/, audit/); default ./data
  CLEARVIEW_WEB           built web app to serve; default ./web/dist
  CLEARVIEW_SECRET        token signing secret; default random per process (tokens die on restart)
  CLEARVIEW_AGENCY_KEY    key a CAD integration sends as X-Agency-Key to open incidents
  CLEARVIEW_DEMO          "0" disables the unauthenticated demo-incident endpoint
  CLEARVIEW_PUBLIC_URL    absolute base URL used in links sent to callers
"""

from __future__ import annotations

import asyncio
import hmac
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import __version__
from ..incident import (
    EventError,
    IncidentState,
    apply_event,
    building_view_for,
    event_visible_to,
    new_incident,
    view_for,
)
from ..model import Building
from .audit import AuditLog
from .auth import TokenSigner
from .store import BuildingStore

ROOT = Path(__file__).resolve().parents[2]
DEMO_BUILDING_ID = "demo-318-larkspur"


@dataclass
class LiveIncident:
    state: IncidentState
    building: Building | None
    sockets: list[tuple[WebSocket, str, str]] = field(default_factory=list)


class CreateIncident(BaseModel):
    address: str
    cad_ref: str | None = None
    dispatcher: str = "Dispatch"


class LinkRequest(BaseModel):
    name: str = "Responder"
    phone: str | None = None


def create_app(
    *,
    data_dir: str | Path | None = None,
    web_dist: str | Path | None = None,
    demo: bool | None = None,
    secret: str | None = None,
    agency_key: str | None = None,
) -> FastAPI:
    data = Path(data_dir or os.environ.get("CLEARVIEW_DATA") or _default_path("data"))
    store = BuildingStore(data / "buildings")
    audit = AuditLog(data / "audit" / "audit.jsonl")
    signer = TokenSigner(secret)
    demo_enabled = demo if demo is not None else os.environ.get("CLEARVIEW_DEMO", "1") != "0"
    agency = agency_key or os.environ.get("CLEARVIEW_AGENCY_KEY")
    public_url = os.environ.get("CLEARVIEW_PUBLIC_URL", "").rstrip("/")
    live: dict[str, LiveIncident] = {}

    app = FastAPI(title="ClearView Response", version=__version__)

    def links_for(iid: str, role: str, name: str) -> str:
        # The token goes in the URL fragment: browsers never send fragments to the server, so
        # tokens stay out of access logs and Referer headers. The page moves it to sessionStorage.
        token = signer.issue(iid, role, name)
        page = "./caller.html" if role == "caller" else "./"
        return f"{page}?{urlencode({'incident': iid})}#{urlencode({'token': token})}"

    def open_incident(address: str, cad_ref: str | None, dispatcher: str, building: Building | None, request: Request) -> dict:
        state = new_incident(address, building.id if building else None, cad_ref)
        live[state.id] = LiveIncident(state, building)
        audit.write("incident_opened", actor=dispatcher, role="dispatcher", incident_id=state.id, building_id=state.building_id, ip=_ip(request), address=address, cad_ref=cad_ref)
        return {
            "incident_id": state.id,
            "building_found": building is not None,
            "links": {
                "dispatcher": links_for(state.id, "dispatcher", dispatcher),
                "responder": links_for(state.id, "responder", "Responder"),
                "caller": links_for(state.id, "caller", "Caller"),
            },
        }

    def authorize(iid: str, token: str | None, roles: tuple[str, ...] = ("dispatcher", "responder", "caller")) -> tuple[LiveIncident, dict]:
        inc = live.get(iid)
        if inc is None:
            raise HTTPException(404, "no such incident")
        if inc.state.status != "active":
            raise HTTPException(410, "incident closed")
        claims = signer.verify(token, iid)
        if claims is None:
            raise HTTPException(401, "invalid or expired token")
        if claims["r"] not in roles:
            raise HTTPException(403, f"{claims['r']} may not do this")
        return inc, claims

    async def broadcast(inc: LiveIncident, message: dict, event: dict | None = None) -> None:
        for ws, role, _name in list(inc.sockets):
            if event is not None and not event_visible_to(event, role):  # type: ignore[arg-type]
                continue
            try:
                await ws.send_json(message)
            except Exception:  # noqa: BLE001 - a dead socket must not break the broadcast
                inc.sockets = [s for s in inc.sockets if s[0] is not ws]

    async def submit(inc: LiveIncident, claims: dict, event: dict) -> dict:
        stamped = apply_event(inc.state, event, role=claims["r"], by=claims["n"], building=inc.building)
        await broadcast(inc, {"type": "event", "event": stamped}, stamped)
        return stamped

    @app.get("/api/health")
    async def health() -> dict:
        return {"ok": True, "version": __version__, "buildings": len(store.by_id), "live_incidents": len(live), "demo": demo_enabled}

    @app.post("/api/demo/incident")
    async def demo_incident(request: Request) -> dict:
        if not demo_enabled:
            raise HTTPException(404, "demo disabled")
        b = store.get(DEMO_BUILDING_ID)
        if b is None:
            raise HTTPException(500, "demo building missing: run scripts/make_demo.py")
        return open_incident(b.address.one_line(), "DEMO", "Dispatch", b, request)

    @app.post("/api/incidents")
    async def create_incident(body: CreateIncident, request: Request, x_agency_key: str | None = Header(default=None)) -> dict:
        if not agency or not x_agency_key or not hmac.compare_digest(agency, x_agency_key):
            raise HTTPException(401, "agency key required")
        return open_incident(body.address, body.cad_ref, body.dispatcher, store.find(body.address), request)

    @app.get("/api/incidents/{iid}")
    async def get_incident(iid: str, request: Request, authorization: str | None = Header(default=None)) -> dict:
        inc, claims = authorize(iid, _bearer(authorization))
        audit.write("building_viewed", actor=claims["n"], role=claims["r"], incident_id=iid, building_id=inc.state.building_id, ip=_ip(request))
        return {
            "role": claims["r"],
            "you": claims["n"],
            "incident": view_for(inc.state, claims["r"]),
            "building": building_view_for(inc.building, claims["r"]),
        }

    @app.post("/api/incidents/{iid}/events")
    async def post_event(iid: str, event: dict, authorization: str | None = Header(default=None)) -> dict:
        inc, claims = authorize(iid, _bearer(authorization))
        try:
            return {"ok": True, "event": await submit(inc, claims, event)}
        except EventError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/incidents/{iid}/caller-link")
    async def caller_link(iid: str, body: LinkRequest, request: Request, authorization: str | None = Header(default=None)) -> dict:
        inc, claims = authorize(iid, _bearer(authorization), ("dispatcher",))
        url = links_for(iid, "caller", "Caller")
        audit.write("caller_link_created", actor=claims["n"], role="dispatcher", incident_id=iid, building_id=inc.state.building_id, ip=_ip(request))
        base = public_url or str(request.base_url).rstrip("/")
        return {
            "url": url,
            "absolute_url": f"{base}/{url.removeprefix('./')}",
            "sms": "No SMS provider is configured: read the link to the caller or send it from your CAD / text-to-911 system.",
        }

    @app.post("/api/incidents/{iid}/responder-link")
    async def responder_link(iid: str, body: LinkRequest, request: Request, authorization: str | None = Header(default=None)) -> dict:
        inc, claims = authorize(iid, _bearer(authorization), ("dispatcher",))
        name = (body.name or "Responder").strip()[:40]
        audit.write("responder_link_created", actor=claims["n"], role="dispatcher", incident_id=iid, building_id=inc.state.building_id, ip=_ip(request), responder=name)
        return {"url": links_for(iid, "responder", name)}

    @app.post("/api/incidents/{iid}/close")
    async def close_incident(iid: str, request: Request, authorization: str | None = Header(default=None)) -> dict:
        inc, claims = authorize(iid, _bearer(authorization), ("dispatcher",))
        inc.state.status = "closed"
        audit.write("incident_closed", actor=claims["n"], role="dispatcher", incident_id=iid, building_id=inc.state.building_id, ip=_ip(request))
        await broadcast(inc, {"type": "closed"})
        for ws, _, _ in list(inc.sockets):
            try:
                await ws.close(code=4410)
            except Exception:  # noqa: BLE001
                pass
        inc.sockets.clear()
        return {"ok": True}

    @app.websocket("/ws/incidents/{iid}")
    async def incident_socket(ws: WebSocket, iid: str) -> None:
        # The token arrives in the first message, not the URL, so it never lands in access logs.
        await ws.accept()
        try:
            hello = await asyncio.wait_for(ws.receive_json(), timeout=10)
        except (asyncio.TimeoutError, WebSocketDisconnect, ValueError):
            await ws.close(code=4401)
            return
        token = hello.get("token") if isinstance(hello, dict) and hello.get("type") == "auth" else None
        inc = live.get(iid)
        if inc is None:
            await ws.close(code=4404)
            return
        if inc.state.status != "active":
            await ws.close(code=4410)
            return
        claims = signer.verify(token, iid)
        if claims is None:
            await ws.close(code=4401)
            return
        role, name = claims["r"], claims["n"]
        inc.sockets.append((ws, role, name))
        audit.write("live_view_opened", actor=name, role=role, incident_id=iid, building_id=inc.state.building_id, ip=ws.client.host if ws.client else None)
        await ws.send_json({"type": "snapshot", "role": role, "you": name, "incident": view_for(inc.state, role)})
        try:
            while True:
                msg = await ws.receive_json()
                if not isinstance(msg, dict):
                    await ws.send_json({"type": "error", "message": "expected a JSON object"})
                    continue
                if inc.state.status != "active":
                    await ws.send_json({"type": "closed"})
                    break
                try:
                    await submit(inc, claims, msg)
                except EventError as e:
                    await ws.send_json({"type": "error", "message": str(e)})
        except WebSocketDisconnect:
            pass
        except ValueError:  # malformed JSON
            await ws.close(code=4400)
        finally:
            inc.sockets = [s for s in inc.sockets if s[0] is not ws]

    dist = Path(web_dist or os.environ.get("CLEARVIEW_WEB") or _default_path("web/dist"))
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="web")
    return app


def _default_path(rel: str) -> Path:
    """`rel` under the working directory if it exists there, else under the source checkout."""
    here = Path.cwd() / rel
    return here if here.exists() else ROOT / rel


def _bearer(authorization: str | None) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None
