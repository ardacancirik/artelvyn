import json
from urllib.parse import quote, urlsplit
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from pydantic import ValidationError
from typer.testing import CliRunner

from artelvyn.api import create_app, create_grant
from artelvyn.cli import app as cli_app
from artelvyn.desktop import desktop_api
from artelvyn.domain import (
    AnimationFrame, AnimationSpec, ApplyExportRequest, Art, AssetRevision, BatchItem, BatchSubmission, DatasetAsset,
    DatasetItem, DatasetSpec, ExportRequest, Generation, JobSubmission, LicenseEvidence, OutputSpec, PoseCondition,
    ProjectConfig, ReviewRequest, SpriteSpec, StyleProfile,
)
from artelvyn.errors import ArtelvynError
from artelvyn.pixels import png_bytes, read_png
from artelvyn.pose import PoseGuide, draw_pose
from artelvyn.providers import ImageResult, comfy_graph
from artelvyn.storage import encode, exclusive_lock, safe_path, sha256_file
from artelvyn.studio import Studio
from artelvyn.worker import Worker


@pytest.fixture
def studio(tmp_path):
    service = Studio(tmp_path / "studio")
    for project in ("game-one", "game-two"):
        root = tmp_path / project
        root.mkdir()
        service.register_project(root, ProjectConfig(project_id=project, destinations={"generated": "Assets/Artelvyn"}))
        palette = ("#283D26", "#648844", "#A33F32") if project == "game-one" else ("#18295A", "#929BCD")
        service.add_style(StyleProfile(project_id=project, style_id="medieval", version="1.0.0",
                                       defaults=Art(palette=palette), locked_fields=("palette",)))
    return service


def sprite_spec(project="game-one"):
    return SpriteSpec(project_id=project, asset_id="test-orc", name="Orc", kind="pixel-sprite",
                      description="Orc with red cloth", style_id="medieval")


class FixtureProvider:
    def __init__(self, *, reviewed=True):
        self.reviewed = reviewed

    def execute(self, plan, context, reference):
        image = Image.new("RGBA", (768, 768), (0, 255, 128, 255))
        painter = ImageDraw.Draw(image)
        painter.rectangle((264, 136, 490, 644), fill="#648844")
        painter.rectangle((300, 340, 450, 505), fill="#A33F32")
        licenses = (LicenseEvidence(identifier="Fixture", source="synthetic", terms="Test use",
                                    commercial_use_reviewed=self.reviewed),)
        return ImageResult(png_bytes(image), "fixture", {"graph": "fixture"}, licenses, {})


def test_sprite_from_http_queue_through_verified_export(studio):
    spec = sprite_spec()
    grant = create_grant(studio, spec.project_id, {"read", "generate"})
    bearer = {"Authorization": "Bearer " + grant}
    app = TestClient(create_app(studio, "admin"))
    data = JobSubmission(request_id=uuid4(), spec=spec).model_dump(mode="json")
    denied = app.post("/v1/jobs", json=data)
    assert denied.status_code == 403
    submitted = app.post("/v1/jobs", json=data, headers=bearer)
    assert submitted.status_code == 202, submitted.text
    job = submitted.json()
    assert app.post("/v1/jobs", json=data, headers=bearer).json() == job
    mutated = {**data, "spec": {**data["spec"], "description": "Different body"}}
    assert app.post("/v1/jobs", json=mutated, headers=bearer).status_code == 409
    assert app.post("/v1/specs/validate", json=sprite_spec("game-two").model_dump(mode="json"), headers=bearer).status_code == 403

    assert Worker(studio, image_provider=FixtureProvider()).serve(once=True) == 1
    result = app.get(f"/v1/jobs/{job['job_id']}/manifest", headers=bearer).json()
    manifest_sha = result["manifest_digest"]
    assert result["manifest"]["qa"]["passed"]
    artifact = result["manifest"]["artifacts"][0]
    path = f"/v1/projects/game-one/assets/{manifest_sha}/artifacts/{artifact['sha256']}"
    assert app.get(path, headers=bearer).headers["content-type"] == "image/png"
    assert app.post("/v1/projects/game-one/assets/review", headers=bearer,
                    json={"manifest_digest": manifest_sha, "decision": "approved"}).status_code == 403
    with pytest.raises(ArtelvynError, match="Approve"):
        studio.plan_export("game-one", ExportRequest(manifest_digest=manifest_sha, destination="generated"))
    studio.review("game-one", ReviewRequest(manifest_digest=manifest_sha, decision="approved"))
    plan = studio.plan_export("game-one", ExportRequest(manifest_digest=manifest_sha, destination="generated"))
    request = ApplyExportRequest(manifest_digest=manifest_sha, destination="generated", plan_digest=plan.digest)
    receipt = studio.apply_export("game-one", request)
    assert receipt == studio.apply_export("game-one", request)
    root, _ = studio.project("game-one")
    exported = root / receipt.relative_path / "sprite.png"
    assert exported.exists()
    exported.write_bytes(b"different local file")
    with pytest.raises(ArtelvynError, match="changed"):
        studio.apply_export("game-one", request)
    assert exported.read_bytes() == b"different local file"


