from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from io import BytesIO
from xml.etree.ElementTree import Element, SubElement, tostring
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile, ZipInfo

from PIL import Image, ImageOps

from .errors import ArtelvynError
from .pixels import png_bytes, read_png


MIMETYPE = b"image/openraster"
MAX_BYTES = 32 * 1024 * 1024


@dataclass(frozen=True)
class RasterLayer:
    path: str
    name: str
    pixels: Image.Image
    position: tuple[int, int] = (0, 0)
    visible: bool = True


def write_openraster(name: str, sprite: Image.Image, source: Image.Image) -> bytes:
    width, height = sprite.size
    reference = ImageOps.contain(source, sprite.size, Image.Resampling.NEAREST)
    x, y = (width - reference.width) // 2, (height - reference.height) // 2
    layers = (RasterLayer("data/sprite.png", "Sprite", sprite),
              RasterLayer("data/reference.png", "Unprocessed reference", reference, (x, y), visible=False))
    return write_layers(name, sprite, layers)


def write_layers(name: str, sprite: Image.Image, layers: Sequence[RasterLayer]) -> bytes:
    width, height = sprite.size
    image = Element("image", {"version": "0.0.6", "name": name, "w": str(width), "h": str(height)})
    stack = SubElement(image, "stack")
    for layer in layers:
        x, y = layer.position
        SubElement(stack, "layer", {"src": layer.path, "name": layer.name, "x": str(x), "y": str(y), "opacity": "1.0",
                                    "visibility": "visible" if layer.visible else "hidden", "composite-op": "svg:src-over"})
    thumbnail = ImageOps.contain(sprite, (256, 256), Image.Resampling.NEAREST)
    png = png_bytes(sprite)
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        # ZipInfo uses a fixed timestamp so identical layers produce identical archive bytes.
        archive.writestr(ZipInfo("mimetype"), MIMETYPE, compress_type=ZIP_STORED)
        archive.writestr(ZipInfo("stack.xml"), tostring(image, encoding="utf-8", xml_declaration=True), compress_type=ZIP_DEFLATED)
        for layer in layers:
            archive.writestr(ZipInfo(layer.path), png_bytes(layer.pixels))
        archive.writestr(ZipInfo("mergedimage.png"), png)
        archive.writestr(ZipInfo("Thumbnails/thumbnail.png"), png_bytes(thumbnail))
    return output.getvalue()


def read_openraster(content: bytes) -> Image.Image:
    if len(content) > MAX_BYTES:
        raise ArtelvynError("INVALID_IMAGE", "The OpenRaster reference exceeds 32 MiB")
    try:
        with ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            kinds = [entry for entry in entries if entry.filename == "mimetype"]
            merged = [entry for entry in entries if entry.filename == "mergedimage.png"]
            if (len(kinds) != 1 or len(merged) != 1 or kinds[0] != entries[0] or
                    kinds[0].file_size != len(MIMETYPE) or kinds[0].compress_type != ZIP_STORED or
                    archive.read(kinds[0]) != MIMETYPE or merged[0].file_size > MAX_BYTES):
                raise ArtelvynError("INVALID_IMAGE", "The OpenRaster reference needs one valid merged PNG")
            with archive.open(merged[0]) as stream:
                return read_png(stream.read(MAX_BYTES + 1))
    except (BadZipFile, OSError, RuntimeError, NotImplementedError) as exc:
        raise ArtelvynError("INVALID_IMAGE", "Could not open the OpenRaster reference") from exc
