# Artelvyn user guide

This guide covers every workflow in detail. Start with the [README](../README.md) for an overview.

Generate and review game assets locally, from pixel sprites and animation sheets to editable Blender scenes and tileable environments. The Windows desktop Studio, browser Studio, CLI, REST API, Python client, and project-scoped MCP server use one job queue and one revision registry. Unity and Godot can import engine-specific exports.

## Start with the watchtower

1. Install the core and the agent interface. Python 3.12 and `uv` are required for these commands. Blender 5.2.3 LTS is the tested renderer. `doctor` reports its executable and the detected GPU.

   ```powershell
   uv sync --locked --all-extras
   uv run artelvyn doctor --json
   ```

2. Register a game project and import its first style. The examples use a disposable project folder and an output alias under `Assets`. Use the same project ID in your config, style, and asset spec.

   ```powershell
   New-Item -ItemType Directory -Force .validation/demo-game | Out-Null
   uv run artelvyn project init --root .validation/demo-game --project medieval-strategy --destination Assets/Artelvyn
   uv run artelvyn style import --file examples/style.json
   ```

3. Start the service in one terminal. In another, submit and wait for the tower. The service binds to `127.0.0.1:8770` and starts an exclusive worker. Use `--home` or `ARTELVYN_HOME` to choose another local registry.

   ```powershell
   uv run artelvyn serve
   ```

   ```powershell
   $job = uv run artelvyn job submit --file examples/watchtower.json --json | ConvertFrom-Json
   uv run artelvyn job wait $job.job_id
   $result = uv run artelvyn job result $job.job_id --json | ConvertFrom-Json
   $result.manifest.qa
   ```

4. Approve the candidate once you have reviewed it. Apply exports by the exact plan digest. If the destination contains different bytes, the apply step returns a conflict.

   ```powershell
   $digest = $result.manifest_digest
   uv run artelvyn asset review --project medieval-strategy --manifest $digest --decision approved
   $export = uv run artelvyn export plan --project medieval-strategy --manifest $digest --json | ConvertFrom-Json
   uv run artelvyn export apply --project medieval-strategy --manifest $digest --plan $export.digest
   ```

## Open the Windows desktop Studio

