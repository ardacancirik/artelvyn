# SPDX-License-Identifier: GPL-3.0-or-later
"""Render a clip using the approved rig's camera, lighting, and materials."""

import json
import math
import sys
from pathlib import Path

import bpy
from bpy_extras.object_utils import world_to_camera_view

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_rig import set_view


ATTACHMENTS = {
    "left-hand": ("hand.L", "head"), "right-hand": ("hand.R", "head"),
    "head": ("head", "tail"), "chest": ("spine", "tail"), "hips": ("hips", "head"),
    "left-foot": ("foot.L", "head"), "right-foot": ("foot.R", "head"),
}


def project_attachments(scene, rig, cel, attachments=ATTACHMENTS):
    points = {}
    for name, (bone, end) in attachments.items():
        position = rig.matrix_world @ getattr(rig.pose.bones[bone], end)
        projected = world_to_camera_view(scene, scene.camera, position)
        points[name] = [round(projected.x * cel["width"], 6), round((1 - projected.y) * cel["height"], 6)]
    return points


def project_angles(scene, rig, cel, attachments=ATTACHMENTS):
    """Return each joint's head-to-tail direction in frame pixels, in degrees clockwise from +X with Y down."""
    angles = {}
    for name, (bone, _) in attachments.items():
        pose = rig.pose.bones[bone]
        head = world_to_camera_view(scene, scene.camera, rig.matrix_world @ pose.head)
        tail = world_to_camera_view(scene, scene.camera, rig.matrix_world @ pose.tail)
        dx = (tail.x - head.x) * cel["width"]
        dy = (head.y - tail.y) * cel["height"]
        if math.hypot(dx, dy) >= 0.5:
            angles[name] = round(math.degrees(math.atan2(dy, dx)), 4)
    return angles


def sample_attachments(scene, rig, cel, name, start_ms, attachments=ATTACHMENTS):
    frame = {"name": name, "start_ms": start_ms, "points_px": project_attachments(scene, rig, cel, attachments)}
    angles = project_angles(scene, rig, cel, attachments)
    if angles:
        frame["angles_deg"] = angles
    return frame


def main(request_path):
    request = json.loads(request_path.read_text(encoding="utf-8"))
    output = request_path.parent
    bpy.ops.wm.open_mainfile(filepath=str(output / "approved-rig.blend"), load_ui=False, use_scripts=False)
    scene = bpy.context.scene
    rigs = [item for item in scene.objects if item.type == "ARMATURE"]
    action = bpy.data.actions.get(request["clip"])
    if len(rigs) != 1 or action is None or len(action.slots) != 1 or scene.camera is None or scene.camera.type != "CAMERA":
        raise ValueError("The saved scene does not contain one compatible rig, action and camera")
    cel = request["cel"]
    if scene.camera.data.type != "ORTHO":
        raise ValueError("The source rig must use its original orthographic camera")
    rig = rigs[0]
    rig.animation_data_create()
    rig.animation_data.use_nla = False
    rig.animation_data.action = action
    rig.animation_data.action_slot = action.slots[0]
    scene.render.resolution_x = cel["width"] * 2
    scene.render.resolution_y = cel["height"] * 2
    scene.render.resolution_percentage = 100
    scene.cycles.seed = request["seed"] % 2_147_483_647
    set_view(scene.camera, request["height_m"], cel["direction"])
    first, last = action.frame_range
    starts = request.get("frame_starts_ms")
    attachments = []
    for index, point_ms in enumerate(request["sample_ms"]):
        position = first + (last - first) * point_ms / request["duration_ms"]
        whole = math.floor(position)
        scene.frame_set(whole, subframe=position - whole)
        if starts is not None:
            attachments.append(sample_attachments(scene, rig, cel, f"frame-{index:03d}", starts[index]))
        scene.render.filepath = str(output / f"frame-{index:03d}.png")
        bpy.ops.render.render(write_still=True)

    if starts is not None:
        (output / "attachments.json").write_text(json.dumps({"cel": cel, "frames": attachments}, allow_nan=False),
                                                 encoding="utf-8")
    triangles = sum(len(face.vertices) - 2 for item in scene.objects if item.type == "MESH" for face in item.data.polygons)
    (output / "blender-result.json").write_text(json.dumps({
        "version": bpy.app.version_string, "triangles": triangles, "pixels_per_unit": cel["pixels_per_unit"],
        "pivots": {cel["direction"]: [cel["pivot_x"], cel["pivot_y"]]},
    }), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[sys.argv.index("--") + 1]).resolve(strict=True))
