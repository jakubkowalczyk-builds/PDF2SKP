from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated, Optional

import typer
from rich.console import Console

# Ensure UTF-8 on Windows cp1250 so Rich help (→) doesn't crash; replace errors
try:
    if sys.stdout.encoding and "utf" not in sys.stdout.encoding.lower():
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from src.config import AppConfig
from src.exporter.json_exporter import export_scene
from src.exporter.skp_exporter import export_skp, find_sketchup_exe
from src.extractor.pdf_extractor import extract_layers
from src.geometry.opening_solver import solve
from src.models.scene import Meta, Scene

app = typer.Typer(
    name="pdf2skp",
    help="Deterministic CAD-PDF → scene.json pipeline (page 1, cm).",
    add_completion=False,
)
console = Console()


def _load_config(config_path: Optional[Path]) -> AppConfig:
    if config_path is not None:
        return AppConfig.from_yaml(config_path)
    # robust: obok exe, cwd, repo root — zawsze ma domyslne inw-ściany-*
    return AppConfig.find_and_load()


@app.command("process")
def process(
    input_pdf: Annotated[Path, typer.Argument(help="Input vector PDF (page 1)")],
    output: Annotated[Path, typer.Option("--output", "-o", help="Output scene.json path")] = Path("./output/scene.json"),
    scale: Annotated[Optional[str], typer.Option("--scale", help="Drawing scale, e.g. 1:50 or 50")] = None,
    wall_height: Annotated[Optional[float], typer.Option("--wall-height", help="Wall height cm")] = None,
    door_height: Annotated[Optional[float], typer.Option("--door-height", help="Door height cm")] = None,
    sill_height: Annotated[Optional[float], typer.Option("--sill-height", help="Window sill height cm")] = None,
    lintel_z: Annotated[Optional[float], typer.Option("--lintel-z", help="Window lintel Z cm (head = sill+win_h)")] = None,
    window_height: Annotated[Optional[float], typer.Option("--window-height", help="Wys. otworu okna cm (win_h = head-parapet, np. 150; nadproze = parapet+win_h)")] = None,
    slab_thickness: Annotated[Optional[float], typer.Option("--slab-thickness", help="Slab thickness cm")] = None,
    config: Annotated[Optional[Path], typer.Option("--config", "-c", help="YAML config path")] = None,
    dxf: Annotated[Optional[Path], typer.Option("--dxf", help="DXF z blokami elektryki (E-GNIAZDA-EXST/E-LACZNIKI-EXST)")] = None,
    output_skp: Annotated[Optional[Path], typer.Option("--output-skp", help="Bezposredni zapis .skp (Option A headless, wymaga SketchUp)")] = None,
    sketchup_exe: Annotated[Optional[Path], typer.Option("--sketchup-exe", help="Sciezka do SketchUp.exe (nadpisuje auto-detekcje)")] = None,
) -> None:
    """Run full pipeline: PDF → extract (page1) → solve → scene.json (+ opcjonalnie .skp, + komponenty DXF)."""
    cfg = _load_config(config)
    overrides: dict = {}
    if scale is not None:
        overrides["scale"] = scale
    if wall_height is not None:
        overrides["wall_height"] = wall_height
    if door_height is not None:
        overrides["door_height"] = door_height
    if sill_height is not None:
        overrides["sill_height"] = sill_height
    # window-height (wzgledny, win_h = head - parapet) przelicza lintel_z = parapet + win_h
    if window_height is not None:
        # uzyj sill z CLI lub z config (po overrides)
        base_sill = sill_height if sill_height is not None else cfg.sill_height
        overrides["lintel_z"] = base_sill + window_height
    elif lintel_z is not None:
        overrides["lintel_z"] = lintel_z
    if slab_thickness is not None:
        overrides["slab_thickness"] = slab_thickness
    cfg = cfg.merged_with_overrides(**overrides)

    if not input_pdf.exists():
        console.print(f"[red]Input PDF not found: {input_pdf}[/red]")
        raise typer.Exit(1)

    console.print(f"[cyan]Extracting page 1[/cyan] {input_pdf} [dim]scale={cfg.scale} cm/pt={cfg.cm_per_pt:.6f}[/dim]")
    layer_polys = extract_layers(input_pdf, cfg)
    if not layer_polys:
        console.print("[yellow]No geometry extracted (empty page or no closed rings)[/yellow]")
    else:
        for lname, polys in sorted(layer_polys.items()):
            console.print(f"  layer [bold]{lname}[/bold]: {len(polys)} polys")

    console.print(f"[cyan]Solving booleans[/cyan] wall_height={cfg.wall_height} door={cfg.door_height} sill={cfg.sill_height} lintel_z={cfg.lintel_z}")
    elements = solve(layer_polys, cfg)
    console.print(f"  -> {len(elements)} elements")

    # Option C warnings (auto frame detection)
    try:
        from src.geometry.opening_solver import _solve_warnings

        if _solve_warnings:
            for w in _solve_warnings:
                console.print(f"[yellow][warn][/yellow] {w}")
            console.print("[dim]Tip: external walls as two offset polylines auto-converted to frame (outer - inner). For solid walls draw separate thick rectangles per segment.[/dim]")
            # also write to output warnings log
            try:
                log_path = output.parent / "warnings.log"
                log_path.parent.mkdir(parents=True, exist_ok=True)
                with log_path.open("w", encoding="utf-8") as lf:
                    for w in _solve_warnings:
                        lf.write(w + "\n")
                console.print(f"[dim]Warnings written to {log_path}[/dim]")
            except Exception:
                pass
    except Exception:
        pass

    # Komponenty elektryki DXF (opcjonalnie)
    components = []
    if dxf is not None:
        if not dxf.exists():
            console.print(f"[red]DXF not found: {dxf}[/red]")
            raise typer.Exit(1)
        try:
            from src.extractor.dxf_extractor import extract_components as extract_dxf_components

            components = extract_dxf_components(dxf, cfg)
            console.print(f"[cyan]DXF elektryka[/cyan] {dxf} -> {len(components)} komponentów (E-GNIAZDA-EXST/E-LACZNIKI-EXST)")
        except Exception as e:
            console.print(f"[yellow]DXF extract błąd: {e}[/yellow]")
            components = []

    # Meta z heurystyką dla Ruby fallback UI.inputbox
    try:
        from src.geometry.opening_solver import _solve_available_layers, _solve_needs_mapping

        avail = _solve_available_layers if isinstance(_solve_available_layers, list) else list(layer_polys.keys())
        needs = bool(_solve_needs_mapping)
    except Exception:
        avail = list(layer_polys.keys())
        needs = False
    scene = Scene(
        meta=Meta(source_file=input_pdf.name, scale=cfg.scale, available_layers=avail, needs_mapping=needs),
        elements=elements,
        components=components,
    )
    out = export_scene(scene, output)
    console.print(f"[green]Wrote[/green] {out}  elements={len(elements)}  needs_mapping={needs}")
    if needs:
        console.print("[yellow]Fallback: heurystyka nie znalazła ścian — wtyczka SketchUp zapyta UI.inputbox (inw_ściany_wew / inw_ściany_zew)[/yellow]")
    # also ensure UTF-8 handling for tags with Polish letters (ś) in console

    # Option A: bezposredni .skp headless (jesli podano --output-skp)
    if output_skp is not None:
        console.print(f"[cyan]Proba zapisu .skp (Option A headless)...[/cyan] {output_skp}")
        ok, msg = export_skp(out, output_skp, sketchup_exe=sketchup_exe)
        if ok:
            console.print(f"[green]SKP zapisano[/green] {msg}")
        else:
            console.print(f"[yellow]SKP nie zapisano (fallback do JSON):[/yellow] {msg}")
            console.print("[dim]Otworz scene.json recznie w SketchUp: Plugins → Importuj scene.json[/dim]")


