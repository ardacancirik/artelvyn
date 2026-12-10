from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from .comfy_graphs import store_template
from .evaluation import EvaluationReport, Generator, comfy_generator, evaluate_lora, load_report, store_report
from .providers import StepContext
from .config import ComfyRecipe, ExtraModel, LoRAActivation, ModelFile, Settings, load_settings
from .domain import Digest, LicenseEvidence, Versioned
from .errors import ArtelvynError
from .storage import atomic_write, digest, encode, exclusive_lock, safe_path, sha256_file
from .training import TrainingReceipt, verify_training_plan


class RegisteredLoRA(Versioned):
    file: ModelFile
    base_sha256: Digest
    dataset_manifest_sha256: Digest
    training_plan_sha256: Digest
    trainer_sha256: Digest


def _registration(home: Path, sha256: str) -> Path:
    return safe_path(home, f"registered-loras/{sha256}.json")


def register_lora(home: Path, run_directory: Path, terms: str, commercial_use_reviewed: bool = False) -> RegisteredLoRA:
    run_directory = run_directory.resolve(strict=True)
    plan = verify_training_plan(run_directory, checkpoint_hash=False)
    receipt = TrainingReceipt.model_validate_json(safe_path(run_directory, "training-receipt.json").read_bytes())
    model = safe_path(run_directory, f"models/{plan.name}.safetensors")
    if Path(receipt.model) != model or receipt.plan_sha256 != digest(encode(plan)) or sha256_file(model) != receipt.model_sha256:
        raise ArtelvynError("INTEGRITY_FAILED", "The LoRA differs from the successful training receipt")
    weight_name = f"{plan.name}-{receipt.model_sha256[:16]}.safetensors"
    evidence = LicenseEvidence(identifier=plan.name, source=f"artelvyn-training:{receipt.plan_sha256}", terms=terms,
                               commercial_use_reviewed=commercial_use_reviewed)
    record = RegisteredLoRA(file=ModelFile(name=weight_name, sha256=receipt.model_sha256, license=evidence),
                            base_sha256=plan.checkpoint_sha256, dataset_manifest_sha256=plan.dataset_manifest_sha256,
                            training_plan_sha256=receipt.plan_sha256, trainer_sha256=receipt.trainer_sha256)
    with exclusive_lock(home / "models.lock"):
        settings = load_settings(home)
        if settings.comfy is None:
            raise ArtelvynError("MODEL_NOT_READY", "Configure ComfyUI before registering a LoRA")
        root = settings.comfy.model_root.resolve(strict=True)
        path = safe_path(root, f"loras/{weight_name}")
        record_path = _registration(home, receipt.model_sha256)
        if record_path.is_file() and RegisteredLoRA.model_validate_json(record_path.read_bytes()) != record:
            raise ArtelvynError("CONFLICT", "A different license record already exists for this trained LoRA")
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=path.parent, prefix=".artelvyn-") as directory:
                staging = Path(directory) / weight_name
                shutil.copyfile(model, staging)
                if sha256_file(staging) != record.file.sha256:
                    raise ArtelvynError("INTEGRITY_FAILED", "The copied LoRA did not match the training receipt")
                staging.rename(path)
        if not path.is_file() or sha256_file(path) != record.file.sha256:
            raise ArtelvynError("CONFLICT", "Different bytes already occupy the registered LoRA filename")
        atomic_write(record_path, encode(record))
    return record


def list_loras(home: Path) -> tuple[RegisteredLoRA, ...]:
    directory = safe_path(home, "registered-loras")
    if not directory.is_dir():
        return ()
    return tuple(RegisteredLoRA.model_validate_json(safe_path(directory, path.name).read_bytes())
                 for path in sorted(directory.glob("*.json")))


def _recipe(settings: Settings, workflow: str) -> ComfyRecipe:
    if workflow not in {"sdxl-pixel", "sdxl-pose"} or settings.comfy is None or workflow not in settings.comfy.recipes:
        raise ArtelvynError("MODEL_NOT_READY", "Configure an SDXL pixel or pose recipe before changing its LoRA or graph")
    return settings.comfy.recipes[workflow]


