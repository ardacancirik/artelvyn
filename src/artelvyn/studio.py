from __future__ import annotations

import json
import re
import secrets
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4, uuid5

from pydantic import ValidationError

from .animation import layout, select_frame, select_sheet, select_sprite, validate_attachment_track, validate_sheet_layout
from .authored_rig import MAX_RIG_BYTES, inspect_authored_rig
from .biome import select_prop
from .comparison import compare_pixels
from .composite import resolve_equipment_track
from .jointmap import suggest_joint_map
from .config import find_artcraft, find_blender, load_settings
from .domain import (
    AnimatedCompositeLayout, AnimatedCompositeSpec, AnimationInputs, AnimationSheet, AnimationSpec, ApplyExportRequest, Art,
    AssetKind, AssetManifest, AssetRevision, AssetSpec, AtlasAnimationSpec, AttachmentTrack, JointMapSuggestion, StructureTransitionSpec, TransitionInputs, MeshRefineSpec, MeshRefineInputs, ConceptInputs, AuthoredRetargetSpec, AuthoredRigAnimationSpec,
    BatchReceipt,
    BatchSubmission, BatchValidation, BatchValidationItem,
    BiomeInputs, BiomeSpec, ComparedSprite, CompositeLayer, CompositeLayout, CompositeSpec, DatasetAsset, DatasetInput, DatasetReference,
    ArtCraftSpec, SoundSpec, DatasetSpec, EffectSpec, PaintedSpriteSpec,
    ExportPlan, ExportPlanReceipt, ExportReceipt, ExportRequest, JobEvent, JobStatus, JobSubmission, LibraryItem, ManifestReceipt,
    ImageMeshSpec, MaterialSpec, PackSpec, ProjectConfig,
    PoseInputs, PropSpec, RegisteredReference, RegisteredRig, ResolvedSpec, RetargetInputs, RetargetSpec,
    ReviewFilter, ReviewReceipt, ReviewRequest, RigAnimationInputs, RigAnimationSpec, RigSpec, SpriteComparison, SpriteComparisonRequest,
    SpriteSpec, StyleProfile,
    TerrainSpec, TowerSpec, TowerStateLayout, TowerStateSpec,
)
from .errors import ArtelvynError
from .openraster import read_openraster
from PIL import Image

from .pixels import foreground, png_bytes, read_png
from .pose import flatten_guide
from .storage import BlobStore, Registry, atomic_write, digest, encode, exclusive_lock, now, safe_path, sha256_file
from .workflows import WORKFLOWS, compile_prompt, resolve_art, workflow_for


# Unreal imports from source folders. Writing into Content would trigger auto-import of raw files.
UNREAL_RESERVED = frozenset({"Content", "Config", "Binaries", "Intermediate", "Saved", "DerivedDataCache", "Plugins", "Source"})


