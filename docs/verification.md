# Verification checkpoint

## Artelvyn release identity

The renamed Python package and CLI passed the regression suite and regenerated all 20 schemas. The MCP smoke test discovered 28 tools, completed an eight-view Blender watchtower, and exported the reviewed artifacts with the new manifest filename. The x64 validation installer passed the installed CLI, hidden WebView2 desktop, asset export, and uninstall checks using the Artelvyn name. The manually triggered GitHub Actions packaging workflow is included in the source distribution.

## Verified on Windows

| Boundary | Evidence |
|---|---|
| Studio | Regression tests cover typed requests, style locks, scoped REST jobs and asset lookup, batch dependencies, reviews, license gating and inheritance, export conflicts, pixel processing, and the managed worker lease. |
| MCP | The official stdio client discovered 25 tools. It submitted a watchtower, recovered an exact revision by ID and search, compared immutable sprite artifacts, previewed both a reference and an artifact, and exercised project, style, and review restrictions. |
| Blender | Blender 5.2.3 LTS built an editable scene, GLB, and eight transparent 96×96 directions. The scene has 988 triangles. The latest MCP smoke verified a common projected ground pivot across all eight views. |
| GLB | Khronos glTF Validator reported zero errors and zero warnings for the watchtower. Its informational notices identify UV attributes on untextured meshes. |
| Unity | Unity 6000.6.12f1 compiled the package and imported eight tower views and the selected orc. The orc imported with point filtering, 64 PPU, and Unity pivot `(32, 1)` in pixels. Reimport preserved the texture GUID and the sprite's actual local file ID. |
| CUDA | PyTorch 2.10.0+cu128 exposes `sm_120` and returned `14` for a CUDA tensor sum-of-squares test on the RTX 5060 Laptop GPU. ComfyUI 0.47.5 reached CUDA initialization with asynchronous offload and a low-VRAM profile. |
| Local GPU inference | SHA-256-verified SDXL Base 1.0 and Pixel Art XL generated actual images through ComfyUI over MCP. A 768×768, 24-step low-VRAM run took 35.5 seconds cold. Ten uncached warm runs of the revised prompt recorded 12.01 seconds median, 12.39 seconds p95, 6,988 MiB peak device VRAM, and 2,907 MiB peak sampled process-tree RSS. The benchmark establishes throughput for that graph. |
| Sprite selection | The first generated image was a turnaround sheet. A regression check now rejects three or more substantial figures in a single-view sprite and flags ambiguous pairs or a mostly opaque background for review. A chosen right-facing profile from the GPU output was cropped and resampled through MCP into an approved 64×64 technical fixture with the original manifest reference and both model license records. |
| Restart and packaging | The managed worker stopped after its supervisor exited and released the queue lease. The `0.1.0` wheel installs into a fresh environment with the MCP extra and includes the browser files, Blender scripts, and separate core and Blender licenses. |

## Local image-to-3D

A queued TripoSR job reconstructed an original transparent lantern illustration on the RTX 5060 Laptop GPU with PyTorch 2.10.0+cu128. The worker verified the source archive, weights, and model configurations before offline inference. At reconstruction resolution 128, the job produced 14,109 vertices, 28,210 triangles, and a four-view preview. PyTorch reported 1.90 GiB peak tensor allocation.

The scoped REST flow pinned the registered input, returned the same job for a retry, denied a review from a generation-only grant, and applied the export after approval. Edge registered a reference with rights evidence, submitted a separate job from the Studio form, and opened its PNG and interactive GLB. An official MCP stdio client submitted a third job and read its completed manifest and artifact digests. Khronos glTF Validator returned zero errors, warnings, and hints. Blender 5.2.3 and Godot 4.6.3 both loaded the exported GLB with the vertex colors, triangle count, and 1.2-meter height preserved.

With the optional texture and triangle budget enabled, the same reference went from 28,210 to 4,000 triangles at resolution 128. The approved export included a self-contained GLB and a byte-identical copy of its embedded 512×512 base-color PNG. Khronos reported zero errors, warnings, or hints. Blender and Godot verified the indexed triangles, UVs, base-color material, and 1.2-meter height. Edge submitted the options through the Studio form and opened both the texture and textured GLB.

