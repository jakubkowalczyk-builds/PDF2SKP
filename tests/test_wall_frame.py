from shapely.geometry import Polygon

from src.config import AppConfig
from src.geometry.wall_frame import resolve_wall_frames


def test_outer_inner_frame():
    outer = Polygon([(0, 0), (100, 0), (100, 100), (0, 100)])
    inner = Polygon([(10, 10), (90, 10), (90, 90), (10, 90)])
    frames, warns = resolve_wall_frames([outer, inner])
    assert len(frames) == 1
    # frame area = outer - inner = 10000 - 6400 = 3600
    assert abs(frames[0].area - 3600) < 1e-6
    assert any("Auto frame" in w for w in warns)


def test_single_polygon_no_frame():
    p = Polygon([(0, 0), (50, 0), (50, 30), (0, 30)])
    frames, warns = resolve_wall_frames([p])
    assert frames == [p]
    assert warns == []


def test_solid_walls_separate_segments_no_frame():
    # Two separate wall rectangles far apart — no containment, should stay as 2 solids
    a = Polygon([(0, 0), (100, 0), (100, 25), (0, 25)])
    b = Polygon([(200, 0), (300, 0), (300, 25), (200, 25)])
    frames, warns = resolve_wall_frames([a, b])
    assert len(frames) == 2
    # no auto frame warning, maybe ambiguous check but far apart not overlapping => no warning
    assert not any("Auto frame" in w for w in warns)


def test_internal_wall_not_treated_as_hole_of_external_layer():
    # This simulates per-layer separation: external layer has outer+inner frame,
    # internal layer has separate wall inside the hole. The frame resolver per layer should NOT subtract internal wall.
    # So we test only external layer in isolation.
    outer = Polygon([(0, 0), (1000, 0), (1000, 800), (0, 800)])
    inner_offset = Polygon([(25, 25), (975, 25), (975, 775), (25, 775)])
    frames, warns = resolve_wall_frames([outer, inner_offset])
    assert len(frames) == 1
    assert abs(frames[0].area - (800000 - 712500)) < 1e-6  # 87500


def test_ambiguous_overlap_fallback():
    a = Polygon([(0, 0), (100, 0), (100, 100), (0, 100)])
    b = Polygon([(50, 50), (150, 50), (150, 150), (50, 150)])
    frames, warns = resolve_wall_frames([a, b])
    # Overlap but neither contains other -> fallback to original
    assert len(frames) == 2
    assert any("Ambiguous" in w for w in warns)


def test_opening_solver_with_frame_real_pdf(monkeypatch, tmp_path):
    """Integration test: double-line exterior walls detected as a frame."""
    import pymupdf as fitz
    from src.extractor.pdf_extractor import extract_layers
    from src.geometry.opening_solver import solve
    from src.config import AppConfig

    # Create minimal PDF with double-line external wall (outer+inner)
    pdf = tmp_path / "frame.pdf"
    doc = fitz.open()
    doc.new_page(width=595, height=842)
    doc.save(str(pdf))
    doc.close()

    def mock_get_drawings(self):
        return [
            {"layer": "A-WALL-EXT-EXST", "items": [("re", fitz.Rect(0, 800, 200, 820))]},  # outer-ish
            {"layer": "A-WALL-EXT-EXST", "items": [("re", fitz.Rect(10, 800, 190, 820))]},  # inner offset?actually inside outer? need contained
            # Let's make outer 0,0-100,100 and inner 10,10-90,90 in pt -> outer contains inner
            # Use rects that are nested: outer 0-100, inner 10-90 after flip? We'll use qu? simpler use re with nested
        ]

    # Actually craft nested rectangles: outer 0,0,100,100 ; inner 20,20,80,80 in pt space (contained)
    def mock_nested(self):
        return [
            {"layer": "A-WALL-EXT-EXST", "items": [("re", fitz.Rect(0, 700, 100, 800))]},
            {"layer": "A-WALL-EXT-EXST", "items": [("re", fitz.Rect(20, 720, 80, 780))]},
        ]

    import pymupdf as fz

    monkeypatch.setattr(fz.Page, "get_drawings", mock_nested)
    cfg = AppConfig(scale="1:50", wall_height=260, layers={
        "A-WALL-EXT-EXST": {"tag": "inw_ściany_zew", "group_prefix": "Wall_Ext_Exst"},
    })
    from pathlib import Path
    lp = extract_layers(pdf, cfg)
    assert "A-WALL-EXT-EXST" in lp and len(lp["A-WALL-EXT-EXST"]) == 2
    els = solve(lp, cfg)
    # After frame, wall area should be outer - inner, not outer alone
    from shapely.geometry import Polygon as Poly

    wall_els = [e for e in els if e.tag == "inw_ściany_zew" and e.z_base == 0]
    # outer area in cm: 100*100 * cm^2, inner 60*60 * cm^2, diff = (10000-3600)*cm^2
    cm = cfg.cm_per_pt
    expected = (100 * 100 - 60 * 60) * cm * cm
    actual = sum(Poly(e.outer_polygon).area for e in wall_els)
    # Because solve may split or keep frame as one polygon with hole? Our frame resolver returns frame as polygon with hole? Actually difference yields polygon with hole? Shapely returns polygon with interior ring? Our polygon_to_coords would treat hole as interior? In our resolver we return difference polygon which may have hole as interior, but builder polygon_to_coords handles holes via interiors? In opening_solver we later handle polygon with holes via interiors -> but we compute area via outer_polygon only? For donut, polygon area includes hole subtraction, but our test sums outer_polygon area (which includes hole area? No, shapely Polygon of outer_polygon without holes would be larger). For frame, our resolver returns polygon with interior ring, so outer_polygon area includes hole? Let's check: Polygon with hole has area = outer - hole, but outer_polygon coords area (without holes) is outer area. We sum outer_polygon area, which would be outer area, not frame. So this test as written would fail if frame has hole. We need to adjust expectation: if frame is donut with hole, actual wall_els will be one element with holes list non-empty, area of outer_polygon is outer area, but true wall area is outer - hole. Our check should use wall_els[0].holes to compute.
    if wall_els and wall_els[0].holes:
        outer_area = Poly(wall_els[0].outer_polygon).area
        hole_area = sum(Poly(h).area for h in wall_els[0].holes)
        actual_frame = outer_area - hole_area
        assert abs(actual_frame - expected) < 5.0  # allow rounding to 2 decimals
    else:
        # If frame was split into multiple polygons (should not), sum outer areas
        assert abs(actual - expected) < 5.0
