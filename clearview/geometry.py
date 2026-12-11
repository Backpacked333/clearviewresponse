"""Small 2D geometry helpers for plan polygons (meters). No external dependencies."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

Pt = tuple[float, float]
Rect = tuple[float, float, float, float]  # x0, y0, x1, y1

EPS = 1e-9


def signed_area(poly: Sequence[Pt]) -> float:
    s = 0.0
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        s += x0 * y1 - x1 * y0
    return s / 2.0


def area(poly: Sequence[Pt]) -> float:
    return abs(signed_area(poly))


def centroid(poly: Sequence[Pt]) -> Pt:
    a = signed_area(poly)
    if abs(a) < EPS:
        xs = [p[0] for p in poly]
        ys = [p[1] for p in poly]
        return (sum(xs) / len(xs), sum(ys) / len(ys))
    cx = cy = 0.0
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        cross = x0 * y1 - x1 * y0
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross
    return (cx / (6 * a), cy / (6 * a))


def bbox(points: Iterable[Pt]) -> Rect:
    pts = list(points)
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def point_in_polygon(pt: Pt, poly: Sequence[Pt]) -> bool:
    x, y = pt
    inside = False
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        if (y0 > y) != (y1 > y):
            xi = x0 + (y - y0) * (x1 - x0) / (y1 - y0)
            if x < xi:
                inside = not inside
    return inside


def edges(poly: Sequence[Pt]) -> list[tuple[Pt, Pt]]:
    return [(poly[i], poly[(i + 1) % len(poly)]) for i in range(len(poly))]


def dist(a: Pt, b: Pt) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def point_segment_distance(p: Pt, a: Pt, b: Pt) -> float:
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    L2 = dx * dx + dy * dy
    if L2 < EPS:
        return dist(p, a)
    t = max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    return dist(p, (ax + t * dx, ay + t * dy))


def lerp(a: Pt, b: Pt, t: float) -> Pt:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def overlap_interval(a: Pt, b: Pt, c: Pt, d: Pt, tol: float = 0.05) -> tuple[float, float] | None:
    """If segment cd lies on segment ab's line, return the overlap as distances along ab."""
    L = dist(a, b)
    if L < EPS:
        return None
    ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    for p in (c, d):
        # perpendicular distance from p to the line through a, b
        if abs((p[0] - a[0]) * uy - (p[1] - a[1]) * ux) > tol:
            return None
    t1 = (c[0] - a[0]) * ux + (c[1] - a[1]) * uy
    t2 = (d[0] - a[0]) * ux + (d[1] - a[1]) * uy
    lo, hi = max(0.0, min(t1, t2)), min(L, max(t1, t2))
    if hi - lo <= tol:
        return None
    return (lo, hi)


def shared_segments(pa: Sequence[Pt], pb: Sequence[Pt], tol: float = 0.05) -> list[tuple[Pt, Pt]]:
    """Wall segments shared by two polygons (where they touch along an edge)."""
    out: list[tuple[Pt, Pt]] = []
    for a, b in edges(pa):
        L = dist(a, b)
        for c, d in edges(pb):
            iv = overlap_interval(a, b, c, d, tol)
            if iv:
                out.append((lerp(a, b, iv[0] / L), lerp(a, b, iv[1] / L)))
    return out


def subtract_intervals(length: float, intervals: Iterable[tuple[float, float]], tol: float = 0.05) -> list[tuple[float, float]]:
    """[0, length] minus the union of intervals."""
    ivs = sorted(intervals)
    out: list[tuple[float, float]] = []
    cur = 0.0
    for lo, hi in ivs:
        if lo > cur + tol:
            out.append((cur, lo))
        cur = max(cur, hi)
    if length > cur + tol:
        out.append((cur, length))
    return out


def outward_normal(a: Pt, b: Pt, ccw: bool) -> Pt:
    L = dist(a, b)
    dx, dy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    return (dy, -dx) if ccw else (-dy, dx)