The optional cleanup pass adjusted 1,085 vertices on the 4,000-triangle lantern. After welding coincident UV seam positions for analysis, both meshes were watertight. The median angle between adjacent faces went from 16.9° to 13.0°, and the matched Blender renders showed a modest reduction in surface ripples. The final GLB passed Khronos validation and Godot's glTF loader. The exported Blender scene reopened in a directory containing only the `.blend` file, with an editable mesh, metric units, UVs, and its packed 512×512 material image. A second check exercised Blender packaging with vertex colors. Edge submitted both new options and exposed the scene download.

## Remote GPU workers

Regression tests run a fake remote worker end to end through FastAPI's TestClient against the real lease endpoints. A routed sprite job stayed queued for the local worker, ran on the remote worker, and published a manifest whose graph, weight list and licenses came from the studio's pinned recipe rather than the worker's report. A worker-scoped grant was refused library, job and review routes and a grant for another project.

The lease tests expired a claim, returned the job to the queue, refused the stale worker's heartbeat and upload, and failed the job with `REMOTE_LEASE_EXPIRED` after a second lapse. The local worker's poll also swept a lapsed lease. A cancellation reached the worker through its heartbeat and ended the job as cancelled.

Upload checks rejected bytes that did not match their declared digest, a completion naming an output that was never uploaded, a staged output altered on disk after upload, a ComfyUI result whose checkpoint hash differed from the recipe, and a TripoSR report with an unpinned runner hash. The remote CLI refused non-loopback studio URLs. This has not yet run across two physical machines.

## Windows desktop Studio

The per-user x64 setup installed into a clean path containing spaces on Windows 11. It bundled CPython 3.13.17 and the locked desktop and MCP dependencies. The validation setup created the correct Start Menu shortcut and Windows uninstall registration. It rejected a nonempty destination, a path that would exceed Windows path limits, and an attempt to install over its existing registration.

The installed command generated, reviewed, and exported a CPU sprite effect. The installed runtime passed the hidden WebView2 smoke flow with project setup, draft download, preview, approval, export, and clean shutdown. Uninstall refused to proceed while a runtime file was locked. Once the lock was released, uninstall removed the tracked application files, shortcut, and registry entry. The test confirmed that the project export, Studio database, and an unrelated file remained accessible.

The WebView2 runtime opened Studio with an empty registry. The native menu callback created an `artelvyn.json` in a new game folder and opened the style editor. Opening a second project preserved its existing configuration and the active draft. The check supplied the folder selections and download path through fixtures. WebView2 saved the draft JSON, submitted a CPU sprite effect, displayed its PNG preview, approved the revision, and applied its export plan. Closing the window removed the browser profile, released the service port, and stopped the owned worker. Regression tests confirm that an interrupted job returns to the queue and an explicitly cancelled job stays cancelled. Edge also saved a draft with unapplied JSON edits and reopened it in the browser form.

## Batch workflow authoring

Edge built a three-asset graph, rejected a cycle, preserved an edge when its prerequisite was renamed, and saved and reopened the batch JSON. Server validation reported the execution order without creating jobs. All three effects completed, and requeueing the saved file returned the original job IDs. The mobile check confirmed that a read-only project grant could open the graph with generation controls disabled.

The MCP smoke discovered 27 tools. It resolved the sample effect batch, confirmed that preflight left it unqueued, submitted it, and read both successful job states through the project-scoped batch status tool.

## Authored rig animation

Blender rendered two clips from an original four-joint manta rig with a 1,000 ms swim cycle and a 750 ms one-shot turn. They kept the same orthographic pivot and PPU. A fin joint mapped to an equipment slot drove the tag's position through all eight swim frames. Reopening the preserved GLB in Godot showed the four original joints and both source actions. Both sprite scenes played with their specified loop settings and frame markers. The original GLB passed Khronos validation with zero errors or warnings, and unreviewed source rights blocked export. Edge selected the registered rig and named action from Studio and queued a real Blender render with a mapped joint. The registry migration test retained existing projects while adding the rig catalog.

Blender transferred the manta turn to a five-joint target with distinct names, proportions and an unmapped helper. Comparing source and exported target poses at five points in the clip confirmed the mapped rotations, the preserved target size and helper rest transform, and the expected root displacement at 1.25× scale. The editable Blender action and both exports retained 750 ms timing. Khronos validation found zero errors and warnings on both GLBs. Godot also played their sprite scenes, exposed the frame marker and measured root motion only on the translated variant. Edge created the joint map, chose the root-motion scale and submitted the retarget through Studio. The original template-humanoid retarget smoke continued to pass.

## Animation and public repository checks

