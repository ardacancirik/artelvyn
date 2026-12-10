import json
import struct
from uuid import uuid4

import numpy as np
import pytest
from PIL import Image, ImageDraw

from artelvyn.domain import ImageMeshSpec, JobSubmission, OutputSpec, ProjectConfig, StyleProfile
from artelvyn.errors import ArtelvynError
from artelvyn.pixels import png_bytes
from artelvyn.resources.mesh_cleanup import relax_surface
from artelvyn.storage import encode
from artelvyn.studio import Studio
from artelvyn.triposr import read_reconstructed_mesh
from artelvyn.worker import Worker


def test_image_mesh_pins_registered_cutout_and_requires_the_configured_runtime(tmp_path, monkeypatch):
    studio = Studio(tmp_path / "studio")
    root = tmp_path / "game"
    root.mkdir()
    studio.register_project(root, ProjectConfig(project_id="game", destinations={"generated": "generated"}))
    studio.add_style(StyleProfile(project_id="game", style_id="props", version="1.0.0",
                                  defaults={"palette": ["#805A25", "#FFF1D4"]}))
    spec = ImageMeshSpec(project_id="game", asset_id="lantern", name="Lantern", description="Amber lantern",
                         style_id="props", kind="image-to-3d", reference_id="copper-lantern")
    with pytest.raises(ArtelvynError, match="Register"):
        studio.resolve(spec)

    with Image.new("RGBA", (64, 64), "#805A25") as opaque:
        studio.register_reference_bytes("game", "opaque", png_bytes(opaque), "Original")
    with pytest.raises(ArtelvynError, match="transparent background"):
        studio.resolve(spec.model_copy(update={"reference_id": "opaque"}))

    with Image.new("RGBA", (64, 64)) as cutout:
        ImageDraw.Draw(cutout).rectangle((12, 8, 52, 48), fill="#805A25")
        content = png_bytes(cutout)
    reference = studio.register_reference_bytes("game", spec.reference_id, content, "Original",
                                                 commercial_use_reviewed=True)
    with pytest.raises(ArtelvynError, match="immutable"):
        studio.register_reference_bytes("game", spec.reference_id, content, "Original")
    assert studio.resolve(spec).reference == reference
    editable = spec.model_copy(update={"output": OutputSpec(editable="blender")})
    monkeypatch.setattr("artelvyn.studio.find_blender", lambda _: None)
    with pytest.raises(ArtelvynError, match="Install Blender"):
        studio.resolve(editable)
    monkeypatch.setattr("artelvyn.studio.find_blender", lambda _: tmp_path / "blender")
    assert studio.resolve(editable).provider_settings_sha256 != studio.resolve(spec).provider_settings_sha256
    with pytest.raises(ArtelvynError, match="still sprite"):
        studio.resolve(spec.model_copy(update={"output": OutputSpec(editable="openraster")}))
    submission = JobSubmission(spec=spec, request_id=uuid4())
    job = studio.submit(submission)
    assert studio.submit(submission) == job
    assert Worker(studio).serve(once=True) == 1
    status = studio.status(job.job_id)
    assert status.state == "failed" and status.error["code"] == "MODEL_NOT_READY"

    pinned = studio.submit(JobSubmission(spec=spec, request_id=uuid4()))
    (studio.home / "settings.json").write_bytes(encode({
        "triposr": {"python": str(tmp_path / "python"), "source_archive": str(tmp_path / "source.zip"),
                    "model_root": str(tmp_path), "commercial_use_reviewed": True},
    }))
    restarted = Studio(studio.home)
    assert Worker(restarted).serve(once=True) == 1
    assert restarted.status(pinned.job_id).error["code"] == "CONFLICT"


def test_baked_texture_export_extracts_the_embedded_png_and_checks_dimensions(tmp_path):
    spec = ImageMeshSpec(project_id="game", asset_id="lantern", name="Lantern", description="Amber lantern",
                         style_id="props", kind="image-to-3d", reference_id="cutout")
    assert "texture_px" not in spec.model_dump(mode="json")
    assert "triangle_budget" not in spec.model_dump(mode="json", exclude_none=True)
    assert "surface_cleanup" not in spec.model_dump(mode="json")
    textured = spec.model_copy(update={"texture_px": 256, "triangle_budget": 500})
    assert textured.model_dump()["triangle_budget"] == 500

    with Image.new("RGB", (256, 256), "#A0875A") as image:
        texture = png_bytes(image)
    values = (
        struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0),
        struct.pack("<9f", *(0, 0, 1) * 3),
        struct.pack("<6f", 0, 1, 1, 1, 0, 0),
        struct.pack("<3H", 0, 1, 2) + b"\0\0",
        texture,
    )
    views = [{"buffer": 0, "byteOffset": sum(map(len, values[:index])), "byteLength": len(value)}
             for index, value in enumerate(values)]
    binary = b"".join(values)
    document = {
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
                                   "material": 0, "indices": 3}]}],
        "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
        "textures": [{"source": 0}], "images": [{"mimeType": "image/png", "bufferView": 4}],
        "buffers": [{"byteLength": len(binary)}], "bufferViews": views,
        "accessors": [{"bufferView": index, "count": 3, "type": layout, "componentType": component}
                      for index, (layout, component) in enumerate(
                          (("VEC3", 5126), ("VEC3", 5126), ("VEC2", 5126), ("SCALAR", 5123))
                      )],
    }
    document["accessors"][0].update(min=[0, 0, 0], max=[1, 1, 0])
    metadata = json.dumps(document).encode()
    metadata += b" " * (-len(metadata) % 4)
    binary += b"\0" * (-len(binary) % 4)
    glb = (
        struct.pack("<4sIIII", b"glTF", 2, len(metadata) + len(binary) + 28, len(metadata), 0x4E4F534A)
        + metadata + struct.pack("<II", len(binary), 0x004E4942) + binary
    )
    (tmp_path / "reconstructed.glb").write_bytes(glb)
    with Image.new("RGB", (768, 192), "white") as preview:
        draw = ImageDraw.Draw(preview)
        for view in range(4):
            draw.rectangle((view * 192 + 40, 40, view * 192 + 150, 150), fill="#A0875A")
        preview.save(tmp_path / "preview.png")

    mesh, _, triangles, extracted = read_reconstructed_mesh(tmp_path, textured)
    assert mesh == glb and triangles == 1 and extracted == texture
    with pytest.raises(ArtelvynError, match="requested base-color"):
        read_reconstructed_mesh(tmp_path, textured.model_copy(update={"texture_px": 512}))
    with pytest.raises(ArtelvynError, match="requested mesh geometry"):
        read_reconstructed_mesh(tmp_path, spec)


def test_cleanup_relaxes_a_bump_with_fixed_edges_and_without_inverting_faces():
    points = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0.5, 0.5, 0.25]])
    faces = np.array([[0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4]])
    edges = np.unique(np.sort(np.concatenate((faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]])), axis=1), axis=0)
    fixed = np.array([True, True, True, True, False])
    cleaned = relax_surface(points, faces, edges, fixed)
    np.testing.assert_array_equal(cleaned[fixed], points[fixed])
    assert 0 <= cleaned[4, 2] < points[4, 2]
    assert np.all(np.cross(cleaned[faces[:, 1]] - cleaned[faces[:, 0]], cleaned[faces[:, 2]] - cleaned[faces[:, 0]])[:, 2] > 0)
