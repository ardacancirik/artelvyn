"""Author the hooded mage example as hand-placed pixel layers and write its painted-sprite specs.

Shapes are placed at the sprite's native 72 x 72 resolution, lit from the upper left with three to four hue-shifted
tones per material, checker dithering where tones meet, and a selective dark outline. Each layer is stored as legend
keys, one character per pixel. The specs are what an agent submits over MCP.

Run: python scripts/paint_hooded_mage.py [--preview out.png]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
SIZE = 72
LEGEND = {
    "o": "#120B1A",  # outline and the deepest shadow
    "d": "#170C24",  # robe core shadow
    "r": "#221333",  # robe shadow
    "R": "#2F1A48",  # robe
    "Q": "#40245F",  # robe lit
    "t": "#7A2DB5",  # trim
    "T": "#A24DE0",  # trim lit
    "U": "#C77DFF",  # embroidery and wisps
    "C": "#E09CFF",  # crystal
    "X": "#F2E1FF",  # crystal core
    "e": "#FFD34D",  # eyes
    "f": "#57372A",  # skin shadow
    "F": "#7A4E3C",  # skin
    "k": "#9A6A50",  # skin lit
    "w": "#33241C",  # wood shadow
    "W": "#5E4433",  # wood
    "V": "#7A5A40",  # wood lit
    "g": "#0F2A22",  # orb smoke
    "G": "#1C3D30",  # orb body
    "n": "#2A9E6A",  # orb glow
    "N": "#46E89A",  # orb sparks
    "H": "#B8FFD9",  # orb hot sparks
    "s": "#1A1622",  # ground shadow
    "S": "#26212F",  # ground shadow edge
}
KEYS = list(LEGEND)


class Layer:
    def __init__(self):
        self.image = Image.new("L", (SIZE, SIZE), 0)
        self.draw = ImageDraw.Draw(self.image)

    def _fill(self, key):
        return KEYS.index(key) + 1

    def poly(self, points, key):
        self.draw.polygon(points, fill=self._fill(key))

    def rect(self, x0, y0, x1, y1, key):
        self.draw.rectangle((x0, y0, x1, y1), fill=self._fill(key))

    def oval(self, x0, y0, x1, y1, key):
        self.draw.ellipse((x0, y0, x1, y1), fill=self._fill(key))

    def line(self, x0, y0, x1, y1, key):
        self.draw.line((x0, y0, x1, y1), fill=self._fill(key))

    def dot(self, x, y, key):
        self.draw.point((x, y), fill=self._fill(key))

    def dots(self, points, key):
        for x, y in points:
            self.dot(x, y, key)

    def recolor(self, x0, y0, x1, y1, source, key, checker=False):
        """Repaint pixels of one key inside a box, every pixel or every other one in a checkerboard."""
        pixels = self.image.load()
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                if pixels[x, y] == self._fill(source) and (not checker or (x + y) % 2 == 0):
                    pixels[x, y] = self._fill(key)

    def rows(self):
        """Crop to the painted area and spell each pixel as its legend key."""
        left, top, right, bottom = self.image.getbbox()
        pixels = self.image.load()
        rows = ["".join(KEYS[pixels[x, y] - 1] if pixels[x, y] else "." for x in range(left, right))
                for y in range(top, bottom)]
        return {"x": left, "y": top, "rows": rows}


def ground():
    layer = Layer()
    layer.oval(12, 64, 60, 70, "S")
    layer.oval(17, 65, 55, 69, "s")
    layer.dots([(12, 67), (60, 67), (14, 69), (57, 69), (10, 66), (62, 66)], "S")
    return layer


def body():
    layer = Layer()
    # Robe: a bell from the shoulders to the hem, lit on the left, deep on the right, dithered where tones meet.
    layer.poly([(28, 38), (44, 38), (51, 64), (21, 64)], "R")
    layer.poly([(28, 38), (31, 38), (27, 64), (21, 64)], "Q")
    layer.poly([(41, 38), (44, 38), (51, 64), (44, 64)], "r")
    layer.poly([(45, 48), (47, 48), (51, 64), (48, 64)], "d")
    layer.recolor(29, 50, 31, 63, "R", "Q", checker=True)
    layer.recolor(41, 50, 43, 63, "R", "r", checker=True)
    for x0, x1 in ((28, 25), (44, 47)):
        layer.line(x0, 48, x1, 62, "r")
    # Mottled cloth: sparse darker and lighter flecks break up the flat robe.
    pixels = layer.image.load()
    for y in range(39, 63):
        for x in range(20, 53):
            if pixels[x, y] == layer._fill("R") and (x * 7 + y * 13) % 11 == 0:
                pixels[x, y] = layer._fill("r")
            elif pixels[x, y] == layer._fill("R") and (x * 5 + y * 3) % 17 == 0:
                pixels[x, y] = layer._fill("Q")
            elif pixels[x, y] == layer._fill("r") and (x * 3 + y * 7) % 9 == 0:
                pixels[x, y] = layer._fill("d")
    # Embroidered front panel with runes.
    layer.poly([(32, 39), (40, 39), (43, 64), (29, 64)], "t")
    layer.poly([(33, 40), (39, 40), (41, 62), (31, 62)], "Q")
    layer.line(33, 40, 31, 62, "T")
    layer.line(39, 40, 41, 62, "t")
    for y in (43, 50, 57):
        layer.dots([(35, y), (37, y), (36, y + 1), (34, y + 2), (36, y + 2), (38, y + 2), (36, y + 3)], "U")
        layer.dots([(35, y + 4), (37, y + 4)], "T")
    # Hem with a lit trim band.
    layer.rect(21, 63, 51, 64, "t")
    layer.line(21, 63, 34, 63, "T")
    # Boots peeking out under the hem.
    layer.rect(27, 65, 32, 66, "d")
    layer.rect(40, 65, 45, 66, "d")
    layer.line(27, 65, 30, 65, "r")
    layer.line(40, 65, 43, 65, "r")
    # Capelet over the shoulders, with an embroidered lower edge.
    layer.poly([(28, 31), (44, 31), (50, 41), (22, 41)], "R")
    layer.poly([(28, 31), (33, 31), (27, 41), (22, 41)], "Q")
    layer.poly([(40, 31), (44, 31), (50, 41), (45, 41)], "r")
    layer.rect(22, 40, 50, 41, "t")
    layer.line(22, 40, 33, 40, "T")
    layer.dots([(25, 41), (29, 41), (33, 41), (39, 41), (43, 41), (47, 41)], "U")
    # Hood: a rounded mass with a small peak, lit left, shaded right.
    layer.oval(26, 14, 46, 36, "R")
    layer.poly([(33, 16), (37, 10), (40, 16)], "R")
    layer.oval(26, 15, 36, 34, "Q")
    layer.poly([(33, 16), (36, 11), (36, 16)], "Q")
    layer.oval(39, 17, 46, 35, "r")
    layer.dot(37, 10, "T")
    # Face opening with a lit rim, deep shadow, and a face that the shadow covers down to the eyes.
    layer.oval(29, 19, 43, 34, "T")
    layer.oval(30, 20, 42, 34, "t")
    layer.oval(31, 21, 41, 34, "o")
    layer.oval(32, 24, 40, 33, "f")
    layer.rect(32, 24, 40, 25, "d")
    layer.poly([(34, 28), (38, 28), (37, 32), (35, 32)], "F")
    layer.dots([(36, 28), (36, 29)], "k")
    layer.dots([(34, 27), (38, 27)], "e")
    layer.dots([(35, 27), (37, 27)], "f")
    layer.dots([(35, 31), (36, 32), (37, 31)], "f")
    layer.dots([(33, 31), (39, 31), (34, 33), (38, 33)], "d")
    return layer


def staff():
    layer = Layer()
    # Two strands of wood wound around each other down to the ground: the shaft bends gently, and the second strand
    # crosses in front every few pixels, which reads as a twisted, gnarled staff.
    for y in range(13, 67):
        bend = (0, 0, 1, 1, 1, 0, 0, -1, -1, -1)[(y // 4) % 10] if y < 60 else 0
        x = 16 + bend
        layer.dot(x, y, "V")
        layer.dot(x + 1, y, "W")
        twist = (y // 3) % 4
        layer.dot(x - 1 if twist < 2 else x + 2, y, "w")
        if twist == 1:
            layer.dot(x, y, "w")
        if twist == 3:
            layer.dot(x + 1, y, "w")
    layer.dots([(20, 22), (21, 21), (13, 36), (12, 35), (20, 58)], "w")
    layer.dots([(21, 20), (11, 34)], "W")
    # Gnarled head: prongs curl up around the crystal.
    layer.line(16, 13, 13, 9, "W")
    layer.line(13, 9, 12, 5, "w")
    layer.dots([(13, 4), (14, 3)], "w")
    layer.line(18, 13, 21, 9, "W")
    layer.line(21, 9, 22, 5, "w")
    layer.dots([(21, 4), (20, 3)], "w")
    layer.line(17, 13, 17, 11, "w")
    # Crystal: a cut gem with a lit face and a bright core.
    layer.poly([(17, 1), (20, 6), (17, 12), (14, 6)], "T")
    layer.poly([(17, 1), (17, 12), (14, 6)], "C")
    layer.dots([(16, 4), (16, 5), (17, 3)], "X")
    layer.dots([(19, 7), (18, 9)], "t")
    # Bell sleeve from the shoulder to the fist.
    layer.poly([(25, 37), (30, 39), (28, 51), (17, 51), (20, 42)], "R")
    layer.poly([(25, 37), (27, 38), (21, 51), (17, 51), (20, 42)], "Q")
    layer.line(30, 40, 29, 50, "d")
    layer.line(29, 41, 28, 50, "r")
    layer.line(21, 41, 18, 50, "T")
    layer.rect(17, 50, 28, 52, "t")
    layer.line(17, 50, 28, 50, "T")
    layer.line(18, 52, 27, 52, "d")
    # Fist closed around the staff, knuckles toward the viewer, the shaft showing above and below.
    layer.line(15, 52, 18, 52, "k")
    layer.rect(15, 53, 19, 54, "F")
    layer.dots([(16, 54), (18, 54)], "f")
    layer.line(15, 55, 18, 55, "f")
    return layer


def wisps(phase):
    """Loose purple wisps around the crystal; two phases alternate so the magic flickers."""
    layer = Layer()
    points = ((10, 3), (11, 1), (23, 2), (24, 6), (9, 8), (25, 10), (20, 0), (12, 12)) if phase == 0 else \
             ((9, 2), (12, 0), (24, 3), (23, 8), (10, 10), (26, 7), (21, 1), (11, 6))
    layer.dots(points[:4], "U")
    layer.dots(points[4:], "t")
    return layer


def orb_arm():
    layer = Layer()
    # Upper arm out from the shoulder, forearm raised, palm open under the orb.
    layer.poly([(45, 37), (50, 38), (58, 45), (59, 50), (50, 51)], "R")
    layer.poly([(50, 38), (58, 45), (59, 50), (55, 50)], "r")
    layer.line(47, 40, 51, 49, "Q")
    layer.line(45, 39, 47, 50, "d")
    layer.poly([(50, 49), (57, 45), (60, 49), (53, 52)], "t")
    layer.line(50, 49, 57, 45, "T")
    layer.rect(54, 43, 61, 45, "F")
    layer.line(54, 43, 61, 43, "k")
    layer.line(54, 45, 61, 45, "f")
    layer.dots([(61, 42), (62, 42), (54, 42)], "F")
    return layer


ORB = (57, 35, 5)


def orb(phase):
    """A smoky dark orb with green sparks that swirl between two phases."""
    layer = Layer()
    cx, cy, radius = ORB
    layer.oval(cx - radius, cy - radius, cx + radius, cy + radius, "g")
    layer.oval(cx - radius + 2, cy - radius + 2, cx + radius - 2, cy + radius - 2, "G")
    # Smoke bulges and tendrils make the orb irregular, as if it were made of shadow.
    bulges = ((cx - 6, cy - 1), (cx - 6, cy), (cx + 6, cy + 1), (cx + 5, cy - 4), (cx - 4, cy + 5), (cx + 2, cy + 6),
              (cx + 6, cy + 2), (cx - 5, cy - 4))
    layer.dots(bulges if phase == 0 else [(cx * 2 - x, y) for x, y in bulges], "g")
    tendril = ((cx + 1, cy - 6), (cx + 2, cy - 7), (cx + 3, cy - 8), (cx + 3, cy - 9), (cx + 2, cy - 10),
               (cx - 2, cy - 6), (cx - 3, cy - 7), (cx - 3, cy - 8), (cx - 4, cy - 9))
    layer.dots(tendril if phase == 0 else [(x + (1 if x > cx else -1), y) for x, y in tendril], "g")
    layer.dots([(cx - 2, cy - 3), (cx - 3, cy - 2)], "n")
    sparks = ((cx - 1, cy - 1), (cx + 2, cy + 1), (cx - 2, cy + 2), (cx + 1, cy - 3)) if phase == 0 else \
             ((cx + 1, cy - 1), (cx - 2, cy + 1), (cx + 2, cy + 2), (cx - 1, cy - 3))
    layer.dots(sparks, "N")
    layer.dot(*sparks[0], "H")
    # Smoke rising off the top, and stray sparks.
    smoke = ((cx - 3, cy - 7), (cx - 2, cy - 8), (cx + 1, cy - 7), (cx + 2, cy - 9), (cx, cy - 10), (cx + 4, cy - 6))
    layer.dots(smoke if phase == 0 else [(x + 1, y) for x, y in smoke], "g")
    layer.dots(((cx - 6, cy - 4), (cx + 6, cy - 2), (cx + 5, cy + 4)) if phase == 0 else
               ((cx - 6, cy - 2), (cx + 6, cy - 5), (cx - 5, cy + 4)), "N")
    layer.dots(((cx - 5, cy - 7), (cx + 4, cy - 10)) if phase == 0 else ((cx - 4, cy - 9), (cx + 5, cy - 8)), "U")
    return layer


LAYERS = (("ground", ground, False), ("body", body, True), ("staff", staff, True),
          ("wisps-a", lambda: wisps(0), False), ("wisps-b", lambda: wisps(1), False),
          ("orb-arm", orb_arm, True), ("orb-a", lambda: orb(0), True), ("orb-b", lambda: orb(1), True))


def place(layer, dx=0, dy=0, swap=None):
    item = {"layer": layer}
    if dx:
        item["dx"] = dx
    if dy:
        item["dy"] = dy
    if swap:
        item["swap"] = swap
    return item


def frame(duration, *layers, events=()):
    item = {"duration_ms": duration, "layers": list(layers)}
    if events:
        item["events"] = list(events)
    return item


def idle_frames():
    bob = (0, 0, 0, 1, 1, 1, 0, 0)
    drift = (0, -1, -2, -2, -1, 0, 1, 1)
    frames = []
    for index, (down, float_y) in enumerate(zip(bob, drift)):
        flare = {"C": "X", "T": "C"} if index in (3, 4) else None
        frames.append(frame(140, place("ground"), place("body", dy=down), place("staff", dy=down, swap=flare),
                            place("wisps-a" if index % 4 < 2 else "wisps-b", dy=down), place("orb-arm", dy=down),
                            place("orb-a" if index % 2 == 0 else "orb-b", dy=float_y)))
    return frames


def cast_frames():
    flare = {"C": "X", "T": "C", "t": "T"}
    charged = {"g": "G", "G": "n", "n": "N"}
    faint = {"G": "g", "n": "g", "N": "n", "H": "N"}
    # (duration, arm dx, arm dy, orb dx, orb dy, staff swap, orb swap, events)
    keys = ((120, 0, 0, 0, 0, None, None, ()),
            (100, 0, -1, 0, -3, None, None, ()),
            (100, 0, -2, 0, -5, flare, charged, ()),
            (120, 0, -2, 0, -5, flare, charged, ()),
            (70, 1, -1, 4, -3, flare, charged, ()),
            (70, 2, 0, 8, -1, flare, charged, ("release-spell",)),
            (100, 2, 0, None, None, None, None, ()),
            (120, 1, 0, None, None, None, None, ()),
            (160, 0, 0, None, None, None, None, ()),
            (180, 0, 0, 0, 0, None, faint, ()))
    frames = []
    for index, (duration, arm_x, arm_y, orb_x, orb_y, staff_swap, orb_swap, events) in enumerate(keys):
        layers = [place("ground"), place("body"), place("staff", swap=staff_swap),
                  place("wisps-a" if index % 2 == 0 else "wisps-b"), place("orb-arm", dx=arm_x, dy=arm_y)]
        if orb_x is not None:
            layers.append(place("orb-a" if index % 2 == 0 else "orb-b", dx=orb_x, dy=orb_y, swap=orb_swap))
        frames.append(frame(duration, *layers, events=events))
    return frames


def spec(asset_id, name, description, frames, loop):
    layers = []
    for layer_name, painter, outlined in LAYERS:
        item = {"name": layer_name, **painter().rows()}
        if not outlined:
            item["outlined"] = False
        layers.append(item)
    return {"schema_version": "1.0.0", "project_id": "medieval-strategy", "asset_id": asset_id, "name": name,
            "kind": "painted-sprite", "description": description, "style_id": "arcane",
            "geometry": {"width": SIZE, "height": SIZE, "pivot": [36, 66], "pixels_per_unit": 32, "direction": "s",
                         "legend": LEGEND, "outline": "o", "layers": layers, "frames": frames, "loop": loop},
            "generation": {"recipe": "pixel-paint", "seed": 1}, "output": {"target": "godot", "destination": "generated"}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", type=Path, help="Also save the first idle frame, enlarged on black")
    args = parser.parse_args()
    for asset_id, name, description, frames, loop in (
        ("hooded-mage-idle", "Hooded mage idle",
         "A hooded mage with a gnarled crystal staff and a smoky green orb, breathing while its magic flickers",
         idle_frames(), True),
        ("hooded-mage-cast", "Hooded mage casting", "The hooded mage charges its orb and hurls it east",
         cast_frames(), False),
    ):
        path = EXAMPLES / f"{asset_id}.json"
        path.write_text(json.dumps(spec(asset_id, name, description, frames, loop), indent=1) + "\n", encoding="utf-8")
        print(f"wrote {path.name}")
    if args.preview:
        from artelvyn.domain import PaintedSpriteSpec
        from artelvyn.painting import paint_frame

        geometry = PaintedSpriteSpec.model_validate_json((EXAMPLES / "hooded-mage-idle.json").read_bytes()).geometry
        canvas = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 255))
        canvas.alpha_composite(paint_frame(geometry, 0))
        canvas.resize((SIZE * 6, SIZE * 6), Image.Resampling.NEAREST).save(args.preview)


if __name__ == "__main__":
    main()
