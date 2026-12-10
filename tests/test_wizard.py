import json
from pathlib import Path
from uuid import uuid4

from io import BytesIO

import numpy as np
from PIL import Image
import pytest
from pydantic import TypeAdapter, ValidationError

from artelvyn.config import find_blender
from artelvyn.domain import AssetSpec, JobSubmission, ProjectConfig, ReviewRequest, RigGeometry, StyleProfile
from artelvyn.effects import FIREBALL_CORE, generate_effect, validate_effect
from artelvyn.studio import Studio
from artelvyn.worker import Worker

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
STYLE = StyleProfile.model_validate_json((EXAMPLES / "arcane-style.json").read_bytes())


def example(name):
    return TypeAdapter(AssetSpec).validate_json((EXAMPLES / name).read_bytes())


def test_robed_outfit_rules_keep_existing_rig_digests():
    assert RigGeometry().model_dump() == RigGeometry.model_validate(RigGeometry().model_dump()).model_dump()
    assert "outfit" not in RigGeometry().model_dump() and "held" not in RigGeometry().model_dump()
    robed = RigGeometry(outfit="robed", held="staff")
    assert robed.model_dump()["outfit"] == "robed" and robed.model_dump()["held"] == "staff"
    with pytest.raises(ValidationError, match="robed and hooded outfits"):
        RigGeometry(held="staff")
    for name in ("wizard-rig.json", "wizard-cast-sprites.json", "fireball.json", "fire-burst.json"):
        assert example(name).style_id == "arcane"


def test_fireball_and_impact_effects_stay_in_palette():
    palette = STYLE.defaults.palette
    ball = example("fireball.json")
    clip = generate_effect(ball, palette, 11, lambda: None)
    assert validate_effect(clip, palette, lambda: None).passed
    assert clip.sheet.cel.pivot_x == ball.geometry.sprite_px * FIREBALL_CORE and clip.sheet.loop
    hottest = ball.swatches[-1].lstrip("#").lower()
    for cel in clip.cels:
        # The core burns at the hottest swatch, just ahead of the pivot, in every frame.
        x, y = round(clip.sheet.cel.pivot_x), round(clip.sheet.cel.pivot_y)
        assert cel.getpixel((x, y))[:3] == tuple(bytes.fromhex(hottest)) and cel.getbbox()[0] < x - ball.geometry.sprite_px * 0.4

    burst = example("fire-burst.json")
    impact = generate_effect(burst, palette, 12, lambda: None)
    assert validate_effect(impact, palette, lambda: None).passed and not impact.sheet.loop
    areas = [int((np.asarray(cel)[..., 3] > 0).sum()) for cel in impact.cels]
    assert areas[0] < max(areas) and areas[-1] < max(areas) / 4
    assert impact.sheet.frames[1].events == ("impact",)


