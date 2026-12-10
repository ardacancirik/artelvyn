"""Optional remote GPU workers.

The studio leases the GPU step of a routed job to a remote worker, stages the provider inputs by digest, and accepts
only digest-checked uploads. Completion re-runs the normal local post-processing, QA and publish path with providers
that return the uploaded bytes, so the studio re-validates everything the remote worker returns.
"""
from __future__ import annotations

import json
import logging
import secrets
import shutil
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import httpx

from .config import RemoteSettings, Settings
from .domain import (
    REMOTE_FAILURES, ImageMeshSpec, JobStatus, RemoteClaim, RemoteCompletion, RemoteFailure, RemoteImageResult,
    RemoteLease, RemoteMeshResult, RemoteTask, ResolvedSpec, SpriteSpec, Workflow,
)
from .errors import ArtelvynError, JobCancelled
from .providers import ComfyProvider, ImageProvider, ImageResult, StepContext
from .storage import atomic_write, digest, encode, safe_path, sha256_file
from .studio import Studio
from .triposr import MODEL_FILES, MODEL_REVISION, RUNNER, SOURCE_SHA256, run_triposr
from .worker import Worker, claim_ready, expire_remote_leases


logger = logging.getLogger(__name__)
CAPABILITY = {"sdxl-pixel": "comfyui", "sdxl-pose": "comfyui", "sd15": "comfyui", "triposr-mesh": "triposr"}
MAX_UPLOAD = 64 * 1024**2
MAX_UPLOADS = 4
RETRYABLE = {"CANCELLED", "PROVIDER_BUSY", "PROVIDER_TIMEOUT", "RESOURCE_EXHAUSTED"}
MESH_RUNTIME = {"pytorch", "cuda", "gpu", "peak_allocated_bytes", "source_triangles"}
MESH_OPTIONAL = {"xatlas", "fast_simplification", "cleanup_vertices_moved"}
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _lease_error() -> ArtelvynError:
    return ArtelvynError("CONFLICT", "The remote lease expired or belongs to another worker")


