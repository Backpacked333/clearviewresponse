"""Measure how well a building model matches ground truth.

`render_plan` draws a listing-style floor-plan image from a known model (walls, doors, windows,
stairs, room names and dimensions). `score` compares a model read back from that image, or
built any other way, against the truth: which rooms were found, how well their outlines
overlap, whether their sizes are right, and whether the doors between them were found.
`clearview eval` runs the whole loop through Claude.
"""

from __future__ import annotations

import math
import statistics

from PIL import Image, ImageDraw, ImageFont

from . import geometry as g
from .describe import stair_polygon
from .model import Building, Floor

CAPTION = {-1: "LOWER LEVEL", 0: "MAIN LEVEL", 1: "UPPER LEVEL", 2: "THIRD LEVEL"}


def _font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def _feet(m: float) -> str:
    inches = round(m / 0.0254)
    return f"{inches // 12}'{inches % 12}\""


def _label_point(poly: list[g.Pt]) -> g.Pt:
    """An interior point well away from the walls (centroids fall outside L-shaped rooms)."""
    best, best_d = g.centroid(poly), -1.0
    for p in g.grid_samples(poly, 0.2):
        d = min(g.point_segment_distance(p, a, b) for a, b in g.edges(poly))
        if d > best_d + 1e-9:
            best, best_d = p, d
    return best


def render_plan(b: Building, px_per_m: float = 44.0) -> Image.Image:
    """All floors side by side, front of the house at the bottom, like a listing floor plan."""
    floors = sorted(b.floors, key=lambda f: f.level)
    x0, y0, x1, y1 = g.bbox(p for f in floors for r in f.rooms for p in r.polygon)
    margin, s = 1.2, px_per_m
    pw = round((x1 - x0 + 2 * margin) * s)
    ph = round((y1 - y0 + 2 * margin) * s) + 50
    img = Image.new("RGB", (pw * len(floors), ph), "white")
    d = ImageDraw.Draw(img)
    big, small, cap = _font(15), _font(12), _font(20)
    for i, f in enumerate(floors):
        ox = i * pw

        def P(pt: g.Pt, ox: int = ox) -> tuple[float, float]:
            return (ox + (pt[0] - x0 + margin) * s, (y1 - pt[1] + margin) * s)

        _draw_floor(d, b, f, P, s, big, small)
        text = CAPTION.get(f.level, f.name.upper())
        w = d.textlength(text, font=cap)
        d.text((ox + (pw - w) / 2, ph - 40), text, fill="black", font=cap)
    return img


def _draw_floor(d: ImageDraw.ImageDraw, b: Building, f: Floor, P, s: float, big, small) -> None:
    for r in f.rooms:
        pts = [P(p) for p in r.polygon]
        d.line(pts + [pts[0]], fill="black", width=5, joint="curve")
    # Stairs: treads, with UP at the foot of a flight leaving this floor, DN at the head of one arriving.
    for st in b.stairs:
        if f.id not in (st.from_floor, st.to_floor):
            continue
        poly = stair_polygon(st)
        d.polygon([P(p) for p in poly], outline="black", width=2)
        n = max(int(g.dist(st.start, st.end) / 0.28), 2)
        for k in range(1, n):
            t = k / n
            d.line([P(g.lerp(poly[0], poly[1], t)), P(g.lerp(poly[3], poly[2], t))], fill="black", width=1)
        if f.id == st.from_floor:
            tip, tail = g.lerp(st.start, st.end, 0.45), g.lerp(st.start, st.end, 0.1)
            d.line([P(tail), P(tip)], fill="black", width=2)
            d.text(P(g.lerp(st.start, st.end, 0.25)), "UP", fill="black", font=small, anchor="lm")
        else:
            d.text(P(g.lerp(st.start, st.end, 0.8)), "DN", fill="black", font=small, anchor="lm")
    for o in f.openings:
        a, bb = P(o.a), P(o.b)
        L = math.dist(a, bb)
        if L < 1:
            continue
        d.line([a, bb], fill="white", width=7)
        ux, uy = (bb[0] - a[0]) / L, (bb[1] - a[1]) / L
        nx, ny = -uy, ux
        if o.type == "window":
            for off in (-2.5, 0, 2.5):
                d.line([(a[0] + nx * off, a[1] + ny * off), (bb[0] + nx * off, bb[1] + ny * off)], fill="black", width=1)
        elif o.type == "door":
            room = b.room(o.rooms[0]) if o.rooms and o.rooms[0] in {r.id for r in f.rooms} else None
            if room is not None:  # swing the door into its first room
                cx, cy = P(g.centroid(room.polygon))
                if (cx - a[0]) * nx + (cy - a[1]) * ny < 0:
                    nx, ny = -nx, -ny
            leaf = (a[0] + nx * L, a[1] + ny * L)
            d.line([a, leaf], fill="black", width=2)
            a1 = math.degrees(math.atan2(bb[1] - a[1], bb[0] - a[0]))
            a2 = math.degrees(math.atan2(leaf[1] - a[1], leaf[0] - a[0]))
            start, end = (a1, a2) if (a2 - a1) % 360 <= 180 else (a2, a1)
            d.arc([a[0] - L, a[1] - L, a[0] + L, a[1] + L], start, end, fill="black", width=1)
        elif o.type in ("sliding_door", "garage_door"):
            for off in (-2, 2):
                d.line([(a[0] + nx * off, a[1] + ny * off), (bb[0] + nx * off, bb[1] + ny * off)], fill="black", width=1)
    for r in f.rooms:
        if g.area(r.polygon) < 2.0:
            continue
        bx0, by0, bx1, by1 = g.bbox(r.polygon)
        room_w = (bx1 - bx0) * s - 10
        lines, font = _fit(d, r.label.upper(), room_w, (big, small))
        dims = f"{_feet(bx1 - bx0)} x {_feet(by1 - by0)}"
        if d.textlength(dims, font=small) > room_w or g.area(r.polygon) < 5:
            dims = ""  # listing plans leave sizes off rooms too small to print them in
        block = lines + ([dims] if dims else [])
        cx, cy = P(_label_point(r.polygon))
        y = cy - (len(block) - 1) * 8.5
        for k, text in enumerate(block):
            d.text((cx, y + k * 17), text, fill="black", font=small if (dims and k == len(block) - 1) else font, anchor="mm")