@pytest.mark.skipif(find_blender(None) is None, reason="Blender is not installed")
def test_wizard_casts_toward_east_with_a_planted_staff(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    (game / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    studio = Studio(tmp_path / "home")
    studio.register_project(game, ProjectConfig(project_id="medieval-strategy", destinations={"generated": "generated"}))
    studio.add_style(STYLE)
    worker = Worker(studio)

    def run(spec):
        job = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
        assert worker.serve(once=True) == 1
        assert studio.status(job.job_id).state == "succeeded", studio.status(job.job_id).error
        value, manifest = studio.manifest_for_job(job.job_id)
        assert manifest.qa.passed, manifest.qa
        studio.review("medieval-strategy", ReviewRequest(manifest_digest=value, decision="approved"))
        return manifest

    rig = example("wizard-rig.json")
    run(rig.model_copy(update={"geometry": rig.geometry.model_copy(update={"directions": ("e",), "clips": ("cast",)})}))
    cast = run(example("wizard-cast-sprites.json"))
    track = json.loads(studio.blobs.read("medieval-strategy", next(
        item for item in cast.artifacts if item.role == "animation-attachments").sha256))
    sheet = next(item for item in cast.artifacts if item.role == "sprite-sheet").atlas
    release = next(index for index, frame in enumerate(sheet.frames) if "release-spell" in frame.events)
    pivot = track["cel"]["pivot_x"]
    rest, thrown = track["frames"][0]["points_px"], track["frames"][release]["points_px"]
    # Facing east, the throwing hand reaches to screen right of the body while the staff hand barely moves.
    assert thrown["left-hand"][0] > pivot + 8
    assert abs(thrown["right-hand"][1] - rest["right-hand"][1]) < sheet.cel.height * 0.15


def test_hooded_caster_rules_and_examples():
    mage = example("shadow-mage-rig.json")
    assert (mage.geometry.outfit, mage.geometry.held, mage.geometry.offhand) == ("hooded", "staff", "orb")
    assert "offhand" not in RigGeometry(outfit="hooded").model_dump()
    with pytest.raises(ValidationError, match="robed and hooded outfits"):
        RigGeometry(offhand="orb")
    for name in ("shadow-mage-cast-sprites.json", "void-bolt.json", "void-burst.json"):
        assert example(name).style_id == "arcane"


def test_pixel_art_finish_outlines_and_removes_noise():
    from PIL import Image

    from artelvyn.pixels import finish_pixel_art, rgb

    palette = ("#120B1A", "#3A2152", "#5B2D86", "#B57BE8")
    image = Image.new("RGBA", (12, 12))
    for x in range(3, 9):
        for y in range(3, 9):
            image.putpixel((x, y), (*rgb("#5B2D86"), 255))
    image.putpixel((5, 5), (*rgb("#B57BE8"), 255))   # a one-pixel speck inside a flat area
    image.putpixel((0, 11), (*rgb("#B57BE8"), 255))  # a stray pixel outside the silhouette
    plain = finish_pixel_art(image, palette, None)
    assert plain.getpixel((5, 5))[:3] == rgb("#5B2D86") and plain.getpixel((0, 11))[3] == 0
    outlined = np.asarray(finish_pixel_art(image, palette, "selective"))
    ring = [(2, y) for y in range(3, 9)] + [(x, 2) for x in range(3, 9)]
    assert all(outlined[y, x, 3] == 255 for x, y in ring)
    # The line is a darker swatch of the robe it touches, and every pixel stays in the palette.
    assert tuple(outlined[2, 5, :3]) in {rgb("#120B1A"), rgb("#3A2152")}
    colours = {tuple(pixel[:3]) for pixel in outlined.reshape(-1, 4) if pixel[3]}
    assert colours <= {rgb(token) for token in palette}
    assert outlined[2, 2, 3] == 0  # corners stay open, so silhouettes keep their rounded read


def test_painted_sprite_is_composed_from_pixel_keys(tmp_path):
    from artelvyn.domain import PaintedGeometry

    base = {"width": 8, "height": 8, "pivot": [4, 7], "legend": {"a": "#3A2152", "o": "#120B1A"}, "outline": "o",
            "layers": [{"name": "dot", "x": 3, "y": 3, "rows": ["aa", "aa"]}],
            "frames": [{"layers": [{"layer": "dot"}]}, {"layers": [{"layer": "dot", "dx": 1, "swap": {"a": "o"}}]}]}
    for change, message in (({"layers": [{"name": "dot", "rows": ["aa", "a"]}]}, "same length"),
                            ({"layers": [{"name": "dot", "rows": ["ab"]}]}, "not in the legend"),
                            ({"frames": [{"layers": [{"layer": "ghost"}]}]}, "unknown layer")):
        with pytest.raises(ValidationError, match=message):
            PaintedGeometry.model_validate({**base, **change})

    game = tmp_path / "game"
    game.mkdir()
    (game / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    studio = Studio(tmp_path / "home")
    studio.register_project(game, ProjectConfig(project_id="medieval-strategy", destinations={"generated": "generated"}))
    studio.add_style(STYLE)
    worker = Worker(studio)
    cast = example("hooded-mage-cast.json")
    job = studio.submit(JobSubmission(request_id=uuid4(), spec=cast))
    assert worker.serve(once=True) == 1
    assert studio.status(job.job_id).state == "succeeded", studio.status(job.job_id).error
    _, manifest = studio.manifest_for_job(job.job_id)
    assert manifest.qa.passed, manifest.qa
    sheet = next(item for item in manifest.artifacts if item.role == "sprite-sheet").atlas
    assert not sheet.loop and len(sheet.frames) == len(cast.geometry.frames)
    assert any("release-spell" in frame.events for frame in sheet.frames)
    # Every visible pixel is one of the legend colours: nothing is filtered, shaded or resampled.
    legend = {tuple(bytes.fromhex(value[1:])) for value in cast.geometry.legend.values()}
    with Image.open(BytesIO(studio.blobs.read("medieval-strategy", next(
            item for item in manifest.artifacts if item.role == "sprite-sheet").sha256))) as image:
        pixels = np.asarray(image.convert("RGBA")).reshape(-1, 4)
    assert {tuple(int(value) for value in pixel[:3]) for pixel in pixels if pixel[3]} <= legend
    assert set(np.unique(pixels[:, 3])) <= {0, 255}

    off_palette = cast.model_copy(update={"geometry": cast.geometry.model_copy(
        update={"legend": {**cast.geometry.legend, "o": "#010203"}})})
    with pytest.raises(Exception, match="legend color"):
        studio.submit(JobSubmission(request_id=uuid4(), spec=off_palette))


def test_unoutlined_layers_and_instant_preview(tmp_path):
    from fastapi.testclient import TestClient

    from artelvyn.api import create_app, create_grant
    from artelvyn.domain import PaintedGeometry
    from artelvyn.painting import paint_frame

    geometry = PaintedGeometry.model_validate({
        "width": 12, "height": 12, "pivot": [6, 11], "legend": {"a": "#3A2152", "o": "#120B1A", "s": "#24133A"},
        "outline": "o", "layers": [{"name": "shadow", "x": 0, "y": 10, "rows": ["ssssssssssss"], "outlined": False},
                                   {"name": "body", "x": 4, "y": 4, "rows": ["aaaa"] * 4},
                                   {"name": "spark", "x": 10, "y": 1, "rows": ["a"], "outlined": False}],
        "frames": [{"layers": [{"layer": "shadow"}, {"layer": "body"}, {"layer": "spark"}]}]})
    image = paint_frame(geometry, 0)
    assert image.getpixel((3, 5))[:3] == (0x12, 0x0B, 0x1A)  # the figure is outlined
    assert image.getpixel((10, 1))[:3] == (0x3A, 0x21, 0x52) and image.getpixel((10, 0))[3] == 0  # the spark is not
    assert image.getpixel((0, 10))[:3] == (0x24, 0x13, 0x3A)  # the shadow stays behind, unoutlined
    assert "outlined" not in geometry.layers[1].model_dump() and geometry.layers[0].model_dump()["outlined"] is False

    game = tmp_path / "game"
    game.mkdir()
    (game / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    studio = Studio(tmp_path / "home")
    studio.register_project(game, ProjectConfig(project_id="medieval-strategy", destinations={"generated": "generated"}))
    studio.add_style(STYLE)
    token = create_grant(studio, "medieval-strategy", {"generate"})
    client = TestClient(create_app(studio, "admin"))
    body = {"spec": json.loads((EXAMPLES / "hooded-mage-idle.json").read_text()), "frames": "all", "scale": 2}
    response = client.post("/v1/painted/preview", json=body, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200 and response.headers["content-type"] == "image/png"
    with Image.open(BytesIO(response.content)) as preview:
        frames = len(body["spec"]["geometry"]["frames"])
        assert preview.size == ((72 + 2) * frames * 2 - 4, 144)
