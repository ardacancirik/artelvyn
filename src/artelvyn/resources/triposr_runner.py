"""Run the pinned TripoSR source in a dedicated Python environment."""
from __future__ import annotations

import argparse
import json
import runpy
import sys
from dataclasses import dataclass
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from types import ModuleType

import numpy as np
import torch
import trimesh
from omegaconf import OmegaConf
from PIL import Image
from skimage.measure import marching_cubes
from trimesh.exchange.gltf import export_glb


@dataclass(frozen=True)
class BakedAtlas:
    vertex_map: np.ndarray
    faces: np.ndarray
    uv: np.ndarray
    texture: Image.Image


def foreground(path: Path) -> Image.Image:
    with Image.open(path, formats=["PNG"]) as png, png.convert("RGBA") as image:
        alpha = image.getchannel("A")
        bounds = alpha.point(lambda value: 255 if value >= 128 else 0).getbbox()
        if bounds is None or alpha.getextrema()[0] != 0:
            raise ValueError("Use a cutout with transparent background pixels and a visible subject")
        with image.crop(bounds) as subject:
            subject.thumbnail((435, 435), Image.Resampling.LANCZOS, reducing_gap=2)
            subject = subject.resize(
                tuple(max(1, round(side * 435 / max(subject.size))) for side in subject.size),
                Image.Resampling.LANCZOS,
            )
            with Image.new("RGB", (512, 512), (128, 128, 128)) as canvas:
                canvas.paste(subject, ((512 - subject.width) // 2, (512 - subject.height) // 2), subject)
                return canvas.copy()


def extract_isosurface(field: torch.Tensor, level: float) -> tuple[torch.Tensor, torch.Tensor]:
    points, faces, _, _ = marching_cubes(
        field.to(device="cpu", dtype=torch.float32).numpy(),
        level=level, gradient_direction="ascent", allow_degenerate=False,
    )
    # TripoSR's torchmcubes adapter expects last-axis coordinates first.
    return torch.from_numpy(points[:, ::-1].copy()), torch.from_numpy(faces.astype(np.int64, copy=True))


def load_model(source: str, model_root: Path):
    adapter = ModuleType("torchmcubes")
    adapter.marching_cubes = extract_isosurface
    sys.modules["torchmcubes"] = adapter
    # Upstream imports background removal for its optional opaque-image path.
    sys.modules["rembg"] = ModuleType("rembg")
    sys.path.insert(0, source)
    from tsr.models.tokenizers import image as tokenizer
    from tsr.system import TSR

    def dino_config(*, repo_id: str, filename: str) -> str:
        if (repo_id, filename) != ("facebook/dino-vitb16", "config.json"):
            raise ValueError("TripoSR requested an unexpected model component")
        return str(model_root / "dino-config.json")

    tokenizer.hf_hub_download = dino_config
    config = OmegaConf.load(model_root / "config.yaml")
    OmegaConf.resolve(config)
    model = TSR(config)
    state = torch.load(model_root / "model.ckpt", map_location="cpu", weights_only=True)
    model.load_state_dict(state, strict=True)
    return model.eval()


def clean_mesh(mesh: trimesh.Trimesh) -> None:
    mesh.update_faces(mesh.nondegenerate_faces())
    mesh.remove_unreferenced_vertices()
    if mesh.is_empty or not np.isfinite(mesh.vertices).all() or max(mesh.extents) <= 0:
        raise ValueError("TripoSR did not reconstruct a usable surface")


def soften_reconstruction(mesh: trimesh.Trimesh) -> int:
    relax_surface = runpy.run_path(str(Path(__file__).with_name("mesh_cleanup.py")))["relax_surface"]
    edges = mesh.edges_unique
    face_counts = np.bincount(mesh.edges_unique_inverse, minlength=len(edges))
    sharp_edges = mesh.face_adjacency_edges[mesh.face_adjacency_angles >= np.deg2rad(45)]
    protected = np.zeros(len(mesh.vertices), dtype=bool)
    protected[edges[face_counts != 2].ravel()] = True
    protected[sharp_edges.ravel()] = True
    relaxed = relax_surface(mesh.vertices, mesh.faces, edges, protected)
    moved = np.count_nonzero(np.linalg.norm(relaxed - mesh.vertices, axis=1) > 1e-8)
    mesh.vertices = relaxed
    return int(moved)


def rasterize_uv(uv: np.ndarray, positions: np.ndarray, faces: np.ndarray, pixels: int) -> tuple[np.ndarray, np.ndarray]:
    """Map each covered texel center to a position on its mesh triangle."""
    projected = np.column_stack((uv[:, 0], 1 - uv[:, 1])) * pixels
    surface = np.zeros((pixels, pixels, 3), dtype=np.float32)
    occupied = np.zeros((pixels, pixels), dtype=bool)
    for corners, vertices in zip(projected[faces], positions[faces], strict=True):
        left, top = np.maximum(0, np.ceil(corners.min(axis=0) - 0.5)).astype(int)
        right, bottom = np.minimum(pixels, np.floor(corners.max(axis=0) - 0.5) + 1).astype(int)
        if left >= right or top >= bottom:
            continue
        first, second = corners[1:] - corners[0]
        determinant = first[0] * second[1] - first[1] * second[0]
        if abs(determinant) < 1e-8:
            continue
        x = np.arange(left, right)[None, :] + 0.5 - corners[0, 0]
        y = np.arange(top, bottom)[:, None] + 0.5 - corners[0, 1]
        u = (x * second[1] - y * second[0]) / determinant
        v = (first[0] * y - first[1] * x) / determinant
        inside = (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1 + 1e-6)
        surface[top:bottom, left:right][inside] = (
            vertices[0] + u[inside, None] * (vertices[1] - vertices[0]) + v[inside, None] * (vertices[2] - vertices[0])
        )
        occupied[top:bottom, left:right] |= inside
    return surface, occupied


def query_colors(model, scene_code: torch.Tensor, points: np.ndarray) -> np.ndarray:
    samples = torch.as_tensor(points, device=scene_code.device, dtype=torch.float32)
    return model.renderer.query_triplane(model.decoder, samples, scene_code)["color"].clamp(0, 1).cpu().numpy()


def bake_surface(mesh: trimesh.Trimesh, model, scene_code: torch.Tensor, pixels: int, xatlas) -> BakedAtlas:
    from scipy.ndimage import distance_transform_edt

    atlas = xatlas.Atlas()
    atlas.add_mesh(mesh.vertices, mesh.faces)
    options = xatlas.PackOptions()
    options.resolution = pixels
    options.padding = 8
    options.bilinear = True
    atlas.generate(pack_options=options)
    if atlas.atlas_count != 1:
        raise ValueError("UV charts did not fit in one texture atlas")
    vertex_map, faces, uv = atlas[0]
    if len(faces) != len(mesh.faces) or not np.isfinite(uv).all() or uv.min() < 0 or uv.max() > 1:
        raise ValueError("UV layout did not preserve the triangles inside a single texture")
    surface, occupied = rasterize_uv(uv, mesh.vertices[vertex_map], faces, pixels)
    if not occupied.any():
        raise ValueError("No texture pixels cover the reconstructed mesh")
    colors = np.zeros((pixels, pixels, 3), dtype=np.uint8)
    colors[occupied] = np.rint(query_colors(model, scene_code, surface[occupied]) * 255).astype(np.uint8)
    # Extend chart edge colors into the padding to keep filtering from sampling black.
    nearest = distance_transform_edt(~occupied, return_distances=False, return_indices=True)
    texture = Image.fromarray(colors[tuple(nearest)])
    return BakedAtlas(vertex_map=vertex_map, faces=faces, uv=uv, texture=texture)


def exportable_normals(mesh: trimesh.Trimesh) -> np.ndarray:
    normals = mesh.vertex_normals.copy()
    missing = ~np.isfinite(normals).all(axis=1) | (np.linalg.norm(normals, axis=1) < 1e-6)
    for vertex in np.flatnonzero(missing):
        incident = mesh.vertex_faces[vertex]
        incident = incident[incident >= 0]
        corners = mesh.vertices[mesh.faces[incident]]
        face_vectors = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        face_lengths = np.linalg.norm(face_vectors, axis=1)
        largest = int(np.argmax(face_lengths))
        if face_lengths[largest] <= 0:
            raise ValueError("A reconstructed vertex has no valid surface normal")
        normals[vertex] = face_vectors[largest] / face_lengths[largest]
    return normals


def pack_glb(mesh: trimesh.Trimesh, size: float, baked: BakedAtlas | None = None) -> bytes:
    from tsr.utils import to_gradio_3d_orientation

    to_gradio_3d_orientation(mesh)
    if baked is None:
        clean_mesh(mesh)

    # glTF is Y-up. Center the footprint and place its bottom at ground level.
    midpoint = mesh.bounds.mean(axis=0)
    midpoint[1] = mesh.bounds[0, 1]
    mesh.apply_translation(-midpoint)
    mesh.apply_scale(size / max(mesh.extents))
    normals = exportable_normals(mesh)

    if baked is None:
        mesh.vertex_normals = normals
        colors = mesh.visual.vertex_colors.copy()
        rgb = colors[:, :3].astype(np.float32) / 255
        linear = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
        colors[:, :3] = np.rint(linear * 255).astype(np.uint8)
        mesh.visual.vertex_colors = colors
    else:
        material = trimesh.visual.material.PBRMaterial(
            name="Reconstructed base color", baseColorTexture=baked.texture, metallicFactor=0, roughnessFactor=0.85,
        )
        mesh = trimesh.Trimesh(
            vertices=mesh.vertices[baked.vertex_map], faces=baked.faces,
            vertex_normals=normals[baked.vertex_map], process=False,
            visual=trimesh.visual.TextureVisuals(uv=baked.uv, material=material),
        )

    def set_gltf_metadata(tree: dict) -> None:
        primitive = tree["meshes"][0]["primitives"][0]
        if baked is None:
            tree["materials"] = [{
                "name": "Reconstructed vertex colors",
                "pbrMetallicRoughness": {"metallicFactor": 0, "roughnessFactor": 0.85},
            }]
            primitive["material"] = 0
        for accessor in primitive["attributes"].values():
            tree["bufferViews"][tree["accessors"][accessor]["bufferView"]]["target"] = 34962
        tree["bufferViews"][tree["accessors"][primitive["indices"]]["bufferView"]]["target"] = 34963

    return export_glb(trimesh.Scene(mesh), include_normals=True, tree_postprocessor=set_gltf_metadata)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True)
    parser.add_argument("--model-root", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--resolution", type=int, choices=(64, 96, 128, 160), required=True)
    parser.add_argument("--size", type=float, required=True)
    parser.add_argument("--texture-px", type=int, choices=(256, 512, 1024))
    parser.add_argument("--triangle-budget", type=int)
    parser.add_argument("--surface-cleanup", action="store_true")
    args = parser.parse_args()
    if not torch.cuda.is_available():
        raise SystemExit("A CUDA-capable PyTorch installation is required for TripoSR")

    try:
        xatlas = import_module("xatlas") if args.texture_px else None
        simplifier = import_module("fast_simplification") if args.triangle_budget else None
    except ImportError as exc:
        print(f"Missing optional mesh dependency: {exc}", file=sys.stderr)
        raise SystemExit(78) from exc

    baked = None
    moved_vertices = None
    postprocess = bool(xatlas or simplifier or args.surface_cleanup)
    with foreground(args.reference) as image:
        model = load_model(args.source, args.model_root).to("cuda")
        model.renderer.set_chunk_size(8192)
        with torch.inference_mode():
            codes = model(image, device="cuda")
            mesh, = model.extract_mesh(
                codes, has_vertex_color=not postprocess, resolution=args.resolution,
            )
            source_triangles = len(mesh.faces)
            if postprocess:
                clean_mesh(mesh)
                if simplifier and len(mesh.faces) > args.triangle_budget:
                    points, faces = simplifier.simplify(mesh.vertices, mesh.faces, target_count=args.triangle_budget)
                    mesh = trimesh.Trimesh(vertices=points, faces=faces, process=False)
                    clean_mesh(mesh)
                    if len(mesh.faces) > args.triangle_budget:
                        raise SystemExit(79)
                if args.surface_cleanup:
                    moved_vertices = soften_reconstruction(mesh)
                if xatlas:
                    baked = bake_surface(mesh, model, codes[0], args.texture_px, xatlas)
                else:
                    mesh.visual.vertex_colors = query_colors(model, codes[0], mesh.vertices)
            # Four views avoid upstream torch.cross selecting the view axis of a 3x3 tensor.
            preview, = model.render(codes, n_views=4, elevation_deg=15, width=192, height=192)
        Path("reconstructed.glb").write_bytes(pack_glb(mesh, args.size, baked))
        if baked is not None:
            baked.texture.close()
        with Image.new("RGB", (768, 192)) as strip:
            for index, view in enumerate(preview):
                strip.paste(view, (index * 192, 0))
            strip.save("preview.png")
    Path("triposr-result.json").write_text(json.dumps({
        "pytorch": str(torch.__version__), "cuda": torch.version.cuda,
        "gpu": torch.cuda.get_device_name(), "peak_allocated_bytes": torch.cuda.max_memory_allocated(),
        "source_triangles": source_triangles,
        **({"cleanup_vertices_moved": moved_vertices} if moved_vertices is not None else {}),
        **({"xatlas": version("xatlas")} if xatlas else {}),
        **({"fast_simplification": version("fast-simplification")} if simplifier else {}),
    }), encoding="utf-8")


if __name__ == "__main__":
    main()
