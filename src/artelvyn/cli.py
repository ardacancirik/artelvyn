from __future__ import annotations

import json
import logging
import os
import signal
import time
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from uuid import UUID, uuid4

import click
import typer
from pydantic import BaseModel, TypeAdapter, ValidationError

from .api import create_app, create_grant, inspect_hardware, local_token
from .aseprite import parse_sheet_export
from .client import ArtelvynClient
from .config import find_blender
from .domain import (
    AnimatedCompositeLayout, AnimationSheet, AssetManifest, AssetSpec, AtlasAnimationSpec, AttachmentTrack, BatchSubmission, BiomeLayout, CompositeLayout,
    DatasetManifest, Digest, JobSubmission, LicenseEvidence, MaterialMaps,
    OutputSpec, PackIndex, ParallaxLayout, ProjectConfig, SpriteArtifactRef, SpriteComparison, SpriteComparisonRequest, StructureModule,
    RegisteredRig, RemoteCompletion, RemoteTask, Slug, StyleProfile, TerrainSheet, TowerStateLayout, Workflow,
)
from .errors import ArtelvynError
from .models import activate_lora, list_loras, register_lora, rollback_lora, set_recipe_graph, add_recipe_weight, evaluate_registered_lora
from .pixels import png_bytes
from .pose import PoseGuide, draw_pose
from .service import managed_worker
from .storage import atomic_write, default_home, exclusive_lock
from .studio import Studio
from .training import TrainingOptions, plan_training, run_training, verify_training_plan
from .worker import Worker


app = typer.Typer(no_args_is_help=True, add_completion=False)
project_app = typer.Typer(no_args_is_help=True)
style_app = typer.Typer(no_args_is_help=True)
reference_app = typer.Typer(no_args_is_help=True)
rig_app = typer.Typer(no_args_is_help=True)
pose_app = typer.Typer(no_args_is_help=True)
spec_app = typer.Typer(no_args_is_help=True)
job_app = typer.Typer(no_args_is_help=True)
asset_app = typer.Typer(no_args_is_help=True)
export_app = typer.Typer(no_args_is_help=True)
training_app = typer.Typer(no_args_is_help=True)
model_app = typer.Typer(no_args_is_help=True)
worker_app = typer.Typer()
for name, group in {"worker": worker_app, "project": project_app, "style": style_app, "reference": reference_app, "rig": rig_app, "pose": pose_app, "spec": spec_app,
                    "job": job_app, "asset": asset_app, "export": export_app, "training": training_app, "model": model_app}.items():
    app.add_typer(group, name=name)


@dataclass
class State:
    home: Path
    port: int

    def client(self) -> ArtelvynClient:
        return ArtelvynClient(self.home, self.port)


@app.callback()
def configure(ctx: typer.Context, home: Path | None = typer.Option(None, envvar="ARTELVYN_HOME"),
              port: int = typer.Option(8770, min=1024, max=65535, envvar="ARTELVYN_PORT")) -> None:
    """Run the local Artelvyn game asset studio."""
    ctx.obj = State((home or default_home()).resolve(), port)


def output(value: object, json_output: bool) -> None:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    typer.echo(json.dumps(value, ensure_ascii=False, indent=None if json_output else 2))


@app.command()
def doctor(ctx: typer.Context, json_output: bool = typer.Option(False, "--json")) -> None:
    """Report local runtime readiness and detected graphics hardware."""
    studio = Studio(ctx.obj.home)
    blender = find_blender(studio.settings.blender)
    output({"home": str(studio.home), "blender": str(blender) if blender else None,
            "comfy_configured": studio.settings.comfy is not None,
            "triposr_configured": studio.settings.triposr is not None, **inspect_hardware()}, json_output)


@project_app.command("register")
def register_project(ctx: typer.Context, root: Path = typer.Option(..., exists=True, file_okay=False),
                     config: Path = typer.Option(..., exists=True, dir_okay=False),
                     json_output: bool = typer.Option(False, "--json")) -> None:
    studio = Studio(ctx.obj.home)
    output(studio.register_project(root, ProjectConfig.model_validate_json(config.read_bytes())), json_output)


