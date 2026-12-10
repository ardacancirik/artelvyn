from __future__ import annotations

from .domain import Art, AssetSpec, PromptBundle, SpriteSpec, StyleProfile, Workflow, WorkflowStep
from .errors import ArtelvynError


def _sprite_workflow(workflow_id: str, version: str = "1.0.2", timeout_s: int = 240) -> Workflow:
    return Workflow(
        workflow_id=workflow_id, version=version, kind="pixel-sprite",
        steps=(
            WorkflowStep(id="generate", operation="comfy-image", resource="gpu", timeout_s=timeout_s),
            WorkflowStep(id="process", operation="restore-sprite", resource="cpu",
                         depends_on=("generate",), timeout_s=45),
            WorkflowStep(id="validate", operation="validate-sprite", resource="cpu",
                         depends_on=("process",), timeout_s=10),
        ),
    )


WORKFLOWS = {
    "sdxl-pixel": _sprite_workflow("sdxl-pixel"),
    "sdxl-pose": _sprite_workflow("sdxl-pose", version="1.0.0", timeout_s=360),
    "sd15": _sprite_workflow("sd15"),
    "pixel-restore": Workflow(
        workflow_id="pixel-restore", version="1.0.1", kind="pixel-sprite",
        steps=(
            WorkflowStep(id="read", operation="read-reference", resource="cpu", timeout_s=10),
            WorkflowStep(id="process", operation="restore-sprite", resource="cpu", depends_on=("read",), timeout_s=45),
            WorkflowStep(id="validate", operation="validate-sprite", resource="cpu", depends_on=("process",), timeout_s=10),
        ),
    ),
    "blender-tower": Workflow(
        workflow_id="blender-tower", version="1.2.0", kind="watchtower",
        steps=(
            WorkflowStep(id="generate", operation="blender-tower", resource="cpu", timeout_s=240),
            WorkflowStep(id="process", operation="normalize-views", resource="cpu",
                         depends_on=("generate",), timeout_s=45),
            WorkflowStep(id="validate", operation="validate-tower", resource="cpu",
                         depends_on=("process",), timeout_s=20),
        ),
    ),
    "blender-tower-state": Workflow(
        workflow_id="blender-tower-state", version="1.1.0", kind="tower-state",
        steps=(
            WorkflowStep(id="generate", operation="blender-tower-state", resource="cpu", timeout_s=240),
            WorkflowStep(id="process", operation="normalize-views", resource="cpu",
                         depends_on=("generate",), timeout_s=45),
            WorkflowStep(id="validate", operation="validate-tower-state", resource="cpu",
                         depends_on=("process",), timeout_s=20),
        ),
    ),
    "blender-rig": Workflow(
        workflow_id="blender-rig", version="1.5.0", kind="rigged-character",
        steps=(
            WorkflowStep(id="generate", operation="blender-rig", resource="cpu", timeout_s=360),
            WorkflowStep(id="process", operation="normalize-views", resource="cpu",
                         depends_on=("generate",), timeout_s=45),
            WorkflowStep(id="validate", operation="validate-rig", resource="cpu",
                         depends_on=("process",), timeout_s=20),
        ),
    ),
    "blender-retarget": Workflow(
        workflow_id="blender-retarget", version="1.2.0", kind="retargeted-rig",
        steps=(
            WorkflowStep(id="generate", operation="blender-retarget", resource="cpu", timeout_s=360),
            WorkflowStep(id="process", operation="normalize-views", resource="cpu",
                         depends_on=("generate",), timeout_s=45),
            WorkflowStep(id="validate", operation="validate-rig", resource="cpu",
                         depends_on=("process",), timeout_s=20),
        ),
    ),
    "blender-prop": Workflow(
        workflow_id="blender-prop", version="1.3.0", kind="environment-prop",
        steps=(
            WorkflowStep(id="generate", operation="blender-prop", resource="cpu", timeout_s=240),
            WorkflowStep(id="process", operation="normalize-views", resource="cpu",
                         depends_on=("generate",), timeout_s=45),
            WorkflowStep(id="validate", operation="validate-prop", resource="cpu",
                         depends_on=("process",), timeout_s=20),
        ),
    ),
    "sprite-animation": Workflow(
        workflow_id="sprite-animation", version="1.1.0", kind="sprite-animation",
        steps=(
            WorkflowStep(id="assemble", operation="pack-animation-sheet", resource="cpu", timeout_s=45),
            WorkflowStep(id="validate", operation="validate-animation-sheet", resource="cpu",
                         depends_on=("assemble",), timeout_s=10),
        ),
    ),
    "import-atlas": Workflow(
        workflow_id="import-atlas", version="1.0.0", kind="atlas-animation",
        steps=(
            WorkflowStep(id="assemble", operation="restore-authored-animation-cels", resource="cpu", timeout_s=50),
            WorkflowStep(id="validate", operation="validate-animation-sheet", resource="cpu", depends_on=("assemble",), timeout_s=25),
        ),
    ),
    "blender-sprite-clip": Workflow(
        workflow_id="blender-sprite-clip", version="1.3.0", kind="rig-sprite-animation",
        steps=(
            WorkflowStep(id="generate", operation="render-rig-clip", resource="cpu", timeout_s=420),
            WorkflowStep(id="validate", operation="validate-animation-sheet", resource="cpu",
                         depends_on=("generate",), timeout_s=40),
        ),
    ),
    "blender-authored-clip": Workflow(
        workflow_id="blender-authored-clip", version="1.2.0", kind="authored-rig-animation",
        steps=(
            WorkflowStep(id="generate", operation="render-authored-rig-clip", resource="cpu", timeout_s=420),
            WorkflowStep(id="validate", operation="validate-animation-sheet", resource="cpu", depends_on=("generate",), timeout_s=40),
        ),
    ),
    "blender-authored-retarget": Workflow(
        workflow_id="blender-authored-retarget", version="1.1.0", kind="authored-rig-retarget",
        steps=(
            WorkflowStep(id="generate", operation="retarget-authored-rig-clip", resource="cpu", timeout_s=420),
            WorkflowStep(id="validate", operation="validate-animation-sheet", resource="cpu", depends_on=("generate",), timeout_s=40),
        ),
    ),
    "triposr-mesh": Workflow(
        workflow_id="triposr-mesh", version="1.3.0", kind="image-to-3d",
        steps=(
            WorkflowStep(id="generate", operation="reconstruct-colored-mesh", resource="gpu", timeout_s=300),
            WorkflowStep(id="validate", operation="validate-embedded-mesh", resource="cpu", depends_on=("generate",), timeout_s=20),
            WorkflowStep(id="blender-source-if-requested", operation="package-editable-blender-scene", resource="cpu",
                         depends_on=("validate",), timeout_s=75),
        ),
    ),
    "terrain-corners": Workflow(
        workflow_id="terrain-corners", version="1.0.0", kind="terrain-tileset",
        steps=(
            WorkflowStep(id="generate", operation="generate-terrain-corners", resource="cpu", timeout_s=45),
            WorkflowStep(id="validate", operation="validate-terrain-edges", resource="cpu",
                         depends_on=("generate",), timeout_s=15),
        ),
    ),
    "compose-biome": Workflow(
        workflow_id="compose-biome", version="1.1.0", kind="biome-layout",
        steps=(
            WorkflowStep(id="generate", operation="compose-biome", resource="cpu", timeout_s=60),
            WorkflowStep(id="validate", operation="validate-biome-route", resource="cpu",
                         depends_on=("generate",), timeout_s=15),
        ),
    ),
    "procedural-pbr": Workflow(
        workflow_id="procedural-pbr", version="1.0.0", kind="pbr-material",
        steps=(
            WorkflowStep(id="generate", operation="generate-material-maps", resource="cpu", timeout_s=45),
            WorkflowStep(id="validate", operation="validate-material-maps", resource="cpu",
                         depends_on=("generate",), timeout_s=15),
        ),
    ),
    "procedural-parallax": Workflow(
        workflow_id="procedural-parallax", version="1.0.0", kind="parallax-background",
        steps=(
            WorkflowStep(id="generate", operation="generate-parallax-layers", resource="cpu", timeout_s=30),
            WorkflowStep(id="validate", operation="validate-parallax-repeat", resource="cpu", timeout_s=10),
        ),
    ),
    "procedural-effect": Workflow(
        workflow_id="procedural-effect", version="1.1.0", kind="sprite-effect",
        steps=(
            WorkflowStep(id="generate", operation="generate-sprite-effect", resource="cpu", timeout_s=45),
            WorkflowStep(id="validate", operation="validate-animation-sheet", resource="cpu",
                         depends_on=("generate",), timeout_s=15),
        ),
    ),
    "pixel-paint": Workflow(
        workflow_id="pixel-paint", version="1.0.0", kind="painted-sprite",
        steps=(
            WorkflowStep(id="paint", operation="compose-painted-frames", resource="cpu", timeout_s=30),
            WorkflowStep(id="validate", operation="validate-animation-sheet", resource="cpu",
                         depends_on=("paint",), timeout_s=15),
        ),
    ),
    "artcraft-render": Workflow(
        workflow_id="artcraft-render", version="1.0.0", kind="artcraft-render",
        steps=(
            WorkflowStep(id="draw", operation="run-artcraft-commands", resource="cpu", timeout_s=300),
            WorkflowStep(id="render", operation="render-artcraft-frames", resource="cpu", depends_on=("draw",), timeout_s=300),
            WorkflowStep(id="validate", operation="validate-animation-sheet", resource="cpu",
                         depends_on=("render",), timeout_s=30),
        ),
    ),
    "soundcraft-sfx": Workflow(
        workflow_id="soundcraft-sfx", version="1.0.0", kind="sound-effect",
        steps=(
            WorkflowStep(id="perform", operation="run-soundcraft-session", resource="cpu", timeout_s=180),
            WorkflowStep(id="master", operation="trim-normalize-audio", resource="cpu", depends_on=("perform",), timeout_s=60),
            WorkflowStep(id="validate", operation="validate-audio", resource="cpu", depends_on=("master",), timeout_s=30),
        ),
    ),
    "prepare-dataset": Workflow(
        workflow_id="prepare-dataset", version="1.0.0", kind="training-dataset",
        steps=(
            WorkflowStep(id="prepare", operation="normalize-dataset-images", resource="cpu", timeout_s=240),
            WorkflowStep(id="validate", operation="validate-dataset-splits", resource="cpu",
                         depends_on=("prepare",), timeout_s=15),
        ),
    ),
    "compose-pack": Workflow(
        workflow_id="compose-pack", version="1.0.0", kind="asset-pack",
        steps=(WorkflowStep(id="assemble", operation="copy-verified-revisions", resource="cpu", timeout_s=90),),
    ),
    "compose-sprite": Workflow(
        workflow_id="compose-sprite", version="1.0.0", kind="sprite-composite",
        steps=(
            WorkflowStep(id="assemble", operation="compose-sprite-layers", resource="cpu", timeout_s=45),
            WorkflowStep(id="validate", operation="validate-sprite", resource="cpu", depends_on=("assemble",), timeout_s=15),
        ),
    ),
    "structure-transition": Workflow(
        workflow_id="structure-transition", version="1.0.0", kind="structure-transition",
        steps=(
            WorkflowStep(id="generate", operation="render-state-transition", resource="cpu", timeout_s=45),
            WorkflowStep(id="validate", operation="validate-animation-sheet", resource="cpu", depends_on=("generate",), timeout_s=15),
        ),
    ),
    "blender-mesh-refine": Workflow(
        workflow_id="blender-mesh-refine", version="1.0.0", kind="mesh-refine",
        steps=(
            WorkflowStep(id="generate", operation="retopologize-and-bake-pbr", resource="cpu", timeout_s=900),
            WorkflowStep(id="validate", operation="validate-refined-mesh", resource="cpu", depends_on=("generate",), timeout_s=30),
        ),
    ),
    "compose-animation": Workflow(
        workflow_id="compose-animation", version="1.2.0", kind="animation-composite",
        steps=(
            WorkflowStep(id="assemble", operation="compose-animation-layers", resource="cpu", timeout_s=85),
            WorkflowStep(id="validate", operation="validate-animation-sheet", resource="cpu", depends_on=("assemble",), timeout_s=30),
        ),
    ),
}


