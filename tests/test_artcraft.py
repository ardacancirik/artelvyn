import json
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest
from PIL import Image, ImageDraw
from pydantic import TypeAdapter, ValidationError

from artelvyn.artcraft import to_pixel_art
from artelvyn.config import find_artcraft
from artelvyn.domain import ArtCraftGeometry, AssetSpec, JobSubmission, ProjectConfig, StyleProfile
from artelvyn.pixels import rgb
from artelvyn.studio import Studio
from artelvyn.worker import Worker

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
STYLE = StyleProfile.model_validate_json((EXAMPLES / "arcane-style.json").read_bytes())


def geometry(app="anicraft", **step):
    return ArtCraftGeometry(app=app, width=64, height=64, steps=[step])


def test_artcraft_steps_are_limited_to_drawing_and_animation():
    assert geometry(command="draw.ellipse", params={"x": 1, "y": 1, "w": 4, "h": 4})
    assert geometry("effectcraft", command="prop.addKey", params={"layer": "ring", "path": "transform/scale", "time": 0})
    for app, command in (("anicraft", "file.open"), ("anicraft", "swatch.import"), ("anicraft", "plugin.install"),
                         ("anicraft", "macro.run"), ("effectcraft", "script.run"), ("vectorcraft", "document.save"),
                         ("vectorcraft", "app.quit"), ("effectcraft", "keys.rpfCameraImport")):
        with pytest.raises(ValidationError, match="not an allowed"):
            geometry(app, command=command)
    for params in ({"path": "C:/Windows/win.ini"}, {"path": "../secret.png"}, {"nested": [{"file": "x"}]},
                   {"dataBase64": "AAAA"}, {"expression": "time*2"}):
        with pytest.raises(ValidationError, match="may not name files or code"):
            geometry("effectcraft", command="prop.set", params=params)
    with pytest.raises(ValidationError, match="one still frame"):
        ArtCraftGeometry(app="vectorcraft", width=64, height=64, frames=2, steps=[{"command": "shape.ellipse"}])
    for name in ("artcraft-slime.json", "artcraft-arcane-burst.json", "artcraft-potion.json"):
        assert TypeAdapter(AssetSpec).validate_json((EXAMPLES / name).read_bytes()).kind == "artcraft-render"


def test_pixel_conversion_votes_flat_palette_colours():
    palette = ("#120B1A", "#2A9E6A", "#46E89A", "#B8FFD9")
    image = Image.new("RGBA", (128, 128))
    # Anti-aliased drawing: a soft edge full of in-between colours around a flat green disc.
    painter = ImageDraw.Draw(image)
    painter.ellipse((20, 20, 108, 108), fill=(42, 158, 106, 255), outline=(18, 11, 26, 255), width=4)
    image = image.resize((64, 64), Image.Resampling.LANCZOS).resize((128, 128), Image.Resampling.BILINEAR)
    sprite = np.asarray(to_pixel_art(image, 32, palette, None))
    assert sprite.shape == (32, 32, 4) and set(np.unique(sprite[..., 3])) <= {0, 255}
    colours = {tuple(int(v) for v in pixel[:3]) for pixel in sprite.reshape(-1, 4) if pixel[3]}
    assert colours <= {rgb(token) for token in palette}
    assert tuple(sprite[16, 16, :3]) == rgb("#2A9E6A")


@pytest.mark.skipif(find_artcraft(None, "anicraft") is None, reason="ArtCraft AniCraft is not installed")
def test_anicraft_job_renders_a_pixel_art_sheet(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    (game / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    studio = Studio(tmp_path / "home")
    studio.register_project(game, ProjectConfig(project_id="medieval-strategy", destinations={"generated": "generated"}))
    studio.add_style(STYLE)
    spec = TypeAdapter(AssetSpec).validate_json((EXAMPLES / "artcraft-slime.json").read_bytes())
    job = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
    assert Worker(studio).serve(once=True) == 1
    assert studio.status(job.job_id).state == "succeeded", studio.status(job.job_id).error
    _, manifest = studio.manifest_for_job(job.job_id)
    assert manifest.qa.passed, manifest.qa
    assert manifest.provenance.provider == "artcraft-anicraft"
    sheet = next(item for item in manifest.artifacts if item.role == "sprite-sheet")
    assert len(sheet.atlas.frames) == spec.geometry.frames and sheet.atlas.cel.width == spec.geometry.pixel_px
    assert any(item.role == "scene" and item.path.endswith(".anicraft") for item in manifest.artifacts)
    with Image.open(BytesIO(studio.blobs.read("medieval-strategy", sheet.sha256))) as image:
        pixels = np.asarray(image.convert("RGBA")).reshape(-1, 4)
    palette = {rgb(token) for token in STYLE.defaults.palette}
    assert {tuple(int(v) for v in pixel[:3]) for pixel in pixels if pixel[3]} <= palette
    assert json.loads(studio.blobs.read("medieval-strategy", next(
        item for item in manifest.artifacts if item.role == "animation-timing").sha256))["loop"] is True
