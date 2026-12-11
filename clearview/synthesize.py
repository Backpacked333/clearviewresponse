"""Layout synthesis: a *probable* floor plan when no scan, agency plan, 3D tour or floor-plan
image exists for a building.

It starts from a room program (what rooms exist and on which floor) taken from property facts,
listing room data and, when available, the rooms Claude identified in listing photos, and packs
them into the building footprint using the layout most common for that kind of house: a
circulation spine (foyer, hall, stair) between two wings of rooms, stairs stacked between floors.

Everything this module produces is marked low-confidence ("inferred", or "photos" when photo
evidence supports a room). It is a rough guide to where rooms probably are, never a verified plan.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import geometry as g
from .describe import enrich, stair_foot, stair_head, stair_polygon
from .model import (
    CIRCULATION_TYPES,
    HABITABLE_TYPES,
    Address,
    Building,
    DataSource,
    Entry,
    Facts,
    Floor,
    Hazard,
    Opening,
    Room,
    Stair,
    TacticalNote,
)
from .validate import validate

SLAB = 0.25  # floor structure between levels, meters
CEILING = {-1: 2.3, 0: 2.7}  # basement, main floor; upper floors use UPPER_CEILING
UPPER_CEILING = 2.5
STAIR_W = 1.0
LANDING = 0.9
RISER, TREAD = 0.19, 0.26
MIN_BAND = 1.4
MIN_SPLIT = 1.2
NO_WINDOW = {"closet", "hallway", "foyer", "pantry", "storage", "utility", "mudroom", "unfinished"}
OPEN_PLAN = {
    frozenset(p)
    for p in [("kitchen", "dining"), ("kitchen", "family"), ("living", "dining"), ("living", "family"), ("dining", "family")]
}
REAR_DOOR_PREF = ["kitchen", "mudroom", "laundry", "family", "dining", "hallway", "living"]
GARAGE_LINK_PREF = ["mudroom", "laundry", "kitchen", "hallway", "foyer", "pantry", "dining", "family", "living"]


@dataclass
class ProgramRoom:
    type: str
    label: str
    level: int
    target_area: float
    confidence: float = 0.25
    source: str = "inferred"
    evidence: list[str] = field(default_factory=list)
    features: list[str] = field(default_factory=list)
    attach_to: str | None = None  # label of the room this one opens into (ensuite bath, walk-in closet)
    zone: str | None = None  # left | right | spine_front | spine_back | garage (None: auto)


@dataclass
class Program:
    levels_above_grade: int
    basement: bool = False
    basement_finished: bool = False
    garage_spaces: int = 0
    garage_side: str = "right"  # as seen from the street
    rooms: list[ProgramRoom] = field(default_factory=list)
    notes: list[TacticalNote] = field(default_factory=list)
    hazards: list[Hazard] = field(default_factory=list)

    def on(self, level: int) -> list[ProgramRoom]:
        return [r for r in self.rooms if r.level == level]


def default_program(f: Facts) -> Program:
    """The room program implied by assessor/listing facts alone."""
    stories = max(1, math.ceil((f.stories or 1) - 0.25))
    beds = f.beds if f.beds is not None else 3
    full = f.baths_full if f.baths_full is not None else max(1, (beds + 1) // 2)
    half = f.baths_half if f.baths_half is not None else (1 if stories >= 2 else 0)
    p = Program(
        levels_above_grade=stories,
        basement=bool(f.basement),
        basement_finished=bool(f.basement_finished),
        garage_spaces=f.garage_spaces or 0,
    )
    add = p.rooms.append
    add(ProgramRoom("foyer", "Foyer", 0, 6, zone="spine_front"))
    if stories >= 2:
        add(ProgramRoom("living", "Living room", 0, 20, zone="left"))
        if (f.living_area_m2 or 0) > 190 or beds >= 4:
            add(ProgramRoom("family", "Family room", 0, 18, zone="left"))
        add(ProgramRoom("dining", "Dining room", 0, 14, zone="right"))
        add(ProgramRoom("kitchen", "Kitchen", 0, 17, zone="right"))
        for i in range(half):
            add(ProgramRoom("half_bath", "Half bath" if half == 1 else f"Half bath {i + 1}", 0, 3, zone="spine_back"))
        add(ProgramRoom("laundry", "Laundry", 0, 4, zone="spine_back"))
        upper = 1
        add(ProgramRoom("closet", "Linen closet", upper, 2, zone="spine_front"))
        add(ProgramRoom("bedroom", "Primary bedroom", upper, 18, zone="right"))
        if full >= 2:
            add(ProgramRoom("closet", "Walk-in closet", upper, 5, attach_to="Primary bedroom", zone="right"))
            add(ProgramRoom("bathroom", "Primary bath", upper, 8, attach_to="Primary bedroom", zone="right"))
        for i in range(2, beds + 1):
            add(ProgramRoom("bedroom", f"Bedroom {i}", upper, 12, zone="left"))
        add(ProgramRoom("bathroom", "Hall bath", upper, 5, zone="spine_back"))
        for i in range(max(0, full - 2)):
            add(ProgramRoom("bathroom", f"Bath {i + 3}", upper, 5, zone="left"))
        for lvl in range(2, stories):  # 3+ story homes: extra bedrooms upstairs are unknown
            add(ProgramRoom("other", f"Floor {lvl + 1} room", lvl, 30, zone="left"))
    else:
        add(ProgramRoom("living", "Living room", 0, 20, zone="left"))
        add(ProgramRoom("dining", "Dining room", 0, 12, zone="left"))
        add(ProgramRoom("kitchen", "Kitchen", 0, 15, zone="left"))
        add(ProgramRoom("bedroom", "Primary bedroom", 0, 16, zone="right"))
        if full >= 2:
            add(ProgramRoom("bathroom", "Primary bath", 0, 6, attach_to="Primary bedroom", zone="right"))
        for i in range(2, beds + 1):
            add(ProgramRoom("bedroom", f"Bedroom {i}", 0, 11, zone="right"))
        add(ProgramRoom("bathroom", "Hall bath", 0, 5, zone="spine_back"))
        for i in range(max(0, full - 2)):
            add(ProgramRoom("bathroom", f"Bath {i + 3}", 0, 5, zone="right"))
        for i in range(half):
            add(ProgramRoom("half_bath", "Half bath" if half == 1 else f"Half bath {i + 1}", 0, 3, zone="left"))
        add(ProgramRoom("laundry", "Laundry", 0, 4, zone="spine_back"))
    if p.basement:
        if p.basement_finished:
            add(ProgramRoom("rec_room", "Rec room", -1, 30, zone="left"))
            add(ProgramRoom("storage", "Storage", -1, 10, zone="right"))
        else:
            add(ProgramRoom("unfinished", "Unfinished basement", -1, 40, zone="left"))
        add(ProgramRoom("utility", "Utility room", -1, 10, zone="right"))
    if p.garage_spaces:
        add(ProgramRoom("garage", "Garage", 0, 20 * min(p.garage_spaces, 3), zone="garage"))
    return p


# --------------------------------------------------------------------------------------------
# Layout


@dataclass
class Placed:
    prog: ProgramRoom
    id: str
    rects: list[g.Rect]
    poly: list[g.Pt] = field(default_factory=list)

    @property
    def type(self) -> str:
        return self.prog.type

    @property
    def label(self) -> str:
        return self.prog.label


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def _fill(total: float, weights: list[float], minimum: float) -> list[float]:
    """Split `total` in proportion to weights, giving every part at least `minimum` if possible."""
    n = len(weights)
    if n == 0:
        return []
    if n * minimum >= total:
        return [total / n] * n
    locked: dict[int, float] = {}
    while True:
        free = [i for i in range(n) if i not in locked]
        remaining = total - sum(locked.values())
        wsum = sum(weights[i] for i in free) or 1.0
        sizes = {i: remaining * weights[i] / wsum for i in free}
        small = [i for i in free if sizes[i] < minimum]
        if not small:
            break
        for i in small:
            locked[i] = minimum
    return [locked.get(i, sizes.get(i, 0.0)) for i in range(n)]


def _cuts(start: float, end: float, sizes: list[float]) -> list[tuple[float, float]]:
    out, cur = [], start
    for i, s in enumerate(sizes):
        nxt = end if i == len(sizes) - 1 else round(cur + s, 2)
        out.append((round(cur, 2), round(nxt, 2)))
        cur = nxt
    return out


def _bands_for_wing(rooms: list[ProgramRoom], wing_width: float) -> list[list[ProgramRoom]]:
    """Group a wing's rooms into front-to-back bands; ensuite rooms share a band behind their parent."""
    bands: list[list[ProgramRoom]] = []
    attached: dict[str, list[ProgramRoom]] = {}
    for r in rooms:
        if r.attach_to:
            attached.setdefault(r.attach_to, []).append(r)
    for r in rooms:
        if r.attach_to and any(p.label == r.attach_to for p in rooms):
            continue
        bands.append([r])
        if r.label in attached:
            bands.append(attached.pop(r.label))
    for orphans in attached.values():
        bands.append(orphans)
    # Too many thin bands: pair the last two single bedrooms side by side when the wing is wide enough.
    while len(bands) > 3 and wing_width >= 2 * MIN_SPLIT + 2.4:
        singles = [i for i, b in enumerate(bands) if len(b) == 1 and b[0].type == "bedroom"]
        if len(singles) < 2:
            break
        i, j = singles[-2], singles[-1]
        bands[i] = bands[i] + bands[j]
        del bands[j]
    return bands


