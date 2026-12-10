<div align="center">

# Artelvyn

**A local game-asset studio that AI coding agents can drive.**

Ask Claude Code or Codex for a watchtower, a walking soldier or a forest road. Artelvyn builds it in Blender or with procedural generators, checks it, and waits for you to approve it before anything lands in your Unity, Godot or Unreal project.

[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB.svg)
![Blender 5.2](https://img.shields.io/badge/Blender-5.2-E87D0D.svg)
![MCP server](https://img.shields.io/badge/MCP-server-6E56CF.svg)

<img src="docs/media/hooded-mage-spell.gif" width="720" alt="A hand-painted pixel-art hooded mage on black throws a green spell orb that bursts on the far side">

<img src="docs/media/hooded-mage-idle.gif" width="192" alt="Hooded mage idle: the crystal pulses and the orb floats">
<img src="docs/media/wizard-walk.gif" width="144" alt="Wizard walking">
<img src="docs/media/watchtower-turntable.gif" width="144" alt="Watchtower turning through eight directions">
<img src="docs/media/watchtower-build.gif" width="144" alt="Watchtower being raised, finished, then collapsing">
<img src="docs/media/soldier-attack.gif" width="144" alt="Rigged soldier attacking">

<sub>Every image on this page was made by Artelvyn on a laptop CPU with Blender. No AI image model was used. The hooded mage above is pure 2D pixel art: every pixel is a key in its spec, painted layer by layer, with no 3D model or image generator. It was created, checked and approved entirely through the MCP server, the way Claude Code or Codex drive it. Rebuild them with <code>scripts/build_readme_media.py</code>.</sub>

</div>

---

## What it is

Artelvyn is a job queue and asset registry for game art that runs entirely on your own machine.

- **You or your agent describe an asset** as a small JSON spec: a tower, a prop, a rigged character, a terrain set, an effect, a sound.
- **Artelvyn makes it** with Blender, the ArtCraft apps (AniCraft, EffectCraft, VectorCraft, SoundCraft), procedural generators, and optionally local AI models (SDXL through ComfyUI, TripoSR for image-to-3D).
- **Every result is checked** for palette, pixel grid, pivots, triangle counts, frame timing and mesh validity, then stored as an immutable, hash-addressed revision.
- **A person approves it.** Agents can generate, but only someone with a review grant can approve, and only approved revisions export.
- **Exports go straight into your engine** with import metadata for Unity, Godot 4 and Unreal Engine 5.

Nothing is uploaded. There are no accounts and no API keys. Model weights are never bundled: you bring the ones you are allowed to use, and Artelvyn checks their hashes and records their licenses.

## What you can make

| | |
|---|---|
| <img src="docs/media/hooded-mage-cast.png" alt="Hand-painted hooded mage cast frames on black"> | **Hand-painted pixel art.** A `painted-sprite` spec holds a legend of palette keys, layers written one character per pixel, and frames that move, reorder and recolor those layers. Agents read `pixel_art_guide`, paint exactly the pixels they mean, and see each change at once with `preview_painted_sprite`. Artelvyn composes the frames, outlines the figure while wisps and shadows stay soft, checks the palette and exports the sheet. |
| <img src="docs/media/artcraft-assets.gif" alt="A bouncing slime, an arcane burst and a potion icon drawn by ArtCraft apps"> | **ArtCraft apps.** Agents draw and animate in AniCraft (2D vector animation with tweens and bones), EffectCraft (keyframed effects) and VectorCraft (vector art), run headless. Artelvyn renders the frames, turns them into palette pixel art if asked, checks them and keeps the source document. [How it works](docs/guide.md#draw-with-the-artcraft-apps) |
| [<img src="docs/media/sfx-coin.png" width="200" alt="Coin pickup waveform">](docs/media/sfx-coin.wav) [<img src="docs/media/sfx-spell-cast.png" width="200" alt="Spell cast waveform">](docs/media/sfx-spell-cast.wav) [<img src="docs/media/sfx-impact.png" width="200" alt="Impact waveform">](docs/media/sfx-impact.wav) | **Sound effects.** Agents play SoundCraft's built-in synth, drum synth and effects with MIDI notes. Artelvyn bounces the mix, trims the tail, normalizes the peak, checks for silence, clipping and late starts, and exports a 16-bit WAV with a waveform preview. Click a waveform to hear it: [coin](docs/media/sfx-coin.wav), [spell cast](docs/media/sfx-spell-cast.wav), [impact](docs/media/sfx-impact.wav). [How it works](docs/guide.md#make-sound-effects-with-soundcraft) |
| <img src="docs/media/wizard-cast.png" alt="Wizard cast animation frames"> | **Spellcasters.** A robed wizard with hat, beard and staff, rigged in Blender. The cast clip marks the release frame and records the throwing hand on every frame, so the game knows where to spawn the fireball. [How to make one](docs/guide.md#make-a-spellcaster-with-a-fireball) |
| <img src="docs/media/watchtower-views.png" alt="Eight views of a watchtower"> | **Buildings in eight directions.** One shared pivot and pixels-per-unit, an editable `.blend`, and a GLB. |
| <img src="docs/media/watchtower-states.png" alt="Watchtower from foundation to ruin"> | **Construction and damage states.** Foundation, framed, built, reinforced, damaged and ruined, plus animated build-up, collapse and dither transitions between any two. |
| <img src="docs/media/village-buildings.png" alt="Palisade, gate, cottage, longhouse and storehouse"> | **Village building families.** Palisades, gates, cottages, longhouses and storehouses in one style. |
| <img src="docs/media/forest-props.png" alt="Pine, boulder, shrub and log"> | **Environment props.** Pines, boulders, shrubs and logs in the project palette. |
| <img src="docs/media/soldier-run.gif" width="120" alt="Soldier running"> <img src="docs/media/soldier-jump.gif" width="120" alt="Soldier jumping"> | **Rigged characters.** A Blender humanoid rig with ten motions, motion retargeting between rigs, and sprite sheets rendered from any clip and facing. |
| <img src="docs/media/biome-layouts.png" alt="Road, crossroads, clearing and fork biome maps"> | **Biome maps.** Road, crossroads, clearing and fork layouts, populated with your approved props. |
| <img src="docs/media/terrain-tileset.png" alt="Seamless grass and dirt tileset"> | **Seamless terrain tilesets** with transition tiles for engine auto-tiling. |
| <img src="docs/media/effects.gif" alt="Smoke, embers and water ripple effects"> | **Sprite effects.** Fireballs, impacts, smoke, embers and ripples, with frame events. |
| <img src="docs/media/parallax.png" alt="Snowy forest parallax background at dusk"> | **Parallax backgrounds** with per-layer scroll speeds. |
| <img src="docs/media/pbr-material.png" width="256" alt="Moss stone PBR material"> | **Tileable PBR materials** with base color, normal, height, roughness, metallic and occlusion maps. |
| <img src="docs/media/retopology-bake.png" alt="Retopologized watchtower and baked texture maps"> | **Retopology and PBR baking.** Turn any approved mesh into a game-ready quad mesh with baked base color, normal and occlusion-roughness-metallic maps. |

With a local GPU you can also generate **pixel sprites from text** (SDXL), **new poses of an approved character**, **3D props from an image or from text** (TripoSR), and **train and evaluate your own style LoRA**. You can also bring in sprite atlases from Aseprite, LibreSprite or Krita.

## How it works

```mermaid
flowchart LR
    subgraph You["You and your agent"]
        A["Claude Code / Codex<br/>(MCP)"]
        S["Desktop Studio"]
        C["CLI / Python SDK"]
    end
    subgraph Artelvyn["Artelvyn (127.0.0.1 only)"]
        API["Local API<br/>scoped tokens"]
        Q[("Job queue<br/>SQLite")]
        W["Worker"]
        QA["Quality checks"]
        R[("Revision registry<br/>SHA-256 blobs")]
    end
    subgraph Makers["Generators"]
        B["Blender"]
        P["Procedural<br/>(CPU)"]
        G["ComfyUI + SDXL<br/>(optional GPU)"]
        T["TripoSR<br/>(optional GPU)"]
        AC["ArtCraft apps<br/>AniCraft · EffectCraft<br/>VectorCraft · SoundCraft"]
    end
    E["Unity / Godot / Unreal<br/>project"]

    A --> API
    S --> API
    C --> API
    API --> Q --> W
    W --> B & P & G & T & AC
    W --> QA --> R
    R -- "human approves" --> E
```

1. **Spec.** An asset is a typed JSON spec with a project, a style profile (palette, pixel size, lighting) and a seed. [Schemas](schemas/) and [examples](examples/) are checked in.
2. **Queue.** Submitting a spec with a request ID creates a job. Retrying the same ID never duplicates work.
3. **Generate.** The worker runs the matching versioned workflow: a Blender script, a procedural generator, or a local model.
4. **Check.** Each result gets a QA report. Errors block approval. Review findings ask for a human look.
5. **Review.** You preview, compare and approve a revision. Approved revisions can feed other jobs: a rig becomes a sprite sheet, a prop populates a biome, a mesh gets retopologized.
6. **Export.** Artelvyn plans the exact files, shows conflicts, and writes them into your game folder with engine import metadata.

### An agent session

```mermaid
sequenceDiagram
    participant U as You
    participant AI as Claude Code / Codex
    participant M as Artelvyn MCP
    participant St as Studio
    U->>AI: "Make a mossy boulder for the forest level"
    AI->>M: inspect_style_profile, list_available_workflows
    AI->>M: validate_asset_specification(spec)
    AI->>M: submit_job(spec, request_id)
    loop until done
        AI->>M: get_job_status(job_id)
    end
    AI->>M: inspect_job_result, preview_asset
    AI-->>U: "Boulder is ready and passed QA. Please review it."
    U->>St: Approve the revision
    AI->>M: plan_export(digest, destination)
    U->>St: Apply the export
```

The agent's token decides what it may do. A typical grant is `read` + `generate`: the agent can create and inspect assets, but it cannot approve its own work or write into your game.

## Ways to use it

| Mode | Best for | Runs on |
|---|---|---|
| **Desktop Studio** | Reviewing, comparing and approving assets; building specs with forms | Windows 10/11 |
| **AI agent over MCP** | Asking Claude Code or Codex for assets in plain language | Any OS, with the Studio or `artelvyn serve` running |
| **CLI, no Studio** | Scripts, batches, CI and machines without a screen | Any OS |
| **Python SDK / REST** | Your own tools and pipelines | Any OS |
| **Browser Studio** | The Studio interface on macOS and Linux | Any OS, with `artelvyn serve` |

All five share one job queue and one registry, so you can queue from an agent and approve in the Studio.

### What needs what

| Feature | CPU only | Blender | ArtCraft | GPU + ComfyUI | GPU + TripoSR |
|---|:---:|:---:|:---:|:---:|:---:|
| Terrain, biomes, effects, parallax, PBR materials, transitions, hand-painted pixel sprites | ✅ | | | | |
| Imported Aseprite, LibreSprite and Krita atlases | ✅ | | | | |
| Buildings, props, rigs, motions, sprite sheets from rigs | | ✅ | | | |
| Retopology and PBR baking | | ✅ | | | |
| 2D vector animation, keyframed effects and vector art | | | ✅ | | |
| Game sound effects | | | ✅ | | |
| Pixel sprites and poses from text | | | | ✅ | |
| LoRA training and evaluation | | | | ✅ | |
| 3D from an image | | ✅ | | | ✅ |
| 3D from text | | ✅ | | ✅ | ✅ |

ComfyUI and TripoSR are free, open-source programs you install separately. Without them, the first four rows still work.

## Quick start

You need Python 3.12, [uv](https://docs.astral.sh/uv/) and [Blender](https://www.blender.org/download/) 5.2.

1. Get the code and install it. `doctor` reports Blender and your GPU.
   ```powershell
   git clone https://github.com/ardacancirik/artelvyn.git
   cd artelvyn
   uv sync --locked --extra desktop
   uv run artelvyn doctor
   ```
2. Register a game folder and a style. This example uses a throwaway folder.
   ```powershell
   New-Item -ItemType Directory -Force .validation/demo-game | Out-Null
   uv run artelvyn project init --root .validation/demo-game --project medieval-strategy --destination Assets/Artelvyn
   uv run artelvyn style import --file examples/style.json
   ```
3. Open the Studio. On Windows run `uv run --extra desktop artelvyn desktop`. On macOS or Linux run `uv run artelvyn serve`, then `uv run artelvyn ui` in a second terminal.
4. In **Create asset**, pick **Watchtower** and queue it. It takes about 20 seconds. Review it, approve it and export it.

### Without the Studio

```powershell
uv run artelvyn serve
```

```powershell
$job = uv run artelvyn job submit --file examples/watchtower.json --json | ConvertFrom-Json
uv run artelvyn job wait $job.job_id
$result = uv run artelvyn job result $job.job_id --json | ConvertFrom-Json
uv run artelvyn asset review --project medieval-strategy --manifest $result.manifest_digest --decision approved
```

The [user guide](docs/guide.md#start-with-the-watchtower) continues with export plans and every other asset type.

## Use it with Claude Code or Codex

1. Keep the Studio open, or run `uv run artelvyn serve`.
2. Create a token for the agent. Keep the file out of version control.
   ```powershell
   New-Item -ItemType Directory -Force $HOME/.artelvyn | Out-Null
   uv run artelvyn project grant --project medieval-strategy --scope read --scope generate --token-file $HOME/.artelvyn/agent.token
   ```
3. Register the MCP server, with absolute paths.

   **Claude Code**
   ```powershell
   claude mcp add artelvyn -- C:/path/to/artelvyn/.venv/Scripts/artelvyn.exe mcp --project medieval-strategy --token-file C:/Users/you/.artelvyn/agent.token
   ```

   **Codex** (`~/.codex/config.toml`)
   ```toml
   [mcp_servers.artelvyn]
   command = "C:/path/to/artelvyn/.venv/Scripts/artelvyn.exe"
   args = ["mcp", "--project", "medieval-strategy", "--token-file", "C:/Users/you/.artelvyn/agent.token"]
   ```

   On macOS and Linux the executable is `.venv/bin/artelvyn`.
4. Copy [AGENTS.md](AGENTS.md) into your game repository next to `artelvyn.json`. Claude Code and Codex both read it for the job and export rules.
5. Ask: *"Use Artelvyn to make a mossy boulder prop in the forest style, then show me the preview."*

The MCP server has 32 tools, including `list_capabilities`, `pixel_art_guide`, `preview_painted_sprite`, `list_artcraft_commands`, `inspect_style_profile`, `validate_asset_specification`, `submit_job`, `submit_batch`, `get_job_status`, `preview_asset`, `compare_assets`, `list_project_assets` and `plan_export`. `review_asset` and `apply_export` work only with a token that has those scopes.

**Why tokens?** The API listens only on `127.0.0.1`, but other programs and web pages on the same machine can still reach it. Tokens are limited to one project and a set of actions, so an agent cannot approve or export unless you allow it. The desktop Studio handles its own token for you.

## Engine export

| Engine | What you get |
|---|---|
| **Unity** | Sprites, sheets, meshes and materials, imported by the editor package in [integrations/unity](integrations/unity) |
| **Godot 4** | `SpriteFrames`, `TileSet` and `ORMMaterial3D` resources written next to the assets |
| **Unreal Engine 5** | A plugin in [integrations/unreal/Artelvyn](integrations/unreal/Artelvyn) that imports `artelvyn-manifest.json` with pixel-art texture settings |
| **Standard** | PNG, GLB, `.blend` and JSON manifests for any other engine |

Exports are planned first. If a file in your game folder changed since the last export, Artelvyn stops and asks instead of overwriting it.

## Documentation

- [User guide](docs/guide.md): every workflow, step by step
- [Architecture](docs/architecture.md): how the queue, registry and providers fit together
- [Remote GPU workers](docs/remote-workers.md): run model jobs on another machine over SSH
- [TripoSR setup](docs/triposr.md) and [Windows installer](docs/windows-installer.md)
- [Roadmap](docs/roadmap.md) and [verification record](docs/verification.md)
- [Agent instructions](AGENTS.md), [contributing](CONTRIBUTING.md) and [security policy](SECURITY.md)

## License

- **Artelvyn core, Unity and Unreal integrations:** [Apache-2.0](LICENSE)
- **Blender-side scripts** in `src/artelvyn/resources`: [GPL-3.0-or-later](src/artelvyn/resources/GPL-3.0-or-later.txt), because they run inside Blender
- **Bundled 3D viewer:** MIT and BSD-3-Clause, listed in [the notices](src/artelvyn/web/vendor-licenses/NOTICE.txt)

Assets you generate are yours. If you use a third-party model, its license (for example SDXL's CreativeML Open RAIL++-M) applies to that model's output, and Artelvyn records it in each asset's manifest.
