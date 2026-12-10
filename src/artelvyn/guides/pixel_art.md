# Painting pixel-art characters with painted-sprite

Work at the sprite's real size (a character is usually 48 to 96 pixels tall) and look at every change with
preview_painted_sprite before submitting.

## Shape and silhouette
1. Block the silhouette first in one mid tone per material. It must read in solid black: a big head or hood,
   a clear gap between arm and body, held items extending past the body.
2. Use chunky proportions. The head or hood is about a quarter to a third of the body height.
3. Held items sit in a hand: paint the fist on top of the shaft, with the shaft visible above and below it.
4. Separate overlapping parts (sleeve over robe, arm over body) with a one-pixel line of the darkest tone.

## Light and colour
5. Pick one light direction, usually from the upper left, and keep it on every part.
6. Give each material three or four tones: shadow, base, lit, and a highlight used sparingly.
7. Shift hue as well as value: shadows lean cooler (toward violet or blue), highlights warmer.
8. Keep total colours low (16 to 24) and register every one in the style palette.
9. Dither (a checkerboard of two tones) only in a narrow band where two large tones meet. Never dither faces.

## Detail
10. Spend detail where the eye goes: face, hands, the held item, the magic. Keep big cloth areas calm.
11. Faces at this size: eyes are one or two pixels, often a bright colour in shadow; a nose is one lit pixel.
12. Patterns such as runes or embroidery repeat a small glyph along a band. Keep each glyph three to five pixels.
13. Glows, wisps, sparks and ground shadows go in layers with "outlined": false, so they stay soft.

## Outline
14. Set "outline" to the darkest key. It draws a one-pixel line around the outlined layers only.
15. Inside the figure, use dark tones of the touching material rather than black lines.

## Animation
16. Make separate layers for parts that move: body, each arm, held item, magic, ground shadow.
17. Idle: a 1-pixel bob over 6 to 8 frames, with magic that flickers by swapping between two layers or with "swap".
18. Actions: anticipation (pull back), a short fast release (60 to 80 ms frames) marked with an event, then recovery.
