import json
import struct
import tomllib
from uuid import uuid4

import pytest
from PIL import Image, ImageDraw

from artelvyn.domain import ApplyExportRequest, Art, DatasetSpec, ExportRequest, JobSubmission, ProjectConfig, ReviewRequest, StyleProfile
from artelvyn.errors import ArtelvynError
from artelvyn.storage import sha256_file
from artelvyn.studio import Studio
from artelvyn.training import TrainingOptions, plan_training, verify_training_plan
from artelvyn.worker import Worker


def test_training_dataset_pins_registered_sources_and_exports_split(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    studio = Studio(tmp_path / "studio")
    studio.register_project(game, ProjectConfig(project_id="test-game", destinations={"training": "Training"}))
    studio.add_style(StyleProfile(project_id="test-game", style_id="forest", version="1.0.0",
                                  defaults=Art(palette=("#1B2620", "#8E7753"))))
    entries = []
    for split, color in (("train", "green"), ("validation", "orange")):
        img = Image.new("RGBA", (32, 20))
        ImageDraw.Draw(img).rectangle((8, 4, 22, 12), fill=color)
        path = tmp_path / f"{split}.png"
        img.save(path)
        studio.register_reference("test-game", split, path, "Original fixture")
        entries.append({"source": {"kind": "reference", "reference_id": split}, "split": split,
                        "training_rights": "Original fixture cleared by author", "training_rights_confirmed": True,
                        "tags": ["forest-style"]})
    spec = DatasetSpec.model_validate({"project_id": "test-game", "asset_id": "forest-data", "name": "Forest data",
                                       "kind": "training-dataset", "style_id": "forest", "description": "Dataset fixture",
                                       "items": entries, "output": {"destination": "training"}})
    duplicate = spec.items[1].model_copy(update={"source": spec.items[0].source})
    with pytest.raises(ArtelvynError, match="listed more than once"):
        studio.resolve(spec.model_copy(update={"items": (spec.items[0], duplicate)}))
    queued = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
    assert Worker(studio).serve(once=True) == 1
    value, result = studio.manifest_for_job(queued.job_id)
    assert result.qa.passed and len(result.resolved_spec.dataset_inputs) == 2
    assert result.resolved_spec.dataset_inputs[0].reference.reference_id == "train"
    studio.review("test-game", ReviewRequest(manifest_digest=value, decision="approved"))
    request = ExportRequest(manifest_digest=value, destination="training")
    plan = studio.plan_export("test-game", request)
    receipt = studio.apply_export("test-game", ApplyExportRequest(**request.model_dump(), plan_digest=plan.digest))
    output = game / receipt.relative_path
    assert (output / "train/0001.txt").read_text().strip() == "train, forest style"
    assert (output / "validation/0002.txt").is_file()
    assert (output / "dataset.toml").is_file()
    assert tomllib.loads((output / "dataset.toml").read_text())["datasets"][0]["subsets"][0]["image_dir"] == "train"
    for item in result.artifacts:
        if item.role == "dataset-image":
            assert sha256_file(output / item.path) == item.sha256
            with Image.open(output / item.path) as normalized:
                assert normalized.size == (512, 512) and normalized.mode == "RGB"

    checkpoint = tmp_path / "base.safetensors"
    names = ("conditioner.embedders.0.dummy", "conditioner.embedders.1.dummy", "model.diffusion_model.dummy",
             "first_stage_model.dummy")
    header = json.dumps({name: {"dtype": "U8", "shape": [1], "data_offsets": [index, index + 1]}
                         for index, name in enumerate(names)}).encode()
    checkpoint.write_bytes(struct.pack("<Q", len(header)) + header + bytes(len(names)))
    run = tmp_path / "run"
    options = TrainingOptions(steps=2, rank=2)
    training = plan_training(output, checkpoint, run, "smoke-run", options)
    assert plan_training(output, checkpoint, run, "smoke-run", options) == training
    config = tomllib.loads((run / "dataset.toml").read_text())
    assert config["datasets"][1]["validation_split"] == 1.0
    assert config["datasets"][1]["subsets"][0]["image_dir"].endswith("/validation")
    assert verify_training_plan(run) == training
    (run / "data/train/unlisted.png").write_bytes(b"unlisted")
    with pytest.raises(ArtelvynError, match="extra file"):
        verify_training_plan(run)
