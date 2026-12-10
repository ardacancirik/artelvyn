import json
from pathlib import Path
from uuid import uuid4

import numpy as np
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
    with pytest.raises(ValidationError, match="robed outfit"):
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