@app.command("list-layers")
def list_layers(
    input_pdf: Annotated[Path, typer.Argument(help="Input PDF (OCG layers)")],
    config: Annotated[Optional[Path], typer.Option("--config", "-c", help="YAML config path")] = None,
) -> None:
    """Wypisz unikalną listę warstw OCG z PDF (dla HtmlDialog checklist)."""
    import json
    import pymupdf as fitz

    cfg = _load_config(config)
    if not input_pdf.exists():
        console.print(f"[red]Input PDF not found: {input_pdf}[/red]")
        raise typer.Exit(1)
    doc = fitz.open(str(input_pdf))
    try:
        # OCG via get_ocgs + layer_ui_configs + get_drawings layer
        layers_set: set[str] = set()
        try:
            ocgs = doc.get_ocgs()  # type: ignore[attr-defined]
            if isinstance(ocgs, dict):
                for v in ocgs.values():
                    name = v.get("name") if isinstance(v, dict) else str(v)
                    if name and name.strip():
                        layers_set.add(name.strip())
        except Exception:
            pass
        # fallback via layer UI configs (zwraca listę {text: nazwa OCG})
        try:
            for entry in doc.layer_ui_configs() or []:  # type: ignore[attr-defined]
                if isinstance(entry, dict):
                    name = entry.get("text") or entry.get("name")
                    if name and name.strip():
                        layers_set.add(name.strip())
        except Exception:
            pass
        # fallback via drawings
        try:
            page = doc[0]
            for d in page.get_drawings():
                lname = d.get("layer")
                if isinstance(lname, str) and lname.strip():
                    layers_set.add(lname.strip())
                # also oc (klucz moze byc int lub str — normalizuj)
                oc = d.get("oc")
                if oc is not None:
                    try:
                        ocgs2 = doc.get_ocgs()
                        if isinstance(ocgs2, dict):
                            for k in (oc, str(oc), int(oc) if isinstance(oc, str) and oc.isdigit() else None):
                                if k is None:
                                    continue
                                v = ocgs2.get(k)
                                if v is None:
                                    continue
                                name = v.get("name") if isinstance(v, dict) else str(v)
                                if name and name.strip():
                                    layers_set.add(name.strip())
                                break
                    except Exception:
                        pass
        except Exception:
            pass
        layers = sorted(layers_set)
        # Heurystyka podpowiedzi (pre-checked)
        try:
            from src.extractor.layer_resolver import resolve_layers

            mapping, _, _ = resolve_layers(layers, cfg)
            suggested = mapping.get("walls", []) + mapping.get("wall_int", []) + mapping.get("wall_ext", [])
        except Exception:
            suggested = []
        out = {"layers": layers, "suggested_walls": suggested}
        # Print JSON to stdout (for Ruby IO.popen)
        print(json.dumps(out, ensure_ascii=False))
    finally:
        doc.close()


