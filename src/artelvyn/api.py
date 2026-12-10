import hmac
import json
import secrets
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated
from urllib.parse import unquote
from uuid import UUID

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import ARTCRAFT_APPS, find_artcraft, find_blender
from .domain import (
    ApplyExportRequest, PaintedPreviewRequest, AssetKind, AssetManifest, AssetSearch, AssetSpec, BatchReceipt, BatchSubmission, BatchValidation, Capabilities, Digest,
    ExportPlanReceipt, ExportReceipt, ExportRequest, Hardware, JobEvent, JobStatus, JobSubmission, LibraryItem, LibraryLimit,
    JointMapSuggestion, ManifestReceipt, ModelReadiness, ProjectConfig, RegisteredReference, RegisteredRig, RemoteClaim, RemoteCompletion,
    RemoteFailure, RemoteLease, ResolvedSpec, ReviewFilter, ReviewReceipt, ReviewRequest,
    RevisionNumber, Slug, SpriteComparison, SpriteComparisonRequest, StyleProfile, Version, Workflow,
)
from .errors import ArtelvynError
from .remote import MAX_UPLOAD, RemoteQueue
from .storage import digest, encode
from .studio import Studio
from .workflows import WORKFLOWS


SCOPES = {"read", "generate", "review", "export.plan", "export.apply", "reference.write", "style.write", "worker"}
HTTP_CODES = {
    "NOT_FOUND": 404, "FORBIDDEN": 403, "CONFLICT": 409, "REVIEW_REQUIRED": 409,
    "LICENSE_BLOCKED": 403, "VALIDATION_FAILED": 422, "MODEL_NOT_READY": 503, "REMOTE_DISABLED": 409,
}
LeaseHeader = Annotated[str, Header(alias="X-Artelvyn-Lease", min_length=32, max_length=128)]


@dataclass(frozen=True)
class Principal:
    project_id: str | None
    scopes: set[str]

    def require(self, scope: str, project_id: str | None = None) -> None:
        if scope not in self.scopes or (project_id is not None and self.project_id not in (None, project_id)):
            raise ArtelvynError("FORBIDDEN", "This credential cannot access the requested project or operation")


def local_token(home: Path, *, create: bool = False) -> str:
    location = home / "service.token"
    if create:
        home.mkdir(parents=True, exist_ok=True)
        try:
            with location.open("x", encoding="utf-8") as stream:
                stream.write(secrets.token_urlsafe(32))
        except FileExistsError:
            pass
    try:
        token = location.read_text(encoding="utf-8").strip()
    except FileNotFoundError as exc:
        raise ArtelvynError("SERVICE_NOT_READY", "Start the studio with artelvyn serve") from exc
    if not token:
        raise ArtelvynError("SERVICE_NOT_READY", "The local service token is empty")
    return token


def create_grant(studio: Studio, project_id: str, scopes: set[str]) -> str:
    studio.project(project_id)
    if not scopes or not scopes <= SCOPES:
        raise ArtelvynError("INVALID_SCOPE", "Use a nonempty set of supported project scopes")
    if "worker" in scopes and len(scopes) > 1:
        raise ArtelvynError("INVALID_SCOPE", "A worker credential cannot carry any other scope")
    token = secrets.token_urlsafe(32)
    with studio.registry.connect() as connection:
        connection.execute("INSERT INTO grants VALUES(?,?,?)", (digest(token.encode()), project_id, encode(sorted(scopes))))
    return token


def inspect_hardware() -> dict:
    command = ["nvidia-smi", "--query-gpu=name,memory.total,memory.free,driver_version", "--format=csv,noheader,nounits"]
    try:
        process = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace", check=True, timeout=4)
    except (OSError, subprocess.SubprocessError):
        return {"gpus": [], "nvidia_probe": "unavailable"}
    devices = []
    for line in process.stdout.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) == 4 and parts[1].isdigit() and parts[2].isdigit():
            devices.append({"name": parts[0], "vram_mib": int(parts[1]), "free_mib": int(parts[2]), "driver": parts[3]})
    return {"gpus": devices, "nvidia_probe": "ok"}


