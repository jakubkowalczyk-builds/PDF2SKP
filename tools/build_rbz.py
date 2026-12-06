"""Build RBZ (SketchUp extension) from sketchup/ sources.
RBZ is a ZIP with UTF-8 filenames. Run: python tools/build_rbz.py
Output: dist/pdf2sketchup.rbz (and dist/pdf2sketchup.zip alias)
"""
from __future__ import annotations
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "sketchup"
DIST_DIR = ROOT / "dist"
DIST_DIR.mkdir(parents=True, exist_ok=True)

# Files to include at RBZ root — as SketchUp expects them under Plugins/
# RBZ root must contain: pdf2sketchup.rb + pdf2sketchup/main.rb + wrapper + exe + components
# Wrapper Importuj Wektorowy PDF + exe w RBZ (full) dla 1-klik magii; last.json zostaje w output/last.json dla debug
include = [
    (SRC_DIR / "pdf2sketchup.rb", "pdf2sketchup.rb"),
    (SRC_DIR / "pdf2sketchup" / "main.rb", "pdf2sketchup/main.rb"),
    (SRC_DIR / "pdf2sketchup" / "import_vector_pdf.rb", "pdf2sketchup/import_vector_pdf.rb"),
]
# Dołącz komponenty elektryki .skp (jeśli istnieją) — pdf2sketchup/components/*.skp
comp_dir = SRC_DIR / "pdf2sketchup" / "components"
if comp_dir.exists():
    for skp in comp_dir.glob("*.skp"):
        include.append((skp, f"pdf2sketchup/components/{skp.name}"))
    # README dla komponentów (opcjonalnie, nie pakujemy .gitkeep)
    readme = comp_dir / "README.md"
    if readme.exists():
        include.append((readme, "pdf2sketchup/components/README.md"))

# Opcjonalnie exe w RBZ — jesli zbudowany (pdf2sketchup.exe CLI, mniejszy ~25 MB vs gui 55 MB)
# Dla limitu <10 MB pluginow marketplace: RBZ light (bez exe) = ~10 kB, exe osobno obok Plugins
# Tutaj budujemy full RBZ z exe jesli istnieje, inaczej light
exe_cli = DIST_DIR / "pdf2sketchup.exe"
exe_gui = DIST_DIR / "pdf2sketchup-gui.exe"
# Prefer CLI (mniejszy, console) dla wrappera
exe_to_bundle = None
if exe_cli.exists():
    exe_to_bundle = exe_cli
elif exe_gui.exists():
    exe_to_bundle = exe_gui

if exe_to_bundle:
    include.append((exe_to_bundle, "pdf2sketchup/exe/pdf2sketchup.exe"))
    print(f"Bundling exe: {exe_to_bundle.name} ({exe_to_bundle.stat().st_size/1_000_000:.1f} MB) -> pdf2sketchup/exe/pdf2sketchup.exe")
else:
    print("No exe found in dist/ — building LIGHT RBZ (bez exe, wrapper bedzie szukal exe obok Plugins)")

out_rbz = DIST_DIR / "pdf2sketchup.rbz"
# Dla duzego exe (>20 MB) uzyj ZIP_STORED zamiast DEFLATED (szybsze, mniej RAM, rozmiar podobny bo exe juz skompresowany)
compress = zipfile.ZIP_STORED if exe_to_bundle and exe_to_bundle.stat().st_size > 20_000_000 else zipfile.ZIP_DEFLATED
with zipfile.ZipFile(out_rbz, "w", compress) as z:
    for src, arc in include:
        if not src.exists():
            print(f"skip missing: {src}")
            continue
        z.write(src, arc)

print(f"Built {out_rbz} ({out_rbz.stat().st_size/1_000_000:.1f} MB)")
# Also list contents for verification
with zipfile.ZipFile(out_rbz, "r") as z:
    for info in z.infolist():
        print(f"  {info.filename}  {info.file_size/1000:.1f} kB")

# Light RBZ info
if not exe_to_bundle:
    print("TIP: Zbuduj exe: python tools/build_exe.py --cli-only  -> dist/pdf2sketchup.exe, potem rebuild rbz")
    print("     Dla <10 MB marketplace: uzuj light RBZ (2 kB) + exe osobno, wrapper szuka exe w Plugins/pdf2sketchup/exe/")
else:
    # Sprawdz rozmiar dla limitu 10 MB
    if out_rbz.stat().st_size > 10_000_000:
        print(f"WARN: RBZ {out_rbz.stat().st_size/1_000_000:.1f} MB >10 MB (pluginy SketchUp limit).")
        print("  Rozwaz: a) RBZ light bez exe + exe obok, b) odchudzony CLI exe z UPX (--upx) ~12-15 MB, c) zamiana shapely->pyclipper (~8 MB)")
        light_path = DIST_DIR / "pdf2sketchup-light.rbz"
        # Zbuduj tez light wersje bez exe dla porownania
        with zipfile.ZipFile(light_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for src, arc in include:
                if "exe" in arc:
                    continue
                if src.exists():
                    z.write(src, arc)
        print(f"Light RBZ: {light_path} ({light_path.stat().st_size} bytes)")
