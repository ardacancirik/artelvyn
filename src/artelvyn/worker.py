from __future__ import annotations

import json
import logging
import math
import shutil
import sqlite3
import time
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

import numpy as np
from PIL import Image, ImageOps

from . import __version__
from .animation import FrameContent, animation_preview, layout_frames, pack, review_animation, validate_attachment_track
from .authored_rig import inspect_authored_rig, isolate_animation
from .biome import compose_biome, preview_biome, select_prop
from .composite import composite_sprite, render_equipment_track
from .transitions import render_transition, validate_transition
from .datasets import dataset_toml, prepare_dataset
from .domain import (
    AnimatedCompositeSpec, AnimationSheet, AnimationSpec, AssetManifest, AssetRevision, AtlasAnimationSpec, BiomeSpec, CompositeSpec, DatasetSpec,
    AttachmentTrack, AuthoredClipSpec, AuthoredRetargetSpec, ArtCraftSpec, SoundSpec, EffectSpec, PaintedSpriteSpec, StructureTransitionSpec, MeshRefineSpec, Finding, ImageMeshSpec, LicenseEvidence,
    ManifestArtifact, MaterialSpec,
    ExportTarget, PackIndex, PackMember, PackSpec, ParallaxSpec, PropSpec, Provenance, QAReport, ResolvedSpec, RetargetSpec,
    RigAnimationSpec, RigSpec, SpriteMetadata, SpriteSpec, STRUCTURE_FORMS, StructureModule, TerrainSheet, TerrainSpec,
    TowerSpec, TowerStateSpec, Workflow,
)
from .config import find_artcraft
from .effects import generate_effect, validate_effect
from .painting import paint_frames
from .errors import ArtelvynError, JobCancelled
from .godot import (animation_scene, biome_scene, layered_animation_scene, material_resource, parallax_scene, sprite_scene,
                    structure_scene, terrain_tileset)
from .materials import generate_material, validate_material
from .openraster import write_layers, write_openraster
from .parallax import generate_parallax, validate_parallax
from .pixels import (apply_palette, finish_pixel_art, png_bytes, read_png, restore_sprite, rgb, validate_glb,
                     validate_sprite)
from .pose import PoseGuide, flatten_guide
from .providers import BlenderProvider, ComfyProvider, ImageProvider, StepContext
from .rig import rig_metadata
from .storage import atomic_write, digest, encode, exclusive_lock, safe_path, sha256_file
from .studio import Studio
from .terrain import generate_terrain, validate_edges
from .triposr import CLEANUP, RUNNER, UPSTREAM, read_reconstructed_mesh, reconstruction_licenses, run_triposr


def remote_routed(studio: Studio) -> tuple[str, ...]:
    return tuple(studio.settings.remote.workflows) if studio.settings.remote is not None else ()


def expire_remote_leases(studio: Studio, connection: sqlite3.Connection, at: float) -> None:
    """Return jobs whose remote lease lapsed to the queue, or end them after two attempts or a cancellation."""
    rows = connection.execute(
        "SELECT jobs.id,jobs.attempts,jobs.cancel_requested,remote_leases.worker_id FROM remote_leases "
        "JOIN jobs ON jobs.id=remote_leases.job_id WHERE remote_leases.state='active' AND remote_leases.expires_at<=?",
        (at,)).fetchall()
    for row in rows:
        connection.execute("DELETE FROM remote_leases WHERE job_id=?", (row["id"],))
        if row["cancel_requested"]:
            state, failure = "cancelled", JobCancelled()
        elif row["attempts"] >= 2:
            state = "failed"
            failure = ArtelvynError("REMOTE_LEASE_EXPIRED", "The remote worker lease expired twice", retryable=True)
        else:
            state, failure = "queued", None
        connection.execute("UPDATE jobs SET state=?,stage=?,error=? WHERE id=? AND state='running'",
                           (state, state, encode(failure.as_dict()) if failure else None, row["id"]))
        studio._event(connection, row["id"], state, f"The lease of remote worker {row['worker_id']} expired")
        shutil.rmtree(studio.home / "remote" / row["id"], ignore_errors=True)


def claim_ready(studio: Studio, connection: sqlite3.Connection, *, remote: bool, project_id: str | None = None,
                workflows: tuple[str, ...] = ()) -> sqlite3.Row | None:
    """Fail dependents of failed parents, then return the oldest ready job for a local or remote worker."""
    failed = connection.execute(
        "SELECT DISTINCT child.id FROM jobs child JOIN job_dependencies edge ON edge.job_id=child.id "
        "JOIN jobs parent ON parent.id=edge.parent_id WHERE child.state='queued' AND parent.state IN ('failed','cancelled')"
    ).fetchall()
    for child in failed:
        error = ArtelvynError("DEPENDENCY_FAILED", "A prerequisite in this batch failed or was cancelled")
        connection.execute("UPDATE jobs SET state='failed',stage='failed',error=? WHERE id=?",
                           (encode(error.as_dict()), child["id"]))
        studio._event(connection, child["id"], "failed", str(error))
    routed = workflows if remote else remote_routed(studio)
    marks = ",".join("?" * len(routed))
    clauses, params = [], list(routed)
    if remote:
        clauses.append(f"json_extract(child.plan,'$.workflow_id') IN ({marks})")
        if project_id is not None:
            clauses.append("child.project_id=?")
            params.append(project_id)
    elif routed:
        clauses.append(f"json_extract(child.plan,'$.workflow_id') NOT IN ({marks})")
    if remote and not routed:
        return None
    extra = "".join(f" AND {clause}" for clause in clauses)
    return connection.execute(
        "SELECT child.* FROM jobs child WHERE child.state='queued' AND NOT EXISTS ("
        " SELECT 1 FROM job_dependencies edge JOIN jobs parent ON parent.id=edge.parent_id"
        f" WHERE edge.job_id=child.id AND parent.state!='succeeded'){extra} ORDER BY child.created_at, child.rowid LIMIT 1",
        params,
    ).fetchone()


logger = logging.getLogger(__name__)
GODOT_SCENE_TYPE = "application/x-godot-scene"
GODOT_RESOURCE_TYPE = "application/x-godot-resource"


@dataclass(frozen=True)
class Product:
    name: str
    role: str
    content: bytes
    mime: str
    sprite: SpriteMetadata | None = None
    atlas: AnimationSheet | None = None


def refined_mesh_products(spec: MeshRefineSpec, directory: Path, licenses: list, plan: ResolvedSpec, runner_sha256: str
                          ) -> tuple[list[Product], QAReport, Provenance]:
    result = json.loads((directory / "mesh-refine-result.json").read_bytes())
    glb = directory / "refined.glb"
    if not glb.is_file() or glb.stat().st_size > 64 * 1024**2:
        raise ArtelvynError("INVALID_GLB", "The refined model must be a self-contained GLB within 64 MiB")
    validate_glb(glb)
    products = [Product("model.glb", "mesh", glb.read_bytes(), "model/gltf-binary")]
    for name in ("base-color", "normal", "orm"):
        with read_png((directory / f"{name}.png").read_bytes()) as image:
            if image.size != (spec.texture_px, spec.texture_px):
                raise ArtelvynError("INVALID_IMAGE", f"The baked {name} map has the wrong size")
            products.append(Product(f"{name}.png", name, png_bytes(image.convert("RGB")), "image/png"))
    preview = Image.new("RGB", (768, 192))
    for index in range(4):
        with read_png((directory / f"preview-{index}.png").read_bytes()) as view:
            preview.paste(view.convert("RGB").resize((192, 192)), (index * 192, 0))
    products.append(Product("preview.png", "preview", png_bytes(preview), "image/png"))
    scene = (directory / "refined.blend").read_bytes()
    # Blender writes compressed scenes as Zstandard frames.
    if not scene.startswith((b"BLENDER", b"\x28\xb5\x2f\xfd")) or len(scene) > 256 * 1024**2:
        raise ArtelvynError("INVALID_BLEND", "Expected an editable Blender scene within 256 MiB")
    products.append(Product("source/refined.blend", "scene", scene, "application/x-blender"))

    diagonal = max(result["diagonal"], 1e-9)
    findings = [Finding(code="MESH_TRIANGLES", severity="info", message=(
        f"{result['triangles']:,} triangles ({result['quads']:,} quads) from {result['source_triangles']:,} source triangles "
        f"by {result['method']}"))]
    largest, mean = result["max_deviation"] / diagonal, result["mean_deviation"] / diagonal
    deviation = f"Surface deviation is {mean:.2%} of the bounding diagonal on average and {largest:.2%} at most"
    if not (math.isfinite(largest) and math.isfinite(mean)):
        findings.append(Finding(code="MESH_DEVIATION", severity="error",
                                message="The refined mesh has invalid vertex positions, so its deviation cannot be measured"))
    elif mean > 0.02:
        findings.append(Finding(code="MESH_DEVIATION", severity="error", message=deviation + ". Raise the face budget."))
    else:
        findings.append(Finding(code="MESH_DEVIATION", severity="review" if largest > 0.03 else "info", message=deviation))
    if result["open_edges"]:
        findings.append(Finding(code="MESH_OPEN_EDGES", severity="review",
                                message=f"{result['open_edges']:,} open edges remain. Check the surface for gaps."))
    if result["missed_texels"] > 0.01:
        findings.append(Finding(code="BAKE_COVERAGE", severity="error",
                                message=f"{result['missed_texels']:.1%} of UV texels received no bake. Check the low mesh covers the source."))
    if not result["uv_usage"] >= 0.05:
        findings.append(Finding(code="BAKE_COVERAGE", severity="error",
                                message=f"The UV layout covers {result['uv_usage']:.0%} of the texture. Check the low mesh unwrap."))
    findings.append(Finding(code="PBR_MAPS", severity="info", message=(
        f"Baked {spec.texture_px}-pixel base color, tangent normal and occlusion-roughness-metallic maps "
        f"using {result['uv_usage']:.0%} of the texture")))
    qa = QAReport(validator_version="1.0.0", passed=not any(item.severity == "error" for item in findings), findings=tuple(findings))
    provenance = Provenance(provider="blender-mesh-refine", provider_version=str(result["blender_version"]),
                            input_sha256=digest(encode(plan)), workflow_sha256=runner_sha256, licenses=tuple(dict.fromkeys(licenses)),
                            components={"method": str(result["method"])})
    return products, qa, provenance


