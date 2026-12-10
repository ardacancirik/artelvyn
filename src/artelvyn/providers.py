from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol
from uuid import UUID, uuid4

import httpx

from .comfy_graphs import fill_template, load_template
from .config import ComfyRecipe, ComfySettings, find_blender
from .domain import (
    AuthoredClipSpec, AuthoredRetargetSpec, AuthoredRigAnimationSpec, ImageMeshSpec, LicenseEvidence, PropSpec, ResolvedSpec, RetargetSpec,
    RigAnimationSpec, RigSpec, SpriteSpec,
    TowerSpec, TowerStateSpec,
)
from .errors import ArtelvynError, JobCancelled
from .storage import atomic_write, digest, encode, safe_path, sha256_file


@dataclass(frozen=True)
class StepContext:
    directory: Path
    timeout_s: int
    cancelled: Callable[[], bool]
    emit: Callable[[str], None]

    def check(self) -> None:
        if self.cancelled():
            raise JobCancelled()


def run_local_provider(command: list[str], context: StepContext, provider: str,
                       environment: dict[str, str], log_path: Path) -> int:
    deadline = time.monotonic() + context.timeout_s
    with log_path.open("wb") as log, subprocess.Popen(
        command, cwd=context.directory, env=environment, stdout=log,
        stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    ) as process:
        try:
            while process.poll() is None:
                context.check()
                if time.monotonic() >= deadline:
                    raise ArtelvynError("PROVIDER_TIMEOUT", f"{provider} exceeded the workflow deadline")
                time.sleep(0.15)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)
        return process.returncode


@dataclass(frozen=True)
class ImageResult:
    png: bytes
    version: str
    graph: dict
    licenses: tuple[LicenseEvidence, ...]
    components: dict[str, str]


@dataclass(frozen=True)
class PreparedGraph:
    settings: ComfySettings
    build: Callable[[str | None, str | None], dict]
    output_node: str
    stable_graph: dict
    licenses: tuple[LicenseEvidence, ...]
    components: dict[str, str]


class ImageProvider(Protocol):
    def execute(self, plan: ResolvedSpec, context: StepContext, reference: bytes | None, *,
                pose_guide: bytes | None = None) -> ImageResult: ...