def create_app(studio: Studio, admin_token: str, *, clock: Callable[[], float] = time.time) -> FastAPI:
    remote = RemoteQueue(studio, clock)
    app = FastAPI(title="Artelvyn", version="1.0.0", docs_url=None, redoc_url=None)
    bearer = HTTPBearer(auto_error=False)
    ui_directory = Path(__file__).with_name("web")
    # Pin the inline shadow stylesheet emitted by the packaged model-viewer build.
    model_style_hash = "'sha256-PXtZZkJMMyc18o/DN1ZEFOJ2qEGq95IQbVaJFMOXOb0='"
    ui_headers = {
        "Content-Security-Policy": "default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self'; "
                                   f"style-src-elem 'self' {model_style_hash}; "
                                   "connect-src 'self' blob:; "
                                   "img-src 'self' blob:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Cache-Control": "no-store",
    }

    @app.get("/studio", include_in_schema=False)
    def studio_ui() -> Response:
        return Response((ui_directory / "index.html").read_bytes(), media_type="text/html", headers=ui_headers)

    @app.get("/studio/{filename}", include_in_schema=False)
    def studio_static(filename: str) -> Response:
        media = {"studio.css": "text/css", "studio.js": "text/javascript", "batch.js": "text/javascript",
                 "model-viewer.min.js": "text/javascript"}.get(filename)
        if media is None:
            raise ArtelvynError("NOT_FOUND", "Unknown studio resource")
        return Response((ui_directory / filename).read_bytes(), media_type=media, headers=ui_headers)

    @app.exception_handler(ArtelvynError)
    def handle_forge_error(request: Request, error: ArtelvynError) -> JSONResponse:
        return JSONResponse(status_code=HTTP_CODES.get(error.code, 422), content={"error": error.as_dict()})

    def principal(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> Principal:
        if credentials is not None:
            token = credentials.credentials
            if hmac.compare_digest(token.encode(), admin_token.encode()):
                return Principal(None, SCOPES)
            with studio.registry.connect() as connection:
                row = connection.execute("SELECT project_id,scopes FROM grants WHERE token_sha=?",
                                         (digest(token.encode()),)).fetchone()
            if row:
                return Principal(row["project_id"], set(json.loads(row["scopes"])))
        raise ArtelvynError("FORBIDDEN", "A valid local or project credential is required")

    def job_scope(auth: Principal, job_id: UUID, scope: str, project_id: str | None = None) -> JobStatus:
        auth.require(scope, project_id)
        status = studio.status(job_id)
        auth.require(scope, status.project_id)
        if project_id is not None and status.project_id != project_id:
            raise ArtelvynError("FORBIDDEN", "This job belongs to a different project")
        return status

    Actor = Annotated[Principal, Depends(principal)]

    @app.get("/v1/capabilities", response_model=Capabilities)
    def capabilities(auth: Actor) -> dict:
        auth.require("read")
        return {
            "schema_version": "1.0.0", "scopes": sorted(auth.scopes),
            "asset_kinds": sorted({workflow.kind for workflow in WORKFLOWS.values()}),
            "workflows": sorted(WORKFLOWS),
            "project_id": auth.project_id,
            "providers": {
                "comfyui": "configured" if studio.settings.comfy else "unconfigured",
                "blender": "configured" if find_blender(studio.settings.blender) else "unavailable",
                **{f"artcraft-{app}": "configured" if find_artcraft(studio.settings.artcraft, app) else "unavailable"
                   for app in ARTCRAFT_APPS},
            },
        }

    @app.get("/v1/artcraft/{app_id}/commands")
    def artcraft_commands(app_id: str, auth: Actor, contains: str | None = None) -> list[dict]:
        auth.require("read")
        if app_id not in ARTCRAFT_APPS:
            raise ArtelvynError("NOT_FOUND", "Use anicraft, effectcraft, vectorcraft or soundcraft")
        cli = find_artcraft(studio.settings.artcraft, app_id)
        if cli is None:
            raise ArtelvynError("PROVIDER_NOT_READY", f"The ArtCraft {app_id} app is not installed")
        from .artcraft import commands
        return commands(cli, app_id, contains)

    @app.get("/v1/workflows", response_model=list[Workflow])
    def workflows(auth: Actor) -> list[Workflow]:
        auth.require("read")
        return list(WORKFLOWS.values())

    @app.get("/v1/models", response_model=dict[str, ModelReadiness])
    def models(auth: Actor) -> dict:
        auth.require("read")
        configured = studio.settings.comfy
        result = {key: {"checkpoint": value.checkpoint.name, "lora": value.lora.name if value.lora else None,
                      "pose_controlnet": value.pose_controlnet.name if value.pose_controlnet else None,
                      "graph_sha256": value.graph.sha256 if value.graph else None,
                      "commercial_use_reviewed": all(model.license.commercial_use_reviewed
                                                     for model in (value.checkpoint, value.lora, value.pose_controlnet)
                                                     if model is not None)}
                for key, value in (configured.recipes.items() if configured else ())}
        if studio.settings.triposr is not None:
            result["triposr-mesh"] = {"checkpoint": "stabilityai/TripoSR", "lora": None,
                                      "commercial_use_reviewed": studio.settings.triposr.commercial_use_reviewed}
        return result

    @app.get("/v1/hardware", response_model=Hardware)
    def hardware(auth: Actor) -> dict:
        auth.require("read")
        return inspect_hardware()

    @app.get("/v1/projects")
    def projects(auth: Actor) -> tuple[ProjectConfig, ...]:
        auth.require("read")
        return studio.projects(auth.project_id)

    @app.get("/v1/projects/{project_id}/styles")
    def styles(project_id: Slug, auth: Actor) -> tuple[StyleProfile, ...]:
        auth.require("read", project_id)
        return studio.styles(project_id)

    @app.post("/v1/projects/{project_id}/styles", status_code=201)
    def add_style(project_id: Slug, profile: StyleProfile, auth: Actor) -> StyleProfile:
        auth.require("style.write", project_id)
        if profile.project_id != project_id:
            raise ArtelvynError("FORBIDDEN", "The style profile belongs to a different game project")
        return studio.add_style(profile)

    @app.get("/v1/projects/{project_id}/references")
    def references(project_id: Slug, auth: Actor) -> tuple[RegisteredReference, ...]:
        auth.require("read", project_id)
        return studio.references(project_id)

    @app.get("/v1/projects/{project_id}/rigs")
    def rigs(project_id: Slug, auth: Actor) -> tuple[RegisteredRig, ...]:
        auth.require("read", project_id)
        return studio.rigs(project_id)

    @app.get("/v1/projects/{project_id}/rigs/joint-map")
    def joint_map(project_id: Slug, auth: Actor, source_rig_id: Slug, target_rig_id: Slug) -> JointMapSuggestion:
        auth.require("read", project_id)
        return studio.suggest_joint_map(project_id, source_rig_id, target_rig_id)

    @app.get("/v1/projects/{project_id}/references/{reference_id}")
    def reference_png(project_id: Slug, reference_id: Slug, auth: Actor) -> Response:
        auth.require("read", project_id)
        return Response(studio.reference_png(project_id, reference_id), media_type="image/png",
                        headers={"X-Content-Type-Options": "nosniff"})

    @app.put("/v1/projects/{project_id}/references/{reference_id}", status_code=201)
    async def put_reference(project_id: Slug, reference_id: Slug, auth: Actor, request: Request,
                            rights_header: Annotated[str, Header(alias="X-Artelvyn-Rights", max_length=14_400)],
                            commercial_use_reviewed: Annotated[bool, Header(alias="X-Artelvyn-Commercial-Use-Reviewed")] = False,
                            ) -> RegisteredReference:
        auth.require("reference.write", project_id)
        media_type = request.headers.get("content-type")
        if media_type not in {"image/png", "image/openraster"}:
            raise ArtelvynError("INVALID_IMAGE", "Send the reference as a PNG or OpenRaster body")
        try:
            rights = unquote(rights_header, encoding="utf-8", errors="strict").strip()
        except UnicodeDecodeError as exc:
            raise ArtelvynError("INVALID_REFERENCE", "The reference rights text must be valid UTF-8") from exc
        if not 1 <= len(rights) <= 1200:
            raise ArtelvynError("INVALID_REFERENCE", "Record the rights to use the image in 1 to 1200 characters")
        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > 32 * 1024 * 1024:
                raise ArtelvynError("INVALID_IMAGE", "The reference exceeds 32 MiB")
            content.extend(chunk)
        return await run_in_threadpool(studio.register_reference_bytes, project_id, reference_id, bytes(content), rights, media_type,
                                       commercial_use_reviewed=commercial_use_reviewed)

    @app.get("/v1/projects/{project_id}/jobs")
    def recent_jobs(project_id: Slug, auth: Actor, limit: LibraryLimit = 30) -> tuple[JobStatus, ...]:
        auth.require("read", project_id)
        return studio.recent_jobs(project_id, limit)

    @app.get("/v1/projects/{project_id}/assets")
    def library(project_id: Slug, auth: Actor, limit: LibraryLimit = 30, query: AssetSearch | None = None,
                kind: AssetKind | None = None, decision: ReviewFilter | None = None) -> tuple[LibraryItem, ...]:
        auth.require("read", project_id)
        return studio.library(project_id, limit, query=query, kind=kind, decision=decision)

    @app.get("/v1/projects/{project_id}/styles/{style_id}")
    def style(project_id: Slug, style_id: Slug, auth: Actor, version: Version | None = None) -> StyleProfile:
        auth.require("read", project_id)
        return studio.style(project_id, style_id, version)

    @app.post("/v1/specs/validate")
    def validate(spec: AssetSpec, auth: Actor) -> ResolvedSpec:
        auth.require("generate", spec.project_id)
        return studio.resolve(spec)

    @app.post("/v1/painted/preview")
    def painted_preview(request: PaintedPreviewRequest, auth: Actor) -> Response:
        auth.require("generate", request.spec.project_id)
        studio.resolve(request.spec)
        from .painting import preview_strip
        return Response(preview_strip(request.spec.geometry, request.frames == "all", request.scale, request.background),
                        media_type="image/png")

    @app.post("/v1/prompts/compile")
    def compile_asset_prompt(spec: AssetSpec, auth: Actor) -> ResolvedSpec:
        auth.require("generate", spec.project_id)
        return studio.resolve(spec)

    @app.post("/v1/jobs", status_code=202)
    def submit(submission: JobSubmission, auth: Actor) -> JobStatus:
        auth.require("generate", submission.spec.project_id)
        return studio.submit(submission)

    @app.post("/v1/batches", status_code=202)
    def submit_batch(submission: BatchSubmission, auth: Actor) -> BatchReceipt:
        auth.require("generate", submission.project_id)
        return studio.submit_batch(submission)

    @app.post("/v1/batches/validate")
    def validate_batch(submission: BatchSubmission, auth: Actor) -> BatchValidation:
        auth.require("generate", submission.project_id)
        return studio.validate_batch(submission)

    @app.get("/v1/projects/{project_id}/batches/{request_id}")
    def batch_status(project_id: Slug, request_id: UUID, auth: Actor) -> BatchReceipt:
        auth.require("read", project_id)
        return studio.batch_status(project_id, request_id)

    @app.get("/v1/jobs/{job_id}")
    def status(job_id: UUID, auth: Actor, project_id: Slug | None = None) -> JobStatus:
        return job_scope(auth, job_id, "read", project_id)

    @app.get("/v1/jobs/{job_id}/events")
    def events(job_id: UUID, auth: Actor, after: int = Query(default=0, ge=0)) -> tuple[JobEvent, ...]:
        job_scope(auth, job_id, "read")
        return studio.events(job_id, after)

    @app.post("/v1/jobs/{job_id}/cancel")
    def cancel(job_id: UUID, auth: Actor, project_id: Slug | None = None) -> JobStatus:
        job_scope(auth, job_id, "generate", project_id)
        return studio.cancel(job_id)

    @app.get("/v1/jobs/{job_id}/manifest")
    def job_manifest(job_id: UUID, auth: Actor, project_id: Slug | None = None) -> ManifestReceipt:
        job_scope(auth, job_id, "read", project_id)
        sha256, manifest = studio.manifest_for_job(job_id)
        return ManifestReceipt(manifest_digest=sha256, manifest=manifest)

    @app.get("/v1/projects/{project_id}/assets/by-revision/{asset_id}/{revision}")
    def asset_revision(project_id: Slug, asset_id: Slug, revision: RevisionNumber, auth: Actor) -> ManifestReceipt:
        auth.require("read", project_id)
        return studio.asset_revision(project_id, asset_id, revision)

    @app.get("/v1/projects/{project_id}/assets/{manifest_digest}")
    def asset(project_id: Slug, manifest_digest: Digest, auth: Actor) -> AssetManifest:
        auth.require("read", project_id)
        return studio.manifest(project_id, manifest_digest)

    @app.get("/v1/projects/{project_id}/assets/{manifest_digest}/artifacts/{sha256}")
    def artifact(project_id: Slug, manifest_digest: Digest, sha256: Digest, auth: Actor) -> Response:
        auth.require("read", project_id)
        manifest = studio.manifest(project_id, manifest_digest)
        for item in manifest.artifacts:
            if item.sha256 == sha256:
                return Response(studio.blobs.read(project_id, sha256), media_type=item.media_type,
                                headers={"X-Content-Type-Options": "nosniff"})
        raise ArtelvynError("NOT_FOUND", "Artifact does not belong to this manifest")

    @app.post("/v1/projects/{project_id}/assets/review")
    def review(project_id: Slug, request: ReviewRequest, auth: Actor) -> ReviewReceipt:
        auth.require("review", project_id)
        return studio.review(project_id, request)

    @app.post("/v1/projects/{project_id}/assets/compare")
    def compare(project_id: Slug, selection: SpriteComparisonRequest, auth: Actor) -> SpriteComparison:
        auth.require("read", project_id)
        return studio.compare_assets(project_id, selection)

    @app.post("/v1/projects/{project_id}/assets/exports/plan")
    def plan_export(project_id: Slug, request: ExportRequest, auth: Actor) -> ExportPlanReceipt:
        auth.require("export.plan", project_id)
        return studio.plan_export(project_id, request)

    @app.post("/v1/projects/{project_id}/assets/exports/apply")
    def apply_export(project_id: Slug, request: ApplyExportRequest, auth: Actor) -> ExportReceipt:
        auth.require("export.apply", project_id)
        return studio.apply_export(project_id, request)

    @app.post("/v1/remote/claim", response_model=None)
    def remote_claim(claim: RemoteClaim, auth: Actor) -> Response:
        auth.require("worker")
        task = remote.claim(auth.project_id, claim)
        if task is None:
            return Response(status_code=204)
        return Response(task.model_dump_json(), media_type="application/json", headers={"Cache-Control": "no-store"})

    @app.post("/v1/remote/jobs/{job_id}/heartbeat")
    def remote_heartbeat(job_id: UUID, auth: Actor, lease: LeaseHeader) -> RemoteLease:
        auth.require("worker")
        return remote.heartbeat(str(job_id), lease, auth.project_id)

    @app.get("/v1/remote/jobs/{job_id}/inputs/{sha256}")
    def remote_input(job_id: UUID, sha256: Digest, auth: Actor, lease: LeaseHeader) -> Response:
        auth.require("worker")
        return Response(remote.input(str(job_id), lease, auth.project_id, sha256), media_type="application/octet-stream",
                        headers={"X-Content-Type-Options": "nosniff"})

    @app.put("/v1/remote/jobs/{job_id}/uploads/{sha256}", status_code=204)
    async def remote_upload(job_id: UUID, sha256: Digest, auth: Actor, lease: LeaseHeader, request: Request) -> Response:
        auth.require("worker")
        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > MAX_UPLOAD:
                raise ArtelvynError("INVALID_INPUT", "A remote upload exceeds 64 MiB")
            content.extend(chunk)
        await run_in_threadpool(remote.upload, str(job_id), lease, auth.project_id, sha256, bytes(content))
        return Response(status_code=204)

    @app.post("/v1/remote/jobs/{job_id}/complete")
    def remote_complete(job_id: UUID, completion: RemoteCompletion, auth: Actor, lease: LeaseHeader) -> JobStatus:
        auth.require("worker")
        return remote.complete(str(job_id), lease, auth.project_id, completion)

    @app.post("/v1/remote/jobs/{job_id}/fail")
    def remote_fail(job_id: UUID, failure: RemoteFailure, auth: Actor, lease: LeaseHeader) -> JobStatus:
        auth.require("worker")
        return remote.fail(str(job_id), lease, auth.project_id, failure)

    return app
