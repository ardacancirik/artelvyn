# SPDX-License-Identifier: GPL-3.0-or-later
"""Procedural low-poly nature props, wall modules and buildings with orthographic previews."""

import json
import math
import random
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_rig import render_views
from blender_tower import block, material


def cylinder(name, position, radius, depth, finish, horizontal=False):
    rotation = (0, math.pi / 2, 0) if horizontal else (0, 0, 0)
    bpy.ops.mesh.primitive_cylinder_add(vertices=12, radius=radius, depth=depth, location=position, rotation=rotation)
    item = bpy.context.object
    item.name = name
    item.data.materials.append(finish)
    return item


def rock(name, position, radii, materials, rng, squash=False):
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, location=position)
    item = bpy.context.object
    item.name = name
    for finish in materials:
        item.data.materials.append(finish)
    for vertex in item.data.vertices:
        noise = rng.uniform(0.85, 1.10)
        for index, radius in enumerate(radii):
            vertex.co[index] *= radius * noise
        if squash:
            vertex.co.z = max(-position[2], vertex.co.z)
    item.data.update()
    for polygon in item.data.polygons:
        average = sum(item.data.vertices[index].co.z for index in polygon.vertices) / len(polygon.vertices)
        if average > radii[2] * 0.32 and rng.random() < 0.67:
            polygon.material_index = 1
    return item


def pine_layer(height, base, radius, phase, finishes, rng):
    count = 14
    vertices = []
    for ring, factor in ((0, 1.0), (1, 0.72)):
        for index in range(count):
            angle = phase + index * math.tau / count
            tooth = (1 if index % 2 else 0.76) * rng.uniform(0.89, 1.11)
            radial = radius * tooth * factor
            z = base + height * (0.27 * ring + rng.uniform(-0.04, 0.04))
            vertices.append((math.cos(angle) * radial, math.sin(angle) * radial, z))
    vertices.append((radius * rng.uniform(-0.1, 0.1), radius * rng.uniform(-0.1, 0.1), base + height))
    faces = [tuple(reversed(range(count)))]
    for index in range(count):
        following = (index + 1) % count
        faces.append((index, following, following + count, index + count))
        faces.append((index + count, following + count, 2 * count))
    mesh = bpy.data.meshes.new("Needle branches")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    item = bpy.data.objects.new("Pine whorl", mesh)
    bpy.context.collection.objects.link(item)
    for finish in finishes:
        mesh.materials.append(finish)
    for polygon in mesh.polygons[1:]:
        polygon.material_index = rng.randint(0, len(finishes) - 1) if polygon.index % 2 == 0 else 0


def pine(height, width, finishes, rng):
    needles, new_growth, leaves, stone, moss, bark, wood = finishes
    cylinder("Pine trunk", (0, 0, height * 0.39), min(width * 0.075, height * 0.09), height * 0.78, bark)
    phase = rng.random() * math.tau
    for index, base in enumerate((0.22, 0.39, 0.55, 0.69, 0.79)):
        radius = width * (0.50 - index * 0.066) * rng.uniform(0.94, 1.06)
        top = min(1 - base, 0.37 - index * 0.032)
        pine_layer(height * top, height * base, radius, phase + index * 0.77, (needles, new_growth), rng)


def boulder(height, width, finishes, rng):
    stone, moss = finishes[3:5]
    rock("Weathered boulder", (0, 0, height * 0.39), (width * 0.50, width * 0.37, height * 0.61),
         (stone, moss), rng, squash=True)


def shrub(height, width, finishes, rng):
    needles, new_growth, leaves = finishes[:3]
    for index in range(7):
        angle = rng.random() * math.tau
        distance = rng.uniform(0, width * 0.24)
        radius = rng.uniform(0.18, 0.27) * width
        base = rng.uniform(0.36, 0.62) * height
        rock(f"Shrub leaves {index + 1}", (math.cos(angle) * distance, math.sin(angle) * distance, base),
             (radius, radius * 0.83, height * rng.uniform(0.25, 0.39)), (leaves, new_growth), rng, squash=True)


