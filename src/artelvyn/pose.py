from __future__ import annotations

from colorsys import hsv_to_rgb
from typing import Literal, get_args

from PIL import Image, ImageDraw
from pydantic import model_validator

from .domain import GuidePixels, Unit, Versioned


BodyJoint = Literal[
    "nose", "neck", "right-shoulder", "right-elbow", "right-wrist", "left-shoulder", "left-elbow", "left-wrist",
    "right-hip", "right-knee", "right-ankle", "left-hip", "left-knee", "left-ankle",
    "right-eye", "left-eye", "right-ear", "left-ear",
]
JOINTS = get_args(BodyJoint)
LIMBS = (
    ("neck", "right-shoulder"), ("neck", "left-shoulder"), ("right-shoulder", "right-elbow"),
    ("right-elbow", "right-wrist"), ("left-shoulder", "left-elbow"), ("left-elbow", "left-wrist"),
    ("neck", "right-hip"), ("right-hip", "right-knee"), ("right-knee", "right-ankle"),
    ("neck", "left-hip"), ("left-hip", "left-knee"), ("left-knee", "left-ankle"),
    ("neck", "nose"), ("nose", "right-eye"), ("right-eye", "right-ear"), ("nose", "left-eye"), ("left-eye", "left-ear"),
)
COLORS = tuple(tuple(round(channel * 255) for channel in hsv_to_rgb(index / 18, 1, 1)) for index in range(18))
class PoseGuide(Versioned):
    canvas_px: tuple[GuidePixels, GuidePixels]
    joints: dict[BodyJoint, tuple[Unit, Unit]]

    @model_validator(mode="after")
    def require_connected_joints(self) -> PoseGuide:
        if not any(start in self.joints and end in self.joints and self.joints[start] != self.joints[end]
                   for start, end in LIMBS):
            raise ValueError("A pose guide needs at least one visible limb between two distinct joints")
        return self


def draw_pose(guide: PoseGuide) -> Image.Image:
    width, height = guide.canvas_px
    points = {name: (round(x * (width - 1)), round(y * (height - 1))) for name, (x, y) in guide.joints.items()}
    radius = max(3, round(max(width, height) / 96))
    image = Image.new("RGB", guide.canvas_px, "black")
    painter = ImageDraw.Draw(image)
    for (start, end), color in zip(LIMBS, COLORS[:len(LIMBS)], strict=True):
        if start in points and end in points:
            painter.line((points[start], points[end]), fill=tuple(int(channel * 0.6) for channel in color),
                         width=radius * 2)
    for joint, color in zip(JOINTS, COLORS, strict=True):
        if joint in points:
            x, y = points[joint]
            painter.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color)
    return image


def flatten_guide(source: Image.Image) -> Image.Image:
    guide = Image.new("RGBA", source.size, "black")
    guide.alpha_composite(source)
    return guide.convert("RGB")