def test_license_gate_and_queued_cancellation(studio):
    cancelled = studio.submit(JobSubmission(request_id=uuid4(), spec=sprite_spec()))
    assert studio.cancel(cancelled.job_id).state == "cancelled"
    active = studio.submit(JobSubmission(request_id=uuid4(), spec=sprite_spec()))
    Worker(studio, image_provider=FixtureProvider(reviewed=False)).serve(once=True)
    manifest_sha, _ = studio.manifest_for_job(active.job_id)
    studio.review("game-one", ReviewRequest(manifest_digest=manifest_sha, decision="approved"))
    with pytest.raises(ArtelvynError, match="commercial-use review"):
        studio.plan_export("game-one", ExportRequest(manifest_digest=manifest_sha, destination="generated"))


@pytest.mark.parametrize("path", ["../game-two", "Assets/../private", "C:/assets", "Assets/NUL", "Assets/folder.", "Assets\\file"])
def test_path_alias_and_traversal_rejection(tmp_path, path):
    with pytest.raises(ArtelvynError, match="project-relative"):
        safe_path(tmp_path, path)


def test_worker_recovery_and_style_lock(studio):
    spec = sprite_spec().model_copy(update={"art": Art(palette=("#000000", "#FFFFFF"))})
    with pytest.raises(ArtelvynError, match="locks"):
        studio.resolve(spec)
    job = studio.submit(JobSubmission(request_id=uuid4(), spec=sprite_spec()))
    with studio.registry.connect() as connection:
        connection.execute("UPDATE jobs SET state='running',attempts=1 WHERE id=?", (str(job.job_id),))
    Worker(studio, image_provider=FixtureProvider()).serve(once=True)
    assert studio.status(job.job_id).state == "succeeded"
    assert "Recovered an interrupted worker job" in {event.message for event in studio.events(job.job_id, 0)}


def test_batch_dependency_and_deduplication(studio):
    first = sprite_spec()
    second = first.model_copy(update={"asset_id": "reference-variant"})
    with pytest.raises(ValidationError, match="prerequisite can appear only once"):
        BatchItem(spec=second, after=(first.asset_id, first.asset_id))
    with pytest.raises(ValidationError, match="dependency cycle"):
        BatchSubmission(request_id=uuid4(), project_id=first.project_id,
                        items=(BatchItem(spec=first, after=(second.asset_id,)),
                               BatchItem(spec=second, after=(first.asset_id,))))
    batch = BatchSubmission(request_id=uuid4(), project_id=first.project_id,
                            items=(BatchItem(spec=second, after=(first.asset_id,)), BatchItem(spec=first)))
    receipt = studio.submit_batch(batch)
    assert studio.submit_batch(batch) == receipt
    child, parent = receipt.jobs
    with pytest.raises(ArtelvynError, match="another batch"):
        studio.submit_batch(batch.model_copy(update={"items": tuple(reversed(batch.items))}))
    worker = Worker(studio, image_provider=FixtureProvider())
    assert worker.serve(once=True) == 1
    assert studio.status(parent.job_id).state == "succeeded"
    assert studio.status(child.job_id).state == "queued"
    assert worker.serve(once=True) == 1
    assert studio.status(child.job_id).state == "succeeded"
    assert [item.state for item in studio.batch_status(batch.project_id, batch.request_id).jobs] == ["succeeded", "succeeded"]
    cancelled_batch = studio.submit_batch(batch.model_copy(update={"request_id": uuid4()}))
    child, parent = cancelled_batch.jobs
    studio.cancel(parent.job_id)
    assert worker.serve(once=True) == 0
    assert studio.status(child.job_id).error["code"] == "DEPENDENCY_FAILED"


