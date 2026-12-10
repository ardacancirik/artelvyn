from __future__ import annotations

import json
import struct
from collections.abc import Iterator
from math import ceil

import numpy as np
from PIL import Image

from .domain import AnimatedCompositeLayout, AnimationSheet, BiomeLayout, MaterialMaps, ParallaxLayout, SpriteMetadata, StructureModule, TerrainSheet
from .pixels import rgb


def _texture(path: str) -> str:
    return f'[ext_resource type="Texture2D" path={json.dumps(path)} id="texture"]'


def _sprite_properties(sprite: SpriteMetadata) -> list[str]:
    return [
        "texture_filter = 1",
        "centered = false",
        f"offset = Vector2({-sprite.pivot_x}, {-sprite.pivot_y})",
        f"metadata/artelvyn_pixels_per_unit = {sprite.pixels_per_unit}",
        f"metadata/artelvyn_direction = {json.dumps(sprite.direction)}",
    ]


def sprite_scene(texture_path: str, sprite: SpriteMetadata) -> bytes:
    lines = ['[gd_scene load_steps=2 format=3]', '', _texture(texture_path), '',
             '[node name="ArtelvynSprite" type="Sprite2D"]',
             'texture = ExtResource("texture")', *_sprite_properties(sprite)]
    return ("\n".join(lines) + "\n").encode()


def _animation_events(sheet: AnimationSheet) -> str:
    markers = [f'{index}: PackedStringArray(' + ', '.join(map(json.dumps, frame.events)) + ')'
               for index, frame in enumerate(sheet.frames) if frame.events]
    return 'metadata/artelvyn_frame_events = {' + ', '.join(markers) + '}'


def animation_scene(texture_path: str, sheet: AnimationSheet) -> bytes:
    cel = sheet.cel
    lines = [f'[gd_scene load_steps={len(sheet.frames) + 3} format=3]', '', _texture(texture_path), '']
    frames = []
    for index, frame in enumerate(sheet.frames):
        source = f'frame_{index}'
        lines.extend([f'[sub_resource type="AtlasTexture" id="{source}"]',
                      'atlas = ExtResource("texture")',
                      f'region = Rect2({frame.x}, {frame.y}, {cel.width}, {cel.height})',
                      'filter_clip = true', ''])
        frames.append(f'{{"duration": {frame.duration_ms}.0, "texture": SubResource("{source}")}}')
    loop = 'true' if sheet.loop else 'false'
    lines.extend(['[sub_resource type="SpriteFrames" id="animation"]',
                  'animations = [{"frames": [', ',\n'.join(frames),
                  f'], "loop": {loop}, "name": &"default", "speed": 1000.0}}]', '',
                  '[node name="ArtelvynAnimation" type="AnimatedSprite2D"]',
                  'sprite_frames = SubResource("animation")',
                  *_sprite_properties(cel),
                  _animation_events(sheet)])
    return ("\n".join(lines) + "\n").encode()


def layered_animation_scene(layout: AnimatedCompositeLayout) -> bytes:
    sheet, cel = layout.sheet, layout.sheet.cel
    behind = [(f"Layer_{item.name.replace('-', '_')}", item.texture) for item in layout.layers if item.depth == "behind"]
    front = [(f"Layer_{item.name.replace('-', '_')}", item.texture) for item in layout.layers if item.depth == "in-front"]
    layers = [*behind, ("Base", layout.base_texture), *front]
    lines = [f'[gd_scene load_steps={len(layers) + 3} format=3]', '']
    for node, texture in layers:
        lines.append(f'[ext_resource type="Texture2D" path={json.dumps(texture)} id="{node}"]')
    times = ', '.join(f'{frame.start_ms / 1000:.3f}' for frame in sheet.frames)
    transitions = ', '.join('1.0' for _ in sheet.frames)
    rectangles = [f'Rect2({frame.x}, {frame.y}, {cel.width}, {cel.height})' for frame in sheet.frames]
    keys = (f'{{"times": PackedFloat32Array({times}), "transitions": PackedFloat32Array({transitions}), '
            f'"update": 1, "values": [{", ".join(rectangles)}]}}')
    lines.extend(['', '[sub_resource type="Animation" id="clip"]', 'resource_name = "default"',
                  f'length = {sheet.duration_ms / 1000:.3f}', f'loop_mode = {int(sheet.loop)}'])
    for index, (node, _) in enumerate(layers):
        lines.extend([f'tracks/{index}/type = "value"', f'tracks/{index}/path = NodePath("{node}:region_rect")',
                      f'tracks/{index}/interp = 0', f'tracks/{index}/keys = {keys}'])
    starts = ', '.join(str(frame.start_ms) for frame in sheet.frames)
    lines.extend(['', '[sub_resource type="AnimationLibrary" id="library"]',
                  '_data = {&"default": SubResource("clip")}', '', '[node name="LayeredEquipment" type="Node2D"]',
                  f'metadata/artelvyn_frame_starts_ms = PackedInt32Array({starts})', _animation_events(sheet)])
    for node, _ in layers:
        lines.extend(['', f'[node name="{node}" type="Sprite2D" parent="."]', f'texture = ExtResource("{node}")',
                      'region_enabled = true', f'region_rect = {rectangles[0]}', 'region_filter_clip_enabled = true',
                      *_sprite_properties(cel)])
    lines.extend(['', '[node name="AnimationPlayer" type="AnimationPlayer" parent="."]',
                  'libraries = {&"": SubResource("library")}'])
    return ("\n".join(lines) + "\n").encode()


