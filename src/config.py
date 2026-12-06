from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


# --- helpers ---

def parse_scale(scale: str) -> int:
    """Parse '1:50' or '50' → 50. Raises ValueError on invalid."""
    s = scale.strip()
    if ":" in s:
        parts = s.split(":")
        if len(parts) != 2:
            raise ValueError(f"invalid scale '{scale}'")
        # allow "1:50"
        try:
            denom = int(parts[1].strip())
        except ValueError:
            raise ValueError(f"invalid scale denominator '{scale}'")
        return denom
    try:
        return int(s)
    except ValueError:
        raise ValueError(f"invalid scale '{scale}'")


def scale_factor_cm_per_pt(scale: str | int) -> float:
    """1 pt = 25.4/72 mm = 0.0352777778 cm; scaled by S: cm_per_pt = 0.0352777778*S"""
    if isinstance(scale, str):
        s = parse_scale(scale)
    else:
        s = int(scale)
    # 0.352778 mm/pt → cm/pt = 0.035277778 ; ×S
    return 0.03527777777777778 * s


def _normalize_layer(name: str) -> str:
    """Normalize CAD layer name: strip, upper, dash/underscore considered alias.
    We store canonical upper with dash, but matching is dash-agnostic.
    """
    # we keep as upper, dash variant as canonical, but also provide normalized key
    return name.strip().upper()


def layer_key_normalized(name: str) -> str:
    """Key used for dict lookup: upper + replace '-' with '_' so A-WALL-INT-EXST == A_WALL_INT_EXST."""
    return _normalize_layer(name).replace("-", "_")


# --- config model ---

class LayerConfig(BaseModel):
    tag: str | None = None
    group_prefix: str | None = None
    z_base: float | None = None
    extrude_height: float | None = None
    role: str | None = None  # "opening" for doors/windows
    derive_ceiling: dict[str, Any] | None = None
    default_height: float | None = None  # fallback Z dla komponentów elektryki (gniazda/łączniki)


