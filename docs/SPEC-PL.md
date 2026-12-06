# AutoSKP — pdf2sketchup (deterministyczny pipeline CAD-PDF/DXF → SketchUp)

Deterministyczny pipeline zamieniający **wektorowy PDF z AutoCAD** (z warstwami OCG) oraz **DXF z blokami elektryki** w znormalizowany `scene.json`, a następnie w otagowany model SketchUp (grupy + komponenty 3D) przez importer Ruby.

```
[AutoCAD DWG] --(DWG to PDF.pc3, Layers ON)--> [vector_floorplan.pdf] --(strona 1, cm)--> [scene.json] --(importer.rb)--> [SketchUp 3D]
[AutoCAD DWG] --(Zapisz jako DXF)----------> [elektryka.dxf] --(INSERT + ATTDEF, INSUNITS)--> [components w scene.json] --(def load)--> [komponenty .skp]
                        PyMuPDF OCG + ezdxf + przelicznik pt→cm/cm + Shapely 2.x boole + Pydantic v2
```

Wczytywana jest tylko **strona 1 PDF**. Jednostki w `scene.json` zawsze **cm**. Pipeline jest deterministyczny: ten sam PDF/DXF + ten sam config → bajtowo identyczny `scene.json` (`elements` i `components` posortowane po `id`).

## 1. Przygotowanie DWG — nazewnictwo warstw (obowiązkowe)

Ekstraktor grupuje geometrię po **nazwie warstwy AutoCAD**, która w PDF staje się warstwą OCG. Pisownia musi być dokładna (case-insensitive, `-`/`_` to aliasy, ale kanonicznie używaj `-`):

| Warstwa AutoCAD (rysuj tu) | Co rysować | Co robi pipeline | Tag w SketchUpie |
|---|---|---|---|
| `A-WALL-INT-EXST` | ściany wewn. istniejące — **zamknięte** polilinie/prostokąty (obrys + grubość = szerokość ściany) | `wall - openings`, `z 0 h wall_height` | `inw_ściany_wew` |
| `A-WALL-EXT-EXST` | ściany zewn. istniejące — j.w., zamknięte | j.w. | `inw_ściany_zew` |
| `A-WALL-OPEN-DOOR` | otwory drzwi — **prostokąty nachodzące na ścianę** (szer. = szer. drzwi, głęb. = grub. ściany) | odejmuje od ściany; tworzy nadproże `wall ∩ door` | **dziedziczy** tag ściany (`inw_ściany_wew` lub `inw_ściany_zew`) |
| `A-WALL-OPEN-WIND` | otwory okien — j.w., prostokąty nachodzące na ścianę | odejmuje; tworzy parapet `z 0 h 90` + nadproże `z 90+win_h h wall-(90+win_h)` (np. `win_h 150 → nadproże 240/20`), oba dziedziczą tag | dziedziczy tag ściany |
| `A-FLOOR-EXST` | obrys posadzki — **jeden zamknięty poligon** (zewn. granica posadzki) | tworzy posadzkę + pochodny strop | `inw_posadzka` (`z -20 h 20`) i `inw_strop` (`z wall_height h 20`) |
| `E-GNIAZDA-EXST` | bloki gniazdek 230V/RTV/IT/siłowych — `INSERT` bloków | komponent `.skp` na wysokości Z z atrybutu lub fallback `30` | `inw_gniazdka_łączniki` |
| `E-LACZNIKI-EXST` | bloki łączników/ściemniaczy/przycisków rolet — `INSERT` | komponent `.skp` na wysokości Z z atrybutu lub fallback `110` | `inw_gniazdka_łączniki` (wspólny) |

> **Alias:** `E-GNIAZDA` i `E-LACZNIKI` (bez `-EXST`) oraz warianty z `_` zamiast `-` są traktowane identycznie — pipeline normalizuje `layer_key_normalized`.