def parallax_scene(layout: ParallaxLayout) -> bytes:
    repeat_times = ceil(1920 / layout.repeat_x_px) + 1
    lines = [f'[gd_scene load_steps={len(layout.layers) + 1} format=3]', '']
    for layer in layout.layers:
        lines.append(f'[ext_resource type="Texture2D" path={json.dumps(layer.texture)} id={json.dumps(layer.name)}]')
    lines.extend(['', '[node name="ArtelvynParallax" type="Node2D"]',
                  'texture_filter = 1', 'z_index = -100'])
    for layer in layout.layers:
        name = layer.name.capitalize()
        lines.extend(['', f'[node name="{name}" type="Parallax2D" parent="."]',
                      f'scroll_scale = Vector2({layer.scroll_x}, 0)',
                      f'repeat_size = Vector2({layout.repeat_x_px}, 0)', f'repeat_times = {repeat_times}', '',
                      f'[node name="Texture" type="Sprite2D" parent="{name}"]', 'centered = false',
                      f'texture = ExtResource("{layer.name}")'])
    return ("\n".join(lines) + "\n").encode()


def structure_scene(module: StructureModule) -> bytes:
    lines = [f'[gd_scene load_steps={len(module.collision) + 2} format=3]', '',
             '[ext_resource type="PackedScene" path="prop.glb" id="mesh"]']
    for index, collider in enumerate(module.collision):
        size = ', '.join(map(str, collider.size_m))
        lines.extend(['', f'[sub_resource type="BoxShape3D" id="box_{index}"]', f'size = Vector3({size})'])
    lines.extend(['', '[node name="ArtelvynModule" type="StaticBody3D"]',
                  f'metadata/artelvyn_grid_m = {module.grid_m}', '',
                  '[node name="Mesh" parent="." instance=ExtResource("mesh")]'])
    for index, collider in enumerate(module.collision):
        center = ', '.join(map(str, collider.center_m))
        lines.extend(['', f'[node name="Collision{index}" type="CollisionShape3D" parent="."]',
                      f'position = Vector3({center})', f'shape = SubResource("box_{index}")'])
    lines.extend(['', '[node name="Sockets" type="Node3D" parent="."]'])
    for socket in module.sockets:
        position = ', '.join(map(str, socket.position_m))
        lines.extend(['', f'[node name="{socket.name.capitalize()}" type="Marker3D" parent="Sockets"]',
                      f'position = Vector3({position})', f'metadata/artelvyn_outward = "{socket.outward}"'])
    return ("\n".join(lines) + "\n").encode()


def _collision_rectangles(tile: np.ndarray) -> Iterator[tuple[int, int, int, int]]:
    active: dict[tuple[int, int], int] = {}
    for row in range(len(tile) + 1):
        spans = {}
        if row < len(tile):
            transitions = np.flatnonzero(np.diff(tile[row], prepend=0, append=0)).tolist()
            spans = {(x0, x1): active.get((x0, x1), row)
                     for x0, x1 in zip(transitions[::2], transitions[1::2], strict=True)}
        for (x0, x1), top in active.items():
            if (x0, x1) not in spans:
                yield x0, top, x1, row
        active = spans