def test_batch_validation_resolves_jobs_without_queuing_and_is_project_scoped(studio):
    first = sprite_spec()
    second = first.model_copy(update={"asset_id": "second-job"})
    request = BatchSubmission(request_id=uuid4(), project_id=first.project_id,
                              items=(BatchItem(spec=second, after=(first.asset_id,)), BatchItem(spec=first)))
    body = request.model_dump(mode="json")
    writer = {"Authorization": "Bearer " + create_grant(studio, first.project_id, {"read", "generate"})}
    reader = {"Authorization": "Bearer " + create_grant(studio, first.project_id, {"read"})}
    endpoint = f"/v1/projects/{first.project_id}/batches/{request.request_id}"
    with TestClient(create_app(studio, "admin")) as api:
        assert api.post("/v1/batches/validate", headers=reader, json=body).status_code == 403
        valid = api.post("/v1/batches/validate", headers=writer, json=body)
        assert valid.status_code == 200, valid.text
        assert [item["asset_id"] for item in valid.json()["execution_order"]] == [first.asset_id, second.asset_id]
        assert api.get(endpoint, headers=writer).status_code == 404
        invalid = request.model_copy(update={"items": (BatchItem(spec=first.model_copy(update={"style_id": "missing"})),)})
        response = api.post("/v1/batches/validate", headers=writer, json=invalid.model_dump(mode="json"))
        assert response.status_code == 404 and first.asset_id in response.json()["error"]["message"]
        assert studio.recent_jobs(first.project_id, 30) == ()
        queued = api.post("/v1/batches", headers=writer, json=body)
        assert queued.status_code == 202, queued.text
        assert api.get(endpoint, headers=reader).json() == queued.json()
        assert api.get(endpoint.replace(first.project_id, "game-two"), headers=writer).status_code == 403


def test_cpu_restore_uses_the_registered_png(studio, tmp_path):
    initial = Image.new("RGBA", (64, 64))
    ImageDraw.Draw(initial).rectangle((20, 8, 43, 59), fill="#648844")
    source = tmp_path / "source.png"
    initial.save(source)
    studio.register_reference("game-one", "painted-master", source, "Original fixture")
    spec = sprite_spec().model_copy(update={"generation": Generation(recipe="pixel-restore", init_image="painted-master")})
    job = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
    Worker(studio).serve(once=True)
    _, manifest = studio.manifest_for_job(job.job_id)
    assert manifest.qa.passed
    assert manifest.provenance.provider == "pixel-processor"
    assert {item.role for item in manifest.artifacts} == {"sprite", "raw", "preview"}


def test_derived_asset_inherits_model_license_gate(studio, tmp_path):
    source = studio.submit(JobSubmission(request_id=uuid4(), spec=sprite_spec()))
    Worker(studio, image_provider=FixtureProvider(reviewed=False)).serve(once=True)
    source_digest, original = studio.manifest_for_job(source.job_id)
    raw = next(item for item in original.artifacts if item.role == "raw")
    png = tmp_path / "variant-source.png"
    png.write_bytes(studio.blobs.read("game-one", raw.sha256))
    studio.register_reference("game-one", "variant-source", png, "Derived from the pinned original")
    spec = sprite_spec().model_copy(update={
        "asset_id": "processed-variant",
        "depends_on": (AssetRevision(asset_id=original.asset.asset_id, revision=original.asset.revision),),
        "generation": Generation(recipe="pixel-restore", init_image="variant-source"),
    })
    derived = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
    Worker(studio).serve(once=True)
    derived_digest, manifest = studio.manifest_for_job(derived.job_id)
    assert manifest.resolved_spec.dependency_manifests == (source_digest,)
    assert manifest.provenance.licenses == original.provenance.licenses
    studio.review("game-one", ReviewRequest(manifest_digest=derived_digest, decision="approved"))
    with pytest.raises(ArtelvynError, match="commercial-use review"):
        studio.plan_export("game-one", ExportRequest(manifest_digest=derived_digest, destination="generated"))