def fallen_log(height, width, finishes, rng):
    bark, wood = finishes[-2:]
    radius = min(height * 0.48, width * 0.28)
    cylinder("Fallen trunk", (0, 0, radius), radius, width * 0.95, bark, horizontal=True)
    for sign in (-1, 1):
        for step, scale, finish in ((0, 0.94, wood), (1, 0.71, bark), (2, 0.63, wood), (3, 0.38, bark),
                                    (4, 0.28, wood)):
            x = sign * (0.476 + step * 0.0025) * width
            cylinder("Exposed rings", (x, 0, radius), radius * scale, width * 0.005, finish, horizontal=True)
    for index in range(3):
        x = (index * 0.23 + rng.uniform(-0.04, 0.04) - 0.23) * width
        cylinder("Broken branch", (x, rng.uniform(-0.32, 0.32) * radius, radius * 1.72),
                 radius * rng.uniform(0.14, 0.24), radius * 0.48, bark)


def masonry_piece(name, center, size, stone, trim, rng, axis):
    block(name, center, size, stone)
    depth = 1 - axis
    count = max(1, min(10, round(size[axis] / max(0.1, size[2] / 3))))
    for row in range(3):
        for column in range(count):
            if column % 2 != row % 2 and rng.random() < 0.45:
                continue
            extents = list(size)
            extents[axis] *= rng.uniform(0.64, 0.92) / count
            extents[depth] *= 0.08
            extents[2] *= rng.uniform(0.22, 0.29)
            for side in (-1, 1):
                position = list(center)
                position[axis] += ((column + 0.5) / count - 0.5) * size[axis]
                position[depth] += side * (size[depth] / 2 + extents[depth] * 0.17)
                position[2] += ((row + 0.5) / 3 - 0.5) * size[2]
                block("Dressed block", position, extents, trim, bevel=min(extents) * 0.18)