def _fit(d: ImageDraw.ImageDraw, label: str, width: float, fonts) -> tuple[list[str], object]:
    """Fit a room name in the room: shrink the font, then wrap onto more lines."""
    for font in fonts:
        if d.textlength(label, font=font) <= width:
            return [label], font
    font, lines = fonts[-1], []
    for word in label.split():
        if lines and d.textlength(lines[-1] + " " + word, font=font) <= width:
            lines[-1] += " " + word
        else:
            lines.append(word)
    return lines, font


# ------------------------------------------------------------------------------------- scoring


def _iou(a: list[g.Pt], b: list[g.Pt], step: float = 0.1) -> float:
    inter = g.overlap_area(a, b, step)
    union = g.area(a) + g.area(b) - inter
    return inter / union if union > 0 else 0.0


def _shift(poly: list[g.Pt], dx: float, dy: float) -> list[g.Pt]:
    return [(x + dx, y + dy) for x, y in poly]


def score(truth: Building, got: Building) -> dict:
    """Room-by-room comparison. Floors are matched by level; outlines are aligned on the main floor."""
    by_level = {f.level: f for f in got.floors}
    ref_t = next((f for f in truth.floors if f.level == 0), truth.floors[0])
    ref_g = by_level.get(ref_t.level)
    dx = dy = 0.0
    if ref_g and ref_g.rooms:
        tx0, ty0, _, _ = g.bbox(p for r in ref_t.rooms for p in r.polygon)
        gx0, gy0, _, _ = g.bbox(p for r in ref_g.rooms for p in r.polygon)
        dx, dy = tx0 - gx0, ty0 - gy0

    rooms, match = [], {}
    for tf in truth.floors:
        gf = by_level.get(tf.level)
        cands = [(r, _shift(r.polygon, dx, dy)) for r in (gf.rooms if gf else [])]
        for tr in tf.rooms:
            best = max(((_iou(tr.polygon, poly), r) for r, poly in cands), default=(0.0, None), key=lambda x: x[0])
            iou, gr = best
            found = gr is not None and iou >= 0.5
            if found:
                match[tr.id] = gr.id
            rooms.append(
                {
                    "room": tr.id,
                    "type": tr.type,
                    "found": found,
                    "iou": round(iou, 3),
                    "matched": gr.id if found else None,
                    "type_ok": found and gr.type == tr.type,
                    "area_error": round((g.area(gr.polygon) - g.area(tr.polygon)) / g.area(tr.polygon), 3) if found else None,
                }
            )

    def links(b: Building) -> set[frozenset]:
        return {frozenset(o.rooms) for f in b.floors for o in f.openings if o.type != "window" and len(o.rooms) == 2}

    want = {pair for pair in links(truth) if all(r in match for r in pair)}
    have = links(got)
    found_links = sum(1 for pair in want if frozenset(match[r] for r in pair) in have)
    matched = [r for r in rooms if r["found"]]
    gf_count = sum(len(f.rooms) for f in got.floors)
    return {
        "floors": {"truth": len(truth.floors), "read": len(got.floors)},
        "rooms_found": f"{len(matched)}/{len(rooms)}",
        "room_recall": round(len(matched) / len(rooms), 3) if rooms else 0.0,
        "extra_rooms": gf_count - len(set(match.values())),
        "mean_iou": round(statistics.mean(r["iou"] for r in matched), 3) if matched else 0.0,
        "median_abs_area_error": round(statistics.median(abs(r["area_error"]) for r in matched), 3) if matched else None,
        "type_accuracy": round(sum(r["type_ok"] for r in matched) / len(matched), 3) if matched else 0.0,
        "connections_found": f"{found_links}/{len(want)}",
        "stairs": {"truth": len(truth.stairs), "read": len(got.stairs)},
        "rooms": rooms,
    }
