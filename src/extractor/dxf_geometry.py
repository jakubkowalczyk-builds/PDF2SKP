# encoding: utf-8
"""Ekstrakcja geometrii ścian/otworów/posadzki z DXF (warstwy A-*).

Zwraca strukturę identyczną z `pdf_extractor.extract_layers`:
dict[layer_name -> list[shapely.Polygon]] we współrzędnych **cm**.

Obsługiwane encje: zamknięte LWPOLYLINE / POLYLINE (2D), CIRCLE (jako poligon).
Jednostki: $INSUNITS → cm (fallback: cm).
"""
from __future__ import annotations

from pathlib import Path

import ezdxf
from shapely.geometry import Polygon
from shapely.validation import make_valid

from src.config import AppConfig
from src.extractor.dxf_extractor import _factor_to_cm

_GEOMETRY_PREFIXES = ("A-WALL", "A-FLOOR")


def _entity_points(entity, factor: float) -> list[tuple[float, float]] | None:
    kind = entity.dxftype()
    if kind == "LWPOLYLINE":
        pts = [(p[0] * factor, p[1] * factor) for p in entity.get_points("xy")]
        closed = bool(entity.closed)
    elif kind == "POLYLINE":
        if not entity.is_2d_polyline:
            return None
        pts = [(v.dxf.location.x * factor, v.dxf.location.y * factor) for v in entity.vertices]
        closed = bool(entity.is_closed)
    elif kind == "CIRCLE":
        import math

        c = entity.dxf.center
        r = entity.dxf.radius * factor
        n = 32
        pts = [
            (c.x * factor + r * math.cos(2 * math.pi * i / n), c.y * factor + r * math.sin(2 * math.pi * i / n))
            for i in range(n)
        ]
        closed = True
    else:
        return None
    if not closed or len(pts) < 3:
        return None
    return pts


def extract_layers_from_dxf(dxf_path: Path | str, config: AppConfig) -> dict[str, list[Polygon]]:
    """Zwróć {nazwa_warstwy: [Polygon, ...]} dla warstw geometrii (A-WALL-*, A-FLOOR-*)."""
    dxf_path = Path(dxf_path)
    if not dxf_path.exists():
        raise FileNotFoundError(f"DXF not found: {dxf_path}")

    doc = ezdxf.readfile(str(dxf_path))
    factor = _factor_to_cm(int(doc.header.get("$INSUNITS", 5) or 5))

    result: dict[str, list[Polygon]] = {}
    for entity in doc.modelspace():
        layer = str(entity.dxf.layer)
        if not layer.upper().startswith(_GEOMETRY_PREFIXES):
            continue
        pts = _entity_points(entity, factor)
        if not pts:
            continue
        poly = Polygon(pts)
        if not poly.is_valid:
            poly = make_valid(poly)
        if poly.is_empty or poly.area <= 0:
            continue
        geoms = getattr(poly, "geoms", [poly])
        buckets = result.setdefault(layer, [])
        for g in geoms:
            if isinstance(g, Polygon) and g.area > 0:
                buckets.append(g)
    return result