def prism(name, profile, depth, finish, axis=0):
    """Extrude a closed 2D profile in the plane across the axis. Profiles use (along, up) coordinates."""
    half = depth / 2
    vertices, count = [], len(profile)
    for offset in (-half, half):
        for along, up in profile:
            vertices.append((offset, along, up) if axis == 0 else (along, offset, up))
    faces = [tuple(range(count)), tuple(range(2 * count - 1, count - 1, -1))]
    faces += [(index, (index + 1) % count, count + (index + 1) % count, count + index) for index in range(count)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    item = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(item)
    item.data.materials.append(finish)
    bpy.context.view_layer.objects.active = item
    item.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.normals_make_consistent(inside=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    item.select_set(False)
    return item


def log_post(name, x, y, radius, height, bark, wood, rng):
    tall = height * rng.uniform(0.9, 1.0)
    cylinder(name, (x, y, tall / 2), radius, tall, bark)
    bpy.ops.mesh.primitive_cone_add(vertices=8, radius1=radius, depth=radius * 2.2, location=(x, y, tall + radius * 1.1))
    tip = bpy.context.object
    tip.name = name + " point"
    tip.data.materials.append(wood)


def palisade(shape, finishes, rng):
    width, height = shape["footprint_m"], shape["height_m"]
    half, bark, wood = width / 2, finishes[5], finishes[6]
    radius = min(0.18, width / 24)
    depth = radius * 2
    if shape["form"] == "palisade-gate":
        opening, post = width * 0.5, radius * 1.4
        side = (width - opening) / 2
        count = max(1, round(side / (radius * 2)))
        for sign in (-1, 1):
            for index in range(count):
                x = sign * (half - (index + 0.5) * side / count)
                log_post("Palisade log", x, 0, radius, height * 0.92, bark, wood, rng)
            cylinder("Gate post", (sign * opening / 2, 0, height / 2), post, height, bark)
        beam = height * 0.08
        block("Gate beam", (0, 0, height - beam / 2), (opening + post * 2, post * 2, beam), wood)
        span = half - opening / 2 + post
        pieces = [(f"Gate side {index + 1}", (sign * (half - span / 2), 0, height / 2), (span, post * 2, height))
                  for index, sign in enumerate((-1, 1))]
        pieces.append(("Gate beam", (0, 0, height - beam / 2), (opening, post * 2, beam)))
    else:
        count = max(2, round(width / (radius * 2)))
        for index in range(count):
            log_post("Palisade log", -half + (index + 0.5) * width / count, 0, radius, height * 0.92, bark, wood, rng)
        pieces = [("Palisade", (0, 0, height / 2), (width, depth, height))]
    spans = [(0, width * 0.98)] if shape["form"] == "palisade-section" else [
        (sign * (half + opening / 2) / 2, half - opening / 2 - 0.05) for sign in (-1, 1)]
    for level in (0.28, 0.66):
        for center, length in spans:
            block("Rail", (center, radius * 1.4, height * level), (length, radius * 0.6, radius * 0.8), wood)
    sockets = [("east", (half, 0, 0), "positive-x"), ("west", (-half, 0, 0), "negative-x")]
    return pieces, sockets, None


BUILDINGS = {
    # Width and depth as fractions of the cell, wall height as a fraction of the total height, and door width in metres.
    "cottage": (0.78, 0.66, 0.52, 1.1),
    "longhouse": (0.94, 0.52, 0.42, 1.3),
    "storehouse": (0.72, 0.72, 0.6, 2.0),
}


def building(shape, finishes, rng, palette):
    form, cell, height = shape["form"], shape["footprint_m"], shape["height_m"]
    width_share, depth_share, wall_share, door_width = BUILDINGS[form]
    width, depth = cell * width_share, cell * depth_share
    walls = height * wall_share
    door_width = min(door_width, width * 0.4)
    door_height = min(2.1 if form != "storehouse" else 2.6, walls * 0.85)
    thick = min(0.3, cell * 0.04)
    stone, timber, planks = finishes[3], finishes[5], finishes[6]
    plaster = material("Lime plaster", palette[2 % len(palette)], 0.9)
    thatch = material("Thatch roof" if form != "storehouse" else "Shingle roof", palette[3 % len(palette)], 0.95)
    infill = stone if form == "storehouse" else plaster
    front, back = -depth / 2 + thick / 2, depth / 2 - thick / 2
    side = (width - door_width) / 2
    pieces = [
        ("Back wall", (0, back, walls / 2), (width, thick, walls)),
        ("West wall", (-width / 2 + thick / 2, 0, walls / 2), (thick, depth, walls)),
        ("East wall", (width / 2 - thick / 2, 0, walls / 2), (thick, depth, walls)),
        ("Front wall west", (-(door_width + side) / 2, front, walls / 2), (side, thick, walls)),
        ("Front wall east", ((door_width + side) / 2, front, walls / 2), (side, thick, walls)),
        ("Door lintel", (0, front, (walls + door_height) / 2), (door_width, thick, walls - door_height)),
    ]
    for name, center, size in pieces:
        if form == "storehouse":
            masonry_piece(name, center, size, infill, stone, rng, 0 if size[0] >= size[1] else 1)
        else:
            block(name, center, size, infill)
    block("Stone plinth", (0, 0, 0.12), (width + 0.1, depth + 0.1, 0.24), stone)
    if form != "storehouse":
        for x in (-width / 2, -door_width / 2 - 0.08, door_width / 2 + 0.08, width / 2):
            for y in (-depth / 2, depth / 2):
                block("Timber post", (x, y, walls / 2), (0.18, 0.18, walls), timber)
        for y in (-depth / 2, depth / 2):
            block("Wall plate", (0, y, walls - 0.08), (width + 0.1, 0.2, 0.16), timber)
    block("Door frame", (0, front - thick * 0.55, door_height / 2), (door_width + 0.16, 0.06, door_height + 0.08), timber)
    block("Open door leaf", (door_width / 2 + 0.03, front - thick / 2 - door_width * 0.45, door_height * 0.48),
          (0.06, door_width * 0.9, door_height * 0.94), planks)
    overhang = 0.3
    ridge = height - walls
    if form == "storehouse":
        profile = [(-depth / 2 - overhang, walls - 0.05), (depth / 2 + overhang, walls + ridge * 0.55),
                   (depth / 2 + overhang, walls + ridge * 0.55 + 0.18), (-depth / 2 - overhang, walls + 0.13)]
        prism("Shed roof", profile, width + overhang * 2, thatch, axis=0)
        prism("Gable infill", [(-depth / 2, walls), (depth / 2, walls), (depth / 2, walls + ridge * 0.5), (-depth / 2, walls + 0.05)],
              width - 0.02, infill, axis=0)
    else:
        prism("Gable infill", [(-depth / 2, walls), (depth / 2, walls), (0, height - 0.15)], width - 0.02, infill, axis=0)
        profile = [(-depth / 2 - overhang, walls - 0.2), (0, height), (depth / 2 + overhang, walls - 0.2),
                   (depth / 2 + overhang, walls - 0.02), (0, height + 0.22), (-depth / 2 - overhang, walls - 0.02)]
        prism("Thatched roof" if form == "cottage" else "Long roof", profile, width + overhang * 2, thatch, axis=0)
        block("Chimney", (width * 0.28, depth * 0.08, height * 0.9), (0.5, 0.5, height * 0.4), stone)
    if form == "longhouse":
        for x in (-width * 0.3, width * 0.3):
            block("Shuttered window", (x, front - thick * 0.55, walls * 0.6), (0.6, 0.05, 0.5), planks)
    sockets = [("door", (0, 0, cell / 2), "positive-z")]
    return pieces, sockets, (door_width, door_height)


def structure_module(shape, finishes, rng, palette=None):
    width, height = shape["footprint_m"], shape["height_m"]
    form = shape["form"]
    if form in BUILDINGS or form.startswith("palisade"):
        pieces, sockets, opening = building(shape, finishes, rng, palette) if form in BUILDINGS else palisade(shape, finishes, rng)
        collision = [{"center_m": [x, z, -y], "size_m": [length, tall, breadth]} for _, (x, y, z), (length, breadth, tall) in pieces]
        module = {"form": form, "grid_m": width, "height_m": height, "collision": collision,
                  "sockets": [{"name": name, "position_m": position, "outward": outward} for name, position, outward in sockets]}
        if opening is not None:
            module["opening_m"] = list(opening)
        return module
    half, depth = width / 2, min(width * 0.22, height * 0.40)
    sockets = [("east", (half, 0, 0), "positive-x"), ("west", (-half, 0, 0), "negative-x")]
    if form == "gate-section":
        opening_width, opening_height = width * 0.57, height * 0.72
        pier, lintel = (width - opening_width) / 2, height - opening_height
        centers = (-(half - pier / 2), half - pier / 2)
        pieces = [(f"Pier {index + 1}", (x, 0, opening_height / 2), (pier, depth, opening_height), 0)
                  for index, x in enumerate(centers)]
        pieces += [("Gate lintel", (0, 0, height - lintel / 2), (width, depth, lintel), 0)]
    elif form == "wall-corner":
        run = half + depth / 2
        offset = half - run / 2
        pieces = [("East wall", (offset, 0, height / 2), (run, depth, height), 0),
                  ("North wall", (0, offset, height / 2), (depth, run, height), 1)]
        sockets[1] = ("north", (0, 0, -half), "negative-z")
    else:
        pieces = [("Straight wall", (0, 0, height / 2), (width, depth, height), 0)]

    collision = []
    for name, center, size, axis in pieces:
        masonry_piece(name, center, size, finishes[3], finishes[1], rng, axis)
        x, y, z = center
        length, breadth, tall = size
        collision.append({"center_m": [x, z, -y], "size_m": [length, tall, breadth]})
    return {"form": form, "grid_m": width, "height_m": height, "collision": collision,
            "sockets": [{"name": name, "position_m": position, "outward": outward} for name, position, outward in sockets]}


def main(request_path):
    request = json.loads(request_path.read_text(encoding="utf-8"))
    shape = request["shape"]
    output = request_path.parent
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    palette = request["palette"]
    names = ("Needles", "New growth", "Leaves", "Stone", "Moss", "Bark", "Exposed wood")
    indices = (0, 3, 1, 4, 2, 5, 7)
    finishes = tuple(material(name, palette[index % len(palette)], 0.86) for name, index in zip(names, indices))
    builders = {"pine": pine, "boulder": boulder, "shrub": shrub, "fallen-log": fallen_log}
    rng = random.Random(request["seed"])
    if shape["form"] in builders:
        builders[shape["form"]](shape["height_m"], shape["footprint_m"], finishes, rng)
    else:
        module = structure_module(shape, finishes, rng, palette)
        (output / "module.json").write_text(json.dumps(module), encoding="utf-8")
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    triangles = sum(len(face.vertices) - 2 for obj in meshes for face in obj.data.polygons)
    if triangles > shape["triangle_limit"]:
        raise ValueError(f"Triangle budget exceeded ({triangles})")
    for obj in meshes:
        obj.select_set(True)
    bpy.ops.export_scene.gltf(filepath=str(output / "prop.glb"), export_format="GLB", use_selection=True,
                              export_animations=False, export_texcoords=False)
    pivots, ppu = render_views(bpy.context.scene, shape, request["seed"], output, shape["footprint_m"])
    bpy.ops.wm.save_as_mainfile(filepath=str(output / "prop.blend"))
    (output / "blender-result.json").write_text(
        json.dumps({"version": bpy.app.version_string, "triangles": triangles, "pivots": pivots, "pixels_per_unit": ppu}),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main(Path(sys.argv[sys.argv.index("--") + 1]).resolve(strict=True))
