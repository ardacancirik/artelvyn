# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a skinned humanoid template and original animation clips in Blender."""

import json
import math
import sys
from pathlib import Path

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_tower import add_area, aim, block, material


VIEWS = ("n", "ne", "e", "se", "s", "sw", "w", "nw")
BUILD_WIDTH = {"lean": 0.86, "standard": 1.0, "broad": 1.2}
CLIP_INTERVALS = {"idle": 48, "walk": 24, "run": 16, "attack": 20, "hurt": 12, "death": 24,
                  "jump": 20, "block": 12, "cast": 24, "shoot": 24}


def crouch(depth, foot=0.0):
    """Bend both legs with the knees forward and the feet near flat. Depth is the thigh's forward angle."""
    return {f"{bone}.{side}": rotation for side in ("L", "R") for bone, rotation in (
        ("thigh", (-depth, 0.0, 0.0)), ("shin", (depth * 1.85, 0.0, 0.0)), ("foot", (-depth * 0.85 + foot, 0.0, 0.0)))}

# Frame offset, hip height adjustment (fraction of character height), and local joint rotations (radians).
ONE_SHOT_POSES = {
    "attack": (
        (0, 0.0, {}),
        (4, -0.035, {"spine": (-0.16, 0.42, 0.0), "upper_arm.R": (-0.64, 0.0, -0.82),
                     "forearm.R": (1.15, 0.0, 0.0), "thigh.L": (0.24, 0.0, 0.0), "shin.L": (-0.32, 0.0, 0.0)}),
        (8, -0.055, {"spine": (0.24, -0.43, 0.0), "upper_arm.R": (1.29, 0.0, 0.28),
                     "forearm.R": (0.22, 0.0, 0.0), "upper_arm.L": (-0.35, 0.0, 0.0),
                     "thigh.L": (0.38, 0.0, 0.0), "shin.L": (-0.44, 0.0, 0.0), "thigh.R": (-0.24, 0.0, 0.0)}),
        (12, -0.035, {"spine": (0.17, -0.29, 0.0), "upper_arm.R": (0.76, 0.0, 0.45),
                      "forearm.R": (0.45, 0.0, 0.0), "thigh.L": (0.19, 0.0, 0.0)}),
        (20, 0.0, {}),
    ),
    "hurt": (
        (0, 0.0, {}),
        (3, -0.055, {"hips": (-0.15, 0.0, 0.0), "spine": (-0.26, -0.18, 0.0), "head": (-0.23, 0.0, 0.0),
                     "upper_arm.L": (0.36, 0.0, 0.23), "upper_arm.R": (0.46, 0.0, -0.28),
                     "thigh.L": (0.17, 0.0, 0.0), "thigh.R": (0.23, 0.0, 0.0),
                     "shin.L": (-0.33, 0.0, 0.0), "shin.R": (-0.38, 0.0, 0.0)}),
        (7, -0.02, {"spine": (0.14, -0.08, 0.0), "head": (0.13, 0.0, 0.0),
                     "forearm.L": (0.46, 0.0, 0.0), "forearm.R": (0.43, 0.0, 0.0)}),
        (12, 0.0, {}),
    ),
    "death": (
        (0, 0.0, {}),
        (5, -0.05, {"hips": (0.2, 0.0, 0.0), "spine": (0.21, 0.22, 0.0), "head": (0.2, 0.0, 0.0),
                     "thigh.L": (0.3, 0.0, 0.0), "shin.L": (-0.72, 0.0, 0.0), "shin.R": (-0.44, 0.0, 0.0)}),
        (12, -0.075, {"hips": (0.87, 0.0, 0.0), "spine": (0.29, 0.14, 0.0), "head": (-0.18, 0.0, 0.0),
                      "thigh.L": (0.38, 0.0, 0.0), "shin.L": (-0.75, 0.0, 0.0), "shin.R": (-0.38, 0.0, 0.0),
                      "upper_arm.L": (0.61, 0.0, 0.32), "upper_arm.R": (0.43, 0.0, -0.37)}),
        (20, -0.31, {"hips": (1.51, 0.0, 0.0), "spine": (0.04, 0.08, 0.0), "head": (-0.08, 0.0, 0.0),
                      "thigh.L": (0.09, 0.0, 0.0), "shin.L": (-0.18, 0.0, 0.0), "shin.R": (-0.08, 0.0, 0.0),
                      "upper_arm.L": (0.12, 0.0, 0.37), "upper_arm.R": (0.08, 0.0, -0.42)}),
        (24, -0.31, {"hips": (1.51, 0.0, 0.0), "spine": (0.04, 0.08, 0.0), "head": (-0.08, 0.0, 0.0),
                      "thigh.L": (0.09, 0.0, 0.0), "shin.L": (-0.18, 0.0, 0.0), "shin.R": (-0.08, 0.0, 0.0),
                      "upper_arm.L": (0.12, 0.0, 0.37), "upper_arm.R": (0.08, 0.0, -0.42)}),
    ),
    # Anticipation crouch, extension, tucked apex, contact and absorption, all in place.
    "jump": (
        (0, 0.0, {}),
        (4, -0.063, {**crouch(0.6), "spine": (0.26, 0.0, 0.0), "head": (-0.12, 0.0, 0.0),
                     "upper_arm.L": (0.55, 0.0, 0.0), "upper_arm.R": (0.55, 0.0, 0.0),
                     "forearm.L": (-0.2, 0.0, 0.0), "forearm.R": (-0.2, 0.0, 0.0)}),
        (7, 0.035, {**crouch(0.12, 0.45), "spine": (-0.05, 0.0, 0.0),
                   "upper_arm.L": (-1.15, 0.0, -0.12), "upper_arm.R": (-1.15, 0.0, 0.12),
                   "forearm.L": (-0.3, 0.0, 0.0), "forearm.R": (-0.3, 0.0, 0.0)}),
        (10, 0.055, {**crouch(0.75, 0.2), "spine": (0.12, 0.0, 0.0),
                     "upper_arm.L": (-0.85, 0.0, -0.18), "upper_arm.R": (-0.85, 0.0, 0.18),
                     "forearm.L": (-0.45, 0.0, 0.0), "forearm.R": (-0.45, 0.0, 0.0)}),
        (13, 0.02, {**crouch(0.3, -0.1), "spine": (0.06, 0.0, 0.0),
                    "upper_arm.L": (-0.5, 0.0, -0.25), "upper_arm.R": (-0.5, 0.0, 0.25),
                    "forearm.L": (-0.35, 0.0, 0.0), "forearm.R": (-0.35, 0.0, 0.0)}),
        (16, -0.07, {**crouch(0.62), "spine": (0.3, 0.0, 0.0), "head": (-0.15, 0.0, 0.0),
                     "upper_arm.L": (-0.2, 0.0, -0.3), "upper_arm.R": (-0.2, 0.0, 0.3),
                     "forearm.L": (-0.4, 0.0, 0.0), "forearm.R": (-0.4, 0.0, 0.0)}),
        (20, 0.0, {}),
    ),
    # Raise the left forearm across the face, take an impact and recover.
    "block": (
        (0, 0.0, {}),
        (3, -0.03, {"thigh.L": (-0.32, 0.0, 0.0), "shin.L": (0.45, 0.0, 0.0), "foot.L": (-0.13, 0.0, 0.0),
                    "thigh.R": (0.22, 0.0, 0.0), "shin.R": (0.3, 0.0, 0.0), "foot.R": (-0.52, 0.0, 0.0),
                    "spine": (0.12, -0.18, 0.0), "head": (-0.05, 0.12, 0.0),
                    "upper_arm.L": (-1.05, 0.0, 0.35), "forearm.L": (-1.25, 0.0, 0.0), "hand.L": (0.25, 0.0, 0.0),
                    "upper_arm.R": (-0.35, 0.0, 0.1), "forearm.R": (-0.55, 0.0, 0.0)}),
        (5, -0.045, {"thigh.L": (-0.38, 0.0, 0.0), "shin.L": (0.6, 0.0, 0.0), "foot.L": (-0.22, 0.0, 0.0),
                     "thigh.R": (0.24, 0.0, 0.0), "shin.R": (0.42, 0.0, 0.0), "foot.R": (-0.66, 0.0, 0.0),
                     "spine": (-0.06, -0.22, 0.0), "head": (-0.12, 0.14, 0.0),
                     "upper_arm.L": (-0.92, 0.0, 0.38), "forearm.L": (-1.35, 0.0, 0.0), "hand.L": (0.25, 0.0, 0.0),
                     "upper_arm.R": (-0.3, 0.0, 0.12), "forearm.R": (-0.6, 0.0, 0.0)}),
        (8, -0.035, {"thigh.L": (-0.33, 0.0, 0.0), "shin.L": (0.48, 0.0, 0.0), "foot.L": (-0.15, 0.0, 0.0),
                     "thigh.R": (0.22, 0.0, 0.0), "shin.R": (0.32, 0.0, 0.0), "foot.R": (-0.54, 0.0, 0.0),
                     "spine": (0.1, -0.18, 0.0), "head": (-0.05, 0.12, 0.0),
                     "upper_arm.L": (-1.02, 0.0, 0.35), "forearm.L": (-1.25, 0.0, 0.0), "hand.L": (0.25, 0.0, 0.0),
                     "upper_arm.R": (-0.35, 0.0, 0.1), "forearm.R": (-0.55, 0.0, 0.0)}),
        (12, 0.0, {}),
    ),
    # Gather both hands at the chest, raise them, then thrust forward and settle.
    "cast": (
        (0, 0.0, {}),
        (6, -0.01, {"spine": (-0.08, 0.0, 0.0), "head": (0.1, 0.0, 0.0),
                    "upper_arm.L": (-0.45, 0.0, 0.32), "upper_arm.R": (-0.45, 0.0, -0.32),
                    "forearm.L": (-1.55, 0.0, 0.0), "forearm.R": (-1.55, 0.0, 0.0)}),
        (12, 0.0, {"spine": (-0.16, 0.0, 0.0), "head": (-0.18, 0.0, 0.0),
                   "upper_arm.L": (-1.85, 0.0, -0.18), "upper_arm.R": (-1.85, 0.0, 0.18),
                   "forearm.L": (-0.45, 0.0, 0.0), "forearm.R": (-0.45, 0.0, 0.0)}),
        (15, -0.035, {"spine": (0.24, 0.0, 0.0), "head": (-0.1, 0.0, 0.0),
                      "thigh.L": (-0.38, 0.0, 0.0), "shin.L": (0.5, 0.0, 0.0), "foot.L": (-0.12, 0.0, 0.0),
                      "thigh.R": (0.26, 0.0, 0.0), "shin.R": (0.18, 0.0, 0.0), "foot.R": (-0.44, 0.0, 0.0),
                      "upper_arm.L": (-1.4, 0.0, 0.05), "upper_arm.R": (-1.4, 0.0, -0.05),
                      "forearm.L": (-0.08, 0.0, 0.0), "forearm.R": (-0.08, 0.0, 0.0)}),
        (19, -0.025, {"spine": (0.16, 0.0, 0.0), "head": (-0.06, 0.0, 0.0),
                      "thigh.L": (-0.3, 0.0, 0.0), "shin.L": (0.4, 0.0, 0.0), "foot.L": (-0.1, 0.0, 0.0),
                      "thigh.R": (0.2, 0.0, 0.0), "shin.R": (0.14, 0.0, 0.0), "foot.R": (-0.34, 0.0, 0.0),
                      "upper_arm.L": (-1.05, 0.0, 0.0), "upper_arm.R": (-1.05, 0.0, 0.0),
                      "forearm.L": (-0.25, 0.0, 0.0), "forearm.R": (-0.25, 0.0, 0.0)}),
        (24, 0.0, {}),
    ),
    # Raise the bow arm, draw the right hand to the cheek, hold, release and recover.
    "shoot": (
        (0, 0.0, {}),
        (5, -0.01, {"spine": (0.02, -0.18, 0.0), "head": (0.0, 0.15, 0.0),
                    "thigh.L": (-0.14, 0.0, 0.0), "shin.L": (0.16, 0.0, 0.0), "thigh.R": (0.12, 0.0, 0.0),
                    "foot.R": (-0.12, 0.0, 0.0), "upper_arm.L": (-1.0, 0.0, 0.0), "forearm.L": (-0.3, 0.0, 0.0),
                    "upper_arm.R": (-0.85, 0.0, -0.15), "forearm.R": (-1.3, 0.0, 0.0)}),
        (11, -0.02, {"spine": (0.03, -0.35, 0.0), "head": (0.0, 0.3, 0.0),
                     "thigh.L": (-0.18, 0.0, 0.0), "shin.L": (0.2, 0.0, 0.0), "thigh.R": (0.16, 0.0, 0.0),
                     "foot.R": (-0.16, 0.0, 0.0), "upper_arm.L": (-1.5, 0.0, 0.05), "forearm.L": (-0.05, 0.0, 0.0),
                     "upper_arm.R": (-1.45, 0.0, -0.35), "forearm.R": (-2.5, 0.0, 0.0)}),
        (15, -0.02, {"spine": (0.03, -0.35, 0.0), "head": (0.0, 0.3, 0.0),
                     "thigh.L": (-0.18, 0.0, 0.0), "shin.L": (0.2, 0.0, 0.0), "thigh.R": (0.16, 0.0, 0.0),
                     "foot.R": (-0.16, 0.0, 0.0), "upper_arm.L": (-1.5, 0.0, 0.05), "forearm.L": (-0.05, 0.0, 0.0),
                     "upper_arm.R": (-1.48, 0.0, -0.37), "forearm.R": (-2.55, 0.0, 0.0)}),
        (17, -0.02, {"spine": (0.02, -0.33, 0.0), "head": (0.0, 0.28, 0.0),
                     "thigh.L": (-0.18, 0.0, 0.0), "shin.L": (0.2, 0.0, 0.0), "thigh.R": (0.16, 0.0, 0.0),
                     "foot.R": (-0.16, 0.0, 0.0), "upper_arm.L": (-1.45, 0.0, 0.05), "forearm.L": (-0.05, 0.0, 0.0),
                     "upper_arm.R": (-1.1, 0.0, 0.3), "forearm.R": (-0.7, 0.0, 0.0)}),
        (24, 0.0, {}),
    ),
}


