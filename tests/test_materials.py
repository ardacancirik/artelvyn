from dataclasses import replace
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image

from artelvyn.domain import MaterialSpec
from artelvyn.materials import generate_material, validate_material
from artelvyn.pixels import png_bytes


def test_pbr_textures_are_seamless_and_packed_in_linear_channels():
    file = Path(__file__).resolve().parents[1] / "examples" / "forest-stone-material.json"
    spec = MaterialSpec.model_validate_json(file.read_bytes())
    for pattern in ("stone", "wood", "earth", "metal"):
        variant = spec.model_copy(update={"geometry": spec.geometry.model_copy(update={"texture_px": 64, "pattern": pattern})})
        textures = generate_material(variant, spec.swatches, 32, lambda: None)
        assert validate_material(textures, lambda: None).passed
        with Image.open(BytesIO(png_bytes(textures.samples["height"]))) as elevation:
            assert elevation.mode == "I;16" and elevation.getextrema()[1] > 255
        assert np.asarray(textures.samples["orm"])[..., 2].min() == (255 if pattern == "metal" else 0)

    textures = generate_material(spec, spec.swatches, 32, lambda: None)
    roughness = textures.samples["roughness"].copy()
    roughness.putpixel((10, 10), 0)
    broken = replace(textures, samples={**textures.samples, "roughness": roughness})
    outcome = validate_material(broken, lambda: None)
    assert not outcome.passed and outcome.findings[0].code == "INVALID_ORM"
