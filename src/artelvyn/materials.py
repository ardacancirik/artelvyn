from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from PIL import Image

from .domain import Finding, MaterialMaps, MaterialSpec, QAReport
from .pixels import periodic_noise, rgb


@dataclass(frozen=True)
class MaterialTextures:
    maps: MaterialMaps
    samples: dict[str, Image.Image]
    preview: Image.Image


DEFAULT_ROUGHNESS = {"stone": 0.83, "wood": 0.76, "earth": 0.91, "metal": 0.42}


def _pattern(name: str, x: np.ndarray, y: np.ndarray, coarse: np.ndarray, grain: np.ndarray,
             grit: np.ndarray) -> np.ndarray:
    if name == "stone":
        rows = y * 4 + 0.07 * (coarse - 0.5)
        columns = x * 4 + 0.25 * (1 - np.cos(np.pi * rows)) + 0.17 * (coarse - 0.5)
        seam = np.minimum(np.abs(rows - np.round(rows)), np.abs(columns - np.round(columns)))
        bevel = np.clip((seam - 0.025) / 0.10, 0.0, 1.0)
        return 0.22 * coarse + bevel * (0.48 + 0.18 * grain + 0.10 * grit)
    if name == "wood":
        rings = 0.5 + 0.5 * np.sin(np.pi * 2 * (x * 11 + 1.42 * coarse + 0.18 * grain))
        return 0.54 * rings + 0.29 * coarse + 0.17 * grit
    if name == "earth":
        return 0.43 * coarse + 0.32 * grain + 0.25 * grit
    seams = (0.5 + 0.5 * np.cos(np.pi * 2 * (x * 3 + 0.02 * grain))) ** 12
    return 0.52 + 0.31 * seams + 0.13 * grit


def _image(values: np.ndarray, *, bits: int = 8) -> Image.Image:
    limits = ((0, 1), (0, 1)) + ((0, 0),) * (values.ndim - 2)
    padded = np.pad(np.clip(values, 0, 1), limits, mode="wrap")
    maximum = (1 << bits) - 1
    dtype = np.uint16 if bits == 16 else np.uint8
    return Image.fromarray(np.rint(padded * maximum).astype(dtype))


def generate_material(spec: MaterialSpec, palette: tuple[str, ...], seed: int,
                      check: Callable[[], None]) -> MaterialTextures:
    geometry = spec.geometry
    size = geometry.texture_px
    check()
    rng = np.random.default_rng(seed)
    uv = np.arange(size - 1, dtype=np.float64) / (size - 1)
    coarse, grain, grit = [periodic_noise(rng, size, density)[:-1, :-1] for density in (4, 12, 31)]
    height = np.clip(_pattern(geometry.pattern, uv[None, :], uv[:, None], coarse, grain, grit), 0.0, 1.0)
    tones = np.array([rgb(color) for color in spec.swatches or palette], dtype=np.float64) / 255
    stops = np.linspace(0, 1, len(tones))
    shade = np.clip(height * 0.72 + coarse * 0.24 + grit * 0.04, 0.0, 1.0)
    albedo = np.stack([np.interp(shade, stops, channel) for channel in tones.T], axis=-1)
    check()
    half_step = geometry.relief_m * (size - 1) / (2 * geometry.repeat_m)
    dx = half_step * (np.roll(height, -1, 1) - np.roll(height, 1, 1))
    dy = half_step * (np.roll(height, -1, 0) - np.roll(height, 1, 0))
    normal = np.stack((-dx, dy, np.ones_like(height)), axis=-1)
    normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
    roughness = geometry.roughness if geometry.roughness is not None else DEFAULT_ROUGHNESS[geometry.pattern]
    roughness_map = np.clip(roughness + (grain - 0.5) * 0.17, 0.0, 1.0)
    metallic = geometry.metallic if geometry.metallic is not None else float(geometry.pattern == "metal")
    metallic_map = np.full_like(height, metallic)
    radius = max(1, size // 64)
    blur = sum(np.roll(height, offset, axis) for axis in (0, 1) for offset in (-radius, radius)) / 4
    cavity = np.clip((blur - height) * 1.2, 0.0, 0.8)
    occlusion = 1 - cavity * min(1.0, geometry.relief_m / 0.015)
    orm = np.stack((occlusion, roughness_map, metallic_map), axis=-1)
    lighting = np.clip(normal @ np.array([-0.37, 0.43, 0.82]), 0.0, 1.0)
    preview = _image(albedo * (0.49 + 0.51 * lighting[..., None]) * (0.72 + 0.28 * occlusion[..., None]))
    check()
    samples = {"albedo": _image(albedo), "normal": _image(normal * 0.5 + 0.5), "height": _image(height, bits=16),
               "roughness": _image(roughness_map), "metallic": _image(metallic_map), "occlusion": _image(occlusion),
               "orm": _image(orm)}
    return MaterialTextures(MaterialMaps(geometry=geometry), samples, preview)


def validate_material(textures: MaterialTextures, check: Callable[[], None]) -> QAReport:
    size = textures.maps.geometry.texture_px
    findings = []
    for name, image in textures.samples.items():
        check()
        data = np.asarray(image)
        if image.size != (size, size) or not np.array_equal(data[0], data[-1]) or not np.array_equal(data[:, 0], data[:, -1]):
            findings.append(Finding(code="MATERIAL_SEAM", severity="error", message=f"The {name} map has an invalid border"))
    channels = np.asarray(textures.samples["orm"])
    if any(not np.array_equal(channels[..., index], np.asarray(textures.samples[name]))
           for index, name in enumerate(textures.maps.orm_channels)):
        findings.append(Finding(code="INVALID_ORM", severity="error", message="The packed ORM channels differ from the source maps"))
    normal = np.asarray(textures.samples["normal"]).astype(np.float64) / 127.5 - 1
    if np.max(np.abs(np.linalg.norm(normal, axis=-1) - 1)) > 0.008 or normal[..., 2].min() <= 0:
        findings.append(Finding(code="INVALID_NORMAL", severity="error", message="The tangent-space normals are invalid"))
    if textures.samples["height"].mode != "I;16":
        findings.append(Finding(code="INVALID_HEIGHT", severity="error", message="The height map must use 16-bit samples"))
    return QAReport(passed=not findings, findings=tuple(findings))