def skeleton(width):
    joints = {
        "root": ((0, 0, 0), (0, 0, 0.1), None),
        "hips": ((0, 0, 0.47), (0, 0, 0.58), "root"),
        "spine": ((0, 0, 0.58), (0, 0, 0.79), "hips"),
        "head": ((0, 0, 0.79), (0, 0, 0.98), "spine"),
    }
    for side, sign in (("L", 1), ("R", -1)):
        shoulder = (sign * width * 0.15, 0, 0.77)
        elbow = (sign * width * 0.20, 0.006, 0.61)
        wrist = (sign * width * 0.21, -0.024, 0.48)
        hip = (sign * width * 0.077, 0, 0.48)
        knee = (sign * width * 0.087, -0.014, 0.25)
        ankle = (sign * width * 0.090, 0.002, 0.065)
        joints.update({
            f"upper_arm.{side}": (shoulder, elbow, "spine"),
            f"forearm.{side}": (elbow, wrist, f"upper_arm.{side}"),
            f"hand.{side}": (wrist, (wrist[0], -0.031, 0.431), f"forearm.{side}"),
            f"thigh.{side}": (hip, knee, "hips"),
            f"shin.{side}": (knee, ankle, f"thigh.{side}"),
            f"foot.{side}": (ankle, (ankle[0], -0.082, 0.038), f"shin.{side}"),
        })
    return joints