The animation fixture exported a three-frame sheet with pinned character and source revisions and a separate millisecond timing and event record. Two Unity batch imports kept the same three local file IDs and converted top-left sheet coordinates to the expected Unity rectangles. A separate batch import preserved the earlier orc sprite's local file ID.

Unity 6000.6.12f1 imported a 400 ms looping clip, a 251 ms non-looping clip, and a 1 ms single-frame clip. An Animator driven by Unity Playables sampled the intended sprite at the end of each frame interval. The saved clips had the expected lengths, loop settings, and event timestamps and payloads, including two markers at the same frame start. Reimport preserved each clip's byte contents and GUID. The importer rejected an invalid timeline and preserved a pre-existing clip at the output path.

The APNG preview test compared decoded RGBA frames with their source sheet regions and recovered the exact 101/37/113 ms delays. A synthetic jump at the loop seam produced a review finding.

Godot 4.6.3 headless imported stills, two directional Blender tower sprites, the tower GLB, and two animation scenes. Verification loaded 133/101 ms frame timings, checked atlas regions, pivots, PPU and marker metadata, and played both a looping clip and a clip that stopped on its final frame. The one-shot also loaded and played after moving its scene and atlas to another project folder.

Eight local pose jobs completed over MCP on the RTX 5060 Laptop GPU using SHA-256-verified SDXL Base 1.0, Pixel Art XL, and Xinsir OpenPose weights. They took 42.66 seconds for the first run and 19.14–29.08 seconds for subsequent runs, including one later restart. The fixed-seed comparison used one character master and two distinct guides. At denoise 0.68 the sprites largely held the original stance. Denoise 0.88–0.95 followed the two leg shapes more closely and introduced equipment and ground-detail drift. All eight passed the automated sprite checks. Production art approval remains open.

The Blender rig produced a 16-joint, 1,144-triangle armored character. The GLB passed Khronos validation with zero errors and warnings. Godot loaded the 2-second idle and 1-second walk, sampled a thigh joint mid-stride, and verified the walk returns to its first pose. Blender also exported four distinct walk guide samples at 0, 250, 500 and 750 ms. Four MCP jobs used those guides and the same approved directional rig sprite. They completed in 28.36 seconds cold and 19.17–19.38 seconds warm and passed the automated sprite checks.

Blender transferred that 1-second walk to a separate approved broad rig at 30 fps. The new 1,224-triangle GLB passed Khronos validation with zero errors and warnings. Godot imported the 16 joints, then verified the recipient thigh changed angle mid-stride and returned to its starting pose.

Blender rendered eight distinct sprite frames from each approved walk, using the source and retargeted rigs. Both sheets passed QA with the original pixel dimensions, facing, pivot and PPU. Godot played both 1,000 ms sheets at 125 ms per frame and exposed the marker at 500 ms.

The equipment fixture combined an animated shield with a still cape and kept the body's 133 and 101 ms frames. Godot's shared animation player switched all three textures at the expected boundary, kept the second cape cel transparent, and allowed the shield node to be hidden independently. Unity 6000.6.12f1 imported the combined 234 ms clip with two sprite slices, preserved its 133 ms event and kept the clip GUID on reimport. The tests also reject timing mismatches, out-of-range overrides and revoked input reviews.

Blender 5.2.3 built run, attack, hurt and death actions at 667, 833, 500 and 1,000 ms, and retargeted all four to a larger humanoid. Both GLBs passed Khronos validation with zero errors and warnings. Godot 4.6.3 loaded both 16-joint rigs and played all four sprite scenes. Run looped, while the three one-shots held their final frame. The eight rendered frames per clip kept all visible pixels inside the south-east canvas and retained their event markers. Projecting the animated mesh at 25 times per motion also kept both rigs inside the camera frame in all eight directions.

Blender 5.2 built jump, block, cast and shoot actions at 833, 500, 1,000 and 1,000 ms. Each was rendered at 12 frames in all eight directions for the lean and broad builds. All 64 sheets passed QA, and the closest visible pixel stayed at least 3 pixels inside the 96-pixel canvas. Side and south-east contact sheets showed an anticipation crouch, airborne frames and landing for the jump, a raised forearm guard, an overhead gather and forward thrust for the cast, and an extended bow arm with the draw hand at the cheek. The walk and run now fold the swing-leg knee behind the body, and both clips passed QA after the change. A table test checks that every clip has a duration, one-shot actions start and end at rest except death, and only skeleton joints are posed.

