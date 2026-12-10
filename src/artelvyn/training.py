from __future__ import annotations

import json
import os
import struct
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from pydantic import Field

from .datasets import dataset_toml
from .domain import AssetManifest, DatasetManifest, DatasetSpec, Digest, Seed, Slug, Versioned
from .errors import ArtelvynError
from .storage import atomic_write, digest, encode, exclusive_lock, safe_path, sha256_file


class TrainingOptions(Versioned):
    steps: Annotated[int, Field(ge=1, le=100_000)] = 400
    rank: Annotated[int, Field(ge=1, le=128)] = 4
    seed: Seed = 42
    precision: Literal["bf16", "fp16"] = "bf16"


class TrainingPlan(Versioned):
    trainer: Literal["sd-scripts-sdxl"] = "sd-scripts-sdxl"
    name: Slug
    dataset_manifest_sha256: Digest
    checkpoint: str
    checkpoint_sha256: Digest
    run_directory: str
    config_sha256: Digest
    dataset_config_sha256: Digest
    options: TrainingOptions


class TrainingReceipt(Versioned):
    plan_sha256: Digest
    trainer_sha256: Digest
    model: str
    model_sha256: Digest
    elapsed_s: float = Field(ge=0)
    completed_at: datetime


def _weights_header(path: Path) -> dict:
    if path.suffix.lower() != ".safetensors" or not path.is_file():
        raise ArtelvynError("INVALID_CHECKPOINT", "Select a local safetensors file")
    with path.open("rb") as stream:
        raw = stream.read(8)
        size = struct.unpack("<Q", raw)[0] if len(raw) == 8 else 0
        if not 2 <= size <= 16 * 1024 * 1024 or size + 8 >= path.stat().st_size:
            raise ArtelvynError("INVALID_CHECKPOINT", "The safetensors header has an invalid size")
        try:
            header = json.loads(stream.read(size))
        except (UnicodeError, ValueError) as exc:
            raise ArtelvynError("INVALID_CHECKPOINT", "Could not read the safetensors header") from exc
        if not isinstance(header, dict):
            raise ArtelvynError("INVALID_CHECKPOINT", "The safetensors header does not describe a tensor map")
        return header


def check_sdxl_checkpoint(checkpoint: Path) -> None:
    header = _weights_header(checkpoint)
    prefixes = ("conditioner.embedders.0.", "conditioner.embedders.1.", "model.diffusion_model.", "first_stage_model.")
    if any(not any(name.startswith(prefix) for name in header) for prefix in prefixes):
        raise ArtelvynError("INVALID_CHECKPOINT", "Use a complete single-file SDXL base checkpoint with both text encoders")


def _dataset_files(bundle: Path) -> tuple[bytes, DatasetManifest, list[str]]:
    manifest_bytes = safe_path(bundle, "artelvyn-manifest.json").read_bytes()
    manifest = AssetManifest.model_validate_json(manifest_bytes)
    if not isinstance(manifest.resolved_spec.spec, DatasetSpec) or not manifest.qa.passed:
        raise ArtelvynError("INVALID_DATASET", "Select a published Artelvyn training dataset bundle that passed QA")
    artifacts = {artifact.path: artifact for artifact in manifest.artifacts}
    metadata = safe_path(bundle, "dataset.json")
    if "dataset.json" not in artifacts or sha256_file(metadata) != artifacts["dataset.json"].sha256:
        raise ArtelvynError("INTEGRITY_FAILED", "The dataset metadata differs from its manifest")
    dataset = DatasetManifest.model_validate_json(metadata.read_bytes())
    files = []
    for sample in dataset.samples:
        caption = sample.image.removesuffix(".png") + ".txt"
        if not sample.image.startswith(sample.split + "/") or not sample.image.endswith(".png"):
            raise ArtelvynError("INVALID_DATASET", "A dataset sample has an invalid split path")
        for name in (sample.image, caption):
            artifact = artifacts.get(name)
            path = safe_path(bundle, name)
            if artifact is None or not path.is_file() or sha256_file(path) != artifact.sha256:
                raise ArtelvynError("INTEGRITY_FAILED", f"Dataset content differs from the published revision at {name}")
            files.append(name)
        if artifacts[sample.image].sha256 != sample.sha256:
            raise ArtelvynError("INTEGRITY_FAILED", f"The recorded source digest differs at {sample.image}")
    if len(files) != len(set(files)):
        raise ArtelvynError("INVALID_DATASET", "The dataset contains duplicate file paths")
    return manifest_bytes, dataset, files


