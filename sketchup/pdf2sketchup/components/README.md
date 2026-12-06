# Komponenty elektryki

**To repozytorium nie zawiera żadnych modeli `.skp`.** Wtyczka umie wstawiać gniazdka i łączniki jako komponenty 3D, ale modele dostarczasz sam — swoje albo takie, na których redystrybucję masz zgodę.

Modele z 3D Warehouse, stron producentów czy cudzych biur **nie mogą** być dołączane do wtyczki: SketchUp 3D Warehouse pozwala użyć modelu w projekcie, ale nie redystrybuować go dalej.


## Jak dodać

Umieść tu pliki `.skp` bloków gniazdek/łączników, np.
- `E_G_230V_1X.skp` — gniazdko pojedyncze 230V (warstwa `E-GNIAZDA-EXST`, `H=30`)
- `E_G_230V_2X.skp` — gniazdo podwójne
- `E_L_1X.skp` — łącznik pojedynczy (warstwa `E-LACZNIKI-EXST`, `H=110`)

Nazwa pliku (bez `.skp`) **musi dokładnie** odpowiadać nazwie bloku `INSERT` w DXF (`block.dxf.name`, np. `E_G_230V_1X`). Wielkość liter nieistotna w Windows, ale trzymaj `A-Z0-9_`.

**Oś komponentu:** `Change Axes` → origin w środku tylnej ścianki puszki, `Y` na zewnątrz ściany (plecy `-Y` do ściany), `Z` w górę. Szczegóły w `README.md:1b.4`.

Po dodaniu plików zbuduj RBZ: `python tools/build_rbz.py` — zostaną spakowane do `pdf2sketchup/components/*.skp` w RBZ.
