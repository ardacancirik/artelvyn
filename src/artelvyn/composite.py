from __future__ import annotations

from collections.abc import Callable
from math import ceil, hypot

from PIL import Image

from .animation import select_sheet, select_sprite, validate_sheet_layout
from .domain import (
    AnimatedCompositeTrack, AnimatedEquipmentLayer, AnimatedLayerPlacement, AnimationSheet, AssetManifest, AttachmentTrack,
    CompositeLayout, PlacementRotation,
)
from .errors import ArtelvynError
from .openraster import RasterLayer
from .pixels import read_png


def resolve_equipment_track(sheet: AnimationSheet, layer: AnimatedEquipmentLayer, source_manifest: str, source: AssetManifest,
                            attachments: AttachmentTrack | None = None) -> AnimatedCompositeTrack:
    if any(index >= len(sheet.frames) for index in layer.frames):
        raise ArtelvynError("INVALID_SPEC", f"The {layer.name} layer overrides a frame outside the base clip")
    animated = any(item.role == "sprite-sheet" and item.atlas is not None and
                   (layer.artifact is None or layer.artifact == item.path) for item in source.artifacts)
    artifact = select_sheet(source, layer.artifact) if animated else select_sprite(source, sheet.cel.direction, layer.artifact)
    overlay = artifact.atlas if animated else None
    sprite = overlay.cel if overlay is not None else artifact.sprite
    assert sprite is not None
    if (sprite.direction, sprite.pixels_per_unit) != (sheet.cel.direction, sheet.cel.pixels_per_unit):
        raise ArtelvynError("INCOMPATIBLE_FRAMES", "Equipment and the base clip need matching facing and pixels per unit")
    width, height = sprite.width, sprite.height
    if overlay is None:
        size = (width, height)
        origins = [(0, 0)] * len(sheet.frames)
    else:
        validate_sheet_layout(overlay)
        timing = tuple((frame.start_ms, frame.duration_ms) for frame in sheet.frames)
        overlay_timing = tuple((frame.start_ms, frame.duration_ms) for frame in overlay.frames)
        if timing != overlay_timing or sheet.loop != overlay.loop:
            raise ArtelvynError("INCOMPATIBLE_FRAMES", "An animated equipment layer needs the base clip's frame timing and loop setting")
        size = (overlay.width, overlay.height)
        origins = [(frame.x, frame.y) for frame in overlay.frames]

    anchor = (sheet.cel.pivot_x, sheet.cel.pivot_y)
    attachment = layer.attachment
    if attachment is not None and attachments is None:
        raise ArtelvynError("INVALID_ATTACHMENT", "Render the approved base clip again to obtain its rig attachment samples")
    turns = joint_turns(layer, attachments) if layer.rotation is not None else None
    placements = []
    for index, (sx, sy) in enumerate(origins):
        override = layer.frames.get(index)
        if override is not None and not override.visible:
            placements.append(None)
            continue
        if attachment is not None:
            assert attachments is not None
            frame = attachments.frames[index]
            point = frame.points_px.get(attachment)
            if point is None:
                raise ArtelvynError("INVALID_ATTACHMENT", f"{frame.name} has no {attachment} attachment for the {layer.name} layer")
            anchor = point
        px, py = override.offset_px if override is not None and override.offset_px is not None else layer.offset_px
        position = (round(anchor[0] - sprite.pivot_x) + px, round(anchor[1] - sprite.pivot_y) + py)
        rotation = None
        if turns is not None and turns[index] != 0:
            rotation = PlacementRotation(degrees=turns[index], pivot_px=(sprite.pivot_x, sprite.pivot_y))
        placements.append(AnimatedLayerPlacement(position_px=position, source_rect_px=(sx, sy, width, height), rotation=rotation))
    return AnimatedCompositeTrack(name=layer.name, texture=f"layers/{layer.name}.png", depth=layer.depth,
                                  source_manifest=source_manifest, source_artifact=artifact.sha256, source_size_px=size,
                                  frames=tuple(placements))


