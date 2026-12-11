"""Turn Claude's reading of a listing floor-plan image into a measured building model.

Pixel outlines are rotated so the street is at the front, scaled to meters (from the printed room
dimensions, else the living area), snapped so shared walls line up, and the floors are stacked by
aligning their stairs.
"""

from __future__ import annotations

import re
import statistics
from datetime import datetime, timezone

from . import geometry as g
from .describe import enrich
from .model import (
    Address,
    Building,
    DataSource,
    Entry,
    Facts,
    Floor,
    Opening,
    Room,
    Stair,
    TacticalNote,
)
from .validate import validate
from .vision.schemas import FloorPlanReading, PhotoObservation, PlanFloor

LEVEL = {"basement": -1, "main": 0, "unknown": 0, "upper": 1, "third": 2, "attic": 2}
FLOOR_ID = {-1: "B", 0: "1", 1: "2", 2: "3"}
FLOOR_NAME = {-1: "Basement", 0: "Main floor", 1: "Upstairs", 2: "3rd floor"}
ELEVATION = {-1: -2.55, 0: 0.0, 1: 2.95, 2: 5.7}
HEIGHT = {-1: 2.3, 0: 2.7, 1: 2.5, 2: 2.4}
SNAP = 0.15  # meters: coordinates closer than this collapse to one wall line


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "room"


def _orient(pts: list[tuple[float, float]], front_edge: str, size: tuple[int, int]) -> list[tuple[float, float]]:
    """Rotate image coordinates (y down) so the front/street edge is at the bottom of the image."""
    w, h = size
    if front_edge == "top":
        return [(w - x, h - y) for x, y in pts]
    if front_edge == "left":
        return [(y, w - x) for x, y in pts]
    if front_edge == "right":
        return [(h - y, x) for x, y in pts]
    return list(pts)


def _scale_from_dims(floor: PlanFloor, rooms_px: list[list[tuple[float, float]]]) -> list[float]:
    """Meters-per-pixel estimates from rooms whose printed dimensions agree with their outline."""
    out = []
    for room, pts in zip(floor.rooms, rooms_px):
        if not (room.dim_a_m and room.dim_b_m) or len(pts) < 3:
            continue
        x0, y0, x1, y1 = g.bbox(pts)
        bw, bh = x1 - x0, y1 - y0
        if bw < 5 or bh < 5:
            continue
        fill = g.area(pts) / (bw * bh)
        if fill >= 0.9:
            # Nearly rectangular: a traced outline's corner noise inflates its bounding box, so shrink
            # the box to the outline's own area (keeping its aspect) before comparing with the label.
            k = fill**0.5
            bw, bh = bw * k, bh * k
        best = None
        for a, b in ((room.dim_a_m, room.dim_b_m), (room.dim_b_m, room.dim_a_m)):
            sa, sb = a / bw, b / bh
            err = abs(sa - sb) / ((sa + sb) / 2)
            if best is None or err < best[0]:
                best = (err, (sa + sb) / 2)
        if best and best[0] < 0.25:
            out.append(best[1])
    return out


def _cluster(values: list[float], tol: float) -> dict[float, float]:
    """Map each value to the mean of its cluster (values within tol of a neighbour)."""
    mapping: dict[float, float] = {}
    vals = sorted(set(values))
    group: list[float] = []
    for v in vals:
        if group and v - group[-1] > tol:
            m = sum(group) / len(group)
            mapping.update({x: m for x in group})
            group = []
        group.append(v)
    if group:
        m = sum(group) / len(group)
        mapping.update({x: m for x in group})
    return mapping


