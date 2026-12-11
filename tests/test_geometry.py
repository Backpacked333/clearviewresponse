from clearview import geometry as g


def test_area_and_centroid():
    sq = g.rect_poly(0, 0, 4, 3)
    assert g.area(sq) == 12
    assert g.centroid(sq) == (2, 1.5)


def test_rect_union_outline_l_shape():
    poly = g.rect_union_outline([(0, 0, 4, 2), (0, 2, 2, 4)])
    assert len(poly) == 6
    assert abs(g.area(poly) - 12) < 1e-9
    assert g.signed_area(poly) > 0  # counter-clockwise


def test_rect_union_outline_c_shape_around_stairwell():
    # The upstairs hall of the demo house wraps three sides of the stairwell.
    poly = g.rect_union_outline([(4.2, 1.4, 6.6, 2.6), (4.2, 2.6, 5.6, 6.2), (4.2, 6.2, 6.6, 7.0)])
    assert len(poly) == 8
    assert abs(g.area(poly) - (2.4 * 1.2 + 1.4 * 3.6 + 2.4 * 0.8)) < 1e-6
    assert not g.point_in_polygon((6.1, 4.0), poly)  # the stairwell itself is not hall


def test_shared_segments_partial_overlap():
    a = g.rect_poly(0, 0, 4, 4)
    b = g.rect_poly(4, 1, 6, 3)
    segs = g.shared_segments(a, b)
    assert len(segs) == 1
    (p, q) = segs[0]
    assert {round(p[1], 6), round(q[1], 6)} == {1, 3}


def test_unshared_segments_are_the_exterior():
    a = g.rect_poly(0, 0, 4, 4)
    b = g.rect_poly(4, 0, 8, 4)
    ext = g.unshared_segments(a, [b])
    total = sum(g.dist(p, q) for p, q, _ in ext)
    assert abs(total - 12) < 1e-9  # three outside walls of a; the shared wall is excluded
    for p, q, n in ext:
        mid = g.lerp(p, q, 0.5)
        assert not g.point_in_polygon((mid[0] + n[0] * 0.1, mid[1] + n[1] * 0.1), a)  # normal points out
