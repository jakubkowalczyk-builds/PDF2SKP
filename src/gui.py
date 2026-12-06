# encoding: utf-8
"""Native Tkinter GUI for pdf2sketchup pipeline (PL).

Features:
- PDF wejściowy: Otwórz... + drag-and-drop (windnd / tkinterdnd2 fallback, gracefully disabled if missing)
- Skala: 1: [50]  (wpisujesz 50, 20, 100 → pipeline używa "1:50")
- Wysokości z wartościami domyślnymi z config.yaml (260/210/90/220/20) — edytowalne
- Wynik: Zapisz jako... + auto-otwarcie folderu po sukcesie
- Pamięta ostatnie ścieżki i parametry w gui_config.json obok exe (lub w repo)
- Przycisk Konwertuj → log + warnings.log
- Współdzieli logikę z CLI: extract_layers + solve + export_scene (brak duplikacji)
"""
from __future__ import annotations

import json
import os
import sys
import subprocess
import traceback
from pathlib import Path

# Ensure UTF-8 on Windows cp1250 for console, but GUI is native
try:
    if sys.stdout and sys.stdout.encoding and "utf" not in sys.stdout.encoding.lower():
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

# Pipeline imports (reused, no duplication)
from src.config import AppConfig

# DPI awareness on Windows
try:
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()  # type: ignore[attr-defined]
        except Exception:
            pass
except Exception:
    pass

APP_TITLE = "AutoSKP — PDF2SketchUp"
# CONFIG_YAML szukane robust (obok exe, cwd, repo) — patrz AppConfig.find_and_load()
CONFIG_YAML = Path("config.yaml")
# gui_config next to exe if frozen, otherwise repo root / home fallback
def _gui_config_path() -> Path:
    if getattr(sys, "frozen", False):
        # PyInstaller onefile
        exe_dir = Path(sys.executable).parent
        p = exe_dir / "gui_config.json"
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            return p
        except Exception:
            pass
    # Try repo root (where config.yaml is)
    for cand in [Path.cwd() / "gui_config.json", Path(__file__).resolve().parent.parent / "gui_config.json", Path.home() / ".pdf2sketchup_gui.json"]:
        try:
            cand.parent.mkdir(parents=True, exist_ok=True)
            # Prefer writable
            if cand.exists() or os.access(str(cand.parent), os.W_OK):
                return cand
        except Exception:
            continue
    return Path("gui_config.json")

GUI_CONFIG = _gui_config_path()

DEFAULTS = {
    "input_pdf": "",
    "input_dxf": "",
    "output_json": str(Path("output") / "scene.json"),
    "output_skp": "",
    "save_skp": "0",
    "scale_den": "50",
    "wall_height": "260",
    "door_height": "210",
    "sill_height": "90",
    # Wys. otworu okna (win_h) — nadproze = parapet + win_h (90 + 140-150 = 230-240)
    "window_height": "150",
    "slab_thickness": "20",
}


