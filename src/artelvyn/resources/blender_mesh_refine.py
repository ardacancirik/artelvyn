# SPDX-License-Identifier: GPL-3.0-or-later
"""Retopologize a dense mesh and bake its surface into a full glTF PBR texture set."""
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree


def import_meshes(path, name):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(path), import_pack_images=True)
    added = [item for item in bpy.data.objects if item not in before]
    if any(item.type == "ARMATURE" or any(mod.type == "ARMATURE" for mod in item.modifiers) for item in added):
        raise ValueError("Refine static meshes. Skinned characters keep their authored topology.")
    meshes = [item for item in added if item.type == "MESH"]
    if not meshes:
        raise ValueError(f"{path.name} contains no mesh")
    helpers = [item.name for item in added if item.type != "MESH"]
    bpy.ops.object.select_all(action="DESELECT")
    for item in meshes:
        item.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    # Bake parent transforms into the meshes before the join removes the other objects.
    bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
    if len(meshes) > 1:
        bpy.ops.object.join()
    obj = bpy.context.view_layer.objects.active
    for name in helpers:
        if name in bpy.data.objects:
            bpy.data.objects.remove(bpy.data.objects[name])
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    obj.name = name
    return obj


def principled(material):
    nodes = [node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"] if material.use_nodes else []
    return nodes[0] if nodes else None


def prepare_source_materials(obj):
    """Give every face a principled material so the bake reads base color, roughness and metallic."""
    if not obj.data.materials:
        material = bpy.data.materials.new("Source surface")
        material.use_nodes = True
        obj.data.materials.append(material)
    for slot, material in enumerate(obj.data.materials):
        if material is None:
            material = obj.data.materials[slot] = bpy.data.materials.new(f"Source surface {slot}")
        material.use_nodes = True
        shader = principled(material)
        if shader is None:
            raise ValueError(f"Material {material.name} needs a Principled BSDF")
        colors = obj.data.color_attributes
        if colors and not shader.inputs["Base Color"].links:
            node = material.node_tree.nodes.new("ShaderNodeVertexColor")
            node.layer_name = colors.active_color_name or colors[0].name
            material.node_tree.links.new(node.outputs["Color"], shader.inputs["Base Color"])


def finite(obj):
    coordinates = np.empty(len(obj.data.vertices) * 3, dtype=np.float64)
    obj.data.vertices.foreach_get("co", coordinates)
    return len(coordinates) > 0 and bool(np.isfinite(coordinates).all())


def quadriflow(obj, target_faces, symmetry, preserve_sharp):
    before = len(obj.data.polygons)
    backup = obj.data.copy()
    try:
        result = bpy.ops.object.quadriflow_remesh(
            target_faces=target_faces, use_mesh_symmetry=symmetry == "x", use_preserve_sharp=preserve_sharp,
            use_preserve_boundary=True, seed=0, mode="FACES")
        # QuadriFlow occasionally returns vertices at NaN, which would leave nothing for the bake to hit.
        succeeded = "FINISHED" in result and len(obj.data.polygons) != before and finite(obj)
    except RuntimeError:
        succeeded = False
    if succeeded:
        bpy.data.meshes.remove(backup)
    else:
        failed, obj.data = obj.data, backup
        if failed.users == 0:
            bpy.data.meshes.remove(failed)
    return succeeded


def reduce_part(obj, target_faces, symmetry, preserve_sharp, diagonal):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    closed = open_edges(obj) == 0
    if quadriflow(obj, target_faces, symmetry, preserve_sharp):
        if closed and open_edges(obj):
            # QuadriFlow can leave small gaps on noisy scans. Closed inputs stay closed.
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.mesh.fill_holes(sides=0)
            bpy.ops.mesh.select_all(action="DESELECT")
            bpy.ops.mesh.select_face_by_sides(number=4, type="GREATER")
            bpy.ops.mesh.quads_convert_to_tris()
            bpy.ops.object.mode_set(mode="OBJECT")
        return "quadriflow"
    # Parts with holes or self-contact become a voxel shell reduced to the same face budget.
    obj.data.remesh_voxel_size = diagonal / 220
    obj.data.use_remesh_preserve_volume = True
    bpy.ops.object.voxel_remesh()
    modifier = obj.modifiers.new("Budget", "DECIMATE")
    modifier.ratio = min(1.0, target_faces * 2 / max(1, sum(len(p.vertices) - 2 for p in obj.data.polygons)))
    modifier.use_symmetry = symmetry == "x"
    modifier.symmetry_axis = "X"
    bpy.ops.object.modifier_apply(modifier=modifier.name)
    if not finite(obj):
        raise RuntimeError(f"Remeshing {obj.name} produced invalid vertex positions")
    return "voxel-decimate"


def remesh(obj, target_faces, symmetry, preserve_sharp, sharp_angle, diagonal):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    # Imported glTF splits vertices along UV seams, so weld them into closed shells first.
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.remove_doubles(threshold=diagonal * 1e-5)
    bpy.ops.mesh.normals_make_consistent(inside=False)
    bpy.ops.mesh.separate(type="LOOSE")
    bpy.ops.object.mode_set(mode="OBJECT")
    parts = list(bpy.context.selected_objects)
    areas = {part: sum(polygon.area for polygon in part.data.polygons) for part in parts}
    total = sum(areas.values()) or 1
    methods = set()
    original = obj.name
    kept = []
    for part in parts:
        for name in [item.name for item in part.data.attributes if not item.name.startswith(".") and item.name != "position"]:
            part.data.attributes.remove(part.data.attributes[name])
        part.data.use_mirror_x = symmetry == "x"
        if areas[part] / total < 0.002:
            bpy.data.objects.remove(part)
            continue
        kept.append(part.name)
        # QuadriFlow handles one shell at a time, so each part gets a share of the budget by surface area.
        methods.add(reduce_part(part, max(24, round(target_faces * areas[part] / total)), symmetry, preserve_sharp, diagonal))
    # Removed parts invalidate their Python references, so look the survivors up by name.
    remaining = [bpy.data.objects[name] for name in kept if name in bpy.data.objects]
    bpy.ops.object.select_all(action="DESELECT")
    for part in remaining:
        part.select_set(True)
    keep = next((part for part in remaining if part.name == original), remaining[0])
    bpy.context.view_layer.objects.active = keep
    if len(remaining) > 1:
        bpy.ops.object.join()
    keep.name = keep.data.name = original
    bpy.ops.object.shade_smooth()
    if preserve_sharp:
        bpy.ops.object.shade_smooth_by_angle(angle=math.radians(sharp_angle), keep_sharp_edges=True)
    return keep, "+".join(sorted(methods))


def unwrap(obj, keep_existing):
    if keep_existing and obj.data.uv_layers:
        return
    while obj.data.uv_layers:
        obj.data.uv_layers.remove(obj.data.uv_layers[0])
    obj.data.uv_layers.new(name="UVMap")
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.01, scale_to_bounds=True)
    bpy.ops.uv.pack_islands(margin=0.01)
    bpy.ops.object.mode_set(mode="OBJECT")


