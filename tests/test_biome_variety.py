import json
from pathlib import Path
from uuid import uuid4

import pytest
from PIL import Image, ImageDraw
from pydantic import ValidationError

from artelvyn.domain import (
    AssetRevision, BiomeGeometry, BiomeProp, BiomeSpec, Generation, JobSubmission, ProjectConfig, ReviewRequest, SpriteGeometry,
    SpriteSpec, StyleProfile, TerrainSpec,
)
from artelvyn.pixels import png_bytes
from artelvyn.studio import Studio
from artelvyn.worker import Worker

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_biome_layout_shapes_and_prop_patterns_keep_a_route(tmp_path):
    studio = Studio(tmp_path / "studio")
    game = tmp_path / "game"
    game.mkdir()
    (game / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    terrain = TerrainSpec.model_validate_json((EXAMPLES / "forest-terrain.json").read_bytes())
    project = terrain.project_id
    studio.register_project(game, ProjectConfig(project_id=project, destinations={"generated": "generated"}))
    studio.add_style(StyleProfile.model_validate_json((EXAMPLES / "forest-style.json").read_bytes()))
    worker = Worker(studio)

    def publish(spec):
        job = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
        assert worker.serve(once=True) == 1
        value, manifest = studio.manifest_for_job(job.job_id)
        assert manifest.qa.passed, manifest.qa.findings
        studio.review(project, ReviewRequest(manifest_digest=value, decision="approved"))
        return manifest

    publish(terrain)
    image = Image.new("RGBA", (32, 32))
    ImageDraw.Draw(image).ellipse((8, 4, 23, 27), fill="#4D5739")
    studio.register_reference_bytes(project, "shrub", png_bytes(image), "Original fixture")
    publish(SpriteSpec(kind="pixel-sprite", project_id=project, asset_id="shrub", name="Shrub", description="Fixture shrub",
                       style_id="forest-medieval", geometry=SpriteGeometry(native_px=(32, 32), pivot=(16, 28), anchor=(16, 28)),
                       generation=Generation(recipe="pixel-restore", init_image="shrub")))
    base = BiomeSpec.model_validate_json((EXAMPLES / "forest-biome.json").read_bytes())
    shrub = AssetRevision(asset_id="shrub", revision=1)

    def layout(name, shape, pattern="scatter", area="blocked", count=12):
        spec = base.model_copy(update={
            "asset_id": name, "geometry": BiomeGeometry(width=24, height=16, path_width=3, layout=shape),
            "props": (BiomeProp(source=shrub, count=count, area=area, spacing=1, pattern=pattern),),
            "generation": Generation(seed=77)})
        manifest = publish(spec)
        artifact = next(item for item in manifest.artifacts if item.role == "biome-layout")
        data = json.loads(studio.blobs.read(project, artifact.sha256))
        walkable = {(index % data["width"], index // data["width"]) for index, cell in enumerate(data["cells"]) if cell["walkable"]}
        assert data["route"][0][0] == 0 and data["route"][-1][0] == data["width"] - 1
        assert all(tuple(cell) in walkable for cell in data["route"])
        return data, walkable, [tuple(item["cell"]) for item in data["props"]]

    _, road, _ = layout("road", "road")
    _, crossing, _ = layout("crossroads", "crossroads")
    assert any(y == 0 for _, y in crossing - road) and any(y == 15 for _, y in crossing - road)
    _, clearing, _ = layout("clearing", "clearing")
    assert len(clearing) > len(road) * 1.3
    _, fork, _ = layout("fork", "fork")
    columns = [sum(1 for x, y in fork if x == column) for column in range(24)]
    assert max(columns[8:16]) >= 2 * min(columns[:3])

    def spread(cells):
        return sum(max(abs(a[0] - b[0]), abs(a[1] - b[1])) for a in cells for b in cells) / len(cells) ** 2

    _, _, scattered = layout("scatter", "road")
    _, _, clustered = layout("cluster", "road", "cluster")
    assert spread(clustered) < spread(scattered)
    _, walk, edged = layout("edge", "road", "edge")
    assert all(any((x + dx, y + dy) in walk for dx in (-1, 0, 1) for dy in (-1, 0, 1)) for x, y in edged)

    assert "layout" not in BiomeGeometry().model_dump() and "pattern" not in BiomeProp(source=shrub).model_dump()
    with pytest.raises(ValidationError, match="two corridors"):
        BiomeGeometry(height=12, path_width=3, layout="fork")
