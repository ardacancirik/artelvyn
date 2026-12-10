"""Run ArtCraft apps headless: AniCraft, EffectCraft and VectorCraft draw and animate, Artelvyn stores and checks.

Each job gets a new document of the spec's size. The spec's steps run on it through the app's own CLI, then the
frames are rendered to PNG inside the job folder. Steps are limited to drawing and animation commands
(ArtCraftGeometry checks them); the app's settings, plug-ins and temporary files are confined to the job folder.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image

from .domain import ArtCraftSpec, Finding, QAReport, artcraft_command_allowed
from .errors import ArtelvynError
from .painting import assemble_clip
from .pixels import apply_palette, finish_pixel_art, validate_sprite
from .providers import StepContext, run_local_provider

DOCUMENTS = {"anicraft": "document.anicraft", "effectcraft": "document.ecproj", "vectorcraft": "document.vectorcraft"}


def _environment(directory: Path) -> dict[str, str]:
    """Only what the app needs to start, with its settings, caches and plug-in folders inside the job."""
    sandbox = directory / "artcraft-home"
    sandbox.mkdir(exist_ok=True)
    environment = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "PATH", "NUMBER_OF_PROCESSORS") if key in os.environ}
    for key in ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "TMP", "TEMP", "TMPDIR"):
        environment[key] = str(sandbox)
    environment["VECTORCRAFT_NO_PREFS"] = "1"
    return environment


def _run(cli: Path, arguments: list[str], context: StepContext, app: str, log: str) -> str:
    log_path = context.directory / log
    context.check()
    returncode = run_local_provider([str(cli), *arguments], context, app, _environment(context.directory), log_path)
    output = log_path.read_bytes().decode("utf-8", errors="replace")
    if returncode != 0:
        raise ArtelvynError("PROVIDER_FAILED", f"{app} exited with code {returncode}. {output[-1500:].strip()}")
    return output


def version(cli: Path) -> str:
    result = subprocess.run([str(cli), "--version"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    return (result.stdout or result.stderr).strip().splitlines()[0] if result.returncode == 0 else "unknown"


def commands(cli: Path, app: str, contains: str | None = None) -> list[dict]:
    """The app's command catalogue, limited to the commands an artcraft-render spec may use."""
    result = subprocess.run([str(cli), "commands", *(["--json"] if app in ("effectcraft", "soundcraft") else [])],
                            capture_output=True,
                            timeout=60, stdin=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    if result.returncode != 0:
        raise ArtelvynError("PROVIDER_FAILED", f"{app} could not list its commands")
    listed = json.loads(result.stdout.decode("utf-8"))
    items = listed if isinstance(listed, list) else listed.get("commands", [])
    needle = (contains or "").lower()
    listed = [{"command": item["id"], "label": item.get("label"), "params": item.get("params")}
              for item in items if artcraft_command_allowed(app, item["id"])
              and (not needle or needle in item["id"].lower() or needle in str(item.get("label", "")).lower())]
    if app == "soundcraft":
        # The built-in instruments and effects, with every parameter's range, for track.new, mix.instrument and mix.insert.
        with TemporaryDirectory() as scratch:
            result = subprocess.run([str(cli), "run", "--cmd", "engine.plugins"], capture_output=True, timeout=60,
                                    stdin=subprocess.DEVNULL, cwd=scratch, env=_environment(Path(scratch)),
                                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        line = next((row for row in result.stdout.decode("utf-8").splitlines() if row.startswith("engine.plugins: ")), None)
        for plugin in json.loads(line.split(": ", 1)[1]) if line else []:
            if not needle or needle in plugin["id"] or needle in plugin["name"].lower() or needle in "plugin instrument effect":
                listed.append({"plugin": plugin["id"], "label": plugin["name"], "category": plugin.get("category"),
                               "instrument": plugin.get("instrument", False),
                               "params": [{key: param.get(key) for key in ("id", "min", "max", "default", "unit", "choices")}
                                          for param in plugin.get("params", [])]})
    return listed


def render_frames(spec: ArtCraftSpec, cli: Path, context: StepContext) -> list[Image.Image]:
    geometry, directory = spec.geometry, context.directory
    app, document = geometry.app, DOCUMENTS[geometry.app]
    steps = [step.model_dump(mode="json") for step in geometry.steps]
    frames_dir = directory / "frames-raw"
    frames_dir.mkdir(exist_ok=True)
    script = directory / "artcraft-steps.json"
    if app == "anicraft":
        script.write_text(json.dumps([{"cmd": step["command"], "params": step["params"]} for step in steps]), encoding="utf-8")
        _run(cli, ["new", "--out", document, "--width", str(geometry.width), "--height", str(geometry.height),
                   "--fps", str(geometry.fps)], context, "AniCraft", "artcraft-new.log")
        _run(cli, ["run", document, script.name, "--save", document, "--in-place"], context, "AniCraft", "artcraft-steps.log")
        _run(cli, ["export", document, "--format", "png-sequence", "--out", frames_dir.name, "--from", "1",
                   "--to", str(geometry.frames), "--options", json.dumps({"background": False})],
             context, "AniCraft", "artcraft-render.log")
    elif app == "effectcraft":
        setup = {"command": "comp.new", "params": {"name": "artelvyn", "width": geometry.width, "height": geometry.height,
                                                   "frameRate": geometry.fps, "duration": geometry.frames / geometry.fps}}
        script.write_text(json.dumps([setup, *steps]), encoding="utf-8")
        _run(cli, ["run", "--commands", script.name, "--empty", "--save-as", document, "--json"], context, "EffectCraft",
             "artcraft-steps.log")
        _run(cli, ["render", "--project", document, "--comp", "artelvyn", "--format", "png", "--channels", "rgba",
                   "--out", f"{frames_dir.name}/frame.png"], context, "EffectCraft", "artcraft-render.log")
    else:
        setup = {"command": "file.new", "params": {"width": geometry.width, "height": geometry.height, "units": "Pixels"}}
        script.write_text(json.dumps([setup, *steps]), encoding="utf-8")
        _run(cli, ["--safe-mode", "run", "--commands", script.name, "--export", f"{frames_dir.name}/frame.png",
                   "--width", str(geometry.width), "--background", "transparent", "--export", document],
             context, "VectorCraft", "artcraft-steps.log")
    files = sorted(frames_dir.glob("*.png"))[:geometry.frames]
    if len(files) != geometry.frames:
        raise ArtelvynError("PROVIDER_FAILED", f"{app} rendered {len(files)} of {geometry.frames} frames")
    frames = []
    for path in files:
        with Image.open(path) as image:
            frame = image.convert("RGBA")
        if frame.size != (geometry.width, geometry.height):
            frame = frame.resize((geometry.width, geometry.height), Image.Resampling.LANCZOS)
        frames.append(frame)
    return frames


def to_pixel_art(frame: Image.Image, width: int, palette: tuple[str, ...], outline: str | None) -> Image.Image:
    """Snap the render to the style palette, then give each output pixel its block's most common colour.

    Voting instead of averaging keeps flat fills flat: anti-aliased edges are a minority in each block, so they
    never turn into off-hue in-between colours. A pixel is opaque when most of its block is."""
    height = max(1, round(frame.height * width / frame.width))
    source = np.asarray(frame).copy()
    opaque = source[..., 3] >= 128
    source[..., 3] = np.where(opaque, 255, 0)
    snapped = np.asarray(apply_palette(source, palette).convert("RGBA"))
    codes = (snapped[..., 0].astype(np.int64) << 16) | (snapped[..., 1].astype(np.int64) << 8) | snapped[..., 2]
    rows = np.linspace(0, frame.height, height + 1).round().astype(int)
    columns = np.linspace(0, frame.width, width + 1).round().astype(int)
    result = np.zeros((height, width, 4), dtype=np.uint8)
    for y in range(height):
        for x in range(width):
            block = opaque[rows[y]:rows[y + 1], columns[x]:columns[x + 1]]
            if block.size == 0 or block.mean() < 0.5:
                continue
            values, counts = np.unique(codes[rows[y]:rows[y + 1], columns[x]:columns[x + 1]][block], return_counts=True)
            code = int(values[counts.argmax()])
            result[y, x] = (code >> 16 & 255, code >> 8 & 255, code & 255, 255)
    return finish_pixel_art(Image.fromarray(result, "RGBA"), palette, outline)


def build_clip(spec: ArtCraftSpec, frames: list[Image.Image], palette: tuple[str, ...] | None, outline: str | None):
    geometry = spec.geometry
    if geometry.pixel_px is not None:
        assert palette is not None
        frames = [to_pixel_art(frame, geometry.pixel_px, palette, outline) for frame in frames]
    width, height = frames[0].size
    pivot = geometry.pivot or (width / 2, float(height))
    duration = max(4, round(1000 / geometry.fps))
    return assemble_clip(frames, [duration] * len(frames), [spec.markers.get(index, ()) for index in range(len(frames))],
                         pivot, geometry.pixels_per_unit, geometry.direction, geometry.loop)


def validate_clip(spec: ArtCraftSpec, clip, palette: tuple[str, ...] | None) -> QAReport:
    findings = []
    if all(cel.getbbox() is None for cel in clip.cels):
        findings.append(Finding(code="EMPTY_RENDER", severity="error", message="Every rendered frame is transparent"))
    if spec.geometry.pixel_px is not None and palette:
        for index, cel in enumerate(clip.cels):
            if cel.getbbox() is None:
                continue
            for issue in validate_sprite(cel, cel.size, palette).findings:
                if issue.severity == "error":
                    findings.append(issue.model_copy(update={"message": f"Frame {index}: {issue.message}"}))
    return QAReport(passed=not findings, findings=tuple(findings))