def joint_turns(layer: AnimatedEquipmentLayer, attachments: AttachmentTrack | None) -> list[float]:
    """Return each frame's snapped clockwise turn of the attachment joint relative to the reference frame."""
    rotation, attachment = layer.rotation, layer.attachment
    assert rotation is not None and attachment is not None and attachments is not None
    if rotation.reference_frame >= len(attachments.frames):
        raise ArtelvynError("INVALID_SPEC", f"The {layer.name} layer's rotation reference is outside the base clip")
    angles = []
    for frame in attachments.frames:
        angle = frame.angles_deg.get(attachment)
        if angle is None:
            raise ArtelvynError("INVALID_ATTACHMENT", f"{frame.name} has no {attachment} joint angle for the {layer.name} layer. "
                                                      "Render the approved base clip again to record joint angles.")
        angles.append(angle)
    reference = angles[rotation.reference_frame]
    turns = []
    for angle in angles:
        delta = (angle - reference + 180) % 360 - 180
        snapped = round(delta / rotation.step_deg) * rotation.step_deg
        turns.append(float((snapped + 180) % 360 - 180))
    return turns


def rotate_about(image: Image.Image, degrees: float, pivot: tuple[float, float]) -> tuple[Image.Image, tuple[int, int]]:
    """Rotate clockwise about the pivot with nearest-neighbour sampling and return the image and its top-left shift."""
    px, py = pivot
    reach = ceil(max(hypot(x - px, y - py) for x in (0, image.width) for y in (0, image.height))) + 1
    padded = Image.new("RGBA", (image.width + 2 * reach, image.height + 2 * reach))
    padded.paste(image, (reach, reach))
    turned = padded.rotate(-degrees, resample=Image.Resampling.NEAREST, center=(px + reach, py + reach))
    padded.close()
    return turned, (-reach, -reach)


def composite_sprite(layout: CompositeLayout, read_blob: Callable[[str], bytes], check: Callable[[], None]
                     ) -> tuple[Image.Image, tuple[RasterLayer, ...]]:
    width, height = layout.cel.width, layout.cel.height
    canvas = Image.new("RGBA", (width, height))
    stack = []
    for index, layer in enumerate(layout.layers):
        check()
        image = read_png(read_blob(layer.source_artifact))
        if not place_visible(canvas, image, layer.position_px, layer.name):
            raise ArtelvynError("INVALID_FRAME", f"The {layer.name} layer contains no visible pixels")
        stack.append(RasterLayer(f"data/layer-{index:02d}.png", layer.name, image, layer.position_px))
    return canvas, tuple(reversed(stack))


def place_visible(canvas: Image.Image, image: Image.Image, position: tuple[int, int], name: str) -> bool:
    bounds = image.getchannel("A").getbbox()
    if bounds is None:
        return False
    x, y = position
    left, top, right, bottom = bounds
    if x + left < 0 or y + top < 0 or x + right > canvas.width or y + bottom > canvas.height:
        raise ArtelvynError("LAYER_OUTSIDE_CANVAS", f"Placing the {name} layer would clip visible pixels")
    canvas.alpha_composite(image.crop(bounds), (x + left, y + top))
    return True


def render_equipment_track(sheet: AnimationSheet, track: AnimatedCompositeTrack, source: Image.Image, check: Callable[[], None]
                           ) -> Image.Image:
    if source.size != track.source_size_px:
        raise ArtelvynError("INVALID_FRAME", f"The {track.name} image size differs from its approved artifact")
    atlas = Image.new("RGBA", (sheet.width, sheet.height))
    for frame, placement in zip(sheet.frames, track.frames, strict=True):
        check()
        if placement is None:
            continue
        sx, sy, sw, sh = placement.source_rect_px
        if sx + sw > source.width or sy + sh > source.height:
            raise ArtelvynError("INVALID_FRAME", f"The {track.name} source cell is outside its approved image")
        with source.crop((sx, sy, sx + sw, sy + sh)) as tile:
            with Image.new("RGBA", (sheet.cel.width, sheet.cel.height)) as cel:
                position = placement.position_px
                if placement.rotation is None:
                    place_visible(cel, tile, position, f"{track.name} in {frame.name}")
                else:
                    turned, (dx, dy) = rotate_about(tile, placement.rotation.degrees, placement.rotation.pivot_px)
                    with turned:
                        place_visible(cel, turned, (position[0] + dx, position[1] + dy), f"{track.name} in {frame.name}")
                atlas.paste(cel, (frame.x, frame.y))
    return atlas