An eight-frame rig-rendered walk recorded the left-hand position at each rendered pose. The exported shield matched the projected grip in every visible frame and left the hidden frame transparent. The browser authoring check searched approved revisions, validated a 12-frame run and submitted a hand-mounted shield through the local worker. Edge also verified the form at 390 pixels without horizontal overflow.

Blender 5.2 rendered the template soldier's eight-frame walk and recorded the projected left-hand joint direction with each position. The angle ranged from 64.1° to 108.9° over the cycle. A two-pixel blade drawn for the first frame was composed twice. The fixed layer stayed upright. With `rotation` at a 15° step, it turned 0°, 0°, −15°, −45°, −45°, −30°, −15° and 0° about its grip pivot, and its grip pixel stayed on the hand point. Both composites passed QA. Tests check pixel-exact quarter and half turns about a fractional pivot, angle wrapping across ±180°, binary alpha, the absence of new colors, and errors for missing angles or an out-of-range reference frame.

Blender retargeted the template jump between two registered GLBs using the suggested 16-joint map. Hip translation is not transferred, so the rotation-only result left the lowest foot 14.3 cm above the floor at the bottom of the crouch and 15.1 cm above it during the landing. With both feet constrained, the foot height stayed within 1 cm of the source through the crouch and landing, the floor clamp removed the source's 1.7 cm sink, and the airborne peak reached 28.2 cm of the source's 30.9 cm before the leg was fully extended. Both outputs passed QA. Tests cover Mixamo, Blender and Biped naming, ambiguous joints, the REST suggestion and limb validation.

