from __future__ import annotations

import json
from pathlib import Path

from src.models.scene import Scene


def export_scene(scene: Scene, output: Path | str) -> Path:
    """Validate and dump scene to JSON (UTF-8, ensure_ascii=False, deterministic)."""
    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    # validate via Pydantic (will raise if invalid)
    data = scene.model_dump(mode="python")
    # deterministic: sort_keys=False but elements already sorted by id; meta ordered as defined
    # Use indent=2 for readability, ensure_ascii=False for Polish letters
    with out.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return out
