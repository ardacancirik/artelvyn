from __future__ import annotations

from collections import deque
from collections.abc import Callable, Sequence

import numpy as np
from PIL import Image

from .domain import AssetManifest, BiomeCell, BiomeInputs, BiomeLayout, BiomeObject, BiomeProp, BiomeSpec, ManifestArtifact, TerrainSheet
from .errors import ArtelvynError


def select_prop(manifest: AssetManifest, prop: BiomeProp) -> ManifestArtifact:
    candidates = [artifact for artifact in manifest.artifacts if artifact.sprite is not None
                  and artifact.media_type == "image/png" and artifact.role in {"sprite", "directional-sprite"}
                  and (prop.artifact is None or prop.artifact == artifact.path)]
    if len(candidates) != 1:
        raise ArtelvynError("INVALID_BIOME_PROP", f"Select one sprite PNG from {manifest.asset.asset_id}")
    return candidates[0]


def _route(cells: tuple[BiomeCell, ...], width: int, height: int, size: int,
           masks: dict[tuple[int, int], np.ndarray]) -> tuple[tuple[int, int], ...]:
    middle = size // 2
    band = slice(middle - 1, middle + 2)
    queue = deque((0, y) for y in range(height) if cells[y * width].walkable)
    previous: dict[tuple[int, int], tuple[int, int] | None] = dict.fromkeys(queue)
    while queue:
        x, y = position = queue.popleft()
        if x == width - 1:
            path = [position]
            while (parent := previous[path[-1]]) is not None:
                path.append(parent)
            return tuple(reversed(path))
        tile = masks[cells[y * width + x].atlas_cell]
        for dx, dy in ((1, 0), (0, -1), (0, 1), (-1, 0)):
            neighbor = nx, ny = x + dx, y + dy
            if not (0 <= nx < width and 0 <= ny < height) or neighbor in previous:
                continue
            next_cell = cells[ny * width + nx]
            if not next_cell.walkable:
                continue
            other = masks[next_cell.atlas_cell]
            if dx == 1:
                clear = not tile[band, middle:].any() and not other[band, :middle + 1].any()
            elif dx == -1:
                clear = not other[band, middle:].any() and not tile[band, :middle + 1].any()
            elif dy == 1:
                clear = not tile[middle:, band].any() and not other[:middle + 1, band].any()
            else:
                clear = not other[middle:, band].any() and not tile[:middle + 1, band].any()
            if clear:
                previous[neighbor] = position
                queue.append(neighbor)
    raise ArtelvynError("BIOME_ROUTE_BLOCKED", "The generated collision mask does not leave a continuous route")


