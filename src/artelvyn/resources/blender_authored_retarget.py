# SPDX-License-Identifier: GPL-3.0-or-later
"""Bake mapped joint rotations onto the target armature and render the result."""

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Quaternion, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_authored_clip import bind_action, clear_scene, import_rig, render_clip


def mapped_ancestor(bone, names):
    parent = bone.parent
    while parent is not None:
        if parent.name in names:
            return parent.name
        parent = parent.parent
    return None


def pose_matrix(bone, basis, poses):
    if bone.parent is None:
        return bone.bone.convert_local_to_pose(basis, bone.bone.matrix_local)
    return bone.bone.convert_local_to_pose(basis, bone.bone.matrix_local, parent_matrix=poses[bone.parent.name],
                                          parent_matrix_local=bone.parent.bone.matrix_local)


def skeleton_root(bone):
    while bone.parent is not None:
        bone = bone.parent
    return bone


def limb_chain(source, target, source_effector, request):
    """Pair a target two-bone chain with its source counterpart and record rest positions in world space."""
    effector = target.pose.bones[request["effector"]]
    original = source.pose.bones[source_effector]
    chains = []
    for bone in (effector, original):
        lower = bone.parent
        upper = lower.parent if lower is not None else None
        if upper is None:
            raise ValueError(f"Limb effector {bone.name} needs a parent and grandparent joint to bend")
        chains.append((upper, lower))
    (upper, lower), (source_upper, source_lower) = chains

    def length(rig, first, second, third):
        world = rig.matrix_world
        points = [world @ item.bone.head_local for item in (first, second, third)]
        return (points[1] - points[0]).length + (points[2] - points[1]).length

    source_length = length(source, source_upper, source_lower, original)
    if source_length <= 1e-6:
        raise ValueError(f"The source limb ending at {original.name} has no length")
    source_root, target_root = skeleton_root(original), skeleton_root(effector)
    return {
        "upper": upper.name, "lower": lower.name, "effector": effector.name, "floor": request.get("floor", True),
        "source_effector": original, "source_root": source_root, "target_root": target_root.name,
        "scale": length(target, upper, lower, effector) / source_length,
        "source_offset": source.matrix_world @ original.bone.head_local - source.matrix_world @ source_root.bone.head_local,
        "target_rest": target.matrix_world @ effector.bone.head_local,
        "target_offset": target.matrix_world @ effector.bone.head_local - target.matrix_world @ target_root.bone.head_local,
        "bend": None,
    }


def limb_goal(limb, source_world, target_world, poses):
    """Follow the source effector relative to its skeleton root, scaled to the target limb, in target armature space."""
    current = source_world @ limb["source_effector"].head - source_world @ limb["source_root"].head
    goal = target_world @ poses[limb["target_root"]].translation + limb["target_offset"]
    goal += (current - limb["source_offset"]) * limb["scale"]
    if limb["floor"]:
        goal.z = max(goal.z, limb["target_rest"].z)
    return target_world.inverted() @ goal


def reach_limb(limb, goal, basis, poses, solve_poses, bones, still):
    """Bend the chain analytically toward the goal, keeping the bend on the side of the incoming pose."""
    upper, lower, effector = limb["upper"], limb["lower"], limb["effector"]
    a, b, c = (poses[name].translation.copy() for name in (upper, lower, effector))
    held = poses[effector].to_quaternion()
    first, second = (b - a).length, (c - b).length
    reach = goal - a
    if reach.length < 1e-6 or first < 1e-6 or second < 1e-6:
        return 0.0
    distance = min(max(reach.length, abs(first - second) + 1e-5), first + second - 1e-5)
    direction = reach.normalized()
    side = (b - a) - direction * (b - a).dot(direction)
    if side.length < 1e-5:
        side = limb["bend"] if limb["bend"] is not None else poses[lower].to_3x3().col[2]
        side = side - direction * side.dot(direction)
    if side.length < 1e-6:
        side = direction.orthogonal()
    side.normalize()
    limb["bend"] = side.copy()
    cosine = (first * first + distance * distance - second * second) / (2 * first * distance)
    knee = a + (direction * cosine + side * math.sqrt(max(0.0, 1 - cosine * cosine))) * first
    end = a + direction * distance

    for name, pivot, target_point, moving in ((upper, a, knee, lower), (lower, None, end, effector)):
        if pivot is None:
            pivot = poses[name].translation
        turn = (poses[moving].translation - pivot).rotation_difference(target_point - pivot)
        desired = turn @ poses[name].to_quaternion()
        neutral = pose_matrix(bones[name], still, poses).to_quaternion()
        location = basis.get(name, (Vector((0, 0, 0)), None))[0]
        basis[name] = (location, (neutral.inverted() @ desired).normalized())
        poses.clear()
        poses.update(solve_poses(basis))
    # Keep the effector's incoming orientation so a planted foot stays flat while the knee bends.
    neutral = pose_matrix(bones[effector], still, poses).to_quaternion()
    basis[effector] = (basis.get(effector, (Vector((0, 0, 0)), None))[0], (neutral.inverted() @ held).normalized())
    poses.clear()
    poses.update(solve_poses(basis))
    return max(0.0, (goal - poses[effector].translation).length)


