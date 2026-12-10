# SPDX-License-Identifier: GPL-3.0-or-later
"""Render the selected animation from a self-contained authored rig."""

import json
import math
import sys
from pathlib import Path

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_rig import VIEWS
from blender_sprite_clip import sample_attachments
from blender_tower import add_area, aim


def bounds_corners(meshes):
    graph = bpy.context.evaluated_depsgraph_get()
    for obj in meshes:
        evaluated = obj.evaluated_get(graph)
        for corner in evaluated.bound_box:
            yield evaluated.matrix_world @ Vector(corner)


def setup_view(scene, request, center, extent):
    camera_data = bpy.data.cameras.new("Orthographic camera")
    camera = bpy.data.objects.new("Orthographic camera", camera_data)
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera_data.type = "ORTHO"
    camera_data.ortho_scale = max(extent * request["frame_padding"], request["sprite_px"] / 4096)
    camera_data.clip_start = max(0.001, extent * 0.01)
    camera_data.clip_end = max(1.0, extent * 10)
    angle = VIEWS.index(request["direction"]) * math.tau / len(VIEWS)
    camera.location = center + extent * Vector((-2.4 * math.sin(angle), 2.4 * math.cos(angle), 0.49))
    aim(camera, center)
    add_area("Key", center + extent * Vector((-1, -1, 1.1)), 49 * extent**2, extent * 0.7, center)
    add_area("Fill", center + extent * Vector((1, -0.5, 0.85)), 18 * extent**2, extent, center)
    add_area("Rim", center + extent * Vector((0.25, 1, 0.8)), 25 * extent**2, extent * 0.6, center)
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 8
    scene.cycles.use_denoising = True
    scene.cycles.seed = request["seed"] % 2_147_483_647
    scene.render.resolution_x = scene.render.resolution_y = request["sprite_px"] * 2
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.film_transparent = True
    scene.view_settings.view_transform = "Standard"
    bpy.context.view_layer.update()


def clear_scene():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)


def import_rig(path):
    scene = bpy.context.scene
    prior_objects, prior_actions = set(scene.objects), set(bpy.data.actions)
    bpy.ops.import_scene.gltf(filepath=str(path), disable_bone_shape=True, import_scene_extras=False)
    objects = [obj for obj in scene.objects if obj not in prior_objects]
    rigs = [obj for obj in objects if obj.type == "ARMATURE"]
    meshes = [obj for obj in objects if obj.type == "MESH" and not obj.hide_render]
    actions = [action for action in bpy.data.actions if action not in prior_actions]
    if (len(rigs) != 1 or not meshes or
            not any(modifier.type == "ARMATURE" and modifier.object == rigs[0] for obj in meshes for modifier in obj.modifiers)):
        raise ValueError("The import must produce one armature and a skinned mesh")
    return rigs[0], meshes, objects, actions


def bind_action(rig, action):
    rig.animation_data_create()
    rig.animation_data.use_nla = False
    rig.animation_data.action = action
    rig.animation_data.action_slot = action.slots[0]


def render_clip(request, output, rig, meshes, action):
    scene = bpy.context.scene
    attachments = {name: (value["joint"], value["endpoint"]) for name, value in request["attachments"].items()}
    if any(bone not in rig.pose.bones for bone, _ in attachments.values()):
        raise ValueError("An attachment joint was renamed during Blender import")

    rig.data.pose_position = "REST"
    bpy.context.view_layer.update()
    corners = tuple(bounds_corners(meshes))
    minimum = Vector(tuple(min(point[axis] for point in corners) for axis in range(3)))
    maximum = Vector(tuple(max(point[axis] for point in corners) for axis in range(3)))
    center = (minimum + maximum) / 2
    extent = (maximum - minimum).length
    if not 0.01 <= extent <= 1000 or not all(math.isfinite(value) and abs(value) <= 100_000 for value in center):
        raise ValueError("The authored rig needs finite bounds between 0.01 and 1,000 metres")
    setup_view(scene, request, center, extent)
    ground = world_to_camera_view(scene, scene.camera, Vector((center.x, center.y, minimum.z)))
    size = request["sprite_px"]
    pivot = (round(size * ground.x, 6), round(size * (1 - ground.y), 6))
    cel = {"width": size, "height": size, "pivot_x": pivot[0], "pivot_y": pivot[1],
           "pixels_per_unit": size / scene.camera.data.ortho_scale, "direction": request["direction"]}

    rig.data.pose_position = "POSE"
    bind_action(rig, action)
    first, last = action.frame_range
    if last <= first:
        raise ValueError("The imported action has no usable animation timeline")
    attachment_frames = []
    for index, point_ms in enumerate(request["sample_ms"]):
        position = first + (last - first) * point_ms / request["duration_ms"]
        frame = math.floor(position)
        scene.frame_set(frame, subframe=position - frame)
        name = f"frame-{index:03d}"
        for corner in bounds_corners(meshes):
            point = world_to_camera_view(scene, scene.camera, corner)
            if not (0 <= point.x <= 1 and 0 <= point.y <= 1 and point.z > 0):
                raise ValueError(f"The rig leaves the canvas at {name}. Increase frame_padding.")
        if attachments:
            attachment_frames.append(sample_attachments(scene, rig, cel, name, request["frame_starts_ms"][index], attachments))
        scene.render.filepath = str(output / f"{name}.png")
        bpy.ops.render.render(write_still=True)

    if attachments:
        (output / "attachments.json").write_text(json.dumps({"cel": cel, "frames": attachment_frames}, allow_nan=False),
                                                 encoding="utf-8")
    triangles = sum(len(face.vertices) - 2 for obj in meshes for face in obj.data.polygons)
    (output / "blender-result.json").write_text(json.dumps({"version": bpy.app.version_string, "triangles": triangles,
        "pivots": {request["direction"]: pivot}, "pixels_per_unit": cel["pixels_per_unit"]}, allow_nan=False), encoding="utf-8")


def main(request_path):
    request = json.loads(request_path.read_text(encoding="utf-8"))
    output = request_path.parent
    clear_scene()
    rig, meshes, _, actions = import_rig(output / "authored-clip.glb")
    if len(actions) != 1 or len(actions[0].slots) != 1:
        raise ValueError("The import must produce one joint animation")
    render_clip(request, output, rig, meshes, actions[0])


if __name__ == "__main__":
    main(Path(sys.argv[sys.argv.index("--") + 1]).resolve(strict=True))
