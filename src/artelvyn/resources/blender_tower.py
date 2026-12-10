# SPDX-License-Identifier: GPL-3.0-or-later
"""Trusted background-Blender runner for the built-in watchtower recipe."""

import json
import math
import random
import sys
from pathlib import Path

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector


SURFACES = {"stone": ("Stone masonry", "Dressed stone"), "timber": ("Dark timber", "Timber infill"),
            "roof": ("Roof shingles",)}


def material(name, color, roughness):
    item = bpy.data.materials.new(name)
    srgb = [channel / 255 for channel in bytes.fromhex(color[1:])]
    diffuse = tuple(v / 12.92 if v < 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in srgb)
    item.diffuse_color = (*diffuse, 1)
    item.use_nodes = True
    shader = item.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*diffuse, 1)
    shader.inputs["Roughness"].default_value = roughness
    return item


def block(name, location, dimensions, finish, bevel=0):
    bpy.ops.mesh.primitive_cube_add(size=1, location=location)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = dimensions
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    obj.data.materials.append(finish)
    if bevel:
        modifier = obj.modifiers.new("Beveled edges", "BEVEL")
        modifier.width = bevel
        modifier.segments = 1
        bpy.ops.object.modifier_apply(modifier=modifier.name)
    return obj


def roof_mesh(width, base, height, style, finish, broken=False):
    half = width / 2
    corners = [(-half, -half, base), (half, -half, base), (half, half, base), (-half, half, base)]
    if style == "gable":
        vertices = corners + [(0, -half, height), (0, half, height)]
        faces = [(3, 2, 1, 0), (0, 1, 4), (1, 2, 5, 4), (2, 3, 5), (3, 0, 4, 5)]
    else:
        vertices = corners + [(0, 0, height)]
        faces = [(3, 2, 1, 0), (0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)]
    if broken:
        faces.pop(1)
    mesh = bpy.data.meshes.new("Roof mesh")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new("Shingled roof", mesh)
    bpy.context.collection.objects.link(obj)
    obj.data.materials.append(finish)


def construction_frame(width, height, foundation_z, stone, timber, plank, bevel):
    top = height * 0.34
    block("Unfinished shaft", (0, 0, (foundation_z + top) / 2),
          (width * 0.72, width * 0.72, top - foundation_z), stone, bevel)
    ledge = height * 0.39
    for x in (-1, 1):
        for y in (-1, 1):
            position = (x * width * 0.45, y * width * 0.45, (ledge + foundation_z) / 2)
            block("Scaffold post", position, (width * 0.06, width * 0.06, ledge - foundation_z), timber)
        block("Scaffold plank", (x * width * 0.46, 0, ledge), (width * 0.19, width * 1.04, height * 0.019), plank)
        block("Scaffold brace", (0, x * width * 0.45, ledge * 0.71), (width * 0.93, width * 0.055, height * 0.024), timber)


def broken_masonry(width, height, foundation_z, stone, light_stone, rng, bevel):
    for axis, count, across in ((0, 4, -0.34), (1, 4, 0.34)):
        for index in range(count):
            height_m = height * rng.uniform(0.13, 0.36)
            coordinates = [(index - (count - 1) / 2) * width * 0.163, across * width]
            size = [width * 0.153, width * 0.19]
            if axis == 1:
                coordinates.reverse()
                size.reverse()
            block("Broken wall", (*coordinates, foundation_z + height_m / 2), (*size, height_m), stone, bevel)
    for _ in range(7):
        x, y = (width * rng.uniform(-0.23, 0.26) for _ in range(2))
        tall = height * rng.uniform(0.022, 0.046)
        item = block("Rubble", (x, y, foundation_z + tall / 2), (width * 0.145, width * 0.13, tall), light_stone, bevel)
        item.rotation_euler.z = rng.uniform(-0.7, 0.7)


