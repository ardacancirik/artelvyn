from uuid import uuid4

import numpy as np
import pytest
from PIL import Image, ImageDraw
from pydantic import ValidationError

from artelvyn.domain import (
    ApplyExportRequest, Art, AssetRevision, ExportRequest, Generation, JobSubmission, OutputSpec, ProjectConfig, ReviewRequest,
    SpriteGeometry, SpriteSpec, StructureTransitionSpec, StyleProfile,
)
from artelvyn.errors import ArtelvynError
from artelvyn.pixels import png_bytes, read_png
from artelvyn.studio import Studio
from artelvyn.worker import Worker

PALETTE = ("#2B2B31", "#6E6A63", "#A39A8A", "#7A4B2A", "#C9B37E")


def test_structure_transitions_keep_endpoints_palette_and_approvals(tmp_path):
    project = "transition-game"
    game = tmp_path / "game"
    game.mkdir()
    (game / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    studio = Studio(tmp_path / "studio")
    studio.register_project(game, ProjectConfig(project_id=project, destinations={"generated": "generated"}))
    studio.add_style(StyleProfile(project_id=project, style_id="original", version="1.0.0", defaults=Art(palette=PALETTE)))
    worker = Worker(studio)
    common = dict(project_id=project, style_id="original", description="Original technical fixture")

    def publish(spec, approve=True):
        job = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
        assert worker.serve(once=True) == 1
        value, manifest = studio.manifest_for_job(job.job_id)
        if approve:
            studio.review(project, ReviewRequest(manifest_digest=value, decision="approved"))
        return value, manifest

    def state(name, draw, pivot=(32, 60)):
        image = Image.new("RGBA", (64, 64))
        draw(ImageDraw.Draw(image))
        studio.register_reference_bytes(project, name, png_bytes(image), "Original fixture")
        geometry = SpriteGeometry(native_px=(64, 64), facing="se", pivot=pivot, anchor=pivot)
        return publish(SpriteSpec(kind="pixel-sprite", asset_id=name, name=name, geometry=geometry, **common,
                                  generation=Generation(recipe="pixel-restore", init_image=name)))

    def foundation(draw):
        draw.rectangle((14, 52, 49, 59), fill=PALETTE[1])

    def tower(draw):
        draw.rectangle((14, 52, 49, 59), fill=PALETTE[1])
        draw.rectangle((20, 12, 43, 51), fill=PALETTE[2])
        draw.polygon(((16, 13), (32, 3), (47, 13)), fill=PALETTE[3])

    start_digest, start = state("foundation", foundation)
    end_digest, end = state("tower", tower)
    transition = StructureTransitionSpec(kind="structure-transition", asset_id="raise-tower", name="Raise tower", **common,
                                         start=AssetRevision(asset_id="foundation", revision=1),
                                         end=AssetRevision(asset_id="tower", revision=1), frame_count=6, frame_ms=80, hold_ms=120,
                                         output=OutputSpec(target="godot"))

    def sprite(manifest):
        artifact = next(item for item in manifest.artifacts if item.role == "sprite")
        return read_png(studio.blobs.read(project, artifact.sha256))

    for style in ("build-up", "collapse", "dither"):
        value, manifest = publish(transition.model_copy(update={"asset_id": f"tower-{style}", "style": style}), approve=False)
        assert manifest.qa.passed, (style, manifest.qa.findings)
        by_path = {item.path: item for item in manifest.artifacts}
        sheet = by_path["animation.png"].atlas
        assert sheet is not None and not sheet.loop and len(sheet.frames) == 6
        assert [frame.duration_ms for frame in sheet.frames] == [200, 80, 80, 80, 80, 200]
        assert sheet.frames[0].events == ("transition-start",) and sheet.frames[-1].events == ("transition-complete",)
        assert sheet.frames[0].source_manifest == start_digest and sheet.frames[-1].source_manifest == end_digest
        with read_png(studio.blobs.read(project, by_path["animation.png"].sha256)) as atlas, sprite(start) as first, sprite(end) as last:
            cels = [atlas.crop((f.x, f.y, f.x + 64, f.y + 64)) for f in sheet.frames]
            assert cels[0].tobytes() == first.tobytes() and cels[-1].tobytes() == last.tobytes()
            middle = np.asarray(cels[3])
            assert middle.tobytes() not in (np.asarray(first).tobytes(), np.asarray(last).tobytes())
            assert set(np.unique(middle[..., 3]).tolist()) <= {0, 255}
            colors = {"#%02X%02X%02X" % tuple(pixel[:3]) for pixel in middle.reshape(-1, 4) if pixel[3]}
            assert colors <= set(PALETTE)
        if style == "build-up":
            visible = [np.count_nonzero(np.asarray(cel)[..., 3]) for cel in cels]
            assert visible == sorted(visible)
        assert "animation.tscn" in by_path and "frames/frame-005.png" in by_path

    studio.review(project, ReviewRequest(manifest_digest=value, decision="approved"))
    request = ExportRequest(manifest_digest=value, destination="generated")
    plan = studio.plan_export(project, request)
    studio.review(project, ReviewRequest(manifest_digest=end_digest, decision="rejected"))
    with pytest.raises(ArtelvynError, match="Approve"):
        studio.apply_export(project, ApplyExportRequest(**request.model_dump(), plan_digest=plan.digest))

    with pytest.raises(ValidationError, match="two different revisions"):
        transition.model_copy(update={"end": transition.start}).model_validate(
            {**transition.model_dump(), "end": transition.start.model_dump()})
    _, offset = state("offset-tower", tower, pivot=(30, 60))
    with pytest.raises(ArtelvynError, match="same canvas, pivot"):
        studio.resolve(transition.model_copy(update={"end": AssetRevision(asset_id="offset-tower", revision=1)}))


def test_watchtower_transition_example_chains_states():
    from pathlib import Path

    from artelvyn.domain import BatchSubmission
    file = Path(__file__).resolve().parents[1] / "examples" / "watchtower-transitions.json"
    batch = BatchSubmission.model_validate_json(file.read_bytes())
    styles = [item.spec.style for item in batch.items if isinstance(item.spec, StructureTransitionSpec)]
    assert styles == ["build-up", "build-up", "collapse"]