def create_rig(joints, height):
    data = bpy.data.armatures.new("Artelvyn humanoid")
    rig = bpy.data.objects.new("CharacterRig", data)
    bpy.context.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    rig.show_in_front = True
    bpy.ops.object.mode_set(mode="EDIT")
    for name, (head, tail, parent) in joints.items():
        bone = data.edit_bones.new(name)
        bone.head, bone.tail = height * Vector(head), height * Vector(tail)
        if parent:
            bone.parent = data.edit_bones[parent]
            bone.use_connect = head == joints[parent][1]
        bone.use_deform = name != "root"
    bpy.ops.object.mode_set(mode="OBJECT")
    return rig


def create_body(rig, joints, height, width, palette):
    colors = [palette[index % len(palette)] for index in range(5)]
    metal = material("Tempered plate", colors[2], 0.60)
    dark = material("Leather and underarmor", colors[0], 0.84)
    cloth = material("Dyed cloth", colors[1], 0.93)
    trim = material("Brass fittings", colors[3], 0.68)
    skin = material("Face", colors[4], 0.83)
    parts = []

    def part(name, center, size, finish, bone, bevel):
        mesh = block(name, height * Vector(center), height * Vector(size), finish, height * bevel)
        weights = mesh.vertex_groups.new(name=bone)
        weights.add(list(range(len(mesh.data.vertices))), 1.0, "REPLACE")
        parts.append(mesh)
        return mesh

    def segment(bone, breadth, depth, finish, length_pad, bevel):
        head, tail, _ = joints[bone]
        start, end = Vector(head), Vector(tail)
        mesh = part(bone, (start + end) / 2, (breadth, depth, (end - start).length + length_pad), finish, bone, bevel)
        mesh.rotation_mode = "QUATERNION"
        mesh.rotation_quaternion = (end - start).to_track_quat("Z", "Y")

    part("Quilted body", (0, 0, 0.648), (width * 0.272, 0.147, 0.236), dark, "spine", 0.023)
    part("Breastplate", (0, -0.03, 0.695), (width * 0.288, 0.137, 0.138), metal, "spine", 0.025)
    part("Chest crest", (0, -0.102, 0.706), (width * 0.062, 0.015, 0.066), trim, "spine", 0.009)
    part("Back plate", (0, 0.073, 0.696), (width * 0.243, 0.060, 0.127), metal, "spine", 0.02)
    part("Waist and tabard", (0, -0.01, 0.514), (width * 0.211, 0.143, 0.117), cloth, "hips", 0.014)
    part("Waist belt", (0, -0.001, 0.559), (width * 0.226, 0.158, 0.035), dark, "hips", 0.008)
    part("Belt clasp", (0, -0.087, 0.557), (width * 0.050, 0.015, 0.035), trim, "hips", 0.005)
    part("Neck guard", (0, 0, 0.795), (0.115, 0.101, 0.044), dark, "spine", 0.01)
    part("Face", (0, -0.021, 0.874), (0.136, 0.128, 0.137), skin, "head", 0.027)
    part("Helmet", (0, 0.013, 0.916), (0.160, 0.157, 0.148), metal, "head", 0.022)
    part("Helmet rim", (0, -0.014, 0.902), (0.165, 0.187, 0.029), dark, "head", 0.009)
    part("Nose plate", (0, -0.106, 0.875), (0.025, 0.021, 0.061), metal, "head", 0.004)
    for side in ("L", "R"):
        shoulder = joints[f"upper_arm.{side}"][0]
        part(f"Pauldron.{side}", (shoulder[0], 0, 0.738), (0.119, 0.154, 0.106), metal,
             f"upper_arm.{side}", 0.021)
        segment(f"upper_arm.{side}", width * 0.076, 0.078, dark, 0.009, 0.012)
        segment(f"forearm.{side}", width * 0.078, 0.087, metal, -0.005, 0.013)
        segment(f"hand.{side}", 0.065, 0.064, dark, 0.010, 0.010)
        segment(f"thigh.{side}", width * 0.105, 0.107, cloth, 0.019, 0.017)
        segment(f"shin.{side}", width * 0.084, 0.083, metal, 0.017, 0.012)
        x = joints[f"foot.{side}"][0][0]
        part(f"Boot.{side}", (x, -0.035, 0.043), (width * 0.094, 0.15, 0.084), dark,
             f"foot.{side}", 0.012)

    bpy.ops.object.select_all(action="DESELECT")
    for mesh in parts:
        mesh.select_set(True)
    bpy.context.view_layer.objects.active = parts[0]
    bpy.ops.object.join()
    body = bpy.context.object
    body.name = "ArmoredCharacter"
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    modifier = body.modifiers.new("Character skin", "ARMATURE")
    modifier.object = rig
    return body


