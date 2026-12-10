from itertools import product
from uuid import uuid4

from PIL import Image

from artelvyn.domain import (
    ApplyExportRequest, Art, ExportRequest, JobSubmission, OutputSpec, ParallaxGeometry, ParallaxLayout, ParallaxSpec,
    ProjectConfig, ReviewRequest, StyleProfile,
)
from artelvyn.parallax import generate_parallax, validate_parallax
from artelvyn.storage import sha256_file
from artelvyn.studio import Studio
from artelvyn.worker import Worker


def test_parallax_assets_repeat_and_export_with_portable_relative_paths(tmp_path):
    project = "parallax-game"
    palette = ("#20343C", "#748F70", "#CD9872")
    root = tmp_path / "godot"
    root.mkdir()
    (root / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    studio = Studio(tmp_path / "studio")
    studio.register_project(root, ProjectConfig(project_id=project, destinations={"generated": "backgrounds"}))
    studio.add_style(StyleProfile(project_id=project, style_id="medieval", version="1.0.0", defaults=Art(palette=palette)))
    spec = ParallaxSpec(project_id=project, kind="parallax-background", asset_id="night-skyline", name="Night skyline",
                        description="Original tiled skyline", style_id="medieval", output=OutputSpec(target="godot"),
                        geometry=ParallaxGeometry(width_px=129, height_px=64, landscape="city", time_of_day="night"))
    for landscape, season, light in product(("forest", "city"), ("summer", "autumn", "winter"), ("day", "dusk", "night")):
        geometry = spec.geometry.model_copy(update={"landscape": landscape, "season": season, "time_of_day": light})
        render = generate_parallax(spec.model_copy(update={"geometry": geometry}), palette, 18, lambda: None)
        assert validate_parallax(render, lambda: None).passed
    first = generate_parallax(spec, palette, 18, lambda: None)
    assert generate_parallax(spec, palette, 18, lambda: None).preview.tobytes() == first.preview.tobytes()
    assert generate_parallax(spec, palette, 19, lambda: None).preview.tobytes() != first.preview.tobytes()
    first.images[1].putpixel((0, 0), (20, 20, 20, 255))
    assert "PARALLAX_SEAM" in {item.code for item in validate_parallax(first, lambda: None).findings}

    job = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
    assert Worker(studio).serve(once=True) == 1
    digest, manifest = studio.manifest_for_job(job.job_id)
    assert manifest.qa.passed
    studio.review(project, ReviewRequest(manifest_digest=digest, decision="approved"))
    request = ExportRequest(manifest_digest=digest, destination="generated")
    plan = studio.plan_export(project, request)
    result = studio.apply_export(project, ApplyExportRequest(**request.model_dump(), plan_digest=plan.digest))
    bundle = root / result.relative_path
    layout = ParallaxLayout.model_validate_json((bundle / "parallax.json").read_bytes())
    assert layout.repeat_x_px == 129
    assert tuple(layer.scroll_x for layer in layout.layers) == spec.geometry.scroll_x
    assert "parallax-preview.png" not in result.files
    assert sha256_file(bundle / "artelvyn-manifest.json") == digest
    scene = (bundle / "parallax.tscn").read_text(encoding="utf-8")
    for layer in layout.layers:
        assert f'path="{layer.texture}"' in scene
        with Image.open(bundle / layer.texture) as image:
            assert image.size == (129, 64)
            assert image.crop((0, 0, 1, 64)).tobytes() == image.crop((128, 0, 129, 64)).tobytes()
