import pymupdf as fitz
from pathlib import Path
from src.config import AppConfig, scale_factor_cm_per_pt
from src.extractor.pdf_extractor import extract_layers
from shapely.geometry import Polygon


def _make_synthetic_pdf(path: Path, scale: str = "1:50"):
    """Create synthetic vector PDF with drawings that mimic OCG layers.
    We use fitz Shape drawing with known coords in pt.
    """
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)  # A4 pt
    shape = page.new_shape()
    # Draw wall ext rectangle 0..200 pt wide at y 700..720 (top-left origin)
    # We'll draw as rect: using draw_rect
    shape.draw_rect(fitz.Rect(50, 700, 250, 720))
    shape.finish(color=(0, 0, 0), fill_opacity=0, width=0.5)
    # Draw door rect overlapping wall
    shape.draw_rect(fitz.Rect(100, 700, 150, 720))
    shape.finish(color=(1, 0, 0), fill_opacity=0, width=0.5)
    shape.commit()
    # Now patch get_drawings to inject layer names (since OCG creation via API is limited)
    doc.save(str(path))
    doc.close()
    return path


def test_scale_factor():
    assert abs(scale_factor_cm_per_pt("1:50") - 0.03527777777777778 * 50) < 1e-9
    assert abs(scale_factor_cm_per_pt("50") - 0.03527777777777778 * 50) < 1e-9
    assert abs(scale_factor_cm_per_pt("1:100") - 0.03527777777777778 * 100) < 1e-9


def test_extract_layers_with_mock(monkeypatch, tmp_path):
    pdf = tmp_path / "mock.pdf"
    # create minimal pdf
    doc = fitz.open()
    doc.new_page(width=595, height=842)
    doc.save(str(pdf))
    doc.close()

    # monkeypatch page.get_drawings to return synthetic OCG-layered drawings
    orig_get_drawings = fitz.Page.get_drawings

    def mock_get_drawings(self):
        # Two rectangles: wall and door, in pt coords
        return [
            {
                "layer": "A-WALL-EXT-EXST",
                "seqno": 0,
                "items": [("re", fitz.Rect(0, 800, 200, 820))],
            },
            {
                "layer": "A-WALL-OPEN-DOOR",
                "seqno": 1,
                "items": [("re", fitz.Rect(50, 800, 100, 820))],
            },
            {
                "layer": "A-WALL-OPEN-WIND",
                "seqno": 2,
                # line-based rectangle (4 lines)
                "items": [
                    ("l", fitz.Point(120, 800), fitz.Point(170, 800)),
                    ("l", fitz.Point(170, 800), fitz.Point(170, 820)),
                    ("l", fitz.Point(170, 820), fitz.Point(120, 820)),
                    ("l", fitz.Point(120, 820), fitz.Point(120, 800)),
                ],
            },
        ]

    monkeypatch.setattr(fitz.Page, "get_drawings", mock_get_drawings)

    cfg = AppConfig(scale="1:50")
    out = extract_layers(pdf, cfg)
    # restore implicitly via monkeypatch
    assert "A-WALL-EXT-EXST" in out
    assert "A-WALL-OPEN-DOOR" in out
    assert "A-WALL-OPEN-WIND" in out
    # check scaling: rect (0,800)-(200,820) at page_h 842 → Cartesian y = (842-y)*cm_per_pt
    # area in cm = width_pt * height_pt * (cm_per_pt)^2
    cm = cfg.cm_per_pt
    expected_wall_area = 200 * 20 * cm * cm
    actual = out["A-WALL-EXT-EXST"][0].area
    assert abs(actual - expected_wall_area) < 1e-6

    # dash/underscore alias normalization for solver: ensure both variants map
    # extractor keeps original key; solver normalizes
    from src.geometry.opening_solver import solve
    from shapely.geometry import Polygon

    # Use extracted polys to solve should produce lintels with inherited tag
    cfg2 = AppConfig(
        wall_height=260,
        layers={
            "A-WALL-EXT-EXST": {"tag": "inw_ściany_zew", "group_prefix": "Wall_Ext_Exst"},
            "A-WALL-OPEN-DOOR": {"role": "opening"},
            "A-WALL-OPEN-WIND": {"role": "opening"},
        },
    )
    els = solve(out, cfg2)
    assert any("Lintel" in e.id for e in els)

    # test alias underscore
    out_alias = {"A_WALL_EXT_EXST": out["A-WALL-EXT-EXST"], "A_WALL_OPEN_DOOR": out["A-WALL-OPEN-DOOR"]}
    els2 = solve(out_alias, cfg2)
    assert len(els2) > 0


def test_extract_only_page1(tmp_path):
    pdf = tmp_path / "two_pages.pdf"
    doc = fitz.open()
    doc.new_page(width=595, height=842)
    doc.new_page(width=595, height=842)
    doc.save(str(pdf))
    doc.close()
    cfg = AppConfig(scale="1:50")
    # mock empty drawings so it doesn't matter
    import pymupdf as fz

    orig = fz.Page.get_drawings
    try:
        fz.Page.get_drawings = lambda self: []
        out = extract_layers(pdf, cfg)
        assert out == {}
    finally:
        fz.Page.get_drawings = orig


def test_bezier_flatten(tmp_path, monkeypatch):
    pdf = tmp_path / "bez.pdf"
    doc = fitz.open()
    doc.new_page(width=595, height=842)
    doc.save(str(pdf))
    doc.close()

    def mock_get_drawings(self):
        return [
            {
                "layer": "A-WALL-EXT-EXST",
                "items": [("c", fitz.Point(0, 800), fitz.Point(10, 810), fitz.Point(20, 810), fitz.Point(30, 800)),
                          ("l", fitz.Point(30, 800), fitz.Point(30, 820)),
                          ("l", fitz.Point(30, 820), fitz.Point(0, 820)),
                          ("l", fitz.Point(0, 820), fitz.Point(0, 800))],
            }
        ]

    monkeypatch.setattr(fitz.Page, "get_drawings", mock_get_drawings)
    cfg = AppConfig(scale="1:50")
    out = extract_layers(pdf, cfg)
    assert "A-WALL-EXT-EXST" in out
    assert out["A-WALL-EXT-EXST"][0].area > 0
