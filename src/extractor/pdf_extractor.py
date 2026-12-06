from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pymupdf as fitz  # PyMuPDF (new API, avoids deprecation warning)
from shapely.geometry import Polygon

from src.config import AppConfig, layer_key_normalized


def _flatten_bezier(p0: tuple[float, float], p1: tuple[float, float], p2: tuple[float, float], p3: tuple[float, float], segments: int = 8) -> list[tuple[float, float]]:
    """Flatten cubic Bezier to line segments."""
    pts: list[tuple[float, float]] = []
    for i in range(segments + 1):
        t = i / segments
        mt = 1 - t
        x = mt**3 * p0[0] + 3 * mt**2 * t * p1[0] + 3 * mt * t**2 * p2[0] + t**3 * p3[0]
        y = mt**3 * p0[1] + 3 * mt**2 * t * p1[1] + 3 * mt * t**2 * p2[1] + t**3 * p3[1]
        pts.append((x, y))
    return pts


def _resolve_layer_name(drawing: dict[str, Any], doc: fitz.Document) -> str | None:
    """Resolve OCG layer name from drawing dict. Handles PyMuPDF version differences."""
    # PyMuPDF 1.24+ : drawing.get("layer") may be present if OCG enabled
    layer = drawing.get("layer")
    if isinstance(layer, str) and layer.strip():
        return layer.strip()
    # Try OCG via 'oc' seqno
    oc = drawing.get("oc")
    if oc is not None:
        try:
            ocgs = doc.get_ocgs()  # type: ignore[attr-defined]
            # ocgs is dict {xref: {"name": ...}} or {oc_num: name}
            if isinstance(ocgs, dict):
                # oc may be int xref
                if oc in ocgs:
                    val = ocgs[oc]
                    if isinstance(val, dict) and "name" in val:
                        return str(val["name"])
                    return str(val)
                # try string key
                if str(oc) in ocgs:
                    val = ocgs[str(oc)]
                    if isinstance(val, dict) and "name" in val:
                        return str(val["name"])
                    return str(val)
        except Exception:
            pass
        # fallback: try get_ocg_info
        try:
            info = doc.get_ocg_info()  # type: ignore[attr-defined]
            # info is list of dicts with 'name' and 'number'
            for entry in info if isinstance(info, list) else []:
                if entry.get("number") == oc or entry.get("xref") == oc:
                    return str(entry.get("name", ""))
        except Exception:
            pass
    # Also check 'seqno' sometimes contains layer
    seqno = drawing.get("seqno")
    # no layer found
    return None


