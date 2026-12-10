from io import BytesIO
from xml.etree.ElementTree import fromstring
from zipfile import ZIP_STORED, ZipFile

import pytest
from PIL import Image, ImageDraw

from artelvyn.errors import ArtelvynError
from artelvyn.openraster import read_openraster, write_openraster


def test_openraster_round_trip_preserves_visible_sprite_and_hidden_layer():
    edit = Image.new("RGBA", (64, 64))
    ImageDraw.Draw(edit).rectangle((8, 12, 54, 62), fill="darkgreen")
    source = Image.new("RGBA", (160, 96), "gray")
    data = write_openraster("A & B", edit, source)
    assert data == write_openraster("A & B", edit, source)
    with ZipFile(BytesIO(data)) as archive:
        assert archive.infolist()[0].filename == "mimetype"
        assert archive.infolist()[0].compress_type == ZIP_STORED
        assert archive.read("mimetype") == b"image/openraster"
        stack = fromstring(archive.read("stack.xml"))
        assert stack.attrib["name"] == "A & B"
        visible, raw = stack.find("stack").findall("layer")
        assert visible.attrib["visibility"] == "visible" and raw.attrib["visibility"] == "hidden"
        assert raw.attrib["y"] != "0"
    assert read_openraster(data).tobytes() == edit.tobytes()


def test_openraster_requires_a_merged_png():
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr("mimetype", "image/openraster")
        archive.writestr("stack.xml", "<image><stack/></image>")
    with pytest.raises(ArtelvynError, match="valid merged PNG"):
        read_openraster(stream.getvalue())
