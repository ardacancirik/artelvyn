from __future__ import annotations

import json
import logging
import os
import struct
from pathlib import Path

from .config import TripoSRSettings
from .domain import ImageMeshSpec, LicenseEvidence, RegisteredReference
from .errors import ArtelvynError
from .pixels import png_bytes, read_png, validate_glb
from .providers import StepContext, run_local_provider
from .storage import atomic_write, sha256_file


logger = logging.getLogger(__name__)
UPSTREAM = "107cefdc244c39106fa830359024f6a2f1c78871"
MODEL_REVISION = "5b521936b01fbe1890f6f9baed0254ab6351c04a"
SOURCE_SHA256 = "a7b3871a1b4377bef96cbfb99bdc952bdd4f5df9f65fea4208d978a343fd1162"
MODEL_FILES = {
    "model.ckpt": "429e2c6b22a0923967459de24d67f05962b235f79cde6b032aa7ed2ffcd970ee",
    "config.yaml": "74ca708ce086bf68e97709ea6b3d91f14717921c04691e84043f0eb8fcc68e62",
    "dino-config.json": "b87c0270b97db085fd82cf114a761fd0f62ae7914fbd407c752a2260646b689c",
}
RUNNER = Path(__file__).with_name("resources") / "triposr_runner.py"
CLEANUP = RUNNER.with_name("mesh_cleanup.py")


def run_triposr(settings: TripoSRSettings | None, spec: ImageMeshSpec, content: bytes,
                context: StepContext) -> dict[str, str]:
    if settings is None or not settings.python.is_file():
        raise ArtelvynError("MODEL_NOT_READY", "Configure the TripoSR Python runtime in settings.json")
    source = settings.source_archive.resolve()
    model_root = settings.model_root.resolve()
    files = {source: SOURCE_SHA256, **{model_root / name: checksum for name, checksum in MODEL_FILES.items()}}
    for path, checksum in files.items():
        context.check()
        if not path.is_file() or sha256_file(path) != checksum:
            raise ArtelvynError("MODEL_NOT_READY", f"Install the pinned TripoSR component {path.name} and verify its checksum")

    image = context.directory / "reference.png"
    atomic_write(image, content)
    command = [
        str(settings.python), "-IB", str(RUNNER),
        "--source", f"{source}/TripoSR-{UPSTREAM}",
        "--model-root", str(model_root), "--reference", str(image),
        "--resolution", str(spec.resolution), "--size", str(spec.size_m),
    ]
    if spec.texture_px is not None:
        command.extend(("--texture-px", str(spec.texture_px)))
    if spec.triangle_budget is not None:
        command.extend(("--triangle-budget", str(spec.triangle_budget)))
    if spec.surface_cleanup:
        command.append("--surface-cleanup")
    inherited = ("SYSTEMROOT", "WINDIR", "PATH", "LD_LIBRARY_PATH", "CUDA_VISIBLE_DEVICES", "CUDA_DEVICE_ORDER")
    environment = {key: os.environ[key] for key in inherited if key in os.environ}
    environment.update({key: str(context.directory) for key in ("TMP", "TEMP", "TMPDIR", "HF_HOME", "XDG_CACHE_HOME")})
    environment.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", LOGNAME="artelvyn")
    context.emit("Running offline TripoSR reconstruction on CUDA")
    log_path = context.directory / "triposr.log"
    try:
        returncode = run_local_provider(command, context, "TripoSR", environment, log_path)
    except OSError as exc:
        raise ArtelvynError("MODEL_NOT_READY", "The configured TripoSR Python runtime could not start") from exc
    if returncode == 78:
        raise ArtelvynError("MODEL_NOT_READY", "Install the optional xatlas or fast-simplification dependency for this TripoSR job")
    if returncode == 79:
        raise ArtelvynError("TRIANGLE_BUDGET", "This mesh could not fit the triangle budget. Choose a higher budget.")
    if returncode:
        with log_path.open("rb") as log:
            log.seek(max(0, log_path.stat().st_size - 4096))
            logger.error("TripoSR runtime exited with code %d\n%s", returncode, log.read().decode(errors="replace"))
        raise ArtelvynError("PROVIDER_FAILED", "TripoSR could not reconstruct this image. Inspect the worker log.")

    runtime = json.loads((context.directory / "triposr-result.json").read_bytes())
    return {
        "source_sha256": SOURCE_SHA256, "model_revision": MODEL_REVISION, "runner_sha256": sha256_file(RUNNER),
        **{name: value for name, value in MODEL_FILES.items()},
        **{name: str(runtime[name]) for name in ("pytorch", "cuda", "gpu", "peak_allocated_bytes", "source_triangles")},
        **{name: str(runtime[name]) for name in ("xatlas", "fast_simplification", "cleanup_vertices_moved") if name in runtime},
    }


