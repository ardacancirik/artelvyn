from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from PIL import Image

from .domain import Finding, QAReport, TerrainSheet, TerrainSpec, TerrainTile
from .pixels import periodic_noise, rgb


CORNER_PAIRS = ((0, 1), (1, 2), (3, 2), (0, 3))


@dataclass(frozen=True)
class TerrainAtlas:
    sheet: TerrainSheet
    image: Image.Image
    collision: Image.Image
    preview: Image.Image


def generate_terrain(spec: TerrainSpec, seed: int, check: Callable[[], None]) -> TerrainAtlas:
    setting = spec.geometry
    size, variants = setting.tile_px, setting.variants
    rng = np.random.default_rng(seed)
    position = np.linspace(0, 1, size)
    x, y = position[None, :], position[:, None]
    fade_x = 4 * x * (1 - x)
    fade_y = 4 * y * (1 - y)
    fade = fade_x * fade_y
    foundations = [periodic_noise(rng, size, density) for density in (4, 8, 16)]
    surface_texture = 0.34 * foundations[0] + 0.36 * foundations[1] + 0.30 * foundations[2]
    effective_texture = (surface_texture - 0.5) * 1.45 + 0.5
    materials = [np.array([rgb(color) for color in surface.swatches], dtype=np.uint8)
                 for surface in (spec.base, spec.overlay)]
    atlas = np.zeros((size * 4, size * 4 * variants, 3), dtype=np.uint8)
    collision = np.zeros(atlas.shape[:2], dtype=np.uint8)
    tiles = []
    for code in range(16):
        flags = [(code >> corner) & 1 for corner in range(4)]
        nw, ne, se, sw = (flag * 2 - 1 for flag in flags)
        surface = (nw * (1 - x) + ne * x) * (1 - y) + (sw * (1 - x) + se * x) * y
        for variant in range(variants):
            check()
            detail = periodic_noise(rng, size, 5) - 0.5
            overlay = surface + detail * fade * 0.56 >= 0
            shade = np.clip(effective_texture + detail * fade * 0.45, 0, 0.999999)
            base_colors, overlay_colors = [palette[(shade * len(palette)).astype(int)] for palette in materials]
            pixels = np.where(overlay[..., None], overlay_colors, base_colors)
            tile_x = ((code % 4) * variants + variant) * size
            tile_y = (code // 4) * size
            region = np.s_[tile_y:tile_y + size, tile_x:tile_x + size]
            atlas[region] = pixels
            collision[region] = np.where(overlay, spec.overlay.blocking, spec.base.blocking).astype(np.uint8) * 255
            tiles.append(TerrainTile(code=code, variant=variant, x=tile_x, y=tile_y,
                                     corners=tuple(spec.overlay.id if flag else spec.base.id for flag in flags)))
    height, width = collision.shape
    sheet = TerrainSheet(width=width, height=height, geometry=setting, base=spec.base, overlay=spec.overlay,
                         tiles=tuple(tiles))
    demo = np.empty((size * 5, size * 7, 3), dtype=np.uint8)
    demo_regions = periodic_noise(rng, 8, 3)[:6] + np.linspace(-0.30, 0.30, 8)
    corners = demo_regions >= 0.5
    for row in range(5):
        for column in range(7):
            nw, ne, sw, se = corners[row:row + 2, column:column + 2].ravel()
            code = sum(int(flag) << index for index, flag in enumerate((nw, ne, se, sw)))
            tile = tiles[code * variants + int(rng.integers(variants))]
            demo[row * size:(row + 1) * size, column * size:(column + 1) * size] = (
                atlas[tile.y:tile.y + size, tile.x:tile.x + size]
            )
    return TerrainAtlas(sheet, Image.fromarray(atlas), Image.fromarray(collision), Image.fromarray(demo))


def validate_edges(result: TerrainAtlas, check: Callable[[], None]) -> QAReport:
    pixels, masks = np.asarray(result.image), np.asarray(result.collision)
    size = result.sheet.geometry.tile_px
    edges: dict[tuple[int, str, str], tuple[np.ndarray, np.ndarray]] = {}
    checks = 0
    for tile in result.sheet.tiles:
        check()
        if tile.x + size > result.sheet.width or tile.y + size > result.sheet.height:
            return _bad_edge("A tile rectangle extends outside the atlas")
        tile_pixels = pixels[tile.y:tile.y + size, tile.x:tile.x + size]
        tile_mask = masks[tile.y:tile.y + size, tile.x:tile.x + size]
        slices = (np.s_[0, :], np.s_[:, -1], np.s_[-1, :], np.s_[:, 0])
        for side, ((left, right), region) in enumerate(zip(CORNER_PAIRS, slices, strict=True)):
            key = (side % 2, tile.corners[left], tile.corners[right])
            contents = (tile_pixels[region], tile_mask[region])
            reference = edges.setdefault(key, contents)
            if not all(np.array_equal(actual, expected) for actual, expected in zip(contents, reference, strict=True)):
                return _bad_edge(f"Tile {tile.code} variant {tile.variant} has an incompatible edge or collision border")
            checks += 1
    return QAReport(passed=True, findings=(Finding(code="TERRAIN_EDGE_CHECKS", severity="info",
                                                  message=f"Verified {checks} terrain and collision edges."),))


def _bad_edge(message: str) -> QAReport:
    return QAReport(passed=False, findings=(Finding(code="TERRAIN_EDGE_MISMATCH", severity="error", message=message),))
