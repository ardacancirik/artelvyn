import json
from pathlib import Path

import httpx
import pytest
from PIL import Image

from artelvyn import providers
from artelvyn.comfy_graphs import check_template
from artelvyn.config import load_settings
from artelvyn.domain import ProjectConfig, SpriteSpec, StyleProfile
from artelvyn.errors import ArtelvynError
from artelvyn.models import set_recipe_graph
from artelvyn.pixels import png_bytes
from artelvyn.providers import ComfyProvider, StepContext
from artelvyn.storage import sha256_file
from artelvyn.studio import Studio

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
GRAPH = {
    "ckpt": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "{{checkpoint}}"}},
    "pos": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["ckpt", 1], "text": "{{positive}}"}},
    "neg": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["ckpt", 1], "text": "{{negative}}"}},
    "latent": {"class_type": "EmptyLatentImage", "inputs": {"width": "{{width}}", "height": "{{height}}", "batch_size": 1}},
    "sample": {"class_type": "KSampler", "inputs": {"model": ["ckpt", 0], "positive": ["pos", 0], "negative": ["neg", 0],
                                                     "latent_image": ["latent", 0], "seed": "{{seed}}", "steps": "{{steps}}",
                                                     "cfg": "{{cfg}}", "sampler_name": "dpmpp_2m", "scheduler": "karras",
                                                     "denoise": 1.0}},
    "decode": {"class_type": "VAEDecode", "inputs": {"samples": ["sample", 0], "vae": ["ckpt", 2]}},
    "out": {"class_type": "PreviewImage", "inputs": {"images": ["decode", 0]}},
}


def test_graph_templates_are_checked_before_registration():
    data = json.dumps(GRAPH).encode()
    _, template = check_template(data, "out")
    assert template.placeholders == ("cfg", "checkpoint", "height", "negative", "positive", "seed", "steps", "width")
    for change, message in (
        ({"ckpt": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "other.safetensors"}}}, "recipe placeholder"),
        ({"pos": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["missing", 1], "text": "{{positive}}"}}}, "missing node"),
        ({"pos": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["ckpt", 1], "text": "a {{positive}}"}}}, "entire input"),
        ({"pos": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["ckpt", 1], "text": "{{secret}}"}}}, "Unknown placeholder"),
        ({"pos": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["ckpt", 1], "text": "fixed"}}}, "positive"),
    ):
        with pytest.raises(ArtelvynError, match=message):
            check_template(json.dumps({**GRAPH, **change}).encode(), "out")
    with pytest.raises(ArtelvynError, match="output node"):
        check_template(data, "decode")
    with pytest.raises(ArtelvynError, match="API format"):
        check_template(b'{"nodes": [], "links": []}', "out")


