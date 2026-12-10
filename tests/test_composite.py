from io import BytesIO
from xml.etree.ElementTree import fromstring
from zipfile import ZipFile
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from artelvyn.api import create_app, create_grant
from artelvyn.domain import (
    ApplyExportRequest, Art, CompositeLayout, CompositeSpec, EquipmentLayer, ExportRequest, Generation, JobSubmission, OutputSpec,
    ProjectConfig, ReviewRequest, SpriteSpec, StyleProfile,
)
from artelvyn.errors import ArtelvynError
from artelvyn.openraster import read_openraster
from artelvyn.pixels import png_bytes, read_png
from artelvyn.studio import Studio
from artelvyn.worker import Worker


def test_equipment_keeps_base_pivot_layer_order_and_exact_approvals(tmp_path):
    project = "equipment-game"
    root = tmp_path / "game"
    root.mkdir()
    studio = Studio(tmp_path / "studio")
    studio.register_project(root, ProjectConfig(project_id=project, destinations={"generated": "generated"}))
    palette = ("#336D46", "#6D272C", "#4A91AF")
    studio.add_style(StyleProfile(project_id=project, style_id="original", version="1.0.0", defaults=Art(palette=palette)))
    common = dict(project_id=project, style_id="original", description="Original technical composition")
    worker = Worker(studio)
    sources = []
    for name, color, box in zip(("soldier", "cape", "shield"), palette,
                                ((22, 12, 42, 61), (21, 32, 42, 61), (27, 48, 38, 61)), strict=True):
        image = Image.new("RGBA", (64, 64))
        ImageDraw.Draw(image).rectangle(box, fill=color)
        studio.register_reference_bytes(project, name, png_bytes(image), "Original fixture")
        spec = SpriteSpec(kind="pixel-sprite", asset_id=name, name=name, **common,
                          generation=Generation(recipe="pixel-restore", init_image=name))
        job = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
        assert worker.serve(once=True) == 1
        sha, manifest = studio.manifest_for_job(job.job_id)
        assert manifest.qa.passed
        studio.review(project, ReviewRequest(manifest_digest=sha, decision="approved"))
        sources.append((sha, manifest))

    base, cape, shield = (record[1].asset for record in sources)
    equipped = CompositeSpec(kind="sprite-composite", asset_id="equipped", name="Equipped soldier", **common, base=base,
                             layers=(EquipmentLayer(name="shield", source=shield, offset_px=(7, -12)),
                                     EquipmentLayer(name="cape", source=cape, depth="behind", offset_px=(-8, -4))),
                             output=OutputSpec(editable="openraster"))
    job = studio.submit(JobSubmission(request_id=uuid4(), spec=equipped))
    assert worker.serve(once=True) == 1
    sha, manifest = studio.manifest_for_job(job.job_id)
    assert manifest.qa.passed
    data = {artifact.path: artifact for artifact in manifest.artifacts}
    base_sprite = next(artifact for artifact in sources[0][1].artifacts if artifact.role == "sprite")
    assert data["sprite.png"].sprite == base_sprite.sprite
    layout = CompositeLayout.model_validate_json(studio.blobs.read(project, data["composite.json"].sha256))
    assert [(item.name, item.position_px) for item in layout.layers] == [("cape", (-8, -4)), ("base", (0, 0)), ("shield", (7, -12))]
    editable = studio.blobs.read(project, data["sprite.ora"].sha256)
    with ZipFile(BytesIO(editable)) as archive:
        display = list(fromstring(archive.read("stack.xml")).find("stack"))
        assert [item.attrib["name"] for item in display] == ["shield", "base", "cape"]
        assert all(item.attrib["visibility"] == "visible" for item in display)
    sprite = read_png(studio.blobs.read(project, data["sprite.png"].sha256))
    assert read_openraster(editable).tobytes() == sprite.tobytes()
    with TestClient(create_app(studio, "admin")) as client:
        selection = {"reference": {"manifest_digest": sources[0][0]}, "candidate": {"manifest_digest": sha}}
        endpoint = f"/v1/projects/{project}/assets/compare"
        assert client.post(endpoint, json=selection).status_code == 403
        grant = create_grant(studio, project, {"read"})
        stats = client.post(endpoint, json=selection, headers={"Authorization": "Bearer " + grant}).json()
        assert stats["pivot_delta_px"] == [0.0, 0.0] and stats["canvas_matches"]
        assert not stats["exact_rgba"] and 0 < stats["silhouette_iou"] < 1
        assert 0 < stats["color_match_on_shared_pixels"] < 1
        assert stats["shared_opaque_pixels"] == read_png(studio.blobs.read(project, base_sprite.sha256)).getchannel("A").histogram()[255]

    studio.review(project, ReviewRequest(manifest_digest=sha, decision="approved"))
    request = ExportRequest(manifest_digest=sha, destination="generated")
    plan = studio.plan_export(project, request)
    apply = ApplyExportRequest(**request.model_dump(), plan_digest=plan.digest)
    shield_digest = sources[2][0]
    studio.review(project, ReviewRequest(manifest_digest=shield_digest, decision="rejected"))
    with pytest.raises(ArtelvynError, match="Approve shield"):
        studio.apply_export(project, apply)
    studio.review(project, ReviewRequest(manifest_digest=shield_digest, decision="approved"))
    receipt = studio.apply_export(project, apply)
    assert (root / receipt.relative_path / "sprite.ora").is_file()

    clipped = equipped.model_copy(update={"layers": (EquipmentLayer(name="shield", source=shield, offset_px=(63, 0)),)})
    bad = studio.submit(JobSubmission(request_id=uuid4(), spec=clipped))
    assert worker.serve(once=True) == 1
    assert studio.status(bad.job_id).error["code"] == "LAYER_OUTSIDE_CANVAS"
