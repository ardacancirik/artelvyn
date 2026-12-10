from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from .domain import AtlasFrame, Size
from .errors import ArtelvynError


class ExportSize(BaseModel):
    w: int = Field(gt=0)
    h: int = Field(gt=0)

    @property
    def dimensions(self) -> Size:
        return self.w, self.h


class ExportRectangle(ExportSize):
    x: int = Field(ge=0)
    y: int = Field(ge=0)


class ExportFrame(BaseModel):
    frame: ExportRectangle
    rotated: bool = False
    sprite_source: ExportRectangle = Field(alias="spriteSourceSize")
    source_size: ExportSize = Field(alias="sourceSize")
    duration: int = Field(ge=1, le=60_000)


class ExportTag(BaseModel):
    name: str
    start: int = Field(alias="from", ge=0)
    end: int = Field(alias="to", ge=0)
    direction: Literal["forward", "reverse", "pingpong", "pingpong_reverse"] = "forward"


class ExportMetadata(BaseModel):
    size: ExportSize
    tags: tuple[ExportTag, ...] = Field(default=(), alias="frameTags")


class SheetExport(BaseModel):
    frames: tuple[ExportFrame, ...] | dict[str, ExportFrame]
    meta: ExportMetadata


@dataclass(frozen=True)
class AtlasSelection:
    atlas: Size
    canvas: Size
    frames: tuple[AtlasFrame, ...]


def parse_sheet_export(data: bytes, tag_name: str | None, loop: bool) -> AtlasSelection:
    try:
        exported = SheetExport.model_validate_json(data)
    except ValidationError as exc:
        location = '.'.join(str(part) for part in exc.errors(include_input=False)[0]['loc'])
        suffix = f" at {location}" if location else ""
        raise ArtelvynError("INVALID_ATLAS", f"Invalid Aseprite atlas metadata{suffix}") from exc
    frames = tuple(exported.frames.values()) if isinstance(exported.frames, dict) else exported.frames
    if tag_name is not None:
        matching = [tag for tag in exported.meta.tags if tag.name == tag_name]
        if len(matching) != 1:
            raise ArtelvynError("INVALID_ATLAS", "Choose one tag listed in the exported frameTags")
        tag = matching[0]
        if not 0 <= tag.start <= tag.end < len(frames):
            raise ArtelvynError("INVALID_ATLAS", "The tag references frames outside this export")
        frames = frames[tag.start:tag.end + 1]
        if tag.direction in {"reverse", "pingpong_reverse"}:
            frames = frames[::-1]
        if tag.direction in {"pingpong", "pingpong_reverse"} and len(frames) > 1:
            frames += frames[-2:0 if loop else None:-1]
    if not 1 <= len(frames) <= 128:
        raise ArtelvynError("INVALID_ATLAS", "The selected clip needs between 1 and 128 frames after tag playback ordering")

    canvas = frames[0].source_size.dimensions
    if any(frame.source_size.dimensions != canvas for frame in frames):
        raise ArtelvynError("INVALID_ATLAS", "Every frame in the selected clip needs the same original canvas size")
    if any(frame.rotated or frame.frame.dimensions != frame.sprite_source.dimensions for frame in frames):
        raise ArtelvynError("INVALID_ATLAS", "Export unrotated atlas frames with their original trim offsets")
    try:
        selection = tuple(AtlasFrame(region_px=(frame.frame.x, frame.frame.y, frame.frame.w, frame.frame.h),
                                     offset_px=(frame.sprite_source.x, frame.sprite_source.y), duration_ms=frame.duration)
                          for frame in frames)
    except ValidationError as exc:
        raise ArtelvynError("INVALID_ATLAS", "The selected frames exceed Artelvyn's position, size, or timing limits") from exc
    return AtlasSelection(exported.meta.size.dimensions, canvas, selection)
