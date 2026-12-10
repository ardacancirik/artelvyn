from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from .domain import DatasetInput, DatasetManifest, DatasetSample, DatasetSpec, Finding, QAReport
from .errors import ArtelvynError
from .pixels import png_bytes, read_png
from .storage import digest


@dataclass(frozen=True)
class DatasetBundle:
    manifest: DatasetManifest
    images: tuple[bytes, ...]
    preview: Image.Image
    findings: QAReport


def _fingerprint(source: Image.Image) -> tuple[int, np.ndarray]:
    sample = source.convert("L").resize((9, 8), Image.Resampling.BILINEAR)
    grey = np.asarray(sample)
    bits = np.packbits((grey[:, :-1] < grey[:, 1:]).reshape(-1)).tobytes()
    colors = np.asarray(source.resize((8, 8), Image.Resampling.BILINEAR), dtype=np.int16)
    return int.from_bytes(bits, "big"), colors


def prepare_dataset(spec: DatasetSpec, inputs: tuple[DatasetInput, ...], read_blob: Callable[[str], bytes],
                    check: Callable[[], None]) -> DatasetBundle:
    geometry = spec.geometry
    size = geometry.image_px
    mode = Image.Resampling.NEAREST if geometry.pixel_art else Image.Resampling.LANCZOS
    findings = []
    samples = []
    images = []
    exact = set()
    previous = []
    similar = []
    preview_count = min(8, len(inputs))
    preview = Image.new("RGB", (128 * min(preview_count, 4), 128 * ((preview_count + 3) // 4)))
    for index, (item, source) in enumerate(zip(spec.items, inputs, strict=True)):
        check()
        with read_png(read_blob(source.image_sha256)) as original:
            visible = original.getchannel("A").getbbox()
            if visible is None:
                raise ArtelvynError("INVALID_DATASET_IMAGE", f"Sample {index + 1} has no visible pixels")
            scaled = ImageOps.contain(original, (size, size), mode)
        canvas = Image.new("RGBA", (size, size), geometry.matte)
        canvas.alpha_composite(scaled, ((size - scaled.width) // 2, (size - scaled.height) // 2))
        normalized = canvas.convert("RGB")
        data = png_bytes(normalized)
        sha256 = digest(data)
        if sha256 in exact:
            raise ArtelvynError("DUPLICATE_DATASET_IMAGE", f"Sample {index + 1} duplicates pixels from another normalized sample")
        exact.add(sha256)
        fingerprint, colors = _fingerprint(normalized)
        for other_index, (other_fingerprint, other_colors, other_split) in enumerate(previous):
            if (fingerprint ^ other_fingerprint).bit_count() <= 3 and np.abs(colors - other_colors).mean() <= 12:
                if item.split != other_split:
                    similar.append((other_index + 1, index + 1))
        previous.append((fingerprint, colors, item.split))
        if index < preview_count:
            preview.paste(normalized.resize((128, 128), mode), (index % 4 * 128, index // 4 * 128))
        path = f"{item.split}/{index + 1:04}.png"
        samples.append(DatasetSample(image=path, caption=source.caption, sha256=sha256, source_sha256=source.image_sha256,
                                     source_manifest=source.manifest,
                                     source_reference_id=source.reference.reference_id if source.reference else None,
                                     training_rights=item.training_rights, split=item.split))
        images.append(data)
    if similar:
        examples = ", ".join(f"{first}/{second}" for first, second in similar[:5])
        findings.append(Finding(code="DATASET_SIMILAR_SPLITS", severity="review",
                                message=f"Review {len(similar)} near-duplicate train and validation pairs ({examples})."))
    if not any(item.split == "validation" for item in spec.items):
        findings.append(Finding(code="DATASET_NO_VALIDATION", severity="review",
                                message="The dataset has no held-out validation samples."))
    return DatasetBundle(DatasetManifest(geometry=geometry, samples=tuple(samples)), tuple(images), preview,
                         QAReport(passed=True, findings=tuple(findings)))


def dataset_toml(manifest: DatasetManifest, data_root: Path | None = None) -> bytes:
    size = manifest.geometry.image_px
    lines = ['[general]', 'caption_extension = ".txt"']
    for split in ("train", "validation"):
        if not any(sample.split == split for sample in manifest.samples):
            continue
        path = (data_root / split).as_posix() if data_root else split
        lines.extend(['', '[[datasets]]', f'resolution = [{size}, {size}]', 'batch_size = 1', 'enable_bucket = false'])
        if split == "validation":
            lines.append('validation_split = 1.0')
        repeats = 1 if split == "validation" else manifest.geometry.repeats
        lines.extend(['', '[[datasets.subsets]]', f'image_dir = {json.dumps(path, ensure_ascii=False)}',
                      f'num_repeats = {repeats}'])
    return ("\n".join(lines) + "\n").encode()