class RemoteQueue:
    """Studio-side lease bookkeeping. Every method runs in the studio process that owns the registry."""

    def __init__(self, studio: Studio, clock: Callable[[], float] = time.time):
        self.studio = studio
        self.clock = clock

    def _settings(self) -> RemoteSettings:
        if self.studio.settings.remote is None:
            raise ArtelvynError("REMOTE_DISABLED", "Remote workers are not enabled in the studio settings.json")
        return self.studio.settings.remote

    def _staging(self, job_id: str) -> Path:
        return safe_path(self.studio.home, f"remote/{job_id}")

    def claim(self, project_id: str | None, claim: RemoteClaim) -> RemoteTask | None:
        settings = self._settings()
        workflows = tuple(item for item in settings.workflows if CAPABILITY[item] in claim.capabilities)
        lease_id = secrets.token_urlsafe(32)
        with self.studio.registry.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            expire_remote_leases(self.studio, connection, self.clock())
            row = claim_ready(self.studio, connection, remote=True, project_id=project_id, workflows=workflows)
            if row is None:
                return None
            plan = ResolvedSpec.model_validate_json(row["plan"])
            capability = CAPABILITY[plan.workflow_id]
            connection.execute("UPDATE jobs SET state='running',stage='remote',attempts=attempts+1 WHERE id=?", (row["id"],))
            connection.execute("INSERT INTO remote_leases VALUES(?,?,?,?,?,?,?)",
                               (row["id"], digest(lease_id.encode()), claim.worker_id, capability, "{}",
                                self.clock() + settings.lease_s, "staging"))
            self.studio._event(connection, row["id"], "remote", f"Remote worker {claim.worker_id} claimed the job")
        try:
            inputs = self._stage_inputs(row["id"], plan)
        except ArtelvynError as exc:
            self._end(row["id"], exc)
            return None
        except Exception:
            logger.exception("Could not stage remote inputs for %s", row["id"])
            self._end(row["id"], ArtelvynError("INTERNAL_ERROR", "The studio could not stage the remote inputs"))
            return None
        expires = self.clock() + settings.lease_s
        with self.studio.registry.connect() as connection:
            connection.execute("UPDATE remote_leases SET inputs=?,expires_at=?,state='active' WHERE job_id=? AND state='staging'",
                               (encode(inputs), expires, row["id"]))
        workflow = Workflow.model_validate_json(row["workflow"])
        return RemoteTask(job_id=row["id"], lease_id=lease_id, lease_s=settings.lease_s, lease_expires_at=expires,
                          capability=capability, plan=plan, timeout_s=workflow.steps[0].timeout_s, inputs=inputs)

    def _stage_inputs(self, job_id: str, plan: ResolvedSpec) -> dict[str, str]:
        worker = Worker(self.studio)
        if isinstance(plan.spec, SpriteSpec):
            config = self.studio.settings.comfy
            if plan.provider_settings_sha256 != (digest(encode(config)) if config is not None else None):
                raise ArtelvynError("CONFLICT", "Comfy configuration changed after submission. Submit a new job.")
            reference, guide = worker.image_inputs(plan)
            with TemporaryDirectory() as scratch:
                # Fail early when the studio has no pinned recipe to check the remote result against.
                ComfyProvider(config, self.studio.home / "comfy-graphs").prepare(
                    plan, StepContext(Path(scratch), 1, lambda: False, lambda _: None), reference, guide, verify_files=False)
            staged = {"reference": reference, "pose_guide": guide}
        elif isinstance(plan.spec, ImageMeshSpec):
            if plan.provider_settings_sha256 != self.studio.image_mesh_provider_hash(plan.spec):
                raise ArtelvynError("CONFLICT", "The image-to-3D runtime configuration changed. Submit a new job.")
            staged = {"image": worker.mesh_input(plan)[0]}
        else:
            raise ArtelvynError("UNSUPPORTED_CAPABILITY", "Only GPU workflows can run on a remote worker")
        inputs = {}
        for role, content in staged.items():
            if content is not None:
                value = digest(content)
                atomic_write(self._staging(job_id) / "inputs" / value, content)
                inputs[role] = value
        return inputs

    def sweep(self) -> None:
        """Commit lease expiry on its own, so a refused stale request cannot roll it back."""
        with self.studio.registry.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            expire_remote_leases(self.studio, connection, self.clock())

    def _lease(self, connection: sqlite3.Connection, job_id: str, lease_id: str, project_id: str | None) -> sqlite3.Row:
        row = connection.execute(
            "SELECT remote_leases.*, jobs.project_id, jobs.cancel_requested, jobs.attempts FROM remote_leases "
            "JOIN jobs ON jobs.id=remote_leases.job_id WHERE remote_leases.job_id=? AND remote_leases.state='active'",
            (job_id,)).fetchone()
        if (row is None or row["expires_at"] <= self.clock()
                or not secrets.compare_digest(row["lease_sha"], digest(lease_id.encode()))):
            raise _lease_error()
        if project_id is not None and row["project_id"] != project_id:
            raise ArtelvynError("FORBIDDEN", "This job belongs to a different project")
        return row

    def heartbeat(self, job_id: str, lease_id: str, project_id: str | None) -> RemoteLease:
        settings = self._settings()
        self.sweep()
        with self.studio.registry.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._lease(connection, job_id, lease_id, project_id)
            expires = self.clock() + settings.lease_s
            connection.execute("UPDATE remote_leases SET expires_at=? WHERE job_id=?", (expires, job_id))
            return RemoteLease(lease_expires_at=expires, cancel_requested=bool(row["cancel_requested"]))

    def input(self, job_id: str, lease_id: str, project_id: str | None, sha256: str) -> bytes:
        self.sweep()
        with self.studio.registry.connect() as connection:
            row = self._lease(connection, job_id, lease_id, project_id)
        if sha256 not in json.loads(row["inputs"]).values():
            raise ArtelvynError("NOT_FOUND", "This digest is not an input of the leased job")
        data = (self._staging(job_id) / "inputs" / sha256).read_bytes()
        if digest(data) != sha256:
            raise ArtelvynError("INTEGRITY_FAILED", "A staged input failed hash verification")
        return data

    def upload(self, job_id: str, lease_id: str, project_id: str | None, sha256: str, content: bytes) -> None:
        self.sweep()
        with self.studio.registry.connect() as connection:
            self._lease(connection, job_id, lease_id, project_id)
        if digest(content) != sha256:
            raise ArtelvynError("INTEGRITY_FAILED", "The uploaded bytes do not match the declared SHA-256 digest")
        outputs = self._staging(job_id) / "outputs"
        if not (outputs / sha256).is_file() and outputs.is_dir() and len(list(outputs.iterdir())) >= MAX_UPLOADS:
            raise ArtelvynError("CONFLICT", f"A remote job may stage at most {MAX_UPLOADS} uploads")
        atomic_write(outputs / sha256, content)

    def fail(self, job_id: str, lease_id: str, project_id: str | None, failure: RemoteFailure) -> JobStatus:
        self.sweep()
        with self.studio.registry.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._lease(connection, job_id, lease_id, project_id)
            connection.execute("DELETE FROM remote_leases WHERE job_id=?", (job_id,))
            if row["cancel_requested"]:
                state, error = "cancelled", JobCancelled()
            elif failure.code in RETRYABLE and row["attempts"] < 2:
                state, error = "queued", None
            else:
                state = "failed"
                error = ArtelvynError(failure.code, f"The remote worker {row['worker_id']} reported {failure.code}",
                                      retryable=failure.code in RETRYABLE)
            connection.execute("UPDATE jobs SET state=?,stage=?,error=? WHERE id=?",
                               (state, state, encode(error.as_dict()) if error else None, job_id))
            self.studio._event(connection, job_id, state, f"Remote worker {row['worker_id']} reported {failure.code}")
        shutil.rmtree(self._staging(job_id), ignore_errors=True)
        return self.studio.status(job_id)

    def complete(self, job_id: str, lease_id: str, project_id: str | None, completion: RemoteCompletion) -> JobStatus:
        self.sweep()
        with self.studio.registry.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            lease = self._lease(connection, job_id, lease_id, project_id)
            connection.execute("UPDATE remote_leases SET state='completing' WHERE job_id=?", (job_id,))
            job = self.studio._job(connection, job_id)
        try:
            result = completion.result
            inputs = json.loads(lease["inputs"])
            worker = Worker(self.studio, image_provider=StagedImage(self, job_id, lease["worker_id"], inputs, result),
                            mesh_runner=StagedMesh(self, job_id, lease["worker_id"], inputs, result))
            if result.capability != lease["capability"]:
                worker._fail(job_id, ArtelvynError("REMOTE_MISMATCH", "The remote result is for a different provider"))
            else:
                worker._run(job)
        finally:
            with self.studio.registry.connect() as connection:
                connection.execute("DELETE FROM remote_leases WHERE job_id=?", (job_id,))
                connection.execute("UPDATE jobs SET state='failed',stage='failed',error=? WHERE id=? AND state='running'",
                                   (encode(ArtelvynError("INTERNAL_ERROR", "Remote completion stopped").as_dict()), job_id))
            shutil.rmtree(self._staging(job_id), ignore_errors=True)
        return self.studio.status(job_id)

    def staged_output(self, job_id: str, sha256: str) -> bytes:
        try:
            data = (self._staging(job_id) / "outputs" / sha256).read_bytes()
        except FileNotFoundError as exc:
            raise ArtelvynError("MISSING_ARTIFACT", "The remote result names an output that was never uploaded") from exc
        if digest(data) != sha256:
            raise ArtelvynError("INTEGRITY_FAILED", "A staged remote output failed hash verification")
        return data

    def _end(self, job_id: str, error: ArtelvynError) -> None:
        with self.studio.registry.connect() as connection:
            connection.execute("DELETE FROM remote_leases WHERE job_id=?", (job_id,))
        Worker(self.studio)._fail(job_id, error)
        shutil.rmtree(self._staging(job_id), ignore_errors=True)