def _snap_floor(polys: list[list[g.Pt]]) -> tuple[list[list[g.Pt]], dict[float, float], dict[float, float]]:
    xs = [p[0] for poly in polys for p in poly]
    ys = [p[1] for poly in polys for p in poly]
    mx, my = _cluster(xs, SNAP), _cluster(ys, SNAP)
    out = []
    for poly in polys:
        snapped = [(round(mx[x], 2), round(my[y], 2)) for x, y in poly]
        dedup = [p for i, p in enumerate(snapped) if p != snapped[i - 1]]
        out.append(g.simplify_collinear(dedup) if len(dedup) >= 3 else dedup)
    return out, mx, my


def _nearest(v: float, keys: list[float], tol: float) -> float:
    best = min(keys, key=lambda k: abs(k - v), default=v)
    return best if abs(best - v) <= tol else v


def reading_to_building(
    readings: list[tuple[FloorPlanReading, tuple[int, int]]],
    *,
    building_id: str,
    address: Address,
    facts: Facts,
    sources: list[DataSource] | None = None,
    evidence_id: str = "floorplan",
) -> Building:
    plan_floors = [(f, size) for reading, size in readings if reading.is_floor_plan for f in reading.floors if f.rooms]
    if not plan_floors:
        raise ValueError("no readable floors in the floor plan reading(s)")
    warnings: list[str] = []

    # 1. Orient every floor and estimate one scale for the whole plan set.
    # Scale is per image (floor plans of one listing may be separate images at different sizes).
    plan_floors_idx = [(i, f, size) for i, (reading, size) in enumerate(readings) if reading.is_floor_plan for f in reading.floors if f.rooms]
    oriented = []
    scales: list[float] = []
    per_image: dict[int, list[float]] = {}
    for i, f, size in plan_floors_idx:
        rooms_px = [_orient([(p.x, p.y) for p in r.polygon], f.front_edge, size) for r in f.rooms]
        oriented.append((f, size, rooms_px))
        found = _scale_from_dims(f, rooms_px)
        per_image.setdefault(i, []).extend(found)
        scales += found
    image_of = [i for i, _, _ in plan_floors_idx]
    if scales:
        s = statistics.median(scales)
        conf = 0.8
    elif facts.living_area_m2:
        px2 = sum(g.area(p) for f, _, rp in oriented if LEVEL[f.floor] >= 0 for p in rp if len(p) >= 3)
        s = (facts.living_area_m2 / px2) ** 0.5 if px2 else 0.01
        conf = 0.6
        warnings.append("Scale estimated from the living area (no readable room dimensions). Sizes may be off by 10-20%.")
    else:
        bx0, by0, bx1, by1 = g.bbox(p for _, _, rp in oriented for poly in rp for p in poly)
        s = 12.0 / (max(bx1 - bx0, by1 - by0) or 1.0)
        conf = 0.35
        warnings.append("No dimensions or living area available: scale is a guess. Distances are unreliable.")

    # 2. Convert each floor to meters, snap walls, convert openings and stairs.
    built: list[dict] = []
    used_ids: set[str] = set()
    for idx, (f, size, rooms_px) in enumerate(oriented):
        s_img = statistics.median(per_image[image_of[idx]]) if per_image.get(image_of[idx]) else s
        level = LEVEL[f.floor]
        while any(b["level"] == level for b in built):  # two plans labelled the same floor
            level += 1
        fid = FLOOR_ID.get(level, str(level + 1))
        all_px = [p for poly in rooms_px for p in poly]
        x0, _, _, y1 = g.bbox(all_px)

        def to_m(p: g.Pt, s_img: float = s_img, x0: float = x0, y1: float = y1) -> g.Pt:
            return ((p[0] - x0) * s_img, (y1 - p[1]) * s_img)

        polys_m = [[to_m(p) for p in poly] for poly in rooms_px]
        polys_m, mx, my = _snap_floor(polys_m)
        kx, ky = sorted(set(mx.values())), sorted(set(my.values()))
        rooms: list[Room] = []
        label_to_id: dict[str, str] = {}
        for r, poly in zip(f.rooms, polys_m):
            if len(poly) < 3 or g.area(poly) < 0.5:
                warnings.append(f"Skipped unreadable room outline: {r.label} ({f.name})")
                continue
            rid = base = f"{fid}-{_slug(r.label)}"
            k = 2
            while rid in used_ids:
                rid, k = f"{base}-{k}", k + 1
            used_ids.add(rid)
            label_to_id.setdefault(r.label.strip().lower(), rid)
            rooms.append(Room(id=rid, type=r.type, label=r.label.strip().title() if r.label.isupper() else r.label.strip(), polygon=poly, confidence=conf, source="floorplan", evidence=[evidence_id]))
        openings: list[Opening] = []
        for i, o in enumerate(f.openings):
            a = to_m(_orient([(o.a.x, o.a.y)], f.front_edge, size)[0])
            b = to_m(_orient([(o.b.x, o.b.y)], f.front_edge, size)[0])
            a = (round(_nearest(a[0], kx, 0.3), 2), round(_nearest(a[1], ky, 0.3), 2))
            b = (round(_nearest(b[0], kx, 0.3), 2), round(_nearest(b[1], ky, 0.3), 2))
            if g.dist(a, b) < 0.3:
                continue
            between = []
            for name in o.between:
                key = name.strip().lower()
                if key == "exterior":
                    between.append("exterior")
                elif key in label_to_id:
                    between.append(label_to_id[key])
            openings.append(Opening(id=f"{fid}-o{i + 1}", type=o.type, a=a, b=b, rooms=between, confidence=conf * 0.9))
        stairs = []
        for st in f.stairs:
            pts = [to_m(p) for p in _orient([(p.x, p.y) for p in st.polygon], f.front_edge, size)]
            if len(pts) < 3:
                continue
            sx0, sy0, sx1, sy1 = g.bbox(pts)
            if sy1 - sy0 >= sx1 - sx0:
                ends = (((sx0 + sx1) / 2, sy0), ((sx0 + sx1) / 2, sy1))
                width = sx1 - sx0
            else:
                ends = ((sx0, (sy0 + sy1) / 2), (sx1, (sy0 + sy1) / 2))
                width = sy1 - sy0
            stairs.append({"ends": ends, "width": max(0.7, min(width, 1.5)), "marked": st.marked})
        built.append({"level": level, "fid": fid, "name": f.name, "rooms": rooms, "openings": openings, "stairs": stairs})

    built.sort(key=lambda b: b["level"])

    # 3. Stack floors: line up each floor's stair with the floor below; else the front-left corner.
    for lower, upper in zip(built, built[1:]):
        if lower["stairs"] and upper["stairs"]:
            (la, lb), (ua, ub) = lower["stairs"][0]["ends"], upper["stairs"][0]["ends"]
            lc, uc = g.lerp(la, lb, 0.5), g.lerp(ua, ub, 0.5)
            dx, dy = lc[0] - uc[0], lc[1] - uc[1]
        else:
            dx = dy = 0.0
            warnings.append(f"{upper['name']} aligned to {lower['name']} by the outline corner, not by the stairs.")
        if dx or dy:
            for r in upper["rooms"]:
                r.polygon = [(round(x + dx, 2), round(y + dy, 2)) for x, y in r.polygon]
            for o in upper["openings"]:
                o.a = (round(o.a[0] + dx, 2), round(o.a[1] + dy, 2))
                o.b = (round(o.b[0] + dx, 2), round(o.b[1] + dy, 2))
            for st in upper["stairs"]:
                st["ends"] = tuple((x + dx, y + dy) for x, y in st["ends"])

    # 4. Stairs: one flight per pair of consecutive floors, drawn where the lower floor shows it.
    stairs_out: list[Stair] = []
    for lower, upper in zip(built, built[1:]):
        src = lower["stairs"][0] if lower["stairs"] else (upper["stairs"][0] if upper["stairs"] else None)
        if not src:
            warnings.append(f"No stair found between {lower['name']} and {upper['name']}.")
            continue
        a, b = src["ends"]
        # The foot is the end that opens into a room on the lower floor (prefer circulation).
        def opens_into(p: g.Pt, toward: g.Pt) -> int:
            L = max(g.dist(p, toward), 1e-6)
            probe = (p[0] - (toward[0] - p[0]) / L * 0.5, p[1] - (toward[1] - p[1]) / L * 0.5)
            for r in lower["rooms"]:
                if g.point_in_polygon(probe, r.polygon):
                    return 2 if r.type in ("foyer", "hallway") else 1
            return 0
        start, end = (a, b) if opens_into(a, b) >= opens_into(b, a) else (b, a)
        stairs_out.append(
            Stair(
                id=f"stair-{lower['fid']}-{upper['fid']}",
                from_floor=lower["fid"],
                to_floor=upper["fid"],
                start=g.round_pt(start),
                end=g.round_pt(end),
                width=round(src["width"], 2),
                confidence=conf * 0.9,
            )
        )

    floors = [
        Floor(
            id=b["fid"],
            name=FLOOR_NAME.get(b["level"], b["name"]),
            level=b["level"],
            elevation=ELEVATION.get(b["level"], b["level"] * 2.8),
            height=HEIGHT.get(b["level"], 2.4),
            rooms=b["rooms"],
            openings=b["openings"],
        )
        for b in built
    ]

    # 5. Exterior doors become entries.
    entries: list[Entry] = []
    for fl in floors:
        if not fl.rooms:
            continue
        _, y0, _, y1 = g.bbox(p for r in fl.rooms for p in r.polygon)
        for o in fl.openings:
            if "exterior" not in o.rooms or o.type == "window":
                continue
            mid = g.round_pt(g.lerp(o.a, o.b, 0.5))
            if o.type == "garage_door":
                etype, label = "garage_door", "Garage door"
            elif abs(mid[1] - y0) < 0.4:
                etype, label = "front_door", "Front door"
            elif abs(mid[1] - y1) < 0.4:
                etype, label = ("patio_door", "Patio door") if o.type == "sliding_door" else ("rear_door", "Rear door")
            else:
                etype, label = "side_door", "Side door"
            entries.append(Entry(id=f"entry-{o.id}", type=etype, floor=fl.id, position=mid, label=label, confidence=o.confidence))

    building = Building(
        id=building_id,
        address=address,
        facts=facts,
        floors=floors,
        stairs=stairs_out,
        entries=entries,
        sources=sources or [],
        method="floorplan",
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        overall_confidence=round(0.95 * conf, 2),
        warnings=["Layout read from a listing floor plan image. Renovations after the listing date are not reflected."] + warnings,
    )
    enrich(building)
    building.warnings += [f"model check: {p}" for p in validate(building)]
    return building


FLOOR_OF_OBS = {"basement": "B", "main": "1", "upper": "2", "third": "3", "attic": "3"}


def attach_photo_evidence(building: Building, observations: list[PhotoObservation]) -> Building:
    """Add photo evidence, distinguishing features and tactical notes to a plan-based model."""
    seen_notes = {n.text.lower() for n in building.notes}
    for obs in observations:
        if obs.scene == "interior" and obs.room_type:
            fid = FLOOR_OF_OBS.get(obs.floor)
            cands = [r for f in building.floors if fid in (None, f.id) for r in f.rooms if r.type == obs.room_type]
            if len(cands) == 1:
                room = cands[0]
                if obs.photo_id not in room.evidence:
                    room.evidence.append(obs.photo_id)
                for feat in obs.distinguishing_features:
                    if feat not in room.features:
                        room.features.append(feat)
        for t in obs.tactical:
            if t.text.lower() not in seen_notes:
                seen_notes.add(t.text.lower())
                building.notes.append(TacticalNote(category=t.category, text=t.text, source="photos", evidence=[obs.photo_id]))
    return building