@app.command("extract-dxf")
def extract_dxf(
    input_dxf: Annotated[Path, typer.Argument(help="Input DXF with INSERT blocks (E-GNIAZDA-EXST/E-LACZNIKI-EXST)")],
    output: Annotated[Path, typer.Option("--output", "-o", help="Output JSON path (scene-like with components)")] = Path("./output/dxf_components.json"),
    config: Annotated[Optional[Path], typer.Option("--config", "-c", help="YAML config path")] = None,
) -> None:
    """Extract electrical components from DXF → JSON (components only)."""
    import json

    cfg = _load_config(config)
    if not input_dxf.exists():
        console.print(f"[red]Input DXF not found: {input_dxf}[/red]")
        raise typer.Exit(1)
    try:
        from src.extractor.dxf_extractor import extract_components as extract_dxf_components
        from src.models.scene import ComponentInstance, Meta, Scene

        components = extract_dxf_components(input_dxf, cfg)
        console.print(f"[cyan]DXF elektryka[/cyan] {input_dxf} -> {len(components)} komponentów")
        # Minimal scene with empty elements for reuse in SketchUp importer
        scene = Scene(
            meta=Meta(source_file=input_dxf.name, scale=cfg.scale, available_layers=[], needs_mapping=False),
            elements=[],
            components=components,
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("w", encoding="utf-8") as f:
            json.dump(scene.model_dump(mode="python"), f, ensure_ascii=False, indent=2)
            f.write("\n")
        console.print(f"[green]Wrote[/green] {output}  components={len(components)}")
    except Exception as e:
        console.print(f"[red]DXF extract błąd: {e}[/red]")
        raise typer.Exit(1)


@app.command("process-dxf")
def process_dxf(
    input_dxf: Annotated[Path, typer.Argument(help="Input DXF (ściany A-WALL-* + bloki E-*)")],
    output: Annotated[Path, typer.Option("--output", "-o", help="Output scene.json path")] = Path("./output/scene.json"),
    wall_height: Annotated[Optional[float], typer.Option("--wall-height", help="Wall height cm")] = None,
    door_height: Annotated[Optional[float], typer.Option("--door-height", help="Door height cm")] = None,
    sill_height: Annotated[Optional[float], typer.Option("--sill-height", help="Window sill height cm")] = None,
    lintel_z: Annotated[Optional[float], typer.Option("--lintel-z", help="Window lintel Z cm (head = sill+win_h)")] = None,
    window_height: Annotated[Optional[float], typer.Option("--window-height", help="Wys. otworu okna cm (nadproze = parapet+win_h)")] = None,
    slab_thickness: Annotated[Optional[float], typer.Option("--slab-thickness", help="Slab thickness cm")] = None,
    config: Annotated[Optional[Path], typer.Option("--config", "-c", help="YAML config path")] = None,
) -> None:
    """Pełny import DXF: geometria ścian (A-WALL-*) + bloki elektryki (E-*) → scene.json.

    DXF jest w jednostkach realnych (czytany $INSUNITS → cm), więc skala PDF nie ma
    tu zastosowania — używane są tylko wysokości z config/CLI.
    """
    cfg = _load_config(config)
    overrides: dict = {}
    if wall_height is not None:
        overrides["wall_height"] = wall_height
    if door_height is not None:
        overrides["door_height"] = door_height
    if sill_height is not None:
        overrides["sill_height"] = sill_height
    if window_height is not None:
        base_sill = sill_height if sill_height is not None else cfg.sill_height
        overrides["lintel_z"] = base_sill + window_height
    elif lintel_z is not None:
        overrides["lintel_z"] = lintel_z
    if slab_thickness is not None:
        overrides["slab_thickness"] = slab_thickness
    cfg = cfg.merged_with_overrides(**overrides)

    if not input_dxf.exists():
        console.print(f"[red]Input DXF not found: {input_dxf}[/red]")
        raise typer.Exit(1)

    from src.extractor.dxf_geometry import extract_layers_from_dxf
    from src.extractor.dxf_extractor import extract_components as extract_dxf_components

    console.print(f"[cyan]Extracting DXF geometry[/cyan] {input_dxf}")
    layer_polys = extract_layers_from_dxf(input_dxf, cfg)
    if not layer_polys:
        console.print("[yellow]No geometry extracted from DXF (no closed rings on wall/floor layers)[/yellow]")
    else:
        for lname, polys in sorted(layer_polys.items()):
            console.print(f"  layer [bold]{lname}[/bold]: {len(polys)} polys")

    console.print(f"[cyan]Solving booleans[/cyan] wall_height={cfg.wall_height} door={cfg.door_height} sill={cfg.sill_height} lintel_z={cfg.lintel_z}")
    elements = solve(layer_polys, cfg)
    console.print(f"  -> {len(elements)} elements")

    try:
        from src.geometry.opening_solver import _solve_warnings

        if _solve_warnings:
            for w in _solve_warnings:
                console.print(f"[yellow][warn][/yellow] {w}")
            log_path = output.parent / "warnings.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("w", encoding="utf-8") as lf:
                for w in _solve_warnings:
                    lf.write(w + "\n")
    except Exception:
        pass

    components = []
    try:
        components = extract_dxf_components(input_dxf, cfg)
        console.print(f"[cyan]DXF elektryka[/cyan] {input_dxf} -> {len(components)} komponentów (E-GNIAZDA-EXST/E-LACZNIKI-EXST)")
    except Exception as e:
        console.print(f"[yellow]DXF elektryka błąd: {e}[/yellow]")

    try:
        from src.geometry.opening_solver import _solve_available_layers, _solve_needs_mapping

        avail = _solve_available_layers if isinstance(_solve_available_layers, list) else list(layer_polys.keys())
        needs = bool(_solve_needs_mapping)
    except Exception:
        avail = list(layer_polys.keys())
        needs = False

    scene = Scene(
        meta=Meta(source_file=input_dxf.name, scale=cfg.scale, available_layers=avail, needs_mapping=needs),
        elements=elements,
        components=components,
    )
    out = export_scene(scene, output)
    console.print(f"[green]Wrote[/green] {out}  elements={len(elements)}  components={len(components)}")


@app.callback(invoke_without_command=True)
def main(ctx: typer.Context) -> None:
    if ctx.invoked_subcommand is None:
        console.print(ctx.get_help())


if __name__ == "__main__":
    app()
