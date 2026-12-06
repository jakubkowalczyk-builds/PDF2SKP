import pymupdf as fitz
from src.config import AppConfig
from src.extractor.pdf_extractor import extract_layers


def test_border_filter_ignores_page_rect_on_any_layer(tmp_path, monkeypatch):
    pdf = tmp_path / "border.pdf"
    doc = fitz.open()
    # Page 1191x842 as in bug file
    doc.new_page(width=1191, height=842)
    doc.save(str(pdf))
    doc.close()

    # Mock: one wall outer small + one huge page-border on wind layer (should be ignored)
    def mock_get_drawings(self):
        return [
            {"layer": "A-WALL-EXT-EXST", "items": [("re", fitz.Rect(100, 100, 500, 300))]},  # wall ~400x200
            {"layer": "A-WALL-OPEN-WIND", "items": [("re", fitz.Rect(14, 32, 1164, 813))]},  # huge border ~1150x781 >0.85 page
            {"layer": "A-WALL-OPEN-WIND", "items": [("re", fitz.Rect(150, 120, 180, 180))]},  # small window
        ]

    import pymupdf as fz

    monkeypatch.setattr(fz.Page, "get_drawings", mock_get_drawings)
    cfg = AppConfig(scale="1:10")  # page area scaling doesn't matter for filter (pt-based)
    lp = extract_layers(pdf, cfg)
    # Huge border should be filtered, wind should have only 1 small poly
    assert "A-WALL-OPEN-WIND" in lp
    assert len(lp["A-WALL-OPEN-WIND"]) == 1
    # Wall still 1
    assert len(lp["A-WALL-EXT-EXST"]) == 1
    # UNLAYERED should be empty as huge was on wind layer but filtered, not moved to UNLAYERED
    # If filtered, UNLAYERED not created
    assert len(lp.get("UNLAYERED", [])) == 0


def test_border_filter_keeps_normal_large_wall(tmp_path, monkeypatch):
    pdf = tmp_path / "normal.pdf"
    doc = fitz.open()
    doc.new_page(width=1191, height=842)
    doc.save(str(pdf))
    doc.close()

    # Wall outer is large but not page-sized (e.g. 205,108->922,760 as bug outer, ~717x652, area ~467k pt2 vs page 1M pt2 ~46% page -> should be kept)
    def mock_get_drawings(self):
        return [
            {"layer": "A-WALL-EXT-EXST", "items": [("re", fitz.Rect(205, 108, 922, 760))]},
        ]

    import pymupdf as fz

    monkeypatch.setattr(fz.Page, "get_drawings", mock_get_drawings)
    cfg = AppConfig(scale="1:10")
    lp = extract_layers(pdf, cfg)
    assert "A-WALL-EXT-EXST" in lp and len(lp["A-WALL-EXT-EXST"]) == 1
