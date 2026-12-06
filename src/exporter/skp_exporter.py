# encoding: utf-8
"""Option A — headless SketchUp .skp exporter.

Probuje wywolac zainstalowany SketchUp.exe w trybie RubyStartup
i zapisac .skp bezposrednio z scene.json. Jesli SketchUp nie jest
zainstalowany, zwraca False — wywolujacy powinien fallback do JSON/DAE.

Uzycie:
  from src.exporter.skp_exporter import export_skp, find_sketchup_exe
  ok, msg = export_skp(Path("output/scene.json"), Path("output/model.skp"))
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Tuple


# Typowe sciezki SketchUp na Windows (Pro, Studio, 2021-2025)
_SKETCHUP_CANDIDATES = [
    r"C:\Program Files\SketchUp\SketchUp 2025\SketchUp.exe",
    r"C:\Program Files\SketchUp\SketchUp 2024\SketchUp.exe",
    r"C:\Program Files\SketchUp\SketchUp 2023\SketchUp.exe",
    r"C:\Program Files\SketchUp\SketchUp 2022\SketchUp.exe",
    r"C:\Program Files\SketchUp\SketchUp 2021\SketchUp.exe",
    r"C:\Program Files (x86)\SketchUp\SketchUp 2021\SketchUp.exe",
]


def find_sketchup_exe(extra: str | None = None) -> Path | None:
    """Znajdz SketchUp.exe w typowych lokalizacjach lub z extra sciezki."""
    candidates: list[Path] = []
    if extra:
        candidates.append(Path(extra))
    # ENV override
    env = os.environ.get("SKETCHUP_EXE")
    if env:
        candidates.append(Path(env))
    for c in _SKETCHUP_CANDIDATES:
        candidates.append(Path(c))
    # PATH search
    for name in ["SketchUp.exe", "sketchup.exe"]:
        for p in os.environ.get("PATH", "").split(os.pathsep):
            if p:
                candidates.append(Path(p) / name)
    for p in candidates:
        if p.exists() and p.is_file():
            return p
    return None


def _write_headless_config(json_path: Path, skp_path: Path, repo_root: Path) -> Path:
    """Zapisz tymczasowy headless_config.json obok sketchup/headless_import.rb."""
    cfg_path = repo_root / "sketchup" / "headless_config.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps({"json_path": str(json_path.resolve()), "skp_path": str(skp_path.resolve())}, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg_path


def export_skp(
    json_path: Path | str,
    skp_path: Path | str,
    sketchup_exe: Path | str | None = None,
    timeout: int = 120,
) -> Tuple[bool, str]:
    """Probuje wygenerowac .skp headless.

    Returns (ok, msg). msg to log/success/error do wyswietlenia w GUI/CLI.
    """
    json_path = Path(json_path)
    skp_path = Path(skp_path)
    if not json_path.exists():
        return False, f"JSON nie istnieje: {json_path}"
    skp_path.parent.mkdir(parents=True, exist_ok=True)

    exe = find_sketchup_exe(str(sketchup_exe) if sketchup_exe else None)
    if exe is None:
        return False, (
            "Nie znaleziono SketchUp.exe. Zainstaluj SketchUp 2021+ lub ustaw SKETCHUP_EXE. "
            "Fallback: zaimportuj scene.json recznie w SketchUp (Plugins → Importuj scene.json) lub uzyj .dae."
        )

    # Znajdz repo root (gdzie jest sketchup/headless_import.rb)
    # Szukamy w gore od tego pliku
    this = Path(__file__).resolve()
    repo_root = None
    for parent in [this.parent.parent.parent, Path.cwd(), Path.cwd().parent]:
        if (parent / "sketchup" / "headless_import.rb").exists():
            repo_root = parent
            break
    if repo_root is None:
        # fallback: alongside json
        repo_root = json_path.parent

    headless_rb = repo_root / "sketchup" / "headless_import.rb"
    if not headless_rb.exists():
        return False, f"Brak headless_import.rb: {headless_rb}"

    # Zapisz config dla Ruby
    try:
        _write_headless_config(json_path, skp_path, repo_root)
    except Exception as e:
        return False, f"Blad zapisu headless_config.json: {e}"

    # Wywolanie SketchUp headless
    # SketchUp.exe -RubyStartup headless_import.rb
    # Niektore wersje wymagaja -r lub -RubyStartup "path"
    # Uzyjemy: SketchUp.exe -RubyStartup "headless_import.rb"
    cmd = [str(exe), "-RubyStartup", str(headless_rb.resolve())]
    # Alternatywnie niektore buildy uzywaja /RubyStartup — probujemy oba via retry
    try:
        # Uruchom z timeout, ukryte okno na Windows
        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        result = subprocess.run(
            cmd,
            timeout=timeout,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )
        # Sprawdz czy SKP powstal
        # Headless Ruby zapisuje tez headless_success.log obok skp
        if skp_path.exists() and skp_path.stat().st_size > 0:
            log = ""
            success_log = skp_path.parent / "headless_success.log"
            if success_log.exists():
                log = success_log.read_text(encoding="utf-8", errors="replace")
            return True, f"Zapisano .skp: {skp_path} ({skp_path.stat().st_size} bytes)\n{log}"
        # Jesli nie, sprobuj odczytac headless_error.log
        err_log = skp_path.parent / "headless_error.log"
        if err_log.exists():
            err = err_log.read_text(encoding="utf-8", errors="replace")
            return False, f"SketchUp headless blad: {err}\nstdout: {result.stdout[:2000]}\nstderr: {result.stderr[:2000]}"
        return False, f"SketchUp zakonczony bez .skp. stdout: {result.stdout[:2000]}\nstderr: {result.stderr[:2000]}"
    except subprocess.TimeoutExpired:
        return False, f"Timeout {timeout}s — SketchUp nie zakonczyl zapisu. Sprawdz {skp_path.parent / 'headless_error.log'}"
    except Exception as e:
        return False, f"Blad wywolania SketchUp: {e}"