def create_robed_body(rig, joints, height, width, palette, held):
    """A caster: long robe that follows the legs, mantle, wide sleeves, pointed hat, beard and an optional staff."""
    colors = [palette[index % len(palette)] for index in range(7)]
    dark = material("Mantle and boots", colors[0], 0.9)
    robe = material("Woven robe", colors[1], 0.95)
    beard = material("Beard", colors[2], 0.97)
    trim = material("Gold embroidery", colors[3], 0.55)
    skin = material("Face and hands", colors[4], 0.83)
    lining = material("Robe lining", colors[5], 0.9)
    wood = material("Staff wood", colors[6], 0.8)
    parts = []

    def bind(mesh, bone):
        weights = mesh.vertex_groups.new(name=bone)
        weights.add(list(range(len(mesh.data.vertices))), 1.0, "REPLACE")
        parts.append(mesh)
        return mesh

    def part(name, center, size, finish, bone, bevel):
        return bind(block(name, height * Vector(center), height * Vector(size), finish, height * bevel), bone)

    def cone(name, center, bottom, top, depth, finish, vertices=10, tilt=0.0, squash=1.0):
        bpy.ops.mesh.primitive_cone_add(vertices=vertices, radius1=height * bottom, radius2=height * top,
                                        depth=height * depth, location=height * Vector(center), rotation=(tilt, 0, 0))
        mesh = bpy.context.object
        mesh.name = name
        mesh.scale.y = squash
        bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
        mesh.data.materials.append(finish)
        return mesh

    def skirt(mesh, top, bottom):
        """Blend the hem toward each thigh so the robe swings with the stride and stays closed above."""
        hips = mesh.vertex_groups.new(name="hips")
        legs = {side: mesh.vertex_groups.new(name=f"thigh.{side}") for side in ("L", "R")}
        for vertex in mesh.data.vertices:
            world = mesh.matrix_world @ vertex.co
            blend = max(0.0, min(1.0, (height * top - world.z) / (height * (top - bottom))))
            hips.add([vertex.index], 1.0 - blend * 0.85, "REPLACE")
            if abs(world.x) > height * 0.012:
                legs["L" if world.x > 0 else "R"].add([vertex.index], blend * 0.85, "REPLACE")
            else:
                for group in legs.values():
                    group.add([vertex.index], blend * 0.425, "REPLACE")
        parts.append(mesh)

    def segment(bone, breadth, depth, finish, length_pad, bevel):
        head, tail, _ = joints[bone]
        start, end = Vector(head), Vector(tail)
        mesh = part(bone, (start + end) / 2, (breadth, depth, (end - start).length + length_pad), finish, bone, bevel)
        mesh.rotation_mode = "QUATERNION"
        mesh.rotation_quaternion = (end - start).to_track_quat("Z", "Y")

    part("Robe body", (0, 0, 0.665), (width * 0.25, 0.15, 0.25), robe, "spine", 0.03)
    part("Robe opening", (0, -0.076, 0.69), (width * 0.05, 0.012, 0.17), trim, "spine", 0.004)
    part("Mantle", (0, 0.004, 0.756), (width * 0.33, 0.175, 0.06), dark, "spine", 0.02)
    part("Sash", (0, -0.002, 0.565), (width * 0.24, 0.16, 0.032), trim, "hips", 0.006)
    skirt(cone("Robe skirt", (0, 0.004, 0.32), width * 0.2, width * 0.125, 0.52, robe, 10, squash=0.82), 0.58, 0.06)
    skirt(cone("Robe hem", (0, 0.004, 0.072), width * 0.205, width * 0.198, 0.03, trim, 10, squash=0.82), 0.58, 0.06)
    part("Face", (0, -0.02, 0.872), (0.13, 0.125, 0.13), skin, "head", 0.028)
    part("Nose", (0, -0.088, 0.87), (0.026, 0.03, 0.04), skin, "head", 0.006)
    bind(cone("Beard", (0, -0.068, 0.79), 0.06, 0.012, 0.16, beard, 8, tilt=math.pi + 0.18, squash=0.7), "head")
    bind(cone("Hat brim", (0, 0.005, 0.938), 0.145, 0.14, 0.014, robe, 12), "head")
    bind(cone("Hat band", (0, 0.005, 0.955), 0.092, 0.088, 0.026, trim, 12), "head")
    bind(cone("Pointed hat", (0, 0.04, 1.06), 0.09, 0.006, 0.24, robe, 10, tilt=-0.32), "head")
    for side in ("L", "R"):
        segment(f"upper_arm.{side}", width * 0.088, 0.09, robe, 0.012, 0.014)
        segment(f"forearm.{side}", width * 0.115, 0.115, lining, 0.0, 0.016)
        segment(f"hand.{side}", 0.06, 0.058, skin, 0.008, 0.01)
        x = joints[f"foot.{side}"][0][0]
        part(f"Boot.{side}", (x, -0.04, 0.035), (width * 0.085, 0.14, 0.07), dark, f"foot.{side}", 0.012)
    if held == "staff":
        wrist = Vector(joints["hand.R"][0])
        bpy.ops.mesh.primitive_cylinder_add(vertices=6, radius=height * 0.014, depth=height * 1.1,
                                            location=height * Vector((wrist.x, wrist.y - 0.03, 0.5)))
        shaft = bpy.context.object
        shaft.name = "Staff"
        shaft.data.materials.append(wood)
        bind(shaft, "hand.R")
        bind(cone("Staff head", (wrist.x, wrist.y - 0.03, 1.075), 0.03, 0.012, 0.05, wood, 6), "hand.R")
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, radius=height * 0.034,
                                              location=height * Vector((wrist.x, wrist.y - 0.03, 1.125)))
        gem = bpy.context.object
        gem.name = "Staff crystal"
        gem.data.materials.append(trim)
        bind(gem, "hand.R")

    bpy.ops.object.select_all(action="DESELECT")
    for mesh in parts:
        mesh.select_set(True)
    bpy.context.view_layer.objects.active = parts[0]
    bpy.ops.object.join()
    body = bpy.context.object
    body.name = "RobedCharacter"
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    modifier = body.modifiers.new("Character skin", "ARMATURE")
    modifier.object = rig
    return body