class ComfyProvider:
    def __init__(self, settings: ComfySettings | None, graphs: Path | None = None):
        self.settings = settings
        self.graphs = graphs
        self._hashes: dict[Path, tuple[int, int, str]] = {}

    def prepare(self, plan: ResolvedSpec, context: StepContext, reference: bytes | None, pose_guide: bytes | None, *,
                verify_files: bool = True) -> PreparedGraph:
        """Select the recipe weights and graph builder. Without file checks it records the pinned hashes."""
        settings = self.settings
        recipe = settings.recipes.get(plan.workflow_id) if settings else None
        if recipe is None or settings is None:
            raise ArtelvynError("MODEL_NOT_READY", f"Configure the local ComfyUI recipe {plan.workflow_id} in settings.json")
        components = {}
        weights = [("checkpoints", recipe.checkpoint)]
        if recipe.lora is not None:
            weights.append(("loras", recipe.lora))
        controlnet = None
        if plan.pose_inputs is not None:
            if recipe.pose_controlnet is None:
                raise ArtelvynError("MODEL_NOT_READY", "Configure the recipe's pose_controlnet weight in settings.json")
            if reference is None or pose_guide is None:
                raise ArtelvynError("INVALID_SPEC", "Pose conditioning requires both the character image and pose guide")
            controlnet = recipe.pose_controlnet.name
            weights.append(("controlnet", recipe.pose_controlnet))
            components.update(character_input_sha256=digest(reference), pose_guide_input_sha256=digest(pose_guide))
        if recipe.graph is not None:
            # A registered graph loads only the weights it names, so provenance lists exactly those.
            used = set(recipe.graph.placeholders)
            named = {"checkpoints": "checkpoint", "loras": "lora", "controlnet": "controlnet"}
            weights = [(folder, model) for folder, model in weights if named[folder] in used]
            for name in sorted(used):
                if name.startswith("model."):
                    extra = recipe.extra_models.get(name.removeprefix("model."))
                    if extra is None:
                        raise ArtelvynError("MODEL_NOT_READY", f"Register the recipe weight for {name}")
                    weights.append((extra.folder, extra))
        for folder, model in weights:
            context.check()
            if not model.name.lower().endswith(".safetensors"):
                raise ArtelvynError("MODEL_NOT_READY", "The built-in recipes require safetensors weights")
            if not verify_files:
                components[folder + "/" + model.name] = model.sha256
                continue
            model_path = safe_path(settings.model_root.resolve(strict=True), f"{folder}/{model.name}")
            try:
                info = model_path.stat()
            except FileNotFoundError as exc:
                raise ArtelvynError("MODEL_NOT_READY", f"Missing local model {model.name}") from exc
            previous = self._hashes.get(model_path)
            fingerprint = (info.st_size, info.st_mtime_ns)
            sha256 = previous[2] if previous and previous[:2] == fingerprint else sha256_file(model_path)
            if sha256 != model.sha256:
                raise ArtelvynError("INTEGRITY_FAILED", f"Model hash does not match {model.name}")
            self._hashes[model_path] = (*fingerprint, sha256)
            components[folder + "/" + model.name] = sha256

        template = None
        if recipe.graph is not None:
            if self.graphs is None:
                raise ArtelvynError("MODEL_NOT_READY", "The recipe's registered graph directory is not available")
            template = load_template(self.graphs, recipe.graph)
            unused = [name for name, present in (("lora", recipe.lora is not None), ("reference", reference is not None),
                                                 ("pose_guide", pose_guide is not None)) if present and name not in recipe.graph.placeholders]
            if unused:
                raise ArtelvynError("INVALID_GRAPH", f"The registered graph has no {unused[0]} placeholder for this job")
        output_node = recipe.graph.output_node if recipe.graph is not None else "9"

        def build(input_name: str | None, guide_name: str | None) -> dict:
            if template is None:
                return comfy_graph(plan, recipe.checkpoint.name, recipe.lora.name if recipe.lora else None,
                                   recipe.lora_strength, input_name, controlnet=controlnet, guide_name=guide_name)
            return fill_template(template, graph_values(plan, recipe, input_name, controlnet, guide_name))

        stable_graph = build("@reference" if reference else None, "@pose-guide" if pose_guide else None)
        if recipe.graph is not None:
            components["graph_template"] = recipe.graph.sha256
        return PreparedGraph(settings, build, output_node, stable_graph, tuple(model.license for _, model in weights),
                             components)

    def execute(self, plan: ResolvedSpec, context: StepContext, reference: bytes | None, *,
                pose_guide: bytes | None = None) -> ImageResult:
        prepared = self.prepare(plan, context, reference, pose_guide)
        settings, build, output_node, components = prepared.settings, prepared.build, prepared.output_node, prepared.components
        with httpx.Client(base_url=settings.url, timeout=5, trust_env=False) as client:
            try:
                stats = client.get("/system_stats").raise_for_status().json()
                running_version = stats.get("system", {}).get("comfyui_version")
                if running_version != settings.version:
                    raise ArtelvynError("MODEL_NOT_READY", "Running ComfyUI version does not match the pinned version")
                acceleration = next((device for device in stats.get("devices", []) if device.get("type") == "cuda"), None)
                if acceleration is None:
                    raise ArtelvynError("PROVIDER_NOT_READY", "This ComfyUI recipe requires a CUDA device")
                free_mib = acceleration["vram_free"] // 2**20
                if free_mib < settings.min_free_vram_mib:
                    raise ArtelvynError("RESOURCE_EXHAUSTED", f"ComfyUI reports only {free_mib} MiB of usable VRAM",
                                     retryable=True)
                components["pytorch"] = str(stats["system"].get("pytorch_version", "unknown"))
                context.emit(f"ComfyUI reports {free_mib} MiB of usable CUDA memory before generation")
                queue = client.get("/queue").raise_for_status().json()
                if queue.get("queue_running") or queue.get("queue_pending"):
                    raise ArtelvynError("PROVIDER_BUSY", "The dedicated ComfyUI queue must be idle before a job starts",
                                     retryable=True)
                input_name = self._upload(client, reference) if reference else None
                guide_name = self._upload(client, pose_guide) if pose_guide else None
                graph = build(input_name, guide_name)
                for class_type in sorted({node["class_type"] for node in graph.values()}):
                    schema = client.get(f"/object_info/{class_type}").raise_for_status().json()
                    if class_type not in schema:
                        raise ArtelvynError("UNSUPPORTED_CAPABILITY", f"ComfyUI is missing {class_type}")
                context.check()
                prompt_id = str(uuid4())
                queued = client.post("/prompt", json={"prompt": graph, "prompt_id": prompt_id,
                                                       "client_id": prompt_id})
                if queued.is_error:
                    raise ArtelvynError("PROVIDER_FAILED", f"ComfyUI rejected the graph (HTTP {queued.status_code})")
                prompt_id = str(UUID(queued.json()["prompt_id"]))
                context.emit("ComfyUI accepted the image graph")
                png = self._wait(client, prompt_id, context, output_node)
            except httpx.ConnectError as exc:
                raise ArtelvynError("MODEL_NOT_READY", "The dedicated ComfyUI service is unreachable", retryable=True) from exc
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                raise ArtelvynError("PROVIDER_FAILED", "ComfyUI returned an invalid or incomplete response") from exc
        return ImageResult(png, running_version, prepared.stable_graph, prepared.licenses, components)

    @staticmethod
    def _upload(client: httpx.Client, data: bytes) -> str:
        response = client.post("/upload/image", files={"image": (f"artelvyn-{uuid4()}.png", data, "image/png")},
                               data={"overwrite": "false", "type": "input"}).raise_for_status().json()
        name = response["name"]
        if Path(name).name != name or "/" in name or "\\" in name:
            raise ArtelvynError("PROVIDER_FAILED", "Unexpected name returned for a staged ComfyUI input")
        return name

    @staticmethod
    def _stop(client: httpx.Client, prompt_id: str) -> None:
        # The dedicated runtime is required because old Comfy versions interrupt the active job globally.
        queue = client.get("/queue").raise_for_status().json()
        if any(item[1] == prompt_id for item in queue.get("queue_running", [])):
            client.post("/interrupt", json={"prompt_id": prompt_id}).raise_for_status()
        client.post("/queue", json={"delete": [prompt_id]}).raise_for_status()
        until = time.monotonic() + 15
        while time.monotonic() < until:
            queue = client.get("/queue").raise_for_status().json()
            if not any(item[1] == prompt_id for key in ("queue_running", "queue_pending") for item in queue.get(key, [])):
                return
            time.sleep(0.25)
        raise ArtelvynError("PROVIDER_BUSY", "Restart the dedicated ComfyUI service before submitting another GPU job")

    def _wait(self, client: httpx.Client, prompt_id: str, context: StepContext, output_node: str = "9") -> bytes:
        limit = time.monotonic() + context.timeout_s
        while time.monotonic() < limit:
            if context.cancelled():
                self._stop(client, prompt_id)
                raise JobCancelled()
            history = client.get(f"/history/{prompt_id}").raise_for_status().json().get(prompt_id)
            if history is None:
                time.sleep(0.35)
                continue
            status = history.get("status", {})
            if status.get("status_str") != "success":
                messages = status.get("messages", [])
                failure = next((details.get("exception_type", "execution error") for tag, details in messages
                                if tag == "execution_error"), "execution error")
                raise ArtelvynError("PROVIDER_FAILED", f"ComfyUI reported {failure}")
            outputs = history.get("outputs", {}).get(output_node, {}).get("images", [])
            if len(outputs) != 1:
                raise ArtelvynError("PROVIDER_FAILED", "The image graph did not return exactly one PNG")
            image = outputs[0]
            params = {key: image[key] for key in ("filename", "subfolder", "type")}
            with client.stream("GET", "/view", params=params) as response:
                response.raise_for_status()
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > 32 * 1024 * 1024:
                        raise ArtelvynError("INVALID_IMAGE", "ComfyUI returned an oversized PNG")
            return bytes(data)
        self._stop(client, prompt_id)
        raise ArtelvynError("PROVIDER_TIMEOUT", "ComfyUI exceeded the workflow deadline", retryable=True)


