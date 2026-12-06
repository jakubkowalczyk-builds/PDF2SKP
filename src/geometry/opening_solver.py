from __future__ import annotations

from shapely.geometry import Polygon
from shapely.ops import unary_union
from shapely import get_parts, make_valid

from src.config import AppConfig, layer_key_normalized
from src.extractor.layer_resolver import resolve_layers, tag_for_category
from src.geometry.builder import polygon_to_coords, snap_and_clean
from src.geometry.wall_frame import resolve_wall_frames
from src.models.scene import Element


def _norm_key(name: str) -> str:
    return layer_key_normalized(name)


WALL_INT_KEYS = {"A_WALL_INT_EXST"}
WALL_EXT_KEYS = {"A_WALL_EXT_EXST"}

# Stała tolerancja XY dla wykrywania nadproży — drzwi/okno nie musi ściśle
# nachodzić na ścianę (gap < DOOR_GAP_TOL_CM wciąż daje nadproże, np. Drawing3-Layout1)
DOOR_GAP_TOL_CM = 1.0


def _find_polys_by_keys(layer_polys: dict[str, list[Polygon]], keys: set[str]) -> list[Polygon]:
    """Collect polygons whose layer normalized key is in keys (dash/underscore agnostic)."""
    out: list[Polygon] = []
    for lname, polys in layer_polys.items():
        if _norm_key(lname) in {_norm_key(k) for k in keys}:
            out.extend(polys)
    return out


def _resolve_wall_tag(layer_name: str, config: AppConfig) -> str | None:
    return config.tag_for_layer(layer_name)


def _collect_wall_infos(layer_polys: dict[str, list[Polygon]], config: AppConfig) -> list[dict]:
    """Return list of {layer_name, tag, group_prefix, polys} for wall layers."""
    infos: list[dict] = []
    for lname, polys in layer_polys.items():
        nk = _norm_key(lname)
        if nk in {_norm_key("A-WALL-INT-EXST"), _norm_key("A-WALL-EXT-EXST")}:
            tag = config.tag_for_layer(lname)
            # fallback to normalized lookup via config layers dict
            if tag is None:
                # try alias lookup
                for k, v in config.layers.items():
                    if _norm_key(k) == nk:
                        tag = v.tag
                        break
            # group prefix
            gp = None
            for k, v in config.layers.items():
                if _norm_key(k) == nk:
                    gp = v.group_prefix
                    break
            if tag is None:
                tag = lname  # fallback to layer name itself
            if gp is None:
                gp = lname.replace("-", "_")
            cat = "wall_int" if "INT" in nk else "wall_ext" if "EXT" in nk else "walls"
            infos.append({"layer_name": lname, "norm": nk, "tag": tag, "group_prefix": gp, "polys": list(polys), "cat": cat})
    return infos


_solve_warnings: list[str] = []  # global for CLI to emit
_solve_available_layers: list[str] = []
_solve_needs_mapping: bool = False


def _get_wall_frames_for_layer(polys: list[Polygon], config: AppConfig) -> tuple[list[Polygon], list[str]]:
    """Wrapper that resolves frames and collects warnings."""
    frames, warns = resolve_wall_frames(polys, snap_epsilon_cm=config.snap_epsilon_cm)
    return frames, warns


