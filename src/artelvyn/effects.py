from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from math import cos, isqrt, pi, sin, tau
from random import Random

from PIL import Image, ImageDraw

from .domain import AnimationSheet, EffectSpec, Finding, QAReport, SheetFrame, SpriteMetadata
from .pixels import png_bytes, validate_sprite
from .storage import digest


@dataclass(frozen=True)
class EffectClip:
    sheet: AnimationSheet
    atlas: Image.Image
    cels: tuple[Image.Image, ...]
    pngs: tuple[bytes, ...]


def _phase(time: float, delay: float, loop: bool) -> float:
    return (time - delay) % 1 if loop else time - delay


def _dot(draw: ImageDraw.ImageDraw, x: float, y: float, radius: float, color: str) -> None:
    draw.ellipse((round(x - radius), round(y - radius), round(x + radius), round(y + radius)), fill=color)


def generate_effect(spec: EffectSpec, palette: tuple[str, ...], seed: int, check: Callable[[], None]) -> EffectClip:
    geometry = spec.geometry
    colors = spec.swatches or palette
    size, count = geometry.sprite_px, geometry.frames
    rng = Random(seed)
    particles = [(rng.uniform(0.15, 0.85), rng.uniform(0.16, 0.82), rng.random(), rng.uniform(0.45, 1.0))
                 for _ in range(15)]
    columns = isqrt(count - 1) + 1
    rows = (count + columns - 1) // columns
    atlas = Image.new("RGBA", (size * columns, size * rows))
    prepared = []
    entries = []
    cel_images = []
    start = 0
    duration, remainder = divmod(geometry.duration_ms, count)
    for index in range(count):
        check()
        time = index / count
        image = Image.new("RGBA", (size, size))
        painter = ImageDraw.Draw(image)
        if geometry.pattern == "sparkle":
            _sparkles(painter, particles, colors, time, geometry.loop, size)
        elif geometry.pattern == "smoke":
            _smoke(painter, particles, colors, time, geometry.loop, size)
        elif geometry.pattern == "water-ripple":
            _ripples(painter, colors, time, geometry.loop, size)
        else:
            _leaves(painter, particles, colors, time, geometry.loop, size)
        x, y = index % columns * size, index // columns * size
        atlas.paste(image, (x, y))
        png = png_bytes(image)
        ticks = duration + int(index < remainder)
        entries.append(SheetFrame(name=f"frame-{index:03d}", x=x, y=y, start_ms=start, duration_ms=ticks,
                                 source_artifact=digest(png), events=spec.markers.get(index, ())))
        start += ticks
        cel_images.append(image)
        prepared.append(png)
    pivot_y = size * (0.79 if geometry.pattern == "smoke" else 0.5)
    metadata = SpriteMetadata(width=size, height=size, pivot_x=size * 0.5, pivot_y=pivot_y,
                              pixels_per_unit=geometry.pixels_per_unit, direction="e")
    sheet = AnimationSheet(width=atlas.width, height=atlas.height, cel=metadata, loop=geometry.loop,
                          duration_ms=geometry.duration_ms, frames=tuple(entries))
    return EffectClip(sheet, atlas, tuple(cel_images), tuple(prepared))


def _sparkles(draw: ImageDraw.ImageDraw, particles: Sequence[tuple[float, float, float, float]], colors: tuple[str, ...],
              time: float, loop: bool, size: int) -> None:
    for x, y, delay, weight in particles:
        phase = _phase(time, delay * (1.0 if loop else 0.41), loop)
        if not 0 < phase < 1:
            continue
        pulse = sin(pi * phase) ** 4 * weight
        if pulse < 0.24:
            continue
        px, py = round(x * size), round(y * size)
        radius = max(1, round(size * 0.067 * pulse))
        color = colors[min(len(colors) - 1, int(pulse * len(colors)))]
        draw.line((px - radius, py, px + radius, py), fill=color)
        draw.line((px, py - radius, px, py + radius), fill=color)
        draw.point((px, py), fill=colors[-1])


def _smoke(draw: ImageDraw.ImageDraw, particles: Sequence[tuple[float, float, float, float]], colors: tuple[str, ...],
           time: float, loop: bool, size: int) -> None:
    visible = []
    for scatter, level, delay, weight in particles:
        age = _phase(time, delay * (1.0 if loop else 0.36), loop)
        if 0 <= age < 0.98:
            visible.append((age, scatter, level, weight))
    for age, scatter, level, weight in sorted(visible, reverse=True):
        radius = size * (0.035 + 0.12 * sin(pi * age)) * weight
        x = size * (0.49 + (scatter - 0.5) * age * 0.57 + sin(age * tau + level) * 0.07)
        y = size * (0.78 - 0.64 * age + (level - 0.5) * 0.10)
        color = colors[min(len(colors) - 1, int((1 - age) * len(colors)))]
        _dot(draw, x, y, radius, color)
        if age < 0.68:
            _dot(draw, x - radius * 0.24, y - radius * 0.22, radius * 0.52, colors[min(len(colors) - 1, 1)])


def _ripples(draw: ImageDraw.ImageDraw, colors: tuple[str, ...], time: float, loop: bool, size: int) -> None:
    for delay in (0.0, 0.26, 0.52):
        phase = _phase(time, delay, loop)
        if not 0.03 <= phase < 0.98:
            continue
        x = size * (0.035 + 0.41 * phase)
        y = x * 0.48
        center = size * 0.5
        color = colors[min(len(colors) - 1, int((1 - phase) * len(colors)))]
        draw.ellipse((round(center - x), round(center - y), round(center + x), round(center + y)),
                     outline=color, width=max(1, round(size * 0.036 * (1 - phase))))


def _leaves(draw: ImageDraw.ImageDraw, particles: Sequence[tuple[float, float, float, float]], colors: tuple[str, ...],
            time: float, loop: bool, size: int) -> None:
    for offset, level, delay, weight in particles:
        age = _phase(time, delay * (1.0 if loop else 0.42), loop)
        if not 0.045 < age < 0.955:
            continue
        x = size * (offset + 0.12 * sin(tau * (age + level)))
        y = size * (0.08 + 0.83 * age)
        angle = tau * (age + level)
        radius = max(1.0, 0.057 * weight * size * sin(pi * age)**0.38)
        points = [(round(x + cos(angle + index * pi / 2) * radius * (1.0 if index % 2 == 0 else 0.48)),
                   round(y + sin(angle + index * pi / 2) * radius * (1.0 if index % 2 == 0 else 0.48)))
                  for index in range(4)]
        draw.polygon(points, fill=colors[min(len(colors) - 1, int(level * len(colors)))])


def validate_effect(clip: EffectClip, palette: tuple[str, ...], check: Callable[[], None]) -> QAReport:
    findings = []
    visible = False
    for index, frame in enumerate(clip.cels):
        check()
        if frame.getbbox() is None:
            continue
        visible = True
        review = validate_sprite(frame, (clip.sheet.cel.width, clip.sheet.cel.height), palette)
        for issue in review.findings:
            if issue.severity == "error":
                findings.append(issue.model_copy(update={"message": f"Frame {index}: {issue.message}"}))
    if not visible:
        findings.append(Finding(code="EMPTY_EFFECT", severity="error", message="Every effect frame is transparent"))
    return QAReport(passed=not findings, findings=tuple(findings))