def bake(source, target, incoming, request):
    source_bones, target_bones = source.pose.bones, target.pose.bones
    mapping = request["joint_map"]
    inverse = {new: original for original, new in mapping.items()}
    if any(name not in source_bones for name in mapping) or any(name not in target_bones for name in inverse):
        raise ValueError("A mapped joint was renamed during Blender import")
    for original, new in mapping.items():
        source_parent = mapped_ancestor(source_bones[original], mapping)
        target_parent = mapped_ancestor(target_bones[new], inverse)
        if mapping.get(source_parent) != target_parent:
            raise ValueError(f"Mapped ancestry differs for {original} and {new}. Map the corresponding parent chains.")

    root = request.get("root_motion")
    if root is not None:
        root_source = source_bones[root["joint"]]
        root_target = target_bones[mapping[root["joint"]]]
        if root_source.parent is not None or root_target.parent is not None:
            raise ValueError("Root motion requires a root joint on both rigs")
        root_axes = (target.matrix_world @ root_target.bone.matrix_local).to_3x3().inverted()
        root_axes = (root_axes @ source.matrix_world.to_3x3()) * root["scale"]

    bind_action(source, incoming)
    scene = bpy.context.scene
    first, last = incoming.frame_range
    if last <= first:
        raise ValueError("The source action has no usable animation timeline")
    source_world = source.matrix_world.copy()
    target_world = target.matrix_world.copy()
    target_axes = target_world.to_quaternion().inverted()
    source_rest_inverse = {name: (source_world @ source_bones[name].bone.matrix_local).to_quaternion().inverted() for name in mapping}
    target_rest = {name: (target_world @ target_bones[name].bone.matrix_local).to_quaternion() for name in inverse}
    ordered = sorted(target_bones, key=lambda bone: len(bone.parent_recursive))

    duration = request["duration_ms"]
    intervals = math.ceil(duration * request["sample_fps"] / 1000)
    scene.render.fps = 60
    scene.render.fps_base = duration * 60 / (intervals * 1000)
    target.animation_data_create()
    target.animation_data.use_nla = False
    still = Matrix.Identity(4)
    limbs = [limb_chain(source, target, inverse[item["effector"]], item) for item in request.get("limbs", [])]
    keyed = set(inverse) | {name for limb in limbs for name in (limb["upper"], limb["lower"])}
    previous, worst = {}, 0.0

    def solve_poses(basis):
        poses = {}
        for bone in ordered:
            location, rotation = basis.get(bone.name, (None, None))
            local = still if rotation is None else Matrix.LocRotScale(location, rotation, None)
            poses[bone.name] = pose_matrix(bone, local, poses)
        return poses

    for sample in range(intervals + 1):
        position = first + (last - first) * sample / intervals
        frame = math.floor(position)
        scene.frame_set(frame, subframe=position - frame)
        poses, basis = {}, {}
        for bone in ordered:
            name = bone.name
            source_name = inverse.get(name)
            if source_name is None:
                poses[name] = pose_matrix(bone, still, poses)
                continue
            source_pose = (source_world @ source_bones[source_name].matrix).to_quaternion()
            desired = target_axes @ source_pose @ source_rest_inverse[source_name] @ target_rest[name]
            neutral = pose_matrix(bone, still, poses).to_quaternion()
            rotation = (neutral.inverted() @ desired).normalized()
            location = Vector((0, 0, 0))
            if root is not None and source_name == root["joint"]:
                location = root_axes @ (root_source.matrix.translation - root_source.bone.matrix_local.translation)
            basis[name] = (location, rotation)
            poses[name] = pose_matrix(bone, Matrix.LocRotScale(location, rotation, None), poses)

        for limb in limbs:
            goal = limb_goal(limb, source_world, target_world, poses)
            worst = max(worst, reach_limb(limb, goal, basis, poses, solve_poses, target_bones, still))
            poses = solve_poses(basis)

        for name in keyed:
            bone = target_bones[name]
            location, rotation = basis.get(name, (Vector((0, 0, 0)), Quaternion()))
            if name in previous and rotation.dot(previous[name]) < 0:
                rotation.negate()
            previous[name] = rotation
            if root is not None and name == mapping[root["joint"]]:
                bone.location = location
                bone.keyframe_insert(data_path="location", frame=sample + 1, group=name)
            bone.rotation_mode = "QUATERNION"
            bone.rotation_quaternion = rotation
            bone.keyframe_insert(data_path="rotation_quaternion", frame=sample + 1, group=name)
    if limbs:
        print(f"Artelvyn limb constraints: largest unreachable distance {worst:.4f} m", flush=True)

    action = target.animation_data.action
    action.name = "Retargeted clip"
    action.use_fake_user = True
    channelbag = action.layers[0].strips[0].channelbag(action.slots[0])
    for curve in channelbag.fcurves:
        for key in curve.keyframe_points:
            key.interpolation = "LINEAR"
    scene.frame_start = 1
    scene.frame_end = intervals + 1
    scene.frame_set(1)
    return action