def solve(layer_polys: dict[str, list[Polygon]], config: AppConfig) -> list[Element]:
    r"""Deterministic boolean solver (Option C — auto frame + heurystyka wew/zew + filtr huge).

    - Heurystyka warstw: exact alias > regex (walls → inw_ściany_wew / inw_ściany_zew)
    - Wall frame detection: outer - holes
    - Then Wall subtraction: wall \ openings
    - Door lintel / Window sill+lintel inherit tag (inw_ściany_wew/zew)
    - Floor + ceiling (inw_posadzka / inw_strop)
    Returns list[Element] sorted by id.
    """
    elements: list[Element] = []
    global _solve_warnings, _solve_available_layers, _solve_needs_mapping
    _solve_warnings = []
    _solve_available_layers = list(layer_polys.keys())
    _solve_needs_mapping = False

    # --- Heurystyka warstw (nowa wersja: jedna 'walls' vs prywatna wew/zew) ---
    mapping = {}
    try:
        from src.extractor.layer_resolver import resolve_layers as _rl

        mapping, h_warns, needs = _rl(list(layer_polys.keys()), config)
        if h_warns:
            _solve_warnings.extend(h_warns)
        _solve_needs_mapping = needs
        if needs:
            _solve_warnings.append(f"Fallback: nie znaleziono warstwy ścian wśród {list(layer_polys.keys())} — wtyczka zapyta UI.inputbox (inw_ściany_wew / inw_ściany_zew)")
    except Exception as e:
        mapping = {}
        _solve_warnings.append(f"Heurystyka błąd: {e}")
        needs = False

    # Zbuduj wall_infos: dla nowej wersji single 'walls' zachowaj per-warstwa osobno (żeby wew. nie zniknęły w ramce)
    wall_infos: list[dict] = []
    if mapping and (mapping.get("walls") or mapping.get("wall_int") or mapping.get("wall_ext")):
        # Rozbij per warstwa, nie per kategoria-łącznie — dla SCIANY_MUROWE z outer+inner+internal w jednej warstwie wall_frame rozdzieli
        for cat in ["walls", "wall_int", "wall_ext"]:
            layers = mapping.get(cat, [])
            for lname in layers:
                polys = layer_polys.get(lname, [])
                if not polys:
                    continue
                tag = tag_for_category(cat, config) or "inw_ściany_wew"
                gp = None
                for k, v in config.layers.items():
                    if _norm_key(k) == _norm_key(lname) and v.group_prefix:
                        gp = v.group_prefix
                        break
                if not gp:
                    # Dla walls single użyj Wall, dla int/ext zachowaj stare prefiksy
                    if cat == "walls":
                        # Rozróżnij zew/wew po nazwie warstwy nawet w single, dla bug PDF
                        if "INT" in lname.upper():
                            gp = "Wall_Int_Exst"
                        elif "EXT" in lname.upper():
                            gp = "Wall_Ext_Exst"
                        else:
                            gp = "Wall"
                    else:
                        gp = "Wall_Int_Exst" if cat == "wall_int" else "Wall_Ext_Exst"
                wall_infos.append({"layer_name": lname, "norm": _norm_key(lname), "tag": tag, "group_prefix": gp, "polys": list(polys), "cat": cat})
        if not wall_infos:
            # Fallback jeśli mapping puste ale walls single ma wiele warstw w jednej kategorii z wieloma polys (SCIANY z 3 polys)
            # Zostaw per-warstwa już zrobione
            pass
    else:
        wall_infos = _collect_wall_infos(layer_polys, config)

    # Pre-resolve wall frames per info — rozbij na osobne wpisy per frame, żeby wew. nie znikały w ramce single
    new_wall_infos: list[dict] = []
    for info in wall_infos:
        frames, warns = _get_wall_frames_for_layer(info["polys"], config)
        if warns:
            _solve_warnings.extend([f"[{info['layer_name']}] {w}" for w in warns])
        if not frames:
            continue
        # Jeśli frame zwrócił wiele poligonów (np. SCIANY z outer+inner+internal → frame + internal), rozbij na osobne wall_infos
        for idx_f, fr in enumerate(frames):
            # Zachowaj tag i group_prefix, ale dla wielu frame w tej samej warstwie dodaj suffix do group_prefix/id
            gp = info["group_prefix"]
            cat = info.get("cat", "walls")
            # Dla single walls z wieloma frame w jednej warstwie, drugi frame to wew. — daj mu Wall_Int
            if len(frames) > 1 and idx_f == 1 and cat == "walls" and "INT" not in info["layer_name"].upper() and "EXT" not in info["layer_name"].upper():
                gp = "Wall_Int"
            new_wall_infos.append({"layer_name": info["layer_name"], "norm": info["norm"], "tag": info["tag"], "group_prefix": gp, "polys": [fr], "cat": cat})
    wall_infos = new_wall_infos

    # Defensywnie: zapewnij unikalny group_prefix per warstwa (norm).
    # Zapobiega duplikatom id (np. domyslny group_prefix "Wall" dla INT i EXT)
    # -> Pydantic ValidationError "duplicate element ids".
    seen_prefix: dict[str, str] = {}
    for info in wall_infos:
        gp = info["group_prefix"]
        norm = info["norm"]
        if gp in seen_prefix and seen_prefix[gp] != norm:
            slug = norm
            # Ladniejszy fallback: A_WALL_INT_EXST -> Wall_Int_Exst
            if norm.endswith("_INT_EXST"):
                slug = "Wall_Int_Exst"
            elif norm.endswith("_EXT_EXST"):
                slug = "Wall_Ext_Exst"
            info["group_prefix"] = slug
            _solve_warnings.append(
                f"Defensive: group_prefix '{gp}' kolidowal dla warstw '{seen_prefix[gp]}' i '{norm}' -> '{slug}'"
            )
        else:
            seen_prefix[gp] = norm

    # collect openings/floor via mapping (heurystyka) lub fallback exact
    door_polys_all: list[Polygon] = []
    window_polys_all: list[Polygon] = []
    floor_polys_all: list[Polygon] = []
    if mapping and (mapping.get("open_door") or mapping.get("open_wind") or mapping.get("floor")):
        for lname in mapping.get("open_door", []):
            door_polys_all.extend(layer_polys.get(lname, []))
        for lname in mapping.get("open_wind", []):
            window_polys_all.extend(layer_polys.get(lname, []))
        for lname in mapping.get("floor", []):
            floor_polys_all.extend(layer_polys.get(lname, []))
        # Jeśli heurystyka nie znalazła, fallback na exact
        if not door_polys_all:
            door_polys_all = _find_polys_by_keys(layer_polys, {"A-WALL-OPEN-DOOR"})
        if not window_polys_all:
            window_polys_all = _find_polys_by_keys(layer_polys, {"A-WALL-OPEN-WIND"})
        if not floor_polys_all:
            floor_polys_all = _find_polys_by_keys(layer_polys, {"A-FLOOR-EXST", "A_FLOOR_EXST", "A-FLOOR-EXST"})
    else:
        door_polys_all = _find_polys_by_keys(layer_polys, {"A-WALL-OPEN-DOOR"})
        window_polys_all = _find_polys_by_keys(layer_polys, {"A-WALL-OPEN-WIND"})
        floor_polys_all = _find_polys_by_keys(layer_polys, {"A-FLOOR-EXST", "A_FLOOR_EXST", "A-FLOOR-EXST"})

    # clean openings (snap+union per type globally? keep per poly for intersection but also union for subtraction)
    # For openings, we union to subtract holes but keep individual for lintel attribution? We need both.
    # Clean each opening list via snap_and_clean? Keep small slivers filtered.
    door_polys_all = snap_and_clean(door_polys_all, epsilon_cm=config.snap_epsilon_cm) if door_polys_all else []
    window_polys_all = snap_and_clean(window_polys_all, epsilon_cm=config.snap_epsilon_cm) if window_polys_all else []
    floor_polys_all = snap_and_clean(floor_polys_all, epsilon_cm=config.snap_epsilon_cm) if floor_polys_all else []

    # --- huge opening sanity filter (Option C, filter 2) ---
    # If A-FLOOR-EXST missing or wall_union not yet known, estimate wall area from wall_infos
    # Compute total wall area estimate for sanity threshold
    wall_area_est = 0.0
    for info in wall_infos:
        for p in info["polys"]:
            wall_area_est += p.area
    # If wall_area_est is 0 (no walls), skip filter
    if wall_area_est > 1.0:
        # Filter door/window polys that are >60% of total wall area (likely page border mis-classified)
        def _filter_huge(openings: list[Polygon], name: str) -> list[Polygon]:
            filtered: list[Polygon] = []
            for poly in openings:
                if poly.area > 0.60 * wall_area_est:
                    _solve_warnings.append(f"Ignored huge opening {round(poly.area,1)} cm2 on {name} (>60% total wall {round(wall_area_est,1)} cm2, likely page-border)")
                    continue
                filtered.append(poly)
            return filtered

        door_polys_all = _filter_huge(door_polys_all, "A-WALL-OPEN-DOOR")
        window_polys_all = _filter_huge(window_polys_all, "A-WALL-OPEN-WIND")

    openings_union = None
    all_openings = door_polys_all + window_polys_all
    if all_openings:
        openings_union = unary_union(all_openings)

    # --- wall subtraction per wall type ---
    # Wariant B: agregacja -> sort przestrzenny (bounds) -> Counter per prefix
    # Eliminuje duplikat Wall_Int_Exst_01 gdy jedna warstwa ma 2 disjoint outers (Drawing3-Layout1)
    raw_walls: list[tuple[str, str, Polygon]] = []  # (prefix, tag, geom)
    for info in wall_infos:
        wall_polys = snap_and_clean(info["polys"], epsilon_cm=config.snap_epsilon_cm)
        if not wall_polys:
            continue
        wall_union = unary_union(wall_polys)
        if openings_union is not None and not openings_union.is_empty:
            try:
                wall_open = wall_union.difference(openings_union)
            except Exception:
                wall_open = make_valid(wall_union).difference(make_valid(openings_union))
        else:
            wall_open = wall_union

        # explode
        parts: list[Polygon] = []
        if wall_open.is_empty:
            parts = []
        elif wall_open.geom_type == "Polygon":
            parts = [wall_open]
        elif wall_open.geom_type == "MultiPolygon":
            parts = list(wall_open.geoms)
        elif wall_open.geom_type == "GeometryCollection":
            parts = [g for g in wall_open.geoms if g.geom_type == "Polygon" and not g.is_empty and g.area > 1e-9]
        else:
            parts = []

        # filter (bez sortu tu — sort globalny poniżej)
        parts = [p for p in parts if not p.is_empty and p.area >= 1.0]
        prefix = info["group_prefix"].replace(" ", "_")
        tag = info["tag"]
        for part in parts:
            raw_walls.append((prefix, tag, part))

    # deterministyczny sort globalny: prefix -> X -> Y (zachód→wschód, południe→północ)
    raw_walls.sort(key=lambda x: (x[0], x[2].bounds[0], x[2].bounds[1]))
    from collections import Counter

    wall_counters: Counter = Counter()
    for prefix, tag, part in raw_walls:
        # zlicz per prefix, nie per info
        wall_counters[prefix] += 1
        idx = wall_counters[prefix]
        outer = polygon_to_coords(part)
        holes: list[list[list[float]]] = []
        for interior in part.interiors:
            ring = list(interior.coords)
            if len(ring) >= 2 and ring[0] == ring[-1]:
                ring = ring[:-1]
            holes.append([[round(float(x), 2), round(float(y), 2)] for x, y in ring])
        elem_id = f"{prefix}_{idx:02d}"
        group_name = f"{prefix}_{idx:02d}"
        elements.append(
            Element(
                id=elem_id,
                tag=tag,
                group_name=group_name,
                z_base=0.0,
                extrude_height=float(config.wall_height),
                outer_polygon=outer,
                holes=holes,
            )
        )

    # --- door lintels & window sills/lintels (inherit wall tag) ---
    # For each door/window polygon, intersect with each wall type, keep pieces >epsilon, assign to that wall's tag
    # Counters per wall norm
    lintel_counters: dict[str, int] = {}
    sill_counters: dict[str, int] = {}

    # Build wall_union per info for intersection (use frames already resolved)
    wall_unions: dict[str, object] = {}
    for info in wall_infos:
        w = snap_and_clean(info["polys"], epsilon_cm=config.snap_epsilon_cm)
        if not w:
            continue
        wall_unions[info["norm"]] = unary_union(w)

    # Door lintels — tolerancja DOOR_GAP_TOL_CM (Drawing3-Layout1: gap <1cm)
    for door in door_polys_all:
        # find best wall(s) by intersection area — buffer toleruje gap
        best: list[tuple[str, Polygon, float]] = []
        for info in wall_infos:
            wu = wall_unions.get(info["norm"])
            if wu is None:
                continue
            # strictly overlapping vs near-by (gap) — use buffered hit test
            try:
                wu_hit = wu.buffer(DOOR_GAP_TOL_CM)  # type: ignore[union-attr]
                inter_hit = wu_hit.intersection(door)
            except Exception:
                try:
                    wu_hit = make_valid(wu).buffer(DOOR_GAP_TOL_CM)
                    inter_hit = wu_hit.intersection(make_valid(door))
                except Exception:
                    continue
            if inter_hit.is_empty or inter_hit.area < 1e-9:
                continue
            # geometry for lintel: strict intersection if exists else buffered intersection clipped to door
            try:
                inter_strict = wu.intersection(door)  # type: ignore[union-attr]
            except Exception:
                inter_strict = make_valid(wu).intersection(make_valid(door))
            # wybierz stricte jeśli area>1, inaczej hit (gap)
            inter = inter_strict if (not inter_strict.is_empty and inter_strict.area >= 1.0) else inter_hit
            # handle collections
            geoms: list[Polygon] = []
            if inter.geom_type == "Polygon":
                geoms = [inter]
            elif inter.geom_type == "MultiPolygon":
                geoms = list(inter.geoms)
            elif inter.geom_type == "GeometryCollection":
                geoms = [g for g in inter.geoms if g.geom_type == "Polygon" and g.area >= 1e-9]
            for g in geoms:
                if g.is_empty or g.area < 1.0:
                    continue
                best.append((info["norm"], g, g.area))
        if not best:
            continue
        # If door touches multiple walls, create lintel per wall piece (deterministic: sort by area desc then bounds)
        best.sort(key=lambda x: (-x[2], x[1].bounds[0], x[1].bounds[1]))
        for norm, geom, _area in best:
            info = next(i for i in wall_infos if i["norm"] == norm)
            tag = info["tag"]
            # counter per tag/norm
            key = norm
            cnt = lintel_counters.get(key, 0) + 1
            lintel_counters[key] = cnt
            prefix = info["group_prefix"]
            # explode geom if multipolygon already handled, here single polygon
            # but geom could be still multi? we already exploded
            # ensure we have polygon
            if geom.geom_type != "Polygon":
                continue
            outer = polygon_to_coords(geom)
            elem = Element(
                id=f"{prefix}_Lintel_Door_{cnt:02d}",
                tag=tag,
                group_name=f"{prefix}_Lintel_Door_{cnt:02d}",
                z_base=float(config.door_height),
                extrude_height=float(config.wall_height - config.door_height),
                outer_polygon=outer,
                holes=[],
            )
            if elem.extrude_height > 1e-9:
                elements.append(elem)

    # Window sills & lintels — ta sama tolerancja co drzwi
    for win in window_polys_all:
        best: list[tuple[str, Polygon, float]] = []
        for info in wall_infos:
            wu = wall_unions.get(info["norm"])
            if wu is None:
                continue
            try:
                wu_hit = wu.buffer(DOOR_GAP_TOL_CM)  # type: ignore[union-attr]
                inter_hit = wu_hit.intersection(win)
            except Exception:
                try:
                    wu_hit = make_valid(wu).buffer(DOOR_GAP_TOL_CM)
                    inter_hit = wu_hit.intersection(make_valid(win))
                except Exception:
                    continue
            if inter_hit.is_empty or inter_hit.area < 1e-9:
                continue
            try:
                inter_strict = wu.intersection(win)  # type: ignore[union-attr]
            except Exception:
                inter_strict = make_valid(wu).intersection(make_valid(win))
            inter = inter_strict if (not inter_strict.is_empty and inter_strict.area >= 1.0) else inter_hit
            geoms: list[Polygon] = []
            if inter.geom_type == "Polygon":
                geoms = [inter]
            elif inter.geom_type == "MultiPolygon":
                geoms = list(inter.geoms)
            elif inter.geom_type == "GeometryCollection":
                geoms = [g for g in inter.geoms if g.geom_type == "Polygon" and g.area >= 1e-9]
            for g in geoms:
                if g.is_empty or g.area < 1.0:
                    continue
                best.append((info["norm"], g, g.area))
        if not best:
            continue
        best.sort(key=lambda x: (-x[2], x[1].bounds[0], x[1].bounds[1]))
        for norm, geom, _area in best:
            info = next(i for i in wall_infos if i["norm"] == norm)
            tag = info["tag"]
            prefix = info["group_prefix"]
            outer = polygon_to_coords(geom)
            # sill
            sill_cnt = sill_counters.get(norm, 0) + 1
            sill_counters[norm] = sill_cnt
            if float(config.sill_height) > 1e-9:
                elements.append(
                    Element(
                        id=f"{prefix}_Sill_Wind_{sill_cnt:02d}",
                        tag=tag,
                        group_name=f"{prefix}_Sill_Wind_{sill_cnt:02d}",
                        z_base=0.0,
                        extrude_height=float(config.sill_height),
                        outer_polygon=outer,
                        holes=[],
                    )
                )
            # lintel
            lintel_cnt = lintel_counters.get(norm + "_win", 0) + 1
            lintel_counters[norm + "_win"] = lintel_cnt
            lintel_h = float(config.wall_height - config.lintel_z)
            if lintel_h > 1e-9:
                elements.append(
                    Element(
                        id=f"{prefix}_Lintel_Wind_{lintel_cnt:02d}",
                        tag=tag,
                        group_name=f"{prefix}_Lintel_Wind_{lintel_cnt:02d}",
                        z_base=float(config.lintel_z),
                        extrude_height=lintel_h,
                        outer_polygon=outer,
                        holes=[],
                    )
                )

    # --- floor + ceiling ---
    if floor_polys_all:
        # floor already snap_and_cleaned; explode multipolygons
        # floor_polys_all is already list[Polygon] unioned? snap_and_clean returns union parts — so they are already exploded
        # Need to handle that snap_and_clean merged them — but we want individual floor slabs per part
        # floor_polys_all already parts
        for idx, part in enumerate(sorted(floor_polys_all, key=lambda p: (p.bounds[0], p.bounds[1])), start=1):
            outer = polygon_to_coords(part)
            # floor tag
            floor_tag = None
            floor_prefix = "Floor"
            for k, v in config.layers.items():
                if _norm_key(k) == _norm_key("A-FLOOR-EXST"):
                    floor_tag = v.tag
                    floor_prefix = v.group_prefix or "Floor"
                    break
            if floor_tag is None:
                floor_tag = "inw_posadzka"
            elements.append(
                Element(
                    id=f"{floor_prefix}_{idx:02d}",
                    tag=floor_tag,
                    group_name=f"{floor_prefix}_{idx:02d}",
                    z_base=-float(config.slab_thickness),
                    extrude_height=float(config.slab_thickness),
                    outer_polygon=outer,
                    holes=[],
                )
            )
            # ceiling derived — same footprint
            # find ceiling tag from derive_ceiling
            ceil_tag = "inw_strop"
            ceil_prefix = "Ceiling"
            for k, v in config.layers.items():
                if _norm_key(k) == _norm_key("A-FLOOR-EXST") and v.derive_ceiling:
                    ceil_tag = v.derive_ceiling.get("tag", ceil_tag)
                    ceil_prefix = v.derive_ceiling.get("group_prefix", ceil_prefix)
                    break
            elements.append(
                Element(
                    id=f"{ceil_prefix}_{idx:02d}",
                    tag=ceil_tag,
                    group_name=f"{ceil_prefix}_{idx:02d}",
                    z_base=float(config.wall_height),
                    extrude_height=float(config.slab_thickness),
                    outer_polygon=outer,
                    holes=[],
                )
            )

    # deterministic sort by id
    elements.sort(key=lambda e: e.id)
    return elements
