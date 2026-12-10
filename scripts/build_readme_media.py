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


def ground_shadow(canvas, center_x, ground, width):
    """A soft dark oval under a character, as pixel-art scenes use to seat sprites on the ground."""
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).ellipse((round(center_x - width / 2), ground - 3, round(center_x + width / 2), ground + 3),
                                  fill=(10, 6, 18, 110))
    canvas.alpha_composite(layer)


def mcp_build(show, specs, port=18771):
    """Create, check and approve assets through the project MCP server, the way Claude Code or Codex would."""
    import asyncio
    import os
    import signal
    import subprocess
    import sys
    import time
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from artelvyn.api import create_grant
    from artelvyn.client import ArtelvynClient
    from artelvyn.errors import ArtelvynError

    home = show.studio.home
    token_file = home / "showcase-agent.token"
    token_file.write_text(create_grant(show.studio, PROJECT, {"read", "generate", "review"}), encoding="utf-8")
    command = ["-m", "artelvyn", "--home", str(home), "--port", str(port)]

    async def session():
        parameters = StdioServerParameters(command=sys.executable,
                                           args=command + ["mcp", "--project", PROJECT, "--token-file", str(token_file)])
        async with stdio_client(parameters) as (read, write), ClientSession(read, write) as client:
            await client.initialize()
            assert not (await client.call_tool("inspect_style_profile", {"style_id": "arcane"})).isError
            apps = {spec.geometry.app: "path" for spec in specs if spec.kind == "artcraft-render"}
            apps.update({"soundcraft": "synth"} if any(spec.kind == "sound-effect" for spec in specs) else {})
            for app, needle in sorted(apps.items()):
                # An agent first reads which commands, instruments and effects the ArtCraft app accepts.
                listed = await client.call_tool("list_artcraft_commands", {"app": app, "contains": needle})
                assert not listed.isError and listed.structuredContent["result"], listed
                print(f"MCP list_artcraft_commands {app}: {len(listed.structuredContent['result'])} {needle} entries")
            if any(spec.kind == "painted-sprite" for spec in specs):
                guide = await client.call_tool("pixel_art_guide", {})
                assert not guide.isError and "silhouette" in guide.content[0].text
                print("MCP pixel_art_guide: read")
            for spec in specs:
                body = spec.model_dump(mode="json")
                if spec.kind == "painted-sprite":
                    # Look at the painted frames before submitting, as an agent iterating on pixel art does.
                    preview = await client.call_tool("preview_painted_sprite", {"spec": body, "frames": "all"})
                    assert not preview.isError and preview.content[0].type == "image", preview
                    print(f"MCP preview_painted_sprite {spec.asset_id}: image returned")
                checked = await client.call_tool("validate_asset_specification", {"spec": body})
                assert not checked.isError, checked
                job = await client.call_tool("submit_job", {"spec": body, "request_id": str(uuid4())})
                assert not job.isError, job
                job_id = job.structuredContent["job_id"]
                while True:
                    status = (await client.call_tool("get_job_status", {"job_id": job_id})).structuredContent
                    if status["state"] not in ("queued", "running"):
                        break
                    await asyncio.sleep(0.5)
                assert status["state"] == "succeeded", status
                result = (await client.call_tool("inspect_job_result", {"job_id": job_id})).structuredContent
                assert result["manifest"]["qa"]["passed"], result["manifest"]["qa"]
                review = await client.call_tool("review_asset", {"review": {
                    "manifest_digest": result["manifest_digest"], "decision": "approved"}})
                assert not review.isError, review
                print(f"MCP {spec.asset_id}: QA passed, approved")

    with (home / "showcase-service.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen([sys.executable, *command, "serve"], stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0)
        try:
            for _ in range(200):
                try:
                    with ArtelvynClient(home, port) as client:
                        client.request("GET", "/v1/capabilities")
                    break
                except ArtelvynError:
                    time.sleep(0.25)
            asyncio.run(session())
        finally:
            process.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGTERM)
            process.wait(timeout=60)
    return {spec.asset_id: show.studio.asset_revision(PROJECT, spec.asset_id, 1).manifest for spec in specs}


