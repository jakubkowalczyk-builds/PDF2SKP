# encoding: utf-8
"""Ekstrakcja bloków gniazd/łączników z DXF via ezdxf.

- Jednostki rysunku: $INSUNITS -> przeliczenie na cm.
- Kwerenda: msp.query('INSERT') filtrowane po warstwach elektryki (E-GNIAZDA-EXST, E-LACZNIKI-EXST + aliasy bez EXST).
- Atrybuty wysokości: H, WYSOKOSC, Z, HP w block.attribs -> fallback z config default_height.
"""
from __future__ import annotations

from pathlib import Path

import ezdxf

from src.config import AppConfig, layer_key_normalized
from src.models.scene import ComponentInstance

# INSUNITS -> factor to cm (1 cm = factor * drawing-unit)
_INSUNITS_TO_CM = {
    0: 1.0,  # Unitless -> assume cm
    1: 2.54,  # inch
    2: 30.48,  # foot (12 inch)
    3: 160934.4,  # mile (63360 inch)
    4: 0.1,  # mm
    5: 1.0,  # cm
    6: 100.0,  # m
    7: 100000.0,  # km
    8: 0.00000254,  # microinch (1e-6 inch)
    9: 0.00254,  # mil (1e-3 inch)
    10: 91.44,  # yard (36 inch)
    11: 1e-8,  # angstrom (1e-10 m)
    12: 1e-7,  # nm (1e-9 m)
    13: 1e-4,  # micron (1e-6 m)
    14: 10.0,  # dm (1e-1 m)
    15: 1000.0,  # dam (10 m)
    16: 10000.0,  # hm (100 m)
    17: 1e11,  # Gm (1e9 m)
    18: 14959787070000.0,  # AU cm
    19: 946073047258080000.0,  # light year cm
    20: 3085677581491367000000.0,  # parsec cm
}

# fallback for unknown -> 1.0
_SIMPLE_CM = {1: 2.54, 4: 0.1, 5: 1.0, 6: 100.0}


def _factor_to_cm(insunits: int) -> float:
    if insunits in _INSUNITS_TO_CM:
        return _INSUNITS_TO_CM[insunits]
    # simple spec from ticket
    if insunits in _SIMPLE_CM:
        return _SIMPLE_CM[insunits]
    return 1.0


def _get_default_height(layer: str, config: AppConfig) -> float:
    """Fallback height per layer from config default_height."""
    key = layer_key_normalized(layer)
    for k, v in config.layers.items():
        if layer_key_normalized(k) == key and v.default_height is not None:
            return float(v.default_height)
    # ticket defaults if config missing
    # E-GNIAZDA -> 30, E-LACZNIKI -> 110
    if "GNIAZDA" in key:
        return 30.0
    if "LACZNIKI" in key:
        return 110.0
    return 30.0


def _get_tag(layer: str, config: AppConfig) -> str:
    key = layer_key_normalized(layer)
    for k, v in config.layers.items():
        if layer_key_normalized(k) == key and v.tag:
            return v.tag
    if "GNIAZDA" in key or "LACZNIKI" in key:
        return "inw_gniazdka_łączniki"
    return "inw_gniazdka_łączniki"


def _extract_height_from_attribs(insert) -> float | None:
    """Search attribs H, WYSOKOSC, Z, HP case-insensitive."""
    targets = {"H", "WYSOKOSC", "Z", "HP"}
    # ezdxf: attributes may be attached (insert.attribs) or non-attached following
    # the INSERT (insert.attribs_follow). Read both, de-duplicate by identity.
    attribs = []
    try:
        if hasattr(insert, "attribs"):
            attribs.extend(list(insert.attribs))  # type: ignore[attr-defined]
    except Exception:
        pass
    try:
        if hasattr(insert, "attribs_follow"):
            follow = list(insert.attribs_follow)  # type: ignore[attr-defined]
            if follow:
                existing_ids = {id(a) for a in attribs}
                attribs.extend(a for a in follow if id(a) not in existing_ids)
    except Exception:
        pass
    for attr in attribs:
        try:
            tag = str(attr.dxf.tag).strip().upper()  # type: ignore[attr-defined]
        except Exception:
            try:
                tag = str(getattr(attr, "tag", "")).strip().upper()
            except Exception:
                continue
        if tag in targets:
            # text value
            try:
                txt = str(attr.dxf.text).strip()  # type: ignore[attr-defined]
            except Exception:
                try:
                    txt = str(attr.dxf.value).strip()  # type: ignore[attr-defined]
                except Exception:
                    continue
            if not txt:
                continue
            # normalize comma decimal
            txt = txt.replace(",", ".")
            # extract numeric part (e.g. "110 cm" -> 110)
            # keep only digits, dot, minus
            import re

            m = re.search(r"-?\d+(?:\.\d+)?", txt)
            if not m:
                continue
            try:
                return float(m.group(0))
            except Exception:
                continue
    return None


