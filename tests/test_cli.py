from pathlib import Path
import json
import pymupdf as fitz
from typer.testing import CliRunner
from src.cli import app

runner = CliRunner()


def test_cli_process_e2e(tmp_path, monkeypatch):
    pdf = tmp_path / "plan.pdf"
    doc = fitz.open()
    doc.new_page(width=595, height=842)
    doc.save(str(pdf))
    doc.close()

    def mock_get_drawings(self):
        return [
            {"layer": "A-WALL-EXT-EXST", "items": [("re", fitz.Rect(0, 800, 200, 820))]},
            {"layer": "A-WALL-OPEN-DOOR", "items": [("re", fitz.Rect(50, 800, 100, 820))]},
            {"layer": "A-FLOOR-EXST", "items": [("re", fitz.Rect(0, 700, 200, 800))]},
        ]

    monkeypatch.setattr(fitz.Page, "get_drawings", mock_get_drawings)

    out = tmp_path / "scene.json"
    result = runner.invoke(app, ["process", str(pdf), "--output", str(out), "--scale", "1:50", "--wall-height", "260"])
    assert result.exit_code == 0, result.output
    assert out.exists()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["meta"]["unit"] == "cm"
    assert data["meta"]["scale"] == "1:50"
    assert len(data["elements"]) > 0
    # Polish tags present (underscore legacy: inw_ściany_wew/zew, inw_strop/podiłoga)
    assert any("inw_ściany" in e["tag"] for e in data["elements"])
    assert any("inw_strop" in e["tag"] for e in data["elements"])
    # deterministic sort
    ids = [e["id"] for e in data["elements"]]
    assert ids == sorted(ids)