SENTINEL = (1.0, 0.0, 1.0, 1.0)


def new_image(name, size, color_space):
    image = bpy.data.images.new(name, size, size, alpha=False, float_buffer=False)
    image.colorspace_settings.name = color_space
    image.generated_color = SENTINEL
    return image


def island_mask(obj, size):
    """Rasterize the UV triangles to find the texels the bake must cover."""
    mask = np.zeros((size, size), dtype=bool)
    uv = obj.data.uv_layers.active.data
    obj.data.calc_loop_triangles()
    ys, xs = np.mgrid[0:size, 0:size]
    centers = np.stack(((xs + 0.5) / size, (ys + 0.5) / size), axis=-1)
    for triangle in obj.data.loop_triangles:
        a, b, c = (np.array(uv[index].uv) for index in triangle.loops)
        low = np.clip(np.floor(np.minimum(np.minimum(a, b), c) * size).astype(int), 0, size - 1)
        high = np.clip(np.ceil(np.maximum(np.maximum(a, b), c) * size).astype(int), 0, size - 1)
        window = centers[low[1]:high[1] + 1, low[0]:high[0] + 1]
        area = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
        if abs(area) < 1e-12:
            continue
        w0 = ((b[0] - window[..., 0]) * (c[1] - window[..., 1]) - (c[0] - window[..., 0]) * (b[1] - window[..., 1])) / area
        w1 = ((c[0] - window[..., 0]) * (a[1] - window[..., 1]) - (a[0] - window[..., 0]) * (c[1] - window[..., 1])) / area
        inside = (w0 >= 0) & (w1 >= 0) & (w0 + w1 <= 1)
        mask[low[1]:high[1] + 1, low[0]:high[0] + 1] |= inside
    return mask


def emission_pass(materials, socket):
    """Route one principled input to an emission shader for a lighting-free bake. Returns an undo list."""
    restore = []
    for material in materials:
        tree = material.node_tree
        shader = principled(material)
        output = next(node for node in tree.nodes if node.type == "OUTPUT_MATERIAL" and node.is_active_output)
        previous = output.inputs["Surface"].links[0].from_socket if output.inputs["Surface"].links else None
        emission = tree.nodes.new("ShaderNodeEmission")
        source = shader.inputs[socket]
        if source.links:
            tree.links.new(source.links[0].from_socket, emission.inputs["Color"])
        else:
            value = source.default_value
            emission.inputs["Color"].default_value = tuple(value) if hasattr(value, "__len__") else (value, value, value, 1)
        tree.links.new(emission.outputs["Emission"], output.inputs["Surface"])
        restore.append((tree, emission, output, previous))
    return restore