Zasady:
* Ściany rysuj jako **zamknięte** geometrie. Otwarte polilinie są ignorowane. Używaj `RECTANGLE` lub zamkniętego `PLINE`. Krzywe (`SPLINE`, `ARC`) są spłaszczane do odcinków.
* **Dwa obsługiwane style rysowania ścian (oba działają):**
  * **Preferowany — lite grube ściany (każda ściana = osobny wypełniony prostokąt):** Rysuj każdy segment ściany jako osobny zamknięty prostokąt (np. 25 cm grubości). Twój `A-WALL-INT-EXST` w `examples/demo-flat.dxf` jest tak narysowany — deterministyczne i czyste.
  * **Offset double-line (obrys zewn. + wew. offset):** Możesz narysować obwód zewn. jako dwie zagnieżdżone zamknięte polilinie — kontur zewn. + offset wew. (np. 20 cm). Pipeline auto-wykrywa (Option C): jeśli warstwa zawiera większy poligon w pełni zawierający mniejsze, liczy `frame = outer − union(inners)` i ostrzega `Auto frame: outer ... contains 1 inner hole ...` + zapisuje `output/warnings.log`. Przykład: `A-WALL-EXT-EXST` miał outer `~1 456 221 cm²` + inner `~1 013 161 cm²` → frame `~443 059 cm²` zamiast litego `1 456 221 cm²`. Przy niejednoznacznym overlapie (przecięcie bez zawierania) fallback to `union` + `Ambiguous overlap`.
* Prostokąty drzwi/okien muszą **nachodzić** na poligon ściany. Jeśli drzwi dotykają dwóch ścian, generuje nadproże dla każdej (reguła max-area).
* Jeden poligon posadzki wystarczy. Jeśli narysujesz kilka, każdy to `Floor_01`, `Ceiling_01`, itd.
* Myślnik = podkreślnik: `A-WALL-INT-EXST` i `A_WALL_INT_EXST` to to samo. W plikach konfiguracyjnych trzymaj myślnik.
* Nie musisz rysować nadproży, parapetów ani stropu — są wyliczane.
* Wysokości z `config.yaml` / CLI — nie z tabeli w DWG (rozdz. 4).

## 1b. Elektryka — bloki gniazdek i łączników (DXF → komponenty `.skp`)

Moduł `src/extractor/dxf_extractor.py` czyta **DXF** (osobny plik obok PDF) i wstawia osprzęt jako instancje komponentów `.skp` w SketchUpie.

### 1b.1 Jak nazywać bloki w AutoCAD i pliki w SketchUpie

* **Nazwa bloku w AutoCAD (`BLOCK` / `INSERT.dxf.name`) = stem pliku komponentu w SketchUpie.**
  * Np. blok `E_G_230V_1X` w DWG → plik `sketchup/pdf2sketchup/components/E_G_230V_1X.skp`.
  *Importer robi `model.definitions.load("components/<nazwa_bloku>.skp")` — plik musi istnieć, inaczej instancja jest pomijana z logiem.*
  * Konwencja (dowolna, ale rekomendowana): `E_G_230V_1X`, `E_G_230V_2X`, `E_G_RTV`, `E_G_IT_2X`, `E_G_400V_16A`, `E_L_1X`, `E_L_2X`, `E_L_SCEM`, `E_ROLETY`. Trzymaj `A-Z0-9_` bez spacji/`-` i bez polskich znaków.
  * W modelu 3D jedna definicja jest ładowana raz (`comp_cache`) i instancjonowana N razy.

### 1b.2 Na jakich warstwach stawiać bloki

* `E-GNIAZDA-EXST` — gniazda 230V, RTV/SAT, RJ45/IT, siłowe, USB itd. Domyślny tag: `inw_gniazdka_łączniki`, fallback `Z = 30.0 cm`.
* `E-LACZNIKI-EXST` — łączniki 1/2-biegunowe, krzyżowe, ściemniacze, przyciski rolet, dzwonek. Ten sam tag `inw_gniazdka_łączniki`, fallback `Z = 110.0 cm`.
* Obie warstwy trafiają na **wspólny tag** `inw_gniazdka_łączniki` (potwierdzone). Jeśli chcesz rozdzielić, zmień `config.yaml: layers.E-*: tag`.
* Wstawiaj jako `INSERT` (polecenie `INSERT`/`BLOCK` → wstaw), nie jako surowe linie. `INSERT` musi leżeć na warstwie `E-*`; definicja `BLOCK` może być na `0`.

