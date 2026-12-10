"""Import Artelvyn exports into an Unreal Engine 5 project.

Export with output target ``unreal`` to a folder at the project root, outside Content. Then choose
Tools > Import Artelvyn exports. Every manifest found under the project is checked against its SHA-256
digests and imported under /Game/Artelvyn/<asset-id>. Unchanged manifests are skipped.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field

MANIFEST = "artelvyn-manifest.json"
GAME_ROOT = "/Game/Artelvyn"
SKIPPED_FOLDERS = frozenset({"Content", "Config", "Binaries", "Intermediate", "Saved", "DerivedDataCache", "Plugins", "Source",
                             ".git", ".vs"})
PIXEL_ROLES = frozenset({"sprite", "directional-sprite", "sprite-sheet", "terrain-atlas", "collision-mask"})
NORMAL_ROLES = frozenset({"normal"})
LINEAR_ROLES = frozenset({"height", "roughness", "metallic", "occlusion", "orm", "collision-mask"})
SKIPPED_ROLES = frozenset({"raw", "preview", "animation-frame", "engine-scene", "engine-settings"})
MANIFEST_TAG = "Artelvyn.Manifest"


@dataclass(frozen=True)
class ImportItem:
    source: str
    destination: str
    name: str
    kind: str
    role: str
    settings: dict = field(default_factory=dict)
    tags: dict = field(default_factory=dict)


@dataclass(frozen=True)
class ImportPlan:
    manifest: str
    manifest_sha256: str
    asset_id: str
    revision: int
    items: tuple


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _asset_name(prefix: str, path: str) -> str:
    stem = os.path.splitext(os.path.basename(path))[0]
    return prefix + re.sub(r"[^A-Za-z0-9_]", "_", stem)


def _safe_relative(path: str) -> str:
    parts = path.split("/")
    if not path or path.startswith("/") or any(part in ("", ".", "..") or "\\" in part or ":" in part for part in parts):
        raise ValueError(f"Unsafe artifact path {path!r}")
    return path


def texture_settings(role: str) -> dict:
    """Unreal texture properties as enum member names, resolved against the unreal module at import time."""
    if role in PIXEL_ROLES:
        settings = {"filter": ("TextureFilter", "TF_NEAREST"), "mip_gen_settings": ("TextureMipGenSettings", "TMGS_NO_MIPMAPS"),
                    "compression_settings": ("TextureCompressionSettings", "TC_EDITOR_ICON"),
                    "lod_group": ("TextureGroup", "TEXTUREGROUP_PIXELS2D")}
    elif role in NORMAL_ROLES:
        settings = {"compression_settings": ("TextureCompressionSettings", "TC_NORMALMAP")}
    elif role == "height":
        settings = {"compression_settings": ("TextureCompressionSettings", "TC_GRAYSCALE")}
    elif role in LINEAR_ROLES:
        settings = {"compression_settings": ("TextureCompressionSettings", "TC_MASKS")}
    else:
        settings = {}
    settings["srgb"] = role not in LINEAR_ROLES and role not in NORMAL_ROLES
    return settings


def plan_import(manifest_path: str, game_root: str = GAME_ROOT) -> ImportPlan:
    """Check every exported file against the manifest and describe the Unreal assets to create."""
    folder = os.path.dirname(os.path.abspath(manifest_path))
    with open(manifest_path, "rb") as stream:
        raw = stream.read()
    manifest = json.loads(raw)
    asset = manifest["asset"]
    asset_id = re.sub(r"[^A-Za-z0-9_-]", "_", asset["asset_id"])
    destination = f"{game_root}/{asset_id}"
    items = []
    for artifact in manifest["artifacts"]:
        role, relative = artifact["role"], _safe_relative(artifact["path"])
        if role in SKIPPED_ROLES or relative.startswith("source/"):
            continue
        source = os.path.join(folder, *relative.split("/"))
        if not os.path.isfile(source):
            raise FileNotFoundError(f"{relative} is listed in the manifest but missing from the export")
        if _sha256(source) != artifact["sha256"]:
            raise ValueError(f"{relative} does not match its manifest digest")
        subfolder = os.path.dirname(relative)
        target = destination + ("/" + subfolder if subfolder else "")
        tags = {MANIFEST_TAG: hashlib.sha256(raw).hexdigest(), "Artelvyn.Role": role, "Artelvyn.Sha256": artifact["sha256"]}
        cel = (artifact.get("atlas") or {}).get("cel") or artifact.get("sprite")
        if cel:
            tags["Artelvyn.Pivot"] = f"{cel['pivot_x']},{cel['pivot_y']}"
            tags["Artelvyn.PixelsPerUnit"] = str(cel["pixels_per_unit"])
        if artifact.get("atlas"):
            atlas = artifact["atlas"]
            frames = [{key: frame[key] for key in ("name", "x", "y", "start_ms", "duration_ms")} | {"events": frame.get("events", [])}
                      for frame in atlas["frames"]]
            tags["Artelvyn.Frames"] = json.dumps({"cel": [cel["width"], cel["height"]], "loop": atlas["loop"], "frames": frames},
                                                 separators=(",", ":"))
        media = artifact["media_type"]
        if media == "image/png":
            items.append(ImportItem(source, target, _asset_name("T_", relative), "texture", role, texture_settings(role), tags))
        elif media == "audio/wav":
            items.append(ImportItem(source, target, _asset_name("SFX_", relative), "sound", role, {}, tags))
        elif media == "model/gltf-binary":
            # glTF import can create several assets, so each model gets its own folder.
            items.append(ImportItem(source, f"{target}/{_asset_name('', relative)}", _asset_name("", relative), "mesh", role, {}, tags))
    return ImportPlan(os.path.abspath(manifest_path), hashlib.sha256(raw).hexdigest(), asset["asset_id"], asset["revision"],
                      tuple(items))


def find_manifests(project_dir: str) -> list[str]:
    found = []
    for directory, folders, files in os.walk(project_dir):
        relative = os.path.relpath(directory, project_dir)
        if relative == ".":
            folders[:] = [name for name in folders if name not in SKIPPED_FOLDERS]
        folders.sort()
        if MANIFEST in files:
            found.append(os.path.join(directory, MANIFEST))
    return found


def _enum(unreal, value):
    if isinstance(value, tuple):
        return getattr(getattr(unreal, value[0]), value[1])
    return value


def import_manifest(manifest_path: str, game_root: str = GAME_ROOT) -> str:
    """Import one export. Returns imported, unchanged or empty."""
    import unreal

    plan = plan_import(manifest_path, game_root)
    if not plan.items:
        return "empty"
    library = unreal.EditorAssetLibrary
    first = plan.items[0]
    existing = f"{first.destination}/{first.name}"
    if first.kind in ("texture", "sound") and library.does_asset_exist(existing):
        if library.get_metadata_tag(library.load_asset(existing), MANIFEST_TAG) == plan.manifest_sha256:
            return "unchanged"
    tasks = []
    for item in plan.items:
        task = unreal.AssetImportTask()
        task.set_editor_property("filename", item.source)
        task.set_editor_property("destination_path", item.destination)
        if item.kind in ("texture", "sound"):
            task.set_editor_property("destination_name", item.name)
        task.set_editor_property("automated", True)
        task.set_editor_property("replace_existing", True)
        task.set_editor_property("save", False)
        tasks.append(task)
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks(tasks)
    for item, task in zip(plan.items, tasks):
        paths = list(task.get_editor_property("imported_object_paths") or [])
        if not paths:
            raise RuntimeError(f"Unreal did not import {os.path.basename(item.source)}")
        for path in paths:
            asset = library.load_asset(path)
            if item.kind == "texture":
                for name, value in item.settings.items():
                    asset.set_editor_property(name, _enum(unreal, value))
            for tag, value in item.tags.items():
                library.set_metadata_tag(asset, tag, value)
            library.save_loaded_asset(asset, False)
    return "imported"


def import_project(project_dir: str | None = None) -> dict:
    import unreal

    project_dir = project_dir or unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
    results = {}
    for manifest in find_manifests(project_dir):
        try:
            results[manifest] = import_manifest(manifest)
        except (OSError, ValueError, KeyError, RuntimeError) as error:
            results[manifest] = f"failed: {error}"
            unreal.log_error(f"Artelvyn: {manifest}: {error}")
    counts = {state: sum(1 for value in results.values() if value.split(":")[0] == state)
              for state in ("imported", "unchanged", "failed")}
    unreal.log(f"Artelvyn: {counts['imported']} imported, {counts['unchanged']} unchanged, {counts['failed']} failed")
    return results


def register_menu() -> None:
    import unreal

    menus = unreal.ToolMenus.get()
    menu = menus.find_menu("LevelEditor.MainMenu.Tools")
    if menu is None:
        return
    entry = unreal.ToolMenuEntry(name="ArtelvynImport", type=unreal.MultiBlockType.MENU_ENTRY)
    entry.set_label("Import Artelvyn exports")
    entry.set_tool_tip("Check and import every Artelvyn export folder in this project")
    entry.set_string_command(unreal.ToolMenuStringCommandType.PYTHON, "",
                             "import artelvyn_unreal; artelvyn_unreal.import_project()")
    menu.add_menu_entry("Artelvyn", entry)
    menus.refresh_all_widgets()
