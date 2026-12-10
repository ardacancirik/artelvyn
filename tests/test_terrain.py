import json
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from artelvyn.api import create_app, create_grant
from artelvyn.domain import (
    ApplyExportRequest, BiomeSpec, ExportRequest, JobSubmission, ProjectConfig, ReviewRequest, StyleProfile, TerrainSpec,
)
from artelvyn.errors import ArtelvynError
from artelvyn.godot import terrain_tileset
from artelvyn.pixels import read_png
from artelvyn.studio import Studio
from artelvyn.terrain import generate_terrain, validate_edges
from artelvyn.worker import Worker


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_terrain_edges_and_collision_match_for_all_variants():
    spec = TerrainSpec.model_validate_json((EXAMPLES / "forest-terrain.json").read_bytes())
    result = generate_terrain(spec, 42, lambda: None)
    repeat = generate_terrain(spec, 42, lambda: None)
    assert result.image.tobytes() == repeat.image.tobytes()
    assert result.collision.tobytes() == repeat.collision.tobytes()
    assert result.image.size == (256, 128)
    assert [tile.code for tile in result.sheet.tiles] == [code for code in range(16) for _ in range(2)]
    assert result.sheet.tiles[1].variant == 1
    assert result.collision.getextrema() == (0, 255)
    assert result.collision.getpixel((0, 0)) == 255
    assert result.collision.getpixel((255, 127)) == 0
    assert result.sheet.tiles[24].corners == ("moss", "moss", "path", "path")
    assert validate_edges(result, lambda: None).passed
    assert terrain_tileset("terrain.png", result.sheet, result.collision) == terrain_tileset(
        "terrain.png", result.sheet, result.collision.convert("RGBA"))
    changed = result.collision.copy()
    changed.putpixel((0, 0), 0)
    failure = validate_edges(replace(result, collision=changed), lambda: None)
    assert not failure.passed and failure.findings[0].code == "TERRAIN_EDGE_MISMATCH"


def test_terrain_job_from_scoped_api_to_export(tmp_path):
    studio = Studio(tmp_path / "studio")
    root = tmp_path / "game"
    root.mkdir()
    spec = TerrainSpec.model_validate_json((EXAMPLES / "forest-terrain.json").read_bytes())
    studio.register_project(root, ProjectConfig(project_id=spec.project_id, destinations={"generated": "tiles"}))
    studio.add_style(StyleProfile.model_validate_json((EXAMPLES / "forest-style.json").read_bytes()))
    changed = spec.base.model_copy(update={"swatches": ("#123456", "#654321")})
    with pytest.raises(ArtelvynError, match="resolved style palette"):
        studio.resolve(spec.model_copy(update={"base": changed}))

    token = create_grant(studio, spec.project_id, {"read", "generate"})
    with TestClient(create_app(studio, "admin"), headers={"Authorization": "Bearer " + token}) as api:
        assert "terrain-tileset" in api.get("/v1/capabilities").json()["asset_kinds"]
        request = JobSubmission(request_id=uuid4(), spec=spec).model_dump(mode="json")
        response = api.post("/v1/jobs", json=request)
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]
    assert Worker(studio).serve(once=True) == 1
    digest, manifest = studio.manifest_for_job(job_id)
    assert manifest.qa.passed
    preview = next(item for item in manifest.artifacts if item.role == "preview")
    with read_png(studio.blobs.read(spec.project_id, preview.sha256)) as image:
        assert image.size == (224, 160)
    studio.review(spec.project_id, ReviewRequest(manifest_digest=digest, decision="approved"))
    request = ExportRequest(manifest_digest=digest, destination="generated")
    plan = studio.plan_export(spec.project_id, request)
    receipt = studio.apply_export(spec.project_id, ApplyExportRequest(**request.model_dump(), plan_digest=plan.digest))
    assert receipt.files == ("terrain.png", "collision.png", "terrain.json", "artelvyn-manifest.json")
    sheet = json.loads((root / receipt.relative_path / "terrain.json").read_bytes())
    assert len(sheet["tiles"]) == 32

    layout_spec = BiomeSpec.model_validate_json((EXAMPLES / "forest-biome.json").read_bytes()).model_copy(update={
        "props": (), "output": spec.output,
    })
    layout_job = studio.submit(JobSubmission(request_id=uuid4(), spec=layout_spec))
    assert Worker(studio).serve(once=True) == 1
    layout_digest, result = studio.manifest_for_job(layout_job.job_id)
    assert result.qa.passed
    layout_artifact = next(item for item in result.artifacts if item.role == "biome-layout")
    data = json.loads(studio.blobs.read(spec.project_id, layout_artifact.sha256))
    assert data["terrain_manifest"] == digest
    assert data["route"][0][0] == 0 and data["route"][-1][0] == data["width"] - 1
    assert all(data["cells"][y * data["width"] + x]["walkable"] for x, y in data["route"])
    studio.review(spec.project_id, ReviewRequest(manifest_digest=layout_digest, decision="approved"))
    studio.review(spec.project_id, ReviewRequest(manifest_digest=digest, decision="rejected"))
    with pytest.raises(ArtelvynError, match="Approve forest-path-terrain"):
        studio.plan_export(spec.project_id, ExportRequest(manifest_digest=layout_digest, destination="generated"))
