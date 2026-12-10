import importlib.util
import json
import sys
import types
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import TypeAdapter

from artelvyn.domain import (
    ApplyExportRequest, AssetSpec, ExportRequest, JobSubmission, OutputSpec, ProjectConfig, ReviewRequest, StyleProfile,
)
from artelvyn.errors import ArtelvynError
from artelvyn.studio import Studio
from artelvyn.worker import Worker

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "integrations" / "unreal" / "Artelvyn" / "Content" / "Python" / "artelvyn_unreal.py"


def load_adapter():
    spec = importlib.util.spec_from_file_location("artelvyn_unreal", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class Enum:
    def __init__(self, name):
        self.name = name

    def __getattr__(self, member):
        return f"{self.name}.{member}"


class FakeAsset:
    def __init__(self, path):
        self.path, self.properties, self.tags = path, {}, {}

    def set_editor_property(self, name, value):
        self.properties[name] = value


class FakeTask:
    def __init__(self):
        self.properties = {}

    def set_editor_property(self, name, value):
        self.properties[name] = value

    def get_editor_property(self, name):
        return self.properties.get(name)


def fake_unreal():
    assets, imports = {}, []

    class Library:
        does_asset_exist = staticmethod(lambda path: path in assets)
        load_asset = staticmethod(lambda path: assets[path])
        get_metadata_tag = staticmethod(lambda asset, tag: asset.tags.get(tag, ""))
        save_loaded_asset = staticmethod(lambda asset, only_dirty: True)

        @staticmethod
        def set_metadata_tag(asset, tag, value):
            asset.tags[tag] = value

    class Tools:
        @staticmethod
        def import_asset_tasks(tasks):
            for task in tasks:
                values = task.properties
                imports.append(values["filename"])
                name = values.get("destination_name") or Path(values["filename"]).stem
                path = f"{values['destination_path']}/{name}"
                assets.setdefault(path, FakeAsset(path))
                task.properties["imported_object_paths"] = [path]

    module = types.ModuleType("unreal")
    module.EditorAssetLibrary = Library
    module.AssetImportTask = FakeTask
    module.AssetToolsHelpers = types.SimpleNamespace(get_asset_tools=lambda: Tools)
    module.Paths = types.SimpleNamespace(project_dir=lambda: "", convert_relative_path_to_full=lambda path: path)
    module.log = module.log_error = lambda message: None
    for name in ("TextureFilter", "TextureMipGenSettings", "TextureCompressionSettings", "TextureGroup"):
        setattr(module, name, Enum(name))
    return module, assets, imports


def test_unreal_exports_import_with_checked_digests_and_pixel_settings(tmp_path, monkeypatch):
    game = tmp_path / "Game"
    game.mkdir()
    studio = Studio(tmp_path / "studio")
    terrain = TypeAdapter(AssetSpec).validate_json((ROOT / "examples" / "forest-terrain.json").read_bytes())
    effect = TypeAdapter(AssetSpec).validate_json((ROOT / "examples" / "forest-water-ripple.json").read_bytes())
    project = terrain.project_id
    config = ProjectConfig(project_id=project, destinations={"generated": "ArtelvynExports", "content": "Content/Artelvyn"})
    studio.register_project(game, config)
    for style in ("forest-style.json", "style.json"):
        studio.add_style(StyleProfile.model_validate_json((ROOT / "examples" / style).read_bytes()))
    unreal_output = OutputSpec(target="unreal", destination="generated")
    with pytest.raises(ArtelvynError, match=".uproject"):
        studio.resolve(terrain.model_copy(update={"output": unreal_output}))
    (game / "Game.uproject").write_text('{"FileVersion": 3}', encoding="utf-8")
    with pytest.raises(ArtelvynError, match="outside Content"):
        studio.resolve(terrain.model_copy(update={"output": OutputSpec(target="unreal", destination="content")}))

    worker = Worker(studio)
    for spec in (terrain, effect):
        spec = spec.model_copy(update={"output": unreal_output})
        job = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
        assert worker.serve(once=True) == 1
        value, manifest = studio.manifest_for_job(job.job_id)
        assert manifest.qa.passed
        studio.review(project, ReviewRequest(manifest_digest=value, decision="approved"))
        request = ExportRequest(manifest_digest=value, destination="generated")
        plan = studio.plan_export(project, request)
        studio.apply_export(project, ApplyExportRequest(**request.model_dump(), plan_digest=plan.digest))

    monkeypatch.delitem(sys.modules, "artelvyn_unreal", raising=False)
    adapter = load_adapter()
    (game / "Content").mkdir()
    (game / "Content" / adapter.MANIFEST).write_text("{}", encoding="utf-8")
    manifests = adapter.find_manifests(str(game))
    assert len(manifests) == 2 and all("ArtelvynExports" in path for path in manifests)

    unreal, assets, imports = fake_unreal()
    monkeypatch.setitem(sys.modules, "unreal", unreal)
    results = adapter.import_project(str(game))
    assert sorted(results.values()) == ["imported", "imported"]
    terrain_atlas = assets[f"/Game/Artelvyn/{terrain.asset_id}/T_terrain"]
    assert terrain_atlas.properties == {"filter": "TextureFilter.TF_NEAREST", "mip_gen_settings": "TextureMipGenSettings.TMGS_NO_MIPMAPS",
                                        "compression_settings": "TextureCompressionSettings.TC_EDITOR_ICON",
                                        "lod_group": "TextureGroup.TEXTUREGROUP_PIXELS2D", "srgb": True}
    collision = assets[f"/Game/Artelvyn/{terrain.asset_id}/T_collision"]
    assert collision.properties["srgb"] is False
    sheet = assets[f"/Game/Artelvyn/{effect.asset_id}/T_animation"]
    frames = json.loads(sheet.tags["Artelvyn.Frames"])
    assert frames["frames"][0]["name"] == "frame-000" and len(frames["cel"]) == 2
    assert "Artelvyn.Pivot" in sheet.tags and not any("/frames/" in path for path in assets)
    assert not any(path.endswith(("preview.png", ".tscn")) for path in imports)

    count = len(imports)
    assert sorted(adapter.import_project(str(game)).values()) == ["unchanged", "unchanged"]
    assert len(imports) == count

    atlas_file = next(Path(path).parent for path in manifests if terrain.asset_id in path) / "terrain.png"
    atlas_file.write_bytes(atlas_file.read_bytes() + b"x")
    results = adapter.import_project(str(game))
    assert any(value.startswith("failed:") and "digest" in value for value in results.values())