def _toml(values: dict) -> bytes:
    return "".join(f"{key} = {json.dumps(value, ensure_ascii=False)}\n" for key, value in values.items()).encode()


def plan_training(bundle: Path, checkpoint: Path, run_directory: Path, name: str, options: TrainingOptions) -> TrainingPlan:
    bundle, checkpoint = bundle.resolve(strict=True), checkpoint.resolve(strict=True)
    run_directory = run_directory.resolve()
    if run_directory == bundle or run_directory.is_relative_to(bundle):
        raise ArtelvynError("INVALID_PATH", "Choose a training directory outside the immutable dataset bundle")
    check_sdxl_checkpoint(checkpoint)
    manifest, dataset, files = _dataset_files(bundle)
    dataset_config = dataset_toml(dataset, run_directory / "data")
    config = _toml({
        "pretrained_model_name_or_path": checkpoint.as_posix(),
        "dataset_config": (run_directory / "dataset.toml").as_posix(),
        "output_dir": (run_directory / "models").as_posix(),
        "output_name": name,
        "save_model_as": "safetensors",
        "save_precision": options.precision,
        "mixed_precision": options.precision,
        "network_module": "networks.lora",
        "network_train_unet_only": True,
        "network_dim": options.rank,
        "network_alpha": options.rank,
        "max_train_steps": options.steps,
        "gradient_checkpointing": True,
        "cache_latents": True,
        "cache_latents_to_disk": True,
        "cache_text_encoder_outputs": True,
        "cache_text_encoder_outputs_to_disk": True,
        "optimizer_type": "Adafactor",
        "optimizer_args": ["relative_step=False", "scale_parameter=False", "warmup_init=False"],
        "learning_rate": 0.0001,
        "lr_scheduler": "constant",
        "max_data_loader_n_workers": 0,
        "sdpa": True,
        "no_half_vae": options.precision == "fp16",
        "validate_every_n_epochs": 1,
        "max_validation_steps": 4,
        "seed": options.seed,
    })
    plan = TrainingPlan(name=name, dataset_manifest_sha256=digest(manifest), checkpoint=str(checkpoint),
                        checkpoint_sha256=sha256_file(checkpoint), run_directory=str(run_directory),
                        config_sha256=digest(config), dataset_config_sha256=digest(dataset_config), options=options)
    run_directory.parent.mkdir(parents=True, exist_ok=True)
    with exclusive_lock(run_directory.with_name(run_directory.name + ".plan.lock")):
        if run_directory.exists():
            previous = run_directory / "plan.json"
            if previous.is_file() and TrainingPlan.model_validate_json(previous.read_bytes()) == plan:
                verify_training_plan(run_directory, checkpoint_hash=False)
                return plan
            raise ArtelvynError("CONFLICT", "The training directory already exists with a different plan")
        with TemporaryDirectory(dir=run_directory.parent, prefix=".artelvyn-training-") as temporary:
            staging = Path(temporary) / "run"
            for name in files:
                target = safe_path(staging, "data/" + name)
                atomic_write(target, safe_path(bundle, name).read_bytes())
            atomic_write(staging / "data" / "artelvyn-manifest.json", manifest)
            atomic_write(staging / "data" / "dataset.json", safe_path(bundle, "dataset.json").read_bytes())
            atomic_write(staging / "dataset.toml", dataset_config)
            atomic_write(staging / "training.toml", config)
            atomic_write(staging / "plan.json", encode(plan))
            staging.rename(run_directory)
    return plan


