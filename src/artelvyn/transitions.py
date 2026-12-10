"""Palette-safe sprite transitions between two approved views of a structure."""
from __future__ import annotations

import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
from PIL import Image

from .animation import FrameContent, layout_frames
from .domain import AnimationSheet, Finding, QAReport, StructureTransitionSpec, TransitionInputs
from .errors import ArtelvynError
from .pixels import png_bytes, rgb
from .storage import digest

BAYER = np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]], dtype=np.float64) / 16 + 1 / 32


@dataclass(frozen=True)
class TransitionClip:
    sheet: AnimationSheet
    atlas: Image.Image
    cels: tuple[Image.Image, ...]
    pngs: tuple[bytes, ...]


def _bounds(*alphas: np.ndarray) -> tuple[int, int]:
    rows = np.flatnonzero(np.any(np.logical_or.reduce(alphas), axis=1))
    if not rows.size:
        raise ArtelvynError("INVALID_FRAME", "Both transition states are empty in this direction")
    return int(rows[0]), int(rows[-1]) + 1


def _threshold(height: int, width: int) -> np.ndarray:
    return np.tile(BAYER, (height // 4 + 1, width // 4 + 1))[:height, :width]


def _dust_color(palette: Sequence[str]) -> np.ndarray:
    colors = np.array([rgb(color) for color in palette], dtype=np.float64)
    spread = colors.max(axis=1) - colors.min(axis=1)
    lightness = colors.mean(axis=1)
    # Dust reads best as a light, low-saturation swatch from the style palette.
    return np.array([*colors[int(np.argmin(spread + np.abs(lightness - 175)))].astype(np.uint8), 255], dtype=np.uint8)


def transition_frame(start: np.ndarray, end: np.ndarray, progress: float, style: str, palette: Sequence[str],
                     rng: random.Random) -> np.ndarray:
    """Blend two RGBA arrays at a progress from 0 to 1 without introducing colors outside the inputs and the dust swatch."""
    if progress <= 0:
        return start.copy()
    if progress >= 1:
        return end.copy()
    height, width = start.shape[:2]
    start_alpha, end_alpha = start[..., 3] > 0, end[..., 3] > 0
    top, bottom = _bounds(start_alpha, end_alpha)
    rows = np.arange(height)[:, None]
    if style == "dither":
        use_end = _threshold(height, width) < progress
        return np.where(use_end[..., None], end, start)
    if style == "build-up":
        line = bottom - progress * (bottom - top)
        frame = np.where(np.broadcast_to((rows >= line)[..., None], (height, width, 1)), end, start)
        edge = int(np.clip(round(line), 0, height - 1))
        scaffold = end_alpha[edge] | start_alpha[edge]
        frame[edge, scaffold] = _darkest(start, end)
        return frame
    # A collapse drops the old structure into the ground while the new state settles behind a dust cloud.
    fall = int(round(progress * progress * (bottom - top)))
    frame = end.copy()
    shifted = np.zeros_like(start)
    if fall < height:
        shifted[fall:] = start[: height - fall]
    keep = (shifted[..., 3] > 0) & (rows < bottom) & (_threshold(height, width) >= progress * 0.85)
    frame[keep] = shifted[keep]
    dust = _dust_color(palette)
    columns = np.flatnonzero(np.any(start_alpha | end_alpha, axis=0))
    left, right = int(columns[0]), int(columns[-1]) + 1
    count = int((right - left) * 1.4 * (1 - abs(progress - 0.5) * 1.6))
    spread = max(2, int((bottom - top) * 0.45 * progress))
    for _ in range(max(0, count)):
        x = rng.randrange(max(0, left - 2), min(width, right + 2))
        y = bottom - 1 - int(abs(rng.gauss(0, spread / 2)))
        if 0 <= y < height:
            frame[y, x] = dust
    return frame


def _darkest(*images: np.ndarray) -> np.ndarray:
    pixels = np.concatenate([image[image[..., 3] > 0][:, :4] for image in images])
    return pixels[int(np.argmin(pixels[:, :3].astype(np.int32).sum(axis=1)))]


def render_transition(spec: StructureTransitionSpec, inputs: TransitionInputs, start: Image.Image, end: Image.Image,
                      palette: Sequence[str], seed: int, check: Callable[[], None]) -> TransitionClip:
    size = (inputs.cel.width, inputs.cel.height)
    if start.size != size or end.size != size:
        raise ArtelvynError("INVALID_FRAME", "Both transition states must match the recorded sprite canvas")
    first, last = (np.asarray(image.convert("RGBA")) for image in (start, end))
    rng = random.Random(seed)
    cels, pngs, frames = [], [], []
    count = spec.frame_count
    for index in range(count):
        check()
        pixels = transition_frame(first, last, index / (count - 1), spec.style, palette, rng)
        cel = Image.fromarray(np.ascontiguousarray(pixels), "RGBA")
        data = png_bytes(cel)
        duration = spec.frame_ms + (spec.hold_ms if index in (0, count - 1) else 0)
        events = ("transition-start",) if index == 0 else ("transition-complete",) if index == count - 1 else ()
        manifest = inputs.start_manifest if index == 0 else inputs.end_manifest if index == count - 1 else None
        frames.append(FrameContent(duration, digest(data), events, manifest))
        cels.append(cel)
        pngs.append(data)
    sheet = layout_frames(inputs.cel, None, False, frames)
    atlas = Image.new("RGBA", (sheet.width, sheet.height))
    for frame, cel in zip(sheet.frames, cels, strict=True):
        atlas.paste(cel, (frame.x, frame.y))
    return TransitionClip(sheet, atlas, tuple(cels), tuple(pngs))


def validate_transition(clip: TransitionClip, start: Image.Image, end: Image.Image, palette: Sequence[str]) -> QAReport:
    findings = []
    if clip.cels[0].tobytes() != start.convert("RGBA").tobytes() or clip.cels[-1].tobytes() != end.convert("RGBA").tobytes():
        findings.append(Finding(code="TRANSITION_ENDPOINTS", severity="error",
                                message="The first and last frames must reproduce the approved states exactly"))
    allowed = {tuple(pixel) for image in (start, end) for pixel in np.asarray(image.convert("RGBA")).reshape(-1, 4) if pixel[3]}
    allowed |= {tuple(_dust_color(palette))}
    for cel in clip.cels[1:-1]:
        pixels = np.asarray(cel).reshape(-1, 4)
        visible = {tuple(pixel) for pixel in pixels[pixels[:, 3] > 0]}
        if not visible <= allowed or not set(np.unique(pixels[:, 3]).tolist()) <= {0, 255} | {
                int(alpha) for image in (start, end) for alpha in np.unique(np.asarray(image.convert("RGBA"))[..., 3])}:
            findings.append(Finding(code="TRANSITION_COLORS", severity="error",
                                    message="An intermediate frame introduced a color outside the two states and the dust swatch"))
            break
    return QAReport(validator_version="1.0.0", passed=not findings, findings=tuple(findings))