class AppConfig(BaseModel):
    scale: str = "1:50"
    wall_height: float = 260.0
    door_height: float = 210.0
    sill_height: float = 90.0
    lintel_z: float = 220.0
    slab_thickness: float = 20.0
    tolerance_pt: float = 0.5
    snap_epsilon_cm: float = 0.1
    # Heurystyki regex (elastyczne, case-insensitive) — dla nowych plikow z rynku
    heuristics: dict[str, list[str]] = Field(
        default_factory=lambda: {
            "walls": [r"^.*\b(wall|scian|mury?|arch[-_]?sc|a[-_]?wal)\b.*", r".*sci.*mur.*", r".*\b(mur)\b.*"],
            "wall_int": [],
            "wall_ext": [],
            "open_door": [r".*\b(door|drzwi|open.*door|a[-_]?door)\b.*"],
            "open_wind": [r".*\b(wind|okno|open.*wind|a[-_]?wind)\b.*"],
            "floor": [r".*\b(floor|posadz|podłoga|strop|sufit|slab)\b.*"],
        }
    )
    # Domyslne tagi — rollback legacy: inw_ściany_wew/zew, inw_posadzka, inw_strop + elektryka
    layers: dict[str, LayerConfig] = Field(
        default_factory=lambda: {
            "A-WALL-INT-EXST": LayerConfig(tag="inw_ściany_wew", group_prefix="Wall_Int_Exst", z_base=0),
            "A-WALL-EXT-EXST": LayerConfig(tag="inw_ściany_zew", group_prefix="Wall_Ext_Exst", z_base=0),
            "A-WALL-OPEN-DOOR": LayerConfig(role="opening"),
            "A-WALL-OPEN-WIND": LayerConfig(role="opening"),
            "A-FLOOR-EXST": LayerConfig(
                tag="inw_posadzka",
                group_prefix="Floor",
                z_base=-20,
                extrude_height=20.0,
                derive_ceiling={"tag": "inw_strop", "group_prefix": "Ceiling", "z_base": "wall_height", "extrude_height": 20.0},
            ),
            # Elektryka — warstwy EXST (canonical) + alias bez sufiksu dla kompatybilności
            "E-GNIAZDA-EXST": LayerConfig(tag="inw_gniazdka_łączniki", group_prefix="E_Gniazda", default_height=30.0),
            "E-GNIAZDA": LayerConfig(tag="inw_gniazdka_łączniki", group_prefix="E_Gniazda", default_height=30.0),
            "E-LACZNIKI-EXST": LayerConfig(tag="inw_gniazdka_łączniki", group_prefix="E_Laczniki", default_height=110.0),
            "E-LACZNIKI": LayerConfig(tag="inw_gniazdka_łączniki", group_prefix="E_Laczniki", default_height=110.0),
        }
    )

    @property
    def scale_denominator(self) -> int:
        return parse_scale(self.scale)

    @property
    def cm_per_pt(self) -> float:
        return scale_factor_cm_per_pt(self.scale)

    def tag_for_layer(self, layer_name: str) -> str | None:
        """Return tag for a CAD layer name, dash/underscore agnostic, case-insensitive."""
        key = layer_key_normalized(layer_name)
        for k, v in self.layers.items():
            if layer_key_normalized(k) == key:
                return v.tag
        return None

    def layer_role(self, layer_name: str) -> str | None:
        key = layer_key_normalized(layer_name)
        for k, v in self.layers.items():
            if layer_key_normalized(k) == key:
                return v.role
        return None

    @classmethod
    def _load_file(cls, path: Path) -> dict[str, Any]:
        """Wczytaj YAML lub JSON w zaleznosci od rozszerzenia."""
        text = path.read_text(encoding="utf-8")
        if path.suffix.lower() == ".json":
            import json

            return json.loads(text) or {}
        return yaml.safe_load(text) or {}

    @classmethod
    def from_yaml(cls, path: Path | str | None) -> "AppConfig":
        if path is None:
            return cls()
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(f"config file not found: {p}")
        data = cls._load_file(p)
        return cls.model_validate(data)

    @classmethod
    def find_and_load(cls) -> "AppConfig":
        """Znajdz config: example (tracked, 1×ściany + podłoga/sufit) + private (gitignored, aliasy)."""
        search_roots: list[Path] = []
        if getattr(sys, "frozen", False):
            search_roots.append(Path(sys.executable).parent)
        search_roots.append(Path.cwd())
        search_roots.append(Path(__file__).resolve().parent.parent)

        base: AppConfig | None = None
        # 1. Bazowy: pierwszy znaleziony config.example.json (nowa wersja, single walls)
        for root in search_roots:
            p = root / "config.example.json"
            if p.exists():
                try:
                    base = cls.from_yaml(p)
                    break
                except Exception:
                    continue
        if base is None:
            # Legacy fallback: config.yaml/json bez example (stare repo)
            for root in search_roots:
                for name in ["config.yaml", "config.json"]:
                    p = root / name
                    if p.exists():
                        try:
                            return cls.from_yaml(p)
                        except Exception:
                            continue
            return cls()

        # 2. Private alias-only nadpisanie (tylko layers/heuristics, nie heights) — config.json
        for root in search_roots:
            p = root / "config.json"
            if p.exists():
                try:
                    override = cls._load_file(p)
                    for k, v in override.get("layers", {}).items():
                        try:
                            lc = LayerConfig.model_validate(v)
                        except Exception:
                            lc = LayerConfig(**v)  # type: ignore[arg-type]
                        base.layers[k] = lc
                    for k, v in override.get("heuristics", {}).items():
                        base.heuristics[k] = v
                except Exception:
                    continue
                break  # tylko pierwszy private
        return base

    def merged_with_overrides(self, **overrides: Any) -> "AppConfig":
        """Return new config with non-None overrides applied (CLI wins)."""
        data = self.model_dump()
        for k, v in overrides.items():
            if v is not None:
                data[k] = v
        return AppConfig.model_validate(data)
