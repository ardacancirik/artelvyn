from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from io import BytesIO
from itertools import combinations
from math import ceil, isqrt

import numpy as np
from PIL import Image

from .domain import (
    AnimationFrame, AnimationInputs, AnimationSheet, AnimationSpec, AssetManifest, AttachmentTrack, Finding, ManifestArtifact, QAReport,
    SheetFrame, SpriteMetadata,
)
from .errors import ArtelvynError
from .pixels import read_png


def select_frame(manifest: AssetManifest, frame: AnimationFrame, direction: str) -> ManifestArtifact:
    return select_sprite(manifest, direction, frame.artifact)


def select_sprite(manifest: AssetManifest, direction: str, artifact: str | None = None) -> ManifestArtifact:
    candidates = [item for item in manifest.artifacts if item.sprite is not None and item.media_type == "image/png"
                  and item.role in {"sprite", "directional-sprite"} and item.sprite.direction == direction]
    if artifact is not None:
        candidates = [item for item in candidates if item.path == artifact]
    if len(candidates) != 1:
        raise ArtelvynError("INVALID_FRAME", "Select one PNG sprite artifact in the clip's facing direction")
    return candidates[0]


def select_sheet(manifest: AssetManifest, artifact: str | None = None) -> ManifestArtifact:
    sheets = [item for item in manifest.artifacts if item.role == "sprite-sheet" and item.media_type == "image/png"
              and item.atlas is not None and (artifact is None or item.path == artifact)]
    if len(sheets) != 1:
        raise ArtelvynError("INVALID_FRAME", "Select one published animation sheet")
    return sheets[0]


def validate_sheet_layout(sheet: AnimationSheet) -> None:
    width, height = sheet.cel.width, sheet.cel.height
    start = 0
    names = set()
    for frame in sheet.frames:
        if frame.name in names or frame.x + width > sheet.width or frame.y + height > sheet.height or frame.start_ms != start:
            raise ArtelvynError("INVALID_FRAME", "An animation sheet has invalid frame bounds, names or timing")
        names.add(frame.name)
        start += frame.duration_ms
    if start != sheet.duration_ms or any(abs(a.x - b.x) < width and abs(a.y - b.y) < height
                                        for a, b in combinations(sheet.frames, 2)):
        raise ArtelvynError("INVALID_FRAME", "An animation sheet has inconsistent duration or overlapping cells")


def validate_attachment_track(track: AttachmentTrack, sheet: AnimationSheet) -> None:
    if track.cel != sheet.cel or [(frame.name, frame.start_ms) for frame in track.frames] != [
        (frame.name, frame.start_ms) for frame in sheet.frames
    ]:
        raise ArtelvynError("INVALID_ATTACHMENT", "Attachment samples must match the clip's canvas, facing, pivot and frame starts")


def layout(spec: AnimationSpec, inputs: AnimationInputs, sources: Sequence[ManifestArtifact]) -> AnimationSheet:
    cel = sources[0].sprite
    if cel is None or any(item.sprite != cel for item in sources):
        raise ArtelvynError("INCOMPATIBLE_FRAMES", "Frames must share canvas size, pivot, PPU and facing")
    frames = tuple(FrameContent(frame.duration_ms, source.sha256, frame.events, manifest)
                   for frame, source, manifest in zip(spec.frames, sources, inputs.frame_manifests, strict=True))
    return layout_frames(cel, inputs.character_manifest, spec.loop, frames)


@dataclass(frozen=True)
class FrameContent:
    duration_ms: int
    source_artifact: str
    events: tuple[str, ...] = ()
    source_manifest: str | None = None