def cyclic_poses(clip):
    for index in range(5):
        phase = index * math.tau / 4
        wave, swing = math.sin(phase), math.cos(phase)
        rotations = {"spine": (0.018 * wave, 0.0, 0.0)}
        hip_height = 0.0
        if clip == "idle":
            rotations.update({"head": (0.0, 0.0, 0.035 * wave), "upper_arm.L": (0.025 * wave, 0.0, 0.0),
                              "upper_arm.R": (0.025 * wave, 0.0, 0.0)})
        else:
            running = clip == "run"
            hip_height = 0.028 + 0.04 * abs(wave) if running else 0.003 - abs(swing) * 0.016
            rotations["spine"] = (0.15 + 0.025 * wave, 0.095 * swing, 0.0) if running else (0.018 * wave, 0.055 * swing, 0.0)
            for side, sign in (("L", 1), ("R", -1)):
                stride = sign * swing
                lift = max(0.0, sign * wave)
                rotations[f"thigh.{side}"] = ((0.74 if running else 0.47) * stride, 0.0, 0.0)
                # A positive shin rotation folds the foot behind the knee, as in a natural swing phase.
                knee = 0.22 + 0.96 * lift if running else 0.13 + 0.62 * lift
                rotations[f"shin.{side}"] = (knee, 0.0, 0.0)
                rotations[f"foot.{side}"] = (-0.23 * stride - 0.5 * knee, 0.0, 0.0)
                rotations[f"upper_arm.{side}"] = ((-0.68 if running else -0.35) * stride, 0.0, 0.0)
                rotations[f"forearm.{side}"] = (0.94 - 0.17 * stride if running else 0.19 - 0.10 * stride, 0.0, 0.0)
        yield index * CLIP_INTERVALS[clip] // 4, hip_height, rotations