def workflow_for(spec: AssetSpec) -> Workflow:
    default = {"pixel-sprite": "sdxl-pixel", "watchtower": "blender-tower", "sprite-animation": "sprite-animation",
               "rigged-character": "blender-rig", "terrain-tileset": "terrain-corners", "biome-layout": "compose-biome",
               "environment-prop": "blender-prop", "pbr-material": "procedural-pbr", "sprite-effect": "procedural-effect",
               "painted-sprite": "pixel-paint", "artcraft-render": "artcraft-render",
               "sound-effect": "soundcraft-sfx",
               "training-dataset": "prepare-dataset", "retargeted-rig": "blender-retarget",
               "parallax-background": "procedural-parallax", "asset-pack": "compose-pack",
               "rig-sprite-animation": "blender-sprite-clip", "sprite-composite": "compose-sprite",
               "animation-composite": "compose-animation", "tower-state": "blender-tower-state", "atlas-animation": "import-atlas",
               "authored-rig-animation": "blender-authored-clip", "authored-rig-retarget": "blender-authored-retarget",
               "image-to-3d": "triposr-mesh", "structure-transition": "structure-transition",
               "mesh-refine": "blender-mesh-refine"}
    workflow = WORKFLOWS[spec.generation.recipe or default[spec.kind]]
    if workflow.kind != spec.kind:
        raise ArtelvynError("UNSUPPORTED_CAPABILITY", "The selected workflow cannot produce this asset kind")
    if isinstance(spec, SpriteSpec):
        if spec.pose is not None and (workflow.workflow_id != "sdxl-pose" or spec.generation.init_image is not None):
            raise ArtelvynError("INVALID_SPEC", "A pose needs the sdxl-pose recipe and uses the character master as its initial image")
        if workflow.workflow_id == "sdxl-pose" and spec.pose is None:
            raise ArtelvynError("INVALID_SPEC", "The sdxl-pose recipe requires a character revision and pose guide")
    return workflow