def unshared_segments(poly: Sequence[Pt], others: Iterable[Sequence[Pt]], tol: float = 0.05) -> list[tuple[Pt, Pt, Pt]]:
    """Parts of poly's edges not shared with any other polygon, as (a, b, outward_normal)."""
    others = list(others)
    ccw = signed_area(poly) > 0
    out: list[tuple[Pt, Pt, Pt]] = []
    for a, b in edges(poly):
        L = dist(a, b)
        if L < tol:
            continue
        ivs = []
        for o in others:
            for c, d in edges(o):
                iv = overlap_interval(a, b, c, d, tol)
                if iv:
                    ivs.append(iv)
        n = outward_normal(a, b, ccw)
        for lo, hi in subtract_intervals(L, ivs, tol):
            out.append((lerp(a, b, lo / L), lerp(a, b, hi / L), n))
    return out


def rect_poly(x0: float, y0: float, x1: float, y1: float) -> list[Pt]:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def rect_union_outline(rects: Sequence[Rect]) -> list[Pt]:
    """Outline (CCW) of the union of axis-aligned rectangles that form one connected region."""
    rects = [(min(r[0], r[2]), min(r[1], r[3]), max(r[0], r[2]), max(r[1], r[3])) for r in rects]
    if len(rects) == 1:
        return rect_poly(*rects[0])
    xs = sorted({round(v, 6) for r in rects for v in (r[0], r[2])})
    ys = sorted({round(v, 6) for r in rects for v in (r[1], r[3])})
    nx, ny = len(xs) - 1, len(ys) - 1

    def covered(i: int, j: int) -> bool:
        if i < 0 or j < 0 or i >= nx or j >= ny:
            return False
        cx, cy = (xs[i] + xs[i + 1]) / 2, (ys[j] + ys[j + 1]) / 2
        return any(r[0] < cx < r[2] and r[1] < cy < r[3] for r in rects)

    cov = [[covered(i, j) for j in range(ny)] for i in range(nx)]

    def c(i: int, j: int) -> bool:
        return 0 <= i < nx and 0 <= j < ny and cov[i][j]

    nxt: dict[Pt, Pt] = {}
    for i in range(nx):
        for j in range(ny):
            if not cov[i][j]:
                continue
            x0, x1, y0, y1 = xs[i], xs[i + 1], ys[j], ys[j + 1]
            if not c(i, j - 1):
                nxt[(x0, y0)] = (x1, y0)
            if not c(i + 1, j):
                nxt[(x1, y0)] = (x1, y1)
            if not c(i, j + 1):
                nxt[(x1, y1)] = (x0, y1)
            if not c(i - 1, j):
                nxt[(x0, y1)] = (x0, y0)
    if not nxt:
        return []
    start = min(nxt)  # deterministic start: lowest x, then lowest y
    loop = [start]
    p = nxt[start]
    guard = 0
    while p != start and guard < 10000:
        loop.append(p)
        p = nxt[p]
        guard += 1
    return simplify_collinear(loop)


def simplify_collinear(poly: Sequence[Pt], tol: float = 1e-6) -> list[Pt]:
    pts = list(poly)
    changed = True
    while changed and len(pts) > 3:
        changed = False
        for i in range(len(pts)):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % len(pts)]
            cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
            if abs(cross) < tol:
                pts.pop(i)
                changed = True
                break
    return pts


def grid_samples(poly: Sequence[Pt], step: float = 0.25) -> list[Pt]:
    """Cell-centre sample points inside a polygon, for cheap area-overlap estimates."""
    x0, y0, x1, y1 = bbox(poly)
    out = []
    y = y0 + step / 2
    while y < y1:
        x = x0 + step / 2
        while x < x1:
            if point_in_polygon((x, y), poly):
                out.append((x, y))
            x += step
        y += step
    return out


def overlap_area(pa: Sequence[Pt], pb: Sequence[Pt], step: float = 0.2) -> float:
    pts = grid_samples(pa, step)
    return sum(1 for p in pts if point_in_polygon(p, pb)) * step * step


def round_pt(p: Pt, q: float = 0.01) -> Pt:
    return (round(round(p[0] / q) * q, 4), round(round(p[1] / q) * q, 4))