@project_app.command("init")
def initialize_project(ctx: typer.Context, root: Path = typer.Option(..., exists=True, file_okay=False),
                       project: str = typer.Option(...), destination: str | None = typer.Option(None),
                       json_output: bool = typer.Option(False, "--json")) -> None:
    """Write and register a game project's artelvyn.json entry point."""
    path, config = Studio(ctx.obj.home).initialize_project(root, project, destination)
    output({"config": str(path), **config.model_dump(mode="json")}, json_output)


@project_app.command("grant")
def grant_project(ctx: typer.Context, project: str = typer.Option(...),
                  scope: list[str] = typer.Option(...), token_file: Path = typer.Option(...),
                  json_output: bool = typer.Option(False, "--json")) -> None:
    token = create_grant(Studio(ctx.obj.home), project, set(scope))
    try:
        with token_file.open("x", encoding="utf-8") as stream:
            stream.write(token)
    except FileExistsError as exc:
        raise ArtelvynError("CONFLICT", "The requested project token file already exists") from exc
    output({"project_id": project, "scopes": scope, "token_file": str(token_file.resolve())}, json_output)


@style_app.command("import")
def import_style(ctx: typer.Context, file: Path = typer.Option(..., exists=True, dir_okay=False),
                 json_output: bool = typer.Option(False, "--json")) -> None:
    output(Studio(ctx.obj.home).add_style(StyleProfile.model_validate_json(file.read_bytes())), json_output)


@reference_app.command("add")
def add_reference(ctx: typer.Context, project: str = typer.Option(...), reference_id: str = typer.Option(...),
                  file: Path = typer.Option(..., exists=True, dir_okay=False), rights: str = typer.Option(...),
                  commercial_use_reviewed: bool = typer.Option(False, "--commercial-use-reviewed"),
                  json_output: bool = typer.Option(False, "--json")) -> None:
    output(Studio(ctx.obj.home).register_reference(project, reference_id, file, rights,
                                                   commercial_use_reviewed=commercial_use_reviewed), json_output)


@rig_app.command("register")
def register_rig(ctx: typer.Context, project: str = typer.Option(...), rig_id: str = typer.Option(...),
                 file: Path = typer.Option(..., exists=True, dir_okay=False), rights: str = typer.Option(...),
                 commercial_use_reviewed: bool = typer.Option(False, "--commercial-use-reviewed"),
                 json_output: bool = typer.Option(False, "--json")) -> None:
    """Register a self-contained rigged GLB and list its animations and joints."""
    output(Studio(ctx.obj.home).register_rig(project, rig_id, file, rights, commercial_use_reviewed=commercial_use_reviewed), json_output)


@rig_app.command("list")
def list_rigs(ctx: typer.Context, project: str = typer.Option(...), json_output: bool = typer.Option(False, "--json")) -> None:
    """List the authored rigs registered in a project."""
    output([item.model_dump(mode="json") for item in Studio(ctx.obj.home).rigs(project)], json_output)


@rig_app.command("map")
def map_rigs(ctx: typer.Context, project: str = typer.Option(...), source: str = typer.Option(..., help="Source rig ID"),
             target: str = typer.Option(..., help="Target rig ID"), json_output: bool = typer.Option(False, "--json")) -> None:
    """Suggest a retarget joint map by matching joint names. Review it before submitting."""
    output(Studio(ctx.obj.home).suggest_joint_map(project, source, target).model_dump(mode="json"), json_output)


@spec_app.command("validate")
def validate_spec(ctx: typer.Context, file: Path = typer.Option(..., exists=True, dir_okay=False),
                  json_output: bool = typer.Option(False, "--json")) -> None:
    spec = TypeAdapter(AssetSpec).validate_json(file.read_bytes())
    with ctx.obj.client() as client:
        output(client.request("POST", "/v1/specs/validate", spec), json_output)