STAFF_HOLD = {"upper_arm.R": (-0.32, 0.0, 0.0), "forearm.R": (-0.78, 0.0, 0.0)}


def staff_pose(clip, rotations):
    """Keep a held staff upright: the hand cancels the arm's swing. Casting plants the staff and throws with the left."""
    rotations = dict(rotations)
    if clip in ("cast", "attack", "shoot", "block"):
        rotations.update(STAFF_HOLD)
    pitch = sum(rotations.get(bone, (0.0, 0.0, 0.0))[0] for bone in ("upper_arm.R", "forearm.R"))
    rotations["hand.R"] = (-pitch, 0.0, 0.0)
    return rotations


def animate(rig, clips, height, staff=False):
    scene = bpy.context.scene
    scene.render.fps = 24
    rig.animation_data_create()
    animated_bones = [bone for bone in rig.pose.bones if bone.name != "root"]
    for clip in clips:
        rig.animation_data.action = None
        poses = ONE_SHOT_POSES[clip] if clip in ONE_SHOT_POSES else cyclic_poses(clip)
        for offset, hip_height, rotations in poses:
            if staff:
                rotations = staff_pose(clip, rotations)
            frame = 1 + offset
            rig.pose.bones["hips"].location = (0, height * hip_height, 0)
            for bone in animated_bones:
                bone.rotation_mode = "XYZ"
                bone.rotation_euler = rotations.get(bone.name, (0, 0, 0))
                bone.keyframe_insert(data_path="rotation_euler", frame=frame, group=bone.name)
            rig.pose.bones["hips"].keyframe_insert(data_path="location", frame=frame, group="hips")
        action = rig.animation_data.action
        action.name = clip
        action.use_fake_user = True
    rig.animation_data.action = None
    for bone in animated_bones:
        bone.rotation_euler = (0, 0, 0)
        bone.location = (0, 0, 0)


