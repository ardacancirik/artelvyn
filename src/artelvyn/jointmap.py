"""Suggest a joint map between two skeletons from their joint names."""
from __future__ import annotations

import re
from collections.abc import Iterable

from .domain import JointMapSuggestion

_PREFIX = re.compile(r"^(?:[\w ]*[:|])+|^(?:def|org|mch|bip\d*|bone|jnt|j)[ _.\-]+", re.IGNORECASE)
_SIDE = (
    (re.compile(r"(?:^|[ _.\-])(?:l|left)(?=$|[ _.\-])|(?<=[a-z0-9])left(?=$|[ _.\-])|^left(?=[a-z])", re.IGNORECASE), "left"),
    (re.compile(r"(?:^|[ _.\-])(?:r|right)(?=$|[ _.\-])|(?<=[a-z0-9])right(?=$|[ _.\-])|^right(?=[a-z])", re.IGNORECASE), "right"),
)
# Ordered so that more specific spellings win over their substrings.
_PARTS = (
    ("toe", ("toebase", "toes", "toe", "ball")),
    ("thigh", ("upleg", "upperleg", "thigh", "femur")),
    ("shin", ("lowerleg", "calf", "shin", "knee", "leg")),
    ("foot", ("foot", "ankle", "feet")),
    ("forearm", ("forearm", "lowerarm", "elbow")),
    ("upper-arm", ("upperarm", "arm", "humerus")),
    ("hand", ("hand", "wrist", "palm")),
    ("shoulder", ("shoulder", "clavicle", "collar")),
    ("neck", ("neck",)),
    ("head", ("head", "skull")),
    ("chest", ("chest", "thorax", "ribcage", "upperbody")),
    ("spine", ("spine", "torso", "back")),
    ("hips", ("hips", "hip", "pelvis", "root", "cog")),
    ("tail", ("tail",)),
)


def normalize(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _PREFIX.sub("", name.strip()).lower())


def canonical(name: str) -> tuple[str, str, str] | None:
    """Return (side, body part, index) for a humanoid-style joint name, or None when the name is unfamiliar."""
    text = _PREFIX.sub("", name.strip())
    side = "center"
    for pattern, label in _SIDE:
        found, count = pattern.subn(" ", text)
        if count:
            side, text = label, found
            break
    compact = re.sub(r"[^a-z0-9]", "", text.lower())
    index = "".join(re.findall(r"\d+", compact)) or "0"
    letters = re.sub(r"\d+", "", compact)
    for part, spellings in _PARTS:
        if any(letters.endswith(spelling) for spelling in spellings):
            return side, part, index
    return None


def suggest_joint_map(source: Iterable[str], target: Iterable[str]) -> JointMapSuggestion:
    """Match identical normalized names first, then unambiguous side, body part and index matches."""
    source, target = list(source), list(target)
    mapping: dict[str, str] = {}
    by_name: dict[str, list[str]] = {}
    for joint in target:
        by_name.setdefault(normalize(joint), []).append(joint)
    for joint in source:
        candidates = [item for item in by_name.get(normalize(joint), []) if item not in mapping.values()]
        if len(candidates) == 1:
            mapping[joint] = candidates[0]

    def grouped(joints: list[str], used: Iterable[str]) -> dict[tuple[str, str, str], list[str]]:
        taken, groups = set(used), {}
        for joint in joints:
            key = canonical(joint)
            if joint not in taken and key is not None:
                groups.setdefault(key, []).append(joint)
        return groups

    sources, targets = grouped(source, mapping), grouped(target, mapping.values())
    for key, joints in sources.items():
        if len(joints) == 1 and len(targets.get(key, ())) == 1:
            mapping[joints[0]] = targets[key][0]
    return JointMapSuggestion(
        joint_map=dict(sorted(mapping.items(), key=lambda item: source.index(item[0]))),
        unmatched_source=tuple(joint for joint in source if joint not in mapping),
        unmatched_target=tuple(joint for joint in target if joint not in mapping.values()),
    )
