from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from random import Random

import numpy as np
from PIL import Image, ImageDraw

from .domain import Finding, ParallaxLayer, ParallaxLayout, ParallaxSpec, QAReport
from .pixels import rgb


RGB = tuple[int, int, int]
LAYERS = ("sky", "clouds", "mountains", "foreground")
LIGHTING = {
    "day": ("#386E9B", "#E3E4BC", "#FFF2BF", "#CBDEDD", "#728CA0", "#344F68", "#203941"),
    "dusk": ("#293354", "#F5B284", "#FFE6A7", "#C7858B", "#82728F", "#484D70", "#252C45"),
    "night": ("#0D1530", "#4C527B", "#F1E3D0", "#5B6383", "#4B5577", "#333E61", "#171F38"),
}
SEASON_COLOR = {"summer": "#345C59", "autumn": "#854D45", "winter": "#72929F"}


@dataclass(frozen=True)
class ParallaxRender:
    layout: ParallaxLayout
    images: tuple[Image.Image, ...]
    preview: Image.Image


def _blend(a: RGB, b: RGB, weight: float) -> RGB:
    return tuple(round(x * (1 - weight) + y * weight) for x, y in zip(a, b, strict=True))


def _sky(size: tuple[int, int], upper: RGB, horizon: RGB, light: RGB, night: bool, rng: Random) -> Image.Image:
    width, height = size
    x, y = np.meshgrid(np.arange(width), np.arange(height))
    dither = np.array(((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5)))
    levels = np.clip(np.floor(y / max(1, height - 1) * 28 + dither[y % 4, x % 4] / 16) / 28, 0, 1)
    shade = np.rint(np.asarray(upper) + levels[:, :, None] * (np.asarray(horizon) - upper)).astype(np.uint8)
    image = Image.fromarray(shade).convert("RGBA")
    painter = ImageDraw.Draw(image)
    if night:
        for _ in range(max(14, width // 9)):
            painter.point((rng.randrange(3, width - 3), rng.randrange(3, height * 3 // 5)), fill=_blend(horizon, light, rng.uniform(0.15, 0.8)))
    radius = max(4, height // (15 if night else 12))
    cx, cy = int(width * rng.uniform(0.32, 0.7)), height * (1 if night else 2) // 7
    painter.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=light)
    if night:
        painter.ellipse((cx - radius // 2, cy - radius - 1, cx + radius + 3, cy + radius // 2),
                        fill=_blend(upper, horizon, cy / height))
    return image


def _clouds(size: tuple[int, int], color: RGB, light: RGB, rng: Random) -> Image.Image:
    width, height = size
    image = Image.new("RGBA", size)
    painter = ImageDraw.Draw(image)
    for _ in range(max(4, width // (height // 2))):
        x, y = rng.randrange(width), rng.randrange(height // 7, height // 2)
        length = rng.randrange(max(8, height // 7), height // 3)
        thick = max(2, height // rng.randrange(20, 36))
        for repeat in (-width, 0, width):
            left = x + repeat
            painter.polygon(((left - thick, y), (left, y - thick), (left + length // 4, y - thick),
                             (left + length // 3, y - thick * 2), (left + length // 2, y - thick * 2),
                             (left + length * 2 // 3, y - thick), (left + length, y - thick),
                             (left + length + thick, y)), fill=color)
            painter.line((left + length // 3, y - thick * 2, left + length // 2, y - thick * 2),
                         fill=_blend(color, light, 0.25))
    return image


def _mountains(size: tuple[int, int], distant: RGB, near: RGB, snow: RGB, winter: bool, rng: Random) -> Image.Image:
    width, height = size
    image = Image.new("RGBA", size)
    painter = ImageDraw.Draw(image)
    peaks = max(4, width // max(20, height // 2))
    for base, ink in ((0.65, distant), (0.76, near)):
        ridge = [(0, round(height * base))]
        for index in range(peaks):
            edge = round(width * (index + 1) / peaks)
            left = ridge[-1][0]
            peak = left + round((edge - left) * rng.uniform(0.3, 0.68))
            top = round(height * (base - rng.uniform(0.06, 0.26)))
            ridge.extend(((peak, top), (edge, round(height * base))))
        painter.polygon((*ridge, (width, height), (0, height)), fill=ink)
        for index in range(1, len(ridge), 2):
            px, py = ridge[index]
            left, ground = ridge[index - 1]
            right = ridge[index + 1][0]
            painter.polygon(((left, ground), (px, py), (px - (px - left) // 3, ground + height // 14)),
                            fill=_blend(ink, snow, 0.14))
            if winter:
                cap_y = py + max(2, (ground - py) // 4)
                painter.polygon(((px, py), (px + (right - px) // 4, cap_y), (px, cap_y + height // 48),
                                 (px - (px - left) // 4, cap_y)), fill=_blend(ink, snow, 0.54))
    return image


def _foreground(size: tuple[int, int], landscape: str, season: str, ink: RGB, light: RGB, night: bool,
                rng: Random) -> Image.Image:
    width, height = size
    image = Image.new("RGBA", size)
    painter = ImageDraw.Draw(image)
    floor = height * 9 // 10
    accent = _blend(ink, rgb(SEASON_COLOR[season]), 0.43)
    painter.rectangle((0, floor, width, height), fill=ink)
    step = max(10, height // (14 if landscape == "forest" else 8))
    for origin in range(0, width - step // 2, step):
        x = origin + rng.randrange(-step // 4, step // 4 + 1)
        top = floor - rng.randrange(height // 10, height // 3)
        spread = rng.randrange(max(3, step // 3), step + 1)
        secondary = rng.randrange(3) == 0
        color = accent if secondary else ink
        for repeat in (-width, 0, width):
            center = x + repeat
            if landscape == "city":
                left, right = center - spread // 2, center + spread // 2
                painter.rectangle((left, top + spread // 2, right, floor), fill=color)
                painter.polygon(((left - 1, top + spread // 2), (center, top), (right + 1, top + spread // 2)), fill=ink)
                if night and spread >= 6 and secondary:
                    y = min(top + spread, floor - 3)
                    painter.rectangle((center - 1, y, center, y + 2), fill=_blend(ink, light, 0.62))
            else:
                painter.rectangle((center - 1, top + spread // 2, center + 1, floor), fill=ink)
                for level in range(3):
                    start = top + level * (floor - top) // 4
                    tip = start + max(3, (floor - top) * 2 // 5)
                    breadth = max(2, spread * (level + 2) // 4)
                    painter.polygon(((center, start), (center - breadth, tip), (center + breadth, tip)), fill=color)
                if season == "winter" and secondary:
                    painter.line((center, top, center - spread // 2, top + (floor - top) * 2 // 5), fill=accent)
    return image


def generate_parallax(spec: ParallaxSpec, palette: tuple[str, ...], seed: int, check: Callable[[], None]) -> ParallaxRender:
    shape = spec.geometry
    size = (shape.width_px, shape.height_px)
    upper, horizon, light, cloud, distant, near, ink = map(rgb, LIGHTING[shape.time_of_day])
    swatches = sorted(map(rgb, palette), key=sum)
    horizon = _blend(horizon, swatches[-1], 0.14)
    near = _blend(near, swatches[len(swatches) // 2], 0.16)
    ink = _blend(ink, swatches[0], 0.20)
    night = shape.time_of_day == "night"
    rng = Random(seed)
    images = [_sky(size, upper, horizon, light, night, rng)]
    check()
    images.append(_clouds(size, cloud, light, rng))
    check()
    images.append(_mountains(size, distant, near, light, shape.season == "winter", rng))
    check()
    images.append(_foreground(size, shape.landscape, shape.season, ink, light, night, rng))
    preview = Image.new("RGBA", size)
    for image in images:
        image.paste(image.crop((0, 0, 1, size[1])), (size[0] - 1, 0))
        preview.alpha_composite(image)
    layers = tuple(ParallaxLayer(name=name, texture=f"{name}.png", scroll_x=speed)
                   for name, speed in zip(LAYERS, shape.scroll_x, strict=True))
    layout = ParallaxLayout(width_px=size[0], height_px=size[1], repeat_x_px=size[0], layers=layers)
    return ParallaxRender(layout, tuple(images), preview)


def validate_parallax(render: ParallaxRender, check: Callable[[], None]) -> QAReport:
    findings = []
    expected = (render.layout.width_px, render.layout.height_px)
    for layer, image in zip(render.layout.layers, render.images, strict=True):
        check()
        if image.mode != "RGBA" or image.size != expected:
            findings.append(Finding(code="PARALLAX_DIMENSIONS", severity="error", message=f"{layer.name} has invalid dimensions or mode"))
            continue
        pixels = np.asarray(image)
        if not np.array_equal(pixels[:, 0], pixels[:, -1]):
            findings.append(Finding(code="PARALLAX_SEAM", severity="error", message=f"{layer.name} does not repeat across its edges"))
        alpha = set(np.unique(pixels[:, :, 3]))
        required = {255} if layer.name == "sky" else {0, 255}
        if alpha != required:
            findings.append(Finding(code="PARALLAX_ALPHA", severity="error", message=f"{layer.name} has invalid alpha coverage"))
    return QAReport(passed=not findings, findings=tuple(findings))
