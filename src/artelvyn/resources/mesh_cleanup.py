"""Bounded surface relaxation for reconstructed meshes."""
from __future__ import annotations

import numpy as np


def relax_surface(vertices: np.ndarray, faces: np.ndarray, edges: np.ndarray,
                  protected: np.ndarray) -> np.ndarray:
    """Smooth the free vertices while preserving winding and the face list."""
    if protected.all():
        return vertices.copy()

    senders = np.concatenate((edges[:, 0], edges[:, 1]))
    receivers = np.concatenate((edges[:, 1], edges[:, 0]))
    degrees = np.maximum(1, np.bincount(receivers, minlength=len(vertices)))[:, None]
    displacement_limit = np.median(np.linalg.norm(vertices[edges[:, 1]] - vertices[edges[:, 0]], axis=1)) * 0.65
    relaxed = vertices.copy()
    # Alternating steps reduce shrinkage relative to repeated positive Laplacian steps.
    for weight in (0.50, -0.53) * 4:
        neighbor_sum = np.zeros_like(relaxed)
        np.add.at(neighbor_sum, receivers, relaxed[senders])
        offset = neighbor_sum / degrees - relaxed
        offset[protected] = 0
        relaxed += offset * weight

    move = relaxed - vertices
    distance = np.linalg.norm(move, axis=1)
    move *= np.minimum(1, displacement_limit / np.maximum(distance, np.finfo(float).eps))[:, None]
    original = vertices[faces]
    original_normals = np.cross(original[:, 1] - original[:, 0], original[:, 2] - original[:, 0])
    minimum_alignment = np.einsum("ij,ij->i", original_normals, original_normals) * 0.2
    for strength in (1, 0.5, 0.25, 0.125):
        candidate = vertices + move * strength
        triangles = candidate[faces]
        normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        if np.all(np.einsum("ij,ij->i", original_normals, normals) >= minimum_alignment):
            return candidate
    return vertices.copy()