def export_character(path, rig, objects, meshes):
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        obj.select_set(obj.type in {"EMPTY", "MESH", "ARMATURE"})
    bpy.context.view_layer.objects.active = rig
    parents = []
    for mesh in meshes:
        if mesh.parent is not None and any(mod.type == "ARMATURE" and mod.object == rig for mod in mesh.modifiers):
            parents.append((mesh, mesh.parent, mesh.parent_type, mesh.parent_bone,
                            mesh.matrix_parent_inverse.copy(), mesh.matrix_basis.copy()))
            world = mesh.matrix_world.copy()
            mesh.parent = None
            mesh.matrix_world = world
    render = bpy.context.scene.render
    time_base = render.fps_base
    # The Blender 5.2 glTF exporter multiplies FPS by fps_base when it writes timestamps.
    render.fps_base = 1 / time_base
    try:
        bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True, export_animations=True,
                                  export_animation_mode="ACTIONS", export_anim_slide_to_zero=True, export_skins=True)
    finally:
        render.fps_base = time_base
        for mesh, parent, kind, bone, inverse, basis in parents:
            mesh.parent = parent
            mesh.parent_type = kind
            mesh.parent_bone = bone
            mesh.matrix_parent_inverse = inverse
            mesh.matrix_basis = basis
        bpy.context.view_layer.update()


def main(request_path):
    request = json.loads(request_path.read_text(encoding="utf-8"))
    output = request_path.parent
    clear_scene()
    source, _, source_objects, actions = import_rig(output / "authored-source.glb")
    target, meshes, objects, target_actions = import_rig(output / "authored-target.glb")
    if len(actions) != 1 or len(actions[0].slots) != 1 or target_actions:
        raise ValueError("Expected one source action and a target in its bind pose")
    action = bake(source, target, actions[0], request)
    for obj in source_objects:
        bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.actions.remove(actions[0])
    export_character(output / "character.glb", target, objects, meshes)
    render_clip(request, output, target, meshes, action)
    bpy.context.scene.frame_set(1)
    bpy.context.scene.render.filepath = "//preview.png"
    bpy.ops.wm.save_as_mainfile(filepath=str(output / "character.blend"))


if __name__ == "__main__":
    main(Path(sys.argv[sys.argv.index("--") + 1]).resolve(strict=True))
