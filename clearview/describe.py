"""Plain-language room descriptions, so a dispatcher and a caller can agree on *which* room.

"I'm in the bedroom" is ambiguous in a four-bedroom house. The descriptor gives each room a
short, distinguishing phrase built from geometry ("Upstairs, front-left corner, above the
living room, near the top of the stairs") that a frightened caller can confirm or correct.
"""

from __future__ import annotations

from . import geometry as g
from .model import CIRCULATION_TYPES, Building, Floor, Room, Stair


def stair_polygon(s: Stair) -> list[g.Pt]:
    (ax, ay), (bx, by) = s.start, s.end
    L = max(g.dist(s.start, s.end), 1e-6)
    ux, uy = (bx - ax) / L, (by - ay) / L
    nx, ny = -uy * s.width / 2, ux * s.width / 2
    return [(ax + nx, ay + ny), (bx + nx, by + ny), (bx - nx, by - ny), (ax - nx, ay - ny)]


def stair_head(s: Stair, beyond: float = 0.5) -> g.Pt:
    L = max(g.dist(s.start, s.end), 1e-6)
    ux, uy = (s.end[0] - s.start[0]) / L, (s.end[1] - s.start[1]) / L
    return (s.end[0] + ux * beyond, s.end[1] + uy * beyond)


def stair_foot(s: Stair, before: float = 0.5) -> g.Pt:
    L = max(g.dist(s.start, s.end), 1e-6)
    ux, uy = (s.end[0] - s.start[0]) / L, (s.end[1] - s.start[1]) / L
    return (s.start[0] - ux * before, s.start[1] - uy * before)


def floor_phrase(floor: Floor, building: Building) -> str:
    levels = sorted({f.level for f in building.floors})
    top = max(levels)
    if floor.level < 0:
        return "Basement" if floor.level == -1 else f"Basement level {abs(floor.level)}"
    if floor.level == 0:
        return "Main floor"
    if floor.level == 1 and top == 1:
        return "Upstairs"
    ordinal = {1: "2nd", 2: "3rd"}.get(floor.level, f"{floor.level + 1}th")
    return f"{ordinal} floor"


def _house_bbox(floor: Floor) -> g.Rect:
    rooms = [r for r in floor.rooms if r.type != "garage"] or floor.rooms
    return g.bbox(p for r in rooms for p in r.polygon)


def position_phrase(room: Room, floor: Floor) -> str:
    x0, y0, x1, y1 = _house_bbox(floor)
    cx, cy = g.centroid(room.polygon)
    fx = (cx - x0) / max(x1 - x0, 1e-6)
    fy = (cy - y0) / max(y1 - y0, 1e-6)
    if room.type == "garage":
        return "garage side" if 0.2 < fx < 0.8 else ("left end" if fx <= 0.2 else "right end")
    depth = "front" if fy < 0.38 else ("back" if fy > 0.62 else "middle")
    side = "left" if fx < 0.38 else ("right" if fx > 0.62 else "center")
    if depth == "middle":
        return {"left": "left side", "right": "right side", "center": "center"}[side]
    if side == "center":
        return f"{depth}, center"
    return f"{depth}-{side} corner"


def _dominant_overlap(room: Room, other_floor: Floor) -> Room | None:
    samples = g.grid_samples(room.polygon, 0.3)
    if not samples:
        return None
    best, best_n = None, 0
    for other in other_floor.rooms:
        n = sum(1 for p in samples if g.point_in_polygon(p, other.polygon))
        if n > best_n:
            best, best_n = other, n
    if best is None or best_n < 0.3 * len(samples):
        return None
    return best


def _distance_to_room(p: g.Pt, room: Room) -> float:
    if g.point_in_polygon(p, room.polygon):
        return 0.0
    return min(g.point_segment_distance(p, a, b) for a, b in g.edges(room.polygon))


def describe_room(room: Room, floor: Floor, building: Building) -> str:
    parts = [floor_phrase(floor, building), position_phrase(room, floor)]
    by_level = {f.level: f for f in building.floors}
    below = by_level.get(floor.level - 1)
    above = by_level.get(floor.level + 1)
    if floor.level > 0 and below is not None:
        under = _dominant_overlap(room, below)
        if under is not None:
            parts.append(f"above the {under.label.lower()}")
    elif floor.level < 0 and above is not None:
        over = _dominant_overlap(room, above)
        if over is not None:
            parts.append(f"under the {over.label.lower()}")
    levels = {f.id: f.level for f in building.floors}
    for s in building.stairs:
        upward = levels.get(s.from_floor, 0) >= 0  # main stair; basement stairs read differently
        if s.to_floor == floor.id:
            head = stair_head(s)
            if g.point_in_polygon(head, room.polygon):
                parts.append("at the top of the stairs" if upward else "by the basement stairs")
                break
            if upward and room.type not in CIRCULATION_TYPES and _distance_to_room(head, room) <= 1.5:
                parts.append("near the top of the stairs")
                break
        if s.from_floor == floor.id and g.point_in_polygon(stair_foot(s), room.polygon):
            parts.append("at the bottom of the stairs")
            break
    if any(o.type in ("door", "sliding_door", "garage_door") and "exterior" in o.rooms and room.id in o.rooms for o in floor.openings):
        parts.append("has an outside door")
    return " · ".join(parts)


def enrich(building: Building) -> Building:
    """Fill derived fields (room areas and descriptors). Returns the same object."""
    for floor in building.floors:
        for room in floor.rooms:
            room.area_m2 = round(g.area(room.polygon), 1)
            room.descriptor = describe_room(room, floor, building)
    return building
