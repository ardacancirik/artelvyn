from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from io import BytesIO
from math import ceil
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, UnidentifiedImageError

from .domain import Finding, Point, QAReport, Size
from .errors import ArtelvynError


@dataclass(frozen=True)
class RestoredSprite:
    image: Image.Image
    grid_confidence: float
    anchor: Point
    pivot: Point


def read_png(content: bytes) -> Image.Image:
    if len(content) > 32 * 1024 * 1024:
        raise ArtelvynError("INVALID_IMAGE", "The image exceeds 32 MiB")
    try:
        with Image.open(BytesIO(content), formats=["PNG"]) as image:
            if max(image.size) > 4096 or image.n_frames != 1:
                raise ArtelvynError("INVALID_IMAGE", "Use a static PNG with sides at most 4096 pixels")
            return image.convert("RGBA")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ArtelvynError("INVALID_IMAGE", "The input is not a valid static PNG") from exc


def png_bytes(image: Image.Image) -> bytes:
    stream = BytesIO()
    image.save(stream, "PNG", optimize=False)
    return stream.getvalue()


def rgb(token: str) -> tuple[int, int, int]:
    return tuple(bytes.fromhex(token[1:]))


def periodic_noise(rng: np.random.Generator, size: int, cells: int) -> np.ndarray:
    lattice = rng.random((cells, cells))
    distance = np.linspace(0, cells, size, dtype=np.float64)
    whole = distance.astype(int)
    relative = distance - whole
    ease = relative**2 * (3 - 2 * relative)
    low = whole % cells
    high = (low + 1) % cells
    along_x = lattice[:, low] * (1 - ease) + lattice[:, high] * ease
    return along_x[low] * (1 - ease[:, None]) + along_x[high] * ease[:, None]


def foreground(image: Image.Image, key: str | None) -> np.ndarray:
    pixels = np.asarray(image.convert("RGBA")).copy()
    if pixels[:, :, 3].min() < 128 or key is None:
        return pixels
    colors = pixels[:, :, :3].astype(np.int16)
    target = np.array(rgb(key), dtype=np.int16)
    border = np.concatenate((colors[0], colors[-1], colors[1:-1, 0], colors[1:-1, -1]))
    radius = 88
    if np.mean(np.linalg.norm(border - target, axis=1) <= radius) < 0.3:
        estimate = np.median(border, axis=0)
        if np.mean(np.linalg.norm(border - estimate, axis=1) <= 48) >= 0.65:
            target, radius = estimate, 48
    distance = np.linalg.norm(colors - target, axis=-1)
    # Pillow can alias the array in a read-only image. Flood fill needs owned, writable pixels.
    key_mask = Image.fromarray(np.pad((distance <= radius).astype(np.uint8) * 255, 1, constant_values=255)).copy()
    ImageDraw.floodfill(key_mask, (0, 0), 128)
    connected = np.asarray(key_mask)[1:-1, 1:-1] == 128
    pixels[connected] = 0
    return pixels


def _grid_axis(color: np.ndarray, alpha: np.ndarray, cells: int) -> tuple[np.ndarray, float]:
    length = color.shape[1]
    nominal = length / cells
    base = np.linspace(0, length, cells + 1)
    if nominal < 2 or cells < 4:
        return base, 1.0
    differences = np.abs(np.diff(color.astype(np.int16), axis=1)).mean(axis=2)
    inner_edges = (alpha[:, :-1] >= 128) & (alpha[:, 1:] >= 128)
    counts = inner_edges.sum(axis=0)
    projection = (differences * inner_edges).sum(axis=0) / np.maximum(counts, 1)
    baseline = float(projection.mean())
    if baseline < 0.4:
        return base, 0.0
    best_score, best_grid = 0.0, base
    for period in np.linspace(nominal * 0.95, nominal * 1.05, 9):
        for phase in np.linspace(-period * 0.4, period * 0.4, 11):
            candidate = (np.arange(cells + 1) - cells / 2) * period + length / 2 + phase
            indexes = np.rint(candidate[1:-1]).astype(int) - 1
            indexes = indexes[(indexes >= 0) & (indexes < len(projection))]
            if not indexes.size:
                continue
            strength = float(projection[indexes].mean())
            score = max(0.0, (strength - baseline) / max(strength, baseline))
            score *= 1 - min(0.3, abs(period - nominal) / nominal)
            if score > best_score:
                best_score, best_grid = score, candidate
    if best_score < 0.25:
        return base, best_score
    best_grid[0], best_grid[-1] = 0, length
    return np.clip(best_grid, 0, length), best_score


