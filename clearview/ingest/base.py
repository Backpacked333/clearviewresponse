"""What an ingest source hands to the pipeline: one property's facts, rooms, photos and provenance.

Sources must hold a license (or the owner's consent) that covers public-safety use of the data.
ClearView does not scrape listing portals: their terms prohibit it and listing photos are
copyrighted by their photographers. See docs/DATA_SOURCES.md.
"""

from __future__ import annotations

from pathlib import Path

import httpx
from pydantic import BaseModel, Field

from ..model import Address, DataSource, Facts, Location, Point


class Photo(BaseModel):
    id: str
    path: str | None = None
    url: str | None = None
    caption: str | None = None
    category: str = Field(default="photo", description="photo | floor_plan")
    captured_at: str | None = None

    def read_bytes(self, client: httpx.Client | None = None) -> bytes:
        if self.path:
            return Path(self.path).read_bytes()
        if self.url:
            if client is None:
                with httpx.Client(timeout=30, follow_redirects=True) as c:
                    return self.read_bytes(c)
            r = client.get(self.url)
            r.raise_for_status()
            return r.content
        raise ValueError(f"photo {self.id} has neither a path nor a url")


class ListingRoom(BaseModel):
    """Per-room data many listings carry (RESO Rooms resource): type, level, dimensions."""

    type: str
    level: str | None = None
    length_m: float | None = None
    width_m: float | None = None
    description: str | None = None


class PropertyRecord(BaseModel):
    address: Address
    location: Location | None = None
    facts: Facts = Field(default_factory=Facts)
    photos: list[Photo] = Field(default_factory=list)
    rooms: list[ListingRoom] = Field(default_factory=list)
    footprint_m: list[Point] | None = Field(default=None, description="Building outline in meters (any local frame).")
    sources: list[DataSource] = Field(default_factory=list)

    def floor_plans(self) -> list[Photo]:
        return [p for p in self.photos if p.category == "floor_plan"]

    def regular_photos(self) -> list[Photo]:
        return [p for p in self.photos if p.category != "floor_plan"]