def painted_scene(show):
    """The hand-painted hooded mage on black: idle, then a cast whose bolt bursts at the far side.

    Every asset is created, checked and approved through the MCP server."""
    specs = [spec_file(name) for name in ("hooded-mage-idle.json", "hooded-mage-cast.json", "void-bolt.json",
                                          "void-burst.json")]
    made = mcp_build(show, specs)
    idle, idle_ms = show.frames(made["hooded-mage-idle"])
    cast, cast_ms = show.frames(made["hooded-mage-cast"])
    ball, _ = show.frames(made["void-bolt"])
    burst, burst_ms = show.frames(made["void-burst"])
    black = (0, 0, 0, 255)

    portrait = Image.new("RGBA", idle[0].size, black)
    portrait.alpha_composite(idle[0])
    show.save(portrait.resize((portrait.width * 5, portrait.height * 5), Image.Resampling.NEAREST), "hooded-mage.png")
    loop = []
    for frame in idle:
        canvas = Image.new("RGBA", frame.size, black)
        canvas.alpha_composite(frame)
        loop.append(canvas)
    save_frames(loop * 2, idle_ms * 2, show.output / "hooded-mage-idle.gif", scale=4)
    strip_frames = [Image.new("RGBA", frame.size, black) for frame in cast[:9]]
    for canvas, frame in zip(strip_frames, cast):
        canvas.alpha_composite(frame)
    sheet = Image.new("RGBA", (sum(f.width for f in strip_frames), strip_frames[0].height), black)
    for index, frame in enumerate(strip_frames):
        sheet.alpha_composite(frame, (index * frame.width, 0))
    show.save(sheet.resize((sheet.width * 3, sheet.height * 3), Image.Resampling.NEAREST), "hooded-mage-cast.png")

    # Scene timeline at native resolution, scaled up whole so pixels stay square.
    painted = json.loads((EXAMPLES / "hooded-mage-cast.json").read_text())["geometry"]
    release = next(i for i, frame in enumerate(painted["frames"]) if "release-spell" in frame.get("events", ()))
    thrown = next(p for p in painted["frames"][release]["layers"] if p["layer"].startswith("orb-") and p["layer"] != "orb-arm")
    orb_layer = next(layer for layer in painted["layers"] if layer["name"] == thrown["layer"])
    body = [(layer_x, layer_y) for layer_y, row in enumerate(orb_layer["rows"]) for layer_x, key in enumerate(row) if key == "G"]
    origin = (orb_layer["x"] + sum(x for x, _ in body) / len(body) + thrown.get("dx", 0),
              orb_layer["y"] + sum(y for _, y in body) / len(body) + thrown.get("dy", 0))
    bolt = json.loads((EXAMPLES / "void-bolt.json").read_text())["geometry"]
    core = (bolt["sprite_px"] * 0.7, bolt["sprite_px"] * 0.5)
    width, height, x0 = 240, 72, 4
    impact_x = width - 30
    tick, speed = 40, 4
    timeline = [(frame, ms, None) for frame, ms in zip(idle, idle_ms)]
    timeline += [(frame, ms, i) for i, (frame, ms) in enumerate(zip(cast, cast_ms))]
    scene, timing = [], []
    position = burst_from = None
    time, clock, index = 0, 0, 0
    while True:
        while index < len(timeline) - 1 and clock + timeline[index][1] <= time:
            clock += timeline[index][1]
            index += 1
        frame, _, cast_index = timeline[index]
        if index == len(timeline) - 1 and burst_from is not None:
            frame = idle[(time // 140) % len(idle)] if time - clock > timeline[index][1] else frame
        canvas = Image.new("RGBA", (width, height), black)
        canvas.alpha_composite(frame, (x0, height - frame.height))
        if cast_index is not None and cast_index >= release and position is None:
            position = [x0 + origin[0], height - frame.height + origin[1]]
        if position is not None and burst_from is None:
            paste(canvas, ball[(time // 60) % len(ball)], position[0] - core[0], position[1] - core[1])
            position[0] += speed
            if position[0] >= impact_x:
                burst_from = time
        elif burst_from is not None:
            elapsed = time - burst_from
            if elapsed >= sum(burst_ms) + 600:
                break
            starts = [sum(burst_ms[:i]) for i in range(len(burst_ms))]
            if elapsed < sum(burst_ms):
                piece = burst[max(i for i, start in enumerate(starts) if start <= elapsed)]
                paste(canvas, piece, position[0] - piece.width / 2, position[1] - piece.height / 2)
        scene.append(canvas)
        timing.append(tick)
        time += tick
    save_frames(scene, timing, show.output / "hooded-mage-spell.gif", scale=3)


def artcraft_scene(show):
    """Assets drawn by ArtCraft apps through the MCP server: an AniCraft slime, an EffectCraft burst, a VectorCraft icon."""
    specs = [spec_file(name) for name in ("artcraft-slime.json", "artcraft-arcane-burst.json", "artcraft-potion.json")]
    made = mcp_build(show, specs)
    clips = [show.frames(made[spec.asset_id]) for spec in specs]
    slime, burst, potion = clips
    cell = 56
    frames, timing = [], []
    for tick in range(24):
        canvas = Image.new("RGBA", (cell * 3, cell), (0, 0, 0, 255))
        for column, (cels, _) in enumerate((slime, burst, potion)):
            cel = cels[tick % len(cels)] if column != 1 else cels[min(tick % 12, len(cels) - 1)]
            canvas.alpha_composite(cel, (column * cell + (cell - cel.width) // 2, cell - cel.height - 4))
        frames.append(canvas)
        timing.append(90)
    save_frames(frames, timing, show.output / "artcraft-assets.gif", scale=4)


def sound_scene(show):
    """Sound effects performed by SoundCraft through the MCP server: each WAV and its waveform go in docs/media."""
    specs = [spec_file(name) for name in ("sfx-coin.json", "sfx-spell-cast.json", "sfx-impact.json")]
    made = mcp_build(show, specs)
    for spec in specs:
        roles = {item.role: item for item in made[spec.asset_id].artifacts}
        (show.output / f"{spec.asset_id}.wav").write_bytes(show.studio.blobs.read(PROJECT, roles["sound"].sha256))
        (show.output / f"{spec.asset_id}.png").write_bytes(show.studio.blobs.read(PROJECT, roles["preview"].sha256))
        print("wrote", f"{spec.asset_id}.wav")


def wizard_scene(show, backdrop, target, name, rig_file, cast_file, bolt_file, burst_file, use_mcp=False):
    """A caster throws a spell at a boulder: real cast cels, the throwing hand from the rig, bolt and impact effects."""
    cast_spec = spec_file(cast_file)
    walk_spec = cast_spec.model_copy(update={"asset_id": f"{cast_spec.asset_id}-walk", "clip": "walk", "loop": True,
                                             "frame_count": 8, "markers": {}})
    specs = [spec_file(rig_file), cast_spec, walk_spec, spec_file(bolt_file), spec_file(burst_file)]
    if use_mcp:
        made = mcp_build(show, specs)
    else:
        made = {spec.asset_id: show.run(spec) for spec in specs}
    rig, cast, walk, bolt, impact = (made[spec.asset_id] for spec in specs)
    views = show.views(rig)
    order = ("n", "ne", "e", "se", "s", "sw", "w", "nw")
    show.gif([views[d] for d in order], [200] * 8, f"{name}-turntable.gif")
    frames, durations = show.frames(walk)
    show.gif(frames * 2, durations * 2, f"{name}-walk.gif")
    cels, _ = show.frames(cast)
    sheet = next(item for item in cast.artifacts if item.role == "sprite-sheet")
    track = json.loads(show.studio.blobs.read(PROJECT, next(a for a in cast.artifacts if a.role == "animation-attachments").sha256))
    starts = [frame["start_ms"] for frame in track["frames"]]
    hands = [frame["points_px"]["left-hand"] for frame in track["frames"]]
    release = next(index for index, frame in enumerate(sheet.atlas.frames) if "release-spell" in frame.events)
    ball, _ = show.frames(bolt)
    burst, burst_ms = show.frames(impact)
    fire = json.loads((EXAMPLES / bolt_file).read_text())["geometry"]
    core = (fire["sprite_px"] * 0.7, fire["sprite_px"] * 0.5)
    holds_orb = spec_file(rig_file).geometry.offhand == "orb"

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
        ground_shadow(canvas, wizard_x + cel.pivot_x, ground, 34)
        ground_shadow(canvas, target_x + target.width / 2, ground, target.width * 0.9)
        paste(canvas, target, target_x, target_y)
        paste(canvas, cels[index], wizard_x, wizard_y)
        if not holds_orb and starts[max(0, release - 3)] <= time < starts[release]:
            # Charging: the spell forms in the throwing hand.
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
    save_frames(scene, timing, show.output / f"{name}-spell.gif")
    show.save(strip([cels[i] for i in range(0, len(cels), 2)], scale=2), f"{name}-cast.png")
    show.save(strip([views[d] for d in ("e", "se", "s", "sw", "w")], scale=2), f"{name}-views.png")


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
    backdrop = show.image(next(a for a in parallax.artifacts if a.role == "preview"))
    show.studio.add_style(StyleProfile.model_validate_json((EXAMPLES / "arcane-style.json").read_bytes()))
    painted_scene(show)
    artcraft_scene(show)
    sound_scene(show)
    wizard_scene(show, backdrop, boulder, "wizard", "wizard-rig.json", "wizard-cast-sprites.json",
                 "fireball.json", "fire-burst.json")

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
