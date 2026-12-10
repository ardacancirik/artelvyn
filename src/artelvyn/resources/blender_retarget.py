# SPDX-License-Identifier: GPL-3.0-or-later
"""Retarget sampled joint transforms between two Artelvyn template rigs."""

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Matrix

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_rig import render_views, write_pose_guides


def import_rig(path):
    before_objects, before_actions = set(bpy.data.objects), set(bpy.data.actions)
    bpy.ops.import_scene.gltf(filepath=str(path))
    objects = [item for item in bpy.context.scene.objects if item not in before_objects]
    actions = {action.name: action for action in bpy.data.actions if action not in before_actions}
    rigs = [item for item in objects if item.type == "ARMATURE"]
    if len(rigs) != 1:
        raise ValueError("Retargeting requires exactly one armature in each GLB")
    rig = rigs[0]
    rig.animation_data_create()
    rig.animation_data.use_nla = False
    rig.animation_data.action = None
    return rig, objects, actions


def bake(source, target, actions, clips, height_ratio):
    source_bones, target_bones = source.pose.bones, target.pose.bones
    if set(source_bones.keys()) != set(target_bones.keys()):
        raise ValueError("The two rigs have different joint names")
    conversion = {}
    for name in source_bones.keys():
        a, b = source_bones[name], target_bones[name]
        if (a.parent.name if a.parent else None) != (b.parent.name if b.parent else None):
            raise ValueError(f"The parent of {name} differs between rigs")
        conversion[name] = b.bone.matrix_local.to_quaternion().inverted() @ a.bone.matrix_local.to_quaternion()
    baked, intervals = {}, {}
    scene = bpy.context.scene
    for name in clips:
        source_action = actions.get(name)
        if source_action is None or len(source_action.slots) != 1:
            raise ValueError(f"Could not locate one armature action for {name}")
        source.animation_data.action = source_action
        source.animation_data.action_slot = source_action.slots[0]
        target.animation_data.action = None
        first, last = source_action.frame_range
        intervals[name] = max(1, round(last - first))
        previous = {}
        for index in range(intervals[name] + 1):
            animated_frame = first + index * (last - first) / intervals[name]
            whole = math.floor(animated_frame)
            scene.frame_set(whole, subframe=animated_frame - whole)
            for joint, axes in conversion.items():
                source_bone, target_bone = source_bones[joint], target_bones[joint]
                target_bone.rotation_mode = "QUATERNION"
                rotation = axes @ source_bone.matrix_basis.to_quaternion() @ axes.inverted()
                if joint in previous and rotation.dot(previous[joint]) < 0:
                    rotation.negate()
                previous[joint] = rotation.copy()
                target_bone.rotation_quaternion = rotation
                target_bone.keyframe_insert(data_path="rotation_quaternion", frame=index + 1, group=joint)
                if joint in {"root", "hips"}:
                    target_bone.location = (axes @ source_bone.location) * height_ratio
                    target_bone.keyframe_insert(data_path="location", frame=index + 1, group=joint)
        action = target.animation_data.action
        action.name = "Retargeted " + name
        action.use_fake_user = True
        baked[name] = action
    source.animation_data.action = None
    target.animation_data.action = None
    return baked, intervals


def main(request_path):
    request = json.loads(request_path.read_text(encoding="utf-8"))
    shape = request["shape"]
    output = request_path.parent
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    scene = bpy.context.scene
    scene.render.fps = request["fps"]
    scene.render.fps_base = 1
    source, source_objects, source_actions = import_rig(output / "source.glb")
    target, target_objects, _ = import_rig(output / "target.glb")
    actions, intervals = bake(source, target, source_actions, shape["clips"], request["height_ratio"])
    for item in source_objects:
        bpy.data.objects.remove(item, do_unlink=True)
    for action in list(bpy.data.actions):
        if action not in actions.values():
            bpy.data.actions.remove(action)
    for name, action in actions.items():
        action.name = name
    for bone in target.pose.bones:
        bone.matrix_basis = Matrix.Identity(4)
    target.show_in_front = True
    bpy.ops.object.select_all(action="DESELECT")
    meshes = [item for item in target_objects if item.type == "MESH"]
    triangles = sum(len(face.vertices) - 2 for item in meshes for face in item.data.polygons)
    if not meshes or triangles > shape["triangle_limit"]:
        raise ValueError(f"Incompatible target mesh or triangle budget ({triangles})")
    parents = {}
    for item in meshes:
        parents[item] = item.parent
        world = item.matrix_world.copy()
        item.parent = None
        item.matrix_world = world
        item.select_set(True)
    target.select_set(True)
    bpy.context.view_layer.objects.active = target
    bpy.ops.export_scene.gltf(filepath=str(output / "character.glb"), export_format="GLB", use_selection=True,
                              export_animations=True, export_animation_mode="ACTIONS", export_anim_slide_to_zero=True,
                              export_skins=True, export_anim_single_armature=True, export_texcoords=False)
    for item, parent in parents.items():
        world = item.matrix_world.copy()
        item.parent = parent
        item.matrix_world = world
    pivots, pixels_per_unit = render_views(scene, shape, request["seed"], output)
    guides = write_pose_guides(target, scene, shape, output, intervals)
    target.animation_data.action = actions[shape["clips"][0]]
    scene.frame_end = 1 + intervals[shape["clips"][0]]
    scene.frame_set(1)
    bpy.ops.wm.save_as_mainfile(filepath=str(output / "character.blend"))
    (output / "blender-result.json").write_text(json.dumps({"version": bpy.app.version_string, "triangles": triangles,
        "pivots": pivots, "pixels_per_unit": pixels_per_unit, "pose_guides": guides}), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[sys.argv.index("--") + 1]).resolve(strict=True))
