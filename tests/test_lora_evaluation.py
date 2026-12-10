import json
import struct
from datetime import datetime, timezone
from uuid import uuid4

import numpy as np
import pytest
from PIL import Image, ImageDraw

from artelvyn.config import load_settings
from artelvyn.domain import ApplyExportRequest, Art, DatasetSpec, ExportRequest, JobSubmission, ProjectConfig, ReviewRequest, StyleProfile
from artelvyn.errors import ArtelvynError
from artelvyn.models import activate_lora, evaluate_registered_lora, register_lora
from artelvyn.pixels import png_bytes
from artelvyn.storage import atomic_write, digest, encode, sha256_file
from artelvyn.studio import Studio
from artelvyn.training import TrainingOptions, TrainingReceipt, plan_training
from artelvyn.worker import Worker

PALETTE = ("#1B2620", "#8E7753", "#D2691E")


def prepared_run(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    studio = Studio(tmp_path / "studio")
    studio.register_project(game, ProjectConfig(project_id="test-game", destinations={"training": "Training"}))
    studio.add_style(StyleProfile(project_id="test-game", style_id="forest", version="1.0.0", defaults=Art(palette=PALETTE)))
    entries = []
    for split, color in (("train", "#8E7753"), ("validation", "#D2691E")):
        image = Image.new("RGBA", (64, 64), "#1B2620")
        ImageDraw.Draw(image).rectangle((16, 8, 48, 56), fill=color)
        studio.register_reference_bytes("test-game", split, png_bytes(image), "Original fixture")
        entries.append({"source": {"kind": "reference", "reference_id": split}, "split": split,
                        "training_rights": "Original fixture", "training_rights_confirmed": True})
    spec = DatasetSpec.model_validate({"project_id": "test-game", "asset_id": "forest-data", "name": "Forest data",
                                       "kind": "training-dataset", "style_id": "forest", "description": "Fixture",
                                       "items": entries, "output": {"destination": "training"}})
    job = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
    assert Worker(studio).serve(once=True) == 1
    value, _ = studio.manifest_for_job(job.job_id)
    studio.review("test-game", ReviewRequest(manifest_digest=value, decision="approved"))
    request = ExportRequest(manifest_digest=value, destination="training")
    plan = studio.plan_export("test-game", request)
    bundle = game / studio.apply_export("test-game", ApplyExportRequest(**request.model_dump(), plan_digest=plan.digest)).relative_path

    models = tmp_path / "models"
    (models / "checkpoints").mkdir(parents=True)
    checkpoint = models / "checkpoints" / "base.safetensors"
    names = ("conditioner.embedders.0.dummy", "conditioner.embedders.1.dummy", "model.diffusion_model.dummy", "first_stage_model.dummy")
    header = json.dumps({name: {"dtype": "U8", "shape": [1], "data_offsets": [index, index + 1]}
                         for index, name in enumerate(names)}).encode()
    checkpoint.write_bytes(struct.pack("<Q", len(header)) + header + bytes(len(names)))
    run = tmp_path / "run"
    training = plan_training(bundle, checkpoint, run, "forest-style", TrainingOptions(steps=2, rank=2))
    model = run / "models" / "forest-style.safetensors"
    model.parent.mkdir(exist_ok=True)
    model.write_bytes(b"trained fixture weights")
    atomic_write(run / "training-receipt.json", encode(TrainingReceipt(
        plan_sha256=digest(encode(training)), trainer_sha256="0" * 64, model=str(model), model_sha256=sha256_file(model),
        elapsed_s=1, completed_at=datetime.now(timezone.utc))))

    home = studio.home
    license = {"identifier": "Fixture", "source": "local", "terms": "Test", "commercial_use_reviewed": False}
    recipe = {"checkpoint": {"name": "base.safetensors", "sha256": sha256_file(checkpoint), "license": license}}
    (home / "settings.json").write_text(json.dumps({"comfy": {"version": "0.47.5", "model_root": str(models),
                                                             "recipes": {"sdxl-pixel": recipe}}}))
    record = register_lora(home, run, "Original fixture terms")
    return home, run, record


def generator(lora_matches: bool):
    def generate(positive, negative, seed, use_lora):
        rng = np.random.default_rng(seed)
        if use_lora == lora_matches:
            image = Image.new("RGB", (128, 128), "#1B2620")
            ImageDraw.Draw(image).rectangle((32, 16, 96, 112), fill="#D2691E")
            return png_bytes(image)
        return png_bytes(Image.fromarray(rng.integers(90, 220, (128, 128, 3), dtype=np.uint8)))
    return generate


def test_activation_requires_a_passing_held_out_evaluation(tmp_path):
    home, run, record = prepared_run(tmp_path)
    sha = record.file.sha256
    with pytest.raises(ArtelvynError, match="training evaluate"):
        activate_lora(home, "sdxl-pixel", sha, 1.0)

    failing = evaluate_registered_lora(home, run, "sdxl-pixel", sha, 1.0, generate=generator(lora_matches=False))
    assert not failing.passed and failing.win_rate == 0 and len(failing.samples) == 2
    assert (run / "evaluation-report.json").is_file() and len(list((run / "evaluation").glob("*.png"))) == 3
    with pytest.raises(ArtelvynError, match="failed held-out evaluation"):
        activate_lora(home, "sdxl-pixel", sha, 1.0)

    passing = evaluate_registered_lora(home, run, "sdxl-pixel", sha, 1.0, generate=generator(lora_matches=True))
    assert passing.passed and passing.win_rate == 1 and passing.mean_improvement > 0
    with pytest.raises(ArtelvynError, match="strength 1.0"):
        activate_lora(home, "sdxl-pixel", sha, 0.8)
    recipe = activate_lora(home, "sdxl-pixel", sha, 1.0)
    assert recipe.lora == record.file
    history = load_settings(home).lora_history["sdxl-pixel"]
    assert history[-1].evaluation_sha256 == digest(encode(passing)) and not history[-1].evaluation_waived


def test_unevaluated_activation_is_recorded_as_waived(tmp_path):
    home, _, record = prepared_run(tmp_path)
    activate_lora(home, "sdxl-pixel", record.file.sha256, 1.0, require_evaluation=False)
    entry = load_settings(home).lora_history["sdxl-pixel"][-1]
    assert entry.evaluation_waived and entry.evaluation_sha256 is None
