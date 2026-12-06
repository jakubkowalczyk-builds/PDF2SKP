import tempfile
from pathlib import Path

import ezdxf

from src.config import AppConfig
from src.extractor.dxf_extractor import extract_components


def _make_dxf(tmp: Path, insunits: int, inserts: list[dict]):
    doc = ezdxf.new(dxfversion="R2010")
    doc.header["$INSUNITS"] = insunits
    msp = doc.modelspace()
    for ins in inserts:
        blk_name = ins["block"]
        if blk_name not in doc.blocks:
            blk = doc.blocks.new(blk_name)
            for tag in ins.get("attdef_tags", []):
                blk.add_attdef(tag, (0, 0, 0), dxfattribs={"height": 2.5, "tag": tag})
        layer = ins["layer"]
        pos = ins["pos"]
        rot = ins.get("rotation", 0)
        ref = msp.add_blockref(blk_name, pos, dxfattribs={"layer": layer, "rotation": rot})
        vals = ins.get("attribs", {})
        ref.add_auto_attribs(values=vals)
    doc.saveas(str(tmp))
    return tmp


def test_dxf_units_and_attribs(tmp_path):
    dxf = tmp_path / "test_mm.dxf"
    # mm: 1000 mm -> 100 cm, gniazdo H=30, łącznik fallback 110, WYSOKOSC with comma
    _make_dxf(
        dxf,
        insunits=4,
        inserts=[
            {"block": "E_G_230V_1X", "layer": "E-GNIAZDA-EXST", "pos": (1000, 2000), "rotation": 90, "attdef_tags": ["H"], "attribs": {"H": "30"}},
            {"block": "E_L_1X", "layer": "E-LACZNIKI-EXST", "pos": (2000, 3000), "rotation": 0, "attdef_tags": ["HP"], "attribs": {}},
            {"block": "E_G_2X", "layer": "E-GNIAZDA", "pos": (500, 500), "rotation": 45, "attdef_tags": ["WYSOKOSC"], "attribs": {"WYSOKOSC": "45,5"}},
        ],
    )
    cfg = AppConfig()
    comps = extract_components(dxf, cfg)
    assert len(comps) == 3
    # sorted by id
    assert [c.id for c in comps] == sorted([c.id for c in comps])
    # tag wspolny
    assert all(c.tag == "inw_gniazdka_łączniki" for c in comps)
    c_gniazdo = next(c for c in comps if c.component_name == "E_G_230V_1X")
    assert c_gniazdo.position == [100.0, 200.0, 30.0]
    assert c_gniazdo.rotation_deg == 90.0
    assert c_gniazdo.wall_offset_cm == 0.05
    c_lacznik = next(c for c in comps if c.component_name == "E_L_1X")
    assert c_lacznik.position[2] == 110.0  # fallback
    c_wys = next(c for c in comps if c.component_name == "E_G_2X")
    assert c_wys.position[2] == 45.5
    # alias underscore warstwy
    dxf2 = tmp_path / "test_alias.dxf"
    _make_dxf(dxf2, insunits=5, inserts=[{"block": "BLK_A", "layer": "E_GNIAZDA_EXST", "pos": (10, 20), "attdef_tags": ["Z"], "attribs": {"Z": "25"}}])
    comps2 = extract_components(dxf2, cfg)
    assert len(comps2) == 1
    assert comps2[0].position == [10.0, 20.0, 25.0]


def test_dxf_insunits_conversion(tmp_path):
    cfg = AppConfig()
    for insunits, factor, raw, expected in [
        (1, 2.54, (10, 20), (25.4, 50.8)),  # inch
        (5, 1.0, (10, 20), (10.0, 20.0)),  # cm
        (6, 100.0, (1, 2), (100.0, 200.0)),  # m
        (4, 0.1, (100, 200), (10.0, 20.0)),  # mm
    ]:
        dxf = tmp_path / f"test_{insunits}.dxf"
        _make_dxf(dxf, insunits=insunits, inserts=[{"block": "BLK", "layer": "E-GNIAZDA-EXST", "pos": raw, "attdef_tags": ["H"], "attribs": {"H": "30"}}])
        comps = extract_components(dxf, cfg)
        assert comps[0].position[0] == expected[0]
        assert comps[0].position[1] == expected[1]


def test_dxf_rotation_normalization_and_filter(tmp_path):
    dxf = tmp_path / "test_rot.dxf"
    _make_dxf(
        dxf,
        insunits=5,
        inserts=[
            {"block": "A", "layer": "E-GNIAZDA-EXST", "pos": (0, 0), "rotation": 370, "attdef_tags": ["H"], "attribs": {"H": "30"}},
            {"block": "B", "layer": "E-LACZNIKI-EXST", "pos": (0, 0), "rotation": -10, "attdef_tags": ["H"], "attribs": {"H": "30"}},
            {"block": "*U1", "layer": "E-GNIAZDA-EXST", "pos": (0, 0), "attdef_tags": [], "attribs": {}},  # anonymous -> skip
            {"block": "C", "layer": "A-WALL-INT-EXST", "pos": (0, 0), "attdef_tags": [], "attribs": {}},  # wrong layer -> skip
        ],
    )
    cfg = AppConfig()
    comps = extract_components(dxf, cfg)
    assert len(comps) == 2
    assert next(c for c in comps if c.component_name == "A").rotation_deg == 10.0
    assert next(c for c in comps if c.component_name == "B").rotation_deg == 350.0


def test_dxf_attrib_variants_HP_Z(tmp_path):
    dxf = tmp_path / "test_hp.dxf"
    _make_dxf(
        dxf,
        insunits=5,
        inserts=[
            {"block": "G1", "layer": "E-GNIAZDA-EXST", "pos": (0, 0), "attdef_tags": ["HP"], "attribs": {"HP": "35"}},
            {"block": "G2", "layer": "E-LACZNIKI-EXST", "pos": (0, 0), "attdef_tags": ["Z"], "attribs": {"Z": "105"}},
        ],
    )
    cfg = AppConfig()
    comps = extract_components(dxf, cfg)
    assert next(c for c in comps if c.component_name == "G1").position[2] == 35.0
    assert next(c for c in comps if c.component_name == "G2").position[2] == 105.0