@spec_app.command("from-aseprite")
def author_atlas_spec(file: Path = typer.Option(..., exists=True, dir_okay=False), project: str = typer.Option(...),
                      asset_id: str = typer.Option(...), name: str = typer.Option(...), style: str = typer.Option(...),
                      reference_id: str = typer.Option(...), tag: str | None = typer.Option(None),
                      direction: str = typer.Option("e"), pixels_per_unit: float = typer.Option(64, min=0.01),
                      pivot: tuple[float, float] | None = typer.Option(None, help="Pivot X and Y in the original frame canvas"),
                      target: str = typer.Option("standard"), destination: str = typer.Option("generated"),
                      loop: bool = typer.Option(True, "--loop/--no-loop"), json_output: bool = typer.Option(False, "--json")) -> None:
    """Convert Aseprite or LibreSprite sheet metadata into an authored animation spec."""
    selection = parse_sheet_export(file.read_bytes(), tag, loop)
    spec = AtlasAnimationSpec(kind="atlas-animation", project_id=project, asset_id=asset_id, name=name,
                              description="Authored sprite animation imported from atlas metadata", style_id=style,
                              reference_id=reference_id, atlas_size_px=selection.atlas, canvas_px=selection.canvas,
                              frames=selection.frames, direction=direction, pivot=pivot, pixels_per_unit=pixels_per_unit,
                              loop=loop, output=OutputSpec(target=target, destination=destination))
    output(spec, json_output)


@pose_app.command("render")
def render_pose(file: Path = typer.Option(..., exists=True, dir_okay=False),
                png: Path = typer.Option(..., dir_okay=False), json_output: bool = typer.Option(False, "--json")) -> None:
    """Draw a ControlNet pose guide from normalized body joints."""
    if png.suffix.lower() != ".png" or file.resolve() == png.resolve():
        raise ArtelvynError("INVALID_PATH", "Choose a separate .png output for the pose guide")
    guide = PoseGuide.model_validate_json(file.read_bytes())
    atomic_write(png, png_bytes(draw_pose(guide)))
    output({"file": str(png.resolve()), "canvas_px": guide.canvas_px}, json_output)


@spec_app.command("schemas")
def write_schemas(directory: Path = typer.Option(...), json_output: bool = typer.Option(False, "--json")) -> None:
    schemas = {"asset-spec": TypeAdapter(AssetSpec).json_schema(), "batch-spec": BatchSubmission.model_json_schema(),
               "style-profile": StyleProfile.model_json_schema(),
               "asset-manifest": AssetManifest.model_json_schema(), "workflow": Workflow.model_json_schema(),
               "animation-sheet": AnimationSheet.model_json_schema(), "pose-guide": PoseGuide.model_json_schema(),
               "terrain-sheet": TerrainSheet.model_json_schema(), "biome-layout": BiomeLayout.model_json_schema(),
               "material-maps": MaterialMaps.model_json_schema(), "training-dataset": DatasetManifest.model_json_schema(),
               "parallax-layout": ParallaxLayout.model_json_schema(), "asset-pack": PackIndex.model_json_schema(),
               "structure-module": StructureModule.model_json_schema(), "sprite-composite": CompositeLayout.model_json_schema(),
               "animation-composite": AnimatedCompositeLayout.model_json_schema(),
               "animation-attachments": AttachmentTrack.model_json_schema(),
               "rig-source": RegisteredRig.model_json_schema(),
               "tower-state": TowerStateLayout.model_json_schema(),
               "sprite-comparison": SpriteComparison.model_json_schema(),
               "remote-task": RemoteTask.model_json_schema(), "remote-completion": RemoteCompletion.model_json_schema()}
    for name, schema in schemas.items():
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        atomic_write(directory / f"{name}.schema.json", (json.dumps(schema, indent=2) + "\n").encode())
    output({"schemas": list(schemas)}, json_output)


@job_app.command("submit")
def submit_job(ctx: typer.Context, file: Path = typer.Option(..., exists=True, dir_okay=False),
               request_id: UUID | None = typer.Option(None), json_output: bool = typer.Option(False, "--json")) -> None:
    spec = TypeAdapter(AssetSpec).validate_json(file.read_bytes())
    with ctx.obj.client() as client:
        output(client.submit(JobSubmission(request_id=request_id or uuid4(), spec=spec)), json_output)


