"""End to end: one property's licensed data in, one building model out.

Order of preference, best first:
  1. a floor-plan image in the listing  -> measured plan (reading_to_building)
  2. listing photos                     -> room program from Claude + layout synthesis
  3. listing room table (RESO Rooms)    -> room program + layout synthesis
  4. facts only (beds/baths/stories)    -> layout synthesis
Resident or agency scans and 3D tours, when available, should replace all of these (see README).
"""

from __future__ import annotations

import re
from collections.abc import Callable

from . import geometry as g
from .floorplan import attach_photo_evidence, reading_to_building
from .ingest.base import PropertyRecord
from .model import Building
from .programs import program_from_house, program_from_listing
from .synthesize import default_program, synthesize
from .vision import ClaudeVision, PhotoInput


def building_id_for(record: PropertyRecord) -> str:
    return re.sub(r"[^a-z0-9]+", "-", f"{record.address.line1} {record.address.postal_code}".lower()).strip("-")


def _footprint_dims(record: PropertyRecord) -> tuple[float | None, float | None]:
    if not record.footprint_m or len(record.footprint_m) < 3:
        return None, None
    x0, y0, x1, y1 = g.bbox(record.footprint_m)
    # Without the street direction, assume the longer side faces the street (true of most lots).
    return max(x1 - x0, y1 - y0), min(x1 - x0, y1 - y0)


def build(
    record: PropertyRecord,
    vision: ClaudeVision | None = None,
    *,
    building_id: str | None = None,
    log: Callable[[str], None] = print,
) -> Building:
    bid = building_id or building_id_for(record)
    width, depth = _footprint_dims(record)

    if vision is not None:
        photos = record.regular_photos()
        observations = []
        if photos:
            log(f"reading {len(photos)} listing photos with {vision.model}")
            observations = vision.observe_photos([PhotoInput(p.id, p.read_bytes(), p.caption) for p in photos], record.facts)
        plan_ids = {o.photo_id for o in observations if o.scene == "floor_plan"}
        plan_photos = record.floor_plans() + [p for p in photos if p.id in plan_ids]
        readings = []
        for p in plan_photos:
            log(f"reading floor plan image {p.id}")
            reading, size = vision.read_floor_plan(PhotoInput(p.id, p.read_bytes(), p.caption))
            if reading.is_floor_plan and reading.floors:
                readings.append((reading, size))
        if readings:
            b = reading_to_building(
                readings,
                building_id=bid,
                address=record.address,
                facts=record.facts,
                sources=record.sources,
                evidence_id=plan_photos[0].id,
            )
            b.location = record.location
            return attach_photo_evidence(b, observations)
        if observations:
            log("no floor plan image: inferring the layout from the photos and facts")
            house = vision.plan_house(observations, record.facts, [r.model_dump(exclude_none=True) for r in record.rooms])
            program = program_from_house(house, record.facts)
        else:
            program = program_from_listing(record.rooms, record.facts)
    elif record.rooms:
        program = program_from_listing(record.rooms, record.facts)
    else:
        program = default_program(record.facts)

    b = synthesize(
        program,
        building_id=bid,
        address=record.address,
        facts=record.facts,
        width=width,
        depth=depth,
        sources=record.sources,
    )
    b.location = record.location
    return b
