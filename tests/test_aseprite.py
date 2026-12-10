import json
from uuid import uuid4

import pytest
from PIL import Image, ImageDraw
from pydantic import ValidationError
from typer.testing import CliRunner

from artelvyn.aseprite import parse_sheet_export
from artelvyn.cli import app
from artelvyn.domain import AtlasAnimationSpec, Art, JobSubmission, ProjectConfig, StyleProfile
from artelvyn.errors import ArtelvynError
from artelvyn.pixels import png_bytes, read_png
from artelvyn.studio import Studio
from artelvyn.worker import Worker


def metadata():
    frames = []
    for index, duration in enumerate((70, 110, 130)):
        frames.append({"filename": f"Step {index}", "frame": {"x": index * 5 + 1, "y": 1, "w": 4, "h": 5},
                       "rotated": False, "trimmed": True, "spriteSourceSize": {"x": 2 + index, "y": 6, "w": 4, "h": 5},
                       "sourceSize": {"w": 12, "h": 16}, "duration": duration})
    return {"frames": frames, "meta": {"image": "../never-read.png", "size": {"w": 17, "h": 8},
                                       "frameTags": [{"name": "Step", "from": 0, "to": 2, "direction": "pingpong"},
                                                     {"name": "Reverse", "from": 0, "to": 2, "direction": "reverse"}]}}


def test_aseprite_tag_order_and_hash_export():
    exported = metadata()
    exported["frames"] = {frame["filename"]: frame for frame in exported["frames"]}
    content = json.dumps(exported).encode()
    assert [frame.duration_ms for frame in parse_sheet_export(content, "Reverse", True).frames] == [130, 110, 70]
    assert [frame.duration_ms for frame in parse_sheet_export(content, "Step", True).frames] == [70, 110, 130, 110]
    assert [frame.duration_ms for frame in parse_sheet_export(content, "Step", False).frames] == [70, 110, 130, 110, 70]
    with pytest.raises(ArtelvynError, match="tag listed"):
        parse_sheet_export(content, "Unknown", True)
    exported["frames"]["Step 0"]["rotated"] = True
    with pytest.raises(ArtelvynError, match="unrotated"):
        parse_sheet_export(json.dumps(exported).encode(), "Step", True)


def test_trimmed_atlas_spec_preserves_authored_offsets_timing_and_colors(tmp_path):
    data = tmp_path / "atlas.json"
    data.write_text(json.dumps(metadata()), encoding="utf-8")
    authored = Image.new("RGBA", (17, 8))
    draw = ImageDraw.Draw(authored)
    colors = [(20, 130, 90, 255), (151, 70, 210, 128), (240, 23, 76, 255)]
    for index, color in enumerate(colors):
        start = index * 5 + 1
        draw.rectangle((start, 1, start + 3, 5), fill=color)
    result = CliRunner().invoke(app, ["spec", "from-aseprite", "--file", str(data), "--project", "demo", "--asset-id",
                                      "authored-step", "--name", "Authored step", "--style", "pixel", "--reference-id",
                                      "artist-atlas", "--tag", "Step", "--pivot", "5", "13", "--no-loop", "--json"])
    assert result.exit_code == 0, result.output
    spec = AtlasAnimationSpec.model_validate_json(result.output)
    payload = spec.model_dump(mode="json")
    payload["frames"][0]["offset_px"] = [11, 6]
    with pytest.raises(ValidationError, match="original canvas"):
        AtlasAnimationSpec.model_validate(payload)
    workspace = tmp_path / "game"
    workspace.mkdir()
    studio = Studio(tmp_path / "studio")
    studio.register_project(workspace, ProjectConfig(project_id="demo", destinations={"generated": "generated"}))
    studio.add_style(StyleProfile(project_id="demo", style_id="pixel", version="1.0.0",
                                 defaults=Art(palette=("#14825A", "#F0174C"))))
    registered = studio.register_reference_bytes("demo", "artist-atlas", png_bytes(authored), "Original technical fixture")
    worker = Worker(studio)
    job = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
    assert worker.serve(once=True) == 1
    _, manifest = studio.manifest_for_job(job.job_id)
    assert manifest.resolved_spec.reference == registered
    assert manifest.qa.passed and any(item.code == "PALETTE_REVIEW" for item in manifest.qa.findings)
    artifact = next(item for item in manifest.artifacts if item.role == "sprite-sheet")
    sheet = artifact.atlas
    assert (sheet.cel.width, sheet.cel.height, sheet.cel.pivot_x, sheet.cel.pivot_y) == (12, 16, 5.0, 13.0)
    assert [frame.duration_ms for frame in sheet.frames] == [70, 110, 130, 110, 70]
    assert not sheet.loop and sheet.duration_ms == 490
    with read_png(studio.blobs.read("demo", artifact.sha256)) as atlas:
        for frame, source in zip(sheet.frames, (0, 1, 2, 1, 0), strict=True):
            with atlas.crop((frame.x, frame.y, frame.x + 12, frame.y + 16)) as image:
                assert image.getbbox() == (source + 2, 6, source + 6, 11)
                assert image.getpixel((source + 2, 6)) == colors[source]

    bad = spec.model_copy(update={"atlas_size_px": (18, 8)})
    wrong_size = studio.submit(JobSubmission(request_id=uuid4(), spec=bad))
    assert worker.serve(once=True) == 1
    assert studio.status(wrong_size.job_id).error["code"] == "INVALID_ATLAS"