def _sample_cells(pixels: np.ndarray, size: Size) -> tuple[np.ndarray, float]:
    width, height = size
    if (pixels.shape[1], pixels.shape[0]) == size:
        return pixels, 1.0
    alpha = pixels[:, :, 3]
    columns, x_confidence = _grid_axis(pixels[:, :, :3], alpha, width)
    rows, y_confidence = _grid_axis(pixels.transpose(1, 0, 2)[:, :, :3], alpha.T, height)
    output = np.zeros((height, width, 4), dtype=np.uint8)
    for y in range(height):
        top = min(pixels.shape[0] - 1, int(rows[y]))
        bottom = max(top + 1, round(rows[y + 1]))
        for x in range(width):
            left = min(pixels.shape[1] - 1, int(columns[x]))
            right = max(left + 1, round(columns[x + 1]))
            cell = pixels[top:bottom, left:right]
            visible = cell[:, :, 3] >= 128
            if visible.mean() >= 0.5:
                output[y, x, :3] = np.median(cell[:, :, :3][visible], axis=0)
                output[y, x, 3] = 255
    return output, min(x_confidence, y_confidence)


def _oklab(colors: np.ndarray) -> np.ndarray:
    values = colors.astype(np.float64) / 255
    linear = np.where(values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4)
    lms = np.cbrt(linear @ np.array([
        [0.4122214708, 0.5363325363, 0.0514459929],
        [0.2119034982, 0.6806995451, 0.1073969566],
        [0.0883024619, 0.2817188376, 0.6299787005],
    ]).T)
    return lms @ np.array([
        [0.2104542553, 0.7936177850, -0.0040720468],
        [1.9779984951, -2.4285922050, 0.4505937099],
        [0.0259040371, 0.7827717662, -0.8086757660],
    ]).T


def apply_palette(pixels: np.ndarray, palette: tuple[str, ...]) -> Image.Image:
    mask = pixels[:, :, 3] >= 128
    allowed = np.array([rgb(token) for token in palette], dtype=np.uint8)
    actual = pixels[:, :, :3][mask]
    mapped = np.empty_like(actual)
    swatches = _oklab(allowed)
    for start in range(0, len(actual), 8192):
        sample = _oklab(actual[start:start + 8192])
        distances = ((sample[:, None, :] - swatches[None, :, :]) ** 2).sum(axis=2)
        mapped[start:start + len(sample)] = allowed[np.argmin(distances, axis=1)]
    output = np.zeros_like(pixels)
    output[:, :, :3][mask] = mapped
    output[:, :, 3][mask] = 255
    return Image.fromarray(output)


def _neighbours(mask: np.ndarray) -> list[np.ndarray]:
    """Shifted copies of a 2-D array for the four edge neighbours, padded with False or zero."""
    padded = np.pad(mask, 1)
    return [padded[:-2, 1:-1], padded[2:, 1:-1], padded[1:-1, :-2], padded[1:-1, 2:]]


def finish_pixel_art(sprite: Image.Image, palette: tuple[str, ...], outline: str | None) -> Image.Image:
    """Clean a palettized render the way a pixel artist would.

    Lone pixels and one-pixel specks of colour are absorbed into their surroundings. With an outline style, a
    one-pixel line is drawn around the silhouette: `full` uses the darkest swatch, and `selective` uses a darker
    swatch of the colour it touches, so the line reads as part of each material.
    """
    pixels = np.asarray(sprite.convert("RGBA")).copy()
    opaque = pixels[:, :, 3] > 0
    # Remove isolated opaque pixels, which read as noise at sprite scale.
    support = sum(neighbour.astype(np.int8) for neighbour in _neighbours(opaque))
    pixels[opaque & (support == 0)] = 0
    opaque = pixels[:, :, 3] > 0
    # Absorb single pixels whose four neighbours share one other opaque colour.
    packed = (pixels[:, :, 0].astype(np.int64) << 16) | (pixels[:, :, 1].astype(np.int64) << 8) | pixels[:, :, 2]
    packed[~opaque] = -1
    sides = _neighbours(packed + 1)
    same = (sides[0] == sides[1]) & (sides[1] == sides[2]) & (sides[2] == sides[3]) & (sides[0] > 0)
    speck = opaque & same & (sides[0] - 1 != packed)
    for y, x in zip(*np.nonzero(speck)):
        value = int(sides[0][y, x] - 1)
        pixels[y, x, :3] = (value >> 16 & 255, value >> 8 & 255, value & 255)
    if outline not in ("selective", "full"):
        return Image.fromarray(pixels)
    allowed = np.array([rgb(token) for token in palette], dtype=np.uint8)
    lab = _oklab(allowed)
    darkest = allowed[int(np.argmin(lab[:, 0]))]
    edge = ~opaque & (sum(neighbour.astype(np.int8) for neighbour in _neighbours(opaque)) > 0)
    padded = np.pad(pixels, ((1, 1), (1, 1), (0, 0)))
    output = pixels.copy()
    cache: dict[tuple[int, int, int], np.ndarray] = {}
    for y, x in zip(*np.nonzero(edge)):
        if outline == "full":
            colour = darkest
        else:
            # Take the touching colour from below, then the sides, then above, so the line follows the body.
            touching = next(padded[y + 1 + dy, x + 1 + dx, :3] for dy, dx in ((1, 0), (0, -1), (0, 1), (-1, 0))
                            if padded[y + 1 + dy, x + 1 + dx, 3] > 0)
            key = tuple(int(v) for v in touching)
            if key not in cache:
                source = _oklab(np.array([key], dtype=np.uint8))[0]
                target = np.array([source[0] * 0.45, source[1] * 0.8, source[2] * 0.8])
                darker = lab[:, 0] < source[0] - 0.08
                candidates = np.nonzero(darker)[0] if darker.any() else np.array([int(np.argmin(lab[:, 0]))])
                distances = ((lab[candidates] - target) ** 2).sum(axis=1)
                cache[key] = allowed[candidates[int(np.argmin(distances))]]
            colour = cache[key]
        output[y, x, :3] = colour
        output[y, x, 3] = 255
    return Image.fromarray(output)


