import json
import sqlite3
import struct

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from artelvyn.api import create_app, create_grant
from artelvyn.authored_rig import BIN_CHUNK, JSON_CHUNK, inspect_authored_rig, isolate_animation
from artelvyn.domain import AuthoredRetargetSpec, AuthoredRigAnimationSpec, ProjectConfig, StyleProfile
from artelvyn.errors import ArtelvynError
from artelvyn.storage import BATCH_SCHEMA, SCHEMA, digest
from artelvyn.studio import Studio


def fixture_rig(*, times=(0.0, 0.75), external=False):
    values = [struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0), bytes((0, 0, 0, 0)) * 3,
              struct.pack("<12f", *(1, 0, 0, 0) * 3), struct.pack("<2f", *times),
              struct.pack("<8f", 0, 0, 0, 1, 0, 0, 0.7071068, 0.7071068)]
    properties = [(5126, "VEC3", 3), (5121, "VEC4", 3), (5126, "VEC4", 3), (5126, "SCALAR", 2), (5126, "VEC4", 2)]
    binary = b"".join(values)
    buffer = {"byteLength": len(binary)}
    if external:
        buffer["uri"] = "geometry.bin"
    document = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0, 2]}],
                "nodes": [{"name": "torso", "children": [1]}, {"name": "fin-joint"}, {"mesh": 0, "skin": 0}],
                "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "JOINTS_0": 1, "WEIGHTS_0": 2}}]}],
                "skins": [{"joints": [0, 1]}],
                "animations": [{"name": "Fin rise", "channels": [{"sampler": 0, "target": {"node": 1, "path": "rotation"}}],
                                "samplers": [{"input": 3, "output": 4}]}],
                "buffers": [buffer],
                "bufferViews": [{"buffer": 0, "byteOffset": sum(map(len, values[:index])), "byteLength": len(value)}
                                for index, value in enumerate(values)],
                "accessors": [{"bufferView": index, "componentType": component, "type": layout, "count": count}
                              for index, (component, layout, count) in enumerate(properties)]}
    content = json.dumps(document).encode()
    content += b" " * (-len(content) % 4)
    return (struct.pack("<4sIIII", b"glTF", 2, len(content) + len(binary) + 28, len(content), JSON_CHUNK) + content +
            struct.pack("<II", len(binary), BIN_CHUNK) + binary)


def test_authored_rig_reads_binary_timing_and_rejects_external_data():
    data = fixture_rig()
    joints, animations = inspect_authored_rig(data)
    assert joints == ("torso", "fin-joint")
    assert [(item.index, item.name, item.duration_ms) for item in animations] == [(0, "Fin rise", 750)]
    assert inspect_authored_rig(isolate_animation(data, 0))[1][0].duration_ms == 750
    assert inspect_authored_rig(isolate_animation(data, None)) == (joints, ())
    with pytest.raises(ArtelvynError, match="Embed all geometry"):
        inspect_authored_rig(fixture_rig(external=True))
    with pytest.raises(ArtelvynError, match="strictly increase"):
        inspect_authored_rig(fixture_rig(times=(0.5, 0.25)))
    with pytest.raises(ArtelvynError, match="data chunk"):
        incomplete = bytearray(data[:-4])
        struct.pack_into("<I", incomplete, 8, len(incomplete))
        inspect_authored_rig(bytes(incomplete))


