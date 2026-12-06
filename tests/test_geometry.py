from shapely.geometry import Polygon

from src.config import AppConfig
from src.geometry.opening_solver import solve


def _poly(coords):
    return Polygon(coords)


def test_wall_subtraction_with_door_and_window_inherit():
    cfg = AppConfig(
        scale="1:50",
        wall_height=260.0,
        door_height=210.0,
        sill_height=90.0,
        lintel_z=220.0,
        slab_thickness=20.0,
        layers={
            "A-WALL-EXT-EXST": {"tag": "inw_ściany_zew", "group_prefix": "Wall_Ext_Exst", "z_base": 0},
            "A-WALL-INT-EXST": {"tag": "inw_ściany_wew", "group_prefix": "Wall_Int_Exst", "z_base": 0},
            "A-WALL-OPEN-DOOR": {"role": "opening"},
            "A-WALL-OPEN-WIND": {"role": "opening"},
            "A-FLOOR-EXST": {"tag": "inw_posadzka", "group_prefix": "Floor", "z_base": -20, "derive_ceiling": {"tag": "inw_strop", "group_prefix": "Ceiling"}},
        },
    )
    # Wall ext: 500x25 strip at origin, inner ext alternative 100x25 elsewhere
    wall_ext = _poly([(0, 0), (500, 0), (500, 25), (0, 25)])
    # door 90 wide at x=100 inside wall
    door = _poly([(100, 0), (190, 0), (190, 25), (100, 25)])
    # window 100 wide at x=300 inside wall
    window = _poly([(300, 0), (400, 0), (400, 25), (300, 25)])

    layer_polys = {
        "A-WALL-EXT-EXST": [wall_ext],
        "A-WALL-OPEN-DOOR": [door],
        "A-WALL-OPEN-WIND": [window],
    }
    els = solve(layer_polys, cfg)

    # Wall subtraction: should produce wall pieces with holes subtracted — area = 500*25 - door_area - win_area
    wall_els = [e for e in els if e.z_base == 0 and e.extrude_height == 260 and e.tag == "inw_ściany_zew"]
    # wall may be split into 3 parts (door+window cut) or single polygon with holes? Our solver uses difference → multipolygon split into 3 rectangles
    # Check count >=1 and total area ~ expected
    # We compare area via outer_polygon geometry (holes empty, so each piece is separate polygon)
    from shapely.geometry import Polygon as Poly

    total_wall_area = sum(Poly(e.outer_polygon).area for e in wall_els)
    expected = 500 * 25 - 90 * 25 - 100 * 25
    assert abs(total_wall_area - expected) < 1e-6, f"{total_wall_area} vs {expected}"

    # Door lintel inherits wall tag, z=210 h=50
    lintels = [e for e in els if "Lintel_Door" in e.id]
    assert len(lintels) == 1
    assert lintels[0].tag == "inw_ściany_zew"
    assert lintels[0].z_base == 210.0
    assert lintels[0].extrude_height == 50.0
    assert Poly(lintels[0].outer_polygon).area == pytest.approx(90 * 25) if 'pytest' in globals() else 90*25

    # Window sill+lintel
    sills = [e for e in els if "Sill_Wind" in e.id]
    lin_w = [e for e in els if "Lintel_Wind" in e.id]
    assert len(sills) == 1 and len(lin_w) == 1
    assert sills[0].tag == "inw_ściany_zew" and lin_w[0].tag == "inw_ściany_zew"
    assert sills[0].z_base == 0.0 and sills[0].extrude_height == 90.0
    assert lin_w[0].z_base == 220.0 and lin_w[0].extrude_height == 40.0