def graph_values(plan: ResolvedSpec, recipe: ComfyRecipe, input_name: str | None, controlnet: str | None,
                 guide_name: str | None) -> dict:
    spec = plan.spec
    if not isinstance(spec, SpriteSpec) or plan.prompt is None:
        raise ArtelvynError("INVALID_SPEC", "Expected a compiled sprite job")
    width, height = spec.geometry.generate_px
    return {"positive": plan.prompt.positive, "negative": plan.prompt.negative, "seed": plan.seed, "width": width,
            "height": height, "steps": spec.generation.steps, "cfg": spec.generation.guidance,
            "denoise": spec.generation.denoise if input_name else 1.0, "checkpoint": recipe.checkpoint.name,
            "lora": recipe.lora.name if recipe.lora else None, "lora_strength": recipe.lora_strength if recipe.lora else None,
            "reference": input_name, "pose_guide": guide_name, "controlnet": controlnet,
            "pose_strength": spec.pose.strength if spec.pose is not None else None,
            **{f"model.{slot}": model.name for slot, model in recipe.extra_models.items()}}


def comfy_graph(plan: ResolvedSpec, checkpoint: str, lora: str | None, strength: float, input_name: str | None, *,
                controlnet: str | None = None, guide_name: str | None = None) -> dict:
    spec = plan.spec
    if not isinstance(spec, SpriteSpec) or plan.prompt is None:
        raise ArtelvynError("INVALID_SPEC", "Expected a compiled sprite job")
    width, height = spec.geometry.generate_px
    graph = {"1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": checkpoint}}}
    model, clip = ["1", 0], ["1", 1]
    if lora is not None:
        graph["2"] = {"class_type": "LoraLoader", "inputs": {
            "model": model, "clip": clip, "lora_name": lora, "strength_model": strength, "strength_clip": strength,
        }}
        model, clip = ["2", 0], ["2", 1]
    if input_name:
        graph["3"] = {"class_type": "LoadImage", "inputs": {"image": input_name}}
        graph["4"] = {"class_type": "ImageScale", "inputs": {"image": ["3", 0], "width": width, "height": height,
                                                               "upscale_method": "lanczos", "crop": "center"}}
        graph["5"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["4", 0], "vae": ["1", 2]}}
    else:
        graph["5"] = {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}}
    graph.update({
        "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": clip, "text": plan.prompt.positive}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"clip": clip, "text": plan.prompt.negative}},
        "8": {"class_type": "KSampler", "inputs": {
            "model": model, "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["5", 0],
            "seed": plan.seed, "steps": spec.generation.steps, "cfg": spec.generation.guidance,
            "sampler_name": "euler", "scheduler": "normal", "denoise": spec.generation.denoise if input_name else 1.0,
        }},
        "10": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["1", 2]}},
        "9": {"class_type": "PreviewImage", "inputs": {"images": ["10", 0]}},
    })
    if spec.pose is not None:
        if not input_name or not controlnet or not guide_name:
            raise ArtelvynError("INVALID_SPEC", "A pose graph needs a character image, ControlNet and pose guide")
        graph["11"] = {"class_type": "LoadImage", "inputs": {"image": guide_name}}
        graph["12"] = {"class_type": "ControlNetLoader", "inputs": {"control_net_name": controlnet}}
        graph["13"] = {"class_type": "ControlNetApplyAdvanced", "inputs": {
            "positive": ["6", 0], "negative": ["7", 0], "control_net": ["12", 0], "image": ["11", 0],
            "strength": spec.pose.strength, "start_percent": 0.0, "end_percent": 1.0,
        }}
        graph["8"]["inputs"].update(positive=["13", 0], negative=["13", 1])
    return graph