def _items_to_rings(items: list[tuple[Any, ...]], tolerance_pt: float) -> list[list[tuple[float, float]]]:
    """Convert drawing items to closed rings (list of point lists)."""
    rings: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] = []

    def flush_current() -> None:
        nonlocal current
        if len(current) >= 3:
            # close ring if near-closed
            dx = current[0][0] - current[-1][0]
            dy = current[0][1] - current[-1][1]
            dist = math.hypot(dx, dy)
            if dist <= tolerance_pt:
                # close by dropping duplicate endpoint if needed, keep closed via first==last check later
                if dist > 1e-9:
                    current.append(current[0])
                rings.append(list(current))
            else:
                # open polyline — still try to close if it looks like rect via re? For lines, we only keep closed
                # heuristic: if polyline has >=3 points and is self-closed via start~end within tolerance, keep
                # else discard open linestrings (they won't form walls)
                pass
        current = []

    for it in items:
        if not it:
            continue
        kind = it[0]
        if kind == "l":
            # ("l", p0, p1)
            _, p0, p1 = it
            # p0/p1 are fitz.Point
            x0, y0 = float(p0.x), float(p0.y)
            x1, y1 = float(p1.x), float(p1.y)
            if not current:
                current.append((x0, y0))
                current.append((x1, y1))
            else:
                # continue if connected within tolerance
                lx, ly = current[-1]
                if math.hypot(lx - x0, ly - y0) <= tolerance_pt:
                    current.append((x1, y1))
                else:
                    flush_current()
                    current.append((x0, y0))
                    current.append((x1, y1))
        elif kind == "re":
            # ("re", rect, *) — rect is fitz.Rect
            _, rect = it[:2]
            # rect is fitz.Rect with x0,y0,x1,y1
            x0, y0, x1, y1 = float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)
            # rect items are standalone closed rings
            flush_current()
            rings.append([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)])
        elif kind == "c":
            # ("c", p0, p1, p2, p3) cubic Bezier p0->p3 with controls p1,p2
            if len(it) >= 5:
                _, p0, p1, p2, p3 = it[:5]
                pts = _flatten_bezier((p0.x, p0.y), (p1.x, p1.y), (p2.x, p2.y), (p3.x, p3.y))
                if not current:
                    current.extend(pts)
                else:
                    # if connected, append flattened minus first duplicate
                    lx, ly = current[-1]
                    if math.hypot(lx - pts[0][0], ly - pts[0][1]) <= tolerance_pt:
                        current.extend(pts[1:])
                    else:
                        flush_current()
                        current.extend(pts)
            else:
                # unknown c format — skip
                continue
        elif kind == "qu":
            # quad
            _, quad = it[:2]
            # quad is fitz.Quad with 4 points
            try:
                pts_q = [(float(quad.ul.x), float(quad.ul.y)), (float(quad.ur.x), float(quad.ur.y)), (float(quad.lr.x), float(quad.lr.y)), (float(quad.ll.x), float(quad.ll.y)), (float(quad.ul.x), float(quad.ul.y))]
                flush_current()
                rings.append(pts_q)
            except Exception:
                continue
        else:
            # unknown kind — flush to avoid merging across gaps
            flush_current()
            continue
    flush_current()
    return rings