def test_managed_worker_stops_when_the_service_lease_is_released(studio):
    owner = studio.home / "supervisors" / "fixture.lock"
    worker = Worker(studio, image_provider=FixtureProvider(), supervisor=owner)
    with exclusive_lock(owner):
        assert not worker._should_stop()
    assert worker._should_stop()
    assert worker.serve(once=True) == 0


@pytest.mark.parametrize("user_cancelled", [False, True])
def test_stopping_a_running_worker_preserves_job_or_explicit_cancel(studio, user_cancelled):
    job = studio.submit(JobSubmission(request_id=uuid4(), spec=sprite_spec()))

    class InterruptingProvider:
        def execute(self, plan, context, reference):
            if user_cancelled:
                studio.cancel(job.job_id)
            worker.stop_event.set()
            context.check()
            pytest.fail("The stopped worker should leave its provider")

    worker = Worker(studio, image_provider=InterruptingProvider())
    assert worker.serve() == 1
    if user_cancelled:
        assert studio.status(job.job_id).state == "cancelled"
    else:
        assert studio.status(job.job_id).state == "queued"
        resumed = Worker(studio, image_provider=FixtureProvider())
        assert resumed.serve(once=True) == 1
        assert studio.status(job.job_id).state == "succeeded"


def test_desktop_api_is_loopback_authenticated_and_releases_the_listener(studio):
    with httpx.Client(timeout=2, trust_env=False) as client:
        with desktop_api(studio, 0, "admin") as url:
            parts = urlsplit(url)
            assert parts.hostname == "127.0.0.1"
            assert client.get(url).status_code == 200
            endpoint = f"http://{parts.netloc}/v1/projects"
            assert client.get(endpoint).status_code == 403
            assert client.get(endpoint, headers={"Authorization": "Bearer admin"}).status_code == 200
            with pytest.raises(ArtelvynError, match="Choose a free --port"):
                with desktop_api(studio, parts.port, "other"):
                    pytest.fail("A second API should not bind an occupied port")
        with desktop_api(studio, parts.port, "admin") as restarted:
            assert restarted == url
            assert client.get(restarted).status_code == 200


