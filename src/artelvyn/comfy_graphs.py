"""Owner-authored ComfyUI graph templates for the local image recipes.

A template is a ComfyUI API-format graph whose values may be whole-string placeholders such as ``"{{seed}}"``.
Model selectors must be placeholders, so every weight a job uses is still hash-checked against the recipe.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .config import GraphTemplate
from .errors import ArtelvynError
from .storage import atomic_write, digest, exclusive_lock, safe_path

PLACEHOLDERS = frozenset({"positive", "negative", "seed", "width", "height", "steps", "cfg", "denoise", "checkpoint",
                          "lora", "lora_strength", "reference", "pose_guide", "controlnet", "pose_strength"})
REQUIRED = frozenset({"positive", "seed"})
MODEL_SLOT = re.compile(r"model\.[a-z0-9][a-z0-9-]{0,47}")
POSE = frozenset({"pose_guide", "controlnet", "pose_strength"})
OUTPUT_CLASSES = frozenset({"PreviewImage", "SaveImage"})
# Inputs that select a weight file on the ComfyUI host. They must come from the hash-checked recipe.
MODEL_INPUTS = frozenset({"ckpt_name", "lora_name", "control_net_name", "vae_name", "unet_name", "clip_name", "clip_name1",
                          "clip_name2", "clip_name3", "model_name", "upscale_model", "style_model_name", "gligen_name",
                          "hypernetwork_name", "ipadapter_file", "clip_vision"})
PATTERN = re.compile(r"\{\{([a-z_]+(?:\.[a-z0-9-]+)?)\}\}")
NODE_ID = re.compile(r"[A-Za-z0-9_:.-]{1,64}")
MAX_BYTES = 1024 * 1024


def _placeholder(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    match = PATTERN.fullmatch(value)
    if match is None:
        if "{{" in value:
            raise ArtelvynError("INVALID_GRAPH", "Placeholders must fill an entire input value, such as \"{{seed}}\"")
        return None
    if match.group(1) not in PLACEHOLDERS and not MODEL_SLOT.fullmatch(match.group(1)):
        raise ArtelvynError("INVALID_GRAPH", f"Unknown placeholder {match.group(1)}")
    return match.group(1)


def check_template(data: bytes, output_node: str) -> tuple[dict, GraphTemplate]:
    if len(data) > MAX_BYTES:
        raise ArtelvynError("INVALID_GRAPH", "The graph exceeds 1 MiB")
    try:
        graph = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ArtelvynError("INVALID_GRAPH", "Export the graph with ComfyUI's API format option") from exc
    if not isinstance(graph, dict) or not 1 <= len(graph) <= 256:
        raise ArtelvynError("INVALID_GRAPH", "The API-format graph must be an object with 1–256 nodes")
    used: set[str] = set()
    for node_id, node in graph.items():
        if not NODE_ID.fullmatch(node_id) or not isinstance(node, dict) or set(node) - {"class_type", "inputs", "_meta"}:
            raise ArtelvynError("INVALID_GRAPH", "Export the graph with ComfyUI's API format option")
        if not isinstance(node.get("class_type"), str) or not isinstance(node.get("inputs"), dict):
            raise ArtelvynError("INVALID_GRAPH", f"Node {node_id} needs a class_type and inputs")
        for key, value in node["inputs"].items():
            name = _placeholder(value)
            if isinstance(value, list):
                if len(value) != 2 or not isinstance(value[0], str) or value[0] not in graph or not isinstance(value[1], int):
                    raise ArtelvynError("INVALID_GRAPH", f"Node {node_id} links {key} to a missing node")
            elif key in MODEL_INPUTS and name is None:
                raise ArtelvynError("INVALID_GRAPH", f"Node {node_id} must take {key} from a recipe placeholder")
            elif isinstance(value, dict):
                raise ArtelvynError("INVALID_GRAPH", f"Node {node_id} has an unsupported nested value for {key}")
            if name is not None:
                used.add(name)
    if missing := REQUIRED - used:
        raise ArtelvynError("INVALID_GRAPH", "The graph needs " + ", ".join(sorted(missing)) + " placeholders")
    if "checkpoint" not in used and not any(MODEL_SLOT.fullmatch(name) for name in used):
        raise ArtelvynError("INVALID_GRAPH", "The graph needs a checkpoint or model.<slot> placeholder for its weights")
    if used & POSE and not {"pose_guide", "controlnet"} <= used:
        raise ArtelvynError("INVALID_GRAPH", "A pose graph needs pose_guide and controlnet placeholders")
    if "lora_strength" in used and "lora" not in used:
        raise ArtelvynError("INVALID_GRAPH", "The lora_strength placeholder needs a lora placeholder")
    if graph.get(output_node, {}).get("class_type") not in OUTPUT_CLASSES:
        raise ArtelvynError("INVALID_GRAPH", "The output node must be a PreviewImage or SaveImage node in the graph")
    return graph, GraphTemplate(sha256=digest(data), output_node=output_node, placeholders=tuple(sorted(used)))


def graph_path(home: Path, sha256: str) -> Path:
    return safe_path(home, f"comfy-graphs/{sha256}.json")


def store_template(home: Path, data: bytes, output_node: str) -> GraphTemplate:
    _, template = check_template(data, output_node)
    path = graph_path(home, template.sha256)
    with exclusive_lock(home / "models.lock"):
        if not path.is_file():
            atomic_write(path, data)
    return template


def load_template(directory: Path, template: GraphTemplate) -> dict:
    try:
        data = safe_path(directory, f"{template.sha256}.json").read_bytes()
    except FileNotFoundError as exc:
        raise ArtelvynError("MODEL_NOT_READY", "The recipe's registered graph file is missing") from exc
    if digest(data) != template.sha256:
        raise ArtelvynError("INTEGRITY_FAILED", "The registered graph file changed after registration")
    graph, checked = check_template(data, template.output_node)
    if checked != template:
        raise ArtelvynError("INTEGRITY_FAILED", "The registered graph no longer matches its recorded placeholders")
    return graph


def fill_template(graph: dict, values: dict[str, Any]) -> dict:
    def fill(value: Any) -> Any:
        name = _placeholder(value)
        if name is None:
            return value
        if values.get(name) is None:
            raise ArtelvynError("INVALID_SPEC", f"This job does not provide the graph's {name} input")
        return values[name]

    return {node_id: {"class_type": node["class_type"],
                      "inputs": {key: fill(value) for key, value in node["inputs"].items()}}
            for node_id, node in graph.items()}
