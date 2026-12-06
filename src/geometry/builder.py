from __future__ import annotations

from shapely import make_valid
from shapely.geometry import Polygon, MultiPolygon, GeometryCollection
from shapely.ops import unary_union


def polylines_to_polygons(rings: list[list[tuple[float, float]]], tolerance_pt: float = 0.5) -> list[Polygon]:
    """Convert closed rings (already cm-scaled) to valid Polygons."""
    polys: list[Polygon] = []
    for ring in rings:
        if len(ring) < 3:
            continue
        # strip duplicate closing point if present
        if ring[0] == ring[-1]:
            ring = ring[:-1]
        if len(ring) < 3:
            continue
        try:
            poly = Polygon(ring)
            if not poly.is_valid:
                poly = make_valid(poly)
                # make_valid may return GeometryCollection/MultiPolygon
                if poly.geom_type == "GeometryCollection":
                    for g in poly.geoms:
                        if g.geom_type == "Polygon" and g.area > 1e-9:
                            polys.append(g)
                    continue
                if poly.geom_type == "MultiPolygon":
                    for g in poly.geoms:
                        if g.area > 1e-9:
                            polys.append(g)
                    continue
                if poly.geom_type != "Polygon":
                    continue
            if poly.area < 1e-9 or poly.is_empty:
                continue
            polys.append(poly)
        except Exception:
            continue
    polys.sort(key=lambda p: (p.bounds[0], p.bounds[1]))
    return polys


def snap_and_clean(polys: list[Polygon], epsilon_cm: float = 0.1) -> list[Polygon]:
    """Snap, clean, unary_union and filter slivers. Deterministic."""
    if not polys:
        return []
    # make_valid each
    valid: list[Polygon] = []
    for p in polys:
        if not p.is_valid:
            p = make_valid(p)  # type: ignore
            # handle collections
            if p.geom_type == "GeometryCollection":
                for g in p.geoms:
                    if g.geom_type == "Polygon" and g.area > 1e-9:
                        valid.append(g)
                continue
            if p.geom_type == "MultiPolygon":
                for g in p.geoms:
                    if g.area > 1e-9:
                        valid.append(g)
                continue
            if p.geom_type != "Polygon":
                continue
        valid.append(p)

    if not valid:
        return []

    merged = unary_union(valid)
    out: list[Polygon] = []
    if merged.is_empty:
        return []
    if merged.geom_type == "Polygon":
        polys_list = [merged]
    elif merged.geom_type == "MultiPolygon":
        polys_list = list(merged.geoms)
    elif merged.geom_type == "GeometryCollection":
        polys_list = [g for g in merged.geoms if g.geom_type == "Polygon"]
    else:
        polys_list = []

    for p in polys_list:
        if p.area < 1.0:  # sliver filter <1 cm²
            continue
        if not p.is_valid:
            p = make_valid(p)  # type: ignore
            if p.geom_type != "Polygon":
                continue
        out.append(p)

    out.sort(key=lambda p: (p.bounds[0], p.bounds[1]))
    return out


def polygon_to_coords(poly: Polygon, precision: int = 2) -> list[list[float]]:
    """Exterior ring to coords, stripped closing point, rounded deterministically."""
    coords = list(poly.exterior.coords)
    if len(coords) >= 2 and coords[0] == coords[-1]:
        coords = coords[:-1]
    # round for determinism
    return [[round(float(x), precision), round(float(y), precision)] for x, y in coords]


def _polygon_to_coords_with_holes(poly: Polygon, precision: int = 2) -> tuple[list[list[float]], list[list[list[float]]]]:
    outer = polygon_to_coords(poly, precision)
    holes: list[list[list[float]]] = []
    for interior in poly.interiors:
        ring = list(interior.coords)
        if len(ring) >= 2 and ring[0] == ring[-1]:
            ring = ring[:-1]
        holes.append([[round(float(x), precision), round(float(y), precision)] for x, y in ring])
    return outer, holes
