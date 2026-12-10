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
        elif geometry.pattern == "fireball":
            _fireball(painter, particles, colors, time, size)
        elif geometry.pattern == "fire-burst":
            _fire_burst(painter, particles, colors, time, size)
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
    # A fireball's pivot sits on its burning core, ahead of the trail, so engines aim the core.
    pivot_x = size * (FIREBALL_CORE if geometry.pattern == "fireball" else 0.5)
    metadata = SpriteMetadata(width=size, height=size, pivot_x=pivot_x, pivot_y=pivot_y,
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


FIREBALL_CORE = 0.7


def _heat(colors: tuple[str, ...], heat: float) -> str:
    """Pick a swatch by temperature. Swatches run from coolest (first) to hottest (last)."""
    return colors[max(0, min(len(colors) - 1, int(heat * len(colors))))]


def _fireball(draw: ImageDraw.ImageDraw, particles: Sequence[tuple[float, float, float, float]], colors: tuple[str, ...],
              time: float, size: int) -> None:
    cx, cy = size * FIREBALL_CORE, size * 0.5
    # Embers leave the core and stream west, cooling and shrinking with age. Each one is drawn twice per cycle.
    embers = []
    for spread, level, delay, weight in particles:
        for half in (0.0, 0.5):
            embers.append(((time * 2 + delay + half) % 1, spread, level, weight))
    for age, spread, level, weight in sorted(embers, reverse=True):
        x = cx - size * 0.66 * age ** 0.8
        y = cy + size * (spread - 0.5) * 0.3 * age + size * 0.04 * sin(tau * (age * 1.3 + level))
        radius = size * 0.15 * (0.55 + 0.45 * weight) * (1 - age) ** 1.1
        if radius < 0.7:
            if age < 0.97 and weight > 0.8:
                draw.point((round(x), round(y)), fill=_heat(colors, 0.5 - age * 0.5))
            continue
        _dot(draw, x, y, radius, _heat(colors, 0.95 - age * 1.1))
    flicker = sin(tau * time * 2)
    # Flame tongues wrap the shell, then three hot layers lean forward into the direction of travel.
    for index in range(7):
        angle = pi + (index - 3) * 0.36 + 0.16 * sin(tau * (time * 2 + index * 0.37))
        length = size * (0.2 + 0.06 * sin(tau * (time * 2 + index * 0.61)))
        tip = (cx + cos(angle) * length * 1.5, cy + sin(angle) * length * 1.05)
        base = size * 0.1
        draw.polygon([(round(cx + cos(angle + 1.1) * base), round(cy + sin(angle + 1.1) * base)),
                      (round(tip[0]), round(tip[1])),
                      (round(cx + cos(angle - 1.1) * base), round(cy + sin(angle - 1.1) * base))],
                     fill=_heat(colors, 0.4 if index % 2 else 0.6))
    for heat, scale, lead in ((0.5, 0.2, 0.0), (0.72, 0.15, 0.018), (0.88, 0.1, 0.03), (0.999, 0.055, 0.04)):
        r = size * scale * (1 + 0.06 * flicker)
        x = cx + size * lead
        draw.ellipse((round(x - r * 1.15), round(cy - r), round(x + r * 0.9), round(cy + r)), fill=_heat(colors, heat))


def _fire_burst(draw: ImageDraw.ImageDraw, particles: Sequence[tuple[float, float, float, float]], colors: tuple[str, ...],
                time: float, size: int) -> None:
    center = size * 0.5
    if time < 0.1:
        _dot(draw, center, center, size * 0.12, colors[-1])
    # Sparks fly outward and fall.
    for index, (spread, level, delay, weight) in enumerate(particles):
        angle = tau * (index / len(particles) + spread * 0.13)
        travel = min(1.0, time * 1.4) ** 0.55
        if time > 0.35 + 0.6 * weight:
            continue
        x = center + cos(angle) * size * (0.1 + 0.36 * weight) * travel
        y = center + sin(angle) * size * (0.08 + 0.3 * weight) * travel + size * 0.12 * time ** 2
        draw.point((round(x), round(y)), fill=_heat(colors, 0.98 - time))
        if weight > 0.7 and time < 0.5:
            draw.point((round(x + cos(angle)), round(y + sin(angle))), fill=_heat(colors, 0.9 - time))
    # Puffs of fire swell from the centre, rise and burn down from hot to smoke-dark.
    puffs = []
    for spread, level, delay, weight in particles[:11]:
        angle = tau * level
        offset = size * 0.16 * spread * min(1.0, time * 2.2)
        x = center + cos(angle) * offset
        y = center + sin(angle) * offset * 0.8 - size * 0.16 * time ** 1.3
        grow = sin(pi * min(1.0, (time + 0.08) * (1.05 + 0.25 * delay))) ** 0.6
        radius = size * (0.08 + 0.1 * weight) * grow
        heat = 1.0 - time * (0.9 + 0.4 * delay) - spread * 0.25
        puffs.append((heat, x, y, radius))
    for heat, x, y, radius in sorted(puffs):
        if radius >= 1 and heat > -0.05:
            _dot(draw, x, y, radius * 1.25, _heat(colors, max(0.0, heat - 0.3)))
    for heat, x, y, radius in sorted(puffs):
        if radius >= 1 and heat > 0.2:
            _dot(draw, x - radius * 0.15, y - radius * 0.15, radius * 0.75, _heat(colors, heat))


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