def _place_wing(x0: float, x1: float, y0: float, y1: float, bands: list[list[ProgramRoom]]) -> list[tuple[ProgramRoom, g.Rect]]:
    out: list[tuple[ProgramRoom, g.Rect]] = []
    depths = _fill(y1 - y0, [sum(r.target_area for r in b) for b in bands], MIN_BAND)
    for band, (ya, yb) in zip(bands, _cuts(y0, y1, depths)):
        widths = _fill(x1 - x0, [r.target_area for r in band], MIN_SPLIT)
        for r, (xa, xb) in zip(band, _cuts(x0, x1, widths)):
            out.append((r, (xa, ya, xb, yb)))
    return out


def _floor_meta(levels: list[int]) -> dict[int, tuple[str, str, float, float]]:
    """level -> (id, name, elevation, ceiling height)."""
    top = max(levels)
    meta = {}
    for lvl in sorted(levels):
        if lvl < 0:
            fid, name = "B", "Basement"
        else:
            fid = str(lvl + 1)
            name = "Main floor" if lvl == 0 else ("Upstairs" if top == 1 else f"Floor {lvl + 1}")
        height = CEILING.get(lvl, UPPER_CEILING)
        meta[lvl] = (fid, name, 0.0, height)
    if -1 in meta:
        fid, name, _, h = meta[-1]
        meta[-1] = (fid, name, -(h + SLAB), h)
    elev = 0.0
    for lvl in sorted(level for level in levels if level >= 0):
        fid, name, _, h = meta[lvl]
        meta[lvl] = (fid, name, round(elev, 2), h)
        elev += h + SLAB
    return meta