@job_app.command("batch")
def submit_batch(ctx: typer.Context, file: Path = typer.Option(..., exists=True, dir_okay=False),
                 json_output: bool = typer.Option(False, "--json")) -> None:
    submission = BatchSubmission.model_validate_json(file.read_bytes())
    with ctx.obj.client() as client:
        output(client.request("POST", "/v1/batches", submission), json_output)


@job_app.command("validate-batch")
def validate_batch(ctx: typer.Context, file: Path = typer.Option(..., exists=True, dir_okay=False),
                   json_output: bool = typer.Option(False, "--json")) -> None:
    """Check each asset specification and the execution order without queuing jobs."""
    submission = BatchSubmission.model_validate_json(file.read_bytes())
    with ctx.obj.client() as client:
        output(client.validate_batch(submission), json_output)


@job_app.command("batch-status")
def batch_status(ctx: typer.Context, request_id: UUID, project: str = typer.Option(...),
                 json_output: bool = typer.Option(False, "--json")) -> None:
    """Read the current job states for a queued batch."""
    project_id = TypeAdapter(Slug).validate_python(project)
    with ctx.obj.client() as client:
        output(client.batch_status(project_id, request_id), json_output)


@job_app.command("status")
def job_status(ctx: typer.Context, job_id: UUID, json_output: bool = typer.Option(False, "--json")) -> None:
    with ctx.obj.client() as client:
        output(client.status(job_id), json_output)


@job_app.command("wait")
def wait_for_job(ctx: typer.Context, job_id: UUID, timeout: float = typer.Option(300, min=1),
                 json_output: bool = typer.Option(False, "--json")) -> None:
    deadline = time.monotonic() + timeout
    with ctx.obj.client() as client:
        while time.monotonic() < deadline:
            status = client.status(job_id)
            if status.state not in {"queued", "running"}:
                output(status, json_output)
                if status.state != "succeeded":
                    raise typer.Exit(1)
                return
            time.sleep(0.25)
    raise ArtelvynError("WAIT_TIMEOUT", "The job is still active", retryable=True)


@job_app.command("cancel")
def cancel_job(ctx: typer.Context, job_id: UUID, json_output: bool = typer.Option(False, "--json")) -> None:
    with ctx.obj.client() as client:
        output(client.request("POST", f"/v1/jobs/{job_id}/cancel"), json_output)


@job_app.command("result")
def job_result(ctx: typer.Context, job_id: UUID, json_output: bool = typer.Option(False, "--json")) -> None:
    with ctx.obj.client() as client:
        output(client.request("GET", f"/v1/jobs/{job_id}/manifest"), json_output)


@asset_app.command("review")
def review_asset(ctx: typer.Context, project: str = typer.Option(...), manifest: str = typer.Option(...),
                 decision: str = typer.Option(...), note: str = typer.Option(""),
                 json_output: bool = typer.Option(False, "--json")) -> None:
    with ctx.obj.client() as client:
        output(client.request("POST", f"/v1/projects/{project}/assets/review",
                              {"manifest_digest": manifest, "decision": decision, "note": note}), json_output)


@asset_app.command("list")
def list_assets(ctx: typer.Context, project: str = typer.Option(...), query: str | None = typer.Option(None),
                kind: str | None = typer.Option(None), decision: str | None = typer.Option(None),
                limit: int = typer.Option(30, min=1, max=100), json_output: bool = typer.Option(False, "--json")) -> None:
    """Find project asset revisions by name, kind or review decision."""
    with ctx.obj.client() as client:
        items = client.assets(project, query=query, kind=kind, decision=decision, limit=limit)
        output([item.model_dump(mode="json") for item in items], json_output)


@asset_app.command("inspect")
def inspect_revision(ctx: typer.Context, asset_id: str, revision: int = typer.Option(..., min=1, max=2**63 - 1),
                     project: str = typer.Option(...), json_output: bool = typer.Option(False, "--json")) -> None:
    """Read a specific revision and its manifest digest."""
    with ctx.obj.client() as client:
        output(client.revision(project, asset_id, revision), json_output)


