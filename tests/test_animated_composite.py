from uuid import uuid4

import pytest
from PIL import Image, ImageDraw

from artelvyn.animation import validate_attachment_track
from pydantic import ValidationError

from artelvyn.composite import render_equipment_track, resolve_equipment_track, rotate_about
from artelvyn.domain import (
    AnimatedCompositeLayout, AnimatedCompositeSpec, AnimatedCompositeTrack, AnimatedEquipmentLayer, AnimatedLayerPlacement,
    AnimationFrame, AnimationSheet, AnimationSpec, ApplyExportRequest, Art, AttachmentFrame, AttachmentTrack, EquipmentFrame,
    ExportRequest, Generation, JobSubmission, JointRotation, OutputSpec, PlacementRotation, ProjectConfig, ReviewRequest,
    SheetFrame, SpriteMetadata, SpriteSpec, StyleProfile,
)
from artelvyn.errors import ArtelvynError
from artelvyn.pixels import png_bytes, read_png
from artelvyn.storage import digest
from artelvyn.studio import Studio
from artelvyn.worker import Worker


def test_animated_equipment_preserves_timing_layer_order_and_approvals(tmp_path):
    project = "animation-equipment"
    game = tmp_path / "game"
    game.mkdir()
    (game / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    studio = Studio(tmp_path / "studio")
    studio.register_project(game, ProjectConfig(project_id=project, destinations={"generated": "generated"}))
    palette = ("#336D46", "#6D272C", "#4A91AF", "#DEAA5A")
    studio.add_style(StyleProfile(project_id=project, style_id="original", version="1.0.0", defaults=Art(palette=palette)))
    common = dict(project_id=project, style_id="original", description="Original technical fixture")
    worker = Worker(studio)

    def publish(spec):
        job = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
        assert worker.serve(once=True) == 1
        value, manifest = studio.manifest_for_job(job.job_id)
        assert manifest.qa.passed
        studio.review(project, ReviewRequest(manifest_digest=value, decision="approved"))
        return value, manifest

    def sprite(name, color, rect):
        image = Image.new("RGBA", (64, 64))
        ImageDraw.Draw(image).rectangle(rect, fill=color)
        studio.register_reference_bytes(project, name, png_bytes(image), "Original fixture")
        return publish(SpriteSpec(kind="pixel-sprite", asset_id=name, name=name, **common,
                                  generation=Generation(recipe="pixel-restore", init_image=name)))[1].asset

    def clip(name, first, second, durations=(133, 101)):
        return publish(AnimationSpec(kind="sprite-animation", asset_id=name, name=name, **common, character=first, loop=False,
                                     frames=(AnimationFrame(source=first, duration_ms=durations[0]),
                                             AnimationFrame(source=second, duration_ms=durations[1], events=("footfall",)))))

    body = sprite("body", palette[0], (24, 12, 39, 62))
    body_step = sprite("body-step", palette[0], (23, 12, 40, 62))
    cape = sprite("cape", palette[1], (24, 26, 39, 62))
    shield = sprite("shield", palette[2], (26, 42, 37, 62))
    shield_turn = sprite("shield-turn", palette[3], (24, 42, 39, 62))
    base_digest, base = clip("walk", body, body_step)
    shield_digest, animated_shield = clip("shield-swing", shield, shield_turn)
    spec = AnimatedCompositeSpec(kind="animation-composite", asset_id="equipped", name="Walk equipped", **common, base=base.asset,
                                 layers=(AnimatedEquipmentLayer(name="shield", source=animated_shield.asset, offset_px=(5, -15),
                                                               frames={1: EquipmentFrame(offset_px=(-3, -12))}),
                                         AnimatedEquipmentLayer(name="cape", source=cape, depth="behind", offset_px=(-7, -6),
                                                               frames={1: EquipmentFrame(visible=False)})),
                                 output=OutputSpec(target="godot"))

    _, wrong = clip("wrong-timing", shield, shield_turn, (134, 100))
    with pytest.raises(ArtelvynError, match="frame timing"):
        studio.resolve(spec.model_copy(update={"layers": (spec.layers[0].model_copy(update={"source": wrong.asset}),)}))
    with pytest.raises(ArtelvynError, match="outside the base clip"):
        studio.resolve(spec.model_copy(update={"layers": (spec.layers[0].model_copy(update={"frames": {2: EquipmentFrame()}}),)}))
    attached = spec.layers[0].model_copy(update={"attachment": "left-hand"})
    with pytest.raises(ArtelvynError, match="attachment samples"):
        studio.resolve(spec.model_copy(update={"layers": (attached,)}))
    assert "attachment" not in spec.layers[0].model_dump()

    base_sheet = next(artifact.atlas for artifact in base.artifacts if artifact.role == "sprite-sheet")
    assert base_sheet is not None
    points = ((30.25, 50.25), (24.75, 49.75))
    attachments = AttachmentTrack(cel=base_sheet.cel, frames=tuple(
        AttachmentFrame(name=frame.name, start_ms=frame.start_ms, points_px={"left-hand": point})
        for frame, point in zip(base_sheet.frames, points, strict=True)
    ))
    validate_attachment_track(attachments, base_sheet)
    track = resolve_equipment_track(base_sheet, attached, shield_digest, animated_shield, attachments)
    assert [frame.position_px for frame in track.frames] == [(3, -28), (-10, -25)]
    with pytest.raises(ArtelvynError, match="frame starts"):
        validate_attachment_track(attachments.model_copy(update={"frames": attachments.frames[::-1]}), base_sheet)

    turning = attached.model_copy(update={"rotation": JointRotation(step_deg=15)})
    with pytest.raises(ArtelvynError, match="joint angle"):
        resolve_equipment_track(base_sheet, turning, shield_digest, animated_shield, attachments)
    angled = attachments.model_copy(update={"frames": tuple(
        frame.model_copy(update={"angles_deg": {"left-hand": angle}})
        for frame, angle in zip(attachments.frames, (170.0, -158.0), strict=True)
    )})
    validate_attachment_track(angled, base_sheet)
    turned = resolve_equipment_track(base_sheet, turning, shield_digest, animated_shield, angled)
    assert [frame.position_px for frame in turned.frames] == [(3, -28), (-10, -25)]
    assert turned.frames[0].rotation is None and "rotation" not in turned.frames[0].model_dump()
    assert turned.frames[1].rotation is not None and turned.frames[1].rotation.degrees == 30.0
    reference = turning.model_copy(update={"rotation": JointRotation(reference_frame=1, step_deg=45)})
    assert [frame.rotation and frame.rotation.degrees for frame in
            resolve_equipment_track(base_sheet, reference, shield_digest, animated_shield, angled).frames] == [-45.0, None]
    with pytest.raises(ArtelvynError, match="rotation reference"):
        resolve_equipment_track(base_sheet, turning.model_copy(update={"rotation": JointRotation(reference_frame=2)}),
                                shield_digest, animated_shield, angled)
    with pytest.raises(ValidationError, match="attachment point"):
        AnimatedEquipmentLayer(name="loose", source=cape, rotation=JointRotation())
    with pytest.raises(ValidationError, match="matching attachment point"):
        AttachmentFrame(name="frame-000", start_ms=0, points_px={"head": (1, 1)}, angles_deg={"chest": 0})
    assert "angles_deg" not in attachments.frames[0].model_dump()

    equipped_digest, equipped = publish(spec)
    by_path = {artifact.path: artifact for artifact in equipped.artifacts}
    source_atlas = next(artifact for artifact in base.artifacts if artifact.role == "sprite-sheet")
    assert by_path["layers/base.png"].sha256 == source_atlas.sha256
    equipment = AnimatedCompositeLayout.model_validate_json(studio.blobs.read(project, by_path["equipment.json"].sha256))
    assert equipment.base_manifest == base_digest
    assert equipment.layers[0].source_manifest == shield_digest
    assert equipment.layers[0].frames[1].position_px == (-3, -12)
    assert equipment.layers[1].frames[1] is None
    sheet = by_path["animation.png"].atlas
    assert sheet is not None and sheet.cel == source_atlas.atlas.cel
    assert not sheet.loop and sheet.duration_ms == 234
    assert [(f.start_ms, f.duration_ms, f.events) for f in sheet.frames] == [(0, 133, ()), (133, 101, ("footfall",))]

    def image(path):
        return read_png(studio.blobs.read(project, by_path[path].sha256))

    with image("animation.png") as merged, image("layers/cape.png") as rear, image("layers/shield.png") as front, \
            image("layers/base.png") as original:
        for index, frame in enumerate(sheet.frames):
            bounds = (frame.x, frame.y, frame.x + sheet.cel.width, frame.y + sheet.cel.height)
            foreground = front.crop(bounds)
            background = rear.crop(bounds)
            assert (background.getbbox() is None) == (index == 1)
            expected = Image.alpha_composite(Image.alpha_composite(background, original.crop(bounds)), foreground)
            assert merged.crop(bounds).tobytes() == expected.tobytes()
            assert frame.source_artifact == digest(png_bytes(expected)) == by_path[f"frames/{frame.name}.png"].sha256
            assert tuple(bytes.fromhex(palette[2 + index][1:])) + (255,) in {color for _, color in foreground.getcolors()}

    export_request = ExportRequest(manifest_digest=equipped_digest, destination="generated")
    plan = studio.plan_export(project, export_request)
    apply = ApplyExportRequest(**export_request.model_dump(), plan_digest=plan.digest)
    assert "equipment.tscn" in plan.plan.files
    studio.review(project, ReviewRequest(manifest_digest=shield_digest, decision="rejected"))
    with pytest.raises(ArtelvynError, match="Approve shield-swing"):
        studio.apply_export(project, apply)
    studio.review(project, ReviewRequest(manifest_digest=shield_digest, decision="approved"))
    export = studio.apply_export(project, apply)
    assert (game / export.relative_path / "equipment.tscn").is_file()


def test_rotation_turns_gear_clockwise_about_its_pivot_without_new_colors():
    image = Image.new("RGBA", (4, 5))
    colors = {(x, y): (10 + x, 20 + y, 30, 255) for x in range(4) for y in range(5)}
    for point, color in colors.items():
        image.putpixel(point, color)
    pivot = (2.0, 3.0)
    for degrees, move in ((180, lambda dx, dy: (-dx, -dy)), (90, lambda dx, dy: (-dy, dx)), (-90, lambda dx, dy: (dy, -dx))):
        turned, (left, top) = rotate_about(image, degrees, pivot)
        with turned:
            for (x, y), color in colors.items():
                dx, dy = move(x + 0.5 - pivot[0], y + 0.5 - pivot[1])
                assert turned.getpixel((int(pivot[0] + dx - 0.5) - left, int(pivot[1] + dy - 0.5) - top)) == color
            assert {color for _, color in turned.getcolors()} - {(0, 0, 0, 0)} == set(colors.values())

    with Image.new("RGBA", (8, 2), (200, 40, 40, 255)) as blade:
        turned, _ = rotate_about(blade, 37, (0.0, 1.0))
        with turned:
            alphas = {alpha for _, (*_, alpha) in turned.getcolors()}
            assert alphas <= {0, 255}


def test_rotated_placement_keeps_the_pivot_on_the_attachment_point():
    cel = SpriteMetadata(width=32, height=32, pivot_x=16, pivot_y=16, pixels_per_unit=32, direction="e")
    frames = tuple(SheetFrame(name=f"frame-{index:03d}", x=index * 32, y=0, start_ms=index * 100, duration_ms=100,
                              source_artifact="0" * 64) for index in range(2))
    sheet = AnimationSheet(width=64, height=32, cel=cel, loop=True, duration_ms=200, frames=frames)
    blade = Image.new("RGBA", (10, 3))
    for x in range(10):
        blade.putpixel((x, 1), (200, 40, 40, 255))
    blade.putpixel((0, 1), (40, 200, 40, 255))
    upright = AnimatedLayerPlacement(position_px=(16, 15), source_rect_px=(0, 0, 10, 3))
    turned = upright.model_copy(update={"rotation": PlacementRotation(degrees=90, pivot_px=(0.5, 1.5))})
    track = AnimatedCompositeTrack(name="blade", texture="layers/blade.png", depth="in-front", source_manifest="1" * 64,
                                   source_artifact="2" * 64, source_size_px=(10, 3), frames=(upright, turned))
    with render_equipment_track(sheet, track, blade, lambda: None) as atlas:
        assert atlas.getpixel((16, 16)) == (40, 200, 40, 255)
        assert atlas.getpixel((25, 16)) == (200, 40, 40, 255)
        assert atlas.getpixel((32 + 16, 16)) == (40, 200, 40, 255)
        assert atlas.getpixel((32 + 16, 25)) == (200, 40, 40, 255)
        assert atlas.crop((32, 0, 64, 32)).getbbox() == (16, 16, 17, 26)
        assert "rotation" not in upright.model_dump()
