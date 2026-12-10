"""Author the hooded mage example as hand-placed pixel layers and write its painted-sprite specs.

Shapes are placed at the sprite's native 64 x 64 resolution with flat colour bands lit from the upper left,
then stored as legend keys, one character per pixel. The specs are what an agent would submit over MCP.

Run: python scripts/paint_hooded_mage.py
"""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
SIZE = 64
LEGEND = {"o": "#120B1A", "r": "#24133A", "R": "#3A2152", "Q": "#4E2C6E", "t": "#5B2D86", "T": "#8A4FC0",
          "U": "#B57BE8", "e": "#FFD34D", "S": "#B9AFC4", "w": "#3F2C22", "W": "#5E4433", "C": "#D69BFF",
          "X": "#F2E1FF", "g": "#1C3D30", "G": "#2A9E6A", "h": "#46E89A", "H": "#B8FFD9"}
KEYS = list(LEGEND)


class Layer:
    def __init__(self):
        self.image = Image.new("L", (SIZE, SIZE), 0)
        self.draw = ImageDraw.Draw(self.image)

    def poly(self, points, key):
        self.draw.polygon(points, fill=KEYS.index(key) + 1)

    def rect(self, x0, y0, x1, y1, key):
        self.draw.rectangle((x0, y0, x1, y1), fill=KEYS.index(key) + 1)

    def oval(self, x0, y0, x1, y1, key):
        self.draw.ellipse((x0, y0, x1, y1), fill=KEYS.index(key) + 1)

    def line(self, x0, y0, x1, y1, key):
        self.draw.line((x0, y0, x1, y1), fill=KEYS.index(key) + 1)

    def dot(self, x, y, key):
        self.draw.point((x, y), fill=KEYS.index(key) + 1)

    def rows(self):
        """Crop to the painted area and spell each pixel as its legend key."""
        left, top, right, bottom = self.image.getbbox()
        pixels = self.image.load()
        rows = ["".join(KEYS[pixels[x, y] - 1] if pixels[x, y] else "." for x in range(left, right))
                for y in range(top, bottom)]
        return {"x": left, "y": top, "rows": rows}


def shadow():
    layer = Layer()
    layer.oval(14, 59, 48, 63, "r")
    layer.oval(20, 60, 42, 62, "o")
    return layer


def body():
    layer = Layer()
    # Robe: shadow side, mid tone, lit left edge, folds.
    layer.poly([(21, 33), (41, 33), (46, 59), (16, 59)], "r")
    layer.poly([(21, 33), (38, 33), (41, 59), (16, 59)], "R")
    layer.poly([(21, 34), (26, 34), (23, 59), (17, 59)], "Q")
    layer.line(24, 44, 22, 58, "r")
    layer.line(37, 44, 40, 58, "r")
    # Front panel with trim and runes.
    layer.poly([(29, 35), (33, 35), (35, 59), (27, 59)], "t")
    layer.line(28, 37, 27, 58, "T")
    layer.line(34, 37, 35, 58, "r")
    for y in (44, 49, 54):
        layer.dot(31, y, "U")
        layer.dot(30, y + 1, "T")
        layer.dot(32, y + 1, "T")
    layer.rect(16, 58, 46, 59, "t")
    layer.line(16, 58, 30, 58, "T")
    layer.rect(24, 60, 27, 60, "o")
    layer.rect(34, 60, 37, 60, "o")
    # Belt with a gold clasp.
    layer.line(23, 41, 39, 41, "t")
    layer.dot(31, 41, "e")
    # Mantle over the shoulders.
    layer.poly([(23, 29), (39, 29), (44, 37), (18, 37)], "R")
    layer.poly([(23, 29), (30, 29), (24, 37), (18, 37)], "Q")
    layer.line(19, 37, 43, 37, "r")
    layer.line(18, 36, 24, 36, "T")
    # Hood: back mass with a peak leaning back, lit left half, shaded right half.
    layer.oval(22, 13, 40, 33, "R")
    layer.poly([(27, 15), (35, 8), (38, 16)], "R")
    layer.oval(22, 14, 31, 32, "Q")
    layer.poly([(27, 15), (33, 9), (31, 16)], "Q")
    layer.line(36, 11, 39, 20, "r")
    layer.line(39, 20, 40, 28, "r")
    # Face opening: a lit rim around deep shadow, with glowing eyes.
    layer.oval(25, 18, 36, 31, "T")
    layer.oval(26, 19, 35, 31, "o")
    layer.rect(27, 28, 34, 30, "r")
    for x in (28, 29, 32, 33):
        layer.dot(x, 24, "e")
    return layer