@asset_app.command("compare")
def compare_assets(ctx: typer.Context, project: str = typer.Option(...), reference: str = typer.Option(...),
                   candidate: str = typer.Option(...), reference_artifact: str | None = typer.Option(None),
                   candidate_artifact: str | None = typer.Option(None), json_output: bool = typer.Option(False, "--json")) -> None:
    """Measure canvas, pivot, silhouette and color differences between sprite revisions."""
    selection = SpriteComparisonRequest(reference=SpriteArtifactRef(manifest_digest=reference, artifact_sha256=reference_artifact),
                                        candidate=SpriteArtifactRef(manifest_digest=candidate, artifact_sha256=candidate_artifact))
    with ctx.obj.client() as client:
        output(client.request("POST", f"/v1/projects/{project}/assets/compare", selection), json_output)


@export_app.command("plan")
def plan_export(ctx: typer.Context, project: str = typer.Option(...), manifest: str = typer.Option(...),
                destination: str = typer.Option("generated"), json_output: bool = typer.Option(False, "--json")) -> None:
    with ctx.obj.client() as client:
        output(client.request("POST", f"/v1/projects/{project}/assets/exports/plan",
                              {"manifest_digest": manifest, "destination": destination}), json_output)


@export_app.command("apply")
def apply_export(ctx: typer.Context, project: str = typer.Option(...), manifest: str = typer.Option(...),
                 plan: str = typer.Option(...), destination: str = typer.Option("generated"),
                 json_output: bool = typer.Option(False, "--json")) -> None:
    with ctx.obj.client() as client:
        output(client.request("POST", f"/v1/projects/{project}/assets/exports/apply",
                              {"manifest_digest": manifest, "destination": destination, "plan_digest": plan}), json_output)


@app.command()
def mcp(ctx: typer.Context, project: str = typer.Option(...), token_file: Path = typer.Option(..., exists=True)) -> None:
    """Start the project-scoped MCP server over stdio."""
    from .mcp_server import build_server

    token = token_file.read_text(encoding="utf-8").strip()
    if not token:
        raise ArtelvynError("FORBIDDEN", "The project token file is empty")
    build_server(ctx.obj.home, ctx.obj.port, project, token).run(transport="stdio")


def on_stop_signal(handler) -> None:
    stop_signals = [signal.SIGINT, signal.SIGTERM]
    if os.name == "nt":
        stop_signals.append(signal.SIGBREAK)
    for stop_signal in stop_signals:
        signal.signal(stop_signal, lambda *_: handler())


@worker_app.callback(invoke_without_command=True)
def worker(ctx: typer.Context, once: bool = typer.Option(False, "--once"),
           supervisor: UUID | None = typer.Option(None, hidden=True)) -> None:
    """Work the local durable queue with an exclusive process lease."""
    if ctx.invoked_subcommand is not None:
        return
    logging.basicConfig(level=logging.INFO)
    owner = ctx.obj.home / "supervisors" / f"{supervisor}.lock" if supervisor else None
    executor = Worker(Studio(ctx.obj.home), supervisor=owner)
    on_stop_signal(executor.stop_event.set)
    executor.serve(once=once)


@worker_app.command("remote")
def remote_worker(ctx: typer.Context, token_file: Path = typer.Option(..., exists=True, dir_okay=False),
                  worker_id: str = typer.Option(..., help="Lowercase name recorded in job events"),
                  capability: list[str] = typer.Option(..., help="comfyui or triposr; repeat for both"),
                  url: str = typer.Option("http://127.0.0.1:8770", help="Loopback end of the SSH forward to the studio"),
                  poll: float = typer.Option(5.0, min=0.5, max=300), once: bool = typer.Option(False, "--once"),
                  json_output: bool = typer.Option(False, "--json")) -> None:
    """Run leased GPU steps for a studio reached through an SSH forward."""
    import httpx

    from .config import load_settings
    from .remote import RemoteWorker, loopback_url

    logging.basicConfig(level=logging.INFO)
    token = token_file.read_text(encoding="utf-8").strip()
    if not token:
        raise ArtelvynError("FORBIDDEN", "The worker token file is empty")
    home = ctx.obj.home
    stop = Event()
    on_stop_signal(stop.set)
    with httpx.Client(base_url=loopback_url(url), timeout=60, trust_env=False,
                      headers={"Authorization": f"Bearer {token}"}) as http:
        runner = RemoteWorker(http, load_settings(home), worker_id=worker_id, capabilities=tuple(capability),
                              scratch=home / "remote-scratch", graphs=home / "comfy-graphs")
        count = runner.serve(stop.is_set, poll_s=poll, once=once)
    output({"jobs": count}, json_output)