def layout_frames(cel: SpriteMetadata, character_manifest: str | None, loop: bool, sources: Sequence[FrameContent]) -> AnimationSheet:
    count = len(sources)
    columns = min(4096 // cel.width, isqrt(count - 1) + 1)
    rows = ceil(count / columns)
    if rows * cel.height > 4096:
        # A wide layout can fit large, tall frames that exceed the square layout's row limit.
        columns = min(count, 4096 // cel.width)
        rows = ceil(count / columns)
    if rows * cel.height > 4096:
        raise ArtelvynError("SHEET_TOO_LARGE", "This clip does not fit on a 4096-pixel sprite sheet")
    frames = []
    start_ms = 0
    for index, frame in enumerate(sources):
        frames.append(SheetFrame(name=f"frame-{index:03d}", x=index % columns * cel.width,
                                 y=index // columns * cel.height, start_ms=start_ms, duration_ms=frame.duration_ms,
                                 source_manifest=frame.source_manifest, source_artifact=frame.source_artifact, events=frame.events))
        start_ms += frame.duration_ms
    return AnimationSheet(width=columns * cel.width, height=rows * cel.height, cel=cel,
                          character_manifest=character_manifest, loop=loop,
                          duration_ms=start_ms, frames=tuple(frames))


def pack(sheet: AnimationSheet, read_blob: Callable[[str], bytes], check: Callable[[], None]) -> Image.Image:
    canvas = Image.new("RGBA", (sheet.width, sheet.height))
    size = (sheet.cel.width, sheet.cel.height)
    for frame in sheet.frames:
        check()
        with read_png(read_blob(frame.source_artifact)) as image:
            if image.size != size:
                raise ArtelvynError("INVALID_FRAME", f"{frame.name} differs from its recorded canvas size")
            canvas.paste(image, (frame.x, frame.y))
    return canvas


def review_animation(sheet: AnimationSheet, canvas: Image.Image, check: Callable[[], None]) -> tuple[bytes, QAReport]:
    width, height = sheet.cel.width, sheet.cel.height
    frames, masks, heights = [], [], []
    for frame in sheet.frames:
        check()
        image = canvas.crop((frame.x, frame.y, frame.x + width, frame.y + height))
        alpha = image.getchannel("A")
        bounds = alpha.getbbox()
        frames.append(image)
        masks.append(np.asarray(alpha) > 0)
        heights.append(bounds[3] - bounds[1] if bounds is not None else 0)

    edges = list(zip(range(len(frames) - 1), range(1, len(frames)), strict=True))
    if sheet.loop and len(frames) > 1:
        edges.append((len(frames) - 1, 0))
    jumps = []
    for before, after in edges:
        check()
        union = np.count_nonzero(masks[before] | masks[after])
        if union == 0:
            continue
        overlap = np.count_nonzero(masks[before] & masks[after]) / union
        taller = max(heights[before], heights[after])
        height_change = abs(heights[before] - heights[after]) / taller
        if overlap < 0.35 or height_change > 0.30:
            jumps.append(f"{sheet.frames[before].name} to {sheet.frames[after].name} "
                         f"({overlap:.0%} silhouette overlap, {height_change:.0%} height change)")
    findings = ()
    if jumps:
        examples = "; ".join(jumps[:3])
        extra = f" and {len(jumps) - 3} more" if len(jumps) > 3 else ""
        findings = (Finding(code="ANIMATION_TRANSITION_REVIEW", severity="review",
                            message=f"Check abrupt changes at {examples}{extra}."),)

    return animation_preview(sheet, frames, check), QAReport(validator_version="1.1.0", passed=True, findings=findings)


def animation_preview(sheet: AnimationSheet, frames: Sequence[Image.Image], check: Callable[[], None]) -> bytes:
    width, height = sheet.cel.width, sheet.cel.height
    # Cap total decoded preview pixels for long clips. The exported sheet always stays at native resolution.
    scale = min(3, max(1, isqrt(8_388_608 // (width * height * len(frames)))))
    if scale > 1:
        frames = [frame.resize((width * scale, height * scale), Image.Resampling.NEAREST) for frame in frames]
    check()
    buffer = BytesIO()
    frames[0].save(buffer, format="PNG", save_all=True, append_images=frames[1:],
                   duration=[frame.duration_ms for frame in sheet.frames], loop=0 if sheet.loop else 1,
                   disposal=1, blend=0)
    return buffer.getvalue()
