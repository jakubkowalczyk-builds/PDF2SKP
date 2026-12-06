from __future__ import annotations

from shapely.geometry import Polygon
from shapely.ops import unary_union
from shapely import make_valid


def resolve_wall_frames(
    polys: list[Polygon],
    snap_epsilon_cm: float = 0.1,
) -> tuple[list[Polygon], list[str]]:
    """Resolve wall frames for a single layer.

    Heuristic (Option C — auto with warning fallback):
    * If a larger polygon fully contains smaller ones (strict containment with tolerance),
      treat larger as outer frame and compute outer - union(holes_inside).
    * Standalone polys not inside any outer remain as solids.
    * Ambiguous cases (overlapping but not containing, multiple outers with mutual overlap)
      fall back to original polys and emit warning.

    Returns (resolved_polys, warnings). Resolved polys are still Polygons (frame may be Polygon with holes or MultiPolygon parts — caller should handle via unary_union/snap).
    Deterministic.
    """
    warnings: list[str] = []
    if not polys or len(polys) <= 1:
        return polys, warnings

    # Make valid and sort by area desc (largest -> smallest), then bounds for determinism
    valid: list[Polygon] = []
    for p in polys:
        if not p.is_valid:
            p2 = make_valid(p)
            # keep only polygons
            if p2.geom_type == "Polygon" and p2.area >= 1.0:
                valid.append(p2)
            elif p2.geom_type == "MultiPolygon":
                for g in p2.geoms:
                    if g.area >= 1.0:
                        valid.append(g)
        else:
            valid.append(p)
    if not valid:
        return [], warnings

    valid.sort(key=lambda p: (-p.area, p.bounds[0], p.bounds[1]))

    # Identify containment: for each polygon, check if it is inside a larger one
    # Use contains with small buffered inner to avoid touching border issues: outer.contains(inner) requires strictly inside.
    # For offset double-line walls, inner is strictly inside outer with gap, so contains should hold.
    # If inner touches outer border (shared edge), contains fails — use covers + area check then.

    outers: list[Polygon] = []
    inners: list[Polygon] = []
    assigned = [False] * len(valid)

    # First, find outers: polys that are not inside any larger poly
    for i, pi in enumerate(valid):
        inside_larger = False
        for j in range(i):
            pj = valid[j]
            # pj larger area, check if pj contains pi
            # Use covers to allow touching? But for frame we need strict inside with gap, so contains is preferred.
            # Try buffered contains: shrink inner by epsilon, check outer.contains(shrunk inner)
            try:
                # quick bbox check
                if not (pj.bounds[0] <= pi.bounds[0] and pj.bounds[1] <= pi.bounds[1] and pj.bounds[2] >= pi.bounds[2] and pj.bounds[3] >= pi.bounds[3]):
                    continue
                # use contains with prepared geometry
                # shrink inner slightly to avoid boundary touch issues
                inner_for_test = pi.buffer(-snap_epsilon_cm * 0.5)
                if inner_for_test.is_empty:
                    inner_for_test = pi
                if pj.contains(inner_for_test) or pj.covers(pi):
                    # ensure area smaller
                    if pj.area > pi.area * 1.01:
                        inside_larger = True
                        break
            except Exception:
                continue
        if not inside_larger:
            outers.append(pi)
            # assigned[i]=False initially, but mark as outer; keep index via list not needed

    # Now for each outer, find holes inside it — but only LARGE holes are frame holes (interior void)
    # Small internal walls (e.g. 3k vs 58k outer ~5%) must stay as standalone walls, not be subtracted
    # Threshold: hole must be >15% of outer area to be considered frame hole (interior void)
    FRAME_HOLE_RATIO = 0.15
    hole_indices: set[int] = set()
    outer_to_holes: dict[int, list[Polygon]] = {idx: [] for idx in range(len(outers))}

    for idx, poly in enumerate(valid):
        # skip if this poly is an outer itself (by identity)
        is_outer = any(p is poly for p in outers)
        if is_outer:
            continue
        # find containing outer(s)
        candidates: list[tuple[int, float]] = []
        for oi, outer in enumerate(outers):
            try:
                # Size filter: small walls are not frame holes
                if poly.area < FRAME_HOLE_RATIO * outer.area:
                    continue
                inner_for_test = poly.buffer(-snap_epsilon_cm * 0.5)
                if inner_for_test.is_empty:
                    inner_for_test = poly
                if outer.contains(inner_for_test) or (outer.covers(poly) and outer.area > poly.area * 1.01):
                    candidates.append((oi, outer.area))
            except Exception:
                continue
        if not candidates:
            # standalone wall segment (e.g. internal wall inside void) — will be added later as separate
            continue
        # Check if this poly is inside another candidate hole that is larger (i.e. it's a wall inside the void)
        # If so, treat as standalone, not hole of outer. Example: outer 58k, inner hole 40k (void), internal wall 3k inside inner -> should be standalone
        # Find if poly is inside any other non-outer poly that is also inside same outer and larger
        inside_larger_hole = False
        for j, other in enumerate(valid):
            if j == idx or j in hole_indices:
                continue
            if other is poly or any(other is o for o in outers):
                continue
            try:
                if other.area > poly.area * 1.5 and other.area < outer.area * 0.9:
                    # other is larger hole candidate
                    other_test = poly.buffer(-snap_epsilon_cm * 0.5)
                    if other_test.is_empty:
                        other_test = poly
                    if other.contains(other_test) or other.covers(poly):
                        # poly is inside other hole -> standalone
                        inside_larger_hole = True
                        break
            except Exception:
                continue
        if inside_larger_hole:
            continue
        # assign to smallest containing outer (most specific)
        candidates.sort(key=lambda x: x[1])
        chosen = candidates[0][0]
        outer_to_holes[chosen].append(poly)
        hole_indices.add(idx)

    # Check for overlaps that are not containment -> ambiguous
    # If any two polys overlap with area intersection > epsilon but neither contains the other, warn fallback
    # We only warn if there are overlapping polys that are both outers? For now, simple check:
    ambiguous = False
    for i in range(len(valid)):
        for j in range(i + 1, len(valid)):
            if i in hole_indices or j in hole_indices:
                continue
            # both are outers or standalone
            try:
                if valid[i].intersects(valid[j]) and not valid[i].contains(valid[j]) and not valid[j].contains(valid[i]):
                    inter = valid[i].intersection(valid[j])
                    if not inter.is_empty and inter.area > 100.0:  # overlapping area significant (>100 cm² ~ 10x10cm)
                        ambiguous = True
                        warnings.append(
                            f"Ambiguous overlap: polys {i} and {j} overlap {round(inter.area,1)} cm2 but neither contains the other; falling back to solid union"
                        )
                        break
            except Exception:
                continue
        if ambiguous:
            break

    if ambiguous:
        # fallback: return original polys, caller will union as before
        return polys, warnings

    # Build resolved list: for each outer with holes, compute frame = outer - union(holes)
    resolved: list[Polygon] = []
    standalone: list[Polygon] = []

    # collect holes assigned
    assigned_hole_set = set()
    for outer, holes in zip(outers, [outer_to_holes[i] for i in range(len(outers))]):
        if holes:
            # check if holes are disjoint and inside; if holes overlap each other, union them
            holes_union = unary_union(holes) if len(holes) > 1 else holes[0]
            try:
                frame = outer.difference(holes_union)
            except Exception:
                frame = make_valid(outer).difference(make_valid(holes_union))
            if frame.is_empty:
                warnings.append(f"Frame became empty after outer - holes for outer area {round(outer.area,1)}; falling back to outer")
                resolved.append(outer)
            elif frame.geom_type == "Polygon":
                if frame.area >= 1.0:
                    resolved.append(frame)
                else:
                    warnings.append(f"Frame area too small {round(frame.area,1)}; using outer")
                    resolved.append(outer)
            elif frame.geom_type == "MultiPolygon":
                for g in frame.geoms:
                    if g.area >= 1.0:
                        resolved.append(g)
            elif frame.geom_type == "GeometryCollection":
                for g in frame.geoms:
                    if g.geom_type == "Polygon" and g.area >= 1.0:
                        resolved.append(g)
            else:
                resolved.append(outer)
            for h in holes:
                assigned_hole_set.add(id(h))
            # warning info
            if holes:
                warnings.append(
                    f"Auto frame: outer area {round(outer.area,1)} cm2 contains {len(holes)} inner hole(s) total {round(holes_union.area,1)} cm2 -> frame {round(resolved[-1].area if resolved else 0,1)} cm2 (offset double-line detected)"
                )
        else:
            resolved.append(outer)

    # Add standalone polys that were not assigned as holes and not outers (e.g., internal wall segments far from outer)
    for idx, poly in enumerate(valid):
        is_outer = any(p is poly for p in outers)
        if idx in hole_indices:
            continue
        if is_outer:
            continue
        # this is a standalone poly not inside any outer
        standalone.append(poly)

    # standalone are additional wall segments (e.g., internal walls outside outer? Actually internal walls should be inside outer frame? For building, internal walls are inside outer's hole, so inner hole we subtracted was only the inner offset rectangle, not internal walls. Internal walls lie inside the donut hole area, not inside outer's hole? Wait outer frame hole is the interior empty space. Internal walls that lie inside that empty space are NOT inside outer's polygon? They are inside the hole's bounding box but outer does NOT contain them after difference? Actually valid outers contain internal walls? Let's see: outer (big rect) does contain internal wall (vertical), so internal wall would be assigned as hole and incorrectly subtracted from frame. That's wrong! We must not assign internal walls as holes — only wall layers that are same layer? In our case outer+inner are same layer A-WALL-EXT-EXST, internal wall is different layer A-WALL-INT-EXST, so not same list. So per-layer resolve only sees polys of that layer, so internal walls not in same list. So safe.

        # For same layer, standalone could be separate building or annex
    resolved.extend(standalone)

    # If no outer was found (all polys nested weirdly), fallback
    if not resolved:
        warnings.append("No outer found in nested check; falling back to solid")
        return polys, warnings

    # Sort deterministic
    resolved.sort(key=lambda p: (p.bounds[0], p.bounds[1]))
    # Emit warning file later via caller
    return resolved, warnings
