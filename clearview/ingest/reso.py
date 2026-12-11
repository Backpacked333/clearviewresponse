"""Licensed MLS data through the RESO Web API (OData), the standard interface MLSs and their
vendors expose. You need a data license from the MLS (or a vendor that redistributes it) whose
terms cover public-safety use; the endpoint URL and bearer token come with that license.

Field names follow the RESO Data Dictionary. Listing room data (level and dimensions per room)
is often richer than what portals show, and is the best input after a floor plan or a 3D tour.
"""

from __future__ import annotations

import httpx

from ..model import Address, DataSource, Facts, Location
from .base import ListingRoom, Photo, PropertyRecord

SQFT_TO_M2 = 0.09290304
FT_TO_M = 0.3048
PLAN_CATEGORIES = {"floorplan", "floor plan", "floor_plan"}


def _odata_str(v: str) -> str:
    return "'" + v.replace("'", "''") + "'"


class ResoClient:
    def __init__(self, base_url: str, token: str, *, timeout: float = 30.0, client: httpx.Client | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.http = client or httpx.Client(timeout=timeout, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})

    def get_listing(self, listing_key: str) -> PropertyRecord:
        r = self.http.get(f"{self.base_url}/Property({_odata_str(listing_key)})", params={"$expand": "Media,Rooms"})
        r.raise_for_status()
        return record_from_reso(r.json())

    def find_by_address(self, street_number: str, street_name: str, postal_code: str) -> list[PropertyRecord]:
        flt = f"StreetNumber eq {_odata_str(street_number)} and contains(StreetName, {_odata_str(street_name)}) and PostalCode eq {_odata_str(postal_code)}"
        r = self.http.get(
            f"{self.base_url}/Property",
            params={"$filter": flt, "$expand": "Media,Rooms", "$orderby": "ModificationTimestamp desc", "$top": "5"},
        )
        r.raise_for_status()
        return [record_from_reso(p) for p in r.json().get("value", [])]


def _num(v):
    return float(v) if isinstance(v, (int, float)) else None


def record_from_reso(p: dict) -> PropertyRecord:
    area = _num(p.get("LivingArea"))
    if area is not None and str(p.get("LivingAreaUnits", "Square Feet")).lower().startswith("square f"):
        area *= SQFT_TO_M2
    basement = p.get("Basement") or []
    if isinstance(basement, str):
        basement = [basement]
    has_basement = bool(basement) and not any(str(b).lower() in ("none", "crawl space", "slab") for b in basement)
    facts = Facts(
        stories=_num(p.get("StoriesTotal")) or _num(p.get("Stories")),
        basement=has_basement if basement else None,
        basement_finished=any("finished" in str(b).lower() and "unfinished" not in str(b).lower() for b in basement) if basement else None,
        living_area_m2=round(area, 1) if area else None,
        beds=p.get("BedroomsTotal"),
        baths_full=p.get("BathroomsFull"),
        baths_half=p.get("BathroomsHalf"),
        year_built=p.get("YearBuilt"),
        garage_spaces=int(p["GarageSpaces"]) if isinstance(p.get("GarageSpaces"), (int, float)) else None,
        construction=", ".join(p.get("ConstructionMaterials") or []) or None,
    )
    address = Address(
        line1=p.get("UnparsedAddress") or " ".join(str(p.get(k, "")) for k in ("StreetNumber", "StreetName", "StreetSuffix")).strip(),
        city=p.get("City") or "",
        state=p.get("StateOrProvince") or "",
        postal_code=p.get("PostalCode") or "",
    )
    photos = []
    for m in sorted(p.get("Media") or [], key=lambda m: m.get("Order") or 0):
        if not m.get("MediaURL"):
            continue
        cat = str(m.get("MediaCategory") or "Photo").lower()
        if cat not in ("photo", *PLAN_CATEGORIES):
            continue
        photos.append(
            Photo(
                id=str(m.get("MediaKey") or m.get("Order")),
                url=m["MediaURL"],
                caption=m.get("ShortDescription") or m.get("LongDescription"),
                category="floor_plan" if cat in PLAN_CATEGORIES else "photo",
                captured_at=m.get("MediaModificationTimestamp"),
            )
        )
    rooms = []
    for room in p.get("Rooms") or []:
        unit = FT_TO_M if str(room.get("RoomLengthWidthUnits", "Feet")).lower().startswith("f") else 1.0
        length, width = _num(room.get("RoomLength")), _num(room.get("RoomWidth"))
        rooms.append(
            ListingRoom(
                type=room.get("RoomType") or "Room",
                level=room.get("RoomLevel"),
                length_m=round(length * unit, 2) if length else None,
                width_m=round(width * unit, 2) if width else None,
                description=room.get("RoomDescription"),
            )
        )
    lat, lon = _num(p.get("Latitude")), _num(p.get("Longitude"))
    return PropertyRecord(
        address=address,
        location=Location(lat=lat, lon=lon) if lat is not None and lon is not None else None,
        facts=facts,
        photos=photos,
        rooms=rooms,
        sources=[
            DataSource(
                kind="mls_listing",
                ref=str(p.get("ListingKey") or p.get("ListingId")),
                captured_at=(p.get("ModificationTimestamp") or "")[:10] or None,
                license="MLS data license (RESO Web API)",
            )
        ],
    )
