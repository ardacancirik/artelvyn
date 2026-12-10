import numpy as np

from .domain import ComparedSprite, SpriteComparison
from .errors import ArtelvynError
from .pixels import read_png


def compare_pixels(reference: ComparedSprite, reference_png: bytes, candidate: ComparedSprite, candidate_png: bytes
                   ) -> SpriteComparison:
    a, b = reference.sprite, candidate.sprite
    with read_png(reference_png) as left, read_png(candidate_png) as right:
        if left.size != (a.width, a.height) or right.size != (b.width, b.height):
            raise ArtelvynError("INVALID_FRAME", "A sprite's canvas disagrees with its recorded dimensions")
        same_size = left.size == right.size
        exact = same_size and left.tobytes() == right.tobytes()
        silhouette_iou = shared = color_match = None
        if same_size:
            reference_pixels, candidate_pixels = np.asarray(left), np.asarray(right)
            reference_mask, candidate_mask = reference_pixels[:, :, 3] > 0, candidate_pixels[:, :, 3] > 0
            overlap = reference_mask & candidate_mask
            shared = int(np.count_nonzero(overlap))
            union = int(np.count_nonzero(reference_mask | candidate_mask))
            silhouette_iou = shared / union if union else None
            if shared:
                identical_colors = np.all(reference_pixels[overlap, :3] == candidate_pixels[overlap, :3], axis=1)
                color_match = int(np.count_nonzero(identical_colors)) / shared
    return SpriteComparison(reference=reference, candidate=candidate, canvas_matches=same_size, facing_matches=a.direction == b.direction,
                            pixels_per_unit_match=a.pixels_per_unit == b.pixels_per_unit,
                            pivot_delta_px=(b.pivot_x - a.pivot_x, b.pivot_y - a.pivot_y), exact_rgba=exact,
                            silhouette_iou=silhouette_iou, shared_opaque_pixels=shared, color_match_on_shared_pixels=color_match)