def verify_training_plan(run_directory: Path, *, checkpoint_hash: bool = True) -> TrainingPlan:
    plan = TrainingPlan.model_validate_json(safe_path(run_directory, "plan.json").read_bytes())
    if Path(plan.run_directory) != run_directory:
        raise ArtelvynError("CONFLICT", "The run directory moved. Prepare a training plan at its current location")
    manifest, _, paths = _dataset_files(safe_path(run_directory, "data"))
    if digest(manifest) != plan.dataset_manifest_sha256:
        raise ArtelvynError("INTEGRITY_FAILED", "Training data differs from the pinned dataset manifest")
    for name, expected in (("training.toml", plan.config_sha256), ("dataset.toml", plan.dataset_config_sha256)):
        if sha256_file(safe_path(run_directory, name)) != expected:
            raise ArtelvynError("INTEGRITY_FAILED", f"The training configuration was modified: {name}")
    expected_paths = set(paths)
    for split in ("train", "validation"):
        directory = safe_path(run_directory, f"data/{split}")
        if not directory.is_dir():
            continue
        for path in directory.iterdir():
            relative = f"{split}/{path.name}"
            if relative not in expected_paths and path.suffix != ".npz":
                raise ArtelvynError("UNEXPECTED_TRAINING_FILE", f"An extra file would change the training input: {relative}")
    if checkpoint_hash and sha256_file(Path(plan.checkpoint)) != plan.checkpoint_sha256:
        raise ArtelvynError("INTEGRITY_FAILED", "The base checkpoint differs from the training plan")
    return plan


def run_training(run_directory: Path, trainer: Path, python: Path) -> TrainingReceipt:
    run_directory = run_directory.resolve(strict=True)
    script = (trainer.resolve(strict=True) / "sdxl_train_network.py")
    python = Path(os.path.abspath(python))
    if not script.is_file() or not python.is_file():
        raise ArtelvynError("TRAINER_NOT_READY", "Select an installed sd-scripts directory and its Python interpreter")
    with exclusive_lock(run_directory / "run.lock"):
        plan = verify_training_plan(run_directory)
        receipt_path = run_directory / "training-receipt.json"
        model = safe_path(run_directory, f"models/{plan.name}.safetensors")
        plan_hash = digest(encode(plan))
        script_hash = sha256_file(script)
        if receipt_path.is_file():
            receipt = TrainingReceipt.model_validate_json(receipt_path.read_bytes())
            if (receipt.plan_sha256 == plan_hash and receipt.trainer_sha256 == script_hash and model.is_file()
                    and sha256_file(model) == receipt.model_sha256):
                return receipt
            raise ArtelvynError("CONFLICT", "A different training receipt or model occupies this directory")
        if model.exists():
            raise ArtelvynError("CONFLICT", "A model already occupies the planned output path")
        model.parent.mkdir(parents=True, exist_ok=True)
        log_path = run_directory / "training.log"
        started = time.monotonic()
        with log_path.open("ab") as log, subprocess.Popen(
            [str(python), "-X", "utf8", str(script), "--config_file", str(run_directory / "training.toml")],
            cwd=run_directory, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        ) as process:
            try:
                code = process.wait()
            except KeyboardInterrupt:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                raise ArtelvynError("CANCELLED", "Training was interrupted") from None
        if code != 0 or not model.is_file():
            raise ArtelvynError("TRAINING_FAILED", f"The local trainer exited with code {code}. Inspect {log_path.name}.")
        header = _weights_header(model)
        if not any("lora_down" in key for key in header) or not any("lora_up" in key for key in header):
            raise ArtelvynError("TRAINING_FAILED", "The output does not contain LoRA tensors")
        receipt = TrainingReceipt(plan_sha256=plan_hash, trainer_sha256=script_hash, model=str(model),
                                  model_sha256=sha256_file(model), elapsed_s=round(time.monotonic() - started, 3),
                                  completed_at=datetime.now(timezone.utc))
        atomic_write(receipt_path, encode(receipt))
        return receipt