def test_floor_and_ceiling():
    cfg = AppConfig(wall_height=260, slab_thickness=20, layers={
        "A-FLOOR-EXST": {"tag": "inw_posadzka", "group_prefix": "Floor", "z_base": -20, "derive_ceiling": {"tag": "inw_strop", "group_prefix": "Ceiling"}},
        "A-WALL-EXT-EXST": {"tag": "inw_ściany_zew", "group_prefix": "Wall_Ext_Exst"},
    })
    floor = _poly([(0, 0), (400, 0), (400, 300), (0, 300)])
    els = solve({"A-FLOOR-EXST": [floor]}, cfg)
    floor_els = [e for e in els if e.tag == "inw_posadzka"]
    ceil_els = [e for e in els if e.tag == "inw_strop"]
    assert len(floor_els) == 1 and len(ceil_els) == 1
    assert floor_els[0].z_base == -20 and floor_els[0].extrude_height == 20
    assert ceil_els[0].z_base == 260 and ceil_els[0].extrude_height == 20
    assert floor_els[0].outer_polygon == ceil_els[0].outer_polygon


def test_inherit_on_multiple_wall_types():
    cfg = AppConfig(wall_height=260, door_height=210, layers={
        "A-WALL-INT-EXST": {"tag": "inw_ściany_wew", "group_prefix": "Wall_Int_Exst"},
        "A-WALL-EXT-EXST": {"tag": "inw_ściany_zew", "group_prefix": "Wall_Ext_Exst"},
        "A-WALL-OPEN-DOOR": {"role": "opening"},
    })
    wall_int = _poly([(0, 0), (100, 0), (100, 25), (0, 25)])
    wall_ext = _poly([(200, 0), (300, 0), (300, 25), (200, 25)])
    door_int = _poly([(10, 0), (40, 0), (40, 25), (10, 25)])
    door_ext = _poly([(210, 0), (240, 0), (240, 25), (210, 25)])
    els = solve({"A-WALL-INT-EXST": [wall_int], "A-WALL-EXT-EXST": [wall_ext], "A-WALL-OPEN-DOOR": [door_int, door_ext]}, cfg)
    lintels = [e for e in els if "Lintel_Door" in e.id]
    assert len(lintels) == 2
    tags = {e.tag for e in lintels}
    assert tags == {"inw_ściany_wew", "inw_ściany_zew"}


def test_default_config_walls_have_unique_ids():
    """Regresja: domyslny AppConfig (jak w frozen exe bez config.yaml) nie moze
    dac INT i EXT tego samego group_prefix "Wall" -> duplikat id -> ValidationError."""
    cfg = AppConfig(scale="1:50")
    wall_int = _poly([(0, 0), (100, 0), (100, 25), (0, 25)])
    wall_ext = _poly([(200, 0), (300, 0), (300, 25), (200, 25)])
    els = solve({"A-WALL-INT-EXST": [wall_int], "A-WALL-EXT-EXST": [wall_ext]}, cfg)
    ids = [e.id for e in els]
    assert len(ids) == len(set(ids)), f"duplicate ids: {ids}"
    # obie sciany obecne
    assert any("Wall_Int_Exst" in e.id for e in els)
    assert any("Wall_Ext_Exst" in e.id for e in els)


def test_heuristic_does_not_classify_openings_as_walls():
    """Regresja: gdy config jest czesciowy (tylko sciany, jak tmp_wall_mapping),
    A-WALL-OPEN-* i A-FLOOR-* musza trafic do open_door/open_wind/floor, nie do walls."""
    from src.extractor.layer_resolver import resolve_layers

    cfg = AppConfig(layers={
        "A-WALL-INT-EXST": {"tag": "inw_ściany_wew", "group_prefix": "Wall_Int_Exst"},
        "A-WALL-EXT-EXST": {"tag": "inw_ściany_zew", "group_prefix": "Wall_Ext_Exst"},
    })
    mapping, warns, needs = resolve_layers(
        ["A-WALL-EXT-EXST", "A-WALL-INT-EXST", "A-WALL-OPEN-DOOR", "A-WALL-OPEN-WIND", "A-FLOOR-EXST"],
        cfg,
    )
    assert "A-WALL-OPEN-DOOR" in mapping["open_door"]
    assert "A-WALL-OPEN-WIND" in mapping["open_wind"]
    assert "A-FLOOR-EXST" in mapping["floor"]
    assert "A-WALL-OPEN-DOOR" not in mapping["walls"]
    assert "A-WALL-OPEN-WIND" not in mapping["walls"]


# import pytest for approx
import pytest