def _check_input(inputs: dict[str, str], role: str, content: bytes | None) -> None:
    if (digest(content) if content is not None else None) != inputs.get(role):
        raise ArtelvynError("INTEGRITY_FAILED", "The provider inputs changed after the remote claim")


class StagedImage:
    """Return an uploaded ComfyUI image after checking it against the studio's own pinned recipe."""

    def __init__(self, queue: RemoteQueue, job_id: str, worker_id: str, inputs: dict[str, str], result):
        self.queue, self.job_id, self.worker_id, self.inputs, self.result = queue, job_id, worker_id, inputs, result

    def execute(self, plan: ResolvedSpec, context: StepContext, reference: bytes | None, *,
                pose_guide: bytes | None = None) -> ImageResult:
        result = self.result
        assert isinstance(result, RemoteImageResult)
        _check_input(self.inputs, "reference", reference)
        _check_input(self.inputs, "pose_guide", pose_guide)
        studio = self.queue.studio
        prepared = ComfyProvider(studio.settings.comfy, studio.home / "comfy-graphs").prepare(
            plan, context, reference, pose_guide, verify_files=False)
        if result.comfyui_version != prepared.settings.version:
            raise ArtelvynError("REMOTE_MISMATCH", "The remote ComfyUI version differs from the pinned version")
        weights = {key: value for key, value in prepared.components.items() if "/" in key}
        if result.weights != weights:
            raise ArtelvynError("REMOTE_MISMATCH", "The remote worker loaded weights that differ from the pinned recipe")
        png = self.queue.staged_output(self.job_id, result.png)
        components = {**prepared.components, "pytorch": result.pytorch_version, "remote_worker": self.worker_id}
        return ImageResult(png, result.comfyui_version, prepared.stable_graph, prepared.licenses, components)