class Worker:
    def __init__(self, studio: Studio, *, image_provider: ImageProvider | None = None, supervisor: Path | None = None,
                 mesh_runner=None):
        self.studio = studio
        self.blender = BlenderProvider(studio.settings.blender)
        self.comfy = image_provider or ComfyProvider(studio.settings.comfy, studio.home / "comfy-graphs")
        self.mesh_runner = mesh_runner or run_triposr
        self.supervisor = supervisor
        self.stop_event = Event()

    def _should_stop(self) -> bool:
        if self.stop_event.is_set():
            return True
        if self.supervisor is None:
            return False
        if not self.supervisor.exists():
            return True
        try:
            with exclusive_lock(self.supervisor):
                return True
        except ArtelvynError as exc:
            if exc.code != "CONFLICT":
                raise
            return False

    def serve(self, *, once: bool = False) -> int:
        if self._should_stop():
            return 0
        with exclusive_lock(self.studio.home / "worker.lock"):
            self._recover()
            count = 0
            while not self._should_stop():
                job = self._claim()
                if job is None:
                    if once:
                        break
                    self.stop_event.wait(0.25)
                    continue
                self._run(job)
                count += 1
                if once:
                    break
            return count

    def _recover(self) -> None:
        with self.studio.registry.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            # A completion that was checking remote output when the service stopped is retried. Active leases stay.
            connection.execute("DELETE FROM remote_leases WHERE state!='active'")
            interrupted = connection.execute(
                "SELECT id,attempts,cancel_requested FROM jobs WHERE state='running' "
                "AND id NOT IN (SELECT job_id FROM remote_leases)").fetchall()
            for row in interrupted:
                if row["cancel_requested"]:
                    state, failure = "cancelled", JobCancelled()
                elif row["attempts"] >= 2:
                    state = "failed"
                    failure = ArtelvynError("WORKER_INTERRUPTED", "The job was interrupted twice", retryable=True)
                else:
                    state, failure = "queued", None
                connection.execute("UPDATE jobs SET state=?,stage=?,error=? WHERE id=?",
                                   (state, state, encode(failure.as_dict()) if failure else None, row["id"]))
                self.studio._event(connection, row["id"], state, "Recovered an interrupted worker job")

    def _claim(self) -> sqlite3.Row | None:
        with self.studio.registry.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            expire_remote_leases(self.studio, connection, time.time())
            row = claim_ready(self.studio, connection, remote=False)
            if row is not None:
                connection.execute("UPDATE jobs SET state='running',stage='starting',attempts=attempts+1 WHERE id=?",
                                   (row["id"],))
                self.studio._event(connection, row["id"], "starting", "Worker claimed the job")
            return row

    def _stage(self, job_id: str, stage: str, message: str) -> None:
        with self.studio.registry.connect() as connection:
            connection.execute("UPDATE jobs SET stage=? WHERE id=?", (stage, job_id))
            self.studio._event(connection, job_id, stage, message)

    def _run(self, job: sqlite3.Row) -> None:
        job_id = job["id"]
        try:
            plan = ResolvedSpec.model_validate_json(job["plan"])
            workflow = Workflow.model_validate_json(job["workflow"])
            if isinstance(plan.spec, SpriteSpec) and plan.workflow_id != "pixel-restore":
                config = self.studio.settings.comfy
                if plan.provider_settings_sha256 != (digest(encode(config)) if config is not None else None):
                    raise ArtelvynError("CONFLICT", "Comfy configuration changed after submission. Submit a new job.")
            elif isinstance(plan.spec, ImageMeshSpec):
                if plan.provider_settings_sha256 != self.studio.image_mesh_provider_hash(plan.spec):
                    raise ArtelvynError("CONFLICT", "The image-to-3D runtime configuration changed. Submit a new job.")
            elif isinstance(plan.spec, (TowerSpec, TowerStateSpec, RigSpec, PropSpec, RetargetSpec,
                                        RigAnimationSpec, AuthoredClipSpec)) and plan.provider_settings_sha256 != (
                digest(encode(str(self.studio.settings.blender))) if self.studio.settings.blender is not None else None
            ):
                raise ArtelvynError("CONFLICT", "Blender configuration changed after submission. Submit a new job.")
            work = self.studio.home / "scratch"
            work.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(work).free < 1024**3:
                raise ArtelvynError("RESOURCE_EXHAUSTED", "The workspace needs at least 1 GiB of free scratch space")
            with TemporaryDirectory(prefix=f"{job_id}-", dir=work) as scratch:
                context = StepContext(
                    Path(scratch), workflow.steps[0].timeout_s,
                    lambda: self._should_stop() or self.studio.status(job_id).cancel_requested,
                    lambda message: self._stage(job_id, "generate", message),
                )
                context.check()
                self._stage(job_id, workflow.steps[0].id, "Executing the pinned workflow")
                if isinstance(plan.spec, SpriteSpec):
                    products, qa, provenance = self._sprite(plan, context, job_id)
                elif isinstance(plan.spec, AnimationSpec):
                    products, qa, provenance = self._animation(plan, context, job_id)
                elif isinstance(plan.spec, (RigAnimationSpec, AuthoredClipSpec)):
                    products, qa, provenance = self._rig_animation(plan, context, job_id)
                elif isinstance(plan.spec, CompositeSpec):
                    products, qa, provenance = self._composite(plan, context, job_id)
                elif isinstance(plan.spec, AnimatedCompositeSpec):
                    products, qa, provenance = self._animated_composite(plan, context, job_id)
                elif isinstance(plan.spec, AtlasAnimationSpec):
                    products, qa, provenance = self._import_atlas(plan, context, job_id)
                elif isinstance(plan.spec, ImageMeshSpec):
                    products, qa, provenance = self._reconstruct_mesh(plan, workflow, context, job_id)
                elif isinstance(plan.spec, TerrainSpec):
                    products, qa, provenance = self._terrain(plan, context, job_id)
                elif isinstance(plan.spec, BiomeSpec):
                    products, qa, provenance = self._biome(plan, context, job_id)
                elif isinstance(plan.spec, MaterialSpec):
                    products, qa, provenance = self._material(plan, context, job_id)
                elif isinstance(plan.spec, ParallaxSpec):
                    products, qa, provenance = self._parallax(plan, context, job_id)
                elif isinstance(plan.spec, EffectSpec):
                    products, qa, provenance = self._effect(plan, context, job_id)
                elif isinstance(plan.spec, PaintedSpriteSpec):
                    products, qa, provenance = self._painted(plan, context, job_id)
                elif isinstance(plan.spec, ArtCraftSpec):
                    products, qa, provenance = self._artcraft(plan, context, job_id)
                elif isinstance(plan.spec, SoundSpec):
                    products, qa, provenance = self._sound(plan, context, job_id)
                elif isinstance(plan.spec, MeshRefineSpec):
                    products, qa, provenance = self._refine_mesh(plan, context, job_id)
                elif isinstance(plan.spec, StructureTransitionSpec):
                    products, qa, provenance = self._transition(plan, context, job_id)
                elif isinstance(plan.spec, DatasetSpec):
                    products, qa, provenance = self._dataset(plan, context, job_id)
                elif isinstance(plan.spec, PackSpec):
                    products, qa, provenance = self._pack(plan, context)
                else:
                    products, qa, provenance = self._blender(plan, context, job_id)
                context.check()
                self._publish(job_id, plan, workflow, products, qa, provenance)
        except ArtelvynError as exc:
            self._fail(job_id, exc)
        except Exception:
            logger.exception("Unexpected job failure for %s", job_id)
            self._fail(job_id, ArtelvynError("INTERNAL_ERROR", "Unexpected worker failure. Inspect the worker log."))

    def _reconstruct_mesh(self, plan: ResolvedSpec, workflow: Workflow, context: StepContext, job_id: str
                          ) -> tuple[list[Product], QAReport, Provenance]:
        spec = plan.spec
        assert isinstance(spec, ImageMeshSpec)
        image, licenses = self.mesh_input(plan)
        components = self.mesh_runner(self.studio.settings.triposr, spec, image, context)
        context.check()
        self._stage(job_id, "validate", "Checking the geometry, embedded material and review preview")
        mesh, preview, triangles, texture = read_reconstructed_mesh(context.directory, spec)
        products = [Product("model.glb", "mesh", mesh, "model/gltf-binary"),
                    Product("preview.png", "preview", preview, "image/png")]
        if texture is not None:
            products.append(Product("base-color.png", "base-color", texture, "image/png"))
        count_message = f"{triangles:,} indexed triangles"
        if spec.triangle_budget is not None:
            count_message += f" within the {spec.triangle_budget:,}-triangle budget"
        findings = [Finding(code="MESH_TRIANGLES", severity="info", message=count_message)]
        if texture is not None:
            findings.append(Finding(code="MESH_TEXTURE", severity="info",
                                    message=f"Embedded {spec.texture_px} × {spec.texture_px} base-color texture"))
        scripts = {path.name: sha256_file(path) for path in (RUNNER, Path(__file__).with_name("triposr.py"))}
        if spec.surface_cleanup:
            scripts[CLEANUP.name] = sha256_file(CLEANUP)
            moved = int(components["cleanup_vertices_moved"])
            findings.append(Finding(code="MESH_CLEANUP", severity="info",
                                    message=f"Surface cleanup adjusted {moved:,} vertices on the reconstructed surface"))
        if spec.output.editable == "blender":
            step = next(item for item in workflow.steps if item.id == "blender-source-if-requested")
            self._stage(job_id, step.id, "Packing the validated mesh and its material into an editable Blender scene")
            scene, blender = self.blender.package_reconstruction(spec, triangles, replace(context, timeout_s=step.timeout_s))
            components.update(blender)
            scripts["blender_reconstructed_mesh.py"] = blender["blender_runner_sha256"]
            products.append(Product("source/reconstruction.blend", "scene", scene, "application/x-blender"))
        findings.append(Finding(code="RECONSTRUCTION_REVIEW", severity="review",
                                message="Inspect the GLB silhouette, surface and inferred sides before export."))
        qa = QAReport(passed=True, findings=tuple(findings))
        provenance = Provenance(
            provider="triposr", provider_version=UPSTREAM, input_sha256=digest(encode(plan)),
            workflow_sha256=digest(encode(scripts)),
            licenses=licenses, components=components,
        )
        return products, qa, provenance

    def _sprite(self, plan: ResolvedSpec, context: StepContext, job_id: str
                ) -> tuple[list[Product], QAReport, Provenance]:
        spec = plan.spec
        assert isinstance(spec, SpriteSpec) and plan.art.palette
        reference = self.studio.blobs.read(spec.project_id, plan.reference.sha256) if plan.reference else None
        plan_hash = digest(encode(plan))
        graph = None
        if plan.workflow_id == "pixel-restore":
            assert reference is not None
            raw_png = reference
            provenance = Provenance(provider="pixel-processor", provider_version=__version__, input_sha256=plan_hash,
                                    workflow_sha256=digest(encode({"workflow": plan.workflow_id,
                                                                   "version": plan.workflow_version})))
        else:
            image, guide = self.image_inputs(plan)
            if guide is not None:
                result = self.comfy.execute(plan, context, image, pose_guide=guide)
            else:
                result = self.comfy.execute(plan, context, image)
            raw_png = result.png
            graph = encode(result.graph)
            provenance = Provenance(provider="comfyui", provider_version=result.version, workflow_sha256=digest(graph),
                                    input_sha256=plan_hash, licenses=result.licenses, components=result.components)
        context.check()
        self._stage(job_id, "process", "Recovering the pixel grid and applying alpha, palette and anchor")
        raw = read_png(raw_png)
        intermediates = [Product("raw.png", "raw", raw_png, "image/png")]
        if graph is not None:
            intermediates.append(Product("generation-graph.json", "generation-recipe", graph, "application/json"))
        try:
            restored = restore_sprite(raw, spec.geometry.native_px, plan.art.palette, spec.generation.background,
                                      spec.geometry.anchor, spec.geometry.pivot, spec.geometry.source_crop)
        except ArtelvynError as exc:
            if exc.code not in {"ANCHOR_OUTSIDE_CONTENT", "INVALID_CROP"}:
                raise
            self._stage(job_id, "validate", "Preserving the raw image for a corrected crop or anchor")
            qa = QAReport(validator_version="1.0.1", passed=False,
                          findings=(Finding(code=exc.code, severity="error", message=str(exc)),))
            return intermediates, qa, provenance
        self._stage(job_id, "validate", "Checking sprite contract")
        qa = validate_sprite(restored.image, spec.geometry.native_px, plan.art.palette,
                             grid_confidence=restored.grid_confidence, anchor=restored.anchor, single_subject=True)
        width, height = restored.image.size
        sprite = SpriteMetadata(width=width, height=height, pivot_x=restored.pivot[0], pivot_y=restored.pivot[1],
                                pixels_per_unit=spec.geometry.pixels_per_unit, direction=spec.geometry.facing)
        products = [
            Product("sprite.png", "sprite", png_bytes(restored.image), "image/png", sprite),
            *intermediates,
            Product("preview.png", "preview", png_bytes(restored.image.resize((width * 3, height * 3), Image.Resampling.NEAREST)),
                    "image/png"),
        ]
        if spec.output.editable == "openraster":
            products.append(Product("sprite.ora", "editable-sprite", write_openraster(spec.name, restored.image, raw),
                                    "image/openraster"))
        if spec.output.target == "godot":
            products.append(Product("sprite.tscn", "engine-scene", sprite_scene("sprite.png", sprite),
                                    GODOT_SCENE_TYPE))
        return products, qa, provenance

    def image_inputs(self, plan: ResolvedSpec) -> tuple[bytes | None, bytes | None]:
        """Return the exact reference and pose-guide PNGs a ComfyUI sprite job sends to its provider."""
        spec = plan.spec
        assert isinstance(spec, SpriteSpec)
        if plan.pose_inputs is None:
            return (self.studio.blobs.read(spec.project_id, plan.reference.sha256) if plan.reference else None), None
        inputs = plan.pose_inputs
        with self.studio.registry.connect() as connection:
            self.studio._approved_manifest(connection, spec.project_id, inputs.character_manifest)
        size = spec.geometry.generate_px
        with read_png(self.studio.blobs.read(spec.project_id, inputs.character_artifact)) as source:
            character = ImageOps.contain(source, size, Image.Resampling.NEAREST)
        backdrop = Image.new("RGBA", size, spec.generation.background)
        backdrop.alpha_composite(character, ((size[0] - character.width) // 2, (size[1] - character.height) // 2))
        with read_png(self.studio.blobs.read(spec.project_id, inputs.guide.sha256)) as source:
            skeleton = flatten_guide(source)
        return png_bytes(backdrop), png_bytes(skeleton)

    def mesh_input(self, plan: ResolvedSpec) -> tuple[bytes, tuple[LicenseEvidence, ...]]:
        """Return the cutout an image-to-3D job reconstructs and the licenses that follow it."""
        spec, reference, concept = plan.spec, plan.reference, plan.concept_inputs
        assert isinstance(spec, ImageMeshSpec) and (reference is not None or concept is not None)
        settings = self.studio.settings.triposr
        if settings is None:
            raise ArtelvynError("MODEL_NOT_READY", "Configure the TripoSR runtime in settings.json")
        if concept is not None:
            with self.studio.registry.connect() as connection:
                concept_licenses = self.studio._approved_manifest(connection, spec.project_id, concept.manifest).provenance.licenses
            return (self.studio.blobs.read(spec.project_id, concept.cutout),
                    (*reconstruction_licenses(settings, None, spec.project_id)[:1], *concept_licenses))
        return self.studio.blobs.read(spec.project_id, reference.sha256), reconstruction_licenses(settings, reference, spec.project_id)

    def _terrain(self, plan: ResolvedSpec, context: StepContext, job_id: str
                 ) -> tuple[list[Product], QAReport, Provenance]:
        spec = plan.spec
        assert isinstance(spec, TerrainSpec)
        result = generate_terrain(spec, plan.seed, context.check)
        self._stage(job_id, "validate", "Checking compatible terrain and collision edges")
        qa = validate_edges(result, context.check)
        products = [Product("terrain.png", "terrain-atlas", png_bytes(result.image), "image/png"),
                    Product("collision.png", "collision-mask", png_bytes(result.collision), "image/png"),
                    Product("terrain.json", "terrain-metadata", encode(result.sheet), "application/json"),
                    Product("terrain-preview.png", "preview", png_bytes(result.preview), "image/png")]
        if spec.output.target == "godot":
            products.append(Product("terrain.tres", "engine-tileset",
                                    terrain_tileset("terrain.png", result.sheet, result.collision),
                                    GODOT_RESOURCE_TYPE))
        provenance = Provenance(provider="terrain-generator", provider_version=__version__, input_sha256=digest(encode(plan)),
                                workflow_sha256=digest(encode({name: sha256_file(Path(__file__).with_name(name))
                                                               for name in ("terrain.py", "pixels.py")})))
        return products, qa, provenance

    def _composite(self, plan: ResolvedSpec, context: StepContext, job_id: str
                   ) -> tuple[list[Product], QAReport, Provenance]:
        spec, layout = plan.spec, plan.composite_inputs
        assert isinstance(spec, CompositeSpec) and layout is not None and plan.art.palette
        self.studio.check_composite_reviews(spec.project_id, layout)
        sprite, layers = composite_sprite(layout, lambda value: self.studio.blobs.read(spec.project_id, value), context.check)
        self._stage(job_id, "validate", "Checking palette and canvas for the assembled sprite")
        qa = validate_sprite(sprite, (layout.cel.width, layout.cel.height), plan.art.palette)
        products = [Product("sprite.png", "sprite", png_bytes(sprite), "image/png", layout.cel),
                    Product("composite.json", "composite-layout", encode(layout), "application/json")]
        if spec.output.editable == "openraster":
            products.append(Product("sprite.ora", "editable-sprite", write_layers(spec.name, sprite, layers), "image/openraster"))
        if spec.output.target == "godot":
            products.append(Product("sprite.tscn", "engine-scene", sprite_scene("sprite.png", layout.cel), GODOT_SCENE_TYPE))
        provenance = Provenance(provider="sprite-compositor", provider_version=__version__, input_sha256=digest(encode(plan)),
                                workflow_sha256=digest(encode({name: sha256_file(Path(__file__).with_name(name))
                                                               for name in ("composite.py", "openraster.py")})))
        return products, qa, provenance

    def _material(self, plan: ResolvedSpec, context: StepContext, job_id: str
                  ) -> tuple[list[Product], QAReport, Provenance]:
        spec = plan.spec
        assert isinstance(spec, MaterialSpec) and plan.art.palette
        textures = generate_material(spec, plan.art.palette, plan.seed, context.check)
        self._stage(job_id, "validate", "Checking texture repeat edges, normals and packed channels")
        qa = validate_material(textures, context.check)
        products = [Product(f"{name}.png", name, png_bytes(image), "image/png") for name, image in textures.samples.items()]
        products.extend([Product("material.json", "material-metadata", encode(textures.maps), "application/json"),
                         Product("material-preview.png", "preview", png_bytes(textures.preview), "image/png")])
        if spec.output.target == "godot":
            products.append(Product("material.tres", "engine-material", material_resource(textures.maps), GODOT_RESOURCE_TYPE))
        provenance = Provenance(provider="material-generator", provider_version=__version__, input_sha256=digest(encode(plan)),
                                workflow_sha256=digest(encode({name: sha256_file(Path(__file__).with_name(name))
                                                               for name in ("materials.py", "pixels.py")})))
        return products, qa, provenance

    def _dataset(self, plan: ResolvedSpec, context: StepContext, job_id: str
                 ) -> tuple[list[Product], QAReport, Provenance]:
        spec, inputs = plan.spec, plan.dataset_inputs
        assert isinstance(spec, DatasetSpec) and inputs is not None
        self.studio.check_dataset_reviews(spec.project_id, inputs)
        prepared = prepare_dataset(spec, inputs, lambda value: self.studio.blobs.read(spec.project_id, value), context.check)
        self._stage(job_id, "validate", "Checked normalized image digests and train and validation splits")
        products = []
        for sample, data in zip(prepared.manifest.samples, prepared.images, strict=True):
            caption_path = sample.image.removesuffix(".png") + ".txt"
            products.extend([Product(sample.image, "dataset-image", data, "image/png"),
                             Product(caption_path, "dataset-caption", (sample.caption + "\n").encode(), "text/plain")])
        products.extend([Product("dataset.json", "dataset-metadata", encode(prepared.manifest), "application/json"),
                         Product("dataset.toml", "dataset-config", dataset_toml(prepared.manifest), "application/toml"),
                         Product("dataset-preview.png", "preview", png_bytes(prepared.preview), "image/png")])
        provenance = Provenance(provider="dataset-preparer", provider_version=__version__, input_sha256=digest(encode(plan)),
                                workflow_sha256=sha256_file(Path(__file__).with_name("datasets.py")))
        return products, prepared.findings, provenance

    def _biome(self, plan: ResolvedSpec, context: StepContext, job_id: str
               ) -> tuple[list[Product], QAReport, Provenance]:
        spec, inputs = plan.spec, plan.biome_inputs
        assert isinstance(spec, BiomeSpec) and inputs is not None
        sources = self.studio.biome_sources(spec, inputs)
        terrain = sources[inputs.terrain_manifest]
        indexed = {item.role: item for item in terrain.artifacts}
        roles = ("terrain-atlas", "collision-mask", "terrain-metadata")
        if not set(roles) <= indexed.keys():
            raise ArtelvynError("INVALID_TERRAIN", "The approved tileset is missing its atlas, collision or metadata")
        products = [Product(indexed[role].path, role, self.studio.blobs.read(spec.project_id, indexed[role].sha256),
                            indexed[role].media_type) for role in roles]
        sheet = TerrainSheet.model_validate_json(products[2].content)
        atlas, collision = read_png(products[0].content), read_png(products[1].content)
        if atlas.size != (sheet.width, sheet.height):
            raise ArtelvynError("INVALID_TERRAIN", "The approved atlas does not match its dimensions")
        assets = [select_prop(sources[value], prop) for prop, value in zip(spec.props, inputs.prop_manifests, strict=True)]
        layout = compose_biome(spec, inputs, sheet, collision, assets, plan.seed, context.check)
        self._stage(job_id, "validate", "Confirmed a collision-free route and checked approved prop placement")
        textures = {}
        for item in layout.props:
            if item.texture not in textures:
                data = self.studio.blobs.read(spec.project_id, item.source_artifact)
                textures[item.texture] = read_png(data)
                products.append(Product(item.texture, "prop-texture", data, "image/png"))
        preview = preview_biome(layout, atlas, textures, context.check)
        products.extend([Product("biome.json", "biome-layout", encode(layout), "application/json"),
                         Product("biome-preview.png", "preview", png_bytes(preview), "image/png")])
        if spec.output.target == "godot":
            products.extend([Product("terrain.tres", "engine-tileset", terrain_tileset("terrain.png", sheet, collision),
                                     GODOT_RESOURCE_TYPE),
                             Product("biome.tscn", "engine-scene", biome_scene(layout), GODOT_SCENE_TYPE)])
        qa = QAReport(passed=True, findings=(Finding(code="BIOME_ROUTE", severity="info",
                                                      message=f"Verified a route through {len(layout.route)} cells."),))
        provenance = Provenance(provider="biome-composer", provider_version=__version__, input_sha256=digest(encode(plan)),
                                workflow_sha256=sha256_file(Path(__file__).with_name("biome.py")))
        return products, qa, provenance

    def _parallax(self, plan: ResolvedSpec, context: StepContext, job_id: str
                  ) -> tuple[list[Product], QAReport, Provenance]:
        spec = plan.spec
        assert isinstance(spec, ParallaxSpec) and plan.art.palette
        render = generate_parallax(spec, plan.art.palette, plan.seed, context.check)
        self._stage(job_id, "validate", "Checking the repeat seams and alpha coverage of all background layers")
        qa = validate_parallax(render, context.check)
        products = [Product(layer.texture, "parallax-layer", png_bytes(image), "image/png")
                    for layer, image in zip(render.layout.layers, render.images, strict=True)]
        products.extend([Product("parallax.json", "parallax-metadata", encode(render.layout), "application/json"),
                         Product("parallax-preview.png", "preview", png_bytes(render.preview), "image/png")])
        if spec.output.target == "godot":
            products.append(Product("parallax.tscn", "engine-scene", parallax_scene(render.layout), GODOT_SCENE_TYPE))
        provenance = Provenance(provider="parallax-generator", provider_version=__version__, input_sha256=digest(encode(plan)),
                                workflow_sha256=digest(encode({name: sha256_file(Path(__file__).with_name(name))
                                                               for name in ("parallax.py", "godot.py")})))
        return products, qa, provenance

    def _pack(self, plan: ResolvedSpec, context: StepContext) -> tuple[list[Product], QAReport, Provenance]:
        spec = plan.spec
        assert isinstance(spec, PackSpec) and plan.pack_manifests is not None
        selected = self.studio.pack_members(spec, plan.pack_manifests)
        products = []
        members = []
        for value, member in zip(plan.pack_manifests, selected, strict=True):
            context.check()
            child = member.resolved_spec.spec
            prefix = f"assets/{member.asset.asset_id}/r{member.asset.revision:06d}"
            manifest_path = f"{prefix}/artelvyn-manifest.json"
            members.append(PackMember(asset=member.asset, kind=child.kind, target=child.output.target,
                                      manifest_digest=value, manifest_path=manifest_path))
            manifest_bytes = self.studio.blobs.read(spec.project_id, value)
            products.append(Product(manifest_path, "packed-manifest", manifest_bytes, "application/json"))
            for artifact in member.artifacts:
                if not artifact.exported:
                    continue
                context.check()
                content = self.studio.blobs.read(spec.project_id, artifact.sha256)
                products.append(Product(f"{prefix}/{artifact.path}", "packed-artifact", content, artifact.media_type))
        index = PackIndex(target=spec.output.target, members=tuple(members))
        products.insert(0, Product("pack.json", "pack-index", encode(index), "application/json"))
        provenance = Provenance(provider="asset-packager", provider_version=__version__, input_sha256=digest(encode(plan)),
                                workflow_sha256=sha256_file(Path(__file__)))
        return products, QAReport(passed=True), provenance

    def _animation(self, plan: ResolvedSpec, context: StepContext, job_id: str
                   ) -> tuple[list[Product], QAReport, Provenance]:
        spec = plan.spec
        assert isinstance(spec, AnimationSpec) and plan.animation_inputs is not None
        sheet = self.studio.animation_sheet(spec, plan.animation_inputs)
        image = pack(sheet, lambda value: self.studio.blobs.read(spec.project_id, value), context.check)
        self._stage(job_id, "validate", "Verifying the animation sheet and timing manifest")
        preview = None
        qa = QAReport(passed=True)
        if plan.workflow_version != "1.0.0":
            preview, qa = review_animation(sheet, image, context.check)
        products = self._animation_products(sheet, image, spec.output.target, preview)
        provenance = Provenance(provider="sprite-packer", provider_version=__version__, input_sha256=digest(encode(plan)),
                                workflow_sha256=digest(encode({"workflow": plan.workflow_id, "version": plan.workflow_version})))
        return products, qa, provenance

    def _animated_composite(self, plan: ResolvedSpec, context: StepContext, job_id: str
                            ) -> tuple[list[Product], QAReport, Provenance]:
        spec, layout = plan.spec, plan.animated_composite_inputs
        assert isinstance(spec, AnimatedCompositeSpec) and layout is not None and plan.art.palette
        self.studio.check_composite_reviews(spec.project_id, layout)
        sheet = layout.sheet
        size = (sheet.width, sheet.height)
        base_bytes = self.studio.blobs.read(spec.project_id, layout.base_artifact)
        products = [Product(layout.base_texture, "animation-layer", base_bytes, "image/png"),
                    Product("equipment.json", "animation-layer-layout", encode(layout), "application/json")]
        if layout.attachment_artifact is not None:
            products.append(Product("attachments.json", "animation-attachments",
                                    self.studio.blobs.read(spec.project_id, layout.attachment_artifact), "application/json"))
        with read_png(base_bytes) as base, Image.new("RGBA", size) as merged:
            if base.size != size:
                raise ArtelvynError("INVALID_FRAME", "The base clip's image differs from its approved sheet dimensions")
            for depth in ("behind", "in-front"):
                if depth == "in-front":
                    merged.alpha_composite(base)
                for track in (track for track in layout.layers if track.depth == depth):
                    context.check()
                    data = self.studio.blobs.read(spec.project_id, track.source_artifact)
                    with read_png(data) as source, render_equipment_track(sheet, track, source, context.check) as atlas:
                        merged.alpha_composite(atlas)
                        content = png_bytes(atlas)
                    if len(content) > 32 * 1024**2:
                        raise ArtelvynError("SHEET_TOO_LARGE", f"The {track.name} sheet exceeds the import size limit")
                    products.append(Product(track.texture, "animation-layer", content, "image/png"))

            self._stage(job_id, "validate", "Checking the combined frames and synchronized animation timeline")
            cel_size = (sheet.cel.width, sheet.cel.height)
            findings, frames = [], []
            for frame in sheet.frames:
                context.check()
                with merged.crop((frame.x, frame.y, frame.x + cel_size[0], frame.y + cel_size[1])) as cel:
                    if cel.getchannel("A").getbbox() is not None:
                        frame_qa = validate_sprite(cel, cel_size, plan.art.palette)
                        findings.extend(finding.model_copy(update={"message": f"{frame.name} · {finding.message}"})
                                        for finding in frame_qa.findings)
                    frame_bytes = png_bytes(cel)
                frames.append(frame.model_copy(update={"source_artifact": digest(frame_bytes), "source_manifest": None}))
                products.append(Product(f"frames/{frame.name}.png", "animation-frame", frame_bytes, "image/png"))
            final_sheet = sheet.model_copy(update={"frames": tuple(frames)})
            preview, clip_qa = review_animation(final_sheet, merged, context.check)
            products = self._animation_products(final_sheet, merged, spec.output.target, preview) + products
        if spec.output.target == "godot":
            products.append(Product("equipment.tscn", "engine-layered-clip", layered_animation_scene(layout), GODOT_SCENE_TYPE))
        findings.extend(clip_qa.findings)
        qa = QAReport(validator_version=clip_qa.validator_version, passed=all(item.severity != "error" for item in findings),
                      findings=tuple(findings))
        provenance = Provenance(provider="sprite-compositor", provider_version=__version__, input_sha256=digest(encode(plan)),
                                workflow_sha256=digest(encode({name: sha256_file(Path(__file__).with_name(name))
                                                               for name in ("animation.py", "composite.py")})))
        return products, qa, provenance

    def _import_atlas(self, plan: ResolvedSpec, context: StepContext, job_id: str
                      ) -> tuple[list[Product], QAReport, Provenance]:
        spec, reference = plan.spec, plan.reference
        assert isinstance(spec, AtlasAnimationSpec) and reference is not None and plan.art.palette
        width, height = spec.canvas_px
        px, py = spec.pivot if spec.pivot is not None else (width / 2, height - 1)
        cel = SpriteMetadata(width=width, height=height, pivot_x=px, pivot_y=py, pixels_per_unit=spec.pixels_per_unit,
                             direction=spec.direction)
        timings = tuple(FrameContent(frame.duration_ms, reference.sha256, frame.events) for frame in spec.frames)
        sheet = layout_frames(cel, None, spec.loop, timings)
        palette = {rgb(color) for color in plan.art.palette}
        palette_review = False
        frames, products = [], []
        data = self.studio.blobs.read(spec.project_id, reference.sha256)
        with read_png(data) as authored, Image.new("RGBA", (sheet.width, sheet.height)) as packed:
            if authored.size != spec.atlas_size_px:
                raise ArtelvynError("INVALID_ATLAS", "The registered PNG dimensions differ from the authored atlas metadata")
            for frame, source in zip(sheet.frames, spec.frames, strict=True):
                context.check()
                x, y, w, h = source.region_px
                with authored.crop((x, y, x + w, y + h)) as region, Image.new("RGBA", spec.canvas_px) as sprite:
                    if not palette_review:
                        colors = np.asarray(region)
                        visible = colors[:, :, 3] > 0
                        palette_review = any(tuple(color) not in palette for color in np.unique(colors[:, :, :3][visible], axis=0))
                    sprite.paste(region, source.offset_px)
                    packed.paste(sprite, (frame.x, frame.y))
                    content = png_bytes(sprite)
                frames.append(frame.model_copy(update={"source_artifact": digest(content)}))
                products.append(Product(f"frames/{frame.name}.png", "animation-frame", content, "image/png"))
            sheet = sheet.model_copy(update={"frames": tuple(frames)})
            self._stage(job_id, "validate", "Checking the restored canvas and authored animation timeline")
            preview, qa = review_animation(sheet, packed, context.check)
            products = self._animation_products(sheet, packed, spec.output.target, preview) + products
        if palette_review:
            finding = Finding(code="PALETTE_REVIEW", severity="review", message="The authored atlas uses colors outside the resolved style palette.")
            qa = qa.model_copy(update={"findings": (*qa.findings, finding)})
        provenance = Provenance(provider="authored-atlas", provider_version=__version__, input_sha256=digest(encode(plan)),
                                workflow_sha256=digest(encode({name: sha256_file(Path(__file__).with_name(name))
                                                               for name in ("animation.py", "worker.py")})))
        return products, qa, provenance

    def _rig_animation(self, plan: ResolvedSpec, context: StepContext, job_id: str
                       ) -> tuple[list[Product], QAReport, Provenance]:
        spec, inputs = plan.spec, plan.rig_animation_inputs
        assert isinstance(spec, (RigAnimationSpec, AuthoredClipSpec)) and plan.art.palette
        products, frames, findings = [], [], []
        licenses: tuple[LicenseEvidence, ...] = ()
        authored = isinstance(spec, AuthoredClipSpec)
        target = plan.authored_retarget_target
        if authored:
            rig = plan.authored_rig
            assert rig is not None
            original = self.studio.blobs.read(spec.project_id, rig.sha256)
            duration = rig.animations[spec.animation].duration_ms
            request = spec.model_dump(mode="json", include={"direction", "sprite_px", "frame_padding", "attachments"})
            character_manifest = None
            if isinstance(spec, AuthoredRetargetSpec):
                assert target is not None
                atomic_write(context.directory / "authored-source.glb", isolate_animation(original, spec.animation))
                target_data = self.studio.blobs.read(spec.project_id, target.sha256)
                atomic_write(context.directory / "authored-target.glb", isolate_animation(target_data, None))
                request.update(spec.model_dump(mode="json", include={"joint_map", "sample_fps", "root_motion", "limbs"}))
            else:
                atomic_write(context.directory / "authored-clip.glb", isolate_animation(original, spec.animation))
                products.append(Product("source/rig.glb", "mesh", original, "model/gltf-binary"))
            licenses = tuple(LicenseEvidence(identifier="Registered rig usage rights",
                                             source=f"{spec.project_id}/{item.rig_id} {item.sha256}", terms=item.rights,
                                             commercial_use_reviewed=item.commercial_use_reviewed)
                             for item in dict.fromkeys((rig, target) if target is not None else (rig,)))
        else:
            assert inputs is not None
            with self.studio.registry.connect() as connection:
                self.studio._approved_manifest(connection, spec.project_id, inputs.rig_manifest)
            atomic_write(context.directory / "approved-rig.blend", self.studio.blobs.read(spec.project_id, inputs.scene))
            duration = inputs.duration_ms
            request = {"clip": spec.clip, "cel": inputs.cel.model_dump(mode="json"), "height_m": inputs.height_m}
            character_manifest = inputs.rig_manifest

        count = spec.frame_count
        ticks = [index * duration // count for index in range(count + 1)]
        request["duration_ms"] = duration
        request["sample_ms"] = ticks[:-1] if spec.loop else [round(index * duration / (count - 1)) for index in range(count)]
        has_attachments = bool(spec.attachments) if authored else plan.workflow_version != "1.0.0"
        if has_attachments:
            request["frame_starts_ms"] = ticks[:-1]
        result = self.blender.execute(plan, context, rig_animation=request)
        if authored:
            pivot_x, pivot_y = result.pivots[spec.direction]
            cel = SpriteMetadata(width=spec.sprite_px, height=spec.sprite_px, pivot_x=pivot_x, pivot_y=pivot_y,
                                 pixels_per_unit=result.pixels_per_unit, direction=spec.direction)
        else:
            assert inputs is not None
            cel = inputs.cel

        self._stage(job_id, "validate", "Checking the rendered frames, timing, and loop seam")
        if target is not None:
            glb = (context.directory / "character.glb").read_bytes()
            joints, animations = inspect_authored_rig(glb)
            if set(joints) != set(target.joints) or len(animations) != 1:
                raise ArtelvynError("INVALID_RIG", "The retargeted GLB must retain all target joints and one animation")
            if abs(animations[0].duration_ms - duration) > 1:
                raise ArtelvynError("INVALID_RIG", f"The retargeted GLB has a {animations[0].duration_ms} ms clip. Expected {duration} ms.")
            products.extend([Product("character.glb", "mesh", glb, "model/gltf-binary"),
                             Product("source/character.blend", "scene", (context.directory / "character.blend").read_bytes(),
                                     "application/x-blender")])
            if spec.output.target == "godot":
                products.append(Product("source/.gdignore", "engine-settings", b"", "application/octet-stream"))
        images = {}
        size = (cel.width, cel.height)
        for index in range(count):
            context.check()
            filename = f"frame-{index:03d}.png"
            with read_png((context.directory / filename).read_bytes()) as source:
                if source.size != (size[0] * 2, size[1] * 2):
                    raise ArtelvynError("VALIDATION_FAILED", f"The Blender frame {index} has an unexpected canvas size")
                sprite = finish_pixel_art(apply_palette(np.asarray(source.resize(size, Image.Resampling.BOX)), plan.art.palette),
                                          plan.art.palette, plan.art.outline)
            qa = validate_sprite(sprite, size, plan.art.palette)
            findings.extend(finding.model_copy(update={"message": f"{filename} · {finding.message}"}) for finding in qa.findings)
            content = png_bytes(sprite)
            value = digest(content)
            images[value] = content
            frames.append(FrameContent(ticks[index + 1] - ticks[index], value, spec.markers.get(index, ())))
            products.append(Product(f"frames/{filename}", "animation-frame", content, "image/png"))
        sheet = layout_frames(cel, character_manifest, spec.loop, frames)
        if has_attachments:
            attachments = AttachmentTrack.model_validate_json((context.directory / "attachments.json").read_bytes())
            validate_attachment_track(attachments, sheet)
            products.append(Product("attachments.json", "animation-attachments", encode(attachments), "application/json"))
        atlas = pack(sheet, images.__getitem__, context.check)
        preview, qa = review_animation(sheet, atlas, context.check)
        findings.extend(qa.findings)
        if len(images) == 1:
            findings.append(Finding(code="RIG_CLIP_STATIC", severity="review", message="All rendered frames match at this resolution"))
        qa = QAReport(validator_version=qa.validator_version, passed=all(item.severity != "error" for item in findings),
                      findings=tuple(findings))
        products = self._animation_products(sheet, atlas, spec.output.target, preview) + products
        provenance = Provenance(provider="blender", provider_version=result.version, input_sha256=digest(encode(plan)),
                                workflow_sha256=result.runner_sha256, licenses=licenses)
        return products, qa, provenance

    @staticmethod
    def _animation_products(sheet: AnimationSheet, image: Image.Image, target: ExportTarget,
                            preview: bytes | None) -> list[Product]:
        image_data = png_bytes(image)
        if len(image_data) > 32 * 1024**2:
            raise ArtelvynError("SHEET_TOO_LARGE", "The packed sheet exceeds the preview and import size limit")
        products = [Product("animation.png", "sprite-sheet", image_data, "image/png", atlas=sheet),
                    Product("animation.json", "animation-timing", encode(sheet), "application/json")]
        if preview is not None and len(preview) <= 32 * 1024**2:
            products.append(Product("animation-preview.png", "preview", preview, "image/png"))
        if target == "godot":
            products.append(Product("animation.tscn", "engine-scene", animation_scene("animation.png", sheet),
                                    GODOT_SCENE_TYPE))
        return products

    def _effect(self, plan: ResolvedSpec, context: StepContext, job_id: str
                ) -> tuple[list[Product], QAReport, Provenance]:
        spec = plan.spec
        assert isinstance(spec, EffectSpec) and plan.art.palette
        clip = generate_effect(spec, plan.art.palette, plan.seed, context.check)
        self._stage(job_id, "validate", "Checking effect frames, timing and transparent palette")
        qa = validate_effect(clip, plan.art.palette, context.check)
        preview = animation_preview(clip.sheet, clip.cels, context.check)
        products = self._animation_products(clip.sheet, clip.atlas, spec.output.target, preview)
        products.extend(Product(f"frames/{frame.name}.png", "animation-frame", data, "image/png")
                        for frame, data in zip(clip.sheet.frames, clip.pngs, strict=True))
        provenance = Provenance(provider="effect-generator", provider_version=__version__, input_sha256=digest(encode(plan)),
                                workflow_sha256=sha256_file(Path(__file__).with_name("effects.py")))
        return products, qa, provenance

    def _painted(self, plan: ResolvedSpec, context: StepContext, job_id: str
                 ) -> tuple[list[Product], QAReport, Provenance]:
        spec = plan.spec
        assert isinstance(spec, PaintedSpriteSpec) and plan.art.palette
        clip = paint_frames(spec, context.check)
        self._stage(job_id, "validate", "Checking painted frames, timing and palette")
        qa = validate_effect(clip, plan.art.palette, context.check)
        preview = animation_preview(clip.sheet, clip.cels, context.check)
        products = self._animation_products(clip.sheet, clip.atlas, spec.output.target, preview)
        products.extend(Product(f"frames/{frame.name}.png", "animation-frame", data, "image/png")
                        for frame, data in zip(clip.sheet.frames, clip.pngs, strict=True))
        provenance = Provenance(provider="pixel-painter", provider_version=__version__, input_sha256=digest(encode(plan)),
                                workflow_sha256=sha256_file(Path(__file__).with_name("painting.py")))
        return products, qa, provenance

    def _artcraft(self, plan: ResolvedSpec, context: StepContext, job_id: str
                  ) -> tuple[list[Product], QAReport, Provenance]:
        from . import artcraft

        spec = plan.spec
        assert isinstance(spec, ArtCraftSpec)
        cli = find_artcraft(self.studio.settings.artcraft, spec.geometry.app)
        if cli is None:
            raise ArtelvynError("PROVIDER_NOT_READY", f"Install the ArtCraft {spec.geometry.app} app or set artcraft in settings.json")
        self._stage(job_id, "draw", f"Drawing with {spec.geometry.app} and rendering {spec.geometry.frames} frames")
        frames = artcraft.render_frames(spec, cli, context)
        self._stage(job_id, "validate", "Checking the rendered frames" + (" and palette" if spec.geometry.pixel_px else ""))
        clip = artcraft.build_clip(spec, frames, plan.art.palette, plan.art.outline)
        qa = artcraft.validate_clip(spec, clip, plan.art.palette)
        preview = animation_preview(clip.sheet, clip.cels, context.check)
        products = self._animation_products(clip.sheet, clip.atlas, spec.output.target, preview)
        products.extend(Product(f"frames/{frame.name}.png", "animation-frame", data, "image/png")
                        for frame, data in zip(clip.sheet.frames, clip.pngs, strict=True))
        document = context.directory / artcraft.DOCUMENTS[spec.geometry.app]
        if document.is_file():
            products.append(Product(f"source/{document.name}", "scene", document.read_bytes(), "application/octet-stream"))
            if spec.output.target == "godot":
                products.append(Product("source/.gdignore", "engine-settings", b"", "application/octet-stream"))
        provenance = Provenance(provider=f"artcraft-{spec.geometry.app}", provider_version=artcraft.version(cli),
                                input_sha256=digest(encode(plan)),
                                workflow_sha256=sha256_file(Path(__file__).with_name("artcraft.py")))
        return products, qa, provenance

    def _sound(self, plan: ResolvedSpec, context: StepContext, job_id: str
               ) -> tuple[list[Product], QAReport, Provenance]:
        from . import artcraft, sound

        spec = plan.spec
        assert isinstance(spec, SoundSpec)
        cli = find_artcraft(self.studio.settings.artcraft, "soundcraft")
        if cli is None:
            raise ArtelvynError("PROVIDER_NOT_READY", "Install the ArtCraft SoundCraft app or set artcraft in settings.json")
        self._stage(job_id, "perform", f"Running {len(spec.geometry.steps)} SoundCraft steps and bouncing the mix")
        result = sound.perform(spec, cli, context)
        self._stage(job_id, "validate", "Trimming, normalizing and measuring the sound")
        metrics = sound.measure(result)
        qa = sound.validate(spec, result, metrics)
        products = [Product("sound.wav", "sound", result.wav, "audio/wav"),
                    Product("sound.json", "sound-metadata", encode({**metrics, "loop": spec.geometry.loop}), "application/json"),
                    Product("waveform.png", "preview", sound.waveform(result), "image/png")]
        session = context.directory / sound.SESSION
        if session.is_file():
            products.append(Product(f"source/{sound.SESSION}", "scene", session.read_bytes(), "application/octet-stream"))
            if spec.output.target == "godot":
                products.append(Product("source/.gdignore", "engine-settings", b"", "application/octet-stream"))
        provenance = Provenance(provider="artcraft-soundcraft", provider_version=artcraft.version(cli),
                                input_sha256=digest(encode(plan)),
                                workflow_sha256=sha256_file(Path(__file__).with_name("sound.py")))
        return products, qa, provenance

    def _refine_mesh(self, plan: ResolvedSpec, context: StepContext, job_id: str
                     ) -> tuple[list[Product], QAReport, Provenance]:
        spec, inputs = plan.spec, plan.mesh_refine_inputs
        assert isinstance(spec, MeshRefineSpec) and inputs is not None
        licenses: list = []
        with self.studio.registry.connect() as connection:
            for value in plan.approval_dependencies():
                licenses.extend(self.studio._approved_manifest(connection, spec.project_id, value).provenance.licenses)
        atomic_write(context.directory / "source.glb", self.studio.blobs.read(spec.project_id, inputs.source_artifact))
        if inputs.low_artifact is not None:
            atomic_write(context.directory / "low.glb", self.studio.blobs.read(spec.project_id, inputs.low_artifact))
        runner = Path(__file__).with_name("resources") / "blender_mesh_refine.py"
        request = context.directory / "mesh-refine-request.json"
        atomic_write(request, encode({
            "source": "source.glb", "low": "low.glb" if inputs.low_artifact else None, "asset_id": spec.asset_id,
            "target_faces": spec.target_faces, "symmetry": spec.symmetry, "preserve_sharp": spec.preserve_sharp,
            "sharp_angle_deg": spec.sharp_angle_deg, "texture_px": spec.texture_px, "samples": spec.bake_samples}))
        self.blender._run_script(runner, request, context)
        self._stage(job_id, "validate", "Checking the refined mesh, baked texture set and surface deviation")
        return refined_mesh_products(spec, context.directory, licenses, plan, sha256_file(runner))

    def _transition(self, plan: ResolvedSpec, context: StepContext, job_id: str
                    ) -> tuple[list[Product], QAReport, Provenance]:
        spec, inputs = plan.spec, plan.transition_inputs
        assert isinstance(spec, StructureTransitionSpec) and inputs is not None and plan.art.palette
        with self.studio.registry.connect() as connection:
            for value in (inputs.start_manifest, inputs.end_manifest):
                self.studio._approved_manifest(connection, spec.project_id, value)
        with read_png(self.studio.blobs.read(spec.project_id, inputs.start_artifact)) as start, \
                read_png(self.studio.blobs.read(spec.project_id, inputs.end_artifact)) as end:
            clip = render_transition(spec, inputs, start, end, plan.art.palette, plan.seed, context.check)
            self._stage(job_id, "validate", "Checking the transition endpoints, colors and timing")
            qa = validate_transition(clip, start, end, plan.art.palette)
        preview, review = review_animation(clip.sheet, clip.atlas, context.check)
        qa = qa.model_copy(update={"findings": qa.findings + review.findings})
        products = self._animation_products(clip.sheet, clip.atlas, spec.output.target, preview)
        products.extend(Product(f"frames/{frame.name}.png", "animation-frame", data, "image/png")
                        for frame, data in zip(clip.sheet.frames, clip.pngs, strict=True))
        provenance = Provenance(provider="structure-transition", provider_version=__version__, input_sha256=digest(encode(plan)),
                                workflow_sha256=sha256_file(Path(__file__).with_name("transitions.py")))
        return products, qa, provenance

    def _blender(self, plan: ResolvedSpec, context: StepContext, job_id: str
                 ) -> tuple[list[Product], QAReport, Provenance]:
        spec = plan.spec
        assert isinstance(spec, (TowerSpec, TowerStateSpec, RigSpec, PropSpec, RetargetSpec)) and plan.art.palette
        is_rig = isinstance(spec, (RigSpec, RetargetSpec))
        label = {"rigged-character": "character", "retargeted-rig": "character", "watchtower": "watchtower",
                 "tower-state": "watchtower", "environment-prop": "prop"}[spec.kind]
        sprite_label = "tower" if label == "watchtower" else label
        state = plan.tower_state_inputs
        if isinstance(spec, RetargetSpec):
            assert plan.retarget_inputs is not None
            source, target = self.studio.retarget_sources(spec, plan.retarget_inputs)
            source_rig, target_rig = source.resolved_spec.spec, target.resolved_spec.spec
            assert isinstance(source_rig, RigSpec) and isinstance(target_rig, RigSpec)
            geometry = target_rig.geometry.model_copy(update={"clips": spec.clips})
            for name, manifest in (("source.glb", source), ("target.glb", target)):
                context.check()
                artifact = next(item for item in manifest.artifacts if item.path == "character.glb")
                atomic_write(context.directory / name, self.studio.blobs.read(spec.project_id, artifact.sha256))
            params = {"shape": geometry.model_dump(mode="json"), "fps": spec.sample_fps,
                      "height_ratio": geometry.height_m / source_rig.geometry.height_m}
            result = self.blender.execute(plan, context, retarget=params)
        elif isinstance(spec, TowerStateSpec):
            assert state is not None
            with self.studio.registry.connect() as connection:
                self.studio._approved_manifest(connection, spec.project_id, state.base_manifest)
            geometry = state.geometry
            result = self._render_blender(plan, context)
        else:
            geometry = spec.geometry
            result = self._render_blender(plan, context)

        self._stage(job_id, "process", "Normalizing the orthographic views")
        products, findings = [], []
        approved_views = {item.direction: item for item in state.views} if state is not None else None
        width = geometry.sprite_px
        for direction in geometry.directions:
            context.check()
            raw = read_png((context.directory / f"raw-{direction}.png").read_bytes())
            downsized = raw.resize((width, width), Image.Resampling.BOX)
            sprite = finish_pixel_art(apply_palette(np.asarray(downsized), plan.art.palette), plan.art.palette, plan.art.outline)
            bounds = sprite.getbbox()
            if bounds is None:
                raise ArtelvynError("VALIDATION_FAILED", f"Blender produced an empty view for {direction}")
            pivot_x, pivot_y = result.pivots[direction]
            metadata = SpriteMetadata(width=width, height=width, pivot_x=pivot_x, pivot_y=pivot_y,
                                      pixels_per_unit=result.pixels_per_unit, direction=direction)
            if approved_views is not None and metadata != approved_views[direction]:
                raise ArtelvynError("INCOMPATIBLE_FRAMES", f"The tower state's framing differs from the approved {direction} view")
            name = f"{sprite_label}-{direction}"
            products.append(Product(f"{name}.png", "directional-sprite", png_bytes(sprite), "image/png", metadata))
            if spec.output.target == "godot":
                products.append(Product(f"{name}.tscn", "engine-scene", sprite_scene(f"{name}.png", metadata),
                                        GODOT_SCENE_TYPE))
            qa = validate_sprite(sprite, (width, width), plan.art.palette)
            findings.extend(qa.findings)
        self._stage(job_id, "validate", "Checking orthographic sprites and the GLB container")
        mesh_path = context.directory / f"{label}.glb"
        if is_rig:
            metadata = rig_metadata(mesh_path, geometry.clips, result.triangles)
            guides = geometry.pose_guides
            if guides is not None:
                for clip in metadata["clips"]:
                    samples = result.pose_guides.get(clip["name"], [])
                    ticks = [sample["start_ms"] for sample in samples]
                    if (len(samples) != guides.frames_per_clip or ticks[0] != 0 or
                            ticks != sorted(set(ticks)) or ticks[-1] >= clip["duration_ms"]):
                        raise ArtelvynError("INVALID_RIG", "Projected guide times do not match the animation")
                    for index, sample in enumerate(samples):
                        context.check()
                        name = f"pose-guides/{clip['name']}-{index:02}.json"
                        if sample["path"] != name:
                            raise ArtelvynError("INVALID_RIG", "A projected guide path does not match its frame")
                        path = safe_path(context.directory, name)
                        guide = PoseGuide.model_validate_json(path.read_bytes())
                        if guide.canvas_px != (guides.canvas_px, guides.canvas_px):
                            raise ArtelvynError("INVALID_RIG", "A projected rig guide has the wrong canvas size")
                        products.append(Product(name, "pose-guide", encode(guide), "application/json"))
                    clip["pose_guides"] = {"direction": guides.direction, "samples": samples}
            products.append(Product("rig.json", "rig-metadata", encode(metadata), "application/json"))
        else:
            gltf = validate_glb(mesh_path)
            if plan.material_manifests is not None:
                expected = {"stone": {"Stone masonry", "Dressed stone"}, "timber": {"Dark timber", "Timber infill"},
                            "roof": {"Roof shingles"}}
                required = set().union(*(expected[slot] for slot in plan.material_manifests))
                if state is not None:
                    required.intersection_update(material.get("name") for material in gltf["materials"])
                packed = {material.get("name") for material in gltf["materials"] if
                          {"normalTexture", "occlusionTexture"} <= material.keys() and
                          {"baseColorTexture", "metallicRoughnessTexture"} <= material.get("pbrMetallicRoughness", {}).keys()}
                if required and (not required <= packed or not gltf.get("images")):
                    raise ArtelvynError("INVALID_MATERIAL", "The Blender GLB is missing requested PBR texture bindings")
        if state is not None:
            products.append(Product("tower-state.json", "tower-state-layout", encode(state), "application/json"))
        if isinstance(spec, PropSpec) and spec.geometry.form in STRUCTURE_FORMS:
            module = StructureModule.model_validate_json((context.directory / "module.json").read_bytes())
            if (module.form, module.grid_m, module.height_m) != (spec.geometry.form, spec.geometry.footprint_m, spec.geometry.height_m):
                raise ArtelvynError("VALIDATION_FAILED", "Structure dimensions do not match the approved spec")
            products.append(Product("module.json", "structure-metadata", encode(module), "application/json"))
            if spec.output.target == "godot":
                products.append(Product("module.tscn", "engine-scene", structure_scene(module), GODOT_SCENE_TYPE))
        findings.append(Finding(code="TRIANGLE_COUNT", severity="info", message=f"Editable scene has {result.triangles} triangles"))
        scene_path = f"{label}.blend"
        if spec.output.target == "godot":
            scene_path = f"source/{scene_path}"
            products.append(Product("source/.gdignore", "engine-settings", b"", "application/octet-stream"))
        products.extend([
            Product(f"{label}.glb", "mesh", mesh_path.read_bytes(), "model/gltf-binary"),
            Product(scene_path, "scene", (context.directory / f"{label}.blend").read_bytes(), "application/x-blender"),
            Product("scene-spec.json", "scene-spec", (context.directory / "blender-request.json").read_bytes(), "application/json"),
        ])
        provenance = Provenance(provider="blender", provider_version=result.version, workflow_sha256=result.runner_sha256,
                                input_sha256=digest(encode(plan)))
        return products, QAReport(passed=all(item.severity != "error" for item in findings), findings=tuple(findings)), provenance

    def _render_blender(self, plan: ResolvedSpec, context: StepContext):
        if plan.material_manifests is not None:
            materials = {}
            project = plan.spec.project_id
            for slot, material in self.studio.tower_materials(project, plan.material_manifests).items():
                source = material.resolved_spec.spec
                assert isinstance(source, MaterialSpec)
                maps = {}
                for artifact in material.artifacts:
                    if artifact.role in {"albedo", "normal", "orm"}:
                        context.check()
                        filename = f"{slot}-{artifact.role}.png"
                        data = self.studio.blobs.read(project, artifact.sha256)
                        atomic_write(context.directory / filename, data)
                        maps[artifact.role] = filename
                materials[slot] = {"repeat_m": source.geometry.repeat_m, "maps": maps}
            return self.blender.execute(plan, context, materials)
        return self.blender.execute(plan, context)

    def _publish(self, job_id: str, plan: ResolvedSpec, workflow: Workflow, products: list[Product],
                 qa: QAReport, provenance: Provenance) -> None:
        spec = plan.spec
        licenses = list(provenance.licenses)
        for manifest_digest in plan.dependency_manifests:
            parent = self.studio.manifest(spec.project_id, manifest_digest)
            for evidence in parent.provenance.licenses:
                if evidence not in licenses:
                    licenses.append(evidence)
        provenance = provenance.model_copy(update={"licenses": tuple(licenses)})
        artifacts = tuple(
            ManifestArtifact(role=item.role, path=item.name, sha256=self.studio.blobs.put(spec.project_id, item.content),
                             bytes=len(item.content), media_type=item.mime, sprite=item.sprite, atlas=item.atlas)
            for item in products
        )
        with self.studio.registry.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if isinstance(spec, AnimationSpec) and plan.animation_inputs is not None:
                self.studio.animation_sheet(spec, plan.animation_inputs, connection)
            if plan.pose_inputs is not None:
                self.studio._approved_manifest(connection, spec.project_id, plan.pose_inputs.character_manifest)
            if isinstance(spec, BiomeSpec) and plan.biome_inputs is not None:
                self.studio.biome_sources(spec, plan.biome_inputs, connection)
            if plan.material_manifests is not None:
                self.studio.tower_materials(spec.project_id, plan.material_manifests, connection)
            if plan.dataset_inputs is not None:
                self.studio.check_dataset_reviews(spec.project_id, plan.dataset_inputs, connection)
            if isinstance(spec, RetargetSpec) and plan.retarget_inputs is not None:
                self.studio.retarget_sources(spec, plan.retarget_inputs, connection)
            if isinstance(spec, PackSpec) and plan.pack_manifests is not None:
                self.studio.pack_members(spec, plan.pack_manifests, connection)
            if plan.rig_animation_inputs is not None:
                self.studio._approved_manifest(connection, spec.project_id, plan.rig_animation_inputs.rig_manifest)
            if plan.composite_inputs is not None:
                self.studio.check_composite_reviews(spec.project_id, plan.composite_inputs, connection)
            if plan.animated_composite_inputs is not None:
                self.studio.check_composite_reviews(spec.project_id, plan.animated_composite_inputs, connection)
            if plan.tower_state_inputs is not None:
                self.studio._approved_manifest(connection, spec.project_id, plan.tower_state_inputs.base_manifest)
            if connection.execute("SELECT cancel_requested FROM jobs WHERE id=?", (job_id,)).fetchone()[0]:
                raise JobCancelled()
            revision = connection.execute("SELECT COALESCE(MAX(revision),0)+1 FROM revisions WHERE project_id=? AND asset_id=?",
                                          (spec.project_id, spec.asset_id)).fetchone()[0]
            manifest = AssetManifest(project_id=spec.project_id, asset=AssetRevision(asset_id=spec.asset_id, revision=revision),
                                     job_id=job_id, resolved_spec=plan, workflow=workflow, artifacts=artifacts,
                                     provenance=provenance, qa=qa)
            payload = encode(manifest)
            payload_hash = self.studio.blobs.put(spec.project_id, payload)
            manifest_path = safe_path(self.studio.home / "projects", f"{spec.project_id}/manifests/{spec.asset_id}/r{revision:06d}.json")
            atomic_write(manifest_path, payload)
            connection.execute("INSERT INTO revisions VALUES (?,?,?,?,?,?)",
                               (spec.project_id, spec.asset_id, revision, job_id, payload_hash, payload))
            connection.execute("UPDATE jobs SET state='succeeded',stage='review',revision=? WHERE id=?", (revision, job_id))
            self.studio._event(connection, job_id, "review", "Candidate published for review")

    def _fail(self, job_id: str, error: ArtelvynError) -> None:
        state = "cancelled" if isinstance(error, JobCancelled) else "failed"
        with self.studio.registry.connect() as connection:
            if isinstance(error, JobCancelled) and self._should_stop():
                requeued = connection.execute(
                    "UPDATE jobs SET state='queued', stage='queued', error=NULL, attempts=attempts-1 "
                    "WHERE id=? AND state='running' AND cancel_requested=0", (job_id,),
                )
                if requeued.rowcount:
                    self.studio._event(connection, job_id, "queued", "Worker stopped. The job will resume when the service restarts.")
                    return
            connection.execute("UPDATE jobs SET state=?,stage=?,error=? WHERE id=?",
                               (state, state, encode(error.as_dict()), job_id))
            self.studio._event(connection, job_id, state, str(error))