def test_animation_pins_approved_frames_and_exports_timing(studio):
    sprite = sprite_spec()
    other = sprite.model_copy(update={"asset_id": "other-frame"})
    first_job = studio.submit(JobSubmission(request_id=uuid4(), spec=sprite))
    second_job = studio.submit(JobSubmission(request_id=uuid4(), spec=other))
    worker = Worker(studio, image_provider=FixtureProvider())
    assert worker.serve(once=True) == 1
    assert worker.serve(once=True) == 1
    first_digest, first = studio.manifest_for_job(first_job.job_id)
    second_digest, second = studio.manifest_for_job(second_job.job_id)
    spec = AnimationSpec(project_id=sprite.project_id, asset_id="idle", name="Idle", description="Idle clip",
                         kind="sprite-animation", style_id=sprite.style_id, character=first.asset, loop=False,
                         output=OutputSpec(target="unity"), frames=(
                             AnimationFrame(source=first.asset, duration_ms=150),
                             AnimationFrame(source=second.asset, duration_ms=75, events=("lift",)),
                             AnimationFrame(source=first.asset, duration_ms=125),
                         ))
    with pytest.raises(ArtelvynError, match="Approve"):
        studio.resolve(spec)
    for digest in (first_digest, second_digest):
        studio.review(spec.project_id, ReviewRequest(manifest_digest=digest, decision="approved"))
    with pytest.raises(ArtelvynError, match="facing direction"):
        studio.resolve(spec.model_copy(update={"direction": "w"}))
    with TestClient(create_app(studio, "admin"), headers={"Authorization": "Bearer admin"}) as api:
        assert "sprite-animation" in api.get("/v1/capabilities").json()["asset_kinds"]
        result = api.post("/v1/jobs", json=JobSubmission(request_id=uuid4(), spec=spec).model_dump(mode="json"))
        assert result.status_code == 202, result.text
        job_id = result.json()["job_id"]
    assert worker.serve(once=True) == 1
    digest, manifest = studio.manifest_for_job(job_id)
    sheet_png = manifest.artifacts[0]
    sheet = sheet_png.atlas
    assert manifest.qa.passed and not sheet.loop
    assert manifest.provenance.licenses == first.provenance.licenses
    assert sheet.character_manifest == first_digest
    assert sheet.duration_ms == 350
    assert [entry.start_ms for entry in sheet.frames] == [0, 150, 225]
    assert [entry.source_manifest for entry in sheet.frames] == [first_digest, second_digest, first_digest]
    assert sheet.frames[1].events == ("lift",)
    with read_png(studio.blobs.read(spec.project_id, sheet_png.sha256)) as image, \
         read_png(studio.blobs.read(spec.project_id, first.artifacts[0].sha256)) as expected:
        assert image.size == (128, 128)
        assert image.crop((0, 64, 64, 128)).tobytes() == expected.tobytes()
        assert image.crop((64, 64, 128, 128)).getbbox() is None
    studio.review(spec.project_id, ReviewRequest(manifest_digest=digest, decision="approved"))
    export = ExportRequest(manifest_digest=digest, destination="generated")
    plan = studio.plan_export(spec.project_id, export)
    applied = ApplyExportRequest(**export.model_dump(), plan_digest=plan.digest)
    assert studio.apply_export(spec.project_id, applied).files == ("animation.png", "animation.json", "artelvyn-manifest.json")
    studio.review(spec.project_id, ReviewRequest(manifest_digest=second_digest, decision="rejected"))
    with pytest.raises(ArtelvynError, match="Approve other-frame"):
        studio.apply_export(spec.project_id, applied)


def test_export_preserves_legacy_manifest_bytes(studio):
    spec = sprite_spec()
    job = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
    Worker(studio, image_provider=FixtureProvider()).serve(once=True)
    _, manifest = studio.manifest_for_job(job.job_id)
    old = manifest.model_dump(mode="json")
    old["resolved_spec"].pop("animation_inputs")
    for artifact in old["artifacts"]:
        artifact.pop("atlas")
    payload = encode(old)
    digest = studio.blobs.put(spec.project_id, payload)
    with studio.registry.connect() as connection:
        connection.execute("UPDATE revisions SET manifest_sha=?,manifest=? WHERE job_id=?", (digest, payload, str(job.job_id)))
    studio.review(spec.project_id, ReviewRequest(manifest_digest=digest, decision="approved"))
    export = ExportRequest(manifest_digest=digest, destination="generated")
    plan = studio.plan_export(spec.project_id, export)
    applied = ApplyExportRequest(**export.model_dump(), plan_digest=plan.digest)
    receipt = studio.apply_export(spec.project_id, applied)
    root, _ = studio.project(spec.project_id)
    saved = root / receipt.relative_path / "artelvyn-manifest.json"
    assert sha256_file(saved) == digest
    assert "atlas" not in json.loads(saved.read_bytes())["artifacts"][0]
    assert studio.apply_export(spec.project_id, applied) == receipt