def set_view(camera, height, direction, width=0):
    angle = VIEWS.index(direction) * math.tau / len(VIEWS)
    extent = max(height, width)
    # Characters face -Y. A sprite facing east shows the face on screen right, so the camera sits west of the
    # character: compass directions name the facing, mirrored onto the camera's position.
    camera.location = (-math.sin(angle) * extent * 2.4, math.cos(angle) * extent * 2.4, height * 0.5 + extent * 0.49)
    aim(camera, (0, 0, height * 0.50))
    bpy.context.view_layer.update()


def render_views(scene, shape, seed, output, width=0):
    height, sprite_px = shape["height_m"], shape["sprite_px"]
    target = (0, 0, height * 0.50)
    camera_data = bpy.data.cameras.new("Orthographic camera")
    camera = bpy.data.objects.new("Orthographic camera", camera_data)
    bpy.context.collection.objects.link(camera)
    scene.camera = camera
    camera_data.type = "ORTHO"
    # A pointed hat and staff reach about 20% above the head, so robed characters get a taller frame.
    reach = 1.42 if shape.get("outfit", "armored") == "robed" else 1.18
    camera_data.ortho_scale = max(height * reach, width * 1.35)
    add_area("Key", (-height, -height, height * 1.6), 49 * height**2, height * 0.7, target)
    add_area("Fill", (height, -height * 0.5, height * 1.35), 18 * height**2, height, target)
    add_area("Rim", (height * 0.25, height, height * 1.3), 25 * height**2, height, target)
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 8
    scene.cycles.use_denoising = True
    scene.cycles.seed = seed % 2_147_483_647
    scene.render.resolution_x = scene.render.resolution_y = sprite_px * 2
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.film_transparent = True
    scene.view_settings.view_transform = "Standard"
    scene.frame_set(1)
    # The camera orbits at one elevation around the same world-space target.
    ground_y = sprite_px * (0.5 + (height * 0.5 / camera_data.ortho_scale) * math.cos(math.atan2(0.49, 2.4)))
    pivot = [sprite_px / 2, round(ground_y, 4)]
    pivots = {direction: pivot for direction in shape["directions"]}
    for direction in shape["directions"]:
        set_view(camera, height, direction, width)
        scene.render.filepath = str(output / f"raw-{direction}.png")
        bpy.ops.render.render(write_still=True)
    scene.render.filepath = "//preview.png"
    return pivots, sprite_px / camera_data.ortho_scale