def embedded_base_color(data: bytes, document: dict, primitive: dict, pixels: int) -> bytes:
    try:
        pbr = document["materials"][primitive["material"]]["pbrMetallicRoughness"]
        binding = pbr["baseColorTexture"]
        texture = document["textures"][binding["index"]]
        image = document["images"][texture["source"]]
        view = document["bufferViews"][image["bufferView"]]
        offset = 20 + struct.unpack_from("<I", data, 12)[0]
        binary_size, chunk_type = struct.unpack_from("<II", data, offset)
        start, size = view.get("byteOffset", 0), view["byteLength"]
        if (binding.get("texCoord", 0) != 0 or image.get("mimeType") != "image/png" or view["buffer"] != 0
                or chunk_type != 0x004E4942 or offset + 8 + binary_size != len(data)
                or start < 0 or size < 1 or start + size > binary_size):
            raise ValueError("The base color needs an embedded PNG using UV set zero")
        content = data[offset + 8 + start:offset + 8 + start + size]
        with read_png(content) as bitmap:
            if bitmap.size != (pixels, pixels):
                raise ValueError("The baked PNG dimensions differ from the specification")
        return content
    except (KeyError, TypeError, IndexError, ValueError, struct.error) as exc:
        raise ArtelvynError("INVALID_GLB", "TripoSR did not embed the requested base-color texture") from exc


def read_reconstructed_mesh(directory: Path, spec: ImageMeshSpec) -> tuple[bytes, bytes, int, bytes | None]:
    glb = directory / "reconstructed.glb"
    preview = directory / "preview.png"
    if not glb.is_file() or glb.stat().st_size > 32 * 1024**2:
        raise ArtelvynError("INVALID_GLB", "The reconstruction must be a self-contained GLB within 32 MiB")
    document = validate_glb(glb)
    data = glb.read_bytes()
    try:
        mesh, = document["meshes"]
        primitive, = mesh["primitives"]
        attributes = primitive["attributes"]
        accessors = document["accessors"]
        vertex_count = accessors[attributes["POSITION"]]["count"]
        index_count = accessors[primitive["indices"]]["count"]
        color_attribute = "TEXCOORD_0" if spec.texture_px is not None else "COLOR_0"
        if (primitive.get("mode", 4) != 4 or index_count < 3 or index_count % 3
                or vertex_count < 3 or accessors[attributes["NORMAL"]]["count"] != vertex_count
                or accessors[attributes[color_attribute]]["count"] != vertex_count):
            raise ValueError("Expected indexed triangles with a normal and the requested color data")
    except (KeyError, TypeError, IndexError, ValueError) as exc:
        raise ArtelvynError("INVALID_GLB", "TripoSR did not produce the requested mesh geometry or material") from exc
    triangles = index_count // 3
    if spec.triangle_budget is not None and triangles > spec.triangle_budget:
        raise ArtelvynError("TRIANGLE_BUDGET", "The exported mesh exceeds the requested triangle budget")
    texture = embedded_base_color(data, document, primitive, spec.texture_px) if spec.texture_px is not None else None
    if not preview.is_file() or preview.stat().st_size > 2 * 1024**2:
        raise ArtelvynError("INVALID_IMAGE", "TripoSR did not produce the expected preview")
    with read_png(preview.read_bytes()) as image:
        if image.size != (768, 192):
            raise ArtelvynError("INVALID_IMAGE", "The TripoSR preview must contain four 192-pixel views")
        for x in range(0, image.width, 192):
            with image.crop((x, 0, x + 192, 192)) as view:
                if max(high - low for low, high in view.getextrema()[:3]) < 8:
                    raise ArtelvynError("INVALID_IMAGE", "TripoSR produced an empty preview view")
        return data, png_bytes(image), triangles, texture


def reconstruction_licenses(settings: TripoSRSettings, reference: RegisteredReference | None,
                            project: str) -> tuple[LicenseEvidence, ...]:
    model = LicenseEvidence(identifier="MIT", source=f"https://huggingface.co/stabilityai/TripoSR/tree/{MODEL_REVISION}",
                            terms="Official TripoSR source and model weights under MIT",
                            commercial_use_reviewed=settings.commercial_use_reviewed)
    if reference is None:
        return (model,)
    return (
        model,
        LicenseEvidence(identifier="Registered reference usage rights",
                        source=f"{project}/{reference.reference_id} {reference.sha256}", terms=reference.rights,
                        commercial_use_reviewed=reference.commercial_use_reviewed),
    )
