import io
import wave
from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest
from pydantic import TypeAdapter, ValidationError

from artelvyn.config import find_artcraft
from artelvyn.domain import AssetSpec, JobSubmission, ProjectConfig, SoundGeometry, StyleProfile
from artelvyn.sound import _resolve, read_wav, write_wav
from artelvyn.studio import Studio
from artelvyn.worker import Worker

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def steps(*items):
    return SoundGeometry(seconds=1, steps=[{"command": command, "params": params} for command, params in items])


def test_sound_steps_use_only_built_in_instruments_and_earlier_results():
    assert steps(("track.new", {"kind": "instrument", "name": "a", "instrument": "subtractive_synth"}),
                 ("midi.new_clip", {"track": "a"}), ("midi.note_add", {"clip": "$1.clip", "pitch": 60, "start_ticks": 0}))
    for command in ("file.import_audio", "file.bounce_mix", "mix.sampler_load", "session.open", "setup.midi_studio",
                    "mix.insert_state", "app.quit"):
        with pytest.raises(ValidationError, match="not an allowed SoundCraft command"):
            steps((command, {}))
    for params in ({"track": "a", "slot": 0, "plugin": "vst3:0123"}, {"plugin": "CLAP:com.example.synth"},
                   {"track": "a", "path": "C:/samples/boom.wav"}):
        with pytest.raises(ValidationError, match="may not name files, code or plug-ins"):
            steps(("mix.insert", params))
    with pytest.raises(ValidationError, match="earlier step"):
        steps(("midi.note_add", {"clip": "$0.clip"}))
    for name in ("sfx-coin.json", "sfx-spell-cast.json", "sfx-impact.json"):
        assert TypeAdapter(AssetSpec).validate_json((EXAMPLES / name).read_bytes()).kind == "sound-effect"


def test_references_and_wav_round_trip():
    results = [{"tracks": [1]}, {"clip": 2, "start": 0}]
    assert _resolve({"track": "$0.tracks", "clip": "$1.clip", "notes": ["$1.start", "plain"]}, results) == {
        "track": 1, "clip": 2, "notes": [0, "plain"]}
    tone = 0.5 * np.sin(np.linspace(0, 2 * np.pi * 440, 44100, endpoint=False))[:, None]
    data = write_wav(tone, 44100)
    with wave.open(io.BytesIO(data)) as stream:
        assert (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) == (1, 2, 44100)
    decoded, rate = read_wav(data)
    assert rate == 44100 and np.abs(decoded - tone).max() < 1e-4


def dominant_hz(samples, rate, start, end):
    window = samples[int(start * rate):int(end * rate), 0]
    spectrum = np.abs(np.fft.rfft(window * np.hanning(len(window)), 8192))
    return float(np.fft.rfftfreq(8192, 1 / rate)[spectrum.argmax()])


@pytest.mark.skipif(find_artcraft(None, "soundcraft") is None, reason="ArtCraft SoundCraft is not installed")
def test_soundcraft_coin_plays_its_two_notes(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    (game / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    studio = Studio(tmp_path / "home")
    studio.register_project(game, ProjectConfig(project_id="medieval-strategy", destinations={"generated": "generated"}))
    studio.add_style(StyleProfile.model_validate_json((EXAMPLES / "arcane-style.json").read_bytes()))
    spec = TypeAdapter(AssetSpec).validate_json((EXAMPLES / "sfx-coin.json").read_bytes())
    job = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
    assert Worker(studio).serve(once=True) == 1
    assert studio.status(job.job_id).state == "succeeded", studio.status(job.job_id).error
    _, manifest = studio.manifest_for_job(job.job_id)
    assert manifest.qa.passed, manifest.qa
    roles = {item.role: item for item in manifest.artifacts}
    assert {"sound", "sound-metadata", "preview", "scene"} <= set(roles) and roles["sound"].media_type == "audio/wav"
    samples, rate = read_wav(studio.blobs.read("medieval-strategy", roles["sound"].sha256))
    assert rate == 44100 and samples.shape[1] == 1
    assert abs(20 * np.log10(np.abs(samples).max()) - spec.geometry.peak_dbfs) < 0.1
    # B5 (988 Hz), then E6 (1319 Hz): the notes, timing and instrument all came through.
    assert abs(dominant_hz(samples, rate, 0.0, 0.05) - 987.8) < 15
    assert abs(dominant_hz(samples, rate, 0.08, 0.14) - 1318.5) < 15
