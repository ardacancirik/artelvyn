# SPDX-License-Identifier: GPL-3.0-or-later
"""Save a self-contained Blender scene from a validated Artelvyn mesh."""
import json
import sys
from pathlib import Path

import bpy
from mathutils import Vector


def main():
    request = Path(sys.argv[sys.argv.index("--") + 1])
    settings = json.loads(request.read_text(encoding="utf-8"))
    directory = request.parent
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(directory / "reconstructed.glb"), import_pack_images=True)
    scene = bpy.context.scene
    obj, = [item for item in scene.objects if item.type == "MESH"]
    mesh = obj.data
    mesh.calc_loop_triangles()
    if len(mesh.loop_triangles) != settings["triangles"]:
        raise ValueError("Blender imported a different triangle count from the validated GLB")
    if settings["texture_px"] is not None:
        material, = mesh.materials
        shader, = [node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"]
        texture, = [link.from_node.image for link in shader.inputs["Base Color"].links if link.from_node.type == "TEX_IMAGE"]
        if not mesh.uv_layers or tuple(texture.size) != (settings["texture_px"], settings["texture_px"]):
            raise ValueError("Blender did not import the expected UV texture")
    elif not mesh.color_attributes:
        raise ValueError("Blender did not import the reconstructed vertex colors")

    bpy.ops.file.pack_all()
    if any(image.source in {"FILE", "TILED"} and not image.packed_files for image in bpy.data.images):
        raise ValueError("Every file-backed image needs to be packed in the editable scene")

    obj.name = obj.data.name = settings["asset_id"]
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.length_unit = "METERS"
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    center = sum((obj.matrix_world @ Vector(corner) for corner in obj.bound_box), Vector()) / 8
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                area.spaces.active.region_3d.view_location = center
                area.spaces.active.region_3d.view_distance = max(obj.dimensions) * 2.6
    bpy.ops.wm.save_as_mainfile(filepath=str(directory / "reconstruction.blend"), check_existing=False, compress=False)
    (directory / "blender-reconstruction-result.json").write_text(json.dumps({
        "blender_version": bpy.app.version_string,
    }), encoding="utf-8")


if __name__ == "__main__":
    main()
