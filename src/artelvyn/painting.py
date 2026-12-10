"""Compose hand-painted pixel layers into an animation sheet. Every pixel comes from the spec; nothing is rendered."""
from __future__ import annotations

from collections.abc import Callable
from math import isqrt

from PIL import Image

from .domain import AnimationSheet, PaintedGeometry, PaintedSpriteSpec, SheetFrame, SpriteMetadata
from .effects import EffectClip
from .pixels import png_bytes, rgb
from .storage import digest


def _outline(image: Image.Image, color: tuple[int, int, int]) -> Image.Image:
    """Draw a one-pixel line on transparent pixels that touch the silhouette on a side."""
    width, height = image.size
    alpha = image.getchannel("A").load()
    result = image.copy()
    pixels = result.load()
    for y in range(height):
        for x in range(width):
            if alpha[x, y]:
                continue
            if any(0 <= x + dx < width and 0 <= y + dy < height and alpha[x + dx, y + dy]
                   for dx, dy in ((0, 1), (-1, 0), (1, 0), (0, -1))):
                pixels[x, y] = (*color, 255)
    return result


def paint_frame(geometry: PaintedGeometry, index: int) -> Image.Image:
    layers = {layer.name: layer for layer in geometry.layers}
    colors = {key: (*rgb(value), 255) for key, value in geometry.legend.items()}
    image = Image.new("RGBA", (geometry.width, geometry.height))
    pixels = image.load()
    for placement in geometry.frames[index].layers:
        layer = layers[placement.layer]
        for row_index, row in enumerate(layer.rows):
            y = layer.y + placement.dy + row_index
            if not 0 <= y < geometry.height:
                continue
            for column, key in enumerate(row):
                x = layer.x + placement.dx + column
                if key != "." and 0 <= x < geometry.width:
                    pixels[x, y] = colors[placement.swap.get(key, key)]
    if geometry.outline is not None:
        image = _outline(image, rgb(geometry.legend[geometry.outline]))
    return image


def assemble_clip(cels, durations, events, pivot, pixels_per_unit, direction, loop) -> EffectClip:
    """Pack equal-size frames into a near-square atlas with timing, events and sprite metadata."""
    width, height = cels[0].size
    count = len(cels)
    columns = isqrt(count - 1) + 1
    rows = (count + columns - 1) // columns
    atlas = Image.new("RGBA", (width * columns, height * rows))
    entries, pngs = [], []
    start = 0
    for index, (image, duration, frame_events) in enumerate(zip(cels, durations, events, strict=True)):
        x, y = index % columns * width, index // columns * height
        atlas.paste(image, (x, y))
        png = png_bytes(image)
        entries.append(SheetFrame(name=f"frame-{index:03d}", x=x, y=y, start_ms=start, duration_ms=duration,
                                  source_artifact=digest(png), events=tuple(frame_events)))
        start += duration
        pngs.append(png)
    metadata = SpriteMetadata(width=width, height=height, pivot_x=pivot[0], pivot_y=pivot[1],
                              pixels_per_unit=pixels_per_unit, direction=direction)
    sheet = AnimationSheet(width=atlas.width, height=atlas.height, cel=metadata, loop=loop, duration_ms=start,
                           frames=tuple(entries))
    return EffectClip(sheet, atlas, tuple(cels), tuple(pngs))


def paint_frames(spec: PaintedSpriteSpec, check: Callable[[], None]) -> EffectClip:
    geometry = spec.geometry
    cels = []
    for index in range(len(geometry.frames)):
        check()
        cels.append(paint_frame(geometry, index))
    return assemble_clip(cels, [frame.duration_ms for frame in geometry.frames], [frame.events for frame in geometry.frames],
                         geometry.pivot, geometry.pixels_per_unit, geometry.direction, geometry.loop)