def _match_canvas_aspect(pixels: np.ndarray, size: Size) -> np.ndarray:
    width, height = size
    source_height, source_width = pixels.shape[:2]
    canvas_width = max(source_width, ceil(source_height * width / height))
    canvas_height = max(source_height, ceil(source_width * height / width))
    if max(canvas_width, canvas_height) > 4096:
        scale = 4096 / max(canvas_width, canvas_height)
        target = (max(1, round(source_width * scale)), max(1, round(source_height * scale)))
        pixels = np.asarray(Image.fromarray(pixels).resize(target, Image.Resampling.BOX))
        source_height, source_width = pixels.shape[:2]
        canvas_width = max(source_width, round(canvas_width * scale))
        canvas_height = max(source_height, round(canvas_height * scale))
    if (canvas_width, canvas_height) == (source_width, source_height):
        return pixels
    framed = np.zeros((canvas_height, canvas_width, 4), dtype=np.uint8)
    left, top = (canvas_width - source_width) // 2, (canvas_height - source_height) // 2
    framed[top:top + source_height, left:left + source_width] = pixels
    return framed


def restore_sprite(image: Image.Image, size: Size, palette: tuple[str, ...], key: str,
                   anchor: Point | None, pivot: Point | None,
                   source_crop: tuple[int, int, int, int] | None = None) -> RestoredSprite:
    width, height = size
    anchor = anchor if anchor is not None else (width / 2, height - 1)
    pivot = pivot if pivot is not None else anchor
    pixels = foreground(image, key)
    if source_crop is not None:
        x, y, crop_width, crop_height = source_crop
        if x < 0 or y < 0 or x + crop_width > image.width or y + crop_height > image.height:
            raise ArtelvynError("INVALID_CROP", "The requested crop is outside the generated source bounds")
        pixels = pixels[y:y + crop_height, x:x + crop_width]
    pixels, confidence = _sample_cells(_match_canvas_aspect(pixels, size), size)
    sprite = apply_palette(pixels, palette)
    bounds = sprite.getbbox()
    if bounds:
        left, top, right, bottom = bounds
        dx, dy = round(anchor[0] - (left + right) / 2), round(anchor[1] - bottom)
        if not (0 <= left + dx and right + dx <= width and 0 <= top + dy and bottom + dy <= height):
            raise ArtelvynError("ANCHOR_OUTSIDE_CONTENT", "Aligning this candidate would clip the subject")
        aligned = Image.new("RGBA", size)
        aligned.paste(sprite.crop(bounds), (left + dx, top + dy))
        sprite = aligned
    return RestoredSprite(sprite, confidence, anchor, pivot)


