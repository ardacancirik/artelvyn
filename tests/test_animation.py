import importlib.util
import sys
import types
from io import BytesIO
from pathlib import Path
from typing import get_args

from PIL import Image, ImageDraw

from artelvyn.animation import review_animation
from artelvyn.domain import (
    LOOPING_RIG_CLIPS, ONE_SHOT_RIG_CLIPS, AnimationSheet, EffectSpec, RigAnimationSpec, RigClip, RigSpec, SheetFrame, SpriteMetadata,
)
from artelvyn.effects import generate_effect, validate_effect
from artelvyn.storage import digest


def test_rig_motion_library_and_explicit_loop_overrides():
    examples = Path(__file__).resolve().parents[1] / "examples"
    rig = RigSpec.model_validate_json((examples / "soldier-motion-library.json").read_bytes())
    base = RigAnimationSpec.model_validate_json((examples / "soldier-walk-sprites.json").read_bytes())
    data = base.model_dump(exclude={"loop"})
    loops = [RigAnimationSpec.model_validate({**data, "clip": clip}).loop for clip in rig.geometry.clips]
    assert loops == [True, True, True, False, False, False, False, False, False, False]
    assert RigAnimationSpec.model_validate({**data, "clip": "death", "loop": True}).loop
    assert not RigAnimationSpec.model_validate({**data, "clip": "walk", "loop": False}).loop



def load_template_rig(monkeypatch):
    """Load the Blender-side motion tables with stand-ins for Blender's modules."""
    for name in ("bpy", "bpy_extras", "bpy_extras.object_utils", "mathutils", "blender_tower"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    sys.modules["bpy_extras.object_utils"].world_to_camera_view = None
    sys.modules["mathutils"].Vector = tuple
    for name in ("add_area", "aim", "block", "material"):
        setattr(sys.modules["blender_tower"], name, None)
    path = Path(__file__).resolve().parents[1] / "src" / "artelvyn" / "resources" / "blender_rig.py"
    spec = importlib.util.spec_from_file_location("template_rig_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_template_motion_tables_cover_every_clip_and_return_to_rest(monkeypatch):
    rig = load_template_rig(monkeypatch)
    clips = set(get_args(RigClip))
    assert set(rig.CLIP_INTERVALS) == clips == set(LOOPING_RIG_CLIPS) | set(ONE_SHOT_RIG_CLIPS)
    assert set(rig.ONE_SHOT_POSES) == set(ONE_SHOT_RIG_CLIPS)
    joints = set(rig.skeleton(1.0)) - {"root"}
    for clip, poses in rig.ONE_SHOT_POSES.items():
        offsets = [offset for offset, _, _ in poses]
        assert offsets[0] == 0 and offsets[-1] == rig.CLIP_INTERVALS[clip], clip
        assert offsets == sorted(set(offsets)), clip
        assert poses[0][1:] == (0.0, {}), clip
        assert all(set(rotations) <= joints for _, _, rotations in poses), clip
        if clip != "death":
            assert poses[-1][1:] == (0.0, {}), clip
    for clip in ("jump", "block", "cast", "shoot"):
        assert len(rig.ONE_SHOT_POSES[clip]) >= 5
    airborne = [height for _, height, _ in rig.ONE_SHOT_POSES["jump"]]
    assert max(airborne) > 0 > min(airborne)
    knees = rig.crouch(0.6)
    assert knees["thigh.L"][0] < 0 < knees["shin.L"][0] and knees["shin.L"] == knees["shin.R"]


def test_animation_preview_preserves_timing_and_reports_loop_seam():
    canvas = Image.new("RGBA", (96, 32))
    painter = ImageDraw.Draw(canvas)
    boxes = ((3, 5, 14, 28), (40, 5, 51, 28), (79, 5, 90, 28))
    colors = ("red", "green", "blue")
    for box, color in zip(boxes, colors, strict=True):
        painter.rectangle(box, fill=color)
    digest = "0" * 64
    frames = tuple(SheetFrame(name=f"frame-{index}", x=index * 32, y=0, start_ms=start, duration_ms=duration,
                              source_manifest=digest, source_artifact=digest)
                   for index, (start, duration) in enumerate(((0, 101), (101, 37), (138, 113))))
    cel = SpriteMetadata(width=32, height=32, pivot_x=16, pivot_y=31, pixels_per_unit=32, direction="e")
    sheet = AnimationSheet(width=96, height=32, cel=cel, character_manifest=digest, loop=True,
                           duration_ms=251, frames=frames)

    preview, qa = review_animation(sheet, canvas, lambda: None)
    assert qa.passed and qa.findings[0].severity == "review"
    assert "frame-2 to frame-0" in qa.findings[0].message
    with Image.open(BytesIO(preview)) as animation:
        assert animation.n_frames == 3
        assert animation.info["loop"] == 0
        for index, frame in enumerate(frames):
            animation.seek(index)
            assert animation.info["duration"] == frame.duration_ms
            expected = canvas.crop((frame.x, 0, frame.x + 32, 32)).resize((96, 96), Image.Resampling.NEAREST)
            assert animation.convert("RGBA").tobytes() == expected.tobytes()


def test_effect_sheets_include_transparent_cels_and_exact_marker_times():
    file = Path(__file__).resolve().parents[1] / "examples" / "forest-water-ripple.json"
    spec = EffectSpec.model_validate_json(file.read_bytes())
    for name in ("sparkle", "smoke", "water-ripple", "falling-leaves"):
        variant = spec.model_copy(update={"geometry": spec.geometry.model_copy(update={"pattern": name})})
        generated = generate_effect(variant, spec.swatches, 16, lambda: None)
        assert validate_effect(generated, spec.swatches, lambda: None).passed
        assert generated.sheet.duration_ms == 901 and not generated.sheet.loop
        assert generated.sheet.frames[1].events == ("ripple-visible",)
        assert generated.sheet.frames[1].start_ms == 76
        assert generated.cels[0].getbbox() is None
        assert generated.sheet.character_manifest is None
        assert [digest(data) for data in generated.pngs] == [frame.source_artifact for frame in generated.sheet.frames]