class StagedMesh:
    """Write an uploaded TripoSR mesh and preview after checking the pinned runtime hashes."""

    def __init__(self, queue: RemoteQueue, job_id: str, worker_id: str, inputs: dict[str, str], result):
        self.queue, self.job_id, self.worker_id, self.inputs, self.result = queue, job_id, worker_id, inputs, result

    def __call__(self, settings, spec: ImageMeshSpec, content: bytes, context: StepContext) -> dict[str, str]:
        result = self.result
        assert isinstance(result, RemoteMeshResult)
        _check_input(self.inputs, "image", content)
        pinned = {"source_sha256": SOURCE_SHA256, "model_revision": MODEL_REVISION, "runner_sha256": sha256_file(RUNNER),
                  **MODEL_FILES}
        reported = dict(result.components)
        runtime = {key: reported.pop(key) for key in list(reported) if key in MESH_RUNTIME | MESH_OPTIONAL}
        if reported != pinned:
            raise ArtelvynError("REMOTE_MISMATCH", "The remote TripoSR source, model or runner differs from the pinned hashes")
        required = MESH_RUNTIME | ({"cleanup_vertices_moved"} if spec.surface_cleanup else set())
        if not required <= runtime.keys() or not all(runtime[key].isdigit() for key in
                                                    ("peak_allocated_bytes", "source_triangles", "cleanup_vertices_moved")
                                                    if key in runtime):
            raise ArtelvynError("REMOTE_MISMATCH", "The remote TripoSR runtime report is incomplete")
        atomic_write(context.directory / "reconstructed.glb", self.queue.staged_output(self.job_id, result.mesh))
        atomic_write(context.directory / "preview.png", self.queue.staged_output(self.job_id, result.preview))
        return {**pinned, **runtime, "remote_worker": self.worker_id}


def loopback_url(url: str) -> str:
    parts = httpx.URL(url)
    if parts.scheme != "http" or parts.host not in LOOPBACK_HOSTS or parts.userinfo or parts.path not in ("", "/") \
            or parts.query or parts.fragment:
        raise ArtelvynError("INVALID_INPUT", "Remote workers reach the studio through a loopback SSH forward such as "
                                             "http://127.0.0.1:8770")
    return url.rstrip("/")