def substantial_figures(mask: np.ndarray) -> int:
    height, width = mask.shape
    pending = mask.copy()
    min_area = max(8, round(mask.sum() * 0.055))
    min_height = max(4, height // 6)
    count = 0
    for y, x in zip(*np.nonzero(mask), strict=True):
        if not pending[y, x]:
            continue
        pending[y, x] = False
        group = deque([(int(y), int(x))])
        area, top, bottom = 0, y, y
        while group:
            row, column = group.popleft()
            area += 1
            top, bottom = min(top, row), max(bottom, row)
            for adjacent_y in range(max(0, row - 1), min(height, row + 2)):
                for adjacent_x in range(max(0, column - 1), min(width, column + 2)):
                    if pending[adjacent_y, adjacent_x]:
                        pending[adjacent_y, adjacent_x] = False
                        group.append((adjacent_y, adjacent_x))
        if area >= min_area and bottom - top + 1 >= min_height:
            count += 1
    return count


def validate_sprite(image: Image.Image, size: Size, palette: tuple[str, ...], *,
                    grid_confidence: float = 1.0, anchor: Point | None = None, single_subject: bool = False) -> QAReport:
    findings = []
    values = np.asarray(image.convert("RGBA"))
    opaque = values[:, :, 3] == 255
    if image.mode != "RGBA" or image.size != size:
        findings.append(Finding(code="SIZE_OR_FORMAT", severity="error", message="Expected exact RGBA canvas"))
    if not opaque.any() or opaque.all() or np.any((values[:, :, 3] > 0) & ~opaque):
        findings.append(Finding(code="INVALID_ALPHA", severity="error",
                                message="Expected visible content on a binary transparent background"))
    palette_colors = {rgb(token) for token in palette}
    actual = {tuple(color) for color in np.unique(values[:, :, :3][opaque], axis=0)}
    if not actual <= palette_colors:
        findings.append(Finding(code="PALETTE_MISMATCH", severity="error", message="Pixels fall outside the palette"))
    bounds = image.getbbox()
    if anchor is not None and bounds is not None:
        left, _, right, bottom = bounds
        if abs((left + right) / 2 - anchor[0]) > 1 or abs(bottom - anchor[1]) > 1:
            findings.append(Finding(code="ANCHOR_MISMATCH", severity="error", message="Ground anchor drifted"))
    if grid_confidence < 0.25:
        findings.append(Finding(code="GRID_REVIEW", severity="review",
                                message=f"Weak recovered grid ({grid_confidence:.2f}). Compare with the raw image."))
    if single_subject:
        figures = substantial_figures(opaque)
        if figures >= 3:
            findings.append(Finding(code="MULTIPLE_FIGURES", severity="error",
                                    message=f"Found {figures} separate foreground figures. Generate one isolated view."))
        elif figures == 2:
            findings.append(Finding(code="SUBJECT_REVIEW", severity="review",
                                    message="Two substantial foreground regions. Check for a duplicate figure."))
        if figures == 1 and bounds is not None:
            left, top, right, bottom = bounds
            foreground_width, foreground_height = right - left, bottom - top
            if foreground_width >= foreground_height and foreground_height >= 12:
                silhouette = opaque[top:bottom, left:right]
                upper_bands = (silhouette[: round(foreground_height * fraction)] for fraction in (0.35, 0.50))
                if all(substantial_figures(band) >= 3 for band in upper_bands):
                    findings.append(Finding(code="JOINED_SUBJECT_REVIEW", severity="review",
                                            message="Several upper silhouettes join lower down. Check for side-by-side figures."))
            if foreground_height < image.height / 3:
                findings.append(Finding(code="SMALL_SUBJECT_REVIEW", severity="review",
                                        message="The subject occupies under one-third of the canvas height. Check its on-screen scale."))
        if float(opaque.mean()) >= 0.8:
            findings.append(Finding(code="BACKGROUND_REVIEW", severity="review",
                                    message="Foreground covers most of the canvas. Check for a retained backdrop."))
    return QAReport(validator_version="1.0.2", passed=all(f.severity != "error" for f in findings), findings=tuple(findings))


def validate_glb(path: Path) -> dict:
    import json
    import struct

    data = path.read_bytes()
    if len(data) < 20:
        raise ArtelvynError("INVALID_GLB", "Expected a complete GLB header")
    magic, version, length, chunk_size, chunk_type = struct.unpack_from("<4sIIII", data)
    if (magic, version, length, chunk_type) != (b"glTF", 2, len(data), 0x4E4F534A) or chunk_size > length - 20:
        raise ArtelvynError("INVALID_GLB", "Invalid GLB container or JSON chunk")
    try:
        document = json.loads(data[20:20 + chunk_size])
        if not document.get("meshes") or not document.get("materials"):
            raise ValueError("The export needs at least one mesh and material")
        if any("uri" in item for item in document.get("buffers", []) + document.get("images", [])):
            raise ValueError("A canonical GLB must contain its own data")
    except (ValueError, AttributeError, TypeError) as exc:
        raise ArtelvynError("INVALID_GLB", f"Invalid glTF metadata: {exc}") from exc
    return document