def build(shape, palette, seed, state=None):
    width, height = shape["footprint_m"], shape["height_m"]
    stone = material("Stone masonry", palette[2 % len(palette)], 0.88)
    light_stone = material("Dressed stone", palette[3 % len(palette)], 0.9)
    timber = material("Dark timber", palette[0], 0.75)
    plank = material("Timber infill", palette[4 % len(palette)], 0.73)
    shingles = material("Roof shingles", palette[1], 0.86)
    foundation_z = height * 0.08
    shaft_z = height * 0.58
    deck_z = height * 0.61
    eaves_z = height * 0.81
    bevel = min(width * 0.012, height * 0.008)
    block("Foundation", (0, 0, foundation_z / 2), (width, width, foundation_z), light_stone, bevel)
    randomizer = random.Random(seed)
    if state == "foundation":
        for offset in (-1, 0, 1):
            block("Stockpiled stone", (offset * width * 0.28, width * 0.24, foundation_z + height * 0.018),
                  (width * 0.22, width * 0.36, height * 0.036), stone, bevel)
        return
    if state == "framed":
        construction_frame(width, height, foundation_z, stone, timber, plank, bevel)
        return
    if state == "ruined":
        broken_masonry(width, height, foundation_z, stone, light_stone, randomizer, bevel)
        return
    block("Stone shaft", (0, 0, (foundation_z + shaft_z) / 2),
          (width * 0.72, width * 0.72, shaft_z - foundation_z), stone, bevel)
    block("Door", (0, -width * 0.367, foundation_z + height * 0.1),
          (width * 0.23, width * 0.045, height * 0.2), timber, bevel * 0.45)
    if state == "reinforced":
        for x in (-1, 1):
            for y in (-1, 1):
                block("Dressed stone buttress", (x * width * 0.38, y * width * 0.38, foundation_z + height * 0.15),
                      (width * 0.175, width * 0.175, height * 0.30), light_stone, bevel)
    for level in range(shape["levels"]):
        z = foundation_z + (shaft_z - foundation_z) * (level + 1) / (shape["levels"] + 1)
        for side in (-1, 1):
            block("Arrow slit", (side * width * 0.367, 0, z),
                  (width * 0.035, width * 0.09, height * 0.08), timber)
            block("Arrow slit", (0, side * width * 0.367, z + height * 0.02),
                  (width * 0.09, width * 0.035, height * 0.08), timber)
        block("Stone band", (0, 0, z - height * 0.075), (width * 0.75, width * 0.75, height * 0.025),
              light_stone, bevel * randomizer.uniform(0.5, 0.9))
    block("Cantilever deck", (0, 0, deck_z), (width * 1.14, width * 1.14, height * 0.065), timber, bevel)
    middle = (eaves_z + deck_z) / 2
    wall_height = eaves_z - deck_z
    for side in (-1, 1):
        for offset in (-1, 1):
            if state == "damaged" and (side, offset) == (-1, 1):
                continue
            block("Corner post", (side * width * 0.48, offset * width * 0.48, middle),
                  (width * 0.13, width * 0.13, wall_height), timber, bevel)
            block("Wall panel", (offset * width * 0.32, side * width * 0.46, middle),
                  (width * 0.33, width * 0.10, wall_height * 0.9), plank, bevel * 0.25)
            block("Wall panel", (side * width * 0.46, offset * width * 0.32, middle),
                  (width * 0.10, width * 0.33, wall_height * 0.9), plank, bevel * 0.25)
        if state != "damaged" or side != -1:
            block("Guard rail", (side * width * 0.49, 0, deck_z + wall_height * 0.22),
                  (width * 0.10, width, height * 0.03), timber)
            block("Guard rail", (0, side * width * 0.49, deck_z + wall_height * 0.22),
                  (width, width * 0.10, height * 0.03), timber)
    block("Roof trim", (0, 0, eaves_z), (width * 1.22, width * 1.22, height * 0.035), timber, bevel)
    roof_mesh(width * 1.33, eaves_z, height, shape["roof"], shingles, broken=state == "damaged")


def aim(obj, position):
    obj.rotation_euler = (Vector(position) - obj.location).to_track_quat("-Z", "Y").to_euler()


def add_area(name, location, power, size, target):
    light = bpy.data.lights.new(name, "AREA")
    light.energy, light.shape, light.size = power, "DISK", size
    obj = bpy.data.objects.new(name, light)
    bpy.context.collection.objects.link(obj)
    obj.location = location
    aim(obj, target)