GARAGE_WIDTH = {1: 3.8, 2: 6.4, 3: 9.2}  # by number of spaces (meters)


def layout(program: Program, width: float | None = None, depth: float | None = None):
    """Place the program's rooms. Returns (floors, stairs, entries, warnings)."""
    levels = sorted({0, *range(program.levels_above_grade), *([-1] if program.basement else [])})
    meta = _floor_meta(levels)
    has_stair = len(levels) > 1
    rises = [meta[levels[i + 1]][2] - meta[levels[i]][2] for i in range(len(levels) - 1)]
    run = (math.ceil(max(rises) / RISER) - 1) * TREAD if has_stair else 0.0

    above = [lvl for lvl in levels if lvl >= 0]
    per_floor = max(sum(r.target_area for r in program.on(lvl) if r.zone != "garage") for lvl in above)
    warnings: list[str] = []
    has_garage = any(r.zone == "garage" for r in program.on(0))
    garage_w = GARAGE_WIDTH[max(1, min(program.garage_spaces or 2, 3))] if has_garage else 0.0
    if width and depth:
        W, D = width - garage_w, depth  # building footprints include an attached garage
        if W < 4.0 or per_floor > 1.05 * W * D:
            warnings.append(
                f"The building footprint ({width:.0f} x {depth:.0f} m) is too small for the rooms the property data lists, "
                "so it was not used. Check that the footprint is the house and not an outbuilding."
            )
            width = depth = None
    if not (width and depth):
        A = per_floor * 1.25
        W = math.sqrt(A * 1.3)
        D = A / W
    min_depth = run + 4.2 if has_stair else 6.0
    if D < min_depth:
        W, D = max(W * D / min_depth, 6.0), min_depth
    W, D = round(W, 1), round(D, 1)

    spine = 2.4 if has_stair else 1.6
    centered = W >= spine + 6.0
    sx0 = round((W - spine) / 2, 1) if centered else 0.0
    sx1 = round(sx0 + spine, 2)
    sc0 = round(sx1 - STAIR_W, 2)  # stair column
    ys = round(max(1.6, min(2.6, D - run - LANDING - 1.6)), 2) if has_stair else 0.0
    ye = round(ys + run, 2)
    if has_stair and ye + LANDING > D - 0.5:
        warnings.append("stair run barely fits the assumed footprint")

    placed: dict[int, list[Placed]] = {lvl: [] for lvl in levels}
    ids: set[str] = set()

    def put(lvl: int, prog: ProgramRoom, rects: list[g.Rect]) -> Placed:
        fid = meta[lvl][0]
        rid = base = f"{fid}-{_slug(prog.label)}"
        k = 2
        while rid in ids:
            rid, k = f"{base}-{k}", k + 1
        ids.add(rid)
        pl = Placed(prog, rid, rects, g.rect_union_outline(rects))
        placed[lvl].append(pl)
        return pl

    def gen(lvl: int, type_: str, label: str, conf: float) -> ProgramRoom:
        return ProgramRoom(type_, label, lvl, 0.0, confidence=conf)

    for lvl in levels:
        rooms = [r for r in program.on(lvl) if r.zone != "garage"]
        conf = min((r.confidence for r in rooms), default=0.25)
        front = [r for r in rooms if r.zone == "spine_front"]
        back = [r for r in rooms if r.zone == "spine_back"]
        left = [r for r in rooms if r.zone == "left" or (r.zone is None and r.type in HABITABLE_TYPES)]
        right = [r for r in rooms if r not in front + back + left]
        if not centered:
            right, left = left + right, []
        spine_rects: list[tuple[ProgramRoom, list[g.Rect]]] = []

        if lvl == -1:
            # Basement: rooms fill the whole rectangle except the stair column.
            lx1 = sc0 if centered else sc0
            wing_l = (0.0, lx1) if centered else (0.0, sc0)
            wing_r = (sx1, W)
            lrooms = left + front + back
            if not lrooms:
                lrooms = [gen(lvl, "unfinished", "Basement", conf)]
            lplaced = _place_wing(*wing_l, 0.0, D, _bands_for_wing(lrooms, wing_l[1] - wing_l[0]))
            for i, (r, rect) in enumerate(lplaced):
                rects = [rect]
                if i == 0:
                    rects.append((sc0, 0.0, sx1, ys))
                if i == len(lplaced) - 1:
                    rects.append((sc0, ye, sx1, D))
                put(lvl, r, rects)
            if right:
                for r, rect in _place_wing(*wing_r, 0.0, D, _bands_for_wing(right, W - sx1)):
                    put(lvl, r, [rect])
            else:
                put(lvl, gen(lvl, "storage", "Storage", conf), [(sx1, 0.0, W, D)])
            continue

        has_below_stair = has_stair and lvl > levels[0]
        if lvl == 0 or not has_below_stair:
            # Main floor (or the lowest floor above grade): foyer, hall beside the stair, rear hall.
            fd = ys if has_stair else min(2.2, D * 0.3)
            foyer = next((r for r in front if r.type == "foyer"), None) or gen(lvl, "foyer", "Foyer", conf)
            spine_rects.append((foyer, [(sx0, 0.0, sx1, fd)]))
            extra_front = [r for r in front if r is not foyer]
            if has_stair:
                spine_rects.append((gen(lvl, "hallway", "Hall", conf), [(sx0, ys, sc0, ye)]))
                rear_end = ye + LANDING if back else D
                spine_rects.append((gen(lvl, "hallway", "Rear hall", conf), [(sx0, ye, sx1, rear_end)]))
                back_y0 = rear_end
            else:
                back_y0 = D - 2.4 if back else D
                spine_rects.append((gen(lvl, "hallway", "Hall", conf), [(sx0, fd, sx1, back_y0)]))
            right = right + extra_front
        else:
            # Upper floor: hall wraps the stairwell; linen/bath at the ends of the spine.
            f_end = min(1.4, ys - 1.0) if front and ys >= 2.4 else 0.0
            if f_end > 0:
                widths = _fill(spine, [r.target_area for r in front], MIN_SPLIT)
                for r, (xa, xb) in zip(front, _cuts(sx0, sx1, widths)):
                    spine_rects.append((r, [(xa, 0.0, xb, f_end)]))
            else:
                right = right + front
            hall = [(sx0, f_end, sx1, ys), (sx0, ys, sc0, ye), (sx0, ye, sx1, ye + LANDING)]
            if not back:
                hall[-1] = (sx0, ye, sx1, D)
            spine_rects.append((gen(lvl, "hallway", "Hall", conf), [h for h in hall if h[3] - h[1] > 0.05]))
            back_y0 = ye + LANDING if back else D
        if back:
            if spine >= 2 * MIN_SPLIT:
                widths = _fill(spine, [r.target_area for r in back[:2]], MIN_SPLIT)
                for r, (xa, xb) in zip(back[:2], _cuts(sx0, sx1, widths)):
                    spine_rects.append((r, [(xa, back_y0, xb, D)]))
            else:
                depths = _fill(D - back_y0, [r.target_area for r in back[:2]], MIN_SPLIT)
                for r, (ya, yb) in zip(back[:2], _cuts(back_y0, D, depths)):
                    spine_rects.append((r, [(sx0, ya, sx1, yb)]))
            right = right + back[2:]
        for r, rects in spine_rects:
            put(lvl, r, rects)
        if centered and left:
            for r, rect in _place_wing(0.0, sx0, 0.0, D, _bands_for_wing(left, sx0)):
                put(lvl, r, [rect])
        if right:
            for r, rect in _place_wing(sx1, W, 0.0, D, _bands_for_wing(right, W - sx1)):
                put(lvl, r, [rect])

    # Garage on the main floor, front-aligned on one side of the house.
    garage_prog = next((r for r in program.on(0) if r.zone == "garage"), None)
    x_shift = 0.0
    if garage_prog:
        gw = garage_w
        gd = round(min(D, 6.8), 2)
        if program.garage_side == "left":
            x_shift = gw
            put(0, garage_prog, [(-gw, 0.0, 0.0, gd)])
        else:
            put(0, garage_prog, [(W, 0.0, W + gw, gd)])

    stairs: list[Stair] = []
    for a, b in zip(levels, levels[1:]):
        stairs.append(
            Stair(
                id=f"stair-{meta[a][0]}-{meta[b][0]}",
                from_floor=meta[a][0],
                to_floor=meta[b][0],
                start=(round(sc0 + STAIR_W / 2 + x_shift, 2), ys),
                end=(round(sc0 + STAIR_W / 2 + x_shift, 2), ye),
                width=STAIR_W,
                confidence=0.35,
            )
        )

    floors: list[Floor] = []
    entries: list[Entry] = []
    for lvl in levels:
        fid, name, elev, height = meta[lvl]
        pls = placed[lvl]
        if x_shift:
            for p in pls:
                p.rects = [(r[0] + x_shift, r[1], r[2] + x_shift, r[3]) for r in p.rects]
                p.poly = [(x + x_shift, y) for x, y in p.poly]
        stair_polys = [stair_polygon(s) for s in stairs if fid in (s.from_floor, s.to_floor)]
        landings = [stair_foot(s) for s in stairs if s.from_floor == fid] + [stair_head(s) for s in stairs if s.to_floor == fid]
        openings, floor_entries = _connect(fid, pls, stair_polys, landings, program)
        entries += floor_entries
        rooms = [
            Room(
                id=p.id,
                type=p.type,  # type: ignore[arg-type]
                label=p.label,
                polygon=[g.round_pt(pt) for pt in p.poly],
                confidence=round(min(0.5, p.prog.confidence), 2),
                source="photos" if p.prog.evidence else "inferred",  # type: ignore[arg-type]
                evidence=p.prog.evidence,
                features=p.prog.features,
            )
            for p in pls
        ]
        floors.append(Floor(id=fid, name=name, level=lvl, elevation=elev, height=height, rooms=rooms, openings=openings))
    return floors, stairs, entries, warnings