The portable LibreSprite 1.3 release exported a trimmed atlas from an original three-frame `.ase` fixture. Artelvyn restored every 32×32 RGBA frame pixel for pixel, kept the 100, 150 and 210 ms delays, and generated a Godot animation scene. Additional tests cover JSON array and hash exports, reverse and ping-pong ordering, invalid crop bounds and preservation of partial alpha. [LibreSprite release](https://github.com/LibreSprite/LibreSprite/releases/tag/v1.3)

Godot 4.6.3 loaded the terrain TileSet and checked all 32,768 pixels of the collision atlas against its decoded polygons. It also verified blocking and traversable tiles in live physics. The forest scene loaded all 384 atlas cells and two placed watchtowers. Godot checked collision at 2-pixel intervals along the 26-cell route. A separate local sweep checked route generation across 240 combinations of tile size, map dimensions, corridor width and seed.

The pine, boulder, shrub and fallen log used 314, 80, 560 and 616 triangles respectively. All four GLBs passed Khronos validation with zero errors and warnings. Each exported two views with identical ground pivots and was placed in a composed biome.

Each PBR preset passed checks for matching edge samples, positive-Y tangent-space normal length, 16-bit height serialization, and RGB packing of the three source maps. Godot loaded the 256×256 stone `ORMMaterial3D` with its three textures, repeated sampling and normals enabled, and accepted it on a mesh surface.

The material-bound Blender watchtower passed Khronos validation with zero errors and warnings. Its GLB embedded texture maps, and the Blender file retained its packed source images.

Unity imported 32 terrain tiles and a biome prefab with 384 cells and two props. Runtime physics found a blocked sample and a clear spawn, and reimport preserved sprite file IDs and the prefab GUID. Unity also played a one-shot 12-frame water ripple with a 901 ms duration and an event at 76 ms.

Unity's Built-in Render Pipeline imported the 128×128 PBR material. The Editor verified all 16,384 values of the linear metallic, occlusion and smoothness mask, checked the normal and shader bindings, and preserved both generated asset GUIDs on reimport.

Godot loaded the four 480×192 parallax layers and matched the exported scroll rates after moving the camera 112 pixels. The visible edge pixels repeated cleanly. The automated test also checks exact source RGBA seams, all 18 preset combinations, fixed-seed output, and export paths.

The straight wall, corner, and open gate GLBs passed Khronos validation with zero errors and warnings. Godot loaded all three from one pack, aligned their sockets on a four-metre grid, and checked that the opening was traversable while the piers, lintel and wall blocked the expected rays.

Blender built the palisade section and gate on a four-metre grid, and the cottage, longhouse and storehouse in an eight-metre cell. They used 720, 496, 268, 292 and 5,236 triangles. All five passed QA, and Khronos glTF Validator reported zero errors, warnings or notices. Godot 4.6.3 loaded each `module.tscn` and cast 13 physics rays. Rays passed through the gate opening and each doorway. Rays at the palisade, gate sides, building walls and door lintels were blocked.

Blender rendered five watchtower states from one approved PBR-textured tower. The five south-east PNGs were distinct, and both tested directions matched the approved source pivots and PPU. Each GLB passed Khronos validation with zero errors and warnings. Revoking the base review prevented the queued state from rendering and blocked subsequent export planning.

Blender rendered the approved watchtower and its five states. Four eight-frame transitions were built from the south-east views: two build-ups, a collapse and a dither. All four passed QA. The collapse also got the expected review finding for its abrupt silhouette change. The contact sheet showed the frame rising from its footing, the roof completing, and the damaged tower dropping into its ruins behind light dust. A CPU test checks exact endpoints, binary alpha, palette-only intermediate colors, monotonic build-up coverage, hold timing, markers, the Godot scene, rejection of mismatched pivots, and export blocking after a state's review is revoked.

A biome test built road, crossroads, clearing and fork layouts from the forest tileset with the same seed. Each kept a continuous west-to-east route over walkable cells. The crossroads reached the north and south edges, the clearing added more than 30% walkable area, and the fork doubled the corridor width mid-map. Clustered props had a smaller mean spacing than scattered ones, and every edge-pattern prop touched the route boundary. A contact sheet of the four layouts looked correct.

Custom ComfyUI graph templates were tested against a mock ComfyUI HTTP service, not a live ComfyUI. Registration rejected literal model names, broken links, partial or unknown placeholders, a missing positive prompt and a non-image output node. A registered graph received the recipe checkpoint, seed, steps, size and compiled prompt, and its own output node was read. The manifest recorded the filled graph and the template hash. A changed graph file was refused.

The Unreal importer was tested against a stub `unreal` module, not the Unreal Editor, which isn't installed here. Exports with the `unreal` target were refused without a `.uproject` file or when aimed inside `Content`. A terrain and an effect export imported with pixel-art texture settings, linear collision masks and frame metadata. Previews, Godot scenes and individual frames were skipped. Unchanged manifests imported nothing, and a modified texture was refused on its digest. Running it in Unreal Engine 5 is an open release check.

Blender 5.2 refined a 29,888-triangle textured test mesh: a bumped sphere with a separate metallic cap. With a 1,500-face target, QuadriFlow rebuilt the body as quads, the cap fell back to a voxel shell, and the result had 3,239 triangles. Mean surface deviation was 0.44% of the bounding diagonal, no UV texels were missed, 10 open edges remained, and the four-view preview showed both parts with the correct colors. Khronos glTF Validator reported zero errors, warnings, notices or hints, and occlusion, roughness and metallic shared one texture. A worker job refined an approved boulder prop through the same path. Text-to-3D was tested with a stubbed TripoSR run, and extra ComfyUI weights with a mock ComfyUI service.

LoRA evaluation was tested with a registered fixture LoRA and a stand-in image generator, not live SDXL. A LoRA that moved away from the held-out style failed with a 0% win rate, and its activation was refused. A LoRA that matched the held-out image passed, could only be activated at its evaluated strength, and recorded the report digest in the recipe history. Activating without evaluation recorded a waiver.

A robed wizard rig with a staff rendered eight views and idle, walk and cast clips in Blender 5.2.3. During the cast, the left hand moved more than 8 pixels in front of the pivot at the release frame, and the staff hand stayed within 15% of the cel height. Fireball and impact effects passed palette QA. The README showcase composes these real outputs, using the recorded hand positions.

Rendering the wizard exposed mirrored lateral views: characters rendered for `e` faced screen left. Rig, sprite clip, authored clip, prop and tower cameras now share one convention, and their workflow versions were raised.

The hand-painted hooded mage was repainted at 72 pixels: a shadowed face, a rune panel, a twisted staff, a smoky orb, soft wisps and a ground shadow. Over MCP, the agent read `pixel_art_guide` and previewed each spec with `preview_painted_sprite` before submitting. The hand-painted hooded mage's idle and cast sheets and the void bolt and burst were submitted, polled, inspected and approved through MCP tool calls against a running service, then composed into the README scene on black. Every job passed QA. A test confirms painted sheets contain only legend colors at full or zero opacity.

A sign audit of the rig found the walk, run, attack and hurt clips bending elbows backward and the attack swinging behind the body, and the attack and hurt clips hyperextending knees. Probing bones in Blender confirmed negative X moves every limb forward. The clips were corrected, and rig jobs now reject clips that bend an elbow or knee against the joint. The staff now passes through a closed fist in front of the wrist instead of along the forearm.

The ArtCraft integration was checked against AniCraft 0.3.0, EffectCraft and VectorCraft installed on this machine. Over MCP, an agent listed each app's allowed commands, then submitted the slime, arcane burst and potion examples. Each job ran the app headless, rendered its frames, converted them to palette pixel art, passed QA and was approved. Tests reject file, plug-in, script and preset commands and file-naming parameters, and confirm converted frames hold only palette colors.

SoundCraft 0.21.0 performed the coin, spell cast and impact examples over MCP, after the agent listed the built-in instruments. Each job bounced, normalized to −1 dBFS, passed QA and was approved. A test measures the coin's two notes at 988 Hz and 1,319 Hz. Measuring note lengths this way showed that MIDI ticks are 960 per quarter note, and the guide says so.

Edge browser checks at 1440 and 390 pixels covered local authentication, scope restrictions, PNG reference registration, CPU generation, image comparison, and applying an exact export plan. The browser stored neither the token nor project data in Web Storage.

In a separate Edge run, a read-only grant loaded the bundled 3D viewer and an authenticated GLB with all external requests blocked. The test checked rendered pixels, drove the camera with a mouse drag, played and paused the retargeted clip, and returned to a PNG preview.

Krita 5.3.4.1 opened the layered OpenRaster sprite and wrote a flattened PNG that matched the original 64×64 sprite pixel for pixel. It also opened and reproduced the separate cape, body, and shield composite pixel for pixel. The tests preserve layer order and reject clipping or an export plan whose input review was revoked.

An RTX 5060 Laptop GPU ran the two-step SDXL LoRA smoke in 44.0 seconds, and a second validation-split run in 29.9 seconds. The registered LoRA ran through the ComfyUI MCP flow in 16.4 seconds after activation, and rollback restored the previously configured LoRA. These runs verified integration and receipts. Production quality requires a separate evaluation.

The candidate Git upload set was checked with Git ignore rules. It excludes the local validation directory, registries, tokens, and model weights. The Windows and Linux CI workflow is configured and its YAML parses locally. Its first hosted run is pending publication.

## Four-faction benchmark

The [22-request batch](../examples/medieval-benchmark.json) uses project style data for human, orc, elf, and dwarf sprites. It also exercises Blender props, the watchtower and two rigs, terrain, PBR materials, effects, and two parallax presets. It produces a local report without approving or exporting any candidate.

```powershell
uv run python scripts/benchmark_batch.py --file examples/medieval-benchmark.json --report .validation/medieval-benchmark.json
```

Import both `examples/style.json` and `examples/forest-style.json` and configure the pinned SDXL and Pixel Art XL recipe before running the batch. The report records worker time, exact manifest hashes and QA findings. It exits with a failure status when any candidate has a hard QA finding or the queue times out.

The Windows RTX 5060 Laptop GPU run finished in 145.83 seconds. All 22 jobs published results. All 14 CPU candidates and six of eight GPU candidates passed automated QA. The first GPU job took 27.57 seconds. Later GPU jobs took 11.81–16.02 seconds. The crossbow scout and dwarf miner were blocked because aligning them would clip the subject. The elf warden and archer passed with background and subject review findings, respectively.

Four targeted retries used revised composition prompts and fixed alternate seeds. All four passed automated QA in 56.31 seconds total. The elf warden still needs subject review. The first-pass findings remain recorded above.

A visual review of the preserved outputs found a three-figure orc sprite joined by shared foreground pixels and a miner retry too small for its intended on-screen scale. Rechecking the same image bytes with validator 1.0.2 flags the joined silhouettes and small subject for review. Production art acceptance remains open even when a result passes the technical checks.

## Finish the production art acceptance gate

1. Review the final orc and watchtower against the project's artistic rubric and record the project owner's decision. Visual consistency and direction need a review even when automated checks pass.
2. Run the remaining faction stills with the same pinned model stack. Compare first-pass approval, rejection reasons, and cleanup time. Run the [benchmark script](../scripts/benchmark_sprite.py) with the exact fixture and isolated hardware profile when model settings change. Start ComfyUI with `--cache-none` for repeated benchmark seeds.

The [roadmap](roadmap.md) tracks remaining production and integration scope.
