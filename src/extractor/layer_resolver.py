# encoding: utf-8
"""Heurystyka warstw — elastyczny regex, priorytet exact alias.

Legacy rollback: wall_int -> tag 'inw_ściany_wew', wall_ext -> 'inw_ściany_zew',
floor -> 'inw_posadzka' / ceiling 'inw_strop'. Elektryka -> 'inw_gniazdka_łączniki'.
Fallback: jesli 0 kandydatów, needs_mapping=True -> Ruby HtmlDialog checklist.
"""
from __future__ import annotations

import re
from typing import Dict, List, Tuple

from src.config import AppConfig, layer_key_normalized


def _match_heuristic(layer: str, patterns: List[str]) -> bool:
    for pat in patterns:
        if not pat:
            continue
        try:
            if re.search(pat, layer, re.IGNORECASE):
                return True
        except re.error:
            # fallback substring
            if pat.lower() in layer.lower():
                return True
    return False


def resolve_layers(
    available: List[str],
    config: AppConfig,
) -> Tuple[Dict[str, List[str]], List[str], bool]:
    """Dopasuj dostępne warstwy PDF do kategorii.

    Zwraca (mapping, warnings, needs_mapping).
    mapping: kategoria -> lista warstw z PDF
      kategorie: walls, wall_int, wall_ext, open_door, open_wind, floor, other
    Priorytet: exact alias (normalizowany) > heurystyka (pierwszy match wygrywa).
    Rollback: wall_int -> inw_ściany_wew, wall_ext -> inw_ściany_zew, floor -> inw_posadzka.
    """
    warnings: List[str] = []
    mapping: Dict[str, List[str]] = {"walls": [], "wall_int": [], "wall_ext": [], "open_door": [], "open_wind": [], "floor": [], "other": []}

    # Zbuduj slownik exact alias -> kategoria
    # layers w config: klucz to nazwa warstwy CAD, value ma tag/role
    # Heurystyka kategorii z config.heuristics
    heuristics = config.heuristics or {}

    # Normalizowany exact lookup: layer_key -> (kategoria, tag)
    # Rollback: rozróżnij wew/zew zawsze (tag inw_ściany_wew/zew z podkreślnikiem)
    exact_map: Dict[str, str] = {}
    for layer_name, lc in config.layers.items():
        nk = layer_key_normalized(layer_name)
        tag = (lc.tag or "").lower()
        tag_norm = tag.replace("-", "_")
        role = (lc.role or "").lower()
        # tag_norm zawiera ś, więc sprawdzamy oba warianty: "ścian" i "scian"
        has_scian = "ścian" in tag or "scian" in tag_norm or "ściany" in tag or "sciany" in tag_norm
        if "wew" in tag_norm and has_scian:
            exact_map[nk] = "wall_int"
        elif "zew" in tag_norm and has_scian:
            exact_map[nk] = "wall_ext"
        elif has_scian:
            # single tag without wew/zew (fallback wsteczny) -> walls
            exact_map[nk] = "walls"
        elif role == "opening":
            if "door" in nk.lower() or "drzwi" in nk.lower():
                exact_map[nk] = "open_door"
            elif "wind" in nk.lower() or "okno" in nk.lower():
                exact_map[nk] = "open_wind"
            else:
                exact_map[nk] = "other"
        elif "podłoga" in tag or "podloga" in tag_norm or "posadz" in tag or "sufit" in tag or "strop" in tag or "floor" in nk.lower():
            exact_map[nk] = "floor"
        else:
            exact_map[nk] = "other"

    # Krok 1: exact
    remaining: List[str] = []
    for layer in available:
        if not layer or layer == "UNLAYERED":
            mapping["other"].append(layer)
            continue
        nk = layer_key_normalized(layer)
        if nk in exact_map:
            cat = exact_map[nk]
            # Dla nowej wersji: jesli exact to wall_int/wall_ext ale tag to inw-ściany (single), zmapuj do walls
            # Sprawdz tag exact: jesli obie int/ext maja ten sam tag inw-ściany, traktuj jako walls
            # Uproszczenie: jesli cat to wall_int/wall_ext ale config ma walls w heurystyce, zmapuj do walls gdy private nie nadpisal?
            # Prywatny config nadpisuje: jesli cfg ma wall_int tag wew i wall_ext zew (rozne), zostaw rozne
            # Wykryj: jesli wall_int i wall_ext maja rozne tagi -> zachowaj podzial
            tags_int = config.layers.get("A-WALL-INT-EXST", config.layers.get("A-WALL-INT-EXST", None))
            tags_ext = config.layers.get("A-WALL-EXT-EXST", config.layers.get("A-WALL-EXT-EXST", None))
            # Prostsze: jesli layer to INT i tag to wew -> wall_int, jesli EXT i zew -> wall_ext, inaczej walls
            # Sprawdzamy po kluczu dokladnym: jesli nk to INT i exact_map to wall_int -> zostaw wall_int
            mapping[cat].append(layer)
        else:
            remaining.append(layer)

    # Krok 2: heurystyka dla pozostalych
    heur = heuristics or {}
    for layer in remaining:
        matched: str | None = None
        # Kolejnosc priorytetowa: specyficzne kategorie (open_door/open_wind/floor)
        # PRZED generycznymi "walls", zeby A-WALL-OPEN-* / A-FLOOR-* nie wpadly w walls.
        for cat in ["open_door", "open_wind", "floor", "walls", "wall_int", "wall_ext"]:
            pats = heur.get(cat, []) or heur.get(cat.replace("_", ""), []) or []
            if _match_heuristic(layer, pats):
                matched = cat
                break
        # Fallback: sprobuj walls jako ogolne sciany
        if matched is None:
            # walls to najbardziej elastyczne
            if _match_heuristic(layer, heur.get("walls", [])):
                matched = "walls"
        if matched:
            mapping[matched].append(layer)
        else:
            mapping["other"].append(layer)
            warnings.append(f"Heurystyka: warstwa '{layer}' nie dopasowana — trafi do other/UNLAYERED")

    # Dla nowej wersji: jesli mamy wall_int/wall_ext puste a walls ma dane -> OK (single)
    # Jesli mamy i walls i wall_int/wall_ext -> merge walls do wall_int/wall_ext? Nie, zostaw walls
    # Needs mapping: jesli walls==0 i wall_int==0 i wall_ext==0 -> brak scian
    needs_mapping = False
    total_walls = len(mapping["walls"]) + len(mapping["wall_int"]) + len(mapping["wall_ext"])
    if total_walls == 0:
        warnings.append(f"Fallback: nie znaleziono warstwy scian wsrod {available} — wtyczka zapyta UI.inputbox")
        needs_mapping = True

    # Usun puste other z available? Zostaw
    return mapping, warnings, needs_mapping


def tag_for_category(cat: str, config: AppConfig) -> str | None:
    """Zwroc docelowy tag SketchUp dla kategorii."""
    if cat == "walls":
        t_int = config.tag_for_layer("A-WALL-INT-EXST")
        t_ext = config.tag_for_layer("A-WALL-EXT-EXST")
        if t_int and t_ext and t_int == t_ext:
            return t_int
        return t_int or t_ext or "inw_ściany_wew"
    if cat == "wall_int":
        return config.tag_for_layer("A-WALL-INT-EXST") or "inw_ściany_wew"
    if cat == "wall_ext":
        return config.tag_for_layer("A-WALL-EXT-EXST") or "inw_ściany_zew"
    if cat == "floor":
        return config.tag_for_layer("A-FLOOR-EXST") or "inw_posadzka"
    if cat in ("open_door", "open_wind"):
        return None  # opening nie ma tagu, dziedziczy po scianie
    return None
