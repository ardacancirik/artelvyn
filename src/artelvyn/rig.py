from __future__ import annotations

from pathlib import Path

from .domain import LOOPING_RIG_CLIPS
from .errors import ArtelvynError
from .pixels import validate_glb


def rig_metadata(path: Path, expected_clips: tuple[str, ...], triangles: int) -> dict:
    document = validate_glb(path)
    try:
        skin, = document["skins"]
        nodes = document["nodes"]
        joints = [nodes[index]["name"] for index in skin["joints"]]
        essential = {"hips", "spine", "head", "hand.L", "hand.R", "foot.L", "foot.R"}
        if not essential <= set(joints) or len(joints) != len(set(joints)):
            raise ValueError("The humanoid skeleton is incomplete")
        meshes = [document["meshes"][node["mesh"]] for node in nodes if node.get("skin") == 0]
        if not meshes or any({"JOINTS_0", "WEIGHTS_0"} - primitive["attributes"].keys()
                             for mesh in meshes for primitive in mesh["primitives"]):
            raise ValueError("The character mesh is missing skin weights")
        clips = {animation["name"]: animation for animation in document["animations"]}
        if set(clips) != set(expected_clips) or len(clips) != len(document["animations"]):
            raise ValueError("The exported clips do not match the requested animation names")
        metadata = []
        for name in expected_clips:
            clip = clips[name]
            channels = [channel for channel in clip["channels"] if channel["target"].get("node") in skin["joints"]]
            if not channels:
                raise ValueError(f"Clip {name} has no skeletal animation channels")
            accessors = [document["accessors"][clip["samplers"][channel["sampler"]]["input"]] for channel in channels]
            start = min(accessor["min"][0] for accessor in accessors)
            end = max(accessor["max"][0] for accessor in accessors)
            if not 0 <= start < end:
                raise ValueError(f"Clip {name} has an empty or invalid timeline")
            metadata.append({"name": name, "duration_ms": round((end - start) * 1000), "loop": name in LOOPING_RIG_CLIPS})
    except (KeyError, TypeError, IndexError, ValueError) as exc:
        raise ArtelvynError("INVALID_RIG", f"The character GLB failed validation. {exc}") from exc
    return {"schema_version": "1.0.0", "joints": joints, "triangles": triangles, "clips": metadata}