def write_pose_guides(rig, scene, shape, output, intervals=CLIP_INTERVALS):
    options = shape.get("pose_guides")
    if options is None:
        return {}
    size = options["canvas_px"]
    count = options["frames_per_clip"]
    height = shape["height_m"]
    set_view(scene.camera, height, options["direction"])
    bones = rig.pose.bones
    bone_joints = {"neck": "head"}
    for name, side in (("left", "L"), ("right", "R")):
        for joint, bone in (("shoulder", "upper_arm"), ("elbow", "forearm"), ("wrist", "hand"),
                            ("hip", "thigh"), ("knee", "shin"), ("ankle", "foot")):
            bone_joints[f"{name}-{joint}"] = f"{bone}.{side}"
    rest_nose = bones["head"].bone.matrix_local.inverted() @ (height * Vector((0, -0.12, 0.874)))
    guides = output / "pose-guides"
    guides.mkdir()
    clip_guides = {}
    for clip in shape["clips"]:
        samples = []
        rig.animation_data.action = bpy.data.actions[clip]
        for index in range(count):
            sample_frame = 1 + index * intervals[clip] / count
            frame = math.floor(sample_frame)
            scene.frame_set(frame, subframe=sample_frame - frame)
            joints = {joint: bones[bone].head for joint, bone in bone_joints.items()}
            joints["nose"] = bones["head"].matrix @ rest_nose
            projected = {}
            for joint, position in joints.items():
                point = world_to_camera_view(scene, scene.camera, rig.matrix_world @ position)
                if 0 <= point.x <= 1 and 0 <= point.y <= 1:
                    projected[joint] = [round(point.x, 6), round(1 - point.y, 6)]
            path = guides / f"{clip}-{index:02}.json"
            path.write_text(json.dumps({"schema_version": "1.0.0", "canvas_px": [size, size], "joints": projected}),
                            encoding="utf-8")
            samples.append({"path": path.relative_to(output).as_posix(),
                            "start_ms": round((sample_frame - 1) * 1000 / scene.render.fps)})
        clip_guides[clip] = samples
    return clip_guides


def main(request_path):
    request = json.loads(request_path.read_text(encoding="utf-8"))
    shape = request["shape"]
    output = request_path.parent
    height = shape["height_m"]
    width = BUILD_WIDTH[shape["build"]]
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    joints = skeleton(width)
    rig = create_rig(joints, height)
    if shape.get("outfit", "armored") == "robed":
        body = create_robed_body(rig, joints, height, width, request["palette"], shape.get("held", "none"))
    else:
        body = create_body(rig, joints, height, width, request["palette"])
    triangles = sum(len(polygon.vertices) - 2 for polygon in body.data.polygons)
    if triangles > shape["triangle_limit"]:
        raise ValueError(f"Triangle budget exceeded ({triangles})")
    animate(rig, shape["clips"], height, staff=shape.get("held", "none") == "staff")
    rig.select_set(True)
    bpy.ops.export_scene.gltf(filepath=str(output / "character.glb"), export_format="GLB", use_selection=True,
                              export_animations=True, export_animation_mode="ACTIONS", export_anim_slide_to_zero=True,
                              export_skins=True, export_anim_single_armature=True, export_texcoords=False)
    body.parent = rig
    scene = bpy.context.scene
    pivots, pixels_per_unit = render_views(scene, shape, request["seed"], output)
    guides = write_pose_guides(rig, scene, shape, output)
    rig.animation_data.action = bpy.data.actions[shape["clips"][0]]
    scene.frame_set(1)
    scene.frame_end = 1 + CLIP_INTERVALS[shape["clips"][0]]
    bpy.context.view_layer.objects.active = rig
    bpy.ops.wm.save_as_mainfile(filepath=str(output / "character.blend"))
    (output / "blender-result.json").write_text(
        json.dumps({"version": bpy.app.version_string, "triangles": triangles, "pivots": pivots,
                    "pixels_per_unit": pixels_per_unit, "pose_guides": guides}), encoding="utf-8",
    )


if __name__ == "__main__":
    main(Path(sys.argv[sys.argv.index("--") + 1]).resolve(strict=True))
