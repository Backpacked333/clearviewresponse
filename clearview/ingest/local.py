"""Load a property from a local folder: agency uploads, resident submissions, or exports from a
licensed feed.

Folder layout:
    property.json      address, facts, optional rooms / footprint / sources / photo captions
    *.jpg|*.png|*.webp listing photos; names containing "floor" and "plan" (or listed under
                       "floor_plans" in property.json) are treated as floor-plan images
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from ..model import Address, DataSource, Facts, Location
from .base import ListingRoom, Photo, PropertyRecord

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}


def lonlat_to_local(coords: list[list[float]]) -> list[tuple[float, float]]:
    """[lon, lat] ring to meters around its first vertex (equirectangular; fine at house scale)."""
    lon0, lat0 = coords[0]
    k = 111_320.0
    return [((lon - lon0) * k * math.cos(math.radians(lat0)), (lat - lat0) * k) for lon, lat in coords]


def load_folder(folder: str | Path) -> PropertyRecord:
    folder = Path(folder)
    meta = json.loads((folder / "property.json").read_text())
    plans = set(meta.get("floor_plans", []))
    captions = meta.get("captions", {})
    photos = []
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() not in IMAGE_EXT:
            continue
        name = path.name.lower()
        is_plan = path.name in plans or ("floor" in name and "plan" in name)
        photos.append(
            Photo(
                id=path.stem,
                path=str(path),
                caption=captions.get(path.name),
                category="floor_plan" if is_plan else "photo",
                captured_at=meta.get("photos_captured_at"),
            )
        )
    footprint = meta.get("footprint_m")
    if footprint is None and meta.get("footprint_lonlat"):
        footprint = lonlat_to_local(meta["footprint_lonlat"])
    return PropertyRecord(
        address=Address(**meta["address"]),
        location=Location(**meta["location"]) if meta.get("location") else None,
        facts=Facts(**meta.get("facts", {})),
        photos=photos,
        rooms=[ListingRoom(**r) for r in meta.get("rooms", [])],
        footprint_m=footprint,
        sources=[DataSource(**s) for s in meta.get("sources", [])] or [DataSource(kind="local_folder", ref=str(folder))],
    )