### 1b.3 Atrybuty wysokości w bloku — jak ustawić

* Każdy blok **powinien** mieć atrybut wysokości, żeby wysokość była sterowalna per-instancja. Pipeline szuka na `INSERT` (instancja) atrybutów `ATTRIB` o tagach (case-insensitive): **`H`, `WYSOKOSC`, `Z`, `HP`** — pierwszy znaleziony wygrywa.
  * W AutoCAD: `ATTDEF` → `Tag: H` (lub `WYSOKOSC`/`Z`/`HP`), `Prompt: Wysokość`, `Default: 30` (lub `110`), `Invisible: Yes` jeśli nie chcesz widzieć tekstu. Po `BLOCK` → każdy `INSERT` dostaje `ATTRIB` z tą wartością; możesz edytować per gniazdko `EATTEDIT` → wpisz `45` lub `45,5` lub `110 cm` (parser wyciąga liczbę, `,` → `.`).
  * Jeśli `INSERT` ma kilka atrybutów, liczy się pierwszy z listy `H/WYSOKOSC/Z/HP`.
  * Wartość to **cm** (np. `30`, `110`, `45.5`). Nie jest przeliczana przez `$INSUNITS` — wpisujesz już w cm.
* **Fallback:** jeśli `INSERT` nie ma żadnego z tych atrybutów (lub tekst pusty/nieparsowalny), pipeline bierze `default_height` z `config.yaml` (`30.0` dla gniazd, `110.0` dla łączników).
* Nie musisz używać `XDATA`/`XRECORD` ani wysokości z `elevation` — tylko `ATTRIB`.

### 1b.4 Gdzie ustawić oś (origin) komponentu `.skp`

* **Oś komponentu = punkt wstawienia `INSERT` (`x,y`) + wysokość `Z` + rotacja wokół `Z`.**
* **Zasada: oś w tylnej płaszczyźnie komponentu, na osi symetrii, na wysokości środka puszki, wektorem `+Y` na zewnątrz ściany (plecy komponentu = `−Y` do ściany).**
  * W SketchUp: edytuj komponent → `Prawy przycisk → Change Axes` → początek w środku tylnej ścianki puszki, oś czerwona `X` w prawo, zielona `Y` w przód (od ściany), niebieska `Z` w górę.
  * Dzięki temu rotacja `0°` = komponent patrzy `+Y` od ściany, `90°` = obrót wokół `Z` w punkcie `pt`, a `wall_offset_cm=0.05` (0.5 mm) odpycha od Z-fighting jeśli włączysz offset w `main.rb`.
  * Nie centruj osi w środku bryły — instancja będzie wisieć w powietrzu lub wbita w ścianę.
  * Test: wstaw ręcznie `.skp` w SketchUp w `(0,0,0)` bez rotacji — tylna ścianka powinna leżeć na płaszczyźnie `Y=0`.
* Skala komponentu w `.skp` w **cm** (model w cm) lub w calach ale zapisany z jednostkami — pipeline nie skaluje komponentu, tylko pozycję. Zalecane modelowanie 1:1 w cm.

### 1b.5 Jednostki rysunku DXF i rotacja

* Nagłówek DXF `$INSUNITS` jest odczytywany (`src/extractor/dxf_extractor.py:18-44`): `1=cale→2.54 cm, 4=mm→0.1 cm, 5=cm→1.0, 6=m→100 cm`. Współrzędne `INSERT.dxf.insert.x/y` są mnożone przez ten factor na wyjściu (zawsze cm). `Unitless (0)` = cm.
* Rotacja `INSERT.dxf.rotation` w stopniach `0–360°` (normalizowane `mod 360`) — obrót w płaszczyźnie `XY` wokół `Z` w punkcie `pt`.
* `position` w `scene.json` to `[X, Y, Z]` w cm; `Z` z atrybutu lub fallback. `wall_offset_cm=0.05`.

### 1b.6 Przykładowy DXF (minimalny)