@app.command()
def ui(ctx: typer.Context, url_only: bool = typer.Option(False, "--url-only")) -> None:
    """Open the graphical studio on this machine."""
    import webbrowser

    url = f"http://127.0.0.1:{ctx.obj.port}/studio"
    typer.echo(url)
    if not url_only:
        webbrowser.open(url)


@app.command()
def desktop(ctx: typer.Context) -> None:
    """Open the native Windows Studio with its local API and worker."""
    from .desktop import open_desktop

    open_desktop(ctx.obj.home, ctx.obj.port)


@training_app.command("plan")
def configure_training(bundle: Path = typer.Option(..., exists=True, file_okay=False),
                       checkpoint: Path = typer.Option(..., exists=True, dir_okay=False),
                       run_directory: Path = typer.Option(..., file_okay=False), name: str = typer.Option(...),
                       steps: int = typer.Option(400, min=1, max=100_000), rank: int = typer.Option(4, min=1, max=128),
                       seed: int = typer.Option(42, min=0, max=2**32 - 1), precision: str = typer.Option("bf16"),
                       json_output: bool = typer.Option(False, "--json")) -> None:
    """Freeze a verified training dataset and generate a local SDXL LoRA configuration."""
    options = TrainingOptions(steps=steps, rank=rank, seed=seed, precision=precision)
    output(plan_training(bundle, checkpoint, run_directory, name, options), json_output)


@training_app.command("verify")
def verify_run(run_directory: Path = typer.Option(..., exists=True, file_okay=False),
               json_output: bool = typer.Option(False, "--json")) -> None:
    """Verify the source file digests and configurations of a local training plan."""
    output(verify_training_plan(run_directory.resolve(strict=True)), json_output)


@training_app.command("run")
def execute_training(run_directory: Path = typer.Option(..., exists=True, file_okay=False),
                     trainer: Path = typer.Option(..., exists=True, file_okay=False),
                     python: Path = typer.Option(..., exists=True, dir_okay=False),
                     json_output: bool = typer.Option(False, "--json")) -> None:
    """Run the checked SDXL LoRA plan with the selected local sd-scripts install."""
    output(run_training(run_directory, trainer, python), json_output)


@training_app.command("evaluate")
def evaluate_training(ctx: typer.Context, run_directory: Path = typer.Option(..., exists=True, file_okay=False),
                      recipe: str = typer.Option(...), sha256: str = typer.Option(..., help="Registered LoRA digest"),
                      strength: float = typer.Option(1.0, min=0.001, max=2.0),
                      json_output: bool = typer.Option(False, "--json")) -> None:
    """Compare a registered LoRA with its base checkpoint on the run's held-out validation captions."""
    report = evaluate_registered_lora(ctx.obj.home, run_directory, recipe, TypeAdapter(Digest).validate_python(sha256), strength)
    output(report, json_output)


@model_app.command("register")
def register_model(ctx: typer.Context, run_directory: Path = typer.Option(..., exists=True, file_okay=False),
                   terms: str = typer.Option(...), commercial_reviewed: bool = typer.Option(False, "--commercial-reviewed"),
                   json_output: bool = typer.Option(False, "--json")) -> None:
    """Copy a finished local LoRA into the configured model directory with rights and provenance."""
    output(register_lora(ctx.obj.home, run_directory, terms, commercial_reviewed), json_output)