def test_registered_graph_drives_the_local_comfy_provider(tmp_path, monkeypatch):
    home = tmp_path / "studio"
    models = tmp_path / "models"
    (models / "checkpoints").mkdir(parents=True)
    weight = models / "checkpoints" / "base.safetensors"
    weight.write_bytes(b"fixture weight")
    settings = json.loads((EXAMPLES / "settings.json").read_text())
    recipe = settings["comfy"]["recipes"]["sdxl-pixel"]
    recipe["checkpoint"].update(name="base.safetensors", sha256=sha256_file(weight))
    del recipe["lora"]
    settings["comfy"]["model_root"] = str(models)
    home.mkdir()
    (home / "settings.json").write_text(json.dumps(settings))

    with pytest.raises(ArtelvynError, match="output node"):
        set_recipe_graph(home, "sdxl-pixel", json.dumps(GRAPH).encode())
    registered = set_recipe_graph(home, "sdxl-pixel", json.dumps(GRAPH).encode(), "out")
    assert load_settings(home).comfy.recipes["sdxl-pixel"].graph == registered.graph
    assert (home / "comfy-graphs" / f"{registered.graph.sha256}.json").is_file()

    studio = Studio(home)
    game = tmp_path / "game"
    game.mkdir()
    spec = SpriteSpec.model_validate_json((EXAMPLES / "orc-infantry.json").read_bytes())
    studio.register_project(game, ProjectConfig(project_id=spec.project_id, destinations={"generated": "generated"}))
    studio.add_style(StyleProfile.model_validate_json((EXAMPLES / "style.json").read_bytes()))
    spec = spec.model_copy(update={"output": spec.output.model_copy(update={"target": "standard"})})
    plan = studio.resolve(spec)
    queued = {}
    image = png_bytes(Image.new("RGBA", (768, 768), (40, 80, 40, 255)))

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/system_stats":
            return httpx.Response(200, json={"system": {"comfyui_version": settings["comfy"]["version"], "pytorch_version": "2"},
                                             "devices": [{"type": "cuda", "vram_free": 8 * 2**30}]})
        if path == "/queue":
            return httpx.Response(200, json={"queue_running": [], "queue_pending": []})
        if path.startswith("/object_info/"):
            name = path.rsplit("/", 1)[1]
            return httpx.Response(200, json={name: {}})
        if path == "/prompt":
            queued.update(json.loads(request.content))
            return httpx.Response(200, json={"prompt_id": queued["prompt_id"]})
        if path.startswith("/history/"):
            return httpx.Response(200, json={queued["prompt_id"]: {"status": {"status_str": "success"}, "outputs": {
                "out": {"images": [{"filename": "a.png", "subfolder": "", "type": "temp"}]}}}})
        if path == "/view":
            return httpx.Response(200, content=image)
        return httpx.Response(404)

    real_client = httpx.Client
    monkeypatch.setattr(providers.httpx, "Client", lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    context = StepContext(tmp_path / "step", 60, lambda: False, lambda message: None)
    result = ComfyProvider(studio.settings.comfy, home / "comfy-graphs").execute(plan, context, None)
    assert result.png == image
    sent = queued["prompt"]
    assert sent["ckpt"]["inputs"]["ckpt_name"] == "base.safetensors"
    assert sent["sample"]["inputs"]["seed"] == plan.seed and sent["sample"]["inputs"]["steps"] == spec.generation.steps
    assert sent["latent"]["inputs"]["width"] == 768 and sent["pos"]["inputs"]["text"] == plan.prompt.positive
    assert result.graph == sent and result.components["graph_template"] == registered.graph.sha256

    (home / "comfy-graphs" / f"{registered.graph.sha256}.json").write_text("{}")
    with pytest.raises(ArtelvynError, match="changed after registration"):
        ComfyProvider(studio.settings.comfy, home / "comfy-graphs").execute(plan, context, None)
    assert set_recipe_graph(home, "sdxl-pixel", None).graph is None


def test_extra_weights_let_a_graph_run_a_different_model_family(tmp_path, monkeypatch):
    from artelvyn.domain import LicenseEvidence
    from artelvyn.models import add_recipe_weight

    home = tmp_path / "studio"
    models = tmp_path / "models"
    for folder in ("checkpoints", "unet", "vae"):
        (models / folder).mkdir(parents=True)
    (models / "checkpoints" / "base.safetensors").write_bytes(b"base")
    (models / "unet" / "flux.safetensors").write_bytes(b"flux unet")
    (models / "vae" / "ae.safetensors").write_bytes(b"flux vae")
    settings = json.loads((EXAMPLES / "settings.json").read_text())
    recipe = settings["comfy"]["recipes"]["sdxl-pixel"]
    recipe["checkpoint"].update(name="base.safetensors", sha256=sha256_file(models / "checkpoints" / "base.safetensors"))
    del recipe["lora"]
    settings["comfy"]["model_root"] = str(models)
    home.mkdir()
    (home / "settings.json").write_text(json.dumps(settings))
    graph = {
        "unet": {"class_type": "UNETLoader", "inputs": {"unet_name": "{{model.flux-unet}}", "weight_dtype": "default"}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": "{{model.flux-vae}}"}},
        "text": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["unet", 0], "text": "{{positive}}"}},
        "latent": {"class_type": "EmptySD3LatentImage", "inputs": {"width": "{{width}}", "height": "{{height}}", "batch_size": 1}},
        "sample": {"class_type": "KSampler", "inputs": {"model": ["unet", 0], "positive": ["text", 0], "negative": ["text", 0],
                                                         "latent_image": ["latent", 0], "seed": "{{seed}}", "steps": 4, "cfg": 1.0,
                                                         "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        "decode": {"class_type": "VAEDecode", "inputs": {"samples": ["sample", 0], "vae": ["vae", 0]}},
        "out": {"class_type": "SaveImage", "inputs": {"images": ["decode", 0], "filename_prefix": "artelvyn"}},
    }
    with pytest.raises(ArtelvynError, match="model.flux-unet"):
        set_recipe_graph(home, "sdxl-pixel", json.dumps(graph).encode(), "out")
    evidence = LicenseEvidence(identifier="Fixture", source="local fixture", terms="Test only")
    with pytest.raises(ArtelvynError, match="Install"):
        add_recipe_weight(home, "sdxl-pixel", "flux-unet", "unet", "missing.safetensors", evidence)
    add_recipe_weight(home, "sdxl-pixel", "flux-unet", "unet", "flux.safetensors", evidence)
    add_recipe_weight(home, "sdxl-pixel", "flux-vae", "vae", "ae.safetensors", evidence)
    registered = set_recipe_graph(home, "sdxl-pixel", json.dumps(graph).encode(), "out")
    assert set(registered.extra_models) == {"flux-unet", "flux-vae"}

    studio = Studio(home)
    game = tmp_path / "game"
    game.mkdir()
    spec = SpriteSpec.model_validate_json((EXAMPLES / "orc-infantry.json").read_bytes())
    studio.register_project(game, ProjectConfig(project_id=spec.project_id, destinations={"generated": "generated"}))
    studio.add_style(StyleProfile.model_validate_json((EXAMPLES / "style.json").read_bytes()))
    plan = studio.resolve(spec.model_copy(update={"output": spec.output.model_copy(update={"target": "standard"})}))
    queued = {}
    image = png_bytes(Image.new("RGBA", (768, 768), (40, 80, 40, 255)))

    def handler(request):
        path = request.url.path
        if path == "/system_stats":
            return httpx.Response(200, json={"system": {"comfyui_version": settings["comfy"]["version"]},
                                             "devices": [{"type": "cuda", "vram_free": 8 * 2**30}]})
        if path == "/queue":
            return httpx.Response(200, json={"queue_running": [], "queue_pending": []})
        if path.startswith("/object_info/"):
            return httpx.Response(200, json={path.rsplit("/", 1)[1]: {}})
        if path == "/prompt":
            queued.update(json.loads(request.content))
            return httpx.Response(200, json={"prompt_id": queued["prompt_id"]})
        if path.startswith("/history/"):
            return httpx.Response(200, json={queued["prompt_id"]: {"status": {"status_str": "success"}, "outputs": {
                "out": {"images": [{"filename": "a.png", "subfolder": "", "type": "output"}]}}}})
        return httpx.Response(200, content=image)

    real_client = httpx.Client
    monkeypatch.setattr(providers.httpx, "Client", lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    context = StepContext(tmp_path / "step", 60, lambda: False, lambda message: None)
    result = ComfyProvider(studio.settings.comfy, home / "comfy-graphs").execute(plan, context, None)
    assert queued["prompt"]["unet"]["inputs"]["unet_name"] == "flux.safetensors"
    assert queued["prompt"]["vae"]["inputs"]["vae_name"] == "ae.safetensors"
    assert set(result.components) >= {"unet/flux.safetensors", "vae/ae.safetensors"}
    assert "checkpoints/base.safetensors" not in result.components
    (models / "vae" / "ae.safetensors").write_bytes(b"tampered")
    with pytest.raises(ArtelvynError, match="hash does not match"):
        ComfyProvider(studio.settings.comfy, home / "comfy-graphs").execute(plan, context, None)