* Utwórz bloki: `BLOCK E_G_230V_1X` z `ATTDEF H default 30`, `BLOCK E_L_1X` z `ATTDEF H default 110`.
* Wstaw: `INSERT E_G_230V_1X @ (1500,8000) layer E-GNIAZDA-EXST rotation 0 ATTRIB H=30` → `scene.json` → `E_G_230V_1X.skp @ [150,800,30]`.
* W SketchUp umieść `E_G_230V_1X.skp` i `E_L_1X.skp` w `sketchup/pdf2sketchup/components/`.

## 2. Eksport PDF z AutoCAD — nie „domyślnie”

Zwykły `Save as PDF` lub `Drukuj → Microsoft Print to PDF` **kasuje warstwy** i pipeline zobaczy `UNLAYERED → 0 elementów`. Musisz użyć plotera zachowującego OCG:

**Kroki (AutoCAD 2020+):**
1. Otwórz DWG. `PAGESETUP` → `Modify...`
2. **Printer/plotter:** wybierz `DWG To PDF.pc3` (nie `AutoCAD PDF` ani `Microsoft Print to PDF`).
3. **Paper size:** np. `ISO A3` lub `A1` — dowolny, pipeline przelicza przez `--scale`.
4. **Plot area:** `Window` → zaznacz rzut, lub `Layout`/`Extents`.
5. **Plot style table:** `None` (kolory nieużywane).
6. **Custom Properties / PDF Options** przy ploterze:
   * Zaznacz **Include layer information / Include OCG / Layers** — nazwa zależy od wersji, musi być ON. To krytyczny przełącznik.
   * Odznacz **Capture fonts as geometry** (opcjonalne).
   * Jakość wektorowa wysoka (np. 4800 dpi).
7. OK → **Plot** → zapisz np. `rzut_parteru.pdf`.

Weryfikacja: otwórz PDF w Adobe Reader → panel `Layers` powinien listać `A-WALL-INT-EXST`, `A-WALL-EXT-EXST`, `E-GNIAZDA-EXST` itd. Jeśli pusty — re-export.

**DXF dla elektryki:** `SAVEAS` → `AutoCAD DXF (*.dxf)` wersja `2010+`, zaznacz `Select Objects` lub cały rysunek. Zachowaj `$INSUNITS` (polecenie `UNITS` / `INSUNITS` ustaw na `5` = cm lub `4` = mm).

**Skala PDF:** PDF jest w `pt` (1 pt = 1/72 cala). Pipeline liczy `cm_per_pt = 0.03527777778 * S`. Jeśli DWG 1:1 i plot 1:50 → `--scale 1:50`. Przy `fit-to-page` użyj skali opisowej (zwykle `1:50`). Domyślnie `config.yaml` → `1:50`.

## 3. Uruchomienie — GUI lub CLI (równolegle)

### 3A. GUI (prosty exe)

**Budowa exe (raz):**
```bat
:: Windows PowerShell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev,gui]"
python tools\build_exe.py
:: -> dist\pdf2sketchup-gui.exe  (onefile, ~100 MB, windowed)
```

**Uruchomienie:**
* `python src/gui.py` — bez budowania exe
* lub dwuklik `dist\pdf2sketchup-gui.exe`
* lub `pdf2skp-gui` po `pip install -e .`

**Obsługa (PL, Tkinter):**
1. `PDF wejściowy: [____] [Otwórz...]` — wybierz `examples\demo-flat.dxf` lub przeciągnij PDF na okno (drag-and-drop `windnd`/`tkinterdnd2`).
2. `DXF elektryka: [____] [Otwórz...]` — opcjonalnie wskaż `elektryka.dxf` z blokami `E-*`.
3. `Skala: 1: [50]` — wpisz mianownik: `50`→`1:50`.
4. Wysokości: `Wys. ścian [260]  Wys. drzwi [210]  Parapet [90]  Wys. okna [150]  Strop [20]`.
5. `Wynik JSON: [____] [Zapisz jako...]` — np. `output\scene.json`. Opcjonalnie `☑ Zapisz od razu .skp`.
6. `Konwertuj` — log: `warstwa A-WALL-EXT-EXST: 2 pol.` / `DXF: 12 komponentów` / `Auto frame ...` / `Zapisano: ...`.
7. Sukces → auto-otwarcie folderu (`os.startfile`) + `Otwórz folder`. Ostrzeżenia → `output/warnings.log`, `last.json` zostaje dla debug.
8. GUI pamięta ostatnie PDF/DXF/JSON/skala/wysokości w `gui_config.json` obok exe (fallback `~/.pdf2sketchup_gui.json`).