1. On Windows 10 or 11 x64, run the Artelvyn setup executable and open **Artelvyn** from Start. Setup includes Python, the desktop app, the CLI, and MCP. Windows uses the Microsoft Edge WebView2 Evergreen Runtime. [Windows setup and build instructions](windows-installer.md) · [WebView2 Runtime](https://developer.microsoft.com/en-us/microsoft-edge/webview2/)

   From a source checkout, run `uv sync --locked --extra desktop` followed by `uv run --extra desktop artelvyn desktop`.

2. Choose **Project → Open Game Folder**. Studio reads the folder's `artelvyn.json` or creates one with a project ID based on the folder name and a `generated/artelvyn` output destination. For a project without styles, create and save the first profile in **Style profiles**. To switch between registered projects, use the **Project** list in the sidebar.
3. Build a draft in **Create asset**. **Save JSON** downloads the current draft, including unapplied edits in **Specification JSON**. **Load JSON** restores a draft for the selected project.
4. Close the window to stop the loopback API and managed worker. Interrupted jobs return to the queue and resume when a worker runs again. The desktop Studio uses the same port and registry as `artelvyn serve`. Stop that service before launching the desktop Studio for the same registry, or use its browser Studio.

## Use the browser studio

1. With `artelvyn serve` running, create a project grant for the actions you want to perform. Keep the grant file outside version control.

   ```powershell
   uv run artelvyn project grant --project medieval-strategy --scope read --scope generate --scope reference.write --scope style.write --scope review --scope export.plan --scope export.apply --token-file .validation/studio.token
   uv run artelvyn ui
   ```

2. Paste the grant into the studio's connection form. You can validate a spec, watch the queue, compare image artifacts, review an exact revision, and apply its export plan. Select a GLB in the artifact picker to orbit the model and play embedded clips. The 3D viewer runs locally on WebGL, and the session holds the token in memory until you disconnect or reload.
3. Open **Style profiles** to inspect the current style or save a new version through the `style.write` grant. A version already used by jobs stays available at its original ID and version.

## Compose an asset batch

1. Add a spec with **Create asset → Add to batch** or load [effect-batch.json](../examples/effect-batch.json) in **Batch workflows**. The example uses the `medieval-strategy` project and the `medieval` style from the quickstart.
2. Select a card and choose its prerequisites under **Runs after**. The graph shows execution stages. Each job still declares its own input revisions and approval requirements.
3. Choose **Validate batch** to resolve specs and inspect their workflow versions. **Queue batch** submits the jobs and tracks their states. Choose **View job** for events and results. **Save batch JSON** preserves the current request ID. Queueing the same saved batch again recovers the original run. Choose **Prepare another run** once the jobs finish to assign a new ID.
4. Use the same definition from a terminal or an MCP client. MCP exposes `validate_batch`, `submit_batch`, and `get_batch_status` for the bound project. [Batch schema](../schemas/batch-spec.schema.json)

   ```powershell
   uv run artelvyn job validate-batch --file examples/effect-batch.json
   uv run artelvyn job batch --file examples/effect-batch.json
   uv run artelvyn job batch-status 34fafa93-7ff7-41f9-8545-e5b4b76bcdb0 --project medieval-strategy
   ```

## Generate a pixel sprite

1. Install [ComfyUI v0.47.5](https://github.com/Comfy-Org/ComfyUI/tree/v0.47.5) in a separate environment with a Windows CUDA build compatible with the GPU. Use a dedicated loopback instance and core nodes. On the RTX 5060, check actual CUDA execution before starting ComfyUI.

   ```powershell
   & C:/Tools/ComfyUI/.venv/Scripts/python.exe -c "import torch; print(torch.cuda.get_device_name(0)); print(torch.arange(4,device='cuda').square().sum().item())"
   & C:/Tools/ComfyUI/.venv/Scripts/python.exe C:/Tools/ComfyUI/main.py --listen 127.0.0.1 --port 8188 --disable-all-custom-nodes --offline --reserve-vram 0.8 --lowvram
   ```

2. Put the checkpoint and LoRA named in [settings.json](../examples/settings.json) into the ComfyUI model root under `checkpoints` and `loras`. Match the listed SHA-256 values. Save an adjusted copy as `settings.json` in the registry directory from `artelvyn doctor`, then restart the studio. Review the model terms before marking each model eligible for commercial export. The setting controls admission of future runs and the exact decision is retained in their manifests.
3. Submit `examples/orc-infantry.json` using the same CLI commands as the tower. A render produces the raw PNG, a 64×64 palette-locked RGBA candidate, an enlarged preview, and the parameterized graph. For an image-conditioned run, register a PNG with `artelvyn reference add` and set `generation.init_image` to its project reference ID.
4. Add [the Unity Editor package](../integrations/unity) through Package Manager **Add package from disk**. Select the exported `artelvyn-manifest.json` in Unity and choose **Assets → Artelvyn → Import Selected Manifest**. Unity applies point filtering, alpha, PPU, stable sprite IDs, and the coordinate-corrected pivot. Use the GLB in a renderer or engine glTF importer and `.blend` for scene edits.

For an existing PNG, use the `pixel-restore` recipe with `generation.init_image` set to a registered reference ID. It runs the identical CPU processing and review path without loading an inference model. A chosen region from a sheet can be selected with `geometry.source_crop`, using `[x, y, width, height]` in source pixels. If the PNG comes from another studio job, pin that revision in `depends_on` to carry its model rights into the new manifest.

Set `output.editable` to `openraster` or enable **Include editable OpenRaster** in the browser form to include `sprite.ora`. It contains the processed sprite and a hidden source layer. Krita can open it, and `artelvyn reference add` can register its merged preview for another job.

`pwsh -File scripts/Resume-ValidationModels.ps1 -ModelRoot <model-directory>` downloads those two pinned weights, reuses partial files, and checks both hashes. It requires roughly 7 GB for finished weights plus staging and requires network access during setup only.

## Generate a pose from a character master

1. Approve a pixel sprite to use as the master. Keep its canvas, facing, projection, pivot, ground anchor and PPU when requesting a new pose.
2. Configure the optional `sdxl-pose` recipe in [settings.json](../examples/settings.json). Add `-IncludePose` to the download command to install the pinned 2.5 GB ControlNet weight under `controlnet`. Restart the dedicated ComfyUI and Artelvyn processes after updating their model paths and settings. [ControlNet model card](https://huggingface.co/xinsir/controlnet-openpose-sdxl-1.0/tree/86d911d2a502fcf1cbfa54b22d9f0763eaa0261d)
3. Render the example guide or use your own registered OpenPose-format PNG at the exact generation resolution. The guide JSON uses normalized coordinates from the top left and supports omitted joints. [Pose guide schema](../schemas/pose-guide.schema.json)

   ```powershell
   artelvyn pose render --file examples/orc-step-guide.json --png orc-step-guide.png
   artelvyn reference add --project medieval-strategy --reference-id orc-step-guide --file orc-step-guide.png --rights "Original pose guide"
   ```

4. Update the character revision in [the pose spec](../examples/orc-step-pose.json), then validate and submit it. Compare each result with the master and guide before approval. Higher `denoise` lets the pose change more and can change equipment or proportions. The manifest pins the master image, guide and model digests.

## Agent setup

Grant only the operations the agent needs. A read/generate grant can inspect assets and submit/cancel jobs. Review and export grants are separate. Keep the token file outside game Git history.

```powershell
uv run artelvyn project grant --project medieval-strategy --scope read --scope generate --token-file .validation/demo-mcp.token
```

Register a stdio server in the agent with the full path to `.venv/Scripts/artelvyn.exe`, arguments `mcp --project medieval-strategy --token-file <absolute-token-file>`, and any `--home`/`--port` options before `mcp`. Keep `artelvyn serve` active. See [AGENTS.md](../AGENTS.md) for the job and export contracts. The Python SDK starts with `artelvyn.client.ArtelvynClient`.

Search reviewed inputs with `list_project_assets`, then confirm the immutable digest using `inspect_asset_revision`. Use `list_project_references` and `preview_reference` for registered inputs and `list_recent_jobs` to find work already in the queue. The CLI equivalents for assets are `artelvyn asset list --project medieval-strategy --decision approved --query forest` and `artelvyn asset inspect forest-path-terrain --revision 1 --project medieval-strategy`.

Inspect style versions with `list_project_styles` and `inspect_style_profile`. With an explicit `style.write` grant, `create_style_profile` can register a new immutable version for the bound project.

`compare_assets` or `artelvyn asset compare` compares two still sprites by their manifest digests. Choose each image by artifact hash when a revision has multiple facing directions. It reports canvas and facing alignment, pivot differences, silhouette overlap, and the color match within shared foreground pixels. Use the visual previews to judge equipment and character identity.

## Reconstruct a 3D prop from an image

1. Install the optional [local TripoSR runtime](triposr.md) and configure it in the Studio home. This workflow uses an NVIDIA CUDA GPU.
2. Register a cutout PNG with transparent background pixels and record the source rights. In Studio, choose **Image to 3D**, select the reference, and set the reconstruction resolution and the longest side in meters. Choose a baked base-color texture, triangle budget, and surface cleanup when the project calls for them. CLI and MCP clients can use the [vertex-color spec](../examples/image-to-3d.json) or the [refined, textured spec](../examples/image-to-3d-refined.json).
3. Inspect the four-view preview and the interactive GLB. Select the editable Blender scene option to package the same mesh and its packed material for manual work. Approve the revision and export the self-contained `model.glb` through the normal export workflow. Textured revisions also export the embedded image as `base-color.png`. Export requires recorded commercial-use review for the input and the model.

The result is a static mesh. Single-image reconstruction estimates the hidden surfaces, and a tight triangle budget can change the silhouette. Inspect the exported GLB before integrating the mesh into a game.

### Start from text

To go from a prompt to a mesh, generate an SDXL `pixel-sprite` concept of the object on its key-color background and approve it. Then submit `image-to-3d` with `"concept": {"asset_id": "<concept>", "revision": 1}` in place of `reference_id`. Artelvyn cuts the full-resolution generation out of its background, reconstructs it with TripoSR, and records the concept's model licenses in the mesh provenance. Export requires the concept to stay approved.

## Retopologize and bake a PBR texture set

Submit a `mesh-refine` spec such as [lantern-retopology.json](../examples/lantern-retopology.json) against an approved static GLB, such as an image-to-3D result or a prop. Blender welds the source, rebuilds each separate part as quads with QuadriFlow within `target_faces`, and fills small gaps. Parts QuadriFlow can't handle fall back to a voxel shell reduced to the same budget.

- Set `symmetry` to `x` for mirrored topology. Set `preserve_sharp` and `sharp_angle_deg` to keep hard edges.
- To use your own topology, approve an artist-made low-poly GLB and pass it as `low`. Its UVs are kept, and only the bake runs.
- Cycles bakes base color, tangent-space normal and ambient occlusion from the source onto the new UVs. Roughness and metallic come through a lighting-free emission pass.
- The GLB packs occlusion, roughness and metallic into one `orm.png`. It also includes tangents, the separate maps, a four-view preview, and `source/refined.blend` with the source and result for hand edits.

QA reports the triangle and quad counts and the surface deviation as a share of the bounding diagonal. It also reports any open edges and fails a bake that leaves UV texels empty.

## Assemble an animation from reviewed frames

1. Publish and approve a character master and each frame as a pixel sprite in the same project. Use the same canvas, pivot, PPU, and facing across frames.
2. Set their asset IDs and revisions in [the example animation spec](../examples/orc-idle-animation.json). Submit it with `artelvyn job submit --file examples/orc-idle-animation.json`. Frame timing uses milliseconds. Events occur at the start of their frame.
3. Review and export the animation revision. `animation.png` is a transparent sprite sheet. `animation.json` holds timing, loop, event, and source data for playback in other tools. [Animation sheet schema](../schemas/animation-sheet.schema.json)
4. In Unity, import the exported manifest via **Assets → Artelvyn → Import Selected Manifest**. The importer creates named sprite slices and `animation.anim` beside the sheet, with the frame durations and loop setting from the spec. Add the clip to an Animator Controller and put its `Animator` on the same GameObject as the `SpriteRenderer`. To handle frame markers, add a component with `public void OnArtelvynEvent(string marker)` on that GameObject. [Unity Animation Events](https://docs.unity3d.com/6000.6/Documentation/Manual/AnimationEventsOnImportedClips.html)

Use the `animation-preview.png` artifact to review playback before exporting. It uses animated PNG when there are multiple frames. The manifest can flag jumps in silhouette or height, including at the loop seam.

Use [soldier-walk-sprites.json](../examples/soldier-walk-sprites.json) to render a sprite sheet directly from an approved Blender rig or retargeted rig. Choose a clip and facing already in the rig. Each frame uses the rig's geometry, equipment, material colors, fixed camera, pivot and PPU. The sheet preserves the source clip's duration and accepts frame markers.

In Studio, choose **Animation from rig** to select an approved rig revision and set the motion, facing, frame count, and loop. Use **Specification JSON** to add frame markers. New rig-rendered clips also include `attachments.json`. It records the projected positions in native frame pixels at each displayed frame start, with X measured from the left and Y from the top. [Attachment track schema](../schemas/animation-attachments.schema.json)

## Import an authored animation atlas

1. Export a PNG sheet and its JSON metadata from Aseprite or LibreSprite. Use an unrotated sheet. Both JSON array and hash formats are accepted. [Aseprite CLI reference](https://aseprite.org/docs/cli/)

   ```powershell
   aseprite -b --list-tags walk.aseprite --trim --format json-array --sheet walk.png --data walk.json
   uv run artelvyn reference add --project medieval-strategy --reference-id authored-walk --file walk.png --rights "Original project artwork"
   ```

2. Create a spec from the JSON, then submit it through the normal queue. `--tag` selects a named range and follows its playback direction. Omit `--tag` to import the frames in export order. Use `--no-loop` for one-shot playback.

   ```powershell
   uv run artelvyn spec from-aseprite --file walk.json --project medieval-strategy --asset-id authored-walk --name "Authored walk" --style medieval --reference-id authored-walk --tag Walk --target godot --json | Set-Content -Encoding utf8 authored-walk.json
   uv run artelvyn job submit --file authored-walk.json
   ```

3. Review the result before export. Artelvyn fits trimmed cels back onto their original canvas and preserves the authored pixels and millisecond timing. Use `--pivot X Y` to set a common ground pivot and `--pixels-per-unit` to match the project's scale.

## Build an editable character rig

1. Submit [rigged-soldier.json](../examples/rigged-soldier.json) with Blender configured. The workflow produces a skinned `character.glb`, an editable `character.blend`, and transparent directional sprites.
2. Open the Blender scene and select the `idle` or `walk` action in the Action Editor. The GLB contains both animated clips. `rig.json` lists the joints, clip durations, and loop intent for the importing engine. [Blender's glTF animation reference](https://docs.blender.org/manual/en/5.2/addons/scene_gltf2.html)
3. Use `geometry.pose_guides` to sample a clip from a fixed camera view. The example exports four joint guides per clip and records their sampling times in `rig.json`. Render a guide with `artelvyn pose render`, register the result, and use the approved rig revision as the pose spec's `character`. Copy the selected directional sprite's dimensions, pixels per unit, and pivot from its manifest. Use that pivot for both `geometry.pivot` and `geometry.anchor` and match the guide's `facing` direction.
4. Use [the retargeting spec](../examples/retarget-soldier-motion.json) to transfer selected clips between two approved Artelvyn humanoid template rigs. The recipient keeps its proportions and art style. `sample_fps` controls the baked clip, and `rig.json` records the output timing and guides when requested.

Use [soldier-motion-library.json](../examples/soldier-motion-library.json) to generate all ten motions. Idle, walk and run default to looped playback. Attack, hurt, death, jump, block, cast and shoot default to playing once and holding the final sprite frame. Jump crouches, leaves the ground in place and lands in 833 ms. Block raises the left forearm across the face for 500 ms, which suits a hand-mounted shield. Cast gathers both hands, raises them and thrusts forward over 1 second. Shoot extends the left arm and draws the right hand to the cheek over 1 second, which suits a bow on the left hand. All of them except death return to the rest pose on their last frame. Set `loop` on the sprite clip spec to choose playback explicitly. The `geometry.clips` list also controls which actions appear in the Blender scene and GLB.

## Make a spellcaster with a fireball

1. Import [arcane-style.json](../examples/arcane-style.json). Its `wizard` faction palette sets the robe, beard, gold trim, skin, lining and staff colors in that order. The default palette adds fire swatches for effects.
2. Submit [wizard-rig.json](../examples/wizard-rig.json). Set `geometry.outfit` to `robed` for a long robe, mantle, wide sleeves, pointed hat and beard. Set `geometry.held` to `staff` to model a crystal staff into the right hand. The robe hem blends toward each thigh, so it swings with the stride. A held staff stays upright in every clip: casting plants it and throws with the left hand.
3. Approve the rig, then render [wizard-cast-sprites.json](../examples/wizard-cast-sprites.json). The `release-spell` marker names the frame where the left hand reaches forward, and `attachments.json` records that hand's position on every frame.
4. Generate [fireball.json](../examples/fireball.json) and [fire-burst.json](../examples/fire-burst.json). The fireball loops while flying east, and its pivot sits on the burning core. The burst is a one-shot impact with an `impact` event on its second frame.
5. In the engine, spawn the fireball at the left-hand attachment on the `release-spell` event, move it east, and play the burst where it hits.

## Draw with the ArtCraft apps

Artelvyn drives three ArtCraft apps headless through their own command-line tools:

| App | `geometry.app` | Good for |
|---|---|---|
| AniCraft | `anicraft` | 2D characters and creatures: shapes, paths, keyframes, shape and motion tweens, bones |
| EffectCraft | `effectcraft` | Effects: shape layers, keyframed transforms, opacity and built-in effects |
| VectorCraft | `vectorcraft` | Still art: icons, items, UI pieces |

An `artcraft-render` spec gives the canvas size, the frame count and `steps`: the app's own engine commands, run in order on a new document. Artelvyn creates the document, renders the frames to PNG and stores the source document as a `scene` artifact. With `pixel_px`, each frame is snapped to the style palette, scaled down by majority vote so flat fills stay flat, and outlined as the style says. Leave `pixel_px` out to keep the app's full-color render.

Examples: [artcraft-slime.json](../examples/artcraft-slime.json) (AniCraft squash tween), [artcraft-arcane-burst.json](../examples/artcraft-arcane-burst.json) (EffectCraft keyframes), [artcraft-potion.json](../examples/artcraft-potion.json) (VectorCraft icon).

Agents call `list_artcraft_commands` with the app and a filter such as `draw`, `tween`, `bone` or `addKey` to see each command's parameters. Steps are limited to drawing, animation and styling commands. Commands that open, save, import or export files, or that run plug-ins, scripts, macros or expressions, are refused during validation. So are parameters that name files. The apps run with their settings, caches and temporary files inside the job folder, and VectorCraft runs in safe mode.

Artelvyn finds the apps in `C:\Program Files\ArtCraft` or on `PATH`. To use another install, set `"artcraft": "D:/Apps/ArtCraft"` (the suite folder) in `settings.json`. `list_capabilities` reports each app as `configured` or `unavailable`.

## Make sound effects with SoundCraft

A `sound-effect` spec plays SoundCraft's built-in instruments and effects and bounces the result. Its `steps` are SoundCraft engine commands run on a new session:

1. `track.new` with `kind: instrument` and a built-in instrument: `subtractive_synth` (two oscillators, filter, envelopes, glide) or `drum_synth` (kick 36, snare 38, hats 42 and 46, toms, cymbal).
2. `mix.instrument` to set the instrument's parameters.
3. `midi.new_clip`, then `midi.note_add` for each note. Write `"$2.clip"` to use the clip id that step 2 returned. MIDI time runs at 960 ticks per quarter note at 120 BPM, so 1,920 ticks is one second.
4. `mix.insert` for effects such as `room_reverb`, `plate_reverb`, `chorus`, `saturator`, `lofi` or `pitch_shifter`, and `automation` commands for sweeps.

Artelvyn bounces `seconds` of the mix, resamples to `sample_rate`, folds to `mono` unless `channels` is `stereo`, removes DC offset, trims the silent tail, fades the last 6 ms, and normalizes the peak to `peak_dbfs` (−1 dBFS by default). The result is `sound.wav` (16-bit PCM), `sound.json` with duration, peak, RMS and onset, `waveform.png` for review, and the `.scraft` session as a `scene` artifact. QA fails a silent bounce, and warns about clipping before normalization, a start later than 120 ms, or a loop seam that clicks.

`list_artcraft_commands` with `app: soundcraft` lists the allowed commands. With `contains: synth`, `reverb` or another name, it also lists the matching built-in instruments and effects with every parameter's range. Only built-in plug-ins play: `clap:`, `vst3:` and `au:` ids are refused, as are commands that import, record or bounce files. Examples: [sfx-coin.json](../examples/sfx-coin.json), [sfx-spell-cast.json](../examples/sfx-spell-cast.json), [sfx-impact.json](../examples/sfx-impact.json).

Unity and Godot import the exported WAV as an audio clip. The Unreal plug-in imports it as a `SoundWave` named `SFX_sound`.

## Paint pixel art directly

The README's hooded mage is a `painted-sprite`: pure 2D pixel art with no model or renderer. Its spec, [hooded-mage-cast.json](../examples/hooded-mage-cast.json), has four parts:

1. `legend`: one printable character per palette color. `.` is transparent.
2. `layers`: named pixel grids, one string per row, placed at `x` and `y`.
3. `frames`: each lists layers back to front, with `dx`/`dy` offsets and `swap` recolors such as a crystal that flares, plus timing and events like `release-spell`.
4. `outline`: an optional legend key drawn around the figure. Layers with `"outlined": false`, such as ground shadows, wisps and sparks, stay soft: those placed before the first outlined layer draw behind the figure, the rest in front.

Agents should call `pixel_art_guide` first: it covers silhouette, light direction, hue-shifted tones, faces, held items, dithering and animation timing. While painting, `preview_painted_sprite` renders the spec at once, without a job, so the agent can look at the sprite and fix it before `submit_job`.

Every legend color must be in the style palette. [scripts/paint_hooded_mage.py](../scripts/paint_hooded_mage.py) shows how the example was authored. An agent can also write the rows directly.

For a Blender-rendered hooded caster, submit [shadow-mage-rig.json](../examples/shadow-mage-rig.json) with `outfit: hooded` and `offhand: orb`. The hood shades the face and adds glowing eyes, the staff crystal glows, and the orb rides on the raised left palm in idle and walk. The cast clip throws from that hand. Pair it with [void-bolt.json](../examples/void-bolt.json), the `fireball` pattern with green and violet swatches.

Rig jobs refuse any clip that bends an elbow or knee against the joint, so poses written by an agent cannot produce reversed limbs. Blender sprites are cleaned like hand-made pixel art: lone pixels and one-pixel specks are absorbed, and a style with `outline: selective` or `full` draws a one-pixel outline around the silhouette.

Directions name where the character faces on screen: `e` faces right, `w` faces left and `s` faces the viewer. Buildings and props follow the same rule.

## Render an authored rig animation

1. Register a GLB in the game project. Use a self-contained glTF 2.0 binary with one scene, one skin, named joints, triangle meshes, and joint transform animation. Supply your usage rights. Add `--commercial-use-reviewed` when you have reviewed the model's rights for commercial use. [glTF binary specification](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html#binary-gltf-layout) · [Rig registration schema](../schemas/rig-source.schema.json)

   ```powershell
   uv run artelvyn rig register --project medieval-strategy --rig-id manta --file manta.glb --rights "Original game artwork" --commercial-use-reviewed
   uv run artelvyn rig list --project medieval-strategy
   ```

2. Choose **Animation from GLB** in Studio or edit [authored-manta-swim.json](../examples/authored-manta-swim.json) with your registration ID and the animation index reported by `rig list`. MCP agents can discover the indices and joints with `list_registered_rigs`. Select the facing, frame count, frame size, padding, and loop behavior. Increase `frame_padding` if the action moves outside the view.
3. Set `attachments` to map equipment slots to specific joints in the incoming skeleton. The optional `endpoint` uses the head or tail of the imported Blender bone. The bundle contains the rendered sprite sheet, frame timing and markers, the mapped attachment track when requested, and the original GLB alongside them. Review the new asset revision before exporting it.

Registration supports GLBs up to 32 MiB, embedded PNG or JPEG textures, and clips up to 60 seconds. This workflow renders animations already present in the asset. Template motion transfer remains available through the humanoid retargeting workflow.

## Transfer motion between authored GLB rigs

1. Register the source and target GLBs with their usage rights. The source carries the animation. The target may contain an animation or just the bind pose. Both should use the same model-space facing and up direction.
2. In Studio, choose **Transfer GLB motion**, select both rigs and the source clip, and map the source joints to the target joints by name. **Match joint names** fills in the pairs it can match by side, body part and number, including Mixamo-style and `.L`/`_r` names. It leaves ambiguous joints for you. `artelvyn rig map --project medieval-strategy --source manta --target ray` and the MCP tool `suggest_joint_map` return the same suggestion. [Example spec](../examples/retarget-manta-to-ray.json)
3. Choose **In place** to keep the target root position. To carry root translation across, select a mapped root joint and set **Root motion scale**. Both mapped joints for root motion must be skeleton roots. Mapped ancestors must correspond across rigs, and helper joints can remain unmapped.
4. To keep feet planted or hands on a target across different proportions, add up to four `limbs` entries, or use **Add limb constraint** in Studio. Each entry names a mapped target foot or hand. Its parent and grandparent bend analytically so it follows the source joint's path relative to the skeleton root, scaled to the target limb length, and keeps its incoming orientation. `floor` keeps it at or above its bind-pose height. The knee or elbow stays on the side of the transferred pose.
5. Review the resulting sprite sheet and GLB before export. The target keeps its mesh and skeleton, and the baked action is also available in `source/character.blend`. `sample_fps` controls the density of baked rotations, and `frame_count` controls the number of sprite cels. The export checks both source and target rights.

## Equip an approved base sprite

Set the approved body, cape, and shield revisions in [soldier-equipment-composite.json](../examples/soldier-equipment-composite.json). Each layer uses the requested facing and must match the body's PPU. Offsets are in pixels, with positive X to the right and positive Y down. Artelvyn aligns pivots first, applies your offsets, and rejects placements that clip visible pixels. PNG output keeps the base sprite's pivot, and optional OpenRaster output retains each visible layer for editing. [Composite layout schema](../schemas/sprite-composite.schema.json)

Use [soldier-walk-equipped.json](../examples/soldier-walk-equipped.json) for an approved animation. Gear can be an approved still or animation with matching frame timing and loop settings. Match the base clip's facing and PPU. The zero-based `frames` map can override a layer's offset or hide it on a specific frame. The bundle includes the combined clip, the original body atlas, and separate gear atlases that use the same frame rectangles. [Animated equipment schema](../schemas/animation-composite.schema.json)

To follow a moving joint, use [soldier-walk-hand-attached.json](../examples/soldier-walk-hand-attached.json). Approve a rig-rendered base clip that includes `attachments.json`, and put the gear sprite's pivot at its grip or contact point. Choose **Animated equipment** in Studio to select approved revisions, add layers, and set their attachment points and offsets. Attachment points are `left-hand`, `right-hand`, `head`, `chest`, `hips`, `left-foot`, and `right-foot`. Each attachment translates the layer in pixel space. To turn rigid gear such as a sword or spear with the limb, add `"rotation": {"reference_frame": 0, "step_deg": 15}` to the layer, or check **Rotate with joint** in Studio. Draw the gear for the reference frame's pose. Artelvyn rotates it about its pivot by the joint's on-screen turn since that frame, snapped to `step_deg`, using nearest-neighbour sampling so no new colors appear. A frame within half a step of the reference stays unrotated. Use an animated gear atlas when the gear itself changes shape, and use frame overrides for visibility or final placement adjustments. Rig clips rendered before joint angles were recorded can be rendered again to produce them.

For Godot, instantiate `equipment.tscn` and call `play("default")` on its `AnimationPlayer`. A single player advances every layer. Toggle the individual `Layer_*` nodes to swap visibility without restarting playback. Unity's importer can create a sprite clip from the combined atlas, and its export bundle also includes the separate gear atlases. [Godot AnimationPlayer reference](https://docs.godotengine.org/en/4.6/classes/class_animationplayer.html)

## Create seamless terrain and a forest layout

1. Import [the forest style](../examples/forest-style.json), then generate and review [the terrain spec](../examples/forest-terrain.json). It produces all 16 corner combinations as a PNG atlas, a matching collision mask, and `terrain.json`. White in the mask marks blocked pixels. The tile codes use four bits in NW, NE, SE, SW order with `1` for the overlay surface. [Terrain schema](../schemas/terrain-sheet.schema.json)
2. Approve a watchtower or generate the [forest prop batch](../examples/forest-props.json) with `artelvyn job batch --file examples/forest-props.json`. The batch includes a pine, boulder, shrub, and fallen log with a GLB, Blender source, and directional sprites for each. Update the pinned revisions and texture paths in [the forest biome spec](../examples/forest-biome.json), then submit it. Artelvyn copies the approved textures, places the props at the requested scale and spacing, and checks a walkable route from one side to the other. `biome.json` stores row-major tiles, prop placements, and route cells. [Biome schema](../schemas/biome-layout.schema.json)
3. For Godot, set output target `godot`. Load a terrain export's `terrain.tres` into a `TileMapLayer`, or instantiate a biome export's `biome.tscn` to use the placed terrain, decorative props, and `Spawn` and `Goal` markers. Tile collision polygons follow the source mask. [Godot TileMapLayer reference](https://docs.godotengine.org/en/4.6/classes/class_tilemaplayer.html)
4. For Unity, set output target `unity` and import the asset's manifest. A terrain import creates Tile assets with sprite physics shapes. A biome import also creates `biome.prefab` with its tilemap, props, and route endpoints.

Set `geometry.layout` to vary the map's shape. The default `road` meanders west to east. `crossroads` adds a north-south road, `clearing` opens a wide area partway along the road, and `fork` splits the road around a central obstacle. Set each prop's `pattern` to control placement. `scatter` places props at random, `cluster` groups them around a few centers, and `edge` prefers cells beside the route boundary, such as trees along a road. Every layout keeps a walkable route from the west edge to the east edge.

## Generate a parallax background and pack it for export

1. Submit [forest-parallax.json](../examples/forest-parallax.json) with the forest style loaded. The CPU workflow renders an opaque sky and three transparent repeatable layers. Choose forest or city, day, dusk or night, and summer, autumn or winter. `parallax.json` stores the layer order, pixel dimensions and horizontal scroll speeds. [Parallax layout schema](../schemas/parallax-layout.schema.json)
2. In Godot, instantiate `parallax.tscn` and keep its PNGs alongside it. Each layer scrolls horizontally relative to `Camera2D`. Set the viewport's logical height or scale the scene to your game's composition. Increase each layer's `repeat_times` if you use an unusually wide logical viewport or zoom far out. [Godot Parallax2D reference](https://docs.godotengine.org/en/4.6/classes/class_parallax2d.html)
3. To publish the background with terrain and an effect in one export, submit [forest-asset-pack.json](../examples/forest-asset-pack.json) with the exact approved revisions. Set the ripple spec's output to `godot` when generating a revision for this example. Each member must be portable or use the pack's engine target. Review and export the pack as a single revision. `pack.json` indexes the original member manifests and digests, and each member retains its relative paths. [Asset pack schema](../schemas/asset-pack.schema.json)

## Lay out masonry on a shared grid

Submit [masonry-modules.json](../examples/masonry-modules.json) in a registered Godot project. The batch generates a straight wall, a 90° corner and an open gate. The pieces share a four-metre grid, and their `module.json` files list sockets and box colliders in metres with Y up. Instantiate each `module.tscn` and align its `Sockets` markers, rotating corner pieces as needed. The gate has separate piers and a lintel so its opening remains traversable. [Structure module schema](../schemas/structure-module.schema.json)

### Build palisades and village buildings

Submit [village-buildings.json](../examples/village-buildings.json) to generate a timber palisade section and gate, a thatched cottage, a longhouse and a stone storehouse. Palisade pieces use the same east and west sockets as masonry, so they share its grid alignment. Each building fills one grid cell and has a `door` socket on the cell's front edge, facing positive Z. `module.json` records the doorway's width and height in `opening_m`, and the colliders leave the doorway and the path to it clear. The Godot `module.tscn` exposes the door as a `Marker3D` under `Sockets`. [Structure module schema](../schemas/structure-module.schema.json)

### Generate watchtower states

Approve a procedural watchtower and pin its exact revision in [watchtower-states.json](../examples/watchtower-states.json). The batch renders a foundation, a scaffolded frame, a reinforced tower, a damaged tower, and ruins. The original footprint, palette, seed, material references, camera views and sprite pivots carry forward. Each state exports an editable Blender scene, a GLB, directional PNGs, and `tower-state.json`. These are visual states that your project can swap at the same position. [Tower state schema](../schemas/tower-state.schema.json)

### Animate a change between building states

Approve two views of a structure with the same canvas, pivot, PPU and facing, such as two watchtower states. Then submit a `structure-transition` from [watchtower-transitions.json](../examples/watchtower-transitions.json), or choose **Building transition** in Studio. There are three styles:

- `build-up` reveals the new state from the ground up with a scaffold line.
- `collapse` drops the old state into the ground behind a dust cloud drawn from the style palette.
- `dither` crossfades with an ordered pattern.

The first and last frames reproduce the approved states exactly, with `transition-start` and `transition-complete` markers. `hold_ms` lengthens both. Intermediate frames use only colors from the two states and the dust swatch. The output is an ordinary animation sheet, so the Godot scene and Unity importer work unchanged. Export requires both states to remain approved.

## Generate a sprite effect

Submit [forest-water-ripple.json](../examples/forest-water-ripple.json), or choose `sparkle`, `smoke`, or `falling-leaves`. The job produces individual RGBA frames, an animation sheet, timing and event metadata, and an animated preview. Set `output.target` to `godot` for a Godot animation scene or `unity` for the Unity import workflow.

## Generate a tileable PBR material

1. Submit [forest-stone-material.json](../examples/forest-stone-material.json) to generate a procedural stone material, or select the `wood`, `earth` or `metal` pattern. Set the repeat length and relief in metres. Use `output.target` set to `standard` for portable maps or `godot` for an additional material resource.
2. Export the reviewed material. Use sRGB for albedo and linear sampling for the other maps. `height.png` is 16-bit, the tangent-space normal uses positive Y, and `orm.png` stores occlusion in red, roughness in green, and metallic in blue. [Material schema](../schemas/material-maps.schema.json) [glTF material specification](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html#reference-material)
3. For Godot, assign `material.tres` to a mesh surface. `material.json` records the intended repeat length, which you can use when setting the surface UV scale. [Godot ORMMaterial3D](https://docs.godotengine.org/en/4.6/classes/class_ormmaterial3d.html)
4. Pin approved material revisions to the `stone`, `timber`, and `roof` slots in [forest-textured-tower.json](../examples/forest-textured-tower.json). The exported GLB embeds the bound albedo, normal and ORM maps, and the editable Blender file packs the source images.
5. In Unity's Built-in Render Pipeline or URP, import the material manifest with the Artelvyn menu. This creates a material, binds the base color and normal, and repacks the ORM data to metallic in red, occlusion in green, and smoothness in alpha. [Unity URP channel packing](https://docs.unity3d.com/6000.0/Documentation/Manual/urp/shaders-in-universalrp-channel-packed-texture.html)

## Train and register an SDXL LoRA

1. Create and review a dataset using [forest-dataset.json](../examples/forest-dataset.json). Pin approved asset revisions or registered images, record training rights per image, and reserve separate images for the `validation` split. Export the dataset to a local directory. [Dataset schema](../schemas/training-dataset.schema.json)
2. Install [sd-scripts v0.13.1](https://github.com/kohya-ss/sd-scripts/tree/88ff6b5391e89822d0463df8769591273d0d28b1) in a separate Python environment with working CUDA. Generate and check a local plan against your SDXL checkpoint, then start the trainer with that environment's Python.

   ```powershell
   artelvyn training plan --bundle <dataset-export> --checkpoint <sdxl-checkpoint> --run-directory <new-run-folder> --name forest-style
   artelvyn training verify --run-directory <new-run-folder>
   artelvyn training run --run-directory <new-run-folder> --trainer <sd-scripts-folder> --python <training-python>
   ```

3. Register the result with `artelvyn model register --run-directory <run-folder> --terms <recorded-terms>`.
4. Evaluate it with `artelvyn training evaluate --run-directory <run-folder> --recipe sdxl-pixel --sha256 <digest>`, with ComfyUI running. For each held-out validation caption and two seeds, Artelvyn generates an image with and without the LoRA. It scores each against the held-out image by OKLab color distribution and fit to the style palette. The LoRA passes when it scores closer than the base checkpoint in at least two thirds of samples, improves the mean score and produces no blank images. The report and images are saved in the run folder and the studio home.
5. Run `artelvyn model activate --recipe sdxl-pixel --sha256 <digest>` at the evaluated strength. Activation is refused without a passing report. `--without-evaluation` overrides this and records the waiver in the recipe history. Restart the studio to load the updated recipe. `artelvyn model rollback --recipe sdxl-pixel` restores the prior configuration for the next startup.

## Use your own ComfyUI graph

The `sdxl-pixel` and `sdxl-pose` recipes can run a graph you build in ComfyUI in place of the built-in one.

1. In ComfyUI, build the graph and save it with **Export (API)**. Replace each value Artelvyn should supply with a whole-value placeholder such as `"{{seed}}"`. Supported placeholders are `positive`, `negative`, `seed`, `width`, `height`, `steps`, `cfg`, `denoise`, `checkpoint`, `lora`, `lora_strength`, `reference`, `pose_guide`, `controlnet` and `pose_strength`. `positive`, `seed` and `checkpoint` are required.
2. Every model selector, such as `ckpt_name` or `lora_name`, must be a placeholder. The recipe's hash-checked weights then remain the only models a job can load. A recipe with an active LoRA needs a `lora` placeholder, and the pose recipe needs `pose_guide` and `controlnet`.
3. Run `artelvyn model graph --recipe sdxl-pixel --file my-graph.json --output-node <id>`, where the ID belongs to the graph's `PreviewImage` or `SaveImage` node. Artelvyn checks the links and placeholders, stores the graph by SHA-256 under `comfy-graphs/`, and records the hash in the recipe. Restart the studio to load it.
4. To run another model family, such as Flux or SD3, record each extra weight first, for example `artelvyn model weight --recipe sdxl-pixel --slot flux-unet --folder unet --name flux1-dev.safetensors --source <pinned-url> --terms <terms>`. Then use `"{{model.flux-unet}}"` in the graph. A graph needs `positive`, `seed`, and either `checkpoint` or a `model.<slot>` placeholder. Artelvyn hash-checks and records only the weights the graph uses.
5. Each job's manifest stores the filled graph and its template hash. A changed graph file is refused. `artelvyn model graph --recipe sdxl-pixel --clear` restores the built-in graph.

## Run GPU jobs on a second machine

A second Windows or Linux machine with an NVIDIA GPU can run the ComfyUI sprite and TripoSR steps while the studio keeps the registry, reviews and exports. The studio API stays on loopback; the GPU machine reaches it through an SSH forward. See [Remote GPU workers](remote-workers.md) for the lease and validation design.

1. On the studio, add `"remote": {"workflows": ["sdxl-pixel", "triposr-mesh"], "lease_s": 90}` to `settings.json` and restart `artelvyn serve`. The local worker now leaves those workflows for a remote worker.
2. Issue a worker credential. It can only call the remote worker endpoints and cannot be combined with other scopes.

   ```powershell
   artelvyn project grant --project medieval-strategy --scope worker --token-file worker.token
   ```

3. Copy the token to the GPU machine. Install Artelvyn there and configure the same ComfyUI recipe weights or TripoSR runtime in its own `settings.json`.
4. On the GPU machine, open the tunnel and start the worker:

   ```powershell
   ssh -N -L 8770:127.0.0.1:8770 studio-host
   ```

   ```powershell
   artelvyn --home D:\ArtelvynWorker worker remote --token-file worker.token --worker-id gpu-box --capability comfyui --capability triposr
   ```

The studio checks each upload against its SHA-256 digest, requires the reported ComfyUI version and weight hashes or TripoSR hashes to match its own pinned settings, and then runs the usual pixel processing, QA and publish steps. A worker that stops sending heartbeats loses its lease; the job returns to the queue once and fails on the second lapse. `artelvyn job cancel` reaches the worker at its next heartbeat.

## Export to Godot

1. Register the folder containing `project.godot`. Set `output.target` to `godot` in the asset spec and select a registered destination inside the project, such as `generated/artelvyn`.
2. Review and export the asset. After Godot imports the files, instantiate `sprite.tscn` for a still, `animation.tscn` for an animation, or a `tower-<direction>.tscn` for a tower view. Keep each scene beside its PNG. The tower GLB imports as a scene and its editable `.blend` lives under `source/`.
3. Call `play("default")` on the imported `AnimatedSprite2D`. Event markers are available through `get_meta("artelvyn_frame_events")`, keyed by zero-based frame index. Godot positions are in pixels, and the original PPU is available as `artelvyn_pixels_per_unit` metadata. [Godot SpriteFrames reference](https://docs.godotengine.org/en/4.6/classes/class_spriteframes.html)

## Export to Unreal Engine

The Unreal importer is a beta editor plugin for Unreal Engine 5. It hasn't been run inside the Unreal Editor yet.

1. Copy [integrations/unreal/Artelvyn](../integrations/unreal/Artelvyn) to your project's `Plugins` folder and enable **Artelvyn Importer**. It needs the Python Editor Script, Editor Scripting Utilities and Interchange plugins.
2. Register the folder containing the `.uproject` file. Add a destination outside `Content`, such as `ArtelvynExports`, so the editor doesn't auto-import raw files. Set `output.target` to `unreal`, then review and export the asset.
3. Choose **Tools > Import Artelvyn exports**. The plugin checks each file against its manifest digest and imports the export under `/Game/Artelvyn/<asset-id>`. Manifests that haven't changed are skipped.

Imported assets get these settings:

- Sprites, sprite sheets, terrain atlases and collision masks use nearest filtering, no mipmaps, uncompressed color and the `Pixels2D` texture group.
- Normal, height, roughness, metallic, occlusion and ORM maps are linear.
- glTF models import through Interchange.
- Each asset records its role, digest, pivot and pixels per unit as metadata tags. Sprite sheets also carry their frame rectangles, timing and events in `Artelvyn.Frames` for a Paper2D flipbook or game code.

## Development status

See [Roadmap](roadmap.md) for progress across the full plan and [Contributing](../CONTRIBUTING.md) to work on the source.

```powershell
uv run pytest -q
uv run artelvyn spec schemas --directory schemas
uv run python scripts/smoke_mcp.py --scratch .validation/mcp
```

See [Verification](verification.md) for the hardware results and open release gates, and [Architecture](architecture.md) for the implementation contracts.

The core and the Unity and Unreal importers are Apache-2.0. The Blender-side scripts under `src/artelvyn/resources` are GPL-3.0-or-later. The bundled browser viewer includes components under Apache-2.0, MIT, and BSD-3-Clause. ComfyUI, Blender, models, and game assets have their own terms. Model weights are installed separately. [Browser viewer notices](../src/artelvyn/web/vendor-licenses/NOTICE.txt)
