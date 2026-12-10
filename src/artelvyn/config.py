from __future__ import annotations

import os
import shutil
from pathlib import Path
from urllib.parse import urlsplit

from typing import Literal

from pydantic import Field, field_validator, model_serializer

from .domain import Digest, LicenseEvidence, Record


class ModelFile(Record):
    name: str = Field(min_length=1, max_length=240)
    sha256: Digest
    license: LicenseEvidence


ModelFolder = Literal["checkpoints", "loras", "controlnet", "vae", "unet", "diffusion_models", "clip", "text_encoders",
                      "clip_vision", "upscale_models"]


class ExtraModel(ModelFile):
    folder: ModelFolder


class GraphTemplate(Record):
    sha256: Digest
    output_node: str = Field(pattern=r"[A-Za-z0-9_:.-]{1,64}")
    placeholders: tuple[str, ...]


class ComfyRecipe(Record):
    checkpoint: ModelFile
    lora: ModelFile | None = None
    lora_strength: float = Field(default=1.0, gt=0, le=2)
    pose_controlnet: ModelFile | None = None
    graph: GraphTemplate | None = Field(default=None, description="Owner-registered ComfyUI API graph that replaces the built-in graph")
    extra_models: dict[str, ExtraModel] = Field(default_factory=dict, description="Hash-checked weights a graph selects with {{model.<slot>}}")

    @model_serializer(mode="wrap")
    def omit_absent_pose_controlnet(self, handler):
        data = handler(self)
        if self.pose_controlnet is None:
            data.pop("pose_controlnet", None)
        if self.graph is None:
            data.pop("graph", None)
        if not self.extra_models:
            data.pop("extra_models", None)
        return data


class ComfySettings(Record):
    url: str = "http://127.0.0.1:8188"
    version: str = Field(min_length=1, max_length=160)
    model_root: Path
    recipes: dict[str, ComfyRecipe]
    min_free_vram_mib: int = Field(default=800, ge=128, le=4096)

    @field_validator("url")
    @classmethod
    def local_service_only(cls, value: str) -> str:
        parts = urlsplit(value)
        if (parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "::1") or parts.username
                or parts.password or parts.path not in ("", "/") or parts.query or parts.fragment):
            raise ValueError("ComfyUI must run at a dedicated HTTP loopback address")
        return value.rstrip("/")


class LoRAActivation(Record):
    previous: ModelFile | None
    previous_strength: float = Field(gt=0, le=2)
    installed_sha256: Digest
    installed_strength: float = Field(gt=0, le=2)
    evaluation_sha256: Digest | None = Field(default=None, description="Passing held-out evaluation report for this activation")
    evaluation_waived: bool = False

    @model_serializer(mode="wrap")
    def omit_absent_evaluation(self, handler):
        data = handler(self)
        if self.evaluation_sha256 is None:
            data.pop("evaluation_sha256", None)
        if not self.evaluation_waived:
            data.pop("evaluation_waived", None)
        return data


class TripoSRSettings(Record):
    python: Path
    source_archive: Path
    model_root: Path
    commercial_use_reviewed: bool = False

    @field_validator("python", "source_archive", "model_root")
    @classmethod
    def absolute_path(cls, path: Path) -> Path:
        if not path.is_absolute():
            raise ValueError("TripoSR runtime and model paths must be absolute")
        return path


REMOTE_WORKFLOWS = frozenset({"sdxl-pixel", "sdxl-pose", "sd15", "triposr-mesh"})


class RemoteSettings(Record):
    workflows: tuple[Literal["sdxl-pixel", "sdxl-pose", "sd15", "triposr-mesh"], ...] = Field(
        min_length=1, description="GPU workflows that wait for a remote worker instead of the local worker")
    lease_s: int = Field(default=90, ge=15, le=3600)


class Settings(Record):
    blender: Path | None = None
    artcraft: Path | None = Field(default=None, description="The ArtCraft suite folder, holding AniCraft, EffectCraft and VectorCraft")
    comfy: ComfySettings | None = None
    lora_history: dict[str, tuple[LoRAActivation, ...]] = Field(default_factory=dict)
    triposr: TripoSRSettings | None = None
    remote: RemoteSettings | None = None

    @model_serializer(mode="wrap")
    def omit_unconfigured_triposr(self, handler):
        data = handler(self)
        if self.triposr is None:
            data.pop("triposr", None)
        if self.remote is None:
            data.pop("remote", None)
        if self.artcraft is None:
            data.pop("artcraft", None)
        return data


def load_settings(home: Path) -> Settings:
    path = home / "settings.json"
    return Settings.model_validate_json(path.read_bytes()) if path.is_file() else Settings()


ARTCRAFT_APPS = {"anicraft": "AniCraft", "effectcraft": "EffectCraft", "vectorcraft": "VectorCraft",
                 "soundcraft": "SoundCraft"}


def find_artcraft(configured: Path | None, app: str) -> Path | None:
    """The headless CLI of one ArtCraft app: the configured suite folder, then PATH, then the default install."""
    folder, name = ARTCRAFT_APPS[app], f"{app}-cli.exe" if os.name == "nt" else f"{app}-cli"
    if configured is not None:
        candidate = configured / folder / name
        return candidate.resolve() if candidate.is_file() else None
    on_path = shutil.which(f"{app}-cli")
    if on_path:
        return Path(on_path).resolve()
    default = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "ArtCraft" / folder / name
    return default if default.is_file() else None


def find_blender(configured: Path | None) -> Path | None:
    if configured is not None:
        return configured.resolve() if configured.is_file() else None
    on_path = shutil.which("blender")
    if on_path:
        return Path(on_path).resolve()
    pinned = Path(r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe")
    return pinned if pinned.is_file() else None