def test_pose_conditioning_through_reviewed_animation(studio, tmp_path):
    sprite = sprite_spec()
    master_job = studio.submit(JobSubmission(request_id=uuid4(), spec=sprite))
    worker = Worker(studio, image_provider=FixtureProvider(reviewed=False))
    assert worker.serve(once=True) == 1
    master_digest, master = studio.manifest_for_job(master_job.job_id)
    spec = sprite.model_copy(update={"asset_id": "pose-step", "generation": Generation(recipe="sdxl-pose", seed=12),
                                     "pose": PoseCondition(character=master.asset, reference_id="step-guide")})
    with pytest.raises(ArtelvynError, match="Approve test-orc"):
        studio.resolve(spec)
    studio.review(spec.project_id, ReviewRequest(manifest_digest=master_digest, decision="approved"))

    guide_file = tmp_path / "guide.png"
    guide = PoseGuide(canvas_px=(768, 768), joints={"neck": (0.5, 0.3), "right-shoulder": (0.6, 0.32)})
    draw_pose(guide).save(guide_file)
    descriptor = studio.register_reference(spec.project_id, "step-guide", guide_file, "Original fixture")
    new_size = spec.geometry.model_copy(update={"generate_px": (512, 512)})
    with pytest.raises(ArtelvynError, match="generation canvas"):
        studio.resolve(spec.model_copy(update={"geometry": new_size}))
    new_view = spec.geometry.model_copy(update={"facing": "w"})
    with pytest.raises(ArtelvynError, match="Match the master"):
        studio.resolve(spec.model_copy(update={"geometry": new_view}))

    class PoseProvider(FixtureProvider):
        def execute(self, plan, context, reference, *, pose_guide=None):
            assert plan.prompt.condition_image == master.artifacts[0].sha256
            with read_png(reference) as initial, read_png(pose_guide) as guide_image:
                assert initial.size == guide_image.size == (768, 768)
                assert initial.getpixel((0, 0)) == (0, 255, 128, 255)
                assert guide_image.getpixel((0, 0)) == (0, 0, 0, 255)
                assert guide_image.getpixel((384, 230)) == (255, 85, 0, 255)
            result = super().execute(plan, context, reference)
            graph = comfy_graph(plan, "base.safetensors", None, 1, "@reference",
                                controlnet="guide.safetensors", guide_name="@pose-guide")
            return ImageResult(result.png, result.version, graph, result.licenses, result.components)

    pose_job = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
    assert Worker(studio, image_provider=PoseProvider()).serve(once=True) == 1
    pose_digest, manifest = studio.manifest_for_job(pose_job.job_id)
    assert manifest.qa.passed
    assert manifest.resolved_spec.pose_inputs.guide == descriptor
    assert manifest.resolved_spec.pose_inputs.character_manifest == master_digest
    assert manifest.resolved_spec.dependency_manifests == (master_digest,)
    recipe = next(item for item in manifest.artifacts if item.role == "generation-recipe")
    graph = json.loads(studio.blobs.read(spec.project_id, recipe.sha256))
    assert graph["5"]["class_type"] == "VAEEncode"
    assert graph["8"]["inputs"]["positive"] == ["13", 0]
    assert graph["8"]["inputs"]["negative"] == ["13", 1]
    assert graph["13"]["inputs"]["image"] == ["11", 0]
    assert not manifest.provenance.licenses[-1].commercial_use_reviewed

    studio.review(spec.project_id, ReviewRequest(manifest_digest=pose_digest, decision="approved"))
    export = ExportRequest(manifest_digest=pose_digest, destination="generated")
    with pytest.raises(ArtelvynError, match="commercial-use review"):
        studio.plan_export(spec.project_id, export)
    animation = AnimationSpec(project_id=spec.project_id, asset_id="step", name="Step", description="One step",
                              kind="sprite-animation", style_id=spec.style_id, character=master.asset,
                              frames=(AnimationFrame(source=manifest.asset, duration_ms=80),))
    assert studio.resolve(animation).animation_inputs.frame_manifests == (pose_digest,)
    with pytest.raises(ArtelvynError, match="different character master"):
        studio.resolve(animation.model_copy(update={"character": manifest.asset}))

    dataset = DatasetSpec(project_id=spec.project_id, asset_id="poses", name="Poses", description="Original poses",
                          kind="training-dataset", style_id=spec.style_id,
                          items=(DatasetItem(source=DatasetAsset(kind="asset", asset=manifest.asset, artifact="sprite.png"),
                                             training_rights="Test use", training_rights_confirmed=True),))
    assert studio.resolve(dataset).dataset_inputs[0].manifest == pose_digest
    revoked_job = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
    studio.review(spec.project_id, ReviewRequest(manifest_digest=master_digest, decision="rejected"))
    assert Worker(studio, image_provider=PoseProvider()).serve(once=True) == 1
    assert studio.status(revoked_job.job_id).error["code"] == "REVIEW_REQUIRED"
    with pytest.raises(ArtelvynError, match="Approve test-orc"):
        studio.plan_export(spec.project_id, export)
    with pytest.raises(ArtelvynError, match="Approve test-orc"):
        studio.resolve(dataset)


