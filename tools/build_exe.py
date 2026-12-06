"""Build exes with PyInstaller (onefile).

Usage:
  pip install pyinstaller windnd
  python tools/build_exe.py          # -> dist/pdf2sketchup-gui.exe (windowed, 55 MB) + dist/pdf2sketchup.exe (CLI console, ~25 MB)
  python tools/build_exe.py --gui-only
  python tools/build_exe.py --cli-only --upx  # z UPX ~12-15 MB jeśli upx.exe w PATH
"""
from __future__ import annotations
import sys
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC_GUI = ROOT / "src" / "gui.py"
SRC_CLI = ROOT / "src" / "cli.py"
DIST = ROOT / "dist"


def _build(name: str, src: Path, windowed: bool, extra_args: list[str] | None = None) -> None:
    args = [
        sys.executable, "-m", "PyInstaller",
        "--name", name,
        "--onefile",
        "--clean",
        "--noconfirm",
    ]
    if windowed:
        args.append("--windowed")
    # Collect core deps (shapely/pymupdf/pydantic sa najciezsze)
    args += ["--collect-all", "shapely", "--collect-all", "pymupdf", "--collect-all", "pydantic"]
    # Hidden imports
    args += ["--hidden-import", "shapely.lib", "--hidden-import", "numpy"]
    if windowed:
        args += ["--hidden-import", "windnd", "--hidden-import", "tkinterdnd2"]
    # Opcje odchudzania dla CLI: wyklucz tkinter/windnd, strip, upx
    if not windowed:
        args += ["--exclude-module", "tkinter", "--exclude-module", "windnd", "--exclude-module", "tkinterdnd2"]
        # --strip tylko na Linux/macOS, na Windows PyInstaller i tak stripuje
        if shutil.which("upx"):
            args += ["--upx-dir", str(Path(shutil.which("upx")).parent)]
    if extra_args:
        args += extra_args
    args.append(str(src))
    print("Running:", " ".join(args))
    subprocess.check_call(args)
    exe = DIST / f"{name}.exe"
    if exe.exists():
        print(f"Built {exe} ({exe.stat().st_size/1_000_000:.1f} MB)")
    else:
        alt = Path.cwd() / "dist" / f"{name}.exe"
        if alt.exists():
            print(f"Built {alt} ({alt.stat().st_size/1_000_000:.1f} MB)")


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--gui-only", action="store_true", help="tylko GUI")
    ap.add_argument("--cli-only", action="store_true", help="tylko CLI (mniejszy, dla RBZ)")
    ap.add_argument("--upx", action="store_true", help="uzyj UPX jesli dostepny")
    args = ap.parse_args()

    build_gui = not args.cli_only
    build_cli = not args.gui_only

    if build_gui:
        _build("pdf2sketchup-gui", SRC_GUI, windowed=True)
    if build_cli:
        # CLI jest mniejszy (~25 MB bez tkinter, ~12 MB z UPX)
        _build("pdf2sketchup", SRC_CLI, windowed=False)

    for p in sorted(DIST.glob("pdf2sketchup*.exe")):
        print(f"  {p.name} {p.stat().st_size/1_000_000:.1f} MB ({p.stat().st_size} bytes)")

if __name__ == "__main__":
    main()