class Studio:
    def __init__(self, home: Path):
        self.home = home.resolve()
        self.registry = Registry(self.home)
        self.blobs = BlobStore(self.home / "projects")
        self.settings = load_settings(self.home)

    def register_project(self, root: Path, config: ProjectConfig) -> ProjectConfig:
        root = self._game_folder(root)
        with self.registry.connect() as connection:
            self._register_project(connection, root, config)
        return config

    @staticmethod
    def _game_folder(root: Path) -> Path:
        try:
            root = root.resolve(strict=True)
        except FileNotFoundError as exc:
            raise ArtelvynError("INVALID_PATH", "The game repository folder must already exist") from exc
        if not root.is_dir():
            raise ArtelvynError("INVALID_PATH", "The game repository must be a directory")
        return root

    @staticmethod
    def _register_project(connection: sqlite3.Connection, root: Path, config: ProjectConfig) -> None:
        for destination in config.destinations.values():
            safe_path(root, destination)
        connection.execute("BEGIN IMMEDIATE")
        previous = connection.execute("SELECT root FROM projects WHERE id = ?", (config.project_id,)).fetchone()
        if previous is not None and Path(previous["root"]) != root:
            raise ArtelvynError("CONFLICT", "This project ID is already bound to a different game directory")
        connection.execute("INSERT INTO projects VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET config=excluded.config",
                           (config.project_id, str(root), encode(config)))

    def initialize_project(self, root: Path, project_id: str | None = None, destination: str | None = None
                           ) -> tuple[Path, ProjectConfig]:
        root = self._game_folder(root)
        with exclusive_lock(self.home / "project-init.lock"):
            path = safe_path(root, "artelvyn.json")
            if path.exists():
                if not path.is_file():
                    raise ArtelvynError("CONFLICT", "A directory occupies the project configuration path")
                config = ProjectConfig.model_validate_json(path.read_bytes())
                if (project_id is not None and config.project_id != project_id) or (
                    destination is not None and config.destinations.get("generated") != destination
                ):
                    raise ArtelvynError("CONFLICT", "The existing artelvyn.json has a different project ID or destination")
                return path, self.register_project(root, config)

            folder_id = re.sub(r"[^a-z0-9]+", "-", root.name.lower()).strip("-")[:80].rstrip("-")
            config = ProjectConfig(project_id=project_id if project_id is not None else folder_id or "game-project",
                                   destinations={"generated": "generated/artelvyn" if destination is None else destination})
            with self.registry.connect() as connection:
                self._register_project(connection, root, config)
                try:
                    with path.open("x", encoding="utf-8") as stream:
                        stream.write(config.model_dump_json(indent=2) + "\n")
                except FileExistsError as exc:
                    raise ArtelvynError("CONFLICT", "The project configuration was created concurrently. Open the folder again.") from exc
            return path, config

    def projects(self, project_id: str | None) -> tuple[ProjectConfig, ...]:
        with self.registry.connect() as connection:
            rows = connection.execute("SELECT config FROM projects WHERE id=? ORDER BY id", (project_id,)) if project_id else (
                connection.execute("SELECT config FROM projects ORDER BY id")
            )
            return tuple(ProjectConfig.model_validate_json(row[0]) for row in rows)

    def project(self, project_id: str, connection: sqlite3.Connection | None = None) -> tuple[Path, ProjectConfig]:
        if connection is None:
            with self.registry.connect() as connection:
                return self.project(project_id, connection)
        record = connection.execute("SELECT root, config FROM projects WHERE id = ?", (project_id,)).fetchone()
        if record is None:
            raise ArtelvynError("NOT_FOUND", "Unknown project")
        return Path(record["root"]), ProjectConfig.model_validate_json(record["config"])

    def add_style(self, profile: StyleProfile) -> StyleProfile:
        payload = encode(profile)
        with self.registry.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self.project(profile.project_id, connection)
            key = (profile.project_id, profile.style_id, profile.version)
            previous = connection.execute("SELECT spec FROM styles WHERE project_id=? AND id=? AND version=?", key).fetchone()
            if previous is not None and previous[0] != payload:
                raise ArtelvynError("CONFLICT", "Style versions are immutable. Choose a new version.")
            connection.execute("INSERT OR IGNORE INTO styles VALUES (?, ?, ?, ?)", (*key, payload))
        return profile

    def style(self, project_id: str, style_id: str, version: str | None = None) -> StyleProfile:
        with self.registry.connect() as connection:
            return self._style(connection, project_id, style_id, version)

    def styles(self, project_id: str) -> tuple[StyleProfile, ...]:
        with self.registry.connect() as connection:
            self.project(project_id, connection)
            rows = connection.execute("SELECT DISTINCT id FROM styles WHERE project_id=? ORDER BY id", (project_id,))
            return tuple(self._style(connection, project_id, row[0], None) for row in rows)

    @staticmethod
    def _style(connection: sqlite3.Connection, project_id: str, style_id: str, version: str | None) -> StyleProfile:
        rows = connection.execute("SELECT version, spec FROM styles WHERE project_id=? AND id=?",
                                  (project_id, style_id)).fetchall()
        if version:
            rows = [row for row in rows if row["version"] == version]
        if not rows:
            raise ArtelvynError("NOT_FOUND", "The requested style version is not registered in this project")
        selected = max(rows, key=lambda row: tuple(map(int, row["version"].split("."))))
        return StyleProfile.model_validate_json(selected["spec"])

    def register_reference(self, project_id: str, reference_id: str, source: Path, rights: str, *,
                           commercial_use_reviewed: bool = False) -> RegisteredReference:
        if source.stat().st_size > 32 * 1024 * 1024:
            raise ArtelvynError("INVALID_IMAGE", "The reference exceeds 32 MiB")
        media_type = "image/openraster" if source.suffix.lower() == ".ora" else "image/png"
        return self.register_reference_bytes(project_id, reference_id, source.read_bytes(), rights, media_type,
                                             commercial_use_reviewed=commercial_use_reviewed)

    def register_reference_bytes(self, project_id: str, reference_id: str, content: bytes, rights: str,
                                 media_type: str = "image/png", *, commercial_use_reviewed: bool = False
                                 ) -> RegisteredReference:
        self.project(project_id)
        image = read_openraster(content) if media_type == "image/openraster" else read_png(content)
        data = png_bytes(image)
        if len(data) > 32 * 1024 * 1024:
            raise ArtelvynError("INVALID_IMAGE", "The normalized reference exceeds 32 MiB")
        reference = RegisteredReference(reference_id=reference_id, sha256=digest(data), rights=rights, bytes=len(data),
                                        commercial_use_reviewed=commercial_use_reviewed)
        with self.registry.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            previous = connection.execute("SELECT descriptor FROM reference_assets WHERE project_id=? AND id=?",
                                          (project_id, reference_id)).fetchone()
            if previous is not None and previous[0] != encode(reference):
                raise ArtelvynError("CONFLICT", "Reference IDs are immutable. Choose a new reference ID.")
            self.blobs.put(project_id, data)
            connection.execute("INSERT OR IGNORE INTO reference_assets VALUES (?, ?, ?)",
                               (project_id, reference_id, encode(reference)))
        return reference

    def references(self, project_id: str) -> tuple[RegisteredReference, ...]:
        with self.registry.connect() as connection:
            self.project(project_id, connection)
            rows = connection.execute("SELECT descriptor FROM reference_assets WHERE project_id=? ORDER BY id", (project_id,))
            return tuple(RegisteredReference.model_validate_json(row[0]) for row in rows)

    def reference_png(self, project_id: str, reference_id: str) -> bytes:
        with self.registry.connect() as connection:
            reference = self._reference(connection, project_id, reference_id)
        return self.blobs.read(project_id, reference.sha256)

    def register_rig(self, project_id: str, rig_id: str, source: Path, rights: str, *, commercial_use_reviewed: bool
                     ) -> RegisteredRig:
        self.project(project_id)
        with source.open("rb") as stream:
            data = stream.read(MAX_RIG_BYTES + 1)
        joints, animations = inspect_authored_rig(data)
        rig = RegisteredRig(rig_id=rig_id, sha256=digest(data), bytes=len(data), rights=rights,
                            commercial_use_reviewed=commercial_use_reviewed, joints=joints, animations=animations)
        with self.registry.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            prior = connection.execute("SELECT descriptor FROM rig_sources WHERE project_id=? AND id=?",
                                       (project_id, rig_id)).fetchone()
            if prior is not None and RegisteredRig.model_validate_json(prior[0]) != rig:
                raise ArtelvynError("CONFLICT", "Rig registrations are immutable. Choose a new rig ID.")
            self.blobs.put(project_id, data)
            connection.execute("INSERT OR IGNORE INTO rig_sources VALUES (?, ?, ?)", (project_id, rig_id, encode(rig)))
        return rig

    def rigs(self, project_id: str) -> tuple[RegisteredRig, ...]:
        with self.registry.connect() as connection:
            self.project(project_id, connection)
            rows = connection.execute("SELECT descriptor FROM rig_sources WHERE project_id=? ORDER BY id", (project_id,))
            return tuple(RegisteredRig.model_validate_json(row[0]) for row in rows)

    def suggest_joint_map(self, project_id: str, source_rig_id: str, target_rig_id: str) -> JointMapSuggestion:
        with self.registry.connect() as connection:
            self.project(project_id, connection)
            source, target = (self.rig(project_id, item, connection) for item in (source_rig_id, target_rig_id))
        return suggest_joint_map(source.joints, target.joints)

    def rig(self, project_id: str, rig_id: str, connection: sqlite3.Connection | None = None) -> RegisteredRig:
        if connection is None:
            with self.registry.connect() as connection:
                return self.rig(project_id, rig_id, connection)
        row = connection.execute("SELECT descriptor FROM rig_sources WHERE project_id=? AND id=?", (project_id, rig_id)).fetchone()
        if row is None:
            raise ArtelvynError("NOT_FOUND", "Register the authored rig in this project first")
        return RegisteredRig.model_validate_json(row[0])

    def resolve(self, spec: AssetSpec) -> ResolvedSpec:
        with self.registry.connect() as connection:
            return self._resolve(connection, spec, assign_seed=False)

    def image_mesh_provider_hash(self, spec: ImageMeshSpec) -> str | None:
        config = self.settings.triposr
        if spec.output.editable == "blender":
            blender = find_blender(self.settings.blender)
            return digest(encode({
                "triposr": config.model_dump(mode="json") if config is not None else None,
                "blender": str(blender) if blender is not None else None,
            }))
        return digest(encode(config)) if config is not None else None

    def _resolve(self, connection: sqlite3.Connection, spec: AssetSpec, *, assign_seed: bool) -> ResolvedSpec:
        root, project = self.project(spec.project_id, connection)
        self._destination(root, project, spec.output.destination, spec.output.target)
        profile = self._style(connection, spec.project_id, spec.style_id, spec.style_version)
        style_version = profile.version
        workflow = workflow_for(spec)
        if spec.output.editable == "openraster" and not isinstance(spec, (SpriteSpec, CompositeSpec)):
            raise ArtelvynError("UNSUPPORTED_CAPABILITY", "OpenRaster editing is available for still sprite jobs")
        if spec.output.editable == "blender":
            if not isinstance(spec, ImageMeshSpec):
                raise ArtelvynError("UNSUPPORTED_CAPABILITY", "This editable Blender option is available for image-to-3D jobs")
            if find_blender(self.settings.blender) is None:
                raise ArtelvynError("PROVIDER_NOT_READY", "Install Blender or set its executable in settings.json for the editable scene")
        art = resolve_art(profile, spec)
        if isinstance(spec, TerrainSpec) and not set(spec.base.swatches + spec.overlay.swatches) <= set(art.palette or ()):
            raise ArtelvynError("INVALID_SPEC", "Terrain swatches must be colors from the resolved style palette")
        if isinstance(spec, (MaterialSpec, EffectSpec)) and spec.swatches and not set(spec.swatches) <= set(art.palette or ()):
            raise ArtelvynError("INVALID_SPEC", "Swatches must be colors from the resolved style palette")
        if isinstance(spec, PaintedSpriteSpec) and not set(spec.geometry.legend.values()) <= set(art.palette or ()):
            raise ArtelvynError("INVALID_SPEC", "Every legend color must be in the resolved style palette")
        if isinstance(spec, SoundSpec) and find_artcraft(self.settings.artcraft, "soundcraft") is None:
            raise ArtelvynError("PROVIDER_NOT_READY", "Install the ArtCraft SoundCraft app or set the artcraft folder in settings.json")
        if isinstance(spec, ArtCraftSpec):
            if find_artcraft(self.settings.artcraft, spec.geometry.app) is None:
                raise ArtelvynError("PROVIDER_NOT_READY",
                                    f"Install the ArtCraft {spec.geometry.app} app or set the artcraft folder in settings.json")
            if spec.geometry.pixel_px is not None and not art.palette:
                raise ArtelvynError("INVALID_SPEC", "Pixel-art output needs a style with a palette")
        dependencies = spec.depends_on
        if isinstance(spec, AnimationSpec):
            dependencies += (spec.character, *(frame.source for frame in spec.frames))
        if isinstance(spec, (CompositeSpec, AnimatedCompositeSpec)):
            dependencies += (spec.base, *(layer.source for layer in spec.layers))
        if isinstance(spec, BiomeSpec):
            dependencies += (spec.terrain, *(prop.source for prop in spec.props))
        if isinstance(spec, TowerSpec) and spec.materials:
            dependencies += tuple(spec.materials.values())
        if isinstance(spec, TowerStateSpec):
            dependencies += (spec.base,)
        if isinstance(spec, StructureTransitionSpec):
            dependencies += (spec.start, spec.end)
        if isinstance(spec, ImageMeshSpec) and spec.concept is not None:
            dependencies += (spec.concept,)
        if isinstance(spec, MeshRefineSpec):
            dependencies += (spec.source,) + ((spec.low,) if spec.low is not None else ())
        if isinstance(spec, DatasetSpec):
            dependencies += tuple(item.source.asset for item in spec.items if isinstance(item.source, DatasetAsset))
        if isinstance(spec, PackSpec):
            dependencies += spec.assets
        if isinstance(spec, RetargetSpec):
            dependencies += (spec.source, spec.target)
        if isinstance(spec, RigAnimationSpec):
            dependencies += (spec.source,)
        if isinstance(spec, SpriteSpec) and spec.pose is not None:
            dependencies += (spec.pose.character,)
        dependency_manifests = {}
        for dependency in dict.fromkeys(dependencies):
            row = connection.execute("SELECT manifest_sha FROM revisions WHERE project_id=? AND asset_id=? AND revision=?",
                                     (spec.project_id, dependency.asset_id, dependency.revision)).fetchone()
            if row is None:
                raise ArtelvynError("NOT_FOUND", f"Dependency {dependency.asset_id} r{dependency.revision} is missing")
            dependency_manifests[dependency] = row["manifest_sha"]
        animation_inputs = None
        if isinstance(spec, AnimationSpec):
            animation_inputs = AnimationInputs(character_manifest=dependency_manifests[spec.character],
                                               frame_manifests=tuple(dependency_manifests[frame.source] for frame in spec.frames))
            self.animation_sheet(spec, animation_inputs, connection)
        composite_inputs = None
        if isinstance(spec, CompositeSpec):
            art, style_version, composite_inputs = self._resolve_composite(connection, spec, dependency_manifests)
        animated_composite_inputs = None
        if isinstance(spec, AnimatedCompositeSpec):
            art, style_version, animated_composite_inputs = self._resolve_animated_composite(connection, spec, dependency_manifests)
        biome_inputs = None
        if isinstance(spec, BiomeSpec):
            biome_inputs = BiomeInputs(terrain_manifest=dependency_manifests[spec.terrain],
                                       prop_manifests=tuple(dependency_manifests[prop.source] for prop in spec.props))
            self.biome_sources(spec, biome_inputs, connection)
        material_manifests = None
        if isinstance(spec, TowerSpec) and spec.materials:
            material_manifests = {slot: dependency_manifests[revision] for slot, revision in spec.materials.items()}
            self.tower_materials(spec.project_id, material_manifests, connection)
        tower_state_inputs = None
        seed = spec.generation.seed
        if isinstance(spec, TowerStateSpec):
            base_digest = dependency_manifests[spec.base]
            base = self._approved_manifest(connection, spec.project_id, base_digest)
            tower_state_inputs = self._resolve_tower_state(spec, base_digest, base)
            art, style_version, seed = base.resolved_spec.art, base.resolved_spec.style_version, base.resolved_spec.seed
            material_manifests = base.resolved_spec.material_manifests
        mesh_refine_inputs = None
        if isinstance(spec, MeshRefineSpec):
            mesh_refine_inputs = self._resolve_mesh_refine(connection, spec, dependency_manifests)
            if find_blender(self.settings.blender) is None:
                raise ArtelvynError("PROVIDER_NOT_READY", "Install Blender or set its executable in settings.json")
        transition_inputs = None
        if isinstance(spec, StructureTransitionSpec):
            art, style_version, transition_inputs = self._resolve_transition(connection, spec, dependency_manifests)
        dataset_inputs = None
        if isinstance(spec, DatasetSpec):
            dataset_inputs = self._resolve_dataset(connection, spec, dependency_manifests)
        pack_manifests = None
        if isinstance(spec, PackSpec):
            pack_manifests = tuple(dependency_manifests[item] for item in spec.assets)
            self.pack_members(spec, pack_manifests, connection)
        retarget_inputs = None
        if isinstance(spec, RetargetSpec):
            retarget_inputs = RetargetInputs(source_manifest=dependency_manifests[spec.source],
                                             target_manifest=dependency_manifests[spec.target])
            _, target = self.retarget_sources(spec, retarget_inputs, connection)
            if target.resolved_spec.spec.style_id != spec.style_id or (
                spec.style_version is not None and spec.style_version != target.resolved_spec.style_version
            ):
                raise ArtelvynError("INVALID_STYLE", "Use the target rig's style when retargeting its motions")
            art = target.resolved_spec.art
            style_version = target.resolved_spec.style_version
        rig_animation_inputs = None
        if isinstance(spec, RigAnimationSpec):
            rig_digest = dependency_manifests[spec.source]
            rig = self._approved_manifest(connection, spec.project_id, rig_digest)
            rig_animation_inputs = self._resolve_rig_animation(connection, spec, rig_digest, rig)
            art = rig.resolved_spec.art
            style_version = rig.resolved_spec.style_version
        authored_rig = None
        authored_target = None
        if isinstance(spec, (AuthoredRigAnimationSpec, AuthoredRetargetSpec)):
            rig_id = spec.source_rig_id if isinstance(spec, AuthoredRetargetSpec) else spec.rig_id
            authored_rig = self.rig(spec.project_id, rig_id, connection)
            if spec.animation >= len(authored_rig.animations) or authored_rig.animations[spec.animation].duration_ms < spec.frame_count:
                raise ArtelvynError("INVALID_RIG", "Choose a registered animation with at least 1 ms per output frame")
            if isinstance(spec, AuthoredRetargetSpec):
                authored_target = self.rig(spec.project_id, spec.target_rig_id, connection)
                if not spec.joint_map.keys() <= set(authored_rig.joints) or not set(spec.joint_map.values()) <= set(authored_target.joints):
                    raise ArtelvynError("INVALID_RIG", "Map joints that exist in their source and target registrations")
                duration = authored_rig.animations[spec.animation].duration_ms
                samples = (duration * spec.sample_fps + 999) // 1000 + 1
                if samples * len(authored_target.joints) > 250_000:
                    raise ArtelvynError("RESOURCE_EXHAUSTED", "Lower the sample rate or shorten the source clip to fit the rig bake budget")
            if any(attachment.joint not in (authored_target or authored_rig).joints for attachment in spec.attachments.values()):
                raise ArtelvynError("INVALID_ATTACHMENT", "Choose attachment joints from the registered rig being rendered")
        reference = self._reference(connection, spec.project_id, spec.reference_id) if isinstance(
            spec, AtlasAnimationSpec) or isinstance(spec, ImageMeshSpec) and spec.reference_id is not None else None
        concept_inputs = None
        if isinstance(spec, ImageMeshSpec) and spec.concept is not None:
            concept_inputs = self._resolve_concept(connection, spec, dependency_manifests[spec.concept])
        if isinstance(spec, ImageMeshSpec):
            image_sha = reference.sha256 if reference is not None else concept_inputs.cutout
            with read_png(self.blobs.read(spec.project_id, image_sha)) as image:
                minimum, maximum = image.getchannel("A").getextrema()
            if minimum != 0 or maximum < 128:
                raise ArtelvynError("INVALID_IMAGE", "Image-to-3D requires a cutout with a visible subject and transparent background")
        if spec.generation.init_image:
            if not isinstance(spec, SpriteSpec):
                raise ArtelvynError("UNSUPPORTED_CAPABILITY", "This workflow has no image-conditioning input")
            reference = self._reference(connection, spec.project_id, spec.generation.init_image)
        uses_comfy = isinstance(spec, SpriteSpec) and workflow.workflow_id != "pixel-restore"
        pose_inputs = None
        if isinstance(spec, SpriteSpec):
            if uses_comfy and any(side < 256 or side > 1024 or side % 8 for side in spec.geometry.generate_px):
                raise ArtelvynError("INVALID_SPEC", "The laptop sprite recipes support 256–1024 generation pixels in multiples of 8")
            if uses_comfy and spec.geometry.source_crop is not None:
                x, y, width, height = spec.geometry.source_crop
                if x + width > spec.geometry.generate_px[0] or y + height > spec.geometry.generate_px[1]:
                    raise ArtelvynError("INVALID_CROP", "The source crop must lie inside the generated canvas")
            if max(spec.geometry.native_px) > 256:
                raise ArtelvynError("INVALID_SPEC", "The v1 sprite recipe supports native sizes up to 256 pixels")
            if workflow.workflow_id == "pixel-restore" and reference is None:
                raise ArtelvynError("INVALID_SPEC", "Pixel restoration requires a project reference PNG")
            if spec.pose is not None:
                pose_inputs = self._resolve_pose(connection, spec, dependency_manifests[spec.pose.character])
        provider_hash = None
        if uses_comfy and self.settings.comfy is not None:
            provider_hash = digest(encode(self.settings.comfy))
        if isinstance(spec, ImageMeshSpec):
            provider_hash = self.image_mesh_provider_hash(spec)
        if isinstance(spec, (ArtCraftSpec, SoundSpec)) and self.settings.artcraft is not None:
            provider_hash = digest(encode(str(self.settings.artcraft)))
        if isinstance(spec, (TowerSpec, TowerStateSpec, RigSpec, PropSpec, RetargetSpec, RigAnimationSpec,
                             AuthoredRigAnimationSpec, AuthoredRetargetSpec, MeshRefineSpec)) and self.settings.blender is not None:
            provider_hash = digest(encode(str(self.settings.blender)))
        condition_image = pose_inputs.character_artifact if pose_inputs else reference.sha256 if reference else None
        if seed is None:
            seed = secrets.randbits(32) if assign_seed else 0
        return ResolvedSpec(
            spec=spec, workflow_id=workflow.workflow_id, workflow_version=workflow.version,
            style_version=style_version, art=art,
            seed=seed,
            prompt=compile_prompt(spec, art, condition_image) if uses_comfy else None,
            reference=reference,
            provider_settings_sha256=provider_hash,
            dependency_manifests=tuple(dependency_manifests.values()),
            animation_inputs=animation_inputs,
            pose_inputs=pose_inputs,
            biome_inputs=biome_inputs,
            material_manifests=material_manifests,
            dataset_inputs=dataset_inputs,
            retarget_inputs=retarget_inputs,
            pack_manifests=pack_manifests,
            rig_animation_inputs=rig_animation_inputs,
            authored_rig=authored_rig,
            authored_retarget_target=authored_target,
            composite_inputs=composite_inputs,
            animated_composite_inputs=animated_composite_inputs,
            tower_state_inputs=tower_state_inputs,
            transition_inputs=transition_inputs,
            mesh_refine_inputs=mesh_refine_inputs,
            concept_inputs=concept_inputs,
        )

    def _resolve_concept(self, connection: sqlite3.Connection, spec: ImageMeshSpec, value: str) -> ConceptInputs:
        manifest = self._approved_manifest(connection, spec.project_id, value)
        concept = manifest.resolved_spec.spec
        if not isinstance(concept, SpriteSpec):
            raise ArtelvynError("INVALID_SPEC", "A concept must be an approved pixel-sprite revision")
        by_role = {item.role: item for item in manifest.artifacts if item.media_type == "image/png"}
        artifact = by_role.get("raw") or by_role.get("sprite")
        if artifact is None:
            raise ArtelvynError("INVALID_SPEC", "The concept revision has no generated image")
        with read_png(self.blobs.read(spec.project_id, artifact.sha256)) as image:
            # The full-resolution generation keeps more surface detail than the pixel sprite.
            cutout = Image.fromarray(foreground(image, concept.generation.background), "RGBA")
        content = png_bytes(cutout)
        return ConceptInputs(manifest=value, artifact=artifact.sha256, cutout=self.blobs.put(spec.project_id, content))

    def _resolve_mesh_refine(self, connection: sqlite3.Connection, spec: MeshRefineSpec, dependencies: dict) -> MeshRefineInputs:
        def mesh(revision: AssetRevision, path: str | None) -> tuple[str, str]:
            value = dependencies[revision]
            manifest = self._approved_manifest(connection, spec.project_id, value)
            candidates = [item for item in manifest.artifacts if item.media_type == "model/gltf-binary"
                          and not item.path.startswith("source/") and (path is None or item.path == path)]
            if len(candidates) != 1:
                raise ArtelvynError("INVALID_SPEC", f"Select one GLB from {revision.asset_id} with the artifact field")
            if candidates[0].bytes > 64 * 1024**2:
                raise ArtelvynError("RESOURCE_EXHAUSTED", "Refine GLB files up to 64 MiB")
            return value, candidates[0].sha256

        source_manifest, source_artifact = mesh(spec.source, spec.artifact)
        low_manifest = low_artifact = None
        if spec.low is not None:
            low_manifest, low_artifact = mesh(spec.low, None)
        return MeshRefineInputs(source_manifest=source_manifest, source_artifact=source_artifact,
                                low_manifest=low_manifest, low_artifact=low_artifact)

    def _resolve_transition(self, connection: sqlite3.Connection, spec: StructureTransitionSpec, dependencies: dict
                            ) -> tuple[Art, str, TransitionInputs]:
        selected = []
        for revision in (spec.start, spec.end):
            value = dependencies[revision]
            manifest = self._approved_manifest(connection, spec.project_id, value)
            selected.append((value, manifest, select_sprite(manifest, spec.direction)))
        (start_digest, start, start_artifact), (end_digest, _, end_artifact) = selected
        plan = start.resolved_spec
        if spec.style_id != plan.spec.style_id or (spec.style_version is not None and spec.style_version != plan.style_version):
            raise ArtelvynError("INVALID_STYLE", "Use the starting state's style for its transition")
        if start_artifact.sprite != end_artifact.sprite:
            raise ArtelvynError("INCOMPATIBLE_FRAMES", "Both states need the same canvas, pivot, pixels per unit and facing")
        assert start_artifact.sprite is not None
        return plan.art, plan.style_version, TransitionInputs(
            start_manifest=start_digest, start_artifact=start_artifact.sha256, end_manifest=end_digest,
            end_artifact=end_artifact.sha256, cel=start_artifact.sprite)

    @staticmethod
    def _resolve_tower_state(spec: TowerStateSpec, base_digest: str, base: AssetManifest) -> TowerStateLayout:
        plan = base.resolved_spec
        if not isinstance(plan.spec, TowerSpec):
            raise ArtelvynError("INVALID_SPEC", "A tower state needs an approved watchtower as its base")
        if spec.style_id != plan.spec.style_id or (spec.style_version is not None and spec.style_version != plan.style_version):
            raise ArtelvynError("INVALID_STYLE", "Use the approved watchtower's style for its state")
        if spec.generation.seed is not None and spec.generation.seed != plan.seed:
            raise ArtelvynError("INVALID_SPEC", "Use the approved watchtower's seed for its state")
        geometry = plan.spec.geometry
        views = tuple(item.sprite for item in base.artifacts if item.role == "directional-sprite" and item.sprite is not None)
        if len(views) != len(geometry.directions) or {view.direction for view in views} != set(geometry.directions):
            raise ArtelvynError("INVALID_SPEC", "The approved watchtower needs one validated sprite for each configured direction")
        return TowerStateLayout(base_manifest=base_digest, state=spec.state, geometry=geometry, views=views)

    def _resolve_composite(self, connection: sqlite3.Connection, spec: CompositeSpec, dependencies: dict
                           ) -> tuple[Art, str, CompositeLayout]:
        base_digest = dependencies[spec.base]
        base = self._approved_manifest(connection, spec.project_id, base_digest)
        plan = base.resolved_spec
        if spec.style_id != plan.spec.style_id or (spec.style_version is not None and spec.style_version != plan.style_version):
            raise ArtelvynError("INVALID_STYLE", "Use the base sprite's style for the composite")
        base_artifact = select_sprite(base, spec.direction)
        cel = base_artifact.sprite
        assert cel is not None
        behind, foreground = [], []
        for layer in spec.layers:
            value = dependencies[layer.source]
            source = self._approved_manifest(connection, spec.project_id, value)
            artifact = select_sprite(source, spec.direction, layer.artifact)
            assert artifact.sprite is not None
            if artifact.sprite.pixels_per_unit != cel.pixels_per_unit:
                raise ArtelvynError("INCOMPATIBLE_FRAMES", "Equipment and the base sprite need matching pixels per unit")
            x = round(cel.pivot_x - artifact.sprite.pivot_x) + layer.offset_px[0]
            y = round(cel.pivot_y - artifact.sprite.pivot_y) + layer.offset_px[1]
            placement = CompositeLayer(name=layer.name, source_manifest=value, source_artifact=artifact.sha256, position_px=(x, y))
            (behind if layer.depth == "behind" else foreground).append(placement)
        base_layer = CompositeLayer(name="base", source_manifest=base_digest, source_artifact=base_artifact.sha256, position_px=(0, 0))
        return plan.art, plan.style_version, CompositeLayout(cel=cel, layers=(*behind, base_layer, *foreground))

    def _resolve_animated_composite(self, connection: sqlite3.Connection, spec: AnimatedCompositeSpec,
                                    dependencies: dict[AssetRevision, str]) -> tuple[Art, str, AnimatedCompositeLayout]:
        base_digest = dependencies[spec.base]
        base = self._approved_manifest(connection, spec.project_id, base_digest)
        plan = base.resolved_spec
        if spec.style_id != plan.spec.style_id or (spec.style_version is not None and spec.style_version != plan.style_version):
            raise ArtelvynError("INVALID_STYLE", "Use the base clip's style for its equipment composite")
        artifact = select_sheet(base)
        sheet = artifact.atlas
        assert sheet is not None
        validate_sheet_layout(sheet)
        attachment_digest = next((item.sha256 for item in base.artifacts if item.role == "animation-attachments"), None)
        attachments = None
        if attachment_digest is not None:
            try:
                attachments = AttachmentTrack.model_validate_json(self.blobs.read(spec.project_id, attachment_digest))
            except ValidationError as exc:
                raise ArtelvynError("INVALID_ATTACHMENT", "The approved clip has malformed attachment samples") from exc
            validate_attachment_track(attachments, sheet)
        tracks = []
        for layer in spec.layers:
            value = dependencies[layer.source]
            source = self._approved_manifest(connection, spec.project_id, value)
            tracks.append(resolve_equipment_track(sheet, layer, value, source, attachments))
        return plan.art, plan.style_version, AnimatedCompositeLayout(base_manifest=base_digest, base_artifact=artifact.sha256,
                                                                      sheet=sheet, layers=tuple(tracks),
                                                                      attachment_artifact=attachment_digest)

    def _resolve_dataset(self, connection: sqlite3.Connection, spec: DatasetSpec, dependencies: dict
                         ) -> tuple[DatasetInput, ...]:
        inputs = []
        for item in spec.items:
            source = item.source
            reference = None
            manifest_digest = None
            if isinstance(source, DatasetReference):
                reference = self._reference(connection, spec.project_id, source.reference_id)
                image_sha256 = reference.sha256
                default_caption = source.reference_id.replace("-", " ")
            else:
                manifest_digest = dependencies[source.asset]
                manifest = self._approved_manifest(connection, spec.project_id, manifest_digest)
                artifacts = [artifact for artifact in manifest.artifacts if artifact.path == source.artifact and
                             artifact.media_type == "image/png" and artifact.role != "preview"]
                if len(artifacts) != 1:
                    raise ArtelvynError("INVALID_DATASET_IMAGE", "Choose an exact static PNG artifact from the approved source")
                image_sha256 = artifacts[0].sha256
                default_caption = manifest.resolved_spec.spec.name
            caption = ", ".join((" ".join((item.caption or default_caption).split()),
                                 *(tag.replace("-", " ") for tag in item.tags)))
            inputs.append(DatasetInput(image_sha256=image_sha256, caption=caption, reference=reference,
                                       manifest=manifest_digest))
        if len({item.image_sha256 for item in inputs}) != len(inputs):
            raise ArtelvynError("DUPLICATE_DATASET_IMAGE", "An image is listed more than once across the dataset splits")
        return tuple(inputs)

    def check_dataset_reviews(self, project_id: str, inputs: tuple[DatasetInput, ...],
                              connection: sqlite3.Connection | None = None) -> None:
        if connection is None:
            with self.registry.connect() as connection:
                self.check_dataset_reviews(project_id, inputs, connection)
            return
        for value in dict.fromkeys(item.manifest for item in inputs if item.manifest is not None):
            self._approved_manifest(connection, project_id, value)

    @staticmethod
    def _reference(connection: sqlite3.Connection, project_id: str, reference_id: str) -> RegisteredReference:
        record = connection.execute("SELECT descriptor FROM reference_assets WHERE project_id=? AND id=?",
                                    (project_id, reference_id)).fetchone()
        if record is None:
            raise ArtelvynError("NOT_FOUND", f"Register the reference {reference_id} in this project before submission")
        return RegisteredReference.model_validate_json(record[0])

    def _resolve_pose(self, connection: sqlite3.Connection, spec: SpriteSpec, character_digest: str) -> PoseInputs:
        assert spec.pose is not None
        master = self._approved_manifest(connection, spec.project_id, character_digest)
        source = master.resolved_spec.spec
        geometry = spec.geometry
        is_rig = isinstance(source, RigSpec)
        allowed_role = "directional-sprite" if is_rig else "sprite"
        artifacts = [artifact for artifact in master.artifacts
                     if artifact.role == allowed_role and artifact.media_type == "image/png" and artifact.sprite is not None
                     and (not is_rig or artifact.sprite.direction == geometry.facing)]
        if not isinstance(source, (SpriteSpec, RigSpec)) or len(artifacts) != 1:
            raise ArtelvynError("INVALID_CHARACTER", "Select one approved character sprite in the requested direction")
        artifact = artifacts[0]
        metadata = artifact.sprite
        assert metadata is not None
        width, height = geometry.native_px
        anchor = geometry.anchor or (width / 2, height - 1)
        if isinstance(source, SpriteSpec):
            master_anchor = source.geometry.anchor or (metadata.width / 2, metadata.height - 1)
            projection = source.geometry.projection
        else:
            master_anchor = (metadata.pivot_x, metadata.pivot_y)
            projection = "side"
        if ((width, height) != (metadata.width, metadata.height) or anchor != master_anchor or
                (geometry.pivot or anchor) != (metadata.pivot_x, metadata.pivot_y) or
                geometry.pixels_per_unit != metadata.pixels_per_unit or geometry.facing != metadata.direction or
                geometry.projection != projection):
            raise ArtelvynError("INCOMPATIBLE_POSE", "Match the master canvas, anchor, pivot, scale and view for this pose")
        guide = self._reference(connection, spec.project_id, spec.pose.reference_id)
        with read_png(self.blobs.read(spec.project_id, guide.sha256)) as image:
            if image.size != geometry.generate_px:
                raise ArtelvynError("INVALID_POSE_GUIDE", "The pose guide must match the generation canvas dimensions")
            if flatten_guide(image).getbbox() is None:
                raise ArtelvynError("INVALID_POSE_GUIDE", "The pose guide must contain visible joints")
        return PoseInputs(character_manifest=character_digest, character_artifact=artifact.sha256, guide=guide)

    def animation_sheet(self, spec: AnimationSpec, inputs: AnimationInputs,
                        connection: sqlite3.Connection | None = None) -> AnimationSheet:
        if connection is None:
            with self.registry.connect() as connection:
                return self.animation_sheet(spec, inputs, connection)
        approved = self._approved_animation_sources(connection, spec.project_id, inputs)
        sources = []
        for frame, digest in zip(spec.frames, inputs.frame_manifests, strict=True):
            manifest = approved[digest]
            pose_inputs = manifest.resolved_spec.pose_inputs
            if pose_inputs is not None and pose_inputs.character_manifest != inputs.character_manifest:
                raise ArtelvynError("INCOMPATIBLE_FRAMES", "A generated pose uses a different character master revision")
            sources.append(select_frame(manifest, frame, spec.direction))
        return layout(spec, inputs, sources)

    def _approved_animation_sources(self, connection: sqlite3.Connection, project_id: str, inputs: AnimationInputs
                                    ) -> dict[str, AssetManifest]:
        approved = {digest: self._approved_manifest(connection, project_id, digest)
                    for digest in dict.fromkeys((inputs.character_manifest, *inputs.frame_manifests))}
        if not isinstance(approved[inputs.character_manifest].resolved_spec.spec, (SpriteSpec, RigSpec)):
            raise ArtelvynError("INVALID_CHARACTER", "The character master must be an approved pixel sprite or character rig")
        return approved

    def biome_sources(self, spec: BiomeSpec, inputs: BiomeInputs, connection: sqlite3.Connection | None = None
                      ) -> dict[str, AssetManifest]:
        if connection is None:
            with self.registry.connect() as connection:
                return self.biome_sources(spec, inputs, connection)
        approved = {value: self._approved_manifest(connection, spec.project_id, value)
                    for value in dict.fromkeys((inputs.terrain_manifest, *inputs.prop_manifests))}
        terrain = approved[inputs.terrain_manifest].resolved_spec.spec
        if not isinstance(terrain, TerrainSpec) or terrain.base.blocking == terrain.overlay.blocking:
            raise ArtelvynError("INVALID_TERRAIN", "Choose an approved tileset with one walkable and one blocking surface")
        for prop, value in zip(spec.props, inputs.prop_manifests, strict=True):
            select_prop(approved[value], prop)
        return approved

    def tower_materials(self, project_id: str, manifests: dict[str, str], connection: sqlite3.Connection | None = None
                        ) -> dict[str, AssetManifest]:
        if connection is None:
            with self.registry.connect() as connection:
                return self.tower_materials(project_id, manifests, connection)
        materials = {slot: self._approved_manifest(connection, project_id, value) for slot, value in manifests.items()}
        for slot, manifest in materials.items():
            roles = [artifact.role for artifact in manifest.artifacts if artifact.media_type == "image/png"]
            if not isinstance(manifest.resolved_spec.spec, MaterialSpec) or any(roles.count(role) != 1 for role in ("albedo", "normal", "orm")):
                raise ArtelvynError("INVALID_MATERIAL", f"Use one approved PBR material with albedo, normal and ORM maps for {slot}")
        return materials

    def retarget_sources(self, spec: RetargetSpec, inputs: RetargetInputs, connection: sqlite3.Connection | None = None
                         ) -> tuple[AssetManifest, AssetManifest]:
        if connection is None:
            with self.registry.connect() as connection:
                return self.retarget_sources(spec, inputs, connection)
        source = self._approved_manifest(connection, spec.project_id, inputs.source_manifest)
        target = self._approved_manifest(connection, spec.project_id, inputs.target_manifest)
        for item in (source, target):
            rig = item.resolved_spec.spec
            if not isinstance(rig, RigSpec) or sum(artifact.role == "mesh" and artifact.path == "character.glb"
                                                   for artifact in item.artifacts) != 1:
                raise ArtelvynError("INVALID_RIG", "Retargeting requires two approved Artelvyn humanoid rigs")
        if not set(spec.clips) <= set(source.resolved_spec.spec.geometry.clips):
            raise ArtelvynError("INVALID_RIG", "The source rig does not contain the requested clips")
        return source, target

    def _resolve_rig_animation(self, connection: sqlite3.Connection, spec: RigAnimationSpec, rig_digest: str,
                               rig: AssetManifest) -> RigAnimationInputs:
        source = rig.resolved_spec
        original = source.spec
        if source.retarget_inputs is not None:
            original = self._manifest(connection, spec.project_id, source.retarget_inputs.target_manifest).resolved_spec.spec
        if not isinstance(source.spec, (RigSpec, RetargetSpec)) or not isinstance(original, RigSpec):
            raise ArtelvynError("INVALID_RIG", "Choose an approved Artelvyn humanoid rig or retargeted rig")
        if spec.style_id != source.spec.style_id or (spec.style_version is not None and spec.style_version != source.style_version):
            raise ArtelvynError("INVALID_STYLE", "Use the source rig's style to render its clip")
        views = [item.sprite for item in rig.artifacts if item.role == "directional-sprite" and item.sprite is not None
                 and item.sprite.direction == spec.direction]
        scenes = [item for item in rig.artifacts if item.role == "scene" and item.media_type == "application/x-blender"]
        metadata = [item for item in rig.artifacts if item.path == "rig.json" and item.role == "rig-metadata"]
        if len(views) != 1 or len(scenes) != 1 or len(metadata) != 1:
            raise ArtelvynError("INVALID_RIG", "Choose a direction and saved Blender scene included in the approved rig")
        data = json.loads(self.blobs.read(spec.project_id, metadata[0].sha256))
        duration = next((clip["duration_ms"] for clip in data["clips"] if clip["name"] == spec.clip), 0)
        if not spec.frame_count <= duration <= 60_000:
            raise ArtelvynError("INVALID_RIG", "Choose a clip available in the rig with at least 1 ms per output frame")
        return RigAnimationInputs(rig_manifest=rig_digest, scene=scenes[0].sha256, cel=views[0],
                                  height_m=original.geometry.height_m, duration_ms=duration)

    def pack_members(self, spec: PackSpec, digests: tuple[str, ...], connection: sqlite3.Connection | None = None
                     ) -> tuple[AssetManifest, ...]:
        if connection is None:
            with self.registry.connect() as connection:
                return self.pack_members(spec, digests, connection)
        members = tuple(self._approved_manifest(connection, spec.project_id, value) for value in digests)
        for member, expected in zip(members, spec.assets, strict=True):
            child = member.resolved_spec.spec
            if member.asset != expected or isinstance(child, PackSpec):
                raise ArtelvynError("INVALID_PACK", "Select individual source revisions for the pack")
            if child.output.target not in ("standard", spec.output.target):
                raise ArtelvynError("INVALID_PACK", "Each member must be portable or match the pack's engine target")
        artifacts = [artifact for member in members for artifact in member.artifacts if artifact.exported]
        if len(artifacts) > 1024 or sum(artifact.bytes for artifact in artifacts) > 128 * 1024**2:
            raise ArtelvynError("RESOURCE_EXHAUSTED", "A pack can contain at most 1,024 files and 128 MiB of assets")
        return members

    @staticmethod
    def _destination(root: Path, project: ProjectConfig, alias: str, target: str) -> tuple[Path, str]:
        relative = project.destinations.get(alias)
        if relative is None:
            raise ArtelvynError("INVALID_SPEC", "The export alias is not configured for this project")
        if target == "unity" and not relative.startswith("Assets/"):
            raise ArtelvynError("INVALID_SPEC", "Unity export must target a subfolder of Assets")
        if target == "godot" and not safe_path(root, "project.godot").is_file():
            raise ArtelvynError("INVALID_SPEC", "A Godot export needs project.godot at the registered project root")
        if target == "unreal":
            if not any(path.suffix == ".uproject" and path.is_file() for path in root.iterdir()):
                raise ArtelvynError("INVALID_SPEC", "An Unreal export needs a .uproject file at the registered project root")
            if relative.split("/")[0] in UNREAL_RESERVED:
                raise ArtelvynError("INVALID_SPEC", "Export Unreal source files outside Content and the engine's generated folders")
        try:
            if root.resolve(strict=True) != root:
                raise ArtelvynError("INVALID_PATH", "The registered project path changed")
        except FileNotFoundError as exc:
            raise ArtelvynError("INVALID_PATH", "The registered project directory no longer exists") from exc
        return safe_path(root, relative), relative

    def submit(self, submission: JobSubmission) -> JobStatus:
        with self.registry.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            return self._submit(connection, submission)

    def _submit(self, connection: sqlite3.Connection, submission: JobSubmission, *, reuse: bool = True) -> JobStatus:
        spec = submission.spec
        request_sha = digest(encode(submission))
        previous = connection.execute("SELECT * FROM jobs WHERE project_id=? AND request_id=?",
                                      (spec.project_id, str(submission.request_id))).fetchone()
        if previous is not None:
            if not reuse or previous["request_sha"] != request_sha:
                raise ArtelvynError("CONFLICT", "A different request already uses this request ID")
            return self._status(previous)
        plan = self._resolve(connection, spec, assign_seed=True)
        workflow = WORKFLOWS[plan.workflow_id]
        plan_sha = digest(encode({"plan": plan.model_dump(mode="json"), "workflow": workflow.model_dump(mode="json")}))
        job_id = str(uuid4())
        connection.execute(
            "INSERT INTO jobs(id,project_id,asset_id,request_id,request_sha,plan_sha,plan,workflow,state,stage,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (job_id, spec.project_id, spec.asset_id, str(submission.request_id), request_sha, plan_sha,
             encode(plan), encode(workflow), "queued", "queued", now()),
        )
        self._event(connection, job_id, "queued", "Resolved specification queued")
        return self._status(self._job(connection, job_id))

    def validate_batch(self, submission: BatchSubmission) -> BatchValidation:
        resolved = []
        with self.registry.connect() as connection:
            connection.execute("BEGIN")
            for item in submission.ordered_items():
                try:
                    plan = self._resolve(connection, item.spec, assign_seed=False)
                except ArtelvynError as exc:
                    raise ArtelvynError(exc.code, f"Could not resolve {item.spec.asset_id}. {exc}", retryable=exc.retryable) from exc
                resolved.append(BatchValidationItem(asset_id=item.spec.asset_id, workflow_id=plan.workflow_id,
                                                   workflow_version=plan.workflow_version, style_version=plan.style_version))
        return BatchValidation(project_id=submission.project_id, execution_order=tuple(resolved))

    def batch_status(self, project_id: str, request_id: UUID) -> BatchReceipt:
        with self.registry.connect() as connection:
            connection.execute("BEGIN")
            row = connection.execute("SELECT job_ids FROM batches WHERE project_id=? AND request_id=?",
                                     (project_id, str(request_id))).fetchone()
            if row is None:
                raise ArtelvynError("NOT_FOUND", "No queued batch has this request ID in this project")
            return self._batch_receipt(connection, project_id, request_id, row["job_ids"])

    def _batch_receipt(self, connection: sqlite3.Connection, project_id: str, request_id: UUID, job_ids: bytes) -> BatchReceipt:
        jobs = tuple(self._status(self._job(connection, job)) for job in json.loads(job_ids))
        return BatchReceipt(request_id=request_id, project_id=project_id, jobs=jobs)

    def submit_batch(self, submission: BatchSubmission) -> BatchReceipt:
        key = (submission.project_id, str(submission.request_id))
        request_sha = digest(encode(submission))
        with self.registry.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            previous = connection.execute("SELECT request_sha,job_ids FROM batches WHERE project_id=? AND request_id=?",
                                          key).fetchone()
            if previous:
                if previous["request_sha"] != request_sha:
                    raise ArtelvynError("CONFLICT", "This batch request ID already belongs to another batch")
                return self._batch_receipt(connection, submission.project_id, submission.request_id, previous["job_ids"])
            by_asset = {}
            for item in submission.ordered_items():
                child_id = uuid5(submission.request_id, item.spec.asset_id)
                child = self._submit(connection, JobSubmission(request_id=child_id, spec=item.spec), reuse=False)
                for parent in item.after:
                    connection.execute("INSERT INTO job_dependencies VALUES(?, ?)",
                                       (str(child.job_id), str(by_asset[parent].job_id)))
                by_asset[item.spec.asset_id] = child
            jobs = tuple(by_asset[item.spec.asset_id] for item in submission.items)
            connection.execute(
                "INSERT INTO batches VALUES(?,?,?,?)", (*key, request_sha, encode([str(item.job_id) for item in jobs])),
            )
            return BatchReceipt(request_id=submission.request_id, project_id=submission.project_id, jobs=jobs)

    @staticmethod
    def _event(connection: sqlite3.Connection, job_id: str, stage: str, message: str) -> None:
        connection.execute("INSERT INTO job_events(job_id,at,stage,message) VALUES(?,?,?,?)",
                           (job_id, now(), stage, message))

    @staticmethod
    def _job(connection: sqlite3.Connection, job_id: str) -> sqlite3.Row:
        row = connection.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise ArtelvynError("NOT_FOUND", "Unknown job")
        return row

    @staticmethod
    def _status(row: sqlite3.Row) -> JobStatus:
        return JobStatus(job_id=row["id"], project_id=row["project_id"], asset_id=row["asset_id"],
                         state=row["state"], stage=row["stage"], plan_digest=row["plan_sha"],
                         cancel_requested=bool(row["cancel_requested"]), revision=row["revision"],
                         error=json.loads(row["error"]) if row["error"] else None)

    def status(self, job_id: UUID | str) -> JobStatus:
        with self.registry.connect() as connection:
            return self._status(self._job(connection, str(job_id)))

    def events(self, job_id: UUID | str, after: int) -> tuple[JobEvent, ...]:
        with self.registry.connect() as connection:
            self._job(connection, str(job_id))
            rows = connection.execute("SELECT cursor,at,stage,message FROM job_events WHERE job_id=? AND cursor>? "
                                      "ORDER BY cursor LIMIT 1000", (str(job_id), after))
            return tuple(JobEvent.model_validate(dict(row)) for row in rows)

    def cancel(self, job_id: UUID | str) -> JobStatus:
        job_id = str(job_id)
        with self.registry.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._job(connection, job_id)
            if row["state"] in ("queued", "running") and not row["cancel_requested"]:
                if row["state"] == "queued":
                    connection.execute("UPDATE jobs SET state='cancelled',stage='cancelled',cancel_requested=1 WHERE id=?",
                                       (job_id,))
                else:
                    connection.execute("UPDATE jobs SET cancel_requested=1 WHERE id=?", (job_id,))
                self._event(connection, job_id, "cancelled" if row["state"] == "queued" else row["stage"],
                            "Cancellation requested")
            return self._status(self._job(connection, job_id))

    def recent_jobs(self, project_id: str, limit: int) -> tuple[JobStatus, ...]:
        with self.registry.connect() as connection:
            self.project(project_id, connection)
            rows = connection.execute("SELECT * FROM jobs WHERE project_id=? ORDER BY rowid DESC LIMIT ?", (project_id, limit))
            return tuple(self._status(row) for row in rows)

    def library(self, project_id: str, limit: int, *, query: str | None = None, kind: AssetKind | None = None,
                decision: ReviewFilter | None = None) -> tuple[LibraryItem, ...]:
        with self.registry.connect() as connection:
            self.project(project_id, connection)
            connection.create_function("casefold", 1, str.casefold, deterministic=True)
            rows = connection.execute(
                "WITH entries AS (SELECT asset.rowid AS sequence, asset.asset_id, asset.manifest_sha, asset.manifest, "
                "(SELECT decision FROM reviews WHERE project_id=asset.project_id AND manifest_sha=asset.manifest_sha "
                " ORDER BY id DESC LIMIT 1) AS decision FROM revisions AS asset WHERE project_id=:project) "
                "SELECT manifest_sha, manifest, decision FROM entries "
                "WHERE (:kind IS NULL OR json_extract(manifest, '$.resolved_spec.spec.kind')=:kind) "
                "AND (:decision IS NULL OR COALESCE(decision, 'unreviewed')=:decision) "
                "AND (:search IS NULL OR instr(asset_id, :search)>0 "
                " OR instr(casefold(json_extract(manifest, '$.resolved_spec.spec.name')), :search)>0) "
                "ORDER BY sequence DESC LIMIT :limit",
                {"project": project_id, "kind": kind, "decision": decision, "search": query.casefold() if query else None,
                 "limit": limit},
            )
            items = []
            for row in rows:
                manifest = AssetManifest.model_validate_json(row["manifest"])
                images = [artifact for artifact in manifest.artifacts if artifact.media_type == "image/png"]
                candidate = next((artifact for artifact in images if artifact.role == "preview" and
                                  artifact.path != "animation-preview.png"), images[0] if images else None)
                spec = manifest.resolved_spec.spec
                items.append(LibraryItem(asset=manifest.asset, name=spec.name, kind=spec.kind, manifest_digest=row["manifest_sha"],
                                         preview_sha256=candidate.sha256 if candidate else None, decision=row["decision"],
                                         qa_passed=manifest.qa.passed))
            return tuple(items)

    def manifest(self, project_id: str, value: str) -> AssetManifest:
        with self.registry.connect() as connection:
            return self._manifest(connection, project_id, value)

    def asset_revision(self, project_id: str, asset_id: str, revision: int) -> ManifestReceipt:
        with self.registry.connect() as connection:
            row = connection.execute("SELECT manifest_sha, manifest FROM revisions WHERE project_id=? AND asset_id=? AND revision=?",
                                     (project_id, asset_id, revision)).fetchone()
        if row is None:
            raise ArtelvynError("NOT_FOUND", "Unknown project asset revision")
        return ManifestReceipt(manifest_digest=row["manifest_sha"], manifest=AssetManifest.model_validate_json(row["manifest"]))

    def compare_assets(self, project_id: str, selection: SpriteComparisonRequest) -> SpriteComparison:
        compared = []
        with self.registry.connect() as connection:
            for value in (selection.reference, selection.candidate):
                source = self._manifest(connection, project_id, value.manifest_digest)
                sprites = [item for item in source.artifacts if item.role in {"sprite", "directional-sprite"} and
                           item.sprite is not None and item.media_type == "image/png" and
                           (value.artifact_sha256 is None or item.sha256 == value.artifact_sha256)]
                if len(sprites) != 1:
                    raise ArtelvynError("INVALID_FRAME", "Choose an exact still or directional sprite artifact in each revision")
                sprite = sprites[0]
                compared.append(ComparedSprite(manifest_digest=value.manifest_digest, artifact_sha256=sprite.sha256,
                                               sprite=sprite.sprite))
        reference, candidate = compared
        return compare_pixels(reference, self.blobs.read(project_id, reference.artifact_sha256),
                              candidate, self.blobs.read(project_id, candidate.artifact_sha256))

    @staticmethod
    def _manifest(connection: sqlite3.Connection, project_id: str, value: str) -> AssetManifest:
        row = connection.execute("SELECT manifest FROM revisions WHERE project_id=? AND manifest_sha=?",
                                 (project_id, value)).fetchone()
        if row is None:
            raise ArtelvynError("NOT_FOUND", "Unknown project asset manifest")
        return AssetManifest.model_validate_json(row[0])

    def manifest_for_job(self, job_id: UUID | str) -> tuple[str, AssetManifest]:
        with self.registry.connect() as connection:
            row = connection.execute("SELECT manifest_sha, manifest FROM revisions WHERE job_id=?", (str(job_id),)).fetchone()
            if row is None:
                raise ArtelvynError("NOT_FOUND", "This job has not published an asset")
            return row[0], AssetManifest.model_validate_json(row[1])

    def review(self, project_id: str, request: ReviewRequest) -> ReviewReceipt:
        with self.registry.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            manifest = self._manifest(connection, project_id, request.manifest_digest)
            if request.decision == "approved" and not manifest.qa.passed:
                raise ArtelvynError("VALIDATION_FAILED", "A candidate with hard QA failures cannot be approved")
            receipt = ReviewReceipt(**request.model_dump(), at=now())
            connection.execute("INSERT INTO reviews(project_id,manifest_sha,decision,note,at) VALUES(?,?,?,?,?)",
                               (project_id, request.manifest_digest, request.decision, request.note, receipt.at))
            return receipt

    def plan_export(self, project_id: str, request: ExportRequest) -> ExportPlanReceipt:
        with self.registry.connect() as connection:
            plan, _, _ = self._plan_export(connection, project_id, request)
        return ExportPlanReceipt(plan=plan, digest=digest(encode(plan)))

    @staticmethod
    def _is_approved(connection: sqlite3.Connection, project_id: str, manifest_digest: str) -> bool:
        row = connection.execute("SELECT decision FROM reviews WHERE project_id=? AND manifest_sha=? ORDER BY id DESC LIMIT 1",
                                 (project_id, manifest_digest)).fetchone()
        return row is not None and row[0] == "approved"

    def _approved_manifest(self, connection: sqlite3.Connection, project_id: str, manifest_digest: str) -> AssetManifest:
        manifest = self._manifest(connection, project_id, manifest_digest)
        pending = [manifest_digest]
        inspected = set()
        while pending:
            value = pending.pop()
            if value in inspected:
                continue
            candidate = manifest if value == manifest_digest else self._manifest(connection, project_id, value)
            if not self._is_approved(connection, project_id, value):
                raise ArtelvynError("REVIEW_REQUIRED", f"Approve {candidate.asset.asset_id} r{candidate.asset.revision} first")
            inspected.add(value)
            pending.extend(candidate.resolved_spec.approval_dependencies())
        return manifest

    def check_composite_reviews(self, project_id: str, composite: CompositeLayout | AnimatedCompositeLayout,
                                connection: sqlite3.Connection | None = None) -> None:
        if connection is None:
            with self.registry.connect() as connection:
                self.check_composite_reviews(project_id, composite, connection)
            return
        manifests = [layer.source_manifest for layer in composite.layers]
        if isinstance(composite, AnimatedCompositeLayout):
            manifests.insert(0, composite.base_manifest)
        for value in dict.fromkeys(manifests):
            self._approved_manifest(connection, project_id, value)

    def _plan_export(self, connection: sqlite3.Connection, project_id: str, request: ExportRequest
                     ) -> tuple[ExportPlan, AssetManifest, Path]:
        manifest = self._manifest(connection, project_id, request.manifest_digest)
        if not self._is_approved(connection, project_id, request.manifest_digest):
            raise ArtelvynError("REVIEW_REQUIRED", "Approve the exact asset revision before exporting it")
        if manifest.resolved_spec.animation_inputs is not None:
            self._approved_animation_sources(connection, project_id, manifest.resolved_spec.animation_inputs)
        if manifest.resolved_spec.pose_inputs is not None:
            self._approved_manifest(connection, project_id, manifest.resolved_spec.pose_inputs.character_manifest)
        if isinstance(manifest.resolved_spec.spec, BiomeSpec) and manifest.resolved_spec.biome_inputs is not None:
            self.biome_sources(manifest.resolved_spec.spec, manifest.resolved_spec.biome_inputs, connection)
        if manifest.resolved_spec.material_manifests is not None:
            self.tower_materials(project_id, manifest.resolved_spec.material_manifests, connection)
        if manifest.resolved_spec.dataset_inputs is not None:
            self.check_dataset_reviews(project_id, manifest.resolved_spec.dataset_inputs, connection)
        if isinstance(manifest.resolved_spec.spec, RetargetSpec) and manifest.resolved_spec.retarget_inputs is not None:
            self.retarget_sources(manifest.resolved_spec.spec, manifest.resolved_spec.retarget_inputs, connection)
        if isinstance(manifest.resolved_spec.spec, PackSpec) and manifest.resolved_spec.pack_manifests is not None:
            self.pack_members(manifest.resolved_spec.spec, manifest.resolved_spec.pack_manifests, connection)
        if manifest.resolved_spec.rig_animation_inputs is not None:
            self._approved_manifest(connection, project_id, manifest.resolved_spec.rig_animation_inputs.rig_manifest)
        if manifest.resolved_spec.composite_inputs is not None:
            self.check_composite_reviews(project_id, manifest.resolved_spec.composite_inputs, connection)
        if manifest.resolved_spec.animated_composite_inputs is not None:
            self.check_composite_reviews(project_id, manifest.resolved_spec.animated_composite_inputs, connection)
        if manifest.resolved_spec.tower_state_inputs is not None:
            self._approved_manifest(connection, project_id, manifest.resolved_spec.tower_state_inputs.base_manifest)
        if manifest.resolved_spec.mesh_refine_inputs is not None:
            for value in manifest.resolved_spec.approval_dependencies():
                self._approved_manifest(connection, project_id, value)
        if manifest.resolved_spec.transition_inputs is not None:
            for value in (manifest.resolved_spec.transition_inputs.start_manifest, manifest.resolved_spec.transition_inputs.end_manifest):
                self._approved_manifest(connection, project_id, value)
        if any(not license.commercial_use_reviewed for license in manifest.provenance.licenses):
            raise ArtelvynError("LICENSE_BLOCKED", "A model or source in this revision lacks a recorded commercial-use review")
        target = manifest.resolved_spec.spec.output.target
        root, project = self.project(project_id, connection)
        _, relative = self._destination(root, project, request.destination, target)
        relative = f"{relative}/{manifest.asset.asset_id}/r{manifest.asset.revision:06d}"
        destination = safe_path(root, relative)
        files = tuple(artifact.path for artifact in manifest.artifacts if artifact.exported)
        files += ("artelvyn-manifest.json",)
        plan = ExportPlan(project_id=project_id, manifest_digest=request.manifest_digest, destination=request.destination,
                          relative_path=relative, files=files, target=target,
                          conflicts=() if not destination.exists() or self._matches(destination, manifest, request.manifest_digest)
                          else (relative,))
        return plan, manifest, destination

    @staticmethod
    def _matches(destination: Path, manifest: AssetManifest, manifest_digest: str) -> bool:
        manifest_file = safe_path(destination, "artelvyn-manifest.json")
        if not manifest_file.is_file() or sha256_file(manifest_file) != manifest_digest:
            return False
        for artifact in manifest.artifacts:
            if not artifact.exported:
                continue
            path = safe_path(destination, artifact.path)
            if not path.is_file() or sha256_file(path) != artifact.sha256:
                return False
        return True

    def apply_export(self, project_id: str, request: ApplyExportRequest) -> ExportReceipt:
        with exclusive_lock(self.home / "export.lock"), self.registry.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            plan, manifest, destination = self._plan_export(
                connection, project_id, ExportRequest(manifest_digest=request.manifest_digest, destination=request.destination),
            )
            if plan.conflicts or request.plan_digest != digest(encode(plan)):
                raise ArtelvynError("CONFLICT", "The export plan changed or the destination contains different files")
            if not destination.exists():
                destination.parent.mkdir(parents=True, exist_ok=True)
                with TemporaryDirectory(prefix=".artelvyn-", dir=destination.parent) as temporary:
                    staging = Path(temporary) / "bundle"
                    staging.mkdir()
                    for artifact in manifest.artifacts:
                        if artifact.path in plan.files:
                            atomic_write(safe_path(staging, artifact.path), self.blobs.read(project_id, artifact.sha256))
                    atomic_write(staging / "artelvyn-manifest.json", self.blobs.read(project_id, request.manifest_digest))
                    if destination.exists():
                        raise ArtelvynError("CONFLICT", "The export destination was created concurrently")
                    try:
                        staging.rename(destination)
                    except FileExistsError as exc:
                        raise ArtelvynError("CONFLICT", "The export destination was created concurrently") from exc
            receipt = ExportReceipt(plan_digest=request.plan_digest, manifest_digest=request.manifest_digest,
                                    project_id=project_id, relative_path=plan.relative_path, files=plan.files)
            connection.execute("INSERT OR IGNORE INTO exports VALUES(?,?,?,?)",
                               (project_id, request.plan_digest, request.manifest_digest, encode(receipt)))
            return receipt