def _change_recipe(home: Path, settings: Settings, workflow: str, recipe: ComfyRecipe,
                   history: tuple[LoRAActivation, ...]) -> None:
    assert settings.comfy is not None
    comfy = settings.comfy.model_copy(update={"recipes": {**settings.comfy.recipes, workflow: recipe}})
    updated = settings.model_copy(update={"comfy": comfy, "lora_history": {**settings.lora_history, workflow: history}})
    content = json.dumps(updated.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n"
    atomic_write(safe_path(home, "settings.json"), content.encode())


def _validate_installed_weight(root: Path, model: ModelFile) -> None:
    path = safe_path(root.resolve(strict=True), f"loras/{model.name}")
    if not path.is_file() or sha256_file(path) != model.sha256:
        raise ArtelvynError("MODEL_NOT_READY", f"Install the recorded LoRA bytes for {model.name} before applying this change")


def add_recipe_weight(home: Path, workflow: str, slot: str, folder: str, name: str, license: LicenseEvidence) -> ComfyRecipe:
    """Record a hash-checked weight that a registered graph can select with {{model.<slot>}}."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", slot):
        raise ArtelvynError("INVALID_SPEC", "Use a lowercase slot name such as flux-unet")
    with exclusive_lock(home / "models.lock"):
        settings = load_settings(home)
        recipe = _recipe(settings, workflow)
        assert settings.comfy is not None
        if not name.lower().endswith(".safetensors"):
            raise ArtelvynError("MODEL_NOT_READY", "Register safetensors weights")
        path = safe_path(settings.comfy.model_root.resolve(strict=True), f"{folder}/{name}")
        if not path.is_file():
            raise ArtelvynError("MODEL_NOT_READY", f"Install {name} under the ComfyUI {folder} folder first")
        weight = ExtraModel(name=name, sha256=sha256_file(path), license=license, folder=folder)
        target = recipe.model_copy(update={"extra_models": {**recipe.extra_models, slot: weight}})
        _change_recipe(home, settings, workflow, target, settings.lora_history.get(workflow, ()))
        return target


def set_recipe_graph(home: Path, workflow: str, data: bytes | None, output_node: str = "9") -> ComfyRecipe:
    """Replace a recipe's built-in graph with a checked template, or restore the built-in graph when data is None."""
    template = store_template(home, data, output_node) if data is not None else None
    with exclusive_lock(home / "models.lock"):
        settings = load_settings(home)
        recipe = _recipe(settings, workflow)
        if template is not None and recipe.lora is not None and "lora" not in template.placeholders:
            raise ArtelvynError("INVALID_GRAPH", "This recipe has an active LoRA, so the graph needs a lora placeholder")
        missing = [name for name in (template.placeholders if template else ()) if name.startswith("model.")
                   and name.removeprefix("model.") not in recipe.extra_models]
        if missing:
            raise ArtelvynError("INVALID_GRAPH", f"Register the weight for {missing[0]} with artelvyn model weight first")
        if template is not None and workflow == "sdxl-pose" and "pose_guide" not in template.placeholders:
            raise ArtelvynError("INVALID_GRAPH", "The pose recipe's graph needs pose_guide and controlnet placeholders")
        target = recipe.model_copy(update={"graph": template})
        _change_recipe(home, settings, workflow, target, settings.lora_history.get(workflow, ()))
        return target


def evaluate_registered_lora(home: Path, run_directory: Path, workflow: str, sha256: str, strength: float,
                             generate: Generator | None = None, context: StepContext | None = None) -> EvaluationReport:
    """Compare a registered LoRA with its base checkpoint on the run's held-out validation captions."""
    settings = load_settings(home)
    recipe = _recipe(settings, workflow)
    assert settings.comfy is not None
    record_path = _registration(home, sha256)
    if not record_path.is_file():
        raise ArtelvynError("NOT_FOUND", "Register the LoRA before evaluating it")
    record = RegisteredLoRA.model_validate_json(record_path.read_bytes())
    plan = verify_training_plan(run_directory.resolve(strict=True), checkpoint_hash=False)
    if record.base_sha256 != recipe.checkpoint.sha256 or record.dataset_manifest_sha256 != plan.dataset_manifest_sha256:
        raise ArtelvynError("INCOMPATIBLE_MODEL", "Evaluate the LoRA with its own training run and base checkpoint")
    if generate is None:
        context = context or StepContext(run_directory, 600, lambda: False, lambda message: None)
        generate = comfy_generator(settings.comfy, recipe.checkpoint, record.file, strength, 1024, context)
    report = evaluate_lora(run_directory.resolve(), sha256, record.base_sha256, strength, generate)
    store_report(home, report)
    return report


def activate_lora(home: Path, workflow: str, sha256: str, strength: float, *, require_evaluation: bool = True) -> ComfyRecipe:
    with exclusive_lock(home / "models.lock"):
        settings = load_settings(home)
        recipe = _recipe(settings, workflow)
        assert settings.comfy is not None
        record_path = _registration(home, sha256)
        if not record_path.is_file():
            raise ArtelvynError("NOT_FOUND", "Register the LoRA before activating it")
        record = RegisteredLoRA.model_validate_json(record_path.read_bytes())
        if record.file.sha256 != sha256 or record.base_sha256 != recipe.checkpoint.sha256:
            raise ArtelvynError("INCOMPATIBLE_MODEL", "The LoRA was trained from a different SDXL checkpoint")
        _validate_installed_weight(settings.comfy.model_root, record.file)
        report = load_report(home, sha256)
        if require_evaluation:
            if report is None or report.base_sha256 != recipe.checkpoint.sha256:
                raise ArtelvynError("EVALUATION_REQUIRED", "Run artelvyn training evaluate for this LoRA before activating it")
            if not report.passed:
                raise ArtelvynError("EVALUATION_FAILED", "The LoRA failed held-out evaluation: " + "; ".join(report.reasons))
            if abs(report.strength - strength) > 1e-9:
                raise ArtelvynError("EVALUATION_REQUIRED", f"The LoRA was evaluated at strength {report.strength}. Activate it at that strength")
        if recipe.lora == record.file and recipe.lora_strength == strength:
            return recipe
        update = LoRAActivation(previous=recipe.lora, previous_strength=recipe.lora_strength,
                                installed_sha256=sha256, installed_strength=strength,
                                evaluation_sha256=digest(encode(report)) if require_evaluation and report else None,
                                evaluation_waived=not require_evaluation)
        target = ComfyRecipe.model_validate({**recipe.model_dump(), "lora": record.file, "lora_strength": strength})
        _change_recipe(home, settings, workflow, target, (*settings.lora_history.get(workflow, ()), update))
        return target


def rollback_lora(home: Path, workflow: str) -> ComfyRecipe:
    with exclusive_lock(home / "models.lock"):
        settings = load_settings(home)
        recipe = _recipe(settings, workflow)
        assert settings.comfy is not None
        history = settings.lora_history.get(workflow, ())
        if not history:
            raise ArtelvynError("NOT_FOUND", "There is no prior recorded LoRA activation for this recipe")
        selected = history[-1]
        if (recipe.lora is None or recipe.lora.sha256 != selected.installed_sha256 or
                recipe.lora_strength != selected.installed_strength):
            raise ArtelvynError("CONFLICT", "The active recipe changed outside Artelvyn since its recorded activation")
        if selected.previous is not None:
            _validate_installed_weight(settings.comfy.model_root, selected.previous)
        restored = recipe.model_copy(update={"lora": selected.previous, "lora_strength": selected.previous_strength})
        _change_recipe(home, settings, workflow, restored, history[:-1])
        return restored
