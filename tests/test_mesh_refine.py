import json
import struct
from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest
from pydantic import TypeAdapter, ValidationError

from artelvyn.config import find_blender
from artelvyn.domain import (
    AssetRevision, AssetSpec, BatchSubmission, JobSubmission, MeshRefineSpec, ProjectConfig, ReviewRequest, StyleProfile,
)
from artelvyn.errors import ArtelvynError
from artelvyn.pixels import read_png
from artelvyn.studio import Studio
from artelvyn.worker import Worker

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_mesh_refine_spec_rules():
    spec = MeshRefineSpec.model_validate_json((EXAMPLES / "lantern-retopology.json").read_bytes())
    assert spec.symmetry == "x" and spec.texture_px == 1024
    with pytest.raises(ValidationError, match="different low-poly"):
        MeshRefineSpec.model_validate({**spec.model_dump(mode="json"), "low": spec.source.model_dump()})


@pytest.mark.skipif(find_blender(None) is None, reason="Blender is not installed")
def test_prop_retopology_bakes_a_packed_pbr_set(tmp_path):
    studio = Studio(tmp_path / "studio")
    game = tmp_path / "game"
    game.mkdir()
    batch = BatchSubmission.model_validate_json((EXAMPLES / "forest-props.json").read_bytes())
    boulder = next(item.spec for item in batch.items if item.spec.geometry.form == "boulder")
    studio.register_project(game, ProjectConfig(project_id=boulder.project_id, destinations={"generated": "generated"}))
    for name in ("style.json", "forest-style.json"):
        studio.add_style(StyleProfile.model_validate_json((EXAMPLES / name).read_bytes()))
    worker = Worker(studio)

    def run(spec):
        job = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
        assert worker.serve(once=True) == 1
        status = studio.status(job.job_id)
        assert status.state == "succeeded", status
        return studio.manifest_for_job(job.job_id)

    source_digest, _ = run(boulder)
    refine = MeshRefineSpec(kind="mesh-refine", project_id=boulder.project_id, asset_id="boulder-game-ready", name="Boulder",
                            description="Quad retopology and PBR bake", style_id=boulder.style_id,
                            source=AssetRevision(asset_id=boulder.asset_id, revision=1), target_faces=400, texture_px=512,
                            bake_samples=4)
    with pytest.raises(ArtelvynError, match="Approve"):
        studio.resolve(refine)
    studio.review(boulder.project_id, ReviewRequest(manifest_digest=source_digest, decision="approved"))
    value, manifest = run(refine)
    assert manifest.qa.passed, manifest.qa.findings
    codes = {item.code: item for item in manifest.qa.findings}
    assert {"MESH_TRIANGLES", "MESH_DEVIATION", "PBR_MAPS"} <= set(codes)
    by_path = {item.path: item for item in manifest.artifacts}
    assert {"model.glb", "base-color.png", "normal.png", "orm.png", "preview.png", "source/refined.blend"} <= set(by_path)
    data = studio.blobs.read(boulder.project_id, by_path["model.glb"].sha256)
    length = struct.unpack_from("<I", data, 12)[0]
    document = json.loads(data[20:20 + length])
    material, = document["materials"]
    assert material["occlusionTexture"]["index"] == material["pbrMetallicRoughness"]["metallicRoughnessTexture"]["index"]
    assert "normalTexture" in material and "TANGENT" in document["meshes"][0]["primitives"][0]["attributes"]
    with read_png(studio.blobs.read(boulder.project_id, by_path["normal.png"].sha256)) as normal:
        red, green, blue = np.asarray(normal)[..., :3].reshape(-1, 3).mean(axis=0)
        assert blue > 200 and 100 < red < 160 and 100 < green < 160
    assert manifest.provenance.licenses == studio_licenses(studio, boulder.project_id, source_digest)


def studio_licenses(studio, project, value):
    with studio.registry.connect() as connection:
        return studio._approved_manifest(connection, project, value).provenance.licenses