def apply_materials(bindings, meshes, output):
    gltf_output = bpy.data.node_groups.new("glTF Material Output", "ShaderNodeTree")
    gltf_output.interface.new_socket(name="Occlusion", in_out="INPUT", socket_type="NodeSocketFloat")
    repeats = {}
    for slot, source in bindings.items():
        tiled_images = {}
        for role, filename in source["maps"].items():
            image = bpy.data.images.load(str(output / filename), check_existing=False)
            image.colorspace_settings.name = "sRGB" if role == "albedo" else "Non-Color"
            image.pack()
            image.filepath = "//" + filename
            tiled_images[role] = image
        for name in SURFACES[slot]:
            repeats[name] = source["repeat_m"]
            data = bpy.data.materials[name].node_tree
            shader = data.nodes.get("Principled BSDF")
            tex = {}
            for index, (role, image) in enumerate(tiled_images.items()):
                node = data.nodes.new("ShaderNodeTexImage")
                node.label, node.image = role, image
                node.location = (-580, 290 - index * 310)
                tex[role] = node
            normal = data.nodes.new("ShaderNodeNormalMap")
            normal.location = (-200, -20)
            channels = data.nodes.new("ShaderNodeSeparateColor")
            channels.mode = "RGB"
            channels.location = (-350, -330)
            ambient = data.nodes.new("ShaderNodeGroup")
            ambient.node_tree = gltf_output
            ambient.location = (-150, -440)
            data.links.new(tex["albedo"].outputs["Color"], shader.inputs["Base Color"])
            data.links.new(tex["normal"].outputs["Color"], normal.inputs["Color"])
            data.links.new(normal.outputs["Normal"], shader.inputs["Normal"])
            data.links.new(tex["orm"].outputs["Color"], channels.inputs["Color"])
            data.links.new(channels.outputs["Red"], ambient.inputs["Occlusion"])
            data.links.new(channels.outputs["Green"], shader.inputs["Roughness"])
            data.links.new(channels.outputs["Blue"], shader.inputs["Metallic"])
    for item in meshes:
        mesh = item.data
        if not any(finish.name in repeats for finish in mesh.materials):
            continue
        uv_layer = mesh.uv_layers.active or mesh.uv_layers.new(name="Material UV")
        for face in mesh.polygons:
            repeat = repeats.get(mesh.materials[face.material_index].name)
            if repeat is None:
                continue
            axis = max(range(3), key=lambda index: abs(face.normal[index]))
            u, v = ((1, 2), (0, 2), (0, 1))[axis]
            for index in face.loop_indices:
                position = item.matrix_world @ mesh.vertices[mesh.loops[index].vertex_index].co
                uv_layer.uv[index].vector = (position[u] / repeat, position[v] / repeat)


def main(request_path):
    request = json.loads(request_path.read_text(encoding="utf-8"))
    shape = request["shape"]
    output = request_path.parent
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    build(shape, request["palette"], request["seed"], request.get("state"))
    meshes = [item for item in bpy.context.scene.objects if item.type == "MESH"]
    bindings = request.get("materials", {})
    if bindings:
        bpy.context.view_layer.update()
        apply_materials(bindings, meshes, output)
    triangle_count = sum(sum(len(face.vertices) - 2 for face in item.data.polygons) for item in meshes)
    if triangle_count > shape["triangle_limit"]:
        raise ValueError(f"Triangle budget exceeded ({triangle_count})")
    for item in meshes:
        item.select_set(True)
    bpy.ops.export_scene.gltf(filepath=str(output / "watchtower.glb"), export_format="GLB", use_selection=True,
                              export_tangents=bool(bindings))

    scene = bpy.context.scene
    height, width = shape["height_m"], shape["footprint_m"]
    target = (0, 0, height * 0.5)
    camera_data = bpy.data.cameras.new("Orthographic camera")
    camera = bpy.data.objects.new("Orthographic camera", camera_data)
    bpy.context.collection.objects.link(camera)
    scene.camera = camera
    camera_data.type = "ORTHO"
    camera_data.ortho_scale = max(height * 1.24, width * 1.95)
    energy = max(height, width) ** 2
    add_area("Key", (-height, -height, height * 1.65), 43 * energy, height * 0.65, target)
    add_area("Fill", (height, height * 0.8, height * 1.1), 24 * energy, height, target)

    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 8
    scene.cycles.use_denoising = True
    scene.cycles.seed = request["seed"] % 2_147_483_647
    scene.render.resolution_x = scene.render.resolution_y = shape["sprite_px"] * 2
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.film_transparent = True
    scene.view_settings.view_transform = "Standard"
    directions = ("n", "ne", "e", "se", "s", "sw", "w", "nw")
    distance = max(width, height) * 2
    pivots = {}
    for direction in shape["directions"]:
        angle = directions.index(direction) * math.tau / len(directions)
        # Directions name where the front faces on screen, matching characters: the camera sits on the mirrored side.
        camera.location = (-math.sin(angle) * distance, math.cos(angle) * distance, height * 1.4)
        aim(camera, target)
        bpy.context.view_layer.update()
        ground = world_to_camera_view(scene, camera, Vector((0, 0, 0)))
        pivots[direction] = [round(ground.x * shape["sprite_px"], 4),
                             round((1 - ground.y) * shape["sprite_px"], 4)]
        scene.render.filepath = str(output / f"raw-{direction}.png")
        bpy.ops.render.render(write_still=True)
    scene.render.filepath = "//preview.png"
    bpy.ops.wm.save_as_mainfile(filepath=str(output / "watchtower.blend"))
    (output / "blender-result.json").write_text(
        json.dumps({"version": bpy.app.version_string, "triangles": triangle_count, "pivots": pivots,
                    "pixels_per_unit": shape["sprite_px"] / camera_data.ortho_scale}), encoding="utf-8"
    )


if __name__ == "__main__":
    main(Path(sys.argv[sys.argv.index("--") + 1]).resolve(strict=True))