def test_existing_requests_omit_default_pose_fields_for_retries(studio):
    spec = sprite_spec()
    submission = JobSubmission(request_id=uuid4(), spec=spec)
    assert "pose" not in json.loads(encode(submission))["spec"]
    assert "pose_inputs" not in json.loads(encode(studio.resolve(spec)))
    previous = studio.submit(submission)
    assert studio.submit(JobSubmission.model_validate_json(encode(submission))) == previous


def test_pose_guide_requires_connected_normalized_joints():
    with pytest.raises(ValidationError, match="visible limb"):
        PoseGuide(canvas_px=(768, 768), joints={"neck": (0.5, 0.3), "left-ankle": (0.6, 0.85)})
    with pytest.raises(ValidationError):
        PoseGuide(canvas_px=(768, 768), joints={"neck": (1.5, 0.3), "right-shoulder": (0.6, 0.32)})


def test_studio_routes_and_reference_upload_preserve_project_scope(studio):
    app = create_app(studio, "admin")
    writer = create_grant(studio, "game-one", {"read", "reference.write"})
    reader = create_grant(studio, "game-one", {"read", "generate"})
    content = png_bytes(Image.new("RGB", (8, 8), "blue"))
    rights = "Original texture · Türkçe"
    headers = {"Authorization": "Bearer " + writer, "Content-Type": "image/png", "X-Artelvyn-Rights": quote(rights)}
    endpoint = "/v1/projects/game-one/references/test-image"
    with TestClient(app) as api:
        page = api.get("/studio")
        assert page.status_code == 200 and "Artelvyn" in page.text
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
        assert api.get("/studio/studio.js").status_code == 200
        assert api.get("/studio/service.token").status_code == 404
        assert api.get("/v1/projects", headers=headers).json()[0]["project_id"] == "game-one"
        assert api.get("/v1/projects/game-two/assets", headers=headers).status_code == 403
        refused = api.put(endpoint, headers={**headers, "Authorization": "Bearer " + reader}, content=content)
        assert refused.status_code == 403
        created = api.put(endpoint, headers=headers, content=content)
        assert created.status_code == 201 and created.json()["rights"] == rights
        assert api.put(endpoint, headers=headers, content=content).json() == created.json()
        assert api.get(endpoint, headers=headers).headers["content-type"] == "image/png"
        assert api.get("/v1/projects/game-one/references", headers=headers).json() == [created.json()]
        assert api.get("/v1/projects/game-two/references/test-image", headers=headers).status_code == 403


def test_style_updates_need_a_matching_grant_and_preserve_old_versions(studio):
    writer = {"Authorization": "Bearer " + create_grant(studio, "game-one", {"read", "style.write"})}
    reader = {"Authorization": "Bearer " + create_grant(studio, "game-one", {"read", "generate"})}
    original = studio.style("game-one", "medieval")
    draft = original.model_copy(update={"version": "1.0.1", "defaults": Art(palette=("#203C45", "#B5CC8C"))})
    body = draft.model_dump(mode="json")
    styles = "/v1/projects/game-one/styles"
    with TestClient(create_app(studio, "admin")) as api:
        assert api.post(styles, headers=reader, json=body).status_code == 403
        assert api.post(styles, headers=writer, json={**body, "project_id": "game-two"}).status_code == 403
        assert api.post("/v1/projects/game-two/styles", headers=writer, json={**body, "project_id": "game-two"}).status_code == 403
        assert api.post(styles, headers=writer, json=body).json() == body
        assert api.post(styles, headers=writer, json=body).status_code == 201
        assert api.post(styles, headers=writer, json={**body, "defaults": {"palette": ["#000000", "#FFFFFF"]}}).status_code == 409
        assert api.get(styles, headers=reader).json() == [body]
        assert api.get(f"{styles}/medieval", headers=reader, params={"version": "1.0.0"}).json() == original.model_dump(mode="json")