def _shape(layout: str, vertices: np.ndarray, centerline: list[float], rows: np.ndarray, columns: np.ndarray,
           half: float, rng: np.random.Generator) -> np.ndarray:
    height, width = vertices.shape[0] - 1, vertices.shape[1] - 1
    if layout == "crossroads":
        crossing = [width / 2 + float(rng.integers(-2, 3))]
        for _ in range(height):
            crossing.append(float(np.clip(crossing[-1] + rng.choice((-1, 0, 0, 1)), 2 + half, width - 2 - half)))
        return vertices | (np.abs(columns - np.asarray(crossing)[:, None]) <= half)
    if layout == "clearing":
        center_x = width * float(rng.uniform(0.35, 0.65))
        center_y = centerline[int(round(center_x))]
        radius_x, radius_y = max(half + 2, width * 0.18), max(half + 1.5, height * 0.28)
        return vertices | (((columns - center_x) / radius_x) ** 2 + ((rows - center_y) / radius_y) ** 2 <= 1)
    if layout == "fork":
        start, end = int(width * 0.2), int(width * 0.8)
        low, high = 2 + half, height - 2 - half
        middle = centerline[(start + end) // 2]
        side = 1 if middle < height / 2 else -1
        gap = 2 * half + 3
        branch = list(centerline)
        for x in range(start, end + 1):
            # The second branch leaves and rejoins the road smoothly so both corridors stay connected.
            lift = gap * np.sin(np.pi * (x - start) / (end - start))
            branch[x] = float(np.clip(centerline[x] + side * lift, low, high))
        return vertices | (np.abs(rows - np.asarray(branch)) <= half)
    return vertices


def _order(pattern: str, cells: tuple[BiomeCell, ...], width: int, height: int, want_walkable: bool, count: int,
           rng: np.random.Generator) -> list[int]:
    order = [int(cell) for cell in rng.permutation(len(cells))]
    if pattern == "scatter":
        return order
    eligible = [cell for cell in order if cells[cell].walkable == want_walkable]
    if pattern == "edge":
        def border(cell: int) -> bool:
            x, y = cell % width, cell // width
            return any(cells[ny * width + nx].walkable != want_walkable
                       for nx in range(max(0, x - 1), min(width, x + 2)) for ny in range(max(0, y - 1), min(height, y + 2)))
        return sorted(eligible, key=lambda cell: not border(cell))
    centers = [(cell % width, cell // width) for cell in eligible[:max(1, -(-count // 5))]]
    return sorted(eligible, key=lambda cell: min(max(abs(cell % width - x), abs(cell // width - y)) for x, y in centers))


def compose_biome(spec: BiomeSpec, inputs: BiomeInputs, terrain: TerrainSheet, collision: Image.Image,
                  art: Sequence[ManifestArtifact], seed: int, check: Callable[[], None]) -> BiomeLayout:
    options = spec.geometry
    width, height = options.width, options.height
    size = terrain.geometry.tile_px
    ppu = terrain.geometry.pixels_per_unit
    masks, definitions = {}, {}
    collision_pixels = np.asarray(collision.convert("L")) > 0
    for tile in terrain.tiles:
        location = tile.x // size, tile.y // size
        definitions[tile.code, tile.variant] = location
        masks[location] = collision_pixels[tile.y:tile.y + size, tile.x:tile.x + size]
    if collision.size != (terrain.width, terrain.height) or len(definitions) != 16 * terrain.geometry.variants:
        raise ArtelvynError("INVALID_TERRAIN", "The approved tileset is missing terrain cells or collision data")

    rng = np.random.default_rng(seed)
    half = options.path_width / 2
    low, high = 2 + half, height - 2 - half
    centerline = [height / 2]
    for _ in range(width):
        centerline.append(float(np.clip(centerline[-1] + rng.choice((-1, 0, 0, 1)), low, high)))
    rows, columns = np.arange(height + 1)[:, None], np.arange(width + 1)[None, :]
    vertices = np.abs(rows - np.asarray(centerline)) <= half
    vertices = _shape(options.layout, vertices, centerline, rows, columns, half, rng)
    overlay = vertices if terrain.base.blocking else ~vertices
    code_map = overlay[:-1, :-1] + 2 * overlay[:-1, 1:] + 4 * overlay[1:, 1:] + 8 * overlay[1:, :-1]
    cells = []
    middle = size // 2
    for row in code_map:
        check()
        for code in row:
            variant = int(rng.integers(terrain.geometry.variants))
            atlas_cell = definitions[int(code), variant]
            center = masks[atlas_cell][middle - 1:middle + 2, middle - 1:middle + 2]
            cells.append(BiomeCell(code=int(code), variant=variant, atlas_cell=atlas_cell, walkable=not center.any()))
    cells = tuple(cells)
    route = _route(cells, width, height, size, masks)
    props = _place_props(spec, inputs, cells, art, rng, size, ppu, check)
    return BiomeLayout(width=width, height=height, tile_px=size, pixels_per_unit=ppu, terrain_manifest=inputs.terrain_manifest,
                       cells=cells, route=route, spawn=route[0], goal=route[-1], props=props)


def _place_props(spec: BiomeSpec, inputs: BiomeInputs, cells: tuple[BiomeCell, ...], art: Sequence[ManifestArtifact],
                 rng: np.random.Generator, size: int, ppu: float, check: Callable[[], None]) -> tuple[BiomeObject, ...]:
    occupied: list[tuple[int, int, int]] = []
    placed = []
    width, height = spec.geometry.width, spec.geometry.height
    for index, (specification, manifest, artifact) in enumerate(zip(spec.props, inputs.prop_manifests, art, strict=True)):
        sprite = artifact.sprite
        assert sprite is not None
        if sprite.pixels_per_unit <= 0:
            raise ArtelvynError("INVALID_BIOME_PROP", "The prop needs a positive scale")
        ratio = ppu / sprite.pixels_per_unit
        count = 0
        for cell in _order(specification.pattern, cells, width, height, specification.area == "walkable",
                           specification.count, rng):
            check()
            x, y = int(cell % width), int(cell // width)
            if cells[cell].walkable != (specification.area == "walkable"):
                continue
            px = (x + 0.5) * size - sprite.pivot_x * ratio
            py = (y + 0.5) * size - sprite.pivot_y * ratio
            if not (0 <= px <= width * size - sprite.width * ratio and 0 <= py <= height * size - sprite.height * ratio):
                continue
            if any(max(abs(x - tx), abs(y - ty)) < max(spacing, specification.spacing)
                   for tx, ty, spacing in occupied):
                continue
            occupied.append((x, y, specification.spacing))
            placed.append(BiomeObject(cell=(x, y), source_manifest=manifest, source_artifact=artifact.sha256,
                                      texture=f"props/prop-{index:02}.png", sprite=sprite))
            count += 1
            if count == specification.count:
                break
        if count < specification.count:
            raise ArtelvynError("BIOME_PLACEMENT_LIMIT", f"Only {count} of {specification.count} props fit for {artifact.path}")
    return tuple(placed)


def preview_biome(layout: BiomeLayout, atlas: Image.Image, textures: dict[str, Image.Image],
                  check: Callable[[], None]) -> Image.Image:
    size = layout.tile_px
    # Render a review image within the PNG decoder limit without changing layout coordinates.
    preview_tile = min(size, 1024 // max(layout.width, layout.height))
    scale = preview_tile / size
    image = Image.new("RGBA", (layout.width * preview_tile, layout.height * preview_tile))
    regions = {}
    for index, cell in enumerate(layout.cells):
        if index % layout.width == 0:
            check()
        if cell.atlas_cell not in regions:
            x, y = cell.atlas_cell
            region = atlas.crop((x * size, y * size, (x + 1) * size, (y + 1) * size))
            regions[cell.atlas_cell] = region.resize((preview_tile, preview_tile), Image.Resampling.NEAREST)
        image.paste(regions[cell.atlas_cell], (index % layout.width * preview_tile, index // layout.width * preview_tile))
    rendered = {}
    for item in sorted(layout.props, key=lambda obj: (obj.cell[1], obj.cell[0])):
        check()
        ratio = scale * layout.pixels_per_unit / item.sprite.pixels_per_unit
        if item.texture not in rendered:
            sprite = textures[item.texture]
            resized = max(1, round(sprite.width * ratio)), max(1, round(sprite.height * ratio))
            rendered[item.texture] = sprite.resize(resized, Image.Resampling.NEAREST)
        position = tuple(round((index + 0.5) * preview_tile - pivot * ratio)
                         for index, pivot in zip(item.cell, (item.sprite.pivot_x, item.sprite.pivot_y), strict=True))
        image.alpha_composite(rendered[item.texture], position)
    return image