@model_app.command("list")
def registered_models(ctx: typer.Context, json_output: bool = typer.Option(False, "--json")) -> None:
    """List locally registered LoRAs and their training provenance."""
    output([item.model_dump(mode="json") for item in list_loras(ctx.obj.home)], json_output)


@model_app.command("activate")
def activate_model(ctx: typer.Context, recipe: str = typer.Option(...), sha256: str = typer.Option(...),
                   strength: float = typer.Option(1.0, min=0.001, max=2.0),
                   without_evaluation: bool = typer.Option(False, "--without-evaluation", help="Activate without a passing evaluation, recorded in history"),
                   json_output: bool = typer.Option(False, "--json")) -> None:
    """Select a registered LoRA for the next start of the local provider."""
    output(activate_lora(ctx.obj.home, recipe, TypeAdapter(Digest).validate_python(sha256), strength,
                         require_evaluation=not without_evaluation), json_output)


@model_app.command("graph")
def recipe_graph(ctx: typer.Context, recipe: str = typer.Option(...),
                 file: Path | None = typer.Option(None, exists=True, dir_okay=False,
                                                  help="ComfyUI graph saved with Export (API)"),
                 output_node: str = typer.Option("9", help="ID of the PreviewImage or SaveImage node"),
                 clear: bool = typer.Option(False, "--clear", help="Restore the built-in graph"),
                 json_output: bool = typer.Option(False, "--json")) -> None:
    """Replace a local SDXL recipe's graph with a checked, hash-pinned ComfyUI template."""
    if (file is None) == (not clear):
        raise typer.BadParameter("Pass either --file or --clear")
    output(set_recipe_graph(ctx.obj.home, recipe, file.read_bytes() if file else None, output_node), json_output)


@model_app.command("weight")
def recipe_weight(ctx: typer.Context, recipe: str = typer.Option(...), slot: str = typer.Option(..., help="Name used as {{model.<slot>}}"),
                  folder: str = typer.Option(..., help="ComfyUI models subfolder, such as unet, clip or vae"),
                  name: str = typer.Option(..., help="safetensors file name inside that folder"),
                  source: str = typer.Option(..., help="Where the weight came from, such as a pinned model URL"),
                  terms: str = typer.Option(...), commercial_reviewed: bool = typer.Option(False, "--commercial-reviewed"),
                  json_output: bool = typer.Option(False, "--json")) -> None:
    """Hash and record an extra weight, such as a Flux UNet or text encoder, for a registered graph."""
    evidence = LicenseEvidence(identifier=name, source=source, terms=terms, commercial_use_reviewed=commercial_reviewed)
    output(add_recipe_weight(ctx.obj.home, recipe, slot, folder, name, evidence), json_output)


@model_app.command("rollback")
def rollback_model(ctx: typer.Context, recipe: str = typer.Option(...),
                   json_output: bool = typer.Option(False, "--json")) -> None:
    """Restore the previous recorded LoRA in a provider recipe."""
    output(rollback_lora(ctx.obj.home, recipe), json_output)


@app.command()
def serve(ctx: typer.Context, with_worker: bool = typer.Option(True, "--with-worker/--without-worker")) -> None:
    """Start the authenticated loopback API and its dedicated worker."""
    import uvicorn

    studio = Studio(ctx.obj.home)
    with exclusive_lock(studio.home / "service.lock"):
        token = local_token(studio.home, create=True)
        with managed_worker(studio.home) if with_worker else nullcontext():
            uvicorn.run(create_app(studio, token), host="127.0.0.1", port=ctx.obj.port)


def main() -> int:
    try:
        result = app(standalone_mode=False)
        return int(result or 0)
    except ArtelvynError as exc:
        typer.echo(json.dumps({"error": exc.as_dict()}), err=True)
        return 1
    except (ValidationError, OSError) as exc:
        typer.echo(json.dumps({"error": {"code": "INVALID_INPUT", "message": str(exc)}}), err=True)
        return 1
    except click.ClickException as exc:
        exc.show()
        return exc.exit_code
