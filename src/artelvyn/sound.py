"""Game sound effects performed by SoundCraft run headless, then trimmed, normalized and measured by Artelvyn.

Steps run one at a time on a session file in the job folder, so a step can use an earlier step's result
("$2.clip"). Only built-in instruments and effects play: third-party plug-ins load native code and are refused.
"""
from __future__ import annotations

import io
import json
import math
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .artcraft import _run
from .domain import STEP_REFERENCE, Finding, QAReport, SoundSpec
from .errors import ArtelvynError
from .providers import StepContext

SESSION = "session.scraft"
SILENCE_DB = -60.0
TAIL_MS = 30
FADE_MS = 6


@dataclass(frozen=True)
class SoundResult:
    wav: bytes
    samples: np.ndarray
    rate: int
    raw_peak_db: float
    trimmed_s: float
    log: list[dict]


def db(value: float) -> float:
    return 20 * math.log10(max(value, 1e-9))


def _resolve(value, results: list[dict]):
    if isinstance(value, dict):
        return {key: _resolve(item, results) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve(item, results) for item in value]
    if isinstance(value, str) and (match := STEP_REFERENCE.match(value)):
        index, field = int(match.group(1)), match.group(2)
        result = results[index]
        if not isinstance(result, dict) or field not in result:
            raise ArtelvynError("INVALID_SPEC", f"Step {index} returned no {field}")
        found = result[field]
        return found[0] if isinstance(found, list) and len(found) == 1 else found
    return value


def _result(output: str, command: str) -> dict:
    for line in output.splitlines():
        if line.startswith(f"{command}: "):
            payload = json.loads(line[len(command) + 2:])
            return payload if isinstance(payload, dict) else {"result": payload}
    raise ArtelvynError("PROVIDER_FAILED", f"SoundCraft printed no result for {command}: {output[-600:].strip()}")


def read_wav(data: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(data)) as stream:
        channels, width, rate = stream.getnchannels(), stream.getsampwidth(), stream.getframerate()
        raw = stream.readframes(stream.getnframes())
    if width == 3:
        bytes_ = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        values = (bytes_[:, 0].astype(np.int32) | bytes_[:, 1].astype(np.int32) << 8 | bytes_[:, 2].astype(np.int32) << 16)
        values = np.where(values & 0x800000, values - 0x1000000, values) / 8388608.0
    elif width == 2:
        values = np.frombuffer(raw, dtype="<i2") / 32768.0
    else:
        raise ArtelvynError("PROVIDER_FAILED", f"SoundCraft wrote an unexpected {width * 8}-bit WAV")
    return values.reshape(-1, channels).astype(np.float64), rate


def write_wav(samples: np.ndarray, rate: int) -> bytes:
    pcm = np.clip(np.round(samples * 32767), -32768, 32767).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as stream:
        stream.setnchannels(samples.shape[1])
        stream.setsampwidth(2)
        stream.setframerate(rate)
        stream.writeframes(pcm.tobytes())
    return buffer.getvalue()


