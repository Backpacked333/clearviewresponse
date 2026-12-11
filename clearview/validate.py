"""Consistency checks for a building model. Run before a model is published to responders."""

from __future__ import annotations

from collections import defaultdict, deque

from . import geometry as g
from .describe import stair_foot, stair_head
from .model import Building


def room_at(building: Building, floor_id: str, p: g.Pt):
    for r in building.floor(floor_id).rooms:
        if g.point_in_polygon(p, r.polygon):
            return r
    return None


def connectivity(building: Building) -> dict[str, set[str]]:
    """Room adjacency graph through doors, openings and stairs ("exterior" is a node)."""
    adj: dict[str, set[str]] = defaultdict(set)
    for f in building.floors:
        for o in f.openings:
            if o.type == "window" or len(o.rooms) != 2:
                continue
            a, b = o.rooms
            adj[a].add(b)
            adj[b].add(a)
    for s in building.stairs:
        foot = room_at(building, s.from_floor, stair_foot(s))
        head = room_at(building, s.to_floor, stair_head(s))
        if foot and head:
            adj[foot.id].add(head.id)
            adj[head.id].add(foot.id)
    return adj


def reachable_from_outside(building: Building) -> set[str]:
    adj = connectivity(building)
    seen = {"exterior"}
    q = deque(["exterior"])
    while q:
        n = q.popleft()
        for m in adj[n]:
            if m not in seen:
                seen.add(m)
                q.append(m)
    return seen - {"exterior"}


def validate(building: Building) -> list[str]:
    """Return human-readable problems. An empty list means the model passed every check."""
    problems: list[str] = []
    floor_ids = {f.id for f in building.floors}
    room_ids = {r.id for r in building.all_rooms()}
    if len(room_ids) != len(building.all_rooms()):
        problems.append("duplicate room ids")
    for f in building.floors:
        for r in f.rooms:
            if len(r.polygon) < 3 or g.area(r.polygon) < 0.5:
                problems.append(f"room {r.id} has a degenerate polygon")
        rooms = f.rooms
        for i in range(len(rooms)):
            for j in range(i + 1, len(rooms)):
                ov = g.overlap_area(rooms[i].polygon, rooms[j].polygon, step=0.2)
                if ov > 0.4:
                    problems.append(f"rooms {rooms[i].id} and {rooms[j].id} overlap by ~{ov:.1f} m2")
        for o in f.openings:
            for rid in o.rooms:
                if rid != "exterior" and rid not in room_ids:
                    problems.append(f"opening {o.id} references unknown room {rid}")
    for s in building.stairs:
        if s.from_floor not in floor_ids or s.to_floor not in floor_ids:
            problems.append(f"stair {s.id} references an unknown floor")
            continue
        if room_at(building, s.from_floor, stair_foot(s)) is None:
            problems.append(f"stair {s.id}: no room at the foot of the stair")
        if room_at(building, s.to_floor, stair_head(s)) is None:
            problems.append(f"stair {s.id}: no room at the head of the stair")
    unreachable = room_ids - reachable_from_outside(building)
    for rid in sorted(unreachable):
        problems.append(f"room {rid} cannot be reached from an entry")
    return problems