Struktura:
```
AutoSKP/
├── input/               <- wrzuć PDF/DXF tutaj
│   └── rzut_parteru.pdf
├── output/              <- scene.json tworzy się automatycznie
│   └── scene.json + warnings.log + gui_config.json
├── config.yaml
├── src/gui.py
└── dist/pdf2sketchup-gui.exe
```

### 3B. CLI (dla skryptów)

**Instalacja (Python 3.13):**
```bat
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

**Uruchomienie CLI:**
```bat
:: A) względne
python -m src.cli process rzut_parteru.pdf --output output\scene.json --scale 1:50
:: A2) z DXF elektryki
python -m src.cli process input\rzut.pdf --output output\scene.json --dxf input\elektryka.dxf --scale 1:50
:: B) bezwzględne + nadpisanie (Wys. okna zamiast Nadproże Z)
python -m src.cli process "D:\Projekty\rzut.pdf" --output "D:\Projekty\scene.json" --dxf "D:\Projekty\elektryka.dxf" --scale 1:50 --wall-height 260 --window-height 150
:: C) po pip install -e .
pdf2skp process rzut_parteru.pdf --output output\scene.json --scale 1:50 --wall-height 260 --door-height 210 --window-height 150
:: C2) bezpośrednio .skp (Option A headless, wymaga SketchUp)
pdf2skp process rzut_parteru.pdf --output output\scene.json --output-skp output\model.skp --scale 1:10 --window-height 150
:: C3) DXF z geometrią ścian + blokami elektryki (jedno źródło)
pdf2skp process-dxf input\rzut.dxf --output output\scene.json --wall-height 260 --window-height 150
:: D) custom config
python -m src.cli process input\plan.pdf --output output\scene.json --config my_config.yaml --wall-height 275
:: E) legacy nadproże Z
pdf2skp process input.pdf --output out.json --lintel-z 240
```

Co się dzieje (oba GUI/CLI, filtry Opcja C + DXF):
* `src/extractor/pdf_extractor.py:117` czyta **stronę 1**, **filtr ramki arkusza** `Rect≈page ±15 pt` i `area>0.80/0.85*page` → `[warn] Ignored page-border ...`, grupuje po OCG, flip Y.
* `src/extractor/dxf_extractor.py:18` czyta **`$INSUNITS`** (`1=cale 4=mm 5=cm 6=m`) → przelicza `x/y` na cm, `msp.query('INSERT')` po `E-GNIAZDA(-EXST)/E-LACZNIKI(-EXST)` (alias `_/-` i case-insensitive), `H/WYSOKOSC/Z/HP` z `ATTRIB` else fallback `30/110` (`src/config.py`).
* `src/geometry/wall_frame.py:7` `frame = outer−inner` → `[warn] Auto frame ...`, potem `src/geometry/opening_solver.py:83` filtr huge `>60% wall` + `wall - openings`, `wall ∩ door/window`, `floor → floor+ceiling`. Warnings → console/GUI i `output/warnings.log`.
* `src/models/scene.py:56` walidacja + sort po `id` dla `elements` i `components`.
* `src/exporter/json_exporter.py:7` pisze UTF-8 JSON.

Priorytet: **CLI/GUI pola > YAML > defaults** (`src/config.py`). W GUI skala jako `50`, w CLI jako `1:50` lub `50` — oba parsuje `src/config.py:12` `parse_scale`. Log pokazuje warstwy; `UNLAYERED` → re-export `DWG To PDF.pc3`.

## 4. Wysokości i parametry

Nie wstawiaj tabeli w DWG. Trzymaj wysokości w `config.yaml` / GUI `Wys. okna`:
```yaml
scale: "1:50"
wall_height: 260.0   # Wys. ścian --wall-height
door_height: 210.0   # Wys. drzwi --door-height
sill_height: 90.0    # Parapet --sill-height
lintel_z: 240.0      # Nadproże = parapet + win_h (90+150) --window-height 150 lub --lintel-z 240
slab_thickness: 20.0 # Grubość posadzki/stropu
layers:
  E-GNIAZDA-EXST: {tag: "inw_gniazdka_łączniki", default_height: 30.0}
  E-LACZNIKI-EXST: {tag: "inw_gniazdka_łączniki", default_height: 110.0}
