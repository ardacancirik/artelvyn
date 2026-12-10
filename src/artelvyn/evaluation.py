"""Held-out evaluation of a trained LoRA against its base checkpoint before activation."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

import httpx
import numpy as np
from pydantic import Field

from .config import ComfySettings, ModelFile
from .domain import AssetManifest, Digest, Record, Seed, Versioned
from .errors import ArtelvynError
from .pixels import _oklab, read_png, rgb
from .providers import ComfyProvider, StepContext
from .storage import atomic_write, digest, encode, safe_path, sha256_file
from .training import _dataset_files

# generate(positive, negative, seed, use_lora) returns PNG bytes.
Generator = Callable[[str, str, int, bool], bytes]
MIN_WIN_RATE = 2 / 3


class EvaluationSample(Record):
    caption: str
    reference_sha256: Digest
    seed: Seed
    base_sha256: Digest
    lora_sha256: Digest
    base_score: float
    lora_score: float


class EvaluationReport(Versioned):
    lora_sha256: Digest
    base_sha256: Digest
    dataset_manifest_sha256: Digest
    strength: Annotated[float, Field(gt=0, le=2)]
    samples: tuple[EvaluationSample, ...] = Field(min_length=1)
    win_rate: float
    mean_improvement: float
    passed: bool
    reasons: tuple[str, ...] = ()
    completed_at: datetime


def _pixels(content: bytes, size: int = 256) -> np.ndarray:
    with read_png(content) as image:
        rgba = np.asarray(image.convert("RGBA").resize((size, size)))
    visible = rgba[..., 3] > 127
    colors = rgba[..., :3][visible] if visible.any() else rgba[..., :3].reshape(-1, 3)
    return _oklab(colors.reshape(-1, 3))


def style_score(image: bytes, reference: bytes, palette: tuple[str, ...]) -> float:
    """Lower is closer: OKLab distribution distance to the held-out image plus distance to the style palette."""
    generated, target = _pixels(image), _pixels(reference)
    quantiles = np.linspace(0, 1, 64)
    distribution = float(np.mean([np.mean(np.abs(np.quantile(generated[:, axis], quantiles) - np.quantile(target[:, axis], quantiles)))
                                  for axis in range(3)]))
    if not palette:
        return distribution
    swatches = _oklab(np.array([rgb(color) for color in palette]))
    nearest = np.min(np.linalg.norm(generated[:, None, :] - swatches[None, :, :], axis=2), axis=1)
    return distribution + float(np.mean(nearest))


def evaluate_lora(run_directory: Path, lora_sha256: str, base_sha256: str, strength: float, generate: Generator,
                  seeds: tuple[int, ...] = (1, 2), negative: str = "blurry, photo, text, watermark") -> EvaluationReport:
    manifest_bytes, dataset, _ = _dataset_files(safe_path(run_directory, "data"))
    palette = tuple(AssetManifest.model_validate_json(manifest_bytes).resolved_spec.art.palette or ())
    held_out = [sample for sample in dataset.samples if sample.split == "validation"]
    if not held_out:
        raise ArtelvynError("INVALID_DATASET", "Reserve validation images in the dataset to evaluate a LoRA")
    output = safe_path(run_directory, "evaluation")
    output.mkdir(exist_ok=True)
    samples, reasons = [], []
    for sample in held_out:
        reference = safe_path(run_directory, f"data/{sample.image}").read_bytes()
        for seed in seeds:
            pair = {}
            for use_lora in (False, True):
                content = generate(sample.caption, negative, seed, use_lora)
                with read_png(content) as image:
                    spread = np.asarray(image.convert("RGB"), dtype=np.float64).std()
                if spread < 2:
                    reasons.append(f"{'LoRA' if use_lora else 'Base'} output for seed {seed} is blank")
                atomic_write(output / f"{digest(content)}.png", content)
                pair[use_lora] = (digest(content), style_score(content, reference, palette))
            samples.append(EvaluationSample(caption=sample.caption, reference_sha256=sample.sha256, seed=seed,
                                            base_sha256=pair[False][0], lora_sha256=pair[True][0],
                                            base_score=pair[False][1], lora_score=pair[True][1]))
    improvements = [item.base_score - item.lora_score for item in samples]
    win_rate = sum(value > 0 for value in improvements) / len(improvements)
    mean = float(np.mean(improvements))
    if win_rate < MIN_WIN_RATE:
        reasons.append(f"The LoRA was closer to the held-out style in {win_rate:.0%} of samples. At least {MIN_WIN_RATE:.0%} is required")
    if mean <= 0:
        reasons.append("The LoRA did not improve the mean style score over the base checkpoint")
    report = EvaluationReport(lora_sha256=lora_sha256, base_sha256=base_sha256, dataset_manifest_sha256=digest(manifest_bytes),
                              strength=strength, samples=tuple(samples), win_rate=win_rate, mean_improvement=mean,
                              passed=not reasons, reasons=tuple(reasons), completed_at=datetime.now(timezone.utc))
    atomic_write(safe_path(run_directory, "evaluation-report.json"), encode(report))
    return report


def comfy_generator(settings: ComfySettings, checkpoint: ModelFile, lora: ModelFile, strength: float, size: int,
                    context: StepContext) -> Generator:
    """Generate on the dedicated local ComfyUI with and without the LoRA, after verifying both weights."""
    root = settings.model_root.resolve(strict=True)
    for folder, model in (("checkpoints", checkpoint), ("loras", lora)):
        if sha256_file(safe_path(root, f"{folder}/{model.name}")) != model.sha256:
            raise ArtelvynError("INTEGRITY_FAILED", f"Model hash does not match {model.name}")
    provider = ComfyProvider(settings)

    def generate(positive: str, negative: str, seed: int, use_lora: bool) -> bytes:
        graph = {"1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": checkpoint.name}}}
        model, clip = ["1", 0], ["1", 1]
        if use_lora:
            graph["2"] = {"class_type": "LoraLoader", "inputs": {"model": model, "clip": clip, "lora_name": lora.name,
                                                                 "strength_model": strength, "strength_clip": strength}}
            model, clip = ["2", 0], ["2", 1]
        graph.update({
            "5": {"class_type": "EmptyLatentImage", "inputs": {"width": size, "height": size, "batch_size": 1}},
            "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": clip, "text": positive}},
            "7": {"class_type": "CLIPTextEncode", "inputs": {"clip": clip, "text": negative}},
            "8": {"class_type": "KSampler", "inputs": {"model": model, "positive": ["6", 0], "negative": ["7", 0],
                                                       "latent_image": ["5", 0], "seed": seed, "steps": 24, "cfg": 6.0,
                                                       "sampler_name": "euler", "scheduler": "normal", "denoise": 1.0}},
            "10": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["1", 2]}},
            "9": {"class_type": "PreviewImage", "inputs": {"images": ["10", 0]}},
        })
        with httpx.Client(base_url=settings.url, timeout=5, trust_env=False) as client:
            try:
                stats = client.get("/system_stats").raise_for_status().json()
                if stats.get("system", {}).get("comfyui_version") != settings.version:
                    raise ArtelvynError("MODEL_NOT_READY", "Running ComfyUI version does not match the pinned version")
                queue = client.get("/queue").raise_for_status().json()
                if queue.get("queue_running") or queue.get("queue_pending"):
                    raise ArtelvynError("PROVIDER_BUSY", "The dedicated ComfyUI queue must be idle", retryable=True)
                prompt_id = str(uuid4())
                queued = client.post("/prompt", json={"prompt": graph, "prompt_id": prompt_id, "client_id": prompt_id})
                if queued.is_error:
                    raise ArtelvynError("PROVIDER_FAILED", f"ComfyUI rejected the evaluation graph (HTTP {queued.status_code})")
                return provider._wait(client, str(UUID(queued.json()["prompt_id"])), context)
            except httpx.ConnectError as exc:
                raise ArtelvynError("MODEL_NOT_READY", "The dedicated ComfyUI service is unreachable", retryable=True) from exc
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                raise ArtelvynError("PROVIDER_FAILED", "ComfyUI returned an invalid or incomplete response") from exc

    return generate


def store_report(home: Path, report: EvaluationReport) -> Path:
    path = safe_path(home, f"lora-evaluations/{report.lora_sha256}.json")
    atomic_write(path, encode(report))
    return path


def load_report(home: Path, lora_sha256: str) -> EvaluationReport | None:
    path = safe_path(home, f"lora-evaluations/{lora_sha256}.json")
    return EvaluationReport.model_validate_json(path.read_bytes()) if path.is_file() else None