def test_readers_find_exact_revisions_in_their_project(studio):
    spec = sprite_spec().model_copy(update={"name": "Crimson Straße Scout"})
    job = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
    newer = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
    foreign = studio.submit(JobSubmission(request_id=uuid4(), spec=sprite_spec("game-two")))
    worker = Worker(studio, image_provider=FixtureProvider())
    for _ in range(3):
        assert worker.serve(once=True) == 1
    digest, manifest = studio.manifest_for_job(job.job_id)
    studio.review("game-one", ReviewRequest(manifest_digest=digest, decision="approved"))
    grant = create_grant(studio, "game-one", {"read"})
    auth = {"Authorization": "Bearer " + grant}
    assets = "/v1/projects/game-one/assets"
    with TestClient(create_app(studio, "admin")) as api:
        found = api.get(assets, headers=auth, params={"query": "  CRIMSON STRASSE ", "decision": "approved", "limit": 1}).json()
        assert len(found) == 1 and found[0]["manifest_digest"] == digest
        assert api.get(assets, headers=auth, params={"query": "orc", "kind": "watchtower"}).json() == []
        unreviewed = api.get(assets, headers=auth, params={"query": "orc", "decision": "unreviewed"}).json()
        assert [item["asset"]["revision"] for item in unreviewed] == [2]
        exact = api.get(f"{assets}/by-revision/test-orc/1", headers=auth).json()
        assert exact["manifest_digest"] == digest and exact["manifest"] == manifest.model_dump(mode="json")
        assert api.get(f"{assets}/by-revision/test-orc/3", headers=auth).status_code == 404
        assert api.get(f"{assets}/by-revision/test-orc/9223372036854775808", headers=auth).status_code == 422
        assert api.get("/v1/projects/game-two/assets/by-revision/test-orc/1", headers=auth).status_code == 403
        assert api.get("/v1/projects/game-one/jobs", headers=auth, params={"limit": 1}).json()[0]["job_id"] == str(newer.job_id)
        for method, suffix in (("GET", ""), ("GET", "/manifest"), ("POST", "/cancel")):
            denied = api.request(method, f"/v1/jobs/{foreign.job_id}{suffix}", headers={"Authorization": "Bearer admin"},
                                 params={"project_id": "game-one"})
            assert denied.status_code == 403


def test_project_init_preserves_existing_configuration(tmp_path):
    root = tmp_path / "game"
    root.mkdir()
    home = tmp_path / "studio"
    runner = CliRunner()
    arguments = ["--home", str(home), "project", "init", "--root", str(root), "--project", "new-game", "--json"]
    result = runner.invoke(cli_app, arguments + ["--destination", "Assets/Generated"])
    assert result.exit_code == 0, result.output
    path = root / "artelvyn.json"
    original = path.read_bytes()
    assert json.loads(result.output)["config"] == str(path)
    assert Studio(home).project("new-game")[1].destinations == {"generated": "Assets/Generated"}
    assert runner.invoke(cli_app, arguments).exit_code == 0
    assert runner.invoke(cli_app, arguments + ["--destination", "different"]).exit_code != 0
    assert path.read_bytes() == original


def test_project_onboarding_derives_id_and_rolls_back_a_failed_config_write(tmp_path, monkeypatch):
    root = tmp_path / "New Game"
    root.mkdir()
    studio = Studio(tmp_path / "studio")
    config_path = root / "artelvyn.json"
    real_open = type(config_path).open

    def inaccessible(path, mode="r", *args, **kwargs):
        if path == config_path and mode == "x":
            raise PermissionError("fixture: cannot create the config")
        return real_open(path, mode, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(type(config_path), "open", inaccessible)
        with pytest.raises(PermissionError):
            studio.initialize_project(root)
    assert studio.projects(None) == ()
    path, config = studio.initialize_project(root)
    assert path == config_path and config.project_id == "new-game"
    assert config.destinations == {"generated": "generated/artelvyn"}
    original = path.read_bytes()
    assert studio.initialize_project(root) == (path, config)
    assert path.read_bytes() == original