```

Override per-projekt via CLI (`--window-height 150` → `lintel_z = parapet + win_h`) / GUI (`Wys. okna`) bez commitowania. `--lintel-z` dla kompatybilności wstecznej.

## 5. Import do SketchUp (2021+)

Bare `.rb` działa przez `Ruby Console > load`, ale menedżer rozszerzeń instaluje tylko `.rbz`. Repo daje oba.

**Pliki:**
* `sketchup/pdf2sketchup.rb` — loader rozszerzenia
* `sketchup/pdf2sketchup/main.rb` — importer kanoniczny `inw_ściany_wew/zew` + `inw_posadzka`/`inw_strop` + komponenty `inw_gniazdka_łączniki` (`components/*.skp`)
* `sketchup/pdf2sketchup/import_vector_pdf.rb` — fasada `Rozszerzenia → Importuj DXF (rzut + elektryka)` → `UI.openpanel` DXF + `HtmlDialog` checklist `Wys. ścian`, `Wys. drzwi`, `Parapet`, `Wys. okna` → cicho `system("pdf2sketchup.exe process-dxf ...")` → czyta `output/last.json` i rysuje (ściany + elektryka w jednym kroku)
* `sketchup/pdf2sketchup/components/*.skp` — tu umieść komponenty elektryki (np. `E_G_230V_1X.skp`, `E_L_1X.skp`) o osiach jak w rozdz. 1b.4
* `dist/pdf2sketchup.rbz` — RBZ z `exe/pdf2sketchup.exe` (full ~25 MB) lub light `2 kB` + exe obok
* `dist/pdf2sketchup.exe` — CLI console onefile (~25 MB, ~12 MB z UPX), `dist/pdf2sketchup-gui.exe` — windowed

### Option A — RBZ install (zalecane)

1. Zbuduj RBZ:
   ```bat
   python tools\build_rbz.py
   :: creates dist\pdf2sketchup.rbz
   ```
2. SketchUp → `Window > Extension Manager > Install Extension...` → wybierz `dist\pdf2sketchup.rbz`.
3. Włącz rozszerzenie, restart jeśli prosi.
4. Menu `Rozszerzenia → Importuj DXF (rzut + elektryka)`.

### Option B — szybki test: load bez instalacji

`Window > Ruby Console`:
```ruby
load "C:/path/to/AutoSKP/sketchup/pdf2sketchup/main.rb"
PDF2SketchUp.import_floorplan
```

### Fasada: Importuj DXF (rzut + elektryka) — jeden krok

1. `Rozszerzenia → Importuj DXF (rzut + elektryka)`.
2. Wybierz DXF (zawiera geometrię ścian na `A-WALL-*`/`A-FLOOR-*` oraz bloki `E-*`) → **HtmlDialog**: `Wys. ścian [260]`, `Wys. drzwi [210]`, `Parapet [90]`, `Wys. okna [150] → nadproże 240`, `Strop [20]` (bez skali — DXF ma realne jednostki z `$INSUNITS`).
3. Wrapper cicho `system("\"exe/pdf2sketchup.exe\" process-dxf \"dxf\" --output \"output/last.json\" --wall-height ... --window-height ...")` → czyta JSON i rysuje ściany + elektrykę naraz.

### Klasycznie: Importuj scene.json

1. `Rozszerzenia → Importuj scene.json`.
2. File picker → wybierz `output/last.json` / `output/scene.json`.
3. Importer (`sketchup/pdf2sketchup/main.rb:14`) w **jednym Undo step**: tworzy tagi `inw_ściany_wew`, `inw_ściany_zew`, `inw_posadzka`, `inw_strop`, `inw_gniazdka_łączniki` (nadproża/parapety dziedziczą `inw_ściany_*`), rysuje `outer_polygon` na `z_base` (cm), wycina `holes`, `pushpull`, a komponenty wstawia `definitions.load` → `add_instance` → `inst.layer/inst.name` → `pt` + `rotation` wokół `Z_AXIS` (`wall_offset_cm` 0.05 mm anty Z-fighting).
4. `Edit > Undo Import PDF Floorplan` cofa całość.

Tips:
* Tagi z `ś` są UTF-8 — SketchUp wyświetli poprawnie jeśli `scene.json` UTF-8 (`ensure_ascii=False`).
* Każda ściana to osobna Group na `inw_ściany_wew/zew`, posadzka `inw_posadzka`, strop `inw_strop`, gniazdka/łączniki to instancje komponentów na `inw_gniazdka_łączniki` — przełączaj widoczność tagami.

## 6. Kontrakt `scene.json` (czego oczekuje importer)

```json
{
  "meta": {"version":"1.0","unit":"cm","source_file":"rzut_parteru.pdf","scale":"1:50"},
  "elements": [{
    "id":"Wall_Ext_Exst_01","tag":"inw_ściany_zew","group_name":"Wall_Ext_Exst_01",
    "z_base":0.0,"extrude_height":260.0,
    "outer_polygon":[[0.0,0.0],[500.0,0.0],[500.0,25.0],[0.0,25.0]],
    "holes":[]
  }],
  "components": [{
    "id":"E_G_230V_1X_001","tag":"inw_gniazdka_łączniki","component_name":"E_G_230V_1X",
    "position":[150.0,80.0,30.0],"rotation_deg":90.0,"wall_offset_cm":0.05
  }]
}
```

Nadproża/parapety dziedziczą tag ściany, posadzka/strop dzielą poligon posadzki, komponenty sortowane po `id`.

## 7. Rozwiązywanie problemów

| Objaw | Przyczyna | Fix |
|---|---|---|
| `0 elements` mimo geometrii w PDF | Export `Microsoft Print to PDF` — brak OCG | Re-export `DWG To PDF.pc3` z **Include layer information** ON |
| `UNLAYERED: N polys` | Warstwy nie znalezione | Jak wyżej; sprawdź Layers w Adobe Reader |
| `0 komponentów` z DXF | `INSERT` nie na `E-GNIAZDA-EXST`/`E-LACZNIKI-EXST` lub blok `*U` | Popraw warstwę w CAD (`LAYER` → `E-GNIAZDA-EXST`), nazwa bloku bez `*` |
| `Brak pliku komponentu: ...skp` w Ruby Console | Brak `.skp` w `sketchup/pdf2sketchup/components/` | Skopiuj/skonwertuj komponenty o nazwach jak bloki (`E_G_230V_1X.skp`), sprawdź oś (rozdz. 1b.4) |
| Komponent wbity w ścianę / wisi w powietrzu | Zła oś komponentu | `Change Axes` w SKP: origin w tylnej płaszczyźnie, `Y` na zewnątrz (rozdz. 1b.4) |
| Zła wysokość gniazdek (`30` zamiast `45`) | Brak atrybutu `H/WYSOKOSC/Z/HP` na `INSERT` | Dodaj `ATTDEF` do bloku i `ATTRIB` na instancji (`EATTEDIT`), lub popraw `default_height` w `config.yaml` |
| Solid cube / brak ścian mimo filtrów | Ramka arkusza `Rect(14,32)` na `A-WALL-OPEN-WIND` | Filtr `src/extractor/pdf_extractor.py:117` `Rect≈page ±15pt` i `area>0.80/0.85*page` → `[warn] Ignored page-border ...` |
| `Ignored huge opening ... >60% wall` | Otwór = cały arkusz | Filtr `src/geometry/opening_solver.py:83` `>60% wall` — usuń obrys arkusza z warstwy drzwi/okien |
| Solid zamiast ramki 20 cm przy offset double-line | Pipeline unionował `outer+inner` | `src/geometry/wall_frame.py:7` `frame = outer−inner` → `Auto frame: outer ... contains 1 inner ...` |
| Walls with gaps / no holes | Otwarte polilinie | `PEDIT → Close` lub `RECTANGLE` |
| `inw_�ciany` w konsoli | Codepage `cp1250` | `chcp 65001` lub PowerShell 7+; JSON jest UTF-8 OK |

## 8. Testy i demo (bez DWG)

```bat
pytest -q
pytest -v
pytest tests/test_dxf_extractor.py -v
python -c "from src.config import AppConfig; print(AppConfig.from_yaml('config.yaml').model_dump())"
```

`tests/test_extractor.py:35` mockuje `Page.get_drawings` dla OCG; `tests/test_dxf_extractor.py:17` mockuje `ezdxf` `INSERT` z `INSUNITS` i atrybutami `H/WYSOKOSC`; `output/demo_scene.json` (via `src/geometry/opening_solver.py:61`) pokazuje sample 1000×800 cm box + eletryka.

## 9. Struktura repo

```
AutoSKP/
├── pyproject.toml       # hatchling, python >=3.13,<3.14, scripts pdf2skp -> src.cli:app, pdf2skp-gui -> src.gui:main, deps ezdxf>=1.3.0
├── config.yaml          # wall_height etc., layer→tag (inw_ściany_wew/zew, inw_posadzka/strop, inw_gniazdka_łączniki)
├── config.example.json  # przykładowa konfiguracja (trackowana)
├── gui_config.json      # pamięć GUI (obok exe, gitignored)
├── cli.py               # shim for python -m
├── src/                 # pipeline
│   ├── gui.py           # GUI Tkinter PL (Skala 1:__| Wys. okna 150 → head 240, DXF opcjonalnie)
│   ├── cli.py (--window-height, --dxf, process-dxf), config.py (find_and_load, domyślne inw_*), models/scene.py (elements+components), extractor/pdf_extractor.py (filtr ramki), extractor/dxf_extractor.py (INSUNITS+INSERT+ATTRIB), extractor/dxf_geometry.py (geometria ścian z DXF), geometry/wall_frame.py, geometry/opening_solver.py (filtr huge), exporter/json_exporter.py, exporter/skp_exporter.py (headless)
│   ├── sketchup/headless_import.rb
│   └── ...
├── sketchup/
│   ├── pdf2sketchup.rb          # RBZ loader
│   ├── pdf2sketchup/main.rb     # importer (inw_ściany_wew/zew, inw_posadzka/strop, inw_gniazdka_łączniki)
│   ├── pdf2sketchup/import_vector_pdf.rb # fasada Rozszerzenia → Importuj DXF (rzut + elektryka) (HtmlDialog wysokości, woła exe process-dxf, czyta JSON)
│   ├── pdf2sketchup/components/ # komponenty elektryki .skp (E_G_*.skp, E_L_*.skp) — oś w tylnej płaszczyźnie (rozdz. 1b.4)
│   ├── pdf2sketchup/exe/pdf2sketchup.exe
│   └── pdf2skp_importer.rb      # legacy shim (nie pakowany do RBZ)
├── dist/
│   ├── pdf2sketchup.rbz        # full ~25 MB (z exe) / light ~10 kB
│   ├── pdf2sketchup-light.rbz
│   ├── pdf2sketchup.exe        # CLI console onefile (~25 MB, ~12 MB z UPX)
│   └── pdf2sketchup-gui.exe    # GUI windowed (~55 MB)
├── tools/
│   ├── build_rbz.py            # pakuje exe do RBZ, warn >10 MB
│   └── build_exe.py            # --gui-only / --cli-only / --upx (strip, upx)
├── tests/               # pytest 23 (border, wall_frame, geometry, cli, dxf_extractor)
└── output/              # scene.json + last.json + warnings.log + wrapper.log (gitignored, oprócz dist/*.rbz)
```

**Uwaga rozmiar:** `pdf2sketchup-gui.exe 55 MB` > limit marketplace `~10 MB`. Dla RBZ użyj **CLI `pdf2sketchup.exe ~25 MB`** (`python tools/build_exe.py --cli-only`), a z `upx` (`--upx` + `upx.exe` w `PATH`) `~12-15 MB`. Najlżejsze: `pyclipper` zamiast `shapely` (~8 MB) lub RBZ light `2 kB` + `exe` obok `Plugins/pdf2sketchup/exe/` (wrapper szuka wielu lokalizacji). Patrz `tools/build_exe.py:12` i `tools/build_rbz.py:12` log `WARN >10 MB`.