def undo(restore):
    for tree, emission, output, previous in restore:
        tree.nodes.remove(emission)
        if previous is not None:
            tree.links.new(previous, output.inputs["Surface"])


def bake(kind, image, low_tree, settings):
    node = low_tree.nodes["Bake target"]
    node.image = image
    low_tree.nodes.active = node
    bpy.ops.object.bake(type=kind, use_selected_to_active=True, cage_extrusion=settings["cage"],
                        max_ray_distance=settings["reach"], margin=settings["margin"], margin_type="EXTEND",
                        normal_space="TANGENT", use_clear=True)


def pixels(image):
    return np.array(image.pixels[:], dtype=np.float32).reshape(image.size[1], image.size[0], 4)


def build_material(low, base, normal, orm):
    material = bpy.data.materials.new(f"{low.name} PBR")
    material.use_nodes = True
    material.use_backface_culling = True
    tree = material.node_tree
    shader = principled(material)
    texture = lambda image, x, y: _texture(tree, image, x, y)
    tree.links.new(texture(base, -700, 300).outputs["Color"], shader.inputs["Base Color"])
    normal_map = tree.nodes.new("ShaderNodeNormalMap")
    tree.links.new(texture(normal, -700, -300).outputs["Color"], normal_map.inputs["Color"])
    tree.links.new(normal_map.outputs["Normal"], shader.inputs["Normal"])
    split = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(texture(orm, -700, 0).outputs["Color"], split.inputs["Color"])
    tree.links.new(split.outputs["Green"], shader.inputs["Roughness"])
    tree.links.new(split.outputs["Blue"], shader.inputs["Metallic"])
    # The glTF exporter reads ambient occlusion from this named group, and packs it with roughness and metallic.
    group = bpy.data.node_groups.get("glTF Material Output") or bpy.data.node_groups.new("glTF Material Output", "ShaderNodeTree")
    if "Occlusion" not in group.interface.items_tree:
        group.interface.new_socket("Occlusion", in_out="INPUT", socket_type="NodeSocketFloat")
    settings = tree.nodes.new("ShaderNodeGroup")
    settings.node_tree = group
    tree.links.new(split.outputs["Red"], settings.inputs["Occlusion"])
    low.data.materials.clear()
    low.data.materials.append(material)
    return material


def _texture(tree, image, x, y):
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    node.location = (x, y)
    return node


def open_edges(obj):
    import bmesh
    mesh = bmesh.new()
    mesh.from_mesh(obj.data)
    count = sum(1 for edge in mesh.edges if edge.is_boundary)
    mesh.free()
    return count


