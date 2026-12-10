import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from artelvyn.domain import BUILDING_FORMS, STRUCTURE_FORMS, BatchSubmission, PropSpec, StructureModule
from artelvyn.godot import structure_scene


def building(form="cottage", **changes):
    data = {"form": form, "grid_m": 8, "height_m": 6,
            "sockets": [{"name": "door", "position_m": [0, 0, 4], "outward": "positive-z"}],
            "collision": [{"center_m": [0, 1.5, -2.5], "size_m": [6, 3, 0.3]},
                          {"center_m": [-2.4, 1.5, 2.5], "size_m": [1.8, 3, 0.3]}],
            "opening_m": [1.1, 2.1]}
    return {**data, **changes}


def test_building_modules_need_a_front_door_socket_and_doorway():
    module = StructureModule.model_validate(building())
    assert module.opening_m == (1.1, 2.1)
    assert set(BUILDING_FORMS) < set(STRUCTURE_FORMS)
    with pytest.raises(ValidationError, match="expected grid boundaries"):
        StructureModule.model_validate(building(opening_m=None))
    with pytest.raises(ValidationError, match="expected grid boundaries"):
        StructureModule.model_validate(building(sockets=[{"name": "door", "position_m": [0, 0, 3], "outward": "positive-z"}]))
    with pytest.raises(ValidationError, match="expected grid boundaries"):
        StructureModule.model_validate(building(form="palisade-gate"))
    with pytest.raises(ValidationError, match="inside the grid cell"):
        StructureModule.model_validate(building(collision=[{"center_m": [3.5, 1, 0], "size_m": [1.2, 2, 1]}]))
    wall = StructureModule.model_validate({
        "form": "palisade-section", "grid_m": 4, "height_m": 3.2,
        "sockets": [{"name": "east", "position_m": [2, 0, 0], "outward": "positive-x"},
                    {"name": "west", "position_m": [-2, 0, 0], "outward": "negative-x"}],
        "collision": [{"center_m": [0, 1.6, 0], "size_m": [4, 3.2, 0.3]}]})
    assert "opening_m" not in wall.model_dump()


def test_building_scene_places_door_marker_and_every_collider():
    module = StructureModule.model_validate(building())
    scene = structure_scene(module).decode()
    assert scene.count('type="CollisionShape3D"') == 2
    assert '[node name="Door" type="Marker3D" parent="Sockets"]' in scene
    assert 'metadata/artelvyn_outward = "positive-z"' in scene


def test_village_example_covers_every_new_structure_form():
    file = Path(__file__).resolve().parents[1] / "examples" / "village-buildings.json"
    batch = BatchSubmission.model_validate_json(file.read_bytes())
    forms = [item.spec.geometry.form for item in batch.items if isinstance(item.spec, PropSpec)]
    assert sorted(forms) == sorted(("palisade-section", "palisade-gate", *BUILDING_FORMS))
    assert TypeAdapter(BatchSubmission).validate_python(json.loads(file.read_text())) == batch