def _connect(fid: str, pls: list[Placed], stair_polys, landings: list[g.Pt], program: Program) -> tuple[list[Opening], list[Entry]]:
    openings: list[Opening] = []
    entries: list[Entry] = []
    linked: set[frozenset[str]] = set()

    def add(kind: str, a: g.Pt, b: g.Pt, rooms: list[str], conf: float = 0.25) -> Opening:
        o = Opening(id=f"{fid}-o{len(openings) + 1}", type=kind, a=g.round_pt(a), b=g.round_pt(b), rooms=rooms, confidence=conf)  # type: ignore[arg-type]
        openings.append(o)
        return o

    def segs_between(p: Placed, q: Placed, min_len: float = 0.9):
        return [s for s in g.shared_segments(p.poly, q.poly) if g.dist(*s) >= min_len]

    def link(p: Placed, q: Placed, kind: str = "door") -> bool:
        key = frozenset((p.id, q.id))
        if key in linked:
            return True
        segs = segs_between(p, q)
        if not segs:
            return False
        a, b = max(segs, key=lambda s: g.dist(*s))
        L = g.dist(a, b)
        w = min(max(1.2, 0.45 * L), L - 0.3) if kind == "opening" else min(0.85, L - 0.2)
        add(kind, g.lerp(a, b, 0.5 - w / (2 * L)), g.lerp(a, b, 0.5 + w / (2 * L)), [p.id, q.id])
        linked.add(key)
        return True

    circ = [p for p in pls if p.type in CIRCULATION_TYPES]
    by_label = {p.label: p for p in pls}
    for i, p in enumerate(circ):
        for q in circ[i + 1 :]:
            link(p, q, "opening")
    for p in pls:
        if p.type in CIRCULATION_TYPES or p.type == "garage":
            continue
        parent = by_label.get(p.prog.attach_to or "")
        if parent and link(p, parent):
            continue
        cands = [(max(g.dist(*s) for s in segs_between(p, c)), c) for c in circ if segs_between(p, c)]
        if cands:
            c = max(cands, key=lambda t: t[0])[1]
            open_to_foyer = p.type in {"living", "dining", "family"} and c.type == "foyer"
            link(p, c, "opening" if open_to_foyer else "door")
    for i, p in enumerate(pls):
        for q in pls[i + 1 :]:
            if frozenset((p.type, q.type)) in OPEN_PLAN:
                link(p, q, "opening")
    # Rooms with no wall on a hall (inner rooms of a deep wing) must still be reachable: grow
    # outward from the circulation, each time adding the door that best extends what is reached.
    house = [p for p in pls if p.type != "garage"]
    roots = {p.id for p in house if p.type in CIRCULATION_TYPES}
    if not roots:  # e.g. a basement with no hall: start in the room the stairs land in
        roots = {p.id for p in house if any(g.point_in_polygon(pt, p.poly) for pt in landings)}
    if not roots and house:
        roots = {max(house, key=lambda p: g.area(p.poly)).id}

    def rank(q: Placed) -> int:  # prefer a door into a hall, then a living space; baths and closets last
        if q.type in CIRCULATION_TYPES:
            return 0
        if q.type in ("closet", "bathroom", "half_bath", "pantry"):
            return 3
        return 2 if q.type in ("utility", "laundry", "storage", "unfinished") else 1

    while True:
        reached, stack = set(roots), list(roots)
        while stack:
            cur = stack.pop()
            for key in linked:
                if cur in key:
                    for other in key - {cur}:
                        if other not in reached:
                            reached.add(other)
                            stack.append(other)
        options = [
            (rank(q), -max(g.dist(*seg) for seg in segs_between(p, q)), p, q)
            for p in house
            if p.id not in reached
            for q in house
            if q.id in reached and segs_between(p, q)
        ]
        if not options:
            break
        _, _, p, q = min(options, key=lambda t: t[:2])
        link(p, q, "opening" if frozenset((p.type, q.type)) in OPEN_PLAN else "door")

    def exterior(p: Placed, direction: str | None = None):
        out = []
        for a, b, n in g.unshared_segments(p.poly, [q.poly for q in pls if q is not p]):
            mid = g.lerp(a, b, 0.5)
            probe = (mid[0] + n[0] * 0.3, mid[1] + n[1] * 0.3)
            if any(g.point_in_polygon(probe, sp) for sp in stair_polys):
                continue
            if direction == "front" and n[1] > -0.5:
                continue
            if direction == "back" and n[1] < 0.5:
                continue
            out.append((a, b, n))
        return out

    def on_segment(a: g.Pt, b: g.Pt) -> list[tuple[float, float]]:
        L = g.dist(a, b)
        ivs = []
        for o in openings:
            iv = g.overlap_interval(a, b, o.a, o.b, tol=0.05)
            if iv:
                ivs.append(iv)
        return [(lo / L, hi / L) for lo, hi in ivs]

    def place_on(a: g.Pt, b: g.Pt, width: float, at: float = 0.5) -> tuple[g.Pt, g.Pt] | None:
        L = g.dist(a, b)
        if L < width + 0.3:
            return None
        half = width / (2 * L)
        busy = on_segment(a, b)
        for t in (at, 0.5, 0.25, 0.75):
            t = min(max(t, half + 0.15 / L), 1 - half - 0.15 / L)
            if all(t + half + 0.1 / L <= lo or t - half - 0.1 / L >= hi for lo, hi in busy):
                return g.lerp(a, b, t - half), g.lerp(a, b, t + half)
        return None

    level_main = any(p.type == "foyer" for p in pls) and not fid.startswith("B")
    if level_main:
        foyer = next(p for p in pls if p.type == "foyer")
        segs = exterior(foyer, "front")
        if segs:
            a, b, _ = max(segs, key=lambda s: g.dist(s[0], s[1]))
            spot = place_on(a, b, 0.95)
            if spot:
                add("door", *spot, [foyer.id, "exterior"], 0.35)
                entries.append(Entry(id="entry-front", type="front_door", floor=fid, position=g.round_pt(g.lerp(*spot, 0.5)), label="Front door", confidence=0.35))
        for t in REAR_DOOR_PREF:
            cands = [p for p in pls if p.type == t and exterior(p, "back")]
            if cands:
                p = cands[0]
                a, b, _ = max(exterior(p, "back"), key=lambda s: g.dist(s[0], s[1]))
                spot = place_on(a, b, 0.9, at=0.7)
                if spot:
                    add("door", *spot, [p.id, "exterior"], 0.25)
                    entries.append(Entry(id="entry-rear", type="rear_door", floor=fid, position=g.round_pt(g.lerp(*spot, 0.5)), label=f"Rear door ({p.label.lower()})", confidence=0.25))
                    break
        garage = next((p for p in pls if p.type == "garage"), None)
        if garage:
            segs = exterior(garage, "front")
            if segs:
                a, b, _ = max(segs, key=lambda s: g.dist(s[0], s[1]))
                width = {1: 2.7, 2: 4.9}.get(program.garage_spaces, 7.3)
                spot = place_on(a, b, min(width, g.dist(a, b) - 0.8))
                if spot:
                    add("garage_door", *spot, [garage.id, "exterior"], 0.4)
                    entries.append(Entry(id="entry-garage", type="garage_door", floor=fid, position=g.round_pt(g.lerp(*spot, 0.5)), label="Garage door", confidence=0.4))
            for t in GARAGE_LINK_PREF:
                cands = [p for p in pls if p.type == t and segs_between(p, garage)]
                if cands and link(garage, cands[0]):
                    break

    for p in pls:
        if p.type in NO_WINDOW:
            continue
        segs = exterior(p)
        if not segs:
            continue
        if p.type in ("bathroom", "half_bath", "laundry", "garage"):
            a, b, _ = max(segs, key=lambda s: g.dist(s[0], s[1]))
            spot = place_on(a, b, 0.6 if p.type != "garage" else 0.9)
            if spot:
                add("window", *spot, [p.id, "exterior"])
            continue
        for a, b, _ in segs:
            L = g.dist(a, b)
            if L < 1.8:
                continue
            w = 0.9 if fid == "B" else round(min(1.4, 0.45 * L), 2)
            spot = place_on(a, b, w)
            if spot:
                add("window", *spot, [p.id, "exterior"])
                if fid == "B" and p.type in ("bedroom", "rec_room") and not any(e.type == "window_egress" for e in entries):
                    entries.append(Entry(id=f"entry-egress-{p.id}", type="window_egress", floor=fid, position=g.round_pt(g.lerp(*spot, 0.5)), label=f"Egress window ({p.label.lower()})", confidence=0.2))
    return openings, entries


def synthesize(
    program: Program,
    *,
    building_id: str,
    address: Address,
    facts: Facts,
    width: float | None = None,
    depth: float | None = None,
    sources: list[DataSource] | None = None,
    generated_at: str | None = None,
) -> Building:
    floors, stairs, entries, warnings = layout(program, width, depth)
    any_photo = any(r.evidence for r in program.rooms)
    building = Building(
        id=building_id,
        address=address,
        facts=facts,
        floors=floors,
        stairs=stairs,
        entries=entries,
        hazards=program.hazards,
        notes=program.notes,
        sources=sources or [],
        method="photos" if any_photo else "inferred",
        generated_at=generated_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        overall_confidence=0.0,
        warnings=[
            "Room positions are INFERRED from property facts"
            + (" and listing photos" if any_photo else "")
            + ", not taken from a floor plan. Use as a rough guide; verify on entry."
        ]
        + warnings,
    )
    rooms = building.all_rooms()
    building.overall_confidence = round(0.85 * sum(r.confidence for r in rooms) / max(len(rooms), 1), 2)
    enrich(building)
    building.warnings += [f"model check: {p}" for p in validate(building)]
    return building