def perform(spec: SoundSpec, cli: Path, context: StepContext) -> SoundResult:
    geometry = spec.geometry
    results: list[dict] = []
    for index, step in enumerate(geometry.steps):
        params = _resolve(step.params, results)
        arguments = ["run", "--cmd", f"{step.command}={json.dumps(params)}", "--save", SESSION]
        if index:
            arguments[1:1] = ["--in", SESSION]
            arguments.append("--in-place")
        output = _run(cli, arguments, context, "SoundCraft", f"soundcraft-step-{index:03d}.log")
        if f"error: {step.command}" in output or output.lstrip().startswith("error:"):
            raise ArtelvynError("PROVIDER_FAILED", f"SoundCraft step {index} failed: {output[-800:].strip()}")
        results.append(_result(output, step.command))
    _run(cli, ["run", "--in", SESSION, "--bounce", "bounce.wav", "--start", "0", "--end", f"{geometry.seconds:.4f}"],
         context, "SoundCraft", "soundcraft-bounce.log")
    source = "bounce.wav"
    with wave.open(str(context.directory / source)) as stream:
        bounced_rate = stream.getframerate()
    if bounced_rate != geometry.sample_rate:
        _run(cli, ["convert", source, "resampled.wav", "--rate", str(geometry.sample_rate), "--bit-depth", "24",
                   "--no-dither"], context, "SoundCraft", "soundcraft-convert.log")
        source = "resampled.wav"
    samples, rate = read_wav((context.directory / source).read_bytes())
    if geometry.channels == "mono" and samples.shape[1] > 1:
        samples = samples.mean(axis=1, keepdims=True)
    elif geometry.channels == "stereo" and samples.shape[1] == 1:
        samples = np.repeat(samples, 2, axis=1)
    samples = samples - samples.mean(axis=0)
    raw_peak = float(np.abs(samples).max()) if samples.size else 0.0
    trimmed = 0.0
    if geometry.trim_silence and not geometry.loop and raw_peak > 0:
        loud = np.flatnonzero(np.abs(samples).max(axis=1) >= raw_peak * 10 ** (SILENCE_DB / 20))
        end = min(len(samples), int(loud[-1]) + 1 + rate * TAIL_MS // 1000) if loud.size else len(samples)
        trimmed = (len(samples) - end) / rate
        samples = samples[:end]
    if not geometry.loop:
        fade = min(len(samples), rate * FADE_MS // 1000)
        samples[len(samples) - fade:] *= np.linspace(1, 0, fade)[:, None]
    if raw_peak > 0:
        samples = samples * (10 ** (geometry.peak_dbfs / 20) / raw_peak)
    return SoundResult(write_wav(samples, rate), samples, rate, db(raw_peak), trimmed, results)


def measure(result: SoundResult) -> dict:
    samples = result.samples
    mono = samples.mean(axis=1)
    rms = float(np.sqrt(np.mean(mono ** 2))) if mono.size else 0.0
    window = max(1, result.rate // 100)
    loud = np.flatnonzero(np.abs(mono) >= np.abs(mono).max() * 0.1) if mono.size else np.array([])
    return {"seconds": round(len(samples) / result.rate, 4), "sample_rate": result.rate, "channels": samples.shape[1],
            "peak_dbfs": round(db(float(np.abs(samples).max())), 2) if samples.size else None,
            "rms_dbfs": round(db(rms), 2), "raw_peak_dbfs": round(result.raw_peak_db, 2),
            "onset_ms": round(1000 * int(loud[0]) / result.rate, 1) if loud.size else None,
            "trimmed_seconds": round(result.trimmed_s, 4),
            "end_rms_dbfs": round(db(float(np.sqrt(np.mean(mono[-window:] ** 2)))), 2) if mono.size else None}


def validate(spec: SoundSpec, result: SoundResult, metrics: dict) -> QAReport:
    findings = []
    if result.raw_peak_db < SILENCE_DB:
        findings.append(Finding(code="SILENT_AUDIO", severity="error",
                                message="The session played nothing audible: check that notes land inside the bounce"))
    if result.raw_peak_db >= -0.05:
        findings.append(Finding(code="CLIPPED_AUDIO", severity="warning",
                                message="The mix reached full scale before normalizing, so it may have clipped. Lower the levels"))
    if metrics["onset_ms"] is not None and metrics["onset_ms"] > 120:
        findings.append(Finding(code="LATE_ONSET", severity="warning",
                                message=f"The sound starts {metrics['onset_ms']} ms in, which delays it in game"))
    if spec.geometry.loop:
        samples = result.samples
        jump = float(np.abs(samples[0] - samples[-1]).max())
        if jump > 0.1:
            findings.append(Finding(code="LOOP_SEAM", severity="warning",
                                    message="The loop's last and first samples differ enough to click"))
    if metrics["seconds"] < 0.02:
        findings.append(Finding(code="TOO_SHORT", severity="error", message="The sound is shorter than 20 ms"))
    return QAReport(passed=not any(item.severity == "error" for item in findings), findings=tuple(findings))


def waveform(result: SoundResult, width: int = 640, height: int = 160) -> bytes:
    """A waveform picture for review, since previews and the MCP preview tool show images."""
    image = Image.new("RGB", (width, height), (14, 10, 22))
    draw = ImageDraw.Draw(image)
    mono = result.samples.mean(axis=1)
    middle = height // 2
    draw.line((0, middle, width, middle), fill=(58, 33, 82))
    if mono.size:
        chunks = np.array_split(mono, width)
        for x, chunk in enumerate(chunks):
            if chunk.size:
                top, bottom = float(chunk.max()), float(chunk.min())
                draw.line((x, middle - top * (middle - 4), x, middle - bottom * (middle - 4)), fill=(70, 232, 154))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