def terrain_tileset(texture_path: str, sheet: TerrainSheet, collision: Image.Image) -> bytes:
    size = sheet.geometry.tile_px
    half = size / 2
    terrain_ids = {sheet.base.id: 0, sheet.overlay.id: 1}
    image = np.asarray(collision.convert("L"))
    lines = ['[gd_resource type="TileSet" load_steps=3 format=3]', '', _texture(texture_path), '',
             '[sub_resource type="TileSetAtlasSource" id="terrain_atlas"]', 'texture = ExtResource("texture")',
             f'texture_region_size = Vector2i({size}, {size})']
    corner_names = ("top_left_corner", "top_right_corner", "bottom_right_corner", "bottom_left_corner")
    for tile in sheet.tiles:
        path = f'{tile.x // size}:{tile.y // size}/0'
        corners = [terrain_ids[corner] for corner in tile.corners]
        center = int(sum(corners) >= 2)
        lines.extend([f'{path} = 0', f'{path}/terrain_set = 0', f'{path}/terrain = {center}'])
        region = image[tile.y:tile.y + size, tile.x:tile.x + size]
        for index, (x0, y0, x1, y1) in enumerate(_collision_rectangles(region)):
            points = (x0, y0, x1, y0, x1, y1, x0, y1)
            coords = ', '.join(f'{point - half:g}' for point in points)
            lines.append(f'{path}/physics_layer_0/polygon_{index}/points = PackedVector2Array({coords})')
        for corner, value in zip(corner_names, corners, strict=True):
            lines.append(f'{path}/terrains_peering_bit/{corner} = {value}')
    lines.extend(['', '[resource]', f'tile_size = Vector2i({size}, {size})', 'uv_clipping = true',
                  'terrain_set_0/mode = 1'])
    if sheet.base.blocking or sheet.overlay.blocking:
        lines.append('physics_layer_0/collision_layer = 1')
    for index, surface in enumerate((sheet.base, sheet.overlay)):
        channels = ', '.join(f'{channel / 255:.6f}' for channel in rgb(surface.swatches[len(surface.swatches) // 2]))
        lines.extend([f'terrain_set_0/terrain_{index}/name = {json.dumps(surface.id)}',
                      f'terrain_set_0/terrain_{index}/color = Color({channels}, 1)'])
    lines.extend(['sources/0 = SubResource("terrain_atlas")',
                  f'metadata/artelvyn_pixels_per_unit = {sheet.geometry.pixels_per_unit}'])
    return ("\n".join(lines) + "\n").encode()


def biome_scene(layout: BiomeLayout) -> bytes:
    textures = dict.fromkeys(item.texture for item in layout.props)
    textures = {path: f"prop_{index}" for index, path in enumerate(textures)}
    lines = [f'[gd_scene load_steps={len(textures) + 2} format=3]', '',
             '[ext_resource type="TileSet" path="terrain.tres" id="terrain"]']
    for path, identifier in textures.items():
        lines.append(f'[ext_resource type="Texture2D" path={json.dumps(path)} id="{identifier}"]')
    # Godot 4.6 TileMapLayer format 0 has a 16-bit header and six little-endian fields per cell.
    data = bytearray(2)
    for index, cell in enumerate(layout.cells):
        data.extend(struct.pack('<6h', index % layout.width, index // layout.width, 0, *cell.atlas_cell, 0))
    rows = [', '.join(str(value) for value in data[index:index + 48]) for index in range(0, len(data), 48)]
    lines.extend(['', '[node name="ArtelvynBiome" type="Node2D"]', 'texture_filter = 1', '',
                  '[node name="Terrain" type="TileMapLayer" parent="."]',
                  'tile_map_data = PackedByteArray(' + ',\n'.join(rows) + ')', 'tile_set = ExtResource("terrain")'])
    size = layout.tile_px
    for name, (x, y) in (("Spawn", layout.route[0]), ("Goal", layout.route[-1])):
        lines.extend(['', f'[node name="{name}" type="Marker2D" parent="."]',
                      f'position = Vector2({(x + 0.5) * size}, {(y + 0.5) * size})'])
    if layout.props:
        lines.extend(['', '[node name="Props" type="Node2D" parent="."]', 'z_index = 1', 'y_sort_enabled = true'])
    for index, item in enumerate(layout.props):
        x, y = item.cell
        ratio = layout.pixels_per_unit / item.sprite.pixels_per_unit
        lines.extend(['', f'[node name="Prop_{index:03}" type="Sprite2D" parent="Props"]',
                      f'position = Vector2({(x + 0.5) * size}, {(y + 0.5) * size})', f'scale = Vector2({ratio}, {ratio})',
                      f'texture = ExtResource("{textures[item.texture]}")', *_sprite_properties(item.sprite)])
    return ("\n".join(lines) + "\n").encode()


def material_resource(maps: MaterialMaps) -> bytes:
    textures = (("albedo", maps.albedo), ("normal", maps.normal), ("orm", maps.orm))
    lines = ['[gd_resource type="ORMMaterial3D" load_steps=4 format=3]', '']
    for identifier, texture in textures:
        lines.append(f'[ext_resource type="Texture2D" path={json.dumps(texture)} id="{identifier}"]')
    lines.extend(['', '[resource]', 'albedo_texture = ExtResource("albedo")', 'normal_enabled = true',
                  'normal_texture = ExtResource("normal")', 'orm_texture = ExtResource("orm")',
                  f'metadata/artelvyn_repeat_metres = {maps.geometry.repeat_m}',
                  f'metadata/artelvyn_relief_metres = {maps.geometry.relief_m}'])
    return ("\n".join(lines) + "\n").encode()