def staff():
    layer = Layer()
    layer.rect(13, 12, 14, 61, "w")
    layer.line(13, 12, 13, 61, "W")
    layer.dot(15, 30, "w")
    layer.dot(12, 52, "w")
    # Gnarled head: two prongs cradle the crystal.
    layer.poly([(11, 6), (13, 12), (14, 12), (16, 6), (15, 10), (13, 9), (12, 10)], "w")
    layer.dot(11, 5, "W")
    layer.dot(16, 5, "w")
    layer.poly([(13, 1), (15, 4), (13, 9), (12, 4)], "C")
    layer.dot(13, 3, "X")
    layer.dot(13, 4, "X")
    layer.dot(14, 6, "T")
    layer.dot(14, 7, "T")
    # Bell sleeve hanging from the shoulder, and the fist closed around the staff in front of it.
    layer.poly([(20, 33), (25, 35), (23, 46), (13, 46), (15, 39)], "Q")
    layer.poly([(23, 35), (25, 35), (23, 46), (20, 46)], "R")
    layer.line(16, 38, 14, 45, "U")
    layer.rect(13, 45, 23, 47, "t")
    layer.line(13, 45, 23, 45, "T")
    layer.rect(11, 47, 16, 50, "S")
    layer.line(11, 50, 16, 50, "Q")
    for x in (12, 14):
        layer.dot(x, 48, "Q")
    layer.dot(16, 47, "U")
    return layer


def orb_arm():
    layer = Layer()
    # Upper arm out from the shoulder, forearm raised with the palm open under the orb.
    layer.poly([(37, 34), (42, 33), (48, 39), (50, 44), (42, 46)], "R")
    layer.poly([(42, 33), (48, 39), (50, 44), (47, 44)], "r")
    layer.line(38, 36, 42, 44, "Q")
    layer.poly([(43, 43), (49, 40), (51, 43), (45, 46)], "t")
    layer.line(43, 43, 49, 40, "T")
    layer.rect(45, 39, 51, 40, "S")
    layer.line(45, 40, 51, 40, "Q")
    layer.dot(51, 38, "S")
    layer.dot(45, 38, "S")
    return layer


def orb():
    layer = Layer()
    layer.oval(44, 28, 52, 36, "g")
    layer.oval(45, 29, 51, 35, "G")
    layer.oval(45, 29, 49, 33, "h")
    for x, y in ((46, 30), (47, 30), (46, 31)):
        layer.dot(x, y, "H")
    for x, y in ((43, 27), (53, 31), (51, 26)):
        layer.dot(x, y, "h")
    return layer


ORB_CENTER = (48, 32)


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
        flare = {"C": "X"} if index in (3, 4) else None
        shimmer = {"h": "H"} if index in (2, 6) else None
        frames.append(frame(140, place("shadow"), place("body", dy=down), place("staff", dy=down, swap=flare),
                            place("orb-arm", dy=down), place("orb", dy=float_y, swap=shimmer)))
    return frames


def cast_frames():
    flare = {"C": "X", "T": "C"}
    charged = {"g": "G", "G": "h", "h": "H"}
    faint = {"G": "g", "h": "g", "H": "G"}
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
    for duration, arm_x, arm_y, orb_x, orb_y, staff_swap, orb_swap, events in keys:
        layers = [place("shadow"), place("body"), place("staff", swap=staff_swap), place("orb-arm", dx=arm_x, dy=arm_y)]
        if orb_x is not None:
            layers.append(place("orb", dx=orb_x, dy=orb_y, swap=orb_swap))
        frames.append(frame(duration, *layers, events=events))
    return frames


def spec(asset_id, name, description, frames, loop):
    layers = [{"name": name_, **painter().rows()} for name_, painter in
              (("shadow", shadow), ("body", body), ("staff", staff), ("orb-arm", orb_arm), ("orb", orb))]
    return {"schema_version": "1.0.0", "project_id": "medieval-strategy", "asset_id": asset_id, "name": name,
            "kind": "painted-sprite", "description": description, "style_id": "arcane",
            "geometry": {"width": SIZE, "height": SIZE, "pivot": [31, 61], "pixels_per_unit": 32, "direction": "se",
                         "legend": LEGEND, "outline": "o", "layers": layers, "frames": frames, "loop": loop},
            "generation": {"recipe": "pixel-paint", "seed": 1}, "output": {"target": "godot", "destination": "generated"}}


def main():
    for asset_id, name, description, frames, loop in (
        ("hooded-mage-idle", "Hooded mage idle", "A hooded mage breathing, its crystal pulsing and spell orb floating",
         idle_frames(), True),
        ("hooded-mage-cast", "Hooded mage casting", "The hooded mage charges its orb and hurls it east",
         cast_frames(), False),
    ):
        path = EXAMPLES / f"{asset_id}.json"
        path.write_text(json.dumps(spec(asset_id, name, description, frames, loop), indent=1) + "\n", encoding="utf-8")
        print(f"wrote {path.name}")


if __name__ == "__main__":
    main()
