"""Render the README showcase images and GIFs from real Artelvyn jobs.

Runs Blender and the CPU workflows in a disposable studio home. ComfyUI and TripoSR are not used.
Usage: python scripts/build_readme_media.py --scratch .validation/readme-media --output docs/media
"""
import argparse
import json
from pathlib import Path
from uuid import uuid4

from PIL import Image, ImageDraw
from pydantic import TypeAdapter

from artelvyn.domain import (
    AssetRevision, AssetSpec, BatchSubmission, BiomeGeometry, BiomeProp, JobSubmission, MeshRefineSpec, OutputSpec, ProjectConfig,
    ReviewRequest, StructureTransitionSpec, StyleProfile,
)
from artelvyn.pixels import read_png
from artelvyn.studio import Studio
from artelvyn.worker import Worker

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"
BACKGROUND = (236, 237, 242, 255)
PROJECT = "medieval-strategy"


class Showcase:
    def __init__(self, scratch: Path, output: Path):
        self.output = output
        output.mkdir(parents=True, exist_ok=True)
        home = scratch / str(uuid4())
        game = home / "game"
        game.mkdir(parents=True)
        (game / "project.godot").write_text("config_version=5\n", encoding="utf-8")
        self.studio = Studio(home)
        self.studio.register_project(game, ProjectConfig(project_id=PROJECT, destinations={"generated": "generated"}))
        for name in ("style.json", "forest-style.json"):
            self.studio.add_style(StyleProfile.model_validate_json((EXAMPLES / name).read_bytes()))
        self.worker = Worker(self.studio)

    def run(self, spec):
        spec = spec.model_copy(update={"output": OutputSpec(target="standard", destination="generated")})
        job = self.studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
        assert self.worker.serve(once=True) == 1
        status = self.studio.status(job.job_id)
        if status.state != "succeeded":
            raise RuntimeError(f"{spec.asset_id} {status.state}: {status.error}")
        value, manifest = self.studio.manifest_for_job(job.job_id)
        self.studio.review(PROJECT, ReviewRequest(manifest_digest=value, decision="approved"))
        print(f"{spec.asset_id}: QA {'passed' if manifest.qa.passed else 'failed'}")
        return manifest

    def image(self, artifact) -> Image.Image:
        with read_png(self.studio.blobs.read(PROJECT, artifact.sha256)) as image:
            return image.convert("RGBA").copy()

    def views(self, manifest, role="directional-sprite"):
        return {item.sprite.direction: self.image(item) for item in manifest.artifacts if item.role == role and item.sprite}

    def frames(self, manifest):
        sheet = next(item for item in manifest.artifacts if item.role == "sprite-sheet")
        atlas, cel = self.image(sheet), sheet.atlas.cel
        return ([atlas.crop((f.x, f.y, f.x + cel.width, f.y + cel.height)) for f in sheet.atlas.frames],
                [f.duration_ms for f in sheet.atlas.frames])

    def save(self, image: Image.Image, name: str):
        image.convert("RGB").save(self.output / name, optimize=True)
        print("wrote", name)

    def gif(self, frames, durations, name, scale=3, size=None):
        size = size or (frames[0].width, frames[0].height)
        rendered = []
        for frame in frames:
            canvas = Image.new("RGBA", size, BACKGROUND)
            canvas.alpha_composite(frame, ((size[0] - frame.width) // 2, (size[1] - frame.height) // 2))
            rendered.append(canvas.convert("RGB").resize((size[0] * scale, size[1] * scale), Image.Resampling.NEAREST)
                            .quantize(colors=128, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE))
        rendered[0].save(self.output / name, save_all=True, append_images=rendered[1:], duration=durations, loop=0,
                         optimize=True, disposal=2)
        print("wrote", name)


def save_frames(frames, durations, path, scale=2):
    rendered = [frame.convert("RGB").resize((frame.width * scale, frame.height * scale), Image.Resampling.NEAREST)
                .quantize(colors=192, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE) for frame in frames]
    rendered[0].save(path, save_all=True, append_images=rendered[1:], duration=durations, loop=0, optimize=True)
    print("wrote", path.name)


def paste(canvas, sprite, x, y):
    """Paste a sprite with its top-left at a rounded scene position."""
    canvas.alpha_composite(sprite, (round(x), round(y)))


def wizard_scene(show, backdrop, target):
    """A wizard casts at a boulder: real cast cels, hand positions from the rig, fireball and impact effects."""
    show.studio.add_style(StyleProfile.model_validate_json((EXAMPLES / "arcane-style.json").read_bytes()))
    rig = show.run(spec_file("wizard-rig.json"))
    views = show.views(rig)
    order = ("n", "ne", "e", "se", "s", "sw", "w", "nw")
    show.gif([views[d] for d in order], [200] * 8, "wizard-turntable.gif")
    cast_spec = spec_file("wizard-cast-sprites.json")
    cast = show.run(cast_spec)
    walk = show.run(cast_spec.model_copy(update={"asset_id": "fire-wizard-walk", "clip": "walk", "loop": True,
                                                 "frame_count": 8, "markers": {}}))
    frames, durations = show.frames(walk)
    show.gif(frames * 2, durations * 2, "wizard-walk.gif")
    cels, _ = show.frames(cast)
    sheet = next(item for item in cast.artifacts if item.role == "sprite-sheet")
    track = json.loads(show.studio.blobs.read(PROJECT, next(a for a in cast.artifacts if a.role == "animation-attachments").sha256))
    starts = [frame["start_ms"] for frame in track["frames"]]
    hands = [frame["points_px"]["left-hand"] for frame in track["frames"]]
    release = next(index for index, frame in enumerate(sheet.atlas.frames) if "release-spell" in frame.events)
    ball, _ = show.frames(show.run(spec_file("fireball.json")))
    burst, burst_ms = show.frames(show.run(spec_file("fire-burst.json")))
    fire = json.loads((EXAMPLES / "fireball.json").read_text())["geometry"]
    core = (fire["sprite_px"] * 0.7, fire["sprite_px"] * 0.5)

    backdrop = backdrop.crop((60, 0, 380, backdrop.height))
    target = target.crop(target.getbbox())
    width, height = backdrop.size
    ground = height - 6
    cel = sheet.atlas.cel
    wizard_x, wizard_y = 8, ground - cel.pivot_y
    target_x, target_y = width - target.width - 24, ground - target.height
    impact_x = target_x + target.width * 0.3
    tick, speed, clip_ms = 40, 6, sheet.atlas.duration_ms
    scene, timing = [], []
    flying_from = burst_from = None
    position = None
    time = 0
    while True:
        canvas = backdrop.convert("RGBA").copy()
        index = max(i for i, start in enumerate(starts) if start <= min(time, clip_ms - 1))
        hand = (wizard_x + hands[index][0], wizard_y + hands[index][1])
        paste(canvas, target, target_x, target_y)
        paste(canvas, cels[index], wizard_x, wizard_y)
        if time < starts[release] and time >= starts[max(0, release - 3)]:
            # Charging: the fireball forms in the throwing hand.
            charge = burst[0] if (time // tick) % 2 else ball[0].crop((22, 12, 46, 36))
            paste(canvas, charge, hand[0] - charge.width / 2, hand[1] - charge.height / 2)
        elif time >= starts[release] and burst_from is None:
            if flying_from is None:
                flying_from, position = time, list(hand)
            position[0] += speed
            sprite = ball[(time // 60) % len(ball)]
            paste(canvas, sprite, position[0] - core[0], position[1] - core[1])
            if position[0] >= impact_x:
                burst_from = time
        elif burst_from is not None:
            elapsed, frame = time - burst_from, None
            for candidate, start in zip(burst, (sum(burst_ms[:i]) for i in range(len(burst_ms)))):
                if start <= elapsed:
                    frame = candidate
            if elapsed < sum(burst_ms):
                paste(canvas, frame, position[0] - frame.width / 2, position[1] - frame.height / 2)
            elif elapsed > sum(burst_ms) + 500:
                break
        scene.append(canvas)
        timing.append(tick)
        time += tick
    save_frames(scene, timing, show.output / "wizard-fireball.gif")
    show.save(strip([cels[i] for i in range(0, len(cels), 2)], scale=2), "wizard-cast.png")


def strip(images, scale=2, gap=8, height=None):
    height = height or max(image.height for image in images)
    width = sum(image.width for image in images) + gap * (len(images) + 1)
    canvas = Image.new("RGBA", (width, height + gap * 2), BACKGROUND)
    x = gap
    for image in images:
        canvas.alpha_composite(image, (x, gap + height - image.height))
        x += image.width + gap
    return canvas.resize((canvas.width * scale, canvas.height * scale), Image.Resampling.NEAREST)


def label(image: Image.Image, text: str) -> Image.Image:
    canvas = Image.new("RGBA", (image.width, image.height + 22), BACKGROUND)
    canvas.alpha_composite(image, (0, 0))
    ImageDraw.Draw(canvas).text((6, image.height + 4), text, fill=(60, 64, 72, 255))
    return canvas


def spec_file(name):
    return TypeAdapter(AssetSpec).validate_json((EXAMPLES / name).read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "docs" / "media")
    args = parser.parse_args()
    show = Showcase(args.scratch.resolve(), args.output.resolve())
    order = ("n", "ne", "e", "se", "s", "sw", "w", "nw")

    # Watchtower: eight orthographic views and a turntable.
    tower = show.run(spec_file("watchtower.json"))
    views = show.views(tower)
    show.save(strip([views[d] for d in order]), "watchtower-views.png")
    show.gif([views[d] for d in order], [180] * 8, "watchtower-turntable.gif")

    # Construction and damage states, then animated transitions between them.
    states = {}
    for item in BatchSubmission.model_validate_json((EXAMPLES / "watchtower-states.json").read_bytes()).items:
        states[item.spec.asset_id] = show.views(show.run(item.spec))["se"]
    show.save(strip([states["watchtower-foundation"], states["watchtower-framed"], views["se"], states["watchtower-reinforced"],
                     states["watchtower-damaged"], states["watchtower-ruined"]]), "watchtower-states.png")
    clips = []
    for name, start, end, style in (("raise", "watchtower-foundation", "watchtower-framed", "build-up"),
                                    ("finish", "watchtower-framed", "watchtower", "build-up"),
                                    ("fall", "watchtower-damaged", "watchtower-ruined", "collapse")):
        manifest = show.run(StructureTransitionSpec(
            kind="structure-transition", project_id=PROJECT, style_id="medieval", asset_id=f"tower-{name}", name=name,
            description=name, start=AssetRevision(asset_id=start, revision=1), end=AssetRevision(asset_id=end, revision=1),
            style=style, frame_count=10, frame_ms=90, hold_ms=300))
        clips.append(show.frames(manifest))
    show.gif([f for frames, _ in clips for f in frames], [d for _, durations in clips for d in durations], "watchtower-build.gif")

    # Rigged character motions rendered from Blender.
    rig_spec = spec_file("rigged-soldier.json")
    geometry = rig_spec.geometry.model_copy(update={"directions": ("se",), "clips": ("idle", "walk", "run", "attack", "jump")})
    show.run(rig_spec.model_copy(update={"geometry": geometry}))
    walk = spec_file("soldier-walk-sprites.json")
    motion_frames = []
    for clip in ("walk", "run", "attack", "jump"):
        frames, durations = show.frames(show.run(walk.model_copy(update={
            "asset_id": f"soldier-{clip}", "clip": clip, "loop": clip in ("walk", "run"), "markers": {}})))
        motion_frames.append((clip, frames, durations))
        show.gif(frames * (2 if clip in ("walk", "run") else 1), durations * (2 if clip in ("walk", "run") else 1),
                 f"soldier-{clip}.gif")

    # Forest props and village buildings.
    props = [show.views(show.run(item.spec))["se"]
             for item in BatchSubmission.model_validate_json((EXAMPLES / "forest-props.json").read_bytes()).items]
    show.save(strip(props), "forest-props.png")
    village = [show.views(show.run(item.spec))["se"]
               for item in BatchSubmission.model_validate_json((EXAMPLES / "village-buildings.json").read_bytes()).items]
    show.save(strip(village), "village-buildings.png")

    # Terrain tileset and four biome layouts.
    terrain = show.run(spec_file("forest-terrain.json"))
    show.save(strip([show.image(next(a for a in terrain.artifacts if a.role == "terrain-atlas"))], scale=2), "terrain-tileset.png")
    biome = spec_file("forest-biome.json")
    pine = AssetRevision(asset_id="forest-pine", revision=1)
    layouts = []
    for shape in ("road", "crossroads", "clearing", "fork"):
        manifest = show.run(biome.model_copy(update={
            "asset_id": f"biome-{shape}", "geometry": BiomeGeometry(width=24, height=16, path_width=3, layout=shape),
            "props": (BiomeProp(source=pine, artifact="prop-se.png", count=14, spacing=1, pattern="edge"),)}))
        preview = show.image(next(a for a in manifest.artifacts if a.role == "preview"))
        layouts.append(label(preview.resize((preview.width // 2, preview.height // 2), Image.Resampling.NEAREST), shape))
    show.save(strip(layouts, scale=1), "biome-layouts.png")

    # Procedural effects, PBR material and parallax background.
    effects = []
    for item in BatchSubmission.model_validate_json((EXAMPLES / "effect-batch.json").read_bytes()).items:
        effects.append(show.frames(show.run(item.spec)))
    effects.append(show.frames(show.run(spec_file("forest-water-ripple.json"))))
    width = max(frames[0].width for frames, _ in effects)
    count = max(len(frames) for frames, _ in effects)
    combined = []
    for index in range(count):
        row = Image.new("RGBA", (width * len(effects) + 16 * (len(effects) - 1), width), (0, 0, 0, 0))
        for column, (frames, _) in enumerate(effects):
            row.alpha_composite(frames[index % len(frames)], (column * (width + 16), 0))
        combined.append(row)
    show.gif(combined, [90] * count, "effects.gif", scale=3)
    material = show.run(spec_file("forest-stone-material.json"))
    show.save(show.image(next(a for a in material.artifacts if a.role == "preview")), "pbr-material.png")
    parallax = show.run(spec_file("forest-parallax.json"))
    show.save(show.image(next(a for a in parallax.artifacts if a.role == "preview")), "parallax.png")

    # A fire wizard casting at a boulder in front of the dusk forest.
    boulder = show.views(show.run(BatchSubmission.model_validate_json((EXAMPLES / "forest-props.json").read_bytes()).items[1].spec
                                  .model_copy(update={"asset_id": "target-boulder"})))["e"]
    wizard_scene(show, show.image(next(a for a in parallax.artifacts if a.role == "preview")), boulder)

    # Retopology and PBR bake of the watchtower mesh.
    refined = show.run(MeshRefineSpec(kind="mesh-refine", project_id=PROJECT, asset_id="tower-game-ready", name="Tower",
                                      description="Retopology", style_id="medieval",
                                      source=AssetRevision(asset_id="watchtower", revision=1), target_faces=1500,
                                      symmetry="x", texture_px=512, bake_samples=8))
    maps = [show.image(next(a for a in refined.artifacts if a.path == f"{name}.png")).resize((192, 192))
            for name in ("base-color", "normal", "orm")]
    preview = show.image(next(a for a in refined.artifacts if a.role == "preview"))
    show.save(strip([preview, *maps], scale=1), "retopology-bake.png")
    (show.output / "media.json").write_text(json.dumps(sorted(p.name for p in show.output.iterdir() if p.suffix in {".png", ".gif"}),
                                                       indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