def resolve_art(profile: StyleProfile, spec: AssetSpec) -> Art:
    resolved = profile.defaults.model_dump(exclude_none=True)
    for layer in (profile.factions.get(spec.faction), profile.categories.get(spec.kind)):
        if layer is not None:
            resolved.update(layer.model_dump(exclude_none=True))
    overrides = spec.art.model_dump(exclude_none=True)
    for locked in profile.locked_fields:
        if locked in overrides and overrides[locked] != resolved.get(locked):
            raise ArtelvynError("INVALID_SPEC", f"The style profile locks art.{locked}")
    resolved.update(overrides)
    art = Art.model_validate(resolved)
    if art.palette is None or len(set(art.palette)) != len(art.palette):
        raise ArtelvynError("INVALID_SPEC", "The resolved style needs a palette of distinct colors")
    return art


FACING = {
    "n": "away from the camera", "ne": "upper right", "e": "right", "se": "lower right",
    "s": "toward the camera", "sw": "lower left", "w": "left", "nw": "upper left",
}


def compile_prompt(spec: SpriteSpec, art: Art, image_digest: str | None) -> PromptBundle:
    side = min(spec.geometry.native_px)
    detail = (
        "bold compact silhouette, large color clusters, minimal detail" if side <= 32
        else "readable silhouette, intentional pixel clusters"
    )
    chunks = (
        "Pixel art, one isolated full-body subject centered in a single image", spec.description.strip(), art.direction,
        "Follow the supplied pose while preserving the reference character, costume and equipment" if spec.pose else None,
        f"orthographic {spec.geometry.projection} view, facing {FACING[spec.geometry.facing]}",
        detail, f"{art.outline} outlines" if art.outline else None, art.shading, art.lighting,
        f"single full subject on a flat solid {spec.generation.background} background, no ground shadow",
    )
    negative = (
        "character sheet, sprite sheet, model turnaround, contact sheet, tiled layout, repeated views, "
        "multiple figures, cropped, gradient backdrop, antialiasing, ground shadow, text, watermark"
    )
    if art.negative:
        negative += ", " + art.negative
    return PromptBundle(template_version="1.0.2" if spec.pose else "1.0.1",
                        positive=", ".join(part for part in chunks if part), negative=negative,
                        condition_image=image_digest)