def extract_layers(
    pdf_path: Path | str,
    config: AppConfig,
) -> dict[str, list[Polygon]]:
    """Extract closed polygon geometry per CAD layer from page 1 of PDF.

    Returns dict layer_name (as found, canonical) → list[Polygon] in cm coords (Cartesian, y-flipped).
    All polygons are scaled via config.cm_per_pt and already flipped from PDF top-left to Cartesian bottom-left.
    """
    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")

    cm_per_pt = config.cm_per_pt
    tol = config.tolerance_pt

    doc = fitz.open(str(pdf_path))
    try:
        if doc.page_count == 0:
            return {}
        if doc.page_count > 1:
            # deterministic: only page 1, warn via print (no logger dependency)
            print(f"[warn] PDF has {doc.page_count} pages — processing only page 1 deterministically")
        page = doc[0]
        page_h = float(page.rect.height)
        page_w = float(page.rect.width)
        # page area in cm2 for border filter
        page_area_cm2 = page_w * page_h * cm_per_pt * cm_per_pt

        # collect drawings
        drawings = page.get_drawings()

        # bucket raw rings by resolved layer
        buckets: dict[str, list[list[tuple[float, float]]]] = {}
        # also track canonical name for each normalized key to preserve original spelling
        canonical_name: dict[str, str] = {}

        # page-border filter state (shared with solver via print warnings)
        border_ignored: list[str] = []

        for d in drawings:
            layer = _resolve_layer_name(d, doc)
            # normalize: if no layer, bucket as UNLAYERED (will be ignored downstream, but useful for debug)
            bucket_key = layer if layer else "UNLAYERED"
            # store canonical upper? keep original as provided
            norm = layer_key_normalized(bucket_key) if bucket_key else "UNLAYERED"
            if norm not in canonical_name and bucket_key != "UNLAYERED":
                canonical_name[norm] = bucket_key
            items = d.get("items", [])
            rings_pt = _items_to_rings(items, tolerance_pt=tol)
            if not rings_pt:
                continue
            # scale + flip y to Cartesian cm
            for ring_pt in rings_pt:
                ring_cm = [((x * cm_per_pt), ((page_h - y) * cm_per_pt)) for x, y in ring_pt]
                # --- page-border filter (Option C, filter 1) ---
                # Detect objects whose size ~ page/arkusz, regardless of layer.
                # Criteria: rect approx page rect within 15 pt AND area >0.80*page_area
                # Alsocovers huge zero-width border like Rect(14,32->1164,813) on wind layer.
                try:
                    xs = [p[0] for p in ring_cm]
                    ys = [p[1] for p in ring_cm]
                    xmin, xmax = min(xs), max(xs)
                    ymin, ymax = min(ys), max(ys)
                    w_cm = xmax - xmin
                    h_cm = ymax - ymin
                    area_cm2 = w_cm * h_cm  # bound area approx
                    # also compute polygon area for precise check later after Polygon creation
                    # Check proximity to page border in pt space before scaling: convert back
                    # Use ring_pt bounds vs page rect
                    xs_pt = [p[0] for p in ring_pt]
                    ys_pt = [p[1] for p in ring_pt]
                    xmin_pt, xmax_pt = min(xs_pt), max(xs_pt)
                    ymin_pt, ymax_pt = min(ys_pt), max(ys_pt)
                    # page rect is (0,0,page_w,page_h) in pt
                    border_tol_pt = 15.0
                    near_page = (
                        abs(xmin_pt - 0) < border_tol_pt
                        and abs(ymin_pt - 0) < border_tol_pt
                        and abs(xmax_pt - page_w) < border_tol_pt
                        and abs(ymax_pt - page_h) < border_tol_pt
                    )
                    # area heuristic: if bounding area >0.75*page and near_page, it's border
                    if near_page and area_cm2 > 0.75 * page_area_cm2:
                        border_ignored.append(f"Ignored page-border object Rect({xmin_pt:.1f},{ymin_pt:.1f}->{xmax_pt:.1f},{ymax_pt:.1f}) area {area_cm2:.1f} cm2 on layer {bucket_key} (near page rect, >75% page)")
                        continue
                    # Also if area >0.85*page even without near_page (huge), treat as border
                    if area_cm2 > 0.85 * page_area_cm2:
                        border_ignored.append(f"Ignored huge object area {area_cm2:.1f} cm2 >85% page on layer {bucket_key} (Rect {xmin_pt:.1f},{ymin_pt:.1f}->{xmax_pt:.1f},{ymax_pt:.1f})")
                        continue
                except Exception:
                    pass
                buckets.setdefault(bucket_key, []).append(ring_cm)
        if border_ignored:
            for msg in border_ignored:
                print(f"[warn] {msg}")
            # also store for CLI/GUI to pick up via global? Print is enough, solver also logs via _solve_warnings, but extractor warnings via print will appear in console/log widget

        # convert rings to Polygons, filter invalid
        out: dict[str, list[Polygon]] = {}
        for layer_name, rings_cm in buckets.items():
            polys: list[Polygon] = []
            for ring in rings_cm:
                # ensure at least 3 distinct points
                if len(ring) < 4:  # need closing point
                    continue
                # strip duplicate closing point for Shapely (it closes automatically)
                if ring[0] == ring[-1]:
                    ring = ring[:-1]
                if len(ring) < 3:
                    continue
                try:
                    poly = Polygon(ring)
                    if not poly.is_valid:
                        # try make_valid via buffer(0)
                        poly = poly.buffer(0)
                    if poly.is_empty or poly.area < 1e-9:
                        continue
                    # if multipolygon after buffer, explode later via geometry builder — keep as is for now
                    # shapely buffer may return Polygon or MultiPolygon; normalize to polygons
                    if poly.geom_type == "MultiPolygon":
                        for part in poly.geoms:
                            if part.area >= 1e-9:
                                polys.append(part)
                    elif poly.geom_type == "Polygon":
                        polys.append(poly)
                    # ignore other types
                except Exception:
                    continue
            if polys:
                # deduplicate via key? Keep deterministic order sorted by minx
                polys.sort(key=lambda p: (p.bounds[0], p.bounds[1]))
                out[layer_name] = polys
        return out
    finally:
        doc.close()