def extract_components(dxf_path: Path | str, config: AppConfig) -> list[ComponentInstance]:
    """Extract ComponentInstance list from DXF file.

    - Reads $INSUNITS header for unit conversion to cm.
    - Queries INSERT on layers E-GNIAZDA(-EXST) and E-LACZNIKI(-EXST).
    - For each INSERT: block name, position x,y cm, rotation deg, Z from attribs or fallback.
    - Returns deterministic sorted list by id.
    """
    dxf_path = Path(dxf_path)
    if not dxf_path.exists():
        raise FileNotFoundError(f"DXF not found: {dxf_path}")

    try:
        doc = ezdxf.readfile(str(dxf_path))
    except Exception as e:
        raise ValueError(f"Failed to read DXF {dxf_path}: {e}") from e

    # header INSUNITS
    try:
        insunits = int(doc.header.get("$INSUNITS", 0))
    except Exception:
        insunits = 0
    factor = _factor_to_cm(insunits)

    # allowed layers normalized
    allowed_keys = {
        layer_key_normalized("E-GNIAZDA"),
        layer_key_normalized("E-GNIAZDA-EXST"),
        layer_key_normalized("E-LACZNIKI"),
        layer_key_normalized("E-LACZNIKI-EXST"),
    }
    # also include any electrical layers defined in config (to be future-proof)
    for k, v in config.layers.items():
        nk = layer_key_normalized(k)
        if "GNIAZDA" in nk or "LACZNIKI" in nk or "ELEKTR" in nk:
            allowed_keys.add(nk)

    msp = doc.modelspace()
    inserts = list(msp.query("INSERT"))

    components: list[ComponentInstance] = []
    counter = 0
    for ins in inserts:
        try:
            layer = str(ins.dxf.layer).strip()  # type: ignore[attr-defined]
        except Exception:
            continue
        if layer_key_normalized(layer) not in allowed_keys:
            continue

        # skip anonymous blocks *U* etc? Keep but they usually are not electrical -> skip if name starts with *
        try:
            block_name = str(ins.dxf.name).strip()  # type: ignore[attr-defined]
        except Exception:
            continue
        if not block_name or block_name.startswith("*"):
            continue

        # position
        try:
            insert_pt = ins.dxf.insert  # Vec3
            x_raw = float(insert_pt.x)  # type: ignore[attr-defined]
            y_raw = float(insert_pt.y)  # type: ignore[attr-defined]
        except Exception:
            try:
                x_raw = float(ins.dxf.insert[0])  # type: ignore[attr-defined]
                y_raw = float(ins.dxf.insert[1])  # type: ignore[attr-defined]
            except Exception:
                continue
        x_cm = x_raw * factor
        y_cm = y_raw * factor

        # rotation
        try:
            rot = float(ins.dxf.rotation)  # type: ignore[attr-defined]
        except Exception:
            rot = 0.0
        # normalize 0-360
        rot = rot % 360.0

        # Z height
        z_attrib = _extract_height_from_attribs(ins)
        if z_attrib is not None:
            # attrib value assumed in cm already (ticket: float [cm])
            # But if DXF overall units are not cm, attrib text is likely still cm (user typed). Do not scale.
            z_cm = float(z_attrib)
        else:
            z_cm = _get_default_height(layer, config)

        tag = _get_tag(layer, config)
        # id deterministic: E_GNIAZDA-EXST_<block>_<idx>
        counter += 1
        comp_id = f"{block_name}_{counter:03d}"
        # alternative: include layer prefix to avoid collisions but spec says sort by id, id unique
        # we use block_name + counter, which is deterministic after sorting by insertion order (msp order is file order)
        comp = ComponentInstance(
            id=comp_id,
            tag=tag,
            component_name=block_name,
            position=[round(float(x_cm), 2), round(float(y_cm), 2), round(float(z_cm), 2)],
            rotation_deg=round(float(rot), 2),
            wall_offset_cm=0.05,
        )
        components.append(comp)

    # deterministic sort by id
    components.sort(key=lambda c: c.id)
    return components


# convenience alias for CLI/pipeline
def extract_dxf_components(dxf_path: Path | str, config: AppConfig) -> list[ComponentInstance]:
    return extract_components(dxf_path, config)
