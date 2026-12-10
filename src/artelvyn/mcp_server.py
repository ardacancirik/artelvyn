import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from uuid import UUID

from .client import ArtelvynClient
from .domain import (
    ApplyExportRequest, PaintedPreviewRequest, PaintedSpriteSpec, AssetKind, AssetManifest, AssetSearch, AssetSpec, BatchReceipt, BatchSubmission, BatchValidation, Capabilities, Digest,
    ExportPlanReceipt, ExportReceipt, ExportRequest, Hardware, JobStatus, JointMapSuggestion, JobSubmission, LibraryItem, LibraryLimit,
    ManifestReceipt, ModelReadiness, RegisteredReference, RegisteredRig, ResolvedSpec, ReviewFilter, ReviewReceipt, ReviewRequest,
    RevisionNumber, Slug, SpriteComparison, SpriteComparisonRequest, StyleProfile, Version, Workflow,
)
from .errors import ArtelvynError


def build_server(home: Path, port: int, project_id: str, token: str):
    try:
        from mcp.server.fastmcp import FastMCP, Image
    except ImportError as exc:
        raise ArtelvynError("SERVICE_NOT_READY", "Install the official MCP SDK with the artelvyn[mcp] extra") from exc

    logging.getLogger("httpx").setLevel(logging.WARNING)
    server = FastMCP("Artelvyn", log_level="WARNING",
                     instructions="Work inside the bound game project. Discover capabilities and validate specs before submitting jobs.")

    @contextmanager
    def connection():
        with ArtelvynClient(home, port, token) as client:
            try:
                yield client
            except ArtelvynError as exc:
                raise ArtelvynError(exc.code, f"{exc.code}: {exc}") from exc

    def call(method: str, path: str, body=None, *, params: dict[str, str | int] | None = None, raw: bool = False):
        with connection() as client:
            return client.request(method, path, body, params=params, raw=raw)

    def assert_project(spec: AssetSpec | BatchSubmission) -> None:
        if spec.project_id != project_id:
            raise ArtelvynError("FORBIDDEN", "FORBIDDEN: The studio server is bound to a different game project")

    @server.tool()
    def list_capabilities() -> Capabilities:
        """Discover asset kinds, runtimes and available grants for the bound project."""
        capabilities = Capabilities.model_validate(call("GET", "/v1/capabilities"))
        if capabilities.project_id not in (None, project_id):
            raise ArtelvynError("FORBIDDEN", "FORBIDDEN: The credential belongs to a different game project")
        return capabilities.model_copy(update={"project_id": project_id})

    @server.tool()
    def list_artcraft_commands(app: Literal["anicraft", "effectcraft", "vectorcraft", "soundcraft"],
                               contains: str | None = None) -> list[dict]:
        """List the commands an artcraft-render spec (AniCraft, EffectCraft, VectorCraft) or a sound-effect spec
        (SoundCraft) may run.

        Each entry has the command id, its label and a summary of its JSON parameters. Filter with contains, such as
        draw, tween, bone, keys, midi or mix. For SoundCraft the list also has the built-in instruments and effects with
        every parameter's range. Commands that touch files, plug-ins or scripts are not listed and are refused."""
        params = {"contains": contains} if contains else None
        return call("GET", f"/v1/artcraft/{app}/commands", params=params)

    @server.tool()
    def pixel_art_guide() -> str:
        """Read the checklist for painting pixel-art characters with painted-sprite specs: silhouette, light, tones,
        faces, held items, outlines and animation. Read it before painting a character."""
        return (Path(__file__).with_name("guides") / "pixel_art.md").read_text(encoding="utf-8")

    @server.tool(structured_output=False)
    def preview_painted_sprite(spec: PaintedSpriteSpec, frames: Literal["first", "all"] = "all", scale: int = 4,
                               background: str | None = "#000000"):
        """Render a painted-sprite spec at once, without a job, enlarged with square pixels. Use it after every change
        to see the sprite as a player will, then fix shapes, tones and outlines before submit_job."""
        assert_project(spec)
        body = PaintedPreviewRequest(spec=spec, frames=frames, scale=scale, background=background)
        return Image(data=call("POST", "/v1/painted/preview", body, raw=True), format="png")

    @server.tool()
    def list_available_workflows() -> list[Workflow]:
        """List versioned recipes and their resource requirements."""
        return [Workflow.model_validate(item) for item in call("GET", "/v1/workflows")]

    @server.tool()
    def list_available_models() -> dict[str, ModelReadiness]:
        """Read the local recipe-to-model registrations."""
        return {key: ModelReadiness.model_validate(value) for key, value in call("GET", "/v1/models").items()}

    @server.tool()
    def inspect_hardware() -> Hardware:
        """Read NVIDIA GPU names and dedicated VRAM in MiB."""
        return Hardware.model_validate(call("GET", "/v1/hardware"))

    @server.tool()
    def inspect_style_profile(style_id: Slug, version: Version | None = None) -> StyleProfile:
        """Read a style profile visible to the bound game project."""
        path = f"/v1/projects/{project_id}/styles/{style_id}"
        return StyleProfile.model_validate(call("GET", path if version is None else f"{path}?version={version}"))

    @server.tool()
    def list_project_styles() -> list[StyleProfile]:
        """Read the latest version of each style registered in the bound project."""
        return [StyleProfile.model_validate(item) for item in call("GET", f"/v1/projects/{project_id}/styles")]

    @server.tool()
    def list_registered_rigs() -> list[RegisteredRig]:
        """Discover the authored rigs, animation indices and named joints in the bound project."""
        return [RegisteredRig.model_validate(item) for item in call("GET", f"/v1/projects/{project_id}/rigs")]

    @server.tool()
    def suggest_joint_map(source_rig_id: Slug, target_rig_id: Slug) -> JointMapSuggestion:
        """Suggest an authored-rig retarget joint map by matching joint names, sides and body parts. Review it before use."""
        return JointMapSuggestion.model_validate(call("GET", f"/v1/projects/{project_id}/rigs/joint-map",
                                                      params={"source_rig_id": source_rig_id, "target_rig_id": target_rig_id}))

    @server.tool()
    def create_style_profile(profile: StyleProfile) -> StyleProfile:
        """Register an immutable style version under a project grant with style.write."""
        return StyleProfile.model_validate(call("POST", f"/v1/projects/{project_id}/styles", profile))

    @server.tool()
    def list_project_assets(query: AssetSearch | None = None, kind: AssetKind | None = None,
                            decision: ReviewFilter | None = None, limit: LibraryLimit = 30) -> list[LibraryItem]:
        """Find revisions by partial display name or asset ID, optionally by kind and latest review."""
        with connection() as client:
            return client.assets(project_id, query=query, kind=kind, decision=decision, limit=limit)

    @server.tool()
    def inspect_asset_revision(asset_id: Slug, revision: RevisionNumber) -> ManifestReceipt:
        """Read an exact revision and its immutable digest by asset ID and revision number."""
        with connection() as client:
            return client.revision(project_id, asset_id, revision)

    @server.tool()
    def compare_assets(selection: SpriteComparisonRequest) -> SpriteComparison:
        """Compare sprite canvas, pivot, silhouette overlap and visible colors using immutable artifact digests."""
        return SpriteComparison.model_validate(call("POST", f"/v1/projects/{project_id}/assets/compare", selection))

    @server.tool()
    def list_project_references() -> list[RegisteredReference]:
        """List registered image IDs, digests and usage rights in the bound project."""
        with connection() as client:
            return client.references(project_id)

    @server.tool(structured_output=False)
    def preview_reference(reference_id: Slug):
        """Return the normalized PNG for a registered project reference."""
        return Image(data=call("GET", f"/v1/projects/{project_id}/references/{reference_id}", raw=True), format="png")

    @server.tool()
    def list_recent_jobs(limit: LibraryLimit = 30) -> list[JobStatus]:
        """Find recent jobs in the bound project, newest first."""
        with connection() as client:
            return client.recent_jobs(project_id, limit=limit)

    @server.tool()
    def validate_asset_specification(spec: AssetSpec) -> ResolvedSpec:
        """Validate a request and report its resolved style, workflow and prompt without queuing it."""
        assert_project(spec)
        return ResolvedSpec.model_validate(call("POST", "/v1/specs/validate", spec))

    @server.tool()
    def compile_prompt(spec: AssetSpec) -> ResolvedSpec:
        """Compile the model-specific prompt and conditioning inputs."""
        assert_project(spec)
        return ResolvedSpec.model_validate(call("POST", "/v1/prompts/compile", spec))

    @server.tool()
    def submit_job(spec: AssetSpec, request_id: UUID) -> JobStatus:
        """Queue a job. Reuse the request ID when retrying the same submission."""
        assert_project(spec)
        return JobStatus.model_validate(call("POST", "/v1/jobs", JobSubmission(spec=spec, request_id=request_id)))

    @server.tool()
    def submit_batch(batch: BatchSubmission) -> BatchReceipt:
        """Queue a batch with order-only dependencies between distinct asset IDs."""
        assert_project(batch)
        return BatchReceipt.model_validate(call("POST", "/v1/batches", batch))

    @server.tool()
    def validate_batch(batch: BatchSubmission) -> BatchValidation:
        """Resolve the specs and execution order of a batch without queuing it."""
        assert_project(batch)
        with connection() as client:
            return client.validate_batch(batch)

    @server.tool()
    def get_batch_status(request_id: UUID) -> BatchReceipt:
        """Read all states for a queued batch in the bound project, using its request ID."""
        with connection() as client:
            return client.batch_status(project_id, request_id)

    @server.tool()
    def get_job_status(job_id: UUID) -> JobStatus:
        """Read the current job state, stage and candidate revision."""
        return JobStatus.model_validate(call("GET", f"/v1/jobs/{job_id}", params={"project_id": project_id}))

    @server.tool()
    def cancel_job(job_id: UUID) -> JobStatus:
        """Cancel a queued job or request that an active executor stop."""
        return JobStatus.model_validate(call("POST", f"/v1/jobs/{job_id}/cancel", params={"project_id": project_id}))

    @server.tool()
    def inspect_job_result(job_id: UUID) -> ManifestReceipt:
        """Get the candidate manifest, validation findings and exact review digest."""
        return ManifestReceipt.model_validate(call("GET", f"/v1/jobs/{job_id}/manifest", params={"project_id": project_id}))

    @server.tool()
    def inspect_asset(manifest_digest: Digest) -> AssetManifest:
        """Inspect a pinned asset and its artifact handles."""
        return AssetManifest.model_validate(call("GET", f"/v1/projects/{project_id}/assets/{manifest_digest}"))

    @server.tool(structured_output=False)
    def preview_asset(manifest_digest: Digest, sha256: Digest):
        """Return an image preview selected by hash from a candidate manifest."""
        manifest = inspect_asset(manifest_digest)
        if not any(item.sha256 == sha256 and item.media_type == "image/png" for item in manifest.artifacts):
            raise ArtelvynError("NOT_FOUND", "NOT_FOUND: The manifest does not contain this PNG preview")
        data = call("GET", f"/v1/projects/{project_id}/assets/{manifest_digest}/artifacts/{sha256}", raw=True)
        return Image(data=data, format="png")

    @server.tool()
    def review_asset(review: ReviewRequest) -> ReviewReceipt:
        """Record a granted approval or rejection of the exact asset digest."""
        return ReviewReceipt.model_validate(call("POST", f"/v1/projects/{project_id}/assets/review", review))

    @server.tool()
    def plan_export(export: ExportRequest) -> ExportPlanReceipt:
        """Plan a versioned game export to a registered destination alias."""
        return ExportPlanReceipt.model_validate(call("POST", f"/v1/projects/{project_id}/assets/exports/plan", export))

    @server.tool()
    def apply_export(export: ApplyExportRequest) -> ExportReceipt:
        """Apply a matching approved export plan without replacing different files."""
        return ExportReceipt.model_validate(call("POST", f"/v1/projects/{project_id}/assets/exports/apply", export))

    return server
