import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from artelvyn.api import create_app, create_grant
from artelvyn.config import Settings
from artelvyn.domain import ImageMeshSpec, JobSubmission, LicenseEvidence, ProjectConfig, SpriteSpec, StyleProfile
from artelvyn.errors import ArtelvynError
from artelvyn.pixels import png_bytes
from artelvyn.providers import ImageResult
from artelvyn.remote import RemoteWorker, loopback_url
from artelvyn.storage import digest, encode
from artelvyn.studio import Studio
from artelvyn.triposr import MODEL_FILES, MODEL_REVISION, SOURCE_SHA256
from artelvyn.worker import Worker


CHECKPOINT = "a" * 64
LEASE_S = 30


class Clock:
    def __init__(self):
        self.now = time.time()

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def studio(tmp_path):
    home = tmp_path / "studio"
    home.mkdir()
    license = {"identifier": "Fixture", "source": "synthetic", "terms": "Test use", "commercial_use_reviewed": True}
    (home / "settings.json").write_bytes(encode({
        "comfy": {"version": "0.3.10", "model_root": str(tmp_path / "models"),
                  "recipes": {"sdxl-pixel": {"checkpoint": {"name": "pixel.safetensors", "sha256": CHECKPOINT,
                                                            "license": license}}}},
        "triposr": {"python": str(tmp_path / "python"), "source_archive": str(tmp_path / "source.zip"),
                    "model_root": str(tmp_path), "commercial_use_reviewed": True},
        "remote": {"workflows": ["sdxl-pixel", "triposr-mesh"], "lease_s": LEASE_S},
    }))
    service = Studio(home)
    for project in ("game-one", "game-two"):
        root = tmp_path / project
        root.mkdir()
        service.register_project(root, ProjectConfig(project_id=project, destinations={"generated": "Assets/Artelvyn"}))
        service.add_style(StyleProfile(project_id=project, style_id="medieval", version="1.0.0",
                                       defaults={"palette": ("#283D26", "#648844", "#A33F32")}, locked_fields=("palette",)))
    return service


def submit_sprite(studio, project="game-one"):
    spec = SpriteSpec(project_id=project, asset_id="remote-orc", name="Orc", kind="pixel-sprite",
                      description="Orc with red cloth", style_id="medieval")
    return studio.submit(JobSubmission(request_id=uuid4(), spec=spec))


class GpuProvider:
    """Stands in for ComfyUI on the GPU machine."""

    def __init__(self, *, checkpoint=CHECKPOINT, on_execute=None):
        self.checkpoint = checkpoint
        self.on_execute = on_execute
        self.calls = 0

    def execute(self, plan, context, reference):
        self.calls += 1
        if self.on_execute:
            self.on_execute(context)
        image = Image.new("RGBA", (768, 768), (0, 255, 128, 255))
        painter = ImageDraw.Draw(image)
        painter.rectangle((264, 136, 490, 644), fill="#648844")
        painter.rectangle((300, 340, 450, 505), fill="#A33F32")
        # The studio must ignore licenses and graphs reported by the worker.
        licenses = (LicenseEvidence(identifier="Worker claim", source="remote", terms="ignored", commercial_use_reviewed=True),)
        return ImageResult(png_bytes(image), "0.3.10", {"graph": "remote"}, licenses,
                           {"checkpoints/pixel.safetensors": self.checkpoint, "pytorch": "2.5.1+cu124"})


def apps(studio, clock, project="game-one"):
    token = create_grant(studio, project, {"worker"})
    app = create_app(studio, "admin", clock=clock)
    return TestClient(app, headers={"Authorization": "Bearer " + token}), TestClient(app, headers={"Authorization": "Bearer admin"})


def remote_worker(http, tmp_path, provider=None, mesh_runner=None, capabilities=("comfyui",), clock=time.monotonic):
    return RemoteWorker(http, Settings(), worker_id="gpu-box", capabilities=capabilities, scratch=tmp_path / "gpu-scratch",
                        image_provider=provider or GpuProvider(), mesh_runner=mesh_runner, clock=clock)


def claim(http, capabilities=("comfyui",)):
    response = http.post("/v1/remote/claim", json={"worker_id": "gpu-box", "capabilities": list(capabilities)})
    assert response.status_code in (200, 204), response.text
    return response.json() if response.status_code == 200 else None


