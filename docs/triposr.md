# Set up local TripoSR

Artelvyn uses the pinned TripoSR source and official weights in a separate Python environment. Windows with Python 3.12 and PyTorch CUDA 12.8 is the verified configuration. Model inference runs locally after setup. [TripoSR model card](https://huggingface.co/stabilityai/TripoSR/tree/5b521936b01fbe1890f6f9baed0254ab6351c04a) · [PyTorch installation commands](https://pytorch.org/get-started/previous-versions/#v2100)

## Install the runtime

1. Create a virtual environment for TripoSR. On Windows with Python 3.12 installed, run the following commands in PowerShell from the Artelvyn checkout.

   ```powershell
   $tripoRoot = Join-Path (Get-Location) 'models/triposr'
   py -3.12 -m venv (Join-Path $tripoRoot 'venv')
   $tripoPython = Join-Path $tripoRoot 'venv/Scripts/python.exe'
   & $tripoPython -m pip install torch==2.10.0 torchvision==0.25.0 --index-url https://download.pytorch.org/whl/cu128
   & $tripoPython -m pip install einops omegaconf==2.3.0 scikit-image==0.25.2 transformers==4.57.6 trimesh==4.11.0
   & $tripoPython -c "import torch; assert torch.cuda.is_available(); print(torch.cuda.get_device_name())"
   ```

   For optional texture baking and triangle budgets, install these into the same environment. [xatlas Python bindings](https://pypi.org/project/xatlas/0.0.11/) · [Fast Simplification](https://pypi.org/project/fast-simplification/0.1.13/)

   ```powershell
   & $tripoPython -m pip install xatlas==0.0.11 fast-simplification==0.1.13
   ```

2. Save the four files below in `models/triposr`. The checkpoint is approximately 1.68 GB. Keep the source as a ZIP. Artelvyn checks all four SHA-256 values before executing the model.

   | Local filename | Download | SHA-256 |
   |---|---|---|
   | `source.zip` | [Pinned TripoSR source](https://codeload.github.com/VAST-AI-Research/TripoSR/zip/107cefdc244c39106fa830359024f6a2f1c78871) | `a7b3871a1b4377bef96cbfb99bdc952bdd4f5df9f65fea4208d978a343fd1162` |
   | `config.yaml` | [TripoSR configuration](https://huggingface.co/stabilityai/TripoSR/resolve/5b521936b01fbe1890f6f9baed0254ab6351c04a/config.yaml) | `74ca708ce086bf68e97709ea6b3d91f14717921c04691e84043f0eb8fcc68e62` |
   | `model.ckpt` | [TripoSR checkpoint](https://huggingface.co/stabilityai/TripoSR/resolve/5b521936b01fbe1890f6f9baed0254ab6351c04a/model.ckpt) | `429e2c6b22a0923967459de24d67f05962b235f79cde6b032aa7ed2ffcd970ee` |
   | `dino-config.json` | [DINO ViT configuration](https://huggingface.co/facebook/dino-vitb16/resolve/f205d5d8e640a89a2b8ef0369670dfc37cc07fc2/config.json) | `b87c0270b97db085fd82cf114a761fd0f62ae7914fbd407c752a2260646b689c` |

3. Add the following member to the Studio home's `settings.json`, using absolute paths. Run `artelvyn doctor` to find the Studio home and check whether the configuration was loaded. Set `commercial_use_reviewed` to true after reviewing the model terms for your project. Restart the Studio and worker after changing settings. [TripoSR MIT license](https://github.com/VAST-AI-Research/TripoSR/blob/107cefdc244c39106fa830359024f6a2f1c78871/LICENSE)

   ```json
   {
     "triposr": {
       "python": "C:/artelvyn/models/triposr/venv/Scripts/python.exe",
       "source_archive": "C:/artelvyn/models/triposr/source.zip",
       "model_root": "C:/artelvyn/models/triposr",
       "commercial_use_reviewed": false
     }
   }
   ```

## Run a job

1. Use one clearly separated subject with transparent background pixels. Review its usage rights and register it in Studio. The example assumes the `medieval-strategy` project and the `medieval` style. Adapt their IDs to your project.

   ```powershell
   artelvyn reference add --project medieval-strategy --reference-id lantern-cutout --file lantern.png --rights "Original artwork cleared for this project" --commercial-use-reviewed
   ```

   Start `artelvyn serve` in a second terminal. Then run these commands in the first terminal.

   ```powershell
   artelvyn spec validate --file examples/image-to-3d.json
   $meshJob = artelvyn job submit --file examples/image-to-3d.json --json | ConvertFrom-Json
   artelvyn job wait $meshJob.job_id
   ```

2. Lower `resolution` to 64 or 96 for coarser geometry. Use 128 or 160 for finer surface detail. Set an optional `triangle_budget` from 500 to 100,000 to cap the exported triangles. The worker simplifies the mesh before baking and stops the job if it cannot meet the cap. Turn on **Smooth uneven surfaces** or set `surface_cleanup` to `true` for a bounded relaxation pass after reduction. It holds boundaries and sharp creases, limits vertex movement, and rejects positions that would invert a face.
3. Choose a texture under **Surface color** or set `texture_px` to 256, 512, or 1024. Baking unwraps UVs, samples TripoSR color at surface points, and adds padding for texture filtering. Leaving the field empty keeps vertex colors. Both export formats use meters, a Y-up axis, a centered footprint, and a bottom at ground level. [Textured asset example](../examples/image-to-3d-textured.json)
4. Select **Include editable Blender scene** or set `output.editable` to `"blender"` to package `source/reconstruction.blend`. This option requires Blender on the worker machine. The source scene contains the final mesh at the exported scale, with its vertex colors or packed base-color texture. [Editable Blender example](../examples/image-to-3d-refined.json)
5. Inspect the four-view reconstruction preview and the final mesh in the interactive GLB viewer. Approve the exact manifest and export through a registered destination. Blender imports the GLB as a mesh, and Godot imports it as a scene. A textured result also exports `base-color.png` for editing. For Unity, use a project GLB importer with a material that reads the selected color representation.
