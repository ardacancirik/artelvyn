from __future__ import annotations

import json
import math
import struct
from io import BytesIO

import numpy as np
from PIL import Image

from .domain import AuthoredAnimation
from .errors import ArtelvynError


MAX_RIG_BYTES = 32 * 1024**2
JSON_CHUNK = 0x4E4F534A
BIN_CHUNK = 0x004E4942
COMPONENT_BYTES = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}
COMPONENT_COUNTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
SUPPORTED_EXTENSIONS = {"KHR_materials_unlit", "KHR_texture_transform", "KHR_materials_specular",
                        "KHR_materials_emissive_strength", "KHR_materials_ior"}


def _container(data: bytes) -> tuple[dict, memoryview]:
    if not 36 <= len(data) <= MAX_RIG_BYTES:
        raise ValueError("Provide a complete binary glTF file of at most 32 MiB")
    magic, version, length, size, kind = struct.unpack_from("<4sIIII", data)
    offset = 20 + size
    if (magic, version, length, kind) != (b"glTF", 2, len(data), JSON_CHUNK) or size % 4 or offset + 8 > length:
        raise ValueError("Invalid glTF 2.0 container")
    binary_size, binary_kind = struct.unpack_from("<II", data, offset)
    if binary_kind != BIN_CHUNK or binary_size % 4 or offset + 8 + binary_size != length:
        raise ValueError("Use a GLB with one embedded binary data chunk")
    document = json.loads(data[20:offset])
    if not isinstance(document, dict) or document.get("asset", {}).get("version") != "2.0":
        raise ValueError("The GLB needs glTF 2.0 metadata")
    return document, memoryview(data)[offset + 8:]


def _items(record: dict, field: str, limit: int, minimum: int = 0) -> list:
    values = record.get(field, [])
    if not isinstance(values, list) or not minimum <= len(values) <= limit:
        raise ValueError(f"Invalid {field} array or its element count exceeds the limit")
    return values


def _int(value, least: int, most: int) -> int:
    if type(value) is not int or not least <= value <= most:
        raise ValueError("An index, byte range, or element count is outside its valid bounds")
    return value


def _index(items: list, value):
    return items[_int(value, 0, len(items) - 1)]


def _check_embedded_data(document: dict, binary: memoryview):
    pending = [document]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            if "uri" in item:
                raise ValueError("Embed all geometry and images in the GLB")
            if set(item.get("extensions", {})) - SUPPORTED_EXTENSIONS:
                raise ValueError("The GLB declares an unsupported extension")
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, float) and not math.isfinite(item):
            raise ValueError("GLB metadata must use finite values")
    for key in ("extensionsUsed", "extensionsRequired"):
        if set(_items(document, key, 16)) - SUPPORTED_EXTENSIONS:
            raise ValueError("The GLB declares an unsupported extension")

    buffer, = _items(document, "buffers", 1, 1)
    length = _int(buffer["byteLength"], max(1, len(binary) - 3), len(binary))
    views = []
    for view in _items(document, "bufferViews", 8192, 1):
        _int(view["buffer"], 0, 0)
        offset = _int(view.get("byteOffset", 0), 0, length - 1)
        size = _int(view["byteLength"], 1, length - offset)
        stride = _int(view["byteStride"], 4, 252) if "byteStride" in view else None
        views.append((offset, size, stride))
    pixels = 0
    for image in _items(document, "images", 32):
        media = image["mimeType"]
        if media not in ("image/png", "image/jpeg"):
            raise ValueError("Use embedded PNG or JPEG textures")
        offset, size, _ = _index(views, image["bufferView"])
        with Image.open(BytesIO(binary[offset:offset + size]), formats=["PNG" if media == "image/png" else "JPEG"]) as texture:
            pixels += texture.width * texture.height
            if max(texture.size) > 4096 or pixels > 16 * 1024**2:
                raise ValueError("Embedded textures exceed the decoded pixel budget")
            texture.verify()

    accessors = _items(document, "accessors", 8192, 1)
    ranges = []
    for accessor in accessors:
        if "sparse" in accessor:
            raise ValueError("Export the GLB with dense mesh and animation data")
        offset, length, stride = _index(views, accessor["bufferView"])
        component_bytes = COMPONENT_BYTES[accessor["componentType"]]
        element_bytes = component_bytes * COMPONENT_COUNTS[accessor["type"]]
        stride = stride or element_bytes
        relative = _int(accessor.get("byteOffset", 0), 0, length - 1)
        count = _int(accessor["count"], 1, 750_000)
        if stride < element_bytes or relative + stride * (count - 1) + element_bytes > length:
            raise ValueError("Accessor data exceeds its embedded buffer view")
        ranges.append((offset + relative, stride))
    return accessors, ranges