def test_remote_sprite_runs_end_to_end_and_the_studio_owns_the_result(studio, tmp_path):
    with pytest.raises(ArtelvynError, match="cannot carry"):
        create_grant(studio, "game-one", {"worker", "read"})
    job = submit_sprite(studio)

    class Untouchable:
        def execute(self, *args, **kwargs):
            raise AssertionError("A routed job must not run on the local worker")

    assert Worker(studio, image_provider=Untouchable()).serve(once=True) == 0
    assert studio.status(job.job_id).state == "queued"

    clock = Clock()
    http, admin = apps(studio, clock)
    assert http.get("/v1/projects/game-one/assets").status_code == 403
    assert http.get(f"/v1/jobs/{job.job_id}").status_code == 403
    assert http.post("/v1/projects/game-one/assets/review", json={"manifest_digest": "0" * 64, "decision": "approved"}).status_code == 403
    assert claim(http, ("triposr",)) is None

    provider = GpuProvider()
    assert remote_worker(http, tmp_path, provider).run_once() == job.job_id
    assert provider.calls == 1
    status = studio.status(job.job_id)
    assert status.state == "succeeded", status.error
    receipt = admin.get(f"/v1/jobs/{job.job_id}/manifest").json()
    manifest = receipt["manifest"]
    assert manifest["qa"]["passed"]
    provenance = manifest["provenance"]
    assert provenance["provider"] == "comfyui"
    assert provenance["components"]["remote_worker"] == "gpu-box"
    assert provenance["components"]["checkpoints/pixel.safetensors"] == CHECKPOINT
    assert [item["identifier"] for item in provenance["licenses"]] == ["Fixture"]
    raw = next(item for item in manifest["artifacts"] if item["role"] == "generation-recipe")
    graph = admin.get(f"/v1/projects/game-one/assets/{receipt['manifest_digest']}/artifacts/{raw['sha256']}").json()
    assert graph != {"graph": "remote"} and "pixel.safetensors" in str(graph)
    events = [item["message"] for item in admin.get(f"/v1/jobs/{job.job_id}/events").json()]
    assert "Remote worker gpu-box claimed the job" in events
    assert not (studio.home / "remote" / str(job.job_id)).exists()
    assert remote_worker(http, tmp_path).run_once() is None


def test_expired_leases_requeue_then_fail_and_stale_workers_are_refused(studio):
    job = submit_sprite(studio)
    clock = Clock()
    http, _ = apps(studio, clock)
    first = claim(http)
    assert first["job_id"] == str(job.job_id) and studio.status(job.job_id).state == "running"
    lease = {"X-Artelvyn-Lease": first["lease_id"]}
    assert http.post(f"/v1/remote/jobs/{job.job_id}/heartbeat", headers={"X-Artelvyn-Lease": "x" * 40}).status_code == 409
    clock.now += LEASE_S - 1
    beat = http.post(f"/v1/remote/jobs/{job.job_id}/heartbeat", headers=lease)
    assert beat.status_code == 200 and beat.json()["cancel_requested"] is False
    clock.now += LEASE_S - 1
    assert studio.status(job.job_id).state == "running"

    clock.now += 2
    assert http.post(f"/v1/remote/jobs/{job.job_id}/heartbeat", headers=lease).status_code == 409
    assert studio.status(job.job_id).state == "queued"
    png = b"late result"
    assert http.put(f"/v1/remote/jobs/{job.job_id}/uploads/{digest(png)}", headers=lease, content=png).status_code == 409

    second = claim(http)
    assert second["job_id"] == str(job.job_id) and second["lease_id"] != first["lease_id"]
    clock.now += LEASE_S + 1
    assert claim(http) is None
    status = studio.status(job.job_id)
    assert status.state == "failed" and status.error["code"] == "REMOTE_LEASE_EXPIRED"

    # The local worker's poll also sweeps lapsed leases, using wall-clock time.
    other = submit_sprite(studio)
    clock.now = time.time() - LEASE_S - 5
    assert claim(http)["job_id"] == str(other.job_id)
    assert Worker(studio).serve(once=True) == 0
    assert studio.status(other.job_id).state == "queued"


def test_cancellation_reaches_the_remote_worker_through_its_heartbeat(studio, tmp_path):
    job = submit_sprite(studio)
    clock = Clock()
    http, _ = apps(studio, clock)
    ticks = iter(range(0, 10_000, LEASE_S))

    def cancel_midway(context):
        studio.cancel(job.job_id)
        context.check()

    worker = remote_worker(http, tmp_path, GpuProvider(on_execute=cancel_midway), clock=lambda: next(ticks))
    assert worker.run_once() == job.job_id
    status = studio.status(job.job_id)
    assert status.state == "cancelled" and status.revision is None