def deviation(high, low, depsgraph):
    tree = BVHTree.FromObject(high, depsgraph)
    low_tree = BVHTree.FromObject(low, depsgraph)
    outward = [tree.find_nearest(vertex.co)[3] for vertex in low.data.vertices]
    step = max(1, len(high.data.vertices) // 20000)
    inward = [low_tree.find_nearest(high.data.vertices[index].co)[3] for index in range(0, len(high.data.vertices), step)]
    distances = np.array(outward + inward, dtype=np.float64)
    return float(distances.max()), float(distances.mean())


def render_preview(low, directory):
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "TEXTURE"
    scene.render.resolution_x = scene.render.resolution_y = 192
    scene.render.film_transparent = False
    scene.world = scene.world or bpy.data.worlds.new("Preview")
    scene.world.color = (0.82, 0.83, 0.86)
    corners = [low.matrix_world @ Vector(corner) for corner in low.bound_box]
    center = sum(corners, Vector()) / 8
    radius = max((corner - center).length for corner in corners)
    camera = bpy.data.objects.new("Preview camera", bpy.data.cameras.new("Preview camera"))
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = radius * 2.2
    scene.collection.objects.link(camera)
    scene.camera = camera
    for index, azimuth in enumerate((0, 90, 180, 270)):
        angle = math.radians(azimuth)
        direction = Vector((math.sin(angle), -math.cos(angle), 0.45)).normalized()
        camera.location = center + direction * radius * 4
        camera.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
        scene.render.filepath = str(directory / f"preview-{index}.png")
        bpy.ops.render.render(write_still=True)
    bpy.data.objects.remove(camera)


def main():
    request = Path(sys.argv[sys.argv.index("--") + 1])
    settings = json.loads(request.read_text(encoding="utf-8"))
    directory = request.parent
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"

    high = import_meshes(directory / settings["source"], f"{settings['asset_id']}-source")
    prepare_source_materials(high)
    high.data.calc_loop_triangles()
    source_triangles = len(high.data.loop_triangles)
    if settings.get("low"):
        low = import_meshes(directory / settings["low"], settings["asset_id"])
        method = "artist-mesh"
    else:
        method = None
        low = high.copy()
        low.data = high.data.copy()
        low.name = settings["asset_id"]
        scene.collection.objects.link(low)
        low.data.materials.clear()
        for attribute in list(low.data.color_attributes):
            low.data.color_attributes.remove(attribute)
    corners = [Vector(corner) for corner in high.bound_box]
    diagonal = (Vector(map(max, *corners)) - Vector(map(min, *corners))).length
    if not settings.get("low"):
        low, method = remesh(low, settings["target_faces"], settings["symmetry"], settings["preserve_sharp"],
                             settings["sharp_angle_deg"], diagonal)
        low.name = settings["asset_id"]
    unwrap(low, keep_existing=bool(settings.get("low")))

    size = settings["texture_px"]
    bake_settings = {"cage": diagonal * 0.02, "reach": diagonal * 0.06, "margin": max(4, size // 128)}
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = settings["samples"]
    scene.render.bake.use_pass_direct = scene.render.bake.use_pass_indirect = False

    target = bpy.data.materials.new("Bake target")
    target.use_nodes = True
    node = target.node_tree.nodes.new("ShaderNodeTexImage")
    node.name = "Bake target"
    low.data.materials.clear()
    low.data.materials.append(target)
    bpy.ops.object.select_all(action="DESELECT")
    high.select_set(True)
    low.select_set(True)
    bpy.context.view_layer.objects.active = low

    sources = [material for material in high.data.materials if material is not None]
    images = {}
    for name, socket, space in (("base-color", "Base Color", "sRGB"), ("roughness", "Roughness", "Non-Color"),
                                ("metallic", "Metallic", "Non-Color")):
        images[name] = new_image(name, size, space)
        restore = emission_pass(sources, socket)
        try:
            bake("EMIT", images[name], target.node_tree, bake_settings)
        finally:
            undo(restore)
    images["normal"] = new_image("normal", size, "Non-Color")
    bake("NORMAL", images["normal"], target.node_tree, bake_settings)
    images["occlusion"] = new_image("occlusion", size, "Non-Color")
    scene.cycles.samples = max(settings["samples"], 32)
    bake("AO", images["occlusion"], target.node_tree, bake_settings)

    orm = new_image("orm", size, "Non-Color")
    packed = np.ones((size, size, 4), dtype=np.float32)
    packed[..., 0] = pixels(images["occlusion"])[..., 0]
    packed[..., 1] = pixels(images["roughness"])[..., 0]
    packed[..., 2] = pixels(images["metallic"])[..., 0]
    orm.pixels[:] = packed.ravel()
    mask = island_mask(low, size)
    base = pixels(images["base-color"])
    missed = (base[..., 0] > 0.99) & (base[..., 1] < 0.01) & (base[..., 2] > 0.99) & mask
    missed_ratio = float(missed.sum() / max(1, mask.sum()))
    uv_usage = float(mask.mean())
    outputs = {"base-color": images["base-color"], "normal": images["normal"], "orm": orm}
    for name, image in outputs.items():
        image.filepath_raw = str(directory / f"{name}.png")
        image.file_format = "PNG"
        image.save()
        image.pack()

    build_material(low, images["base-color"], images["normal"], orm)
    low.data.calc_loop_triangles()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    largest, average = deviation(high, low, depsgraph)

    bpy.ops.object.select_all(action="DESELECT")
    low.select_set(True)
    bpy.context.view_layer.objects.active = low
    bpy.ops.export_scene.gltf(filepath=str(directory / "refined.glb"), export_format="GLB", use_selection=True,
                              export_yup=True, export_apply=True, export_materials="EXPORT", export_image_format="AUTO",
                              export_extras=False, export_animations=False, export_tangents=True)
    high.hide_set(True)
    high.hide_render = True
    render_preview(low, directory)
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(directory / "refined.blend"), check_existing=False, compress=True)
    (directory / "mesh-refine-result.json").write_text(json.dumps({
        "blender_version": bpy.app.version_string, "method": method, "source_triangles": source_triangles,
        "triangles": len(low.data.loop_triangles), "quads": sum(1 for polygon in low.data.polygons if polygon.loop_total == 4),
        "faces": len(low.data.polygons), "open_edges": open_edges(low), "diagonal": diagonal, "max_deviation": largest, "mean_deviation": average,
        "missed_texels": missed_ratio, "uv_usage": uv_usage,
    }), encoding="utf-8")


if __name__ == "__main__":
    main()