@dataclass(frozen=True)
class BlenderResult:
    version: str
    triangles: int
    runner_sha256: str
    pivots: dict[str, list[float]]
    pixels_per_unit: float
    pose_guides: dict[str, list[dict]] = field(default_factory=dict)


class BlenderProvider:
    def __init__(self, executable: Path | None):
        self.executable = find_blender(executable)

    def execute(self, plan: ResolvedSpec, context: StepContext, materials: dict | None = None, *,
                retarget: dict | None = None, rig_animation: dict | None = None) -> BlenderResult:
        spec = plan.spec
        if not isinstance(spec, (TowerSpec, TowerStateSpec, RigSpec, PropSpec, RetargetSpec, RigAnimationSpec, AuthoredClipSpec)):
            raise ArtelvynError("INVALID_SPEC", "Expected a Blender asset specification")
        if self.executable is None:
            raise ArtelvynError("PROVIDER_NOT_READY", "Set the Blender executable in settings.json")
        context.check()
        scripts = Path(__file__).with_name("resources")
        tower_runner = scripts / "blender_tower.py"
        rig_runner = scripts / "blender_rig.py"
        if isinstance(spec, RigSpec):
            runner, dependencies = rig_runner, (tower_runner,)
        elif isinstance(spec, PropSpec):
            runner, dependencies = scripts / "blender_prop.py", (tower_runner, rig_runner)
        elif isinstance(spec, RetargetSpec):
            if retarget is None:
                raise ArtelvynError("INVALID_RIG", "Retargeting needs staged source and target rigs")
            runner, dependencies = scripts / "blender_retarget.py", (tower_runner, rig_runner)
        elif isinstance(spec, (RigAnimationSpec, AuthoredClipSpec)):
            if rig_animation is None:
                raise ArtelvynError("INVALID_RIG", "The sprite clip needs a staged rig")
            clip_runner = scripts / "blender_sprite_clip.py"
            authored_runner = scripts / "blender_authored_clip.py"
            if isinstance(spec, AuthoredRetargetSpec):
                runner, dependencies = scripts / "blender_authored_retarget.py", (tower_runner, rig_runner, clip_runner, authored_runner)
            elif isinstance(spec, AuthoredRigAnimationSpec):
                runner, dependencies = authored_runner, (tower_runner, rig_runner, clip_runner)
            else:
                runner, dependencies = clip_runner, (tower_runner, rig_runner)
        else:
            runner, dependencies = tower_runner, ()
        hashes = {item.name: sha256_file(item) for item in (runner, *dependencies)}
        runner_hash = digest(encode(hashes)) if dependencies else hashes[runner.name]
        request = context.directory / "blender-request.json"
        payload = {"seed": plan.seed, "palette": plan.art.palette}
        if isinstance(spec, RetargetSpec):
            payload.update(retarget)
        elif isinstance(spec, (RigAnimationSpec, AuthoredClipSpec)):
            payload.update(rig_animation)
        elif isinstance(spec, TowerStateSpec):
            state = plan.tower_state_inputs
            if state is None:
                raise ArtelvynError("INVALID_SPEC", "A tower state needs its resolved watchtower layout")
            payload.update(shape=state.geometry.model_dump(mode="json"), state=state.state)
        else:
            payload["shape"] = spec.geometry.model_dump(mode="json")
        if materials:
            payload["materials"] = materials
        atomic_write(request, encode(payload))
        self._run_script(runner, request, context)
        receipt = json.loads((context.directory / "blender-result.json").read_bytes())
        return BlenderResult(receipt["version"], receipt["triangles"], runner_hash, receipt["pivots"],
                             receipt["pixels_per_unit"], receipt.get("pose_guides", {}))

    def package_reconstruction(self, spec: ImageMeshSpec, triangles: int, context: StepContext) -> tuple[bytes, dict[str, str]]:
        runner = Path(__file__).with_name("resources") / "blender_reconstructed_mesh.py"
        request = context.directory / "blender-reconstruction-request.json"
        atomic_write(request, encode({"asset_id": spec.asset_id, "triangles": triangles, "texture_px": spec.texture_px}))
        self._run_script(runner, request, context)
        output = context.directory / "reconstruction.blend"
        if not output.is_file() or not 12 < output.stat().st_size <= 128 * 1024**2:
            raise ArtelvynError("INVALID_BLEND", "Expected an editable Blender scene within 128 MiB")
        scene = output.read_bytes()
        if not scene.startswith(b"BLENDER"):
            raise ArtelvynError("INVALID_BLEND", "The editable scene is missing its Blender file header")
        info = json.loads((context.directory / "blender-reconstruction-result.json").read_bytes())
        return scene, {"blender_version": str(info["blender_version"]), "blender_runner_sha256": sha256_file(runner)}

    def _run_script(self, runner: Path, request: Path, context: StepContext) -> None:
        if self.executable is None:
            raise ArtelvynError("PROVIDER_NOT_READY", "Set the Blender executable in settings.json")
        context.check()
        command = [str(self.executable), "--background", "--factory-startup", "--disable-autoexec",
                   "--threads", "4", "--python-exit-code", "1", "--python", str(runner), "--", str(request)]
        environment = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "PATH") if key in os.environ}
        for key in ("TMP", "TEMP", "TMPDIR", "BLENDER_USER_RESOURCES"):
            environment[key] = str(context.directory)
        log_path = context.directory / "blender.log"
        returncode = run_local_provider(command, context, "Blender", environment, log_path)
        if returncode != 0:
            with log_path.open("rb") as log:
                log.seek(max(0, log_path.stat().st_size - 1800))
                message = log.read().decode("utf-8", errors="replace").strip()
            raise ArtelvynError("PROVIDER_FAILED", f"Blender exited with code {returncode}. {message}")