def test_tampered_or_mismatched_uploads_are_rejected(studio, tmp_path):
    clock = Clock()
    http, _ = apps(studio, clock)
    outsider, _ = apps(studio, clock, project="game-two")

    job = submit_sprite(studio)
    task = claim(http)
    lease = {"X-Artelvyn-Lease": task["lease_id"]}
    base = f"/v1/remote/jobs/{job.job_id}"
    assert outsider.post(f"{base}/heartbeat", headers=lease).status_code == 403
    assert http.get(f"{base}/inputs/{'0' * 64}", headers=lease).status_code == 404
    tampered = http.put(f"{base}/uploads/{digest(b'original')}", headers=lease, content=b"tampered")
    assert tampered.status_code == 422 and tampered.json()["error"]["code"] == "INTEGRITY_FAILED"
    result = {"capability": "comfyui", "png": digest(b"never uploaded"), "comfyui_version": "0.3.10",
              "pytorch_version": "2.5.1", "weights": {"checkpoints/pixel.safetensors": CHECKPOINT}}
    finished = http.post(f"{base}/complete", headers=lease, json={"result": result})
    assert finished.json()["state"] == "failed" and finished.json()["error"]["code"] == "MISSING_ARTIFACT"
    assert http.post(f"{base}/complete", headers=lease, json={"result": result}).status_code == 409

    job = submit_sprite(studio)
    task = claim(http)
    lease = {"X-Artelvyn-Lease": task["lease_id"]}
    base = f"/v1/remote/jobs/{job.job_id}"
    png = GpuProvider().execute(None, None, None).png
    assert http.put(f"{base}/uploads/{digest(png)}", headers=lease, content=png).status_code == 204
    (studio.home / "remote" / str(job.job_id) / "outputs" / digest(png)).write_bytes(b"swapped on disk")
    finished = http.post(f"{base}/complete", headers=lease, json={"result": {**result, "png": digest(png)}}).json()
    assert finished["state"] == "failed" and finished["error"]["code"] == "INTEGRITY_FAILED"

    job = submit_sprite(studio)
    assert remote_worker(http, tmp_path, GpuProvider(checkpoint="b" * 64)).run_once() == job.job_id
    status = studio.status(job.job_id)
    assert status.state == "failed" and status.error["code"] == "REMOTE_MISMATCH"


def test_remote_mesh_reports_must_match_the_pinned_triposr_runtime(studio, tmp_path):
    with Image.new("RGBA", (64, 64)) as cutout:
        ImageDraw.Draw(cutout).rectangle((12, 8, 52, 48), fill="#648844")
        studio.register_reference_bytes("game-one", "lantern", png_bytes(cutout), "Original", commercial_use_reviewed=True)
    spec = ImageMeshSpec(project_id="game-one", asset_id="lantern", name="Lantern", description="Green lantern",
                         style_id="medieval", kind="image-to-3d", reference_id="lantern")
    job = studio.submit(JobSubmission(spec=spec, request_id=uuid4()))
    received = []

    def gpu_triposr(settings, spec, image, context):
        received.append(image)
        (context.directory / "reconstructed.glb").write_bytes(b"glTF")
        (context.directory / "preview.png").write_bytes(b"png")
        return {"source_sha256": SOURCE_SHA256, "model_revision": MODEL_REVISION, "runner_sha256": "c" * 64, **MODEL_FILES,
                "pytorch": "2.5.1", "cuda": "12.4", "gpu": "NVIDIA RTX 4090", "peak_allocated_bytes": "1", "source_triangles": "9"}

    http, _ = apps(studio, Clock())
    assert remote_worker(http, tmp_path, mesh_runner=gpu_triposr, capabilities=("triposr",)).run_once() == job.job_id
    assert received == [studio.reference_png("game-one", "lantern")]
    status = studio.status(job.job_id)
    assert status.state == "failed" and status.error["code"] == "REMOTE_MISMATCH"


def test_remote_workers_only_reach_the_studio_through_loopback():
    assert loopback_url("http://127.0.0.1:8770/") == "http://127.0.0.1:8770"
    for url in ("https://127.0.0.1:8770", "http://studio.lan:8770", "http://0.0.0.0:8770", "http://127.0.0.1:8770/v1"):
        with pytest.raises(ArtelvynError, match="SSH"):
            loopback_url(url)