class RemoteWorker:
    """Claim leased GPU steps from a studio, run them with local providers, and upload digest-addressed results."""

    def __init__(self, http: httpx.Client, settings: Settings, *, worker_id: str, capabilities: tuple[str, ...],
                 scratch: Path, graphs: Path | None = None, image_provider: ImageProvider | None = None,
                 mesh_runner=None, clock: Callable[[], float] = time.monotonic):
        self.http = http
        self.settings = settings
        self.claim_body = RemoteClaim(worker_id=worker_id, capabilities=capabilities)
        self.scratch = scratch
        self.comfy = image_provider or ComfyProvider(settings.comfy, graphs)
        self.mesh_runner = mesh_runner or run_triposr
        self.clock = clock

    def _request(self, method: str, path: str, *, lease: str | None = None, **kwargs) -> httpx.Response:
        headers = {"X-Artelvyn-Lease": lease} if lease else {}
        try:
            response = self.http.request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise ArtelvynError("SERVICE_NOT_READY", "The studio is unreachable. Check the SSH forward.", retryable=True) from exc
        if response.is_error:
            try:
                error = response.json().get("error", {})
            except ValueError:
                error = {}
            # Studio error text is shown to the operator but never acted on.
            raise ArtelvynError(str(error.get("code", "INVALID_REQUEST"))[:40], str(error.get("message", response.status_code))[:300])
        return response

    def run_once(self) -> UUID | None:
        response = self._request("POST", "/v1/remote/claim", json=self.claim_body.model_dump(mode="json"))
        if response.status_code == 204:
            return None
        task = RemoteTask.model_validate_json(response.content)
        base = f"/v1/remote/jobs/{task.job_id}"
        state = {"last": self.clock(), "cancelled": False}

        def cancelled() -> bool:
            if not state["cancelled"] and self.clock() - state["last"] >= task.lease_s / 3:
                try:
                    lease = RemoteLease.model_validate_json(self._request("POST", f"{base}/heartbeat", lease=task.lease_id).content)
                    state["cancelled"] = lease.cancel_requested
                except ArtelvynError as exc:
                    logger.warning("Stopping job %s after a failed heartbeat: %s", task.job_id, exc.code)
                    state["cancelled"] = True
                state["last"] = self.clock()
            return state["cancelled"]

        try:
            inputs = {}
            for role, value in task.inputs.items():
                data = self._request("GET", f"{base}/inputs/{value}", lease=task.lease_id).content
                if digest(data) != value:
                    raise ArtelvynError("INTEGRITY_FAILED", "A downloaded input failed hash verification")
                inputs[role] = data
            self.scratch.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix=f"{task.job_id}-", dir=self.scratch) as directory:
                context = StepContext(Path(directory), task.timeout_s, cancelled, lambda message: logger.info("%s", message))
                context.check()
                if task.capability == "comfyui":
                    if "pose_guide" in inputs:
                        image = self.comfy.execute(task.plan, context, inputs.get("reference"), pose_guide=inputs["pose_guide"])
                    else:
                        image = self.comfy.execute(task.plan, context, inputs.get("reference"))
                    context.check()
                    result = RemoteImageResult(
                        png=self._upload(base, task.lease_id, image.png), comfyui_version=image.version,
                        pytorch_version=image.components.get("pytorch", "unknown"),
                        weights={key: value for key, value in image.components.items() if "/" in key})
                else:
                    assert isinstance(task.plan.spec, ImageMeshSpec)
                    components = self.mesh_runner(self.settings.triposr, task.plan.spec, inputs["image"], context)
                    context.check()
                    root = Path(directory)
                    result = RemoteMeshResult(mesh=self._upload(base, task.lease_id, (root / "reconstructed.glb").read_bytes()),
                                              preview=self._upload(base, task.lease_id, (root / "preview.png").read_bytes()),
                                              components={key: str(value) for key, value in components.items()})
            body = RemoteCompletion(result=result).model_dump(mode="json")
            status = JobStatus.model_validate_json(self._request("POST", f"{base}/complete", lease=task.lease_id, json=body).content)
            logger.info("Job %s finished on the studio as %s", task.job_id, status.state)
        except JobCancelled:
            self._fail(base, task.lease_id, "CANCELLED")
        except ArtelvynError as exc:
            logger.warning("Remote job %s failed: %s", task.job_id, exc.code)
            self._fail(base, task.lease_id, exc.code if exc.code in REMOTE_FAILURES else "PROVIDER_FAILED")
        except Exception:
            logger.exception("Unexpected remote worker failure for %s", task.job_id)
            self._fail(base, task.lease_id, "INTERNAL_ERROR")
        return task.job_id

    def _upload(self, base: str, lease: str, content: bytes) -> str:
        value = digest(content)
        self._request("PUT", f"{base}/uploads/{value}", lease=lease, content=content)
        return value

    def _fail(self, base: str, lease: str, code: str) -> None:
        try:
            self._request("POST", f"{base}/fail", lease=lease, json={"code": code})
        except ArtelvynError as exc:
            logger.warning("The studio did not accept the failure report: %s", exc.code)

    def serve(self, stop: Callable[[], bool], *, poll_s: float = 5.0, once: bool = False) -> int:
        count = 0
        while not stop():
            try:
                job = self.run_once()
            except ArtelvynError as exc:
                if not exc.retryable and exc.code not in {"SERVICE_NOT_READY"}:
                    raise
                logger.warning("Waiting for the studio: %s", exc.code)
                job = None
            if job is not None:
                count += 1
            if once:
                break
            if job is None:
                deadline = time.monotonic() + poll_s
                while time.monotonic() < deadline and not stop():
                    time.sleep(0.2)
        return count