def test_retopology_example_parses():
    assert TypeAdapter(AssetSpec).validate_json((EXAMPLES / "lantern-retopology.json").read_bytes()).kind == "mesh-refine"


def test_text_to_3d_reconstructs_an_approved_concept_cutout(tmp_path, monkeypatch):
    from PIL import Image, ImageDraw

    from artelvyn import worker as worker_module
    from artelvyn.config import TripoSRSettings
    from artelvyn.domain import Generation, ImageMeshSpec, SpriteGeometry, SpriteSpec
    from artelvyn.pixels import png_bytes

    studio = Studio(tmp_path / "studio")
    game = tmp_path / "game"
    game.mkdir()
    studio.register_project(game, ProjectConfig(project_id="medieval-strategy", destinations={"generated": "generated"}))
    studio.add_style(StyleProfile.model_validate_json((EXAMPLES / "style.json").read_bytes()))
    image = Image.new("RGBA", (256, 256), (0, 255, 128, 255))
    ImageDraw.Draw(image).ellipse((70, 40, 190, 230), fill=(120, 80, 40, 255))
    studio.register_reference_bytes("medieval-strategy", "concept-art", png_bytes(image), "Original fixture")
    concept = SpriteSpec(kind="pixel-sprite", project_id="medieval-strategy", asset_id="lantern-concept", name="Lantern",
                         description="Concept", style_id="medieval", geometry=SpriteGeometry(native_px=(64, 64)),
                         generation=Generation(recipe="pixel-restore", init_image="concept-art"))
    worker = Worker(studio)
    job = studio.submit(JobSubmission(request_id=uuid4(), spec=concept))
    assert worker.serve(once=True) == 1
    concept_digest, concept_manifest = studio.manifest_for_job(job.job_id)
    mesh = ImageMeshSpec(kind="image-to-3d", project_id="medieval-strategy", asset_id="lantern-3d", name="Lantern 3D",
                         description="Text-to-3D", style_id="medieval", concept=AssetRevision(asset_id="lantern-concept", revision=1))
    with pytest.raises(ValidationError, match="either a registered reference_id or an approved concept"):
        ImageMeshSpec.model_validate({**mesh.model_dump(mode="json"), "reference_id": "concept-art"})
    with pytest.raises(ArtelvynError, match="Approve"):
        studio.resolve(mesh)
    studio.review("medieval-strategy", ReviewRequest(manifest_digest=concept_digest, decision="approved"))
    plan = studio.resolve(mesh)
    assert plan.reference is None and plan.concept_inputs.manifest == concept_digest
    raw = next(item for item in concept_manifest.artifacts if item.role == "raw")
    assert plan.concept_inputs.artifact == raw.sha256
    with read_png(studio.blobs.read("medieval-strategy", plan.concept_inputs.cutout)) as cutout:
        assert cutout.size == (256, 256) and cutout.getpixel((2, 2))[3] == 0 and cutout.getpixel((128, 128))[3] == 255

    received = {}

    def fake_triposr(settings, spec, content, context):
        received["image"] = content
        return {"source_sha256": "x"}

    monkeypatch.setattr(worker_module, "run_triposr", fake_triposr)
    monkeypatch.setattr(worker_module, "read_reconstructed_mesh",
                        lambda directory, spec: (b"glTF", png_bytes(Image.new("RGB", (768, 192))), 500, None))
    studio.settings = studio.settings.model_copy(update={"triposr": TripoSRSettings(
        python=tmp_path / "python.exe", source_archive=tmp_path / "source.zip", model_root=tmp_path, commercial_use_reviewed=True)})
    job = studio.submit(JobSubmission(request_id=uuid4(), spec=mesh))
    assert Worker(studio).serve(once=True) == 1
    _, manifest = studio.manifest_for_job(job.job_id)
    assert received["image"] == studio.blobs.read("medieval-strategy", plan.concept_inputs.cutout)
    assert manifest.provenance.licenses[0].identifier == "MIT"
    assert manifest.provenance.licenses[1:] == concept_manifest.provenance.licenses