def _load_defaults_from_yaml() -> dict[str, str]:
    try:
        cfg = AppConfig.find_and_load()
        den = str(cfg.scale_denominator) if cfg.scale else "50"
        # win_h = lintel_z - sill_height (wzgledny, 90 + win_h = head)
        win_h = str(round(cfg.lintel_z - cfg.sill_height, 1)) if cfg.lintel_z and cfg.sill_height else "150"
        return {
            "scale_den": den,
            "wall_height": str(cfg.wall_height),
            "door_height": str(cfg.door_height),
            "sill_height": str(cfg.sill_height),
            "window_height": win_h,
            "slab_thickness": str(cfg.slab_thickness),
        }
    except Exception:
        pass
    return {}


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("780x620")
        self.minsize(740, 580)
        # Load persisted + yaml defaults
        yaml_defs = _load_defaults_from_yaml()
        persisted = self._load_gui_config()
        defs = {**DEFAULTS, **yaml_defs, **persisted}
        # Vars
        self.var_input = tk.StringVar(value=defs.get("input_pdf", ""))
        self.var_dxf = tk.StringVar(value=defs.get("input_dxf", ""))
        self.var_output = tk.StringVar(value=defs.get("output_json", str(Path("output") / "scene.json")))
        self.var_output_skp = tk.StringVar(value=defs.get("output_skp", ""))
        self.var_save_skp = tk.BooleanVar(value=defs.get("save_skp", "0") == "1")
        self.var_scale = tk.StringVar(value=defs.get("scale_den", "50"))
        self.var_wall = tk.StringVar(value=defs.get("wall_height", "260"))
        self.var_door = tk.StringVar(value=defs.get("door_height", "210"))
        self.var_sill = tk.StringVar(value=defs.get("sill_height", "90"))
        self.var_win_h = tk.StringVar(value=defs.get("window_height", "150"))
        self.var_slab = tk.StringVar(value=defs.get("slab_thickness", "20"))
        # Backward compat: jesli stara gui_config ma lintel_z, przelicz na win_h
        if "lintel_z" in defs and "window_height" not in defs:
            try:
                win_h_old = float(defs.get("lintel_z", "220")) - float(defs.get("sill_height", "90"))
                self.var_win_h.set(str(round(win_h_old, 1)))
            except Exception:
                pass
        self._build_ui()
        self._setup_drag_drop()
        # Auto-fill output if empty and input set
        if not self.var_output.get() and self.var_input.get():
            self.var_output.set(str(Path(self.var_input.get()).with_suffix("") .parent / "scene.json"))
        self._log(f"Konfiguracja GUI: {GUI_CONFIG}")
        self._log("Przeciagnij PDF na okno lub uzyj Otworz...  |  Skala wpisz 50 / 20 / 100 (bez '1:')")
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        pad = 8
        frm = ttk.Frame(self, padding=pad)
        frm.pack(fill=tk.BOTH, expand=True)

        # Row 0: PDF wejściowy
        row0 = ttk.Frame(frm)
        row0.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(row0, text="PDF wejściowy:").pack(side=tk.LEFT)
        ent_in = ttk.Entry(row0, textvariable=self.var_input)
        ent_in.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 6))
        ttk.Button(row0, text="Otworz...", command=self.on_open_pdf).pack(side=tk.LEFT)
        ent_in.bind("<FocusOut>", lambda _e: self._persist())

        # Row 0b: DXF elektryka (opcjonalnie)
        row0b = ttk.Frame(frm)
        row0b.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(row0b, text="DXF (opcja):").pack(side=tk.LEFT)
        ent_dxf = ttk.Entry(row0b, textvariable=self.var_dxf)
        ent_dxf.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 6))
        ttk.Button(row0b, text="Otworz...", command=self.on_open_dxf).pack(side=tk.LEFT)
        ent_dxf.bind("<FocusOut>", lambda _e: self._persist())

        # Row 1: Skala
        row1 = ttk.Frame(frm)
        row1.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(row1, text="Skala:  1:").pack(side=tk.LEFT)
        e_scale = ttk.Entry(row1, textvariable=self.var_scale, width=8)
        e_scale.pack(side=tk.LEFT, padx=(4, 12))
        ttk.Label(row1, text="(wpisz 50, 20, 100 ...)").pack(side=tk.LEFT)
        e_scale.bind("<FocusOut>", lambda _e: self._persist())

        # Row heights - two columns
        grid = ttk.Frame(frm)
        grid.pack(fill=tk.X, pady=(0, 6))
        # Use grid for 6 fields
        ttk.Label(grid, text="Wys. scian [cm]:").grid(row=0, column=0, sticky=tk.W, padx=(0, 4), pady=2)
        ttk.Entry(grid, textvariable=self.var_wall, width=10).grid(row=0, column=1, sticky=tk.W, pady=2)
        ttk.Label(grid, text="Wys. drzwi [cm]:").grid(row=0, column=2, sticky=tk.W, padx=(16, 4), pady=2)
        ttk.Entry(grid, textvariable=self.var_door, width=10).grid(row=0, column=3, sticky=tk.W, pady=2)
        ttk.Label(grid, text="Parapet [cm]:").grid(row=1, column=0, sticky=tk.W, padx=(0, 4), pady=2)
        ttk.Entry(grid, textvariable=self.var_sill, width=10).grid(row=1, column=1, sticky=tk.W, pady=2)
        ttk.Label(grid, text="Wys. otworu okna [cm]:").grid(row=1, column=2, sticky=tk.W, padx=(16, 4), pady=2)
        ttk.Entry(grid, textvariable=self.var_win_h, width=10).grid(row=1, column=3, sticky=tk.W, pady=2)
        ttk.Label(grid, text="Strop [cm]:").grid(row=2, column=0, sticky=tk.W, padx=(0, 4), pady=2)
        ttk.Entry(grid, textvariable=self.var_slab, width=10).grid(row=2, column=1, sticky=tk.W, pady=2)
        # bind persist on focus out for all
        for var in [self.var_wall, self.var_door, self.var_sill, self.var_win_h, self.var_slab, self.var_scale]:
            # already bound scale; bind others via trace
            var.trace_add("write", lambda *_: None)  # no-op, persist on convert/close

        # Row output JSON
        row2 = ttk.Frame(frm)
        row2.pack(fill=tk.X, pady=(0, 2))
        ttk.Label(row2, text="Wynik JSON:").pack(side=tk.LEFT)
        ent_out = ttk.Entry(row2, textvariable=self.var_output)
        ent_out.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 6))
        ttk.Button(row2, text="Zapisz jako...", command=self.on_save_json).pack(side=tk.LEFT)
        ent_out.bind("<FocusOut>", lambda _e: self._persist())

        # Row output SKP (Option A headless)
        row2b = ttk.Frame(frm)
        row2b.pack(fill=tk.X, pady=(0, 8))
        chk = ttk.Checkbutton(row2b, text="Zapisz od razu .skp (Option A, wymaga SketchUp)", variable=self.var_save_skp, command=self._on_toggle_skp)
        chk.pack(side=tk.LEFT)
        self.ent_skp = ttk.Entry(row2b, textvariable=self.var_output_skp)
        self.ent_skp.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 6))
        self.btn_skp = ttk.Button(row2b, text="Zapisz jako...", command=self.on_save_skp)
        self.btn_skp.pack(side=tk.LEFT)
        self.ent_skp.bind("<FocusOut>", lambda _e: self._persist())
        self._on_toggle_skp()

        # Buttons row
        row3 = ttk.Frame(frm)
        row3.pack(fill=tk.X, pady=(0, 8))
        self.btn_convert = ttk.Button(row3, text="Konwertuj", command=self.on_convert)
        self.btn_convert.pack(side=tk.LEFT, padx=(0, 8))
        self.btn_open = ttk.Button(row3, text="Otworz folder", command=self.on_open_folder, state=tk.DISABLED)
        self.btn_open.pack(side=tk.LEFT)
        self.progress = ttk.Progressbar(row3, mode="indeterminate")
        self.progress.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(12, 0))

        # Log
        ttk.Label(frm, text="Log:").pack(anchor=tk.W)
        log_frame = ttk.Frame(frm)
        log_frame.pack(fill=tk.BOTH, expand=True)
        self.txt_log = tk.Text(log_frame, height=16, wrap=tk.WORD, state=tk.DISABLED, font=("Consolas", 9))
        scr = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=self.txt_log.yview)
        self.txt_log.configure(yscrollcommand=scr.set)
        self.txt_log.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scr.pack(side=tk.RIGHT, fill=tk.Y)

        # Status
        self.var_status = tk.StringVar(value="Gotowy. Wybierz PDF i kliknij Konwertuj.")
        ttk.Label(frm, textvariable=self.var_status, foreground="#444").pack(anchor=tk.W, pady=(6, 0))

    def _setup_drag_drop(self) -> None:
        # Try windnd (Windows) first, then tkinterdnd2, else no DnD
        try:
            import windnd  # type: ignore

            def _dropped(files):
                # files is list of bytes paths
                try:
                    # windnd gives list of bytes
                    paths = [f.decode("utf-8") if isinstance(f, bytes) else str(f) for f in files]
                    for p in paths:
                        if p.lower().endswith(".pdf"):
                            self.var_input.set(p)
                            self._log(f"Upuszczono PDF: {p}")
                            self._persist()
                            # auto suggest output if empty or default
                            if not self.var_output.get() or "scene.json" in self.var_output.get():
                                sugg = str(Path(p).with_suffix("").parent / "scene.json")
                                # Use input dir + scene.json ? Better output/scene.json if exists else alongside pdf
                                # Suggest alongside input
                                candidate = str(Path(p).parent / "scene.json")
                                self.var_output.set(candidate)
                            break
                        if p.lower().endswith(".dxf"):
                            self.var_dxf.set(p)
                            self._log(f"Upuszczono DXF: {p}")
                            self._persist()
                            break
                    else:
                        self._log(f"Upuszczono pliki, brak PDF/DXF: {paths}")
                except Exception as e:
                    self._log(f"Blad drag-drop: {e}")

            # Hook to the Tk window handle
            try:
                windnd.hook_dropfiles(self, func=_dropped)  # type: ignore[attr-defined]
                self._log("Drag-and-drop wlaczone (windnd).")
            except Exception as e:
                self._log(f"Drag-and-drop (windnd) niedostepne: {e}")
            return
        except Exception:
            pass
        # Try tkinterdnd2
        try:
            from tkinterdnd2 import DND_FILES, TkinterDnD  # type: ignore

            # tkinterdnd2 requires TkinterDnD.Tk as root, but we already use tk.Tk. Try to enable via monkey patch.
            # If root is not TkinterDnD.Tk, we can still try to register drop target if the wrapper is present.
            if hasattr(self, "drop_target_register"):
                self.drop_target_register(DND_FILES)  # type: ignore[attr-defined]
                self.dnd_bind("<<Drop>>", self._on_tkdnd_drop)  # type: ignore[attr-defined]
                self._log("Drag-and-drop wlaczone (tkinterdnd2).")
                return
        except Exception as e:
            self._log(f"Drag-and-drop wylaczone (brak windnd/tkinterdnd2): {e}")
            return
        self._log("Drag-and-drop wylaczone — uzyc Otworz...")

    def _on_tkdnd_drop(self, event):  # type: ignore
        try:
            data = event.data or ""
            # event.data is Tcl string like "{C:/path with spaces.pdf} C:/other.pdf"
            import re

            parts = re.findall(r"\{[^}]+\}|\S+", data)
            paths = [p.strip("{}") for p in parts]
            for p in paths:
                if p.lower().endswith(".pdf"):
                    self.var_input.set(p)
                    self._log(f"Upuszczono PDF: {p}")
                    self._persist()
                    break
                if p.lower().endswith(".dxf"):
                    self.var_dxf.set(p)
                    self._log(f"Upuszczono DXF: {p}")
                    self._persist()
                    break
        except Exception as e:
            self._log(f"Blad DnD: {e}")

    def _log(self, msg: str) -> None:
        self.txt_log.configure(state=tk.NORMAL)
        self.txt_log.insert(tk.END, msg + "\n")
        self.txt_log.see(tk.END)
        self.txt_log.configure(state=tk.DISABLED)
        self.update_idletasks()

    def _load_gui_config(self) -> dict[str, str]:
        try:
            if GUI_CONFIG.exists():
                data = json.loads(GUI_CONFIG.read_text(encoding="utf-8"))
                return {k: str(v) for k, v in data.items()}
        except Exception:
            pass
        return {}

    def _persist(self) -> None:
        try:
            data = {
                "input_pdf": self.var_input.get(),
                "input_dxf": self.var_dxf.get(),
                "output_json": self.var_output.get(),
                "output_skp": self.var_output_skp.get(),
                "save_skp": "1" if self.var_save_skp.get() else "0",
                "scale_den": self.var_scale.get(),
                "wall_height": self.var_wall.get(),
                "door_height": self.var_door.get(),
                "sill_height": self.var_sill.get(),
                "window_height": self.var_win_h.get(),
                "slab_thickness": self.var_slab.get(),
            }
            GUI_CONFIG.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _on_close(self) -> None:
        self._persist()
        self.destroy()

    def on_open_dxf(self) -> None:
        init = str(Path(self.var_dxf.get()).parent) if self.var_dxf.get() else str(Path("input").resolve())
        p = filedialog.askopenfilename(title="Wybierz DXF elektryki (opcjonalnie)", filetypes=[("DXF", "*.dxf"), ("Wszystkie", "*.*")], initialdir=init if Path(init).exists() else str(Path.cwd()))
        if p:
            self.var_dxf.set(p)
            self._log(f"Wybrano DXF: {p}")
            self._persist()

    def on_open_pdf(self) -> None:
        init = str(Path(self.var_input.get()).parent) if self.var_input.get() else str(Path("input").resolve())
        p = filedialog.askopenfilename(title="Wybierz PDF z AutoCAD", filetypes=[("PDF", "*.pdf"), ("Wszystkie", "*.*")], initialdir=init if Path(init).exists() else str(Path.cwd()))
        if p:
            self.var_input.set(p)
            self._log(f"Wybrano PDF: {p}")
            # suggest output if not set
            if not self.var_output.get() or self.var_output.get().strip() == str(Path("output") / "scene.json"):
                sugg = str(Path(p).parent / "scene.json")
                # Prefer output/scene.json if output exists, else alongside pdf
                if not Path(sugg).exists():
                    sugg = str(Path(p).with_name("scene.json"))
                # keep existing if user set custom? For now set to alongside pdf
                # self.var_output.set(sugg)
            self._persist()

    def on_save_json(self) -> None:
        init = str(Path(self.var_output.get()).parent) if self.var_output.get() else str(Path("output").resolve())
        p = filedialog.asksaveasfilename(title="Zapisz scene.json jako", defaultextension=".json", filetypes=[("JSON", "*.json"), ("Wszystkie", "*.*")], initialdir=init if Path(init).exists() else str(Path.cwd()), initialfile=Path(self.var_output.get()).name if self.var_output.get() else "scene.json")
        if p:
            self.var_output.set(p)
            self._log(f"Wybrano zapis: {p}")
            self._persist()

    def _on_toggle_skp(self) -> None:
        state = tk.NORMAL if self.var_save_skp.get() else tk.DISABLED
        try:
            self.ent_skp.configure(state=state)
            self.btn_skp.configure(state=state)
        except Exception:
            pass
        self._persist()

    def on_save_skp(self) -> None:
        init = str(Path(self.var_output_skp.get()).parent) if self.var_output_skp.get() else (str(Path(self.var_output.get()).parent) if self.var_output.get() else str(Path("output").resolve()))
        p = filedialog.asksaveasfilename(title="Zapisz model SketchUp jako", defaultextension=".skp", filetypes=[("SketchUp", "*.skp"), ("Wszystkie", "*.*")], initialdir=init if Path(init).exists() else str(Path.cwd()), initialfile=Path(self.var_output_skp.get()).name if self.var_output_skp.get() else "model.skp")
        if p:
            self.var_output_skp.set(p)
            self._log(f"Wybrano zapis SKP: {p}")
            self._persist()

    def on_open_folder(self) -> None:
        out = Path(self.var_output.get()) if self.var_output.get() else Path("output/scene.json")
        folder = out.parent if out.parent.exists() else Path.cwd()
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(folder))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
            self._log(f"Otwarto folder: {folder}")
        except Exception as e:
            messagebox.showerror("Blad", f"Nie mozna otworzyc folderu: {e}")

    def _validate(self) -> tuple[bool, str]:
        inp = self.var_input.get().strip()
        out = self.var_output.get().strip()
        sd = self.var_scale.get().strip()
        if not inp:
            return False, "Wybierz PDF wejsciowy."
        if not Path(inp).exists():
            return False, f"PDF nie istnieje: {inp}"
        if not out:
            return False, "Wybierz sciezke zapisu JSON."
        try:
            s = int(sd)
            if s <= 0 or s > 10000:
                raise ValueError()
        except Exception:
            return False, f"Skala musi byc liczba >0, np. 50 dla 1:50. Podano: {sd}"
        for name, var in [("Wys. scian", self.var_wall), ("Wys. drzwi", self.var_door), ("Parapet", self.var_sill), ("Wys. okna", self.var_win_h), ("Strop", self.var_slab)]:
            try:
                v = float(var.get().strip())
                if v < 0 or v > 10000:
                    raise ValueError()
            except Exception:
                return False, f"{name} musi byc liczba [cm], np. 260. Podano: {var.get()}"
        return True, ""

    def on_convert(self) -> None:
        ok, msg = self._validate()
        if not ok:
            messagebox.showwarning("Walidacja", msg)
            self._log(f"[blad] {msg}")
            return
        # persist before convert
        self._persist()
        self.btn_convert.configure(state=tk.DISABLED)
        self.var_status.set("Konwertowanie...")
        self.progress.start(10)
        self._log("--- Start ---")
        self.update()
        try:
            # Build config
            sd = int(self.var_scale.get().strip())
            scale = f"1:{sd}"
            wall_h = float(self.var_wall.get().strip())
            door_h = float(self.var_door.get().strip())
            sill_h = float(self.var_sill.get().strip())
            win_h = float(self.var_win_h.get().strip())
            lintel_z = sill_h + win_h  # POTWIERDZONE: parapet + win_h = head (np. 90+150=240)
            slab = float(self.var_slab.get().strip())
            # Load base config.yaml robust (obok exe / repo) — zawsze ma domyslne inw-ściany-*
            try:
                cfg = AppConfig.find_and_load()
            except Exception as e:
                self._log(f"[warn] config.yaml blad: {e} — uzycie domyslnych")
                cfg = AppConfig()
            cfg = cfg.merged_with_overrides(scale=scale, wall_height=wall_h, door_height=door_h, sill_height=sill_h, lintel_z=lintel_z, slab_thickness=slab)
            self._log(f"Parametry: skala={scale} cm/pt={cfg.cm_per_pt:.6f} sciany={wall_h} drzwi={door_h} parapet={sill_h} nadproze={lintel_z} strop={slab}")
            inp = Path(self.var_input.get().strip())
            out = Path(self.var_output.get().strip())
            # Lazy imports to keep GUI snappy
            from src.extractor.pdf_extractor import extract_layers
            from src.geometry.opening_solver import solve
            from src.exporter.json_exporter import export_scene
            from src.models.scene import Meta, Scene

            self._log(f"Odczyt PDF (strona 1): {inp}")
            layer_polys = extract_layers(inp, cfg)
            if not layer_polys:
                self._log("[warn] Brak geometrii na stronie 1 (puste lub brak zamknietych obrysow)")
            else:
                for lname, polys in sorted(layer_polys.items()):
                    self._log(f"  warstwa {lname}: {len(polys)} pol.")
            self._log(f"Booleany: wall_height={wall_h} door={door_h} sill={sill_h} lintel_z={lintel_z}")
            elements = solve(layer_polys, cfg)
            self._log(f" -> {len(elements)} elementow")
            # Warnings (Option C auto frame)
            try:
                from src.geometry.opening_solver import _solve_warnings

                if _solve_warnings:
                    for w in _solve_warnings:
                        self._log(f"[warn] {w}")
                    self._log("Wskazowka: sciany zew. jako dwie polilinie offset auto-przeksztalcone w ramke (zew - wew). Dla pelnych scian rysuj osobne prostokaty.")
            except Exception:
                pass
            # Meta z heurystyką dla Ruby fallback
            try:
                from src.geometry.opening_solver import _solve_available_layers, _solve_needs_mapping

                avail = _solve_available_layers if isinstance(_solve_available_layers, list) else list(layer_polys.keys())
                needs = bool(_solve_needs_mapping)
            except Exception:
                avail = list(layer_polys.keys())
                needs = False
            # Komponenty elektryki DXF (opcjonalnie)
            components = []
            dxf_path = self.var_dxf.get().strip()
            if dxf_path:
                if not Path(dxf_path).exists():
                    self._log(f"[warn] DXF nie istnieje: {dxf_path} — pomijam elektryke")
                else:
                    try:
                        from src.extractor.dxf_extractor import extract_components

                        components = extract_components(Path(dxf_path), cfg)
                        self._log(f"DXF elektryka: {len(components)} komponentow")
                    except Exception as e:
                        self._log(f"[warn] DXF elektryka blad: {e}")
            scene = Scene(meta=Meta(source_file=inp.name, scale=cfg.scale, available_layers=avail, needs_mapping=needs), elements=elements, components=components)
            out.parent.mkdir(parents=True, exist_ok=True)
            export_scene(scene, out)
            self._log(f"Zapisano: {out}  elementow={len(elements)}  komponentow={len(components)}  needs_mapping={needs}")
            if needs:
                self._log("[warn] Fallback: heurystyka nie znalazła ścian — wtyczka zapyta UI.inputbox")
            # warnings.log already written by CLI path? GUI also writes if needed
            try:
                from src.geometry.opening_solver import _solve_warnings

                if _solve_warnings:
                    log_path = out.parent / "warnings.log"
                    with log_path.open("w", encoding="utf-8") as lf:
                        for w in _solve_warnings:
                            lf.write(w + "\n")
                    self._log(f"Ostrzezenia: {log_path}")
            except Exception:
                pass
            # Option A: bezposredni .skp headless jesli zaznaczone
            if self.var_save_skp.get():
                skp_str = self.var_output_skp.get().strip()
                if not skp_str:
                    skp_str = str(out.with_suffix(".skp"))
                    self.var_output_skp.set(skp_str)
                    self._persist()
                skp_path = Path(skp_str)
                self._log(f"Proba zapisu .skp (Option A headless)... {skp_path}")
                try:
                    from src.exporter.skp_exporter import export_skp

                    ok_skp, msg_skp = export_skp(out, skp_path)
                    if ok_skp:
                        self._log(f"[ok] SKP zapisano: {msg_skp}")
                    else:
                        self._log(f"[warn] SKP nie zapisano (fallback JSON): {msg_skp}")
                        self._log("Otworz scene.json recznie: Plugins → Importuj scene.json")
                except Exception as e:
                    self._log(f"[warn] SKP blad importu: {e}")
            self.var_status.set(f"Gotowe — {len(elements)} elementow, {len(components)} komponentow. Zapisano: {out}")
            self.btn_open.configure(state=tk.NORMAL)
            messagebox.showinfo("Sukces", f"Rzut zaimportowany! Utworzono {len(elements)} elementow, {len(components)} komponentow.\n{out}")
            # Auto-open output folder
            self.on_open_folder()
        except Exception as e:
            tb = traceback.format_exc()
            self._log(f"[blad] {e}\n{tb}")
            self.var_status.set(f"Blad: {e}")
            messagebox.showerror("Blad konwersji", f"{e}\n\nSzczegoly w logu.")
        finally:
            self.progress.stop()
            self.btn_convert.configure(state=tk.NORMAL)


def main() -> None:
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