def _check_meshes(document: dict, accessors: list) -> dict[int, str]:
    nodes = _items(document, "nodes", 512, 1)
    skin, = _items(document, "skins", 1, 1)
    scenes = _items(document, "scenes", 1, 1)
    _int(document.get("scene", 0), 0, 0)
    pending = list(_items(scenes[0], "nodes", 512, 1))
    visited = set()
    while pending:
        index = pending.pop()
        node = _index(nodes, index)
        if index in visited:
            raise ValueError("The scene must have a single parent for each node and no hierarchy cycles")
        visited.add(index)
        pending.extend(_items(node, "children", 512))
    if len(visited) != len(nodes):
        raise ValueError("Place all nodes in the exported scene")
    joint_indices = _items(skin, "joints", 256, 1)
    joints = {index: _index(nodes, index)["name"] for index in joint_indices}
    if (len(joints) != len(joint_indices) or not joints.keys() <= visited or len(joints.values()) != len(set(joints.values())) or
            any(not isinstance(name, str) or not 1 <= len(name.encode("utf-8")) <= 63 or "\0" in name for name in joints.values())):
        raise ValueError("The skin needs unique, named joints in the exported scene")
    if "inverseBindMatrices" in skin:
        accessor = _index(accessors, skin["inverseBindMatrices"])
        if (accessor["type"], accessor["componentType"], accessor["count"]) != ("MAT4", 5126, len(joints)):
            raise ValueError("The inverse bind matrices must match the skin joints")

    meshes = _items(document, "meshes", 128, 1)
    skinned = False
    vertices = 0
    corners = 0
    for index in visited:
        node = nodes[index]
        if "mesh" not in node:
            continue
        if "skin" in node:
            _int(node["skin"], 0, 0)
            skinned = True
        mesh = _index(meshes, node["mesh"])
        for primitive in _items(mesh, "primitives", 128, 1):
            attrs = primitive["attributes"]
            position = _index(accessors, attrs["POSITION"])
            if (position["type"], position["componentType"]) != ("VEC3", 5126) or primitive.get("mode", 4) != 4:
                raise ValueError("Export the rig as a floating-point triangle mesh")
            if "skin" in node and not {"JOINTS_0", "WEIGHTS_0"} <= attrs.keys():
                raise ValueError("A skinned mesh needs joint indices and weights")
            vertices += position["count"]
            indices = _index(accessors, primitive["indices"])["count"] if "indices" in primitive else position["count"]
            corners += indices
            if vertices > 250_000 or corners > 750_000:
                raise ValueError("The rig exceeds 250,000 vertices or 250,000 triangles")
    if not skinned:
        raise ValueError("The scene needs a mesh bound to the skin")
    return joints


def inspect_authored_rig(data: bytes) -> tuple[tuple[str, ...], tuple[AuthoredAnimation, ...]]:
    try:
        document, binary = _container(data)
        accessors, ranges = _check_embedded_data(document, binary)
        joints = _check_meshes(document, accessors)
        animations = []
        sampled = {}
        checked_output = set()
        channels_remaining = 2048
        for index, animation in enumerate(_items(document, "animations", 64)):
            samplers = _items(animation, "samplers", 512, 1)
            channels = _items(animation, "channels", min(512, channels_remaining), 1)
            channels_remaining -= len(channels)
            starts, ends, targets = [], [], set()
            for channel in channels:
                node, path = channel["target"]["node"], channel["target"]["path"]
                if type(node) is not int or node not in joints or path not in ("translation", "rotation", "scale") or (node, path) in targets:
                    raise ValueError("An animation needs unique translation, rotation or scale tracks on joints")
                targets.add((node, path))
                sampler = _index(samplers, channel["sampler"])
                input_id = sampler["input"]
                incoming = _index(accessors, input_id)
                output_id = sampler["output"]
                output = _index(accessors, output_id)
                count = _int(incoming["count"], 1, 4096)
                mode = sampler.get("interpolation", "LINEAR")
                factor = 3 if mode == "CUBICSPLINE" else 1
                if ((incoming["type"], incoming["componentType"]) != ("SCALAR", 5126) or
                        mode not in ("LINEAR", "STEP", "CUBICSPLINE") or
                        (output["type"], output["componentType"], output["count"]) !=
                        ("VEC4" if path == "rotation" else "VEC3", 5126, count * factor)):
                    raise ValueError("An animation sampler has invalid timing or values")
                if input_id not in sampled:
                    offset, stride = ranges[input_id]
                    values = np.ndarray((count,), dtype="<f4", buffer=binary, offset=offset, strides=(stride,))
                    if not np.isfinite(values).all() or not 0 <= values[0] <= values[-1] <= 60 or np.any(values[1:] <= values[:-1]):
                        raise ValueError("Animation timestamps must strictly increase and stay within 60 seconds")
                    sampled[input_id] = float(values[0]), float(values[-1])
                if output_id not in checked_output:
                    offset, stride = ranges[output_id]
                    values = np.ndarray((output["count"], COMPONENT_COUNTS[output["type"]]), dtype="<f4",
                                        buffer=binary, offset=offset, strides=(stride, 4))
                    if not np.isfinite(values).all():
                        raise ValueError("Animation values must be finite")
                    checked_output.add(output_id)
                start, end = sampled[input_id]
                starts.append(start)
                ends.append(end)
            duration = round(1000 * (max(ends) - min(starts)))
            name = animation.get("name", "")
            if duration < 1 or not isinstance(name, str):
                raise ValueError("Each animation needs a valid name and positive duration")
            animations.append(AuthoredAnimation(index=index, name=name[:160] or f"Animation {index + 1}", duration_ms=duration))
        return tuple(joints.values()), tuple(animations)
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, OSError, RecursionError, Image.DecompressionBombError) as exc:
        raise ArtelvynError("INVALID_RIG", f"The authored GLB could not be registered. {exc}") from exc


def isolate_animation(data: bytes, index: int | None) -> bytes:
    """Stage the selected action, or the target rig in its rest pose."""
    document, binary = _container(data)
    if index is None:
        document.pop("animations", None)
    else:
        animation = document["animations"][index]
        animation["name"] = "Artelvyn imported clip"
        document["animations"] = [animation]
    content = json.dumps(document, separators=(",", ":"), ensure_ascii=True).encode()
    content += b" " * (-len(content) % 4)
    return (struct.pack("<4sIIII", b"glTF", 2, 28 + len(content) + len(binary), len(content), JSON_CHUNK) + content +
            struct.pack("<II", len(binary), BIN_CHUNK) + binary.tobytes())
