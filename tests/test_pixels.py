import numpy as np
from PIL import Image, ImageDraw

from artelvyn.pixels import foreground, restore_sprite, validate_sprite


def test_chroma_key_preserves_disconnected_color_inside_subject():
    key = (0, 255, 128, 255)
    image = Image.new("RGBA", (36, 36), key)
    pixels = ImageDraw.Draw(image)
    pixels.rectangle((5, 5, 31, 31), fill="#A33F32")
    pixels.rectangle((12, 12, 20, 20), fill=key)
    result = foreground(image, "#00FF80")
    assert result[0, 0, 3] == 0
    assert result[15, 15, 3] == 255


def test_fractional_restore_returns_clean_anchored_palette_sprite():
    native = Image.new("RGBA", (32, 32))
    draw = ImageDraw.Draw(native)
    for i in range(8, 24):
        draw.rectangle((i, 5, i, 26), fill="#648844" if i % 2 else "#A33F32")
    enlarged = native.resize((205, 221), Image.Resampling.NEAREST)
    palette = ("#648844", "#A33F32")
    sprite = restore_sprite(enlarged, (32, 32), palette, "#00FF80", (16, 31), (16, 29))
    assert sprite.pivot == (16, 29)
    assert validate_sprite(sprite.image, (32, 32), palette, anchor=sprite.anchor).passed
    assert set(np.unique(np.asarray(sprite.image)[:, :, 3])) == {0, 255}


def test_single_view_rejects_an_accidental_turnaround_sheet():
    image = Image.new("RGBA", (64, 64))
    draw = ImageDraw.Draw(image)
    for column in (4, 24, 44):
        draw.rectangle((column, 14, column + 13, 48), fill="#648844")
    qa = validate_sprite(image, image.size, ("#648844", "#FFFFFF"), single_subject=True)
    assert not qa.passed
    assert qa.findings[0].code == "MULTIPLE_FIGURES"


def test_single_view_flags_figures_joined_at_their_feet():
    image = Image.new("RGBA", (64, 64))
    draw = ImageDraw.Draw(image)
    for column in (4, 24, 44):
        draw.rectangle((column, 14, column + 13, 48), fill="#648844")
    draw.rectangle((4, 48, 57, 50), fill="#648844")
    qa = validate_sprite(image, image.size, ("#648844", "#FFFFFF"), single_subject=True)
    assert qa.passed
    assert {item.code for item in qa.findings} == {"JOINED_SUBJECT_REVIEW"}


def test_single_view_reports_very_small_subjects_for_review():
    image = Image.new("RGBA", (64, 64))
    ImageDraw.Draw(image).rectangle((22, 45, 40, 61), fill="#648844")
    qa = validate_sprite(image, image.size, ("#648844", "#FFFFFF"), single_subject=True)
    assert qa.passed
    assert {item.code for item in qa.findings} == {"SMALL_SUBJECT_REVIEW"}


def test_crop_preserves_the_selected_view_proportions():
    image = Image.new("RGBA", (120, 85))
    draw = ImageDraw.Draw(image)
    draw.rectangle((12, 12, 21, 51), fill="#648844")
    draw.rectangle((70, 17, 106, 66), fill="#A33F32")
    result = restore_sprite(image, (64, 64), ("#648844", "#A33F32"), "#00FF80", None, None,
                            source_crop=(4, 4, 28, 64))
    x0, y0, x1, y1 = result.image.getbbox()
    assert x1 - x0 == 10 and y1 - y0 == 40
    assert validate_sprite(result.image, (64, 64), ("#648844", "#A33F32"), single_subject=True).passed


def test_nearly_opaque_candidate_warns_about_an_uncleared_backdrop():
    image = Image.new("RGBA", (32, 32), "#648844")
    ImageDraw.Draw(image).rectangle((0, 0, 3, 3), fill=(0, 0, 0, 0))
    qa = validate_sprite(image, (32, 32), ("#648844", "#FFFFFF"), single_subject=True)
    assert qa.passed
    assert any(item.code == "BACKGROUND_REVIEW" for item in qa.findings)
