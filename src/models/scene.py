from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator


class Meta(BaseModel):
    version: Literal["1.0"] = "1.0"
    unit: Literal["cm"] = "cm"
    source_file: str
    scale: str  # e.g. "1:50"
    available_layers: list[str] | None = None  # for heuristic debug + Ruby fallback
    needs_mapping: bool | None = None  # true if heuristic found 0 wall layers -> Ruby UI.inputbox


class Element(BaseModel):
    id: str = Field(..., description="Unique element id, deterministic")
    tag: str = Field(..., description="SketchUp Tag (layer) name, UTF-8")
    group_name: str = Field(..., description="SketchUp Group name")
    z_base: float = Field(..., description="Base Z in cm")
    extrude_height: float = Field(..., gt=0, description="Extrusion height in cm, >0")
    outer_polygon: list[list[float]] = Field(..., description="Closed outer ring, cm coords, no duplicate closing point")
    holes: list[list[list[float]]] = Field(default_factory=list, description="Inner rings, cm coords")

    @field_validator("outer_polygon")
    @classmethod
    def validate_outer(cls, v: list[list[float]]) -> list[list[float]]:
        if len(v) < 3:
            raise ValueError("outer_polygon needs >=3 points")
        for pt in v:
            if len(pt) != 2:
                raise ValueError("outer_polygon points must be [x,y]")
        # detect duplicate closing point and strip if present (deterministic)
        if len(v) >= 2 and v[0] == v[-1]:
            v = v[:-1]
        if len(v) < 3:
            raise ValueError("outer_polygon needs >=3 distinct points after closing-strip")
        return [[float(x), float(y)] for x, y in v]

    @field_validator("holes")
    @classmethod
    def validate_holes(cls, v: list[list[list[float]]]) -> list[list[list[float]]]:
        out: list[list[list[float]]] = []
        for hole in v:
            if len(hole) < 3:
                raise ValueError("hole needs >=3 points")
            if len(hole) >= 2 and hole[0] == hole[-1]:
                hole = hole[:-1]
            if len(hole) < 3:
                raise ValueError("hole needs >=3 distinct points")
            out.append([[float(x), float(y)] for x, y in hole])
        return out


class ComponentInstance(BaseModel):
    id: str = Field(..., description="Unique component instance id, deterministic")
    tag: str = Field(..., description="SketchUp Tag for electrical components")
    component_name: str = Field(..., description="Block name -> .skp file stem, e.g. E_G_230V_1X")
    position: list[float] = Field(..., description="[X, Y, Z] in cm")
    rotation_deg: float = Field(..., description="Rotation in horizontal plane around Z axis (0-360)")
    wall_offset_cm: float = Field(default=0.05, description="0.5 mm offset to avoid Z-fighting")

    @field_validator("position")
    @classmethod
    def validate_position(cls, v: list[float]) -> list[float]:
        if len(v) != 3:
            raise ValueError("position must be [X, Y, Z]")
        return [float(x) for x in v]


class Scene(BaseModel):
    meta: Meta
    elements: list[Element]
    components: list[ComponentInstance] = Field(default_factory=list)

    @field_validator("elements")
    @classmethod
    def validate_elements_sorted(cls, v: list[Element]) -> list[Element]:
        # enforce deterministic id uniqueness
        ids = [e.id for e in v]
        if len(ids) != len(set(ids)):
            raise ValueError(f"duplicate element ids: {ids}")
        return v

    @field_validator("components")
    @classmethod
    def validate_components_sorted(cls, v: list[ComponentInstance]) -> list[ComponentInstance]:
        ids = [c.id for c in v]
        if len(ids) != len(set(ids)):
            raise ValueError(f"duplicate component ids: {ids}")
        # deterministic sort by id
        return sorted(v, key=lambda c: c.id)