def test_authored_rig_registry_migrates_and_pins_project_inputs(tmp_path):
    home = tmp_path / "studio"
    home.mkdir()
    with sqlite3.connect(home / "registry.sqlite3") as db:
        db.executescript(SCHEMA + BATCH_SCHEMA + "PRAGMA user_version = 2;")
        db.execute("INSERT INTO projects VALUES (?,?,?)", ("old-game", str(tmp_path),
                   ProjectConfig(project_id="old-game", destinations={"generated": "output"}).model_dump_json()))
    studio = Studio(home)
    assert studio.project("old-game")[1].destinations == {"generated": "output"}
    game = tmp_path / "new-game"
    game.mkdir()
    studio.register_project(game, ProjectConfig(project_id="new-game", destinations={"generated": "output"}))
    studio.add_style(StyleProfile(project_id="new-game", style_id="original", version="1.0.0",
                                  defaults={"palette": ("#112233", "#445566")}))
    glb = tmp_path / "fin.glb"
    glb.write_bytes(fixture_rig())
    rig = studio.register_rig("new-game", "fish", glb, "Original fixture", commercial_use_reviewed=True)
    assert rig.sha256 == digest(glb.read_bytes()) and studio.rigs("old-game") == ()
    assert studio.register_rig("new-game", "fish", glb, "Original fixture", commercial_use_reviewed=True) == rig
    with pytest.raises(ArtelvynError, match="immutable"):
        studio.register_rig("new-game", "fish", glb, "Changed terms", commercial_use_reviewed=True)
    spec = AuthoredRigAnimationSpec(kind="authored-rig-animation", project_id="new-game", asset_id="fin-rise",
                                   name="Fin rise", description="Original test asset", style_id="original", rig_id="fish",
                                   attachments={"left-hand": {"joint": "fin-joint", "endpoint": "tail"}})
    assert studio.resolve(spec).authored_rig == rig
    target_file = tmp_path / "bind-pose.glb"
    target_file.write_bytes(isolate_animation(glb.read_bytes(), None))
    target = studio.register_rig("new-game", "shell", target_file, "Original fixture", commercial_use_reviewed=False)
    transfer = AuthoredRetargetSpec(kind="authored-rig-retarget", project_id="new-game", asset_id="swim",
                                    name="Swim", description="An authored motion transfer", style_id="original",
                                    source_rig_id="fish", target_rig_id="shell", joint_map={"torso": "torso"},
                                    root_motion={"joint": "torso", "scale": 1.25})
    retarget_plan = studio.resolve(transfer)
    assert retarget_plan.authored_retarget_target == target and not target.animations
    with pytest.raises(ValidationError, match="target joint can appear only once"):
        AuthoredRetargetSpec.model_validate({**transfer.model_dump(), "joint_map": {"torso": "torso", "fin-joint": "torso"}})
    with pytest.raises(ValidationError, match="root-motion joint"):
        AuthoredRetargetSpec.model_validate({**transfer.model_dump(), "root_motion": {"joint": "fin-joint"}})
    with pytest.raises(ArtelvynError, match="map joints that exist|Map joints that exist"):
        studio.resolve(transfer.model_copy(update={"joint_map": {"torso": "renderer-only"}}))
    with pytest.raises(ArtelvynError, match="registered animation"):
        studio.resolve(spec.model_copy(update={"animation": 4}))
    wrong = spec.model_dump()
    wrong["attachments"] = {"left-hand": {"joint": "not-present"}}
    with pytest.raises(ArtelvynError, match="registered rig"):
        studio.resolve(AuthoredRigAnimationSpec.model_validate(wrong))
    token = create_grant(studio, "new-game", {"read"})
    with TestClient(create_app(studio, "admin")) as client:
        headers = {"Authorization": f"Bearer {token}"}
        assert client.get("/v1/projects/new-game/rigs", headers=headers).json() == [rig.model_dump(mode="json"), target.model_dump(mode="json")]
        assert client.get("/v1/projects/old-game/rigs", headers=headers).status_code == 403
        suggestion = client.get("/v1/projects/new-game/rigs/joint-map", headers=headers,
                                params={"source_rig_id": "fish", "target_rig_id": "shell"}).json()
        assert suggestion["joint_map"] == {joint: joint for joint in rig.joints} and suggestion["unmatched_target"] == []
        assert client.get("/v1/projects/new-game/rigs/joint-map", headers=headers,
                          params={"source_rig_id": "fish", "target_rig_id": "missing"}).status_code == 404
