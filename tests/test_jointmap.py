import pytest
from pydantic import ValidationError

from artelvyn.domain import AuthoredRetargetSpec, LimbConstraint
from artelvyn.jointmap import canonical, suggest_joint_map

MIXAMO = ["mixamorig:Hips", "mixamorig:Spine", "mixamorig:Spine1", "mixamorig:Neck", "mixamorig:Head", "mixamorig:LeftShoulder",
          "mixamorig:LeftArm", "mixamorig:LeftForeArm", "mixamorig:LeftHand", "mixamorig:RightArm", "mixamorig:RightForeArm",
          "mixamorig:RightHand", "mixamorig:LeftUpLeg", "mixamorig:LeftLeg", "mixamorig:LeftFoot", "mixamorig:LeftToeBase",
          "mixamorig:RightUpLeg", "mixamorig:RightLeg", "mixamorig:RightFoot"]
TEMPLATE = ["root", "hips", "spine", "head", "upper_arm.L", "forearm.L", "hand.L", "upper_arm.R", "forearm.R", "hand.R",
            "thigh.L", "shin.L", "foot.L", "thigh.R", "shin.R", "foot.R"]


def test_joint_map_matches_sides_parts_and_leaves_ambiguity_unmapped():
    suggestion = suggest_joint_map(MIXAMO, TEMPLATE)
    assert suggestion.joint_map == {
        "mixamorig:Hips": "hips", "mixamorig:Spine": "spine", "mixamorig:Head": "head",
        "mixamorig:LeftArm": "upper_arm.L", "mixamorig:LeftForeArm": "forearm.L", "mixamorig:LeftHand": "hand.L",
        "mixamorig:RightArm": "upper_arm.R", "mixamorig:RightForeArm": "forearm.R", "mixamorig:RightHand": "hand.R",
        "mixamorig:LeftUpLeg": "thigh.L", "mixamorig:LeftLeg": "shin.L", "mixamorig:LeftFoot": "foot.L",
        "mixamorig:RightUpLeg": "thigh.R", "mixamorig:RightLeg": "shin.R", "mixamorig:RightFoot": "foot.R",
    }
    assert suggestion.unmatched_source == ("mixamorig:Spine1", "mixamorig:Neck", "mixamorig:LeftShoulder", "mixamorig:LeftToeBase")
    assert suggestion.unmatched_target == ("root",)
    assert suggest_joint_map(TEMPLATE, TEMPLATE).joint_map == {joint: joint for joint in TEMPLATE}
    assert suggest_joint_map(["arm.L", "arm_left"], ["upper_arm.L"]).joint_map == {}
    assert canonical("Bip01 L Thigh") == ("left", "thigh", "0")
    assert canonical("DEF-hand_r") == ("right", "hand", "0")
    assert canonical("Spine2") == ("center", "spine", "2")
    assert canonical("port-fin") is None


def test_limb_constraints_need_distinct_mapped_effectors():
    base = dict(kind="authored-rig-retarget", project_id="game", asset_id="walk", name="Walk", description="Walk", style_id="style",
                source_rig_id="a", target_rig_id="b", joint_map={"LeftFoot": "foot.L", "RightFoot": "foot.R"})
    spec = AuthoredRetargetSpec(**base, limbs=(LimbConstraint(effector="foot.L"), LimbConstraint(effector="foot.R", floor=False)))
    assert spec.model_dump()["limbs"][1] == {"effector": "foot.R", "floor": False}
    assert "limbs" not in AuthoredRetargetSpec(**base).model_dump()
    with pytest.raises(ValidationError, match="distinct mapped target joint"):
        AuthoredRetargetSpec(**base, limbs=(LimbConstraint(effector="hand.L"),))
    with pytest.raises(ValidationError, match="distinct mapped target joint"):
        AuthoredRetargetSpec(**base, limbs=(LimbConstraint(effector="foot.L"), LimbConstraint(effector="foot.L")))
