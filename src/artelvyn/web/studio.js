"use strict";

const element = (id) => document.getElementById(id);
const fields = Object.fromEntries(["kind", "workflow", "name", "id", "style", "seed", "description", "target", "destination"]
  .map((name) => [name, element(`${name}-field`)]));
const kindNames = {
  "pixel-sprite": "Pixel sprite", watchtower: "Watchtower", "sprite-animation": "Sprite animation",
  "rigged-character": "Rigged character", "terrain-tileset": "Terrain tileset", "biome-layout": "Biome layout",
  "environment-prop": "Environment prop", "pbr-material": "PBR material", "sprite-effect": "Sprite effect", "painted-sprite": "Painted pixel sprite", "artcraft-render": "ArtCraft render", "sound-effect": "Sound effect",
  "training-dataset": "Training dataset",
  "retargeted-rig": "Retargeted rig", "parallax-background": "Parallax background", "asset-pack": "Asset pack",
  "rig-sprite-animation": "Animation from rig", "sprite-composite": "Equipment composite",
  "animation-composite": "Animated equipment",
  "tower-state": "Watchtower state",
  "atlas-animation": "Authored atlas animation",
  "authored-rig-animation": "Animation from GLB",
  "authored-rig-retarget": "Transfer GLB motion",
  "image-to-3d": "Image to 3D",
  "structure-transition": "Building transition",
  "mesh-refine": "Retopology and PBR bake",
};
const titles = {create: "Create asset", batch: "Batch workflows", queue: "Generation queue", library: "Asset library", references: "References",
  styles: "Style profiles"};
const rigKinds = ["rigged-character", "retargeted-rig"];
const authoredClipKinds = ["authored-rig-animation", "authored-rig-retarget"];
const clipKinds = ["sprite-animation", "rig-sprite-animation", ...authoredClipKinds, "animation-composite", "atlas-animation", "sprite-effect",
  "structure-transition"];
const equipmentKinds = ["pixel-sprite", "sprite-composite", "watchtower", "tower-state", "environment-prop", ...rigKinds, ...clipKinds];
const rigMotions = ["idle", "walk", "run", "attack", "hurt", "death", "jump", "block", "cast", "shoot"];
const loopingMotions = new Set(["idle", "walk", "run"]);
const rigDirections = ["n", "ne", "e", "se", "s", "sw", "w", "nw"];
const attachmentChoices = [["", "Base pivot"], ["left-hand", "Left hand"], ["right-hand", "Right hand"], ["head", "Head"],
  ["chest", "Chest"], ["hips", "Hips"], ["left-foot", "Left foot"], ["right-foot", "Right foot"]];
const rotationSteps = [1, 5, 15, 30, 45, 90].map((step) => [String(step), `${step}°`]);
const state = {
  token: "", scopes: new Set(), projects: [], project: null, workflows: [], styles: [], jobs: [], assets: [],
  view: "create", draft: null, editingJson: false, submission: null, activeJob: null, detail: null, plan: null,
  references: [], animationAssets: [], animationAssetsRequest: null,
  authoredRigs: [],
  blobUrls: new Map(), refreshPending: false, jobDisplayKey: "",
};
let modelModule;
let modelUrl;

function make(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function status(text, isError = false, id = "global-status") {
  const message = element(id);
  message.hidden = !text;
  message.textContent = text;
  message.classList.toggle("error", isError);
}

function options(select, entries, selected) {
  select.replaceChildren(...entries.map(([value, name]) => {
    const option = make("option", name);
    option.value = value;
    return option;
  }));
  if (entries.some(([value]) => value === selected)) select.value = selected;
}

function messageFromError(payload, fallback) {
  if (payload?.error?.message) return payload.error.message;
  if (Array.isArray(payload?.detail)) {
    return payload.detail.map(({loc, msg}) => `${loc.slice(1).join(".")} ${msg}`.trim()).join("\n");
  }
  return fallback;
}

async function request(path, {method = "GET", body, rawBody, blob = false, extraHeaders = {}} = {}) {
  const headers = {Authorization: `Bearer ${state.token}`, ...extraHeaders};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {method, headers, body: rawBody ?? (body === undefined ? undefined : JSON.stringify(body)),
    cache: "no-store", redirect: "error"});
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(messageFromError(payload, `Studio request failed (${response.status})`));
  }
  return blob ? response.blob() : response.json();
}

function projectPath(path) {
  return `/v1/projects/${encodeURIComponent(state.project.project_id)}${path}`;
}

function assetsPath(digest, project = state.project.project_id) {
  return `/v1/projects/${encodeURIComponent(project)}/assets/${encodeURIComponent(digest)}`;
}

function releaseImages() {
  resetModelPreview();
  for (const value of state.blobUrls.values()) {
    value.then((url) => URL.revokeObjectURL(url)).catch(() => {});
  }
  state.blobUrls.clear();
}

function imageUrl(digest, artifact, project) {
  return blobUrl(`${assetsPath(digest, project)}/artifacts/${encodeURIComponent(artifact)}`);
}

function blobUrl(url) {
  if (!state.blobUrls.has(url)) {
    state.blobUrls.set(url, request(url, {blob: true}).then((data) => URL.createObjectURL(data)).catch((error) => {
      state.blobUrls.delete(url);
      throw error;
    }));
  }
  return state.blobUrls.get(url);
}

function downloadFile(url, filename) {
  const link = make("a");
  link.href = url;
  link.download = filename;
  link.click();
}

function downloadJson(value, filename, maxBytes) {
  const blob = new Blob([JSON.stringify(value, null, 2) + "\n"], {type: "application/json"});
  if (blob.size > maxBytes) throw new Error("The JSON file exceeds the import size limit");
  const url = URL.createObjectURL(blob);
  downloadFile(url, filename);
  window.setTimeout(() => URL.revokeObjectURL(url), 5000);
}

async function busy(button, task, location = "global-status") {
  button.disabled = true;
  try {
    await task();
  } catch (error) {
    status(error.message, true, location);
  } finally {
    button.disabled = false;
  }
}

function fieldTemplate(kind) {
  const palette = state.styles.find((style) => style.style_id === fields.style.value)?.defaults.palette || [];
  const swatches = palette.slice(0, 2);
  const geometry = {
    "pixel-sprite": {native_px: [64, 64], generate_px: [768, 768], facing: "e"},
    watchtower: {footprint_m: 3.2, height_m: 7.5, levels: 2, roof: "gable"},
    "rigged-character": {height_m: 1.8, build: "standard", clips: ["idle", "walk"]},
    "environment-prop": {form: "pine", height_m: 4, footprint_m: 2},
    "pbr-material": {pattern: "stone", texture_px: 256},
    "parallax-background": {width_px: 480, height_px: 192, landscape: "forest", time_of_day: "dusk", season: "summer"},
    "terrain-tileset": {tile_px: 32, variants: 2},
    "biome-layout": {width: 24, height: 16, path_width: 3, layout: "road"},
    "sprite-effect": {pattern: "sparkle", frames: 12, duration_ms: 800},
    "training-dataset": {image_px: 512, matte: "#202020", pixel_art: true},
  }[kind];
  const template = geometry ? {geometry} : {};
  if (kind === "terrain-tileset") Object.assign(template, {
    base: {id: "moss", swatches, blocking: true},
    overlay: {id: "path", swatches: palette.length >= 4 ? palette.slice(2, 4) : [...swatches].reverse()},
  });
  if (kind === "sprite-animation") Object.assign(template, {
    character: {asset_id: "character-master", revision: 1},
    frames: [{source: {asset_id: "character-frame", revision: 1}, duration_ms: 150}],
  });
  if (kind === "biome-layout") template.terrain = {asset_id: "forest-terrain", revision: 1};
  if (kind === "training-dataset") template.items = [{source: {kind: "reference",
    reference_id: state.references[0]?.reference_id || "training-reference"}, training_rights: "", split: "train"}];
  if (kind === "retargeted-rig") Object.assign(template, {source: {asset_id: "motion-source", revision: 1},
    target: {asset_id: "character-target", revision: 1}, clips: ["walk"], sample_fps: 24});
  if (kind === "asset-pack") template.assets = [{asset_id: "first-asset", revision: 1}, {asset_id: "second-asset", revision: 1}];
  if (kind === "rig-sprite-animation") Object.assign(template, {clip: "walk", direction: "se", frame_count: 8, loop: true});
  if (authoredClipKinds.includes(kind)) Object.assign(template, {animation: 0, direction: "se", sprite_px: 96,
    frame_count: 8, frame_padding: 1.2, loop: false});
  if (kind === "authored-rig-retarget") Object.assign(template, {joint_map: {}, sample_fps: 30});
  if (kind === "sprite-composite") Object.assign(template, {base: {asset_id: "character-master", revision: 1},
    direction: "e", layers: [{name: "shield", source: {asset_id: "round-shield", revision: 1}, offset_px: [0, 0]}]});
  if (kind === "animation-composite") template.layers = [{name: "gear-1", offset_px: [0, 0]}];
  if (kind === "tower-state") Object.assign(template, {base: {asset_id: "watchtower", revision: 1}, state: "framed"});
  if (kind === "atlas-animation") Object.assign(template, {reference_id: state.references[0]?.reference_id || "authored-atlas",
    atlas_size_px: [128, 64], canvas_px: [64, 64], frames: [{region_px: [0, 0, 64, 64], duration_ms: 100},
      {region_px: [64, 0, 64, 64], duration_ms: 100}]});
  if (kind === "image-to-3d") Object.assign(template, {reference_id: "", resolution: 128, size_m: 1});
  if (kind === "mesh-refine") Object.assign(template, {source: {asset_id: "copper-lantern-refined", revision: 1},
    target_faces: 2000, symmetry: "none", preserve_sharp: false, texture_px: 1024});
  if (kind === "structure-transition") Object.assign(template, {start: {asset_id: "watchtower-foundation", revision: 1},
    end: {asset_id: "watchtower-framed", revision: 1}, direction: "se", style: "build-up", frame_count: 10, frame_ms: 90});
  return template;
}

function fillWorkflows(kind, selected) {
  const matches = state.workflows.filter((workflow) => workflow.kind === kind);
  options(fields.workflow, matches.map((workflow) => [workflow.workflow_id, workflow.workflow_id]), selected);
  inspectWorkflow();
}

function inspectWorkflow() {
  const workflow = state.workflows.find((item) => item.workflow_id === fields.workflow.value);
  element("workflow-version").textContent = workflow ? `v${workflow.version}` : "";
  element("workflow-steps").replaceChildren(...(workflow?.steps || []).map((step) => {
    const row = make("li");
    row.append(make("span", step.id.replaceAll("-", " "), "step-title"), make("span", step.resource, "step-chip"));
    return row;
  }));
  const palette = state.styles.find((style) => style.style_id === fields.style.value)?.defaults.palette || [];
  element("style-preview").hidden = !palette.length;
  element("swatches").replaceChildren(...palette.map((color) => {
    const label = make("span", undefined, "palette-item");
    const chip = make("canvas");
    chip.width = 14;
    chip.height = 14;
    chip.setAttribute("aria-hidden", "true");
    const context = chip.getContext("2d");
    context.fillStyle = color;
    context.fillRect(0, 0, chip.width, chip.height);
    label.append(chip, make("span", color));
    return label;
  }));
  updateReferencePicker();
}

function updateReferencePicker() {
  const picker = element("reference-field");
  const recipe = fields.workflow.value;
  const mesh = recipe === "triposr-mesh";
  const eligible = mesh || ["sdxl-pose", "sdxl-pixel", "sd15", "pixel-restore"].includes(recipe);
  element("seed-row").hidden = mesh;
  fields.seed.disabled = mesh;
  element("mesh-size-row").hidden = !mesh;
  element("mesh-resolution-row").hidden = !mesh;
  const meshSize = element("mesh-size");
  const meshResolution = element("mesh-resolution");
  const meshTexture = element("mesh-texture");
  const meshBudget = element("mesh-budget");
  const meshCleanup = element("mesh-cleanup");
  const meshSource = element("mesh-source");
  element("mesh-texture-row").hidden = !mesh;
  element("mesh-budget-row").hidden = !mesh;
  element("mesh-cleanup-row").hidden = !mesh;
  element("mesh-source-row").hidden = !mesh;
  meshSize.disabled = !mesh;
  meshResolution.disabled = !mesh;
  meshTexture.disabled = !mesh;
  meshBudget.disabled = !mesh;
  meshCleanup.disabled = !mesh;
  meshSource.disabled = !mesh;
  meshSize.required = mesh;
  if (mesh) {
    const size = state.draft?.size_m;
    meshSize.value = size === null ? "" : size ?? 1;
    meshResolution.value = state.draft?.resolution ?? 128;
    meshTexture.value = state.draft?.texture_px ?? "";
    meshBudget.value = state.draft?.triangle_budget ?? "";
    meshCleanup.checked = Boolean(state.draft?.surface_cleanup);
    meshSource.checked = state.draft?.output?.editable === "blender";
  }
  element("reference-row").hidden = !eligible;
  picker.required = mesh;
  if (!eligible) return;
  const pose = recipe === "sdxl-pose";
  element("reference-label").textContent = mesh ? "Transparent reference image" : pose ? "Pose guide" : "Source image";
  let previous = state.draft?.generation?.init_image || "";
  if (pose) previous = state.draft?.pose?.reference_id || "";
  if (mesh) previous = state.draft?.reference_id || "";
  const rows = [["", mesh ? "Choose a registered cutout" : "No source selected"],
    ...state.references.map((item) => [item.reference_id,
      mesh && !item.commercial_use_reviewed ? `${item.reference_id} · rights review needed for export` : item.reference_id])];
  if (previous && !rows.some(([value]) => value === previous)) rows.push([previous, `${previous} · unavailable`]);
  options(picker, rows, previous);
}

function animationField(name, value, settings, change) {
  const label = make("label", name);
  const input = document.createElement(settings.choices ? "select" : "input");
  input.setAttribute("aria-label", name);
  if (settings.choices) {
    options(input, settings.choices, value);
    input.required = Boolean(settings.required);
  } else Object.assign(input, settings, settings.type === "checkbox" ? {checked: value} : {value});
  if (settings.type === "checkbox") {
    label.classList.add("checkbox");
    label.prepend(input);
  } else {
    label.append(input);
  }
  input.addEventListener("change", () => {
    if (state.editingJson) return;
    change(settings.type === "checkbox" ? input.checked : settings.type === "number" ? input.valueAsNumber : input.value);
    element("resolved-panel").hidden = true;
    writeJson();
  });
  return label;
}

function revisionField(name, kinds, selected, change) {
  const key = (asset) => asset ? `${asset.asset_id}@${asset.revision}` : "";
  const current = key(selected);
  const byRevision = new Map(state.animationAssets.filter(({kind}) => kinds.includes(kind)).map((item) => [key(item.asset), item]));
  const choices = [["", "Choose an approved revision"], ...Array.from(byRevision, ([value, item]) =>
    [value, `${item.name} · ${item.asset.asset_id} r${item.asset.revision}`])];
  if (current && !byRevision.has(current)) choices.push([current, `${selected.asset_id} r${selected.revision}`]);
  return animationField(name, current, {choices, required: true}, (value) =>
    change(value === current ? selected : byRevision.get(value)?.asset));
}

function authoredRigFields(draft, update, choices) {
  const grid = make("div", undefined, "fields");
  const retarget = draft.kind === "authored-rig-retarget";
  const sourceKey = retarget ? "source_rig_id" : "rig_id";
  const sourceId = draft[sourceKey];
  const source = state.authoredRigs.find((rig) => rig.rig_id === sourceId);
  const target = retarget ? state.authoredRigs.find((rig) => rig.rig_id === draft.target_rig_id) : null;
  function rigPicker(label, key, available, onChange) {
    const current = draft[key] || "";
    const rigs = [["", "Choose a registered GLB"], ...available.map((rig) => [rig.rig_id, rig.rig_id])];
    if (current && !rigs.some(([id]) => id === current)) rigs.push([current, current]);
    const picker = animationField(label, current, {choices: rigs, required: true}, (value) => {
      state.draft[key] = value || undefined;
      onChange();
      if (retarget) {
        state.draft.joint_map = {};
        delete state.draft.root_motion;
        delete state.draft.limbs;
      }
      renderAnimationOptions();
      element("animation-fields").querySelector(`select[aria-label="${label}"]`)?.focus();
    });
    picker.classList.add("wide");
    return picker;
  }
  grid.append(rigPicker(retarget ? "Source rig" : "Registered rig", sourceKey, state.authoredRigs.filter((rig) => rig.animations.length), () => {
    state.draft.animation = 0;
    if (!retarget) delete state.draft.attachments;
  }));
  if (retarget) grid.append(rigPicker("Target rig", "target_rig_id", state.authoredRigs, () => { delete state.draft.attachments; }));
  const motions = source?.animations.map(({index, name, duration_ms}) => [String(index), `${name} · ${duration_ms} ms`]) || [];
  const motion = String(draft.animation ?? 0);
  if (motions.length && !motions.some(([id]) => id === motion)) motions.push([motion, `Animation ${motion}`]);
  grid.append(animationField("Source animation", motion, {choices: motions, required: true}, (value) => update("animation")(Number(value))),
    animationField("Facing", draft.direction || "se", choices(rigDirections), update("direction")),
    animationField("Sprite size in pixels", draft.sprite_px ?? 96, {type: "number", min: 32, max: 256, required: true}, update("sprite_px")),
    animationField("Frame count", draft.frame_count ?? 8, {type: "number", min: 4, max: 32, required: true}, update("frame_count")),
    animationField("Frame padding", draft.frame_padding ?? 1.2, {type: "number", min: 1.05, max: 4, step: "any", required: true},
      update("frame_padding")), animationField("Loop", draft.loop ?? false, {type: "checkbox"}, update("loop")));
  if (!state.authoredRigs.length && !draft.rig_id) {
    grid.append(make("p", "Use artelvyn rig register to add a GLB to this project.", "muted wide"));
  }
  if (retarget) {
    grid.append(animationField("Samples per second", draft.sample_fps ?? 30, {type: "number", min: 12, max: 60, required: true}, update("sample_fps")));
    if (source && target) grid.append(jointMappingFields(draft, source, target));
  }
  return grid;
}

function jointMappingFields(draft, source, target) {
  const group = make("fieldset", undefined, "animation-layer wide");
  group.append(make("legend", "Joint mapping"));
  const pairs = Object.entries(draft.joint_map || {});
  const from = new Set(pairs.map(([original]) => original));
  const to = new Set(pairs.map(([, mapped]) => mapped));
  const grid = make("div", undefined, "fields");
  const picker = (name, available) => {
    const label = make("label", name);
    const field = make("select");
    field.setAttribute("aria-label", name);
    options(field, [["", "Choose a joint"], ...available.map((joint) => [joint, joint])]);
    label.append(field);
    grid.append(label);
    return field;
  };
  const originalJoint = picker("Source joint", source.joints.filter((joint) => !from.has(joint)));
  const targetJoint = picker("Target joint", target.joints.filter((joint) => !to.has(joint)));
  const add = layerButton("Add joint mapping", () => {
    state.draft.joint_map = {...state.draft.joint_map, [originalJoint.value]: targetJoint.value};
  });
  add.disabled = true;
  for (const select of [originalJoint, targetJoint]) {
    select.addEventListener("change", () => { add.disabled = !originalJoint.value || !targetJoint.value; });
  }
  const match = make("button", "Match joint names", "secondary");
  match.type = "button";
  match.addEventListener("click", async () => {
    if (state.editingJson) return;
    match.disabled = true;
    try {
      const query = new URLSearchParams({source_rig_id: source.rig_id, target_rig_id: target.rig_id});
      const suggestion = await request(projectPath(`/rigs/joint-map?${query}`));
      const taken = new Set(Object.values(state.draft.joint_map || {}));
      const additions = Object.entries(suggestion.joint_map).filter(([original, mapped]) =>
        !(original in (state.draft.joint_map || {})) && !taken.has(mapped));
      state.draft.joint_map = {...state.draft.joint_map, ...Object.fromEntries(additions)};
      writeJson();
      renderAnimationOptions();
      element("resolved-panel").hidden = true;
      status(`Matched ${additions.length} joints by name. ${suggestion.unmatched_source.length} source joints remain unmapped. Review each pair.`);
    } catch (error) {
      status(error.message, true);
      match.disabled = false;
    }
  });
  group.append(grid, add, match);
  if (pairs.length) {
    const list = make("ul", undefined, "joint-map-list");
    for (const [original, mapped] of pairs) {
      const row = make("li");
      const remove = layerButton("Remove", () => {
        delete state.draft.joint_map[original];
        if (state.draft.root_motion?.joint === original) delete state.draft.root_motion;
        if (state.draft.limbs) {
          state.draft.limbs = state.draft.limbs.filter((limb) => limb.effector !== mapped);
          if (!state.draft.limbs.length) delete state.draft.limbs;
        }
      });
      remove.setAttribute("aria-label", `Remove mapping for ${original}`);
      row.append(make("span", `${original} → ${mapped}`), remove);
      list.append(row);
    }
    group.append(list);
    const root = draft.root_motion;
    group.append(animationField("Root motion", root?.joint || "", {choices: [["", "In place"], ...pairs.map(([joint]) => [joint, joint])]},
      (joint) => {
        if (joint) state.draft.root_motion = {joint, scale: root?.scale ?? 1};
        else delete state.draft.root_motion;
        renderAnimationOptions();
        element("animation-fields").querySelector('select[aria-label="Root motion"]')?.focus();
      }));
    if (root) group.append(animationField("Root motion scale", root.scale ?? 1,
      {type: "number", min: 0, max: 10, step: "any", required: true}, (factor) => { state.draft.root_motion.scale = factor; }));
    const limbs = Array.isArray(draft.limbs) ? draft.limbs : [];
    const limbFields = make("div", undefined, "fields");
    limbs.forEach((limb, index) => {
      limbFields.append(animationField(`Limb ${index + 1} end joint`, limb.effector, {choices: pairs.map(([, mapped]) => [mapped, mapped])},
        (value) => { state.draft.limbs[index] = {...limb, effector: value}; }),
      animationField(`Limb ${index + 1} stays above floor`, limb.floor ?? true, {type: "checkbox"},
        (value) => { state.draft.limbs[index] = {...limb, floor: value}; }),
      layerButton(`Remove limb ${index + 1}`, () => {
        state.draft.limbs.splice(index, 1);
        if (!state.draft.limbs.length) delete state.draft.limbs;
      }));
    });
    const unused = pairs.map(([, mapped]) => mapped).filter((joint) => !limbs.some((limb) => limb.effector === joint));
    group.append(make("p", "Limb constraints bend a foot or hand's two parent joints so it follows the source path at the target's limb length.", "muted"),
      limbFields);
    if (limbs.length < 4 && unused.length) {
      group.append(layerButton("Add limb constraint", () => { state.draft.limbs = [...limbs, {effector: unused[0], floor: true}]; }));
    }
  }
  return group;
}

function renderAnimationOptions() {
  const section = element("animation-options");
  const panel = element("animation-fields");
  const draft = state.draft;
  panel.replaceChildren();
  section.hidden = !draft || !["rig-sprite-animation", "animation-composite", ...authoredClipKinds].includes(draft.kind);
  if (section.hidden) return;
  element("animation-search").parentElement.hidden = authoredClipKinds.includes(draft.kind);
  const update = (key) => (value) => { state.draft[key] = value; };
  const choices = (values) => ({choices: values.map((value) => [value, value])});
  if (authoredClipKinds.includes(draft.kind)) {
    panel.append(authoredRigFields(draft, update, choices));
    return;
  }
  if (draft.kind === "rig-sprite-animation") {
    const rig = revisionField("Approved rig", rigKinds, draft.source, update("source"));
    rig.classList.add("wide");
    const grid = make("div", undefined, "fields");
    const loop = animationField("Loop", draft.loop ?? loopingMotions.has(draft.clip || "walk"), {type: "checkbox"}, update("loop"));
    grid.append(rig, animationField("Motion", draft.clip || "walk", choices(rigMotions), (value) => {
      state.draft.clip = value;
      state.draft.loop = loopingMotions.has(value);
      loop.querySelector("input").checked = state.draft.loop;
    }), animationField("Facing", draft.direction || "se", choices(rigDirections), update("direction")),
    animationField("Frame count", draft.frame_count ?? 8, {type: "number", min: 4, max: 32, required: true}, update("frame_count")), loop);
    panel.append(grid);
    return;
  }
  panel.append(revisionField("Approved base clip", clipKinds, draft.base, update("base")));
  const layers = Array.isArray(draft.layers) ? draft.layers : [];
  layers.forEach((layer, index) => {
    if (!layer || typeof layer !== "object") return;
    const group = make("fieldset", undefined, "animation-layer");
    const grid = make("div", undefined, "fields");
    group.append(make("legend", `Equipment layer ${index + 1}`), grid);
    const changeLayer = (key) => (value) => { layer[key] = value; };
    const source = revisionField("Approved gear", equipmentKinds, layer.source, (value) => {
      layer.source = value;
      delete layer.artifact;
    });
    source.classList.add("wide");
    grid.append(source, animationField("Layer name", layer.name || "", {required: true, pattern: "[a-z0-9]+(-[a-z0-9]+)*", maxLength: 80},
      changeLayer("name")), animationField("Attach to", layer.attachment || "", {choices: attachmentChoices}, (value) => {
      if (value) layer.attachment = value;
      else {
        delete layer.attachment;
        delete layer.rotation;
      }
      renderAnimationOptions();
    }), animationField("Layer order", layer.depth || "in-front", {choices: [["in-front", "In front of body"], ["behind", "Behind body"]]},
    changeLayer("depth")));
    ["Horizontal offset", "Vertical offset"].forEach((name, axis) => {
      grid.append(animationField(name, layer.offset_px?.[axis] ?? 0, {type: "number", min: -1024, max: 1024, required: true}, (value) => {
        layer.offset_px = [...(layer.offset_px || [0, 0])];
        layer.offset_px[axis] = value;
      }));
    });
    if (layer.attachment) {
      grid.append(animationField("Rotate with joint", Boolean(layer.rotation), {type: "checkbox"}, (value) => {
        if (value) layer.rotation = {reference_frame: 0, step_deg: 15};
        else delete layer.rotation;
        renderAnimationOptions();
      }));
    }
    if (layer.attachment && layer.rotation) {
      grid.append(animationField("Gear drawn for frame", layer.rotation.reference_frame ?? 0, {type: "number", min: 0, max: 127, required: true},
        (value) => { layer.rotation = {...layer.rotation, reference_frame: value}; }),
      animationField("Angle step", String(layer.rotation.step_deg ?? 15), {choices: rotationSteps},
        (value) => { layer.rotation = {...layer.rotation, step_deg: Number(value)}; }));
    }
    if (layers.length > 1) group.append(layerButton("Remove layer", () => layers.splice(index, 1)));
    panel.append(group);
  });
  if (layers.length < 8) panel.append(layerButton("Add equipment layer", () => {
    const names = new Set(layers.map((layer) => layer?.name));
    const name = Array.from({length: 8}, (_, index) => `gear-${index + 1}`).find((candidate) => !names.has(candidate));
    state.draft.layers = [...layers, {name}];
  }));
}

function layerButton(text, edit) {
  const button = make("button", text, "secondary");
  button.type = "button";
  button.addEventListener("click", () => {
    if (state.editingJson) return;
    edit();
    writeJson();
    renderAnimationOptions();
    element("resolved-panel").hidden = true;
  });
  return button;
}

async function refreshAnimationAssets() {
  if (element("animation-options").hidden) return;
  if (authoredClipKinds.includes(state.draft?.kind)) {
    const project = state.project;
    const rigs = await request(projectPath("/rigs"));
    if (state.project === project && authoredClipKinds.includes(state.draft?.kind)) {
      state.authoredRigs = rigs;
      renderAnimationOptions();
    }
    return;
  }
  const params = new URLSearchParams({decision: "approved", limit: "100"});
  const search = element("animation-search").value.trim();
  if (search) params.set("query", search);
  const pending = request(projectPath(`/assets?${params}`));
  state.animationAssetsRequest = pending;
  const assets = await pending;
  if (state.animationAssetsRequest !== pending) return;
  state.animationAssets = assets;
  renderAnimationOptions();
}

function writeJson() {
  element("spec-editor").value = JSON.stringify(state.draft, null, 2);
  state.editingJson = false;
}

function updateDraft() {
  if (!state.project || state.editingJson) return;
  const recipe = fields.workflow.value;
  const editable = ["pixel-sprite", "sprite-composite"].includes(fields.kind.value);
  element("editable-row").hidden = !editable;
  const generation = {...state.draft?.generation, recipe};
  if (fields.seed.value === "" || recipe === "triposr-mesh") delete generation.seed;
  else generation.seed = Number(fields.seed.value);
  if (recipe === "sdxl-pose") delete generation.init_image;
  if (recipe === "sdxl-pose" && !state.draft?.pose) {
    state.draft.pose = {character: {asset_id: "character-master", revision: 1}, reference_id: "pose-guide", strength: 0.9};
  } else if (recipe !== "sdxl-pose" && state.draft?.pose) {
    delete state.draft.pose;
  }
  state.draft = {...state.draft, project_id: state.project.project_id, kind: fields.kind.value, name: fields.name.value,
    asset_id: fields.id.value, description: fields.description.value, style_id: fields.style.value, generation,
    output: {...state.draft?.output, target: fields.target.value, destination: fields.destination.value}};
  if (editable && element("editable-field").checked) state.draft.output.editable = "openraster";
  else if (recipe === "triposr-mesh" && element("mesh-source").checked) state.draft.output.editable = "blender";
  else delete state.draft.output.editable;
  writeJson();
  updateReferencePicker();
}

function applySpec(spec) {
  if (!spec || Array.isArray(spec) || typeof spec !== "object") throw new Error("Choose a valid asset specification object");
  if (spec.project_id !== state.project.project_id) throw new Error("This specification belongs to a different project");
  if (!state.workflows.some((workflow) => workflow.kind === spec.kind)) throw new Error("The studio does not list this asset type");
  if (spec.generation?.recipe && !state.workflows.some((workflow) => workflow.kind === spec.kind &&
      workflow.workflow_id === spec.generation.recipe)) throw new Error("This workflow cannot produce the selected asset type");
  state.draft = spec;
  fields.kind.value = spec.kind;
  fields.name.value = spec.name || "";
  fields.id.value = spec.asset_id || "";
  fields.description.value = spec.description || "";
  fields.seed.value = spec.generation?.seed ?? "";
  fields.style.value = spec.style_id || "";
  fields.target.value = spec.output?.target || "standard";
  fields.destination.value = spec.output?.destination || fields.destination.options[0]?.value || "";
  element("editable-row").hidden = !["pixel-sprite", "sprite-composite"].includes(fields.kind.value);
  element("editable-field").checked = spec.output?.editable === "openraster";
  fillWorkflows(spec.kind, spec.generation?.recipe);
  element("resolved-panel").hidden = true;
  writeJson();
  updateReferencePicker();
  renderAnimationOptions();
  refreshAnimationAssets().catch((error) => status(error.message, true));
}

function readSpec() {
  if (state.editingJson) applySpec(JSON.parse(element("spec-editor").value));
  if (!element("asset-form").reportValidity()) throw new Error("Complete the required asset fields");
  if (!fields.style.value) throw new Error("Choose a registered style profile");
  updateDraft();
  return state.draft;
}

async function connect(desktopToken, preferredProject) {
  state.token = desktopToken || element("access-token").value.trim();
  const [capabilities, projects, workflows] = await Promise.all([request("/v1/capabilities"), request("/v1/projects"), request("/v1/workflows")]);
  if (!projects.length) {
    if (!desktopToken) throw new Error("Register a game folder with artelvyn project init before opening the studio");
    element("connect-title").textContent = "Open a game project";
    for (const id of ["connect-instructions", "access-token-row", "connect-button"]) element(id).hidden = true;
    element("desktop-welcome").hidden = false;
    status("", false, "connect-error");
    return;
  }
  state.scopes = new Set(capabilities.scopes);
  state.projects = projects;
  state.workflows = workflows;
  options(element("project-picker"), projects.map((project) => [project.project_id, project.project_id]),
    preferredProject || capabilities.project_id);
  const sortedKinds = [...new Set(workflows.map((workflow) => workflow.kind))];
  options(fields.kind, sortedKinds.map((kind) => [kind, kindNames[kind] || kind]), "pixel-sprite");
  await chooseProject(element("project-picker").value);
  element("access-token").value = "";
  element("connect-dialog").close();
  element("workspace").hidden = false;
  element("workspace").inert = false;
  element("disconnect").hidden = Boolean(desktopToken);
  const initialView = new URLSearchParams(location.search).get("view");
  const defaultView = desktopToken && !state.styles.length ? "styles" : "create";
  openView(Object.hasOwn(titles, initialView) ? initialView : defaultView);
  refreshHardware();
}

async function refreshHardware() {
  if (!state.token || document.hidden) return;
  try {
    const {gpus} = await request("/v1/hardware");
    const primary = gpus[0];
    element("hardware-state").textContent = primary ? `${primary.name} · ${primary.free_mib} MiB free` : "GPU telemetry unavailable";
  } catch {
    element("hardware-state").textContent = "GPU telemetry unavailable";
  }
}

async function chooseProject(projectId) {
  const project = state.projects.find((value) => value.project_id === projectId);
  if (!project) throw new Error("Unknown project");
  releaseImages();
  if (element("asset-detail").open) element("asset-detail").close();
  state.project = project;
  state.activeJob = null;
  state.assets = [];
  state.animationAssets = [];
  state.animationAssetsRequest = null;
  state.authoredRigs = [];
  element("animation-search").value = "";
  state.jobs = [];
  state.jobDisplayKey = "";
  thumbnails.disconnect();
  element("asset-search").value = "";
  for (const id of ["asset-cards", "jobs-list", "job-info", "reference-list"]) element(id).replaceChildren();
  state.submission = null;
  state.draft = null;
  batchComposer.leaveSpecEdit();
  element("reference-form").reset();
  [state.styles, state.references] = await Promise.all([request(projectPath("/styles")), request(projectPath("/references"))]);
  element("project-label").textContent = project.project_id;
  showStyleProfiles();
  const destinations = Object.keys(project.destinations);
  options(fields.destination, destinations.map((alias) => [alias, alias]));
  options(element("export-destination"), destinations.map((alias) => [alias, alias]));
  fields.name.value = "";
  fields.id.value = "";
  fields.seed.value = "";
  fields.description.value = "";
  fields.target.value = "standard";
  element("editable-field").checked = false;
  rebuildKind();
  element("validate").disabled = !state.scopes.has("generate");
  element("submit").disabled = !state.scopes.has("generate");
  element("reference-form").hidden = !state.scopes.has("reference.write");
  element("style-actions").hidden = !state.scopes.has("style.write");
  element("style-editor").readOnly = !state.scopes.has("style.write");
  await refreshView();
}

function rebuildKind() {
  state.draft = fieldTemplate(fields.kind.value);
  element("mesh-source").checked = false;
  state.editingJson = false;
  fillWorkflows(fields.kind.value);
  element("resolved-panel").hidden = true;
  updateDraft();
  renderAnimationOptions();
}

function openView(view) {
  state.view = view;
  for (const id of Object.keys(titles)) element(`${id}-view`).hidden = id !== view;
  for (const button of document.querySelectorAll("[data-view]")) {
    if (button.dataset.view === view) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  element("view-title").textContent = titles[view];
  status("");
  refreshView().catch((error) => status(error.message, true));
}

async function refreshView() {
  if (!state.project) return;
  if (state.view === "library") await refreshLibrary();
  else if (state.view === "queue") await refreshJobs();
  else if (state.view === "references") await refreshReferences();
  else if (state.view === "styles") await refreshStyles();
  else if (state.view === "create") await refreshAnimationAssets();
  else if (state.view === "batch") await batchComposer.refresh();
}

function showStyleProfiles(selected) {
  const choices = state.styles.map((style) => [style.style_id, `${style.style_id} · ${style.version}`]);
  options(fields.style, choices, fields.style.value);
  options(element("style-profile-picker"), choices, selected);
  showStyleProfile();
}

function styleDraft() {
  return {schema_version: "1.0.0", project_id: state.project.project_id, style_id: "new-style", version: "1.0.0",
    defaults: {palette: ["#252B31", "#586D79", "#A9B7BE", "#E7D5A4"]}};
}

function showStyleProfile() {
  const choice = element("style-profile-picker").value;
  const current = state.styles.find((style) => style.style_id === choice);
  const profile = current || (state.scopes.has("style.write") ? styleDraft() : null);
  element("style-editor").value = profile ? JSON.stringify(profile, null, 2) : "";
  element("next-style-version").disabled = !current;
}

async function refreshStyles(selected = element("style-profile-picker").value) {
  const project = state.project;
  const profiles = await request(projectPath("/styles"));
  if (state.project !== project) return;
  state.styles = profiles;
  showStyleProfiles(selected);
  inspectWorkflow();
}

async function refreshReferences() {
  const project = state.project;
  const references = await request(projectPath("/references"));
  if (state.project !== project) return;
  state.references = references;
  updateReferencePicker();
  element("reference-count").textContent = `${references.length} registered`;
  const body = element("reference-list");
  body.replaceChildren(...(references.length ? references.map((reference) => {
    const item = make("div", undefined, "reference-item");
    const img = make("img");
    img.alt = "";
    const bound = `/v1/projects/${encodeURIComponent(project.project_id)}/references/${encodeURIComponent(reference.reference_id)}`;
    blobUrl(bound).then((url) => { img.src = url; }).catch(() => {});
    const desc = make("div");
    desc.append(make("strong", reference.reference_id), make("p", reference.rights));
    if (reference.commercial_use_reviewed) desc.append(make("p", "Commercial use reviewed", "muted"));
    item.append(img, desc);
    return item;
  }) : [make("p", "No images have been registered for this project.", "muted")]));
}

async function refreshJobs() {
  const project = state.project;
  const jobs = await request(projectPath("/jobs"));
  if (state.project !== project) return;
  if (!state.activeJob && jobs.length) state.activeJob = jobs[0].job_id;
  const requested = state.activeJob;
  let selected = jobs.find((job) => job.job_id === requested);
  if (requested && !selected) {
    selected = await request(`/v1/jobs/${requested}?project_id=${encodeURIComponent(project.project_id)}`);
    if (state.project !== project || state.activeJob !== requested) return;
  }
  state.jobs = jobs;
  const active = jobs.filter((job) => ["queued", "running"].includes(job.state)).length;
  element("queue-badge").hidden = active === 0;
  element("queue-badge").textContent = active;
  element("jobs-count").textContent = `${jobs.length} recent`;
  const displayKey = JSON.stringify([requested, selected, jobs]);
  if (displayKey === state.jobDisplayKey) return;
  const rows = jobs.map((job) => {
    const row = make("button", undefined, "queue-job");
    row.type = "button";
    row.setAttribute("aria-pressed", String(job.job_id === state.activeJob));
    row.append(make("span", job.asset_id), make("span", job.state, `job-state state-${job.state}`));
    row.addEventListener("click", () => {
      state.activeJob = job.job_id;
      refreshJobs().catch((error) => status(error.message, true));
    });
    return row;
  });
  element("jobs-list").replaceChildren(...(rows.length ? rows : [make("p", "No jobs have been submitted.", "muted")]));
  await renderJob(selected);
  if (state.project === project && state.view === "queue") state.jobDisplayKey = displayKey;
}

async function renderJob(job) {
  const panel = element("job-info");
  element("cancel-job").hidden = !job || !state.scopes.has("generate") || !["running", "queued"].includes(job.state);
  if (!job) {
    panel.replaceChildren(make("p", "Select a job to view its activity.", "muted"));
    return;
  }
  const project = state.project;
  const events = await request(`/v1/jobs/${job.job_id}/events`);
  if (state.project !== project || state.activeJob !== job.job_id) return;
  panel.replaceChildren(make("h3", job.asset_id), make("p", `Stage ${job.stage}`, "muted"));
  if (job.error?.message) panel.append(make("p", job.error.message, "status-message error"));
  if (job.state === "succeeded") {
    const open = make("button", "Open result", "secondary");
    open.type = "button";
    open.addEventListener("click", () => busy(open, async () => {
      const result = await request(`/v1/jobs/${job.job_id}/manifest`);
      await openAsset(result.manifest_digest);
    }));
    panel.append(open);
  }
  const list = make("ol", undefined, "event-list");
  for (const event of events.slice(-30).reverse()) {
    const item = make("li", event.message);
    item.append(make("small", new Date(event.at).toLocaleTimeString()));
    list.append(item);
  }
  panel.append(list);
}

const thumbnails = new IntersectionObserver((entries) => {
  for (const entry of entries.filter((value) => value.isIntersecting)) {
    const img = entry.target;
    thumbnails.unobserve(img);
    imageUrl(img.dataset.manifest, img.dataset.hash, img.dataset.project).then((url) => { img.src = url; }).catch(() => {});
  }
}, {rootMargin: "150px"});

async function refreshLibrary() {
  const project = state.project;
  if (!project) return;
  const search = element("asset-search");
  const query = search.value.trim();
  const params = new URLSearchParams(query ? {query, limit: 100} : {limit: 30});
  const assets = await request(projectPath(`/assets?${params}`));
  if (state.project === project && search.value.trim() === query) {
    state.assets = assets;
    renderLibrary();
  }
}

function renderLibrary(filterLocally = false) {
  thumbnails.disconnect();
  const query = filterLocally ? element("asset-search").value.trim().toLowerCase() : "";
  const results = state.assets.filter((item) => `${item.name} ${item.asset.asset_id}`.toLowerCase().includes(query));
  element("assets-count").textContent = `${results.length} ${results.length === 1 ? "asset" : "assets"}`;
  const cards = results.map((item) => {
    const card = make("button", undefined, "asset-card");
    card.type = "button";
    const thumbnail = make("div", undefined, "thumbnail");
    if (item.preview_sha256) {
      const img = make("img");
      img.alt = "";
      img.dataset.manifest = item.manifest_digest;
      img.dataset.hash = item.preview_sha256;
      img.dataset.project = state.project.project_id;
      thumbnail.append(img);
      thumbnails.observe(img);
    }
    const summary = make("div", undefined, "asset-card-info");
    const meta = make("div", undefined, "asset-card-meta");
    const decision = item.decision || (item.qa_passed ? "review" : "failed");
    meta.append(make("small", `${kindNames[item.kind] || item.kind} · r${item.asset.revision}`),
      make("span", decision, `asset-status state-${decision}`));
    summary.append(make("strong", item.name), meta);
    card.append(thumbnail, summary);
    card.addEventListener("click", () => busy(card, () => openAsset(item.manifest_digest)));
    return card;
  });
  element("asset-cards").replaceChildren(...(cards.length ? cards : [make("p", "No assets match this view.", "muted")]));
}

async function openAsset(digest) {
  const project = state.project.project_id;
  const manifest = await request(assetsPath(digest, project));
  if (state.project.project_id !== project) return;
  state.detail = {manifest, digest, project};
  const spec = manifest.resolved_spec.spec;
  element("asset-title").textContent = spec.name;
  element("asset-subtitle").textContent = `${manifest.asset.asset_id} · revision ${manifest.asset.revision}`;
  const preferred = manifest.artifacts.find((artifact) => artifact.role === "preview") ||
    manifest.artifacts.find((artifact) => artifact.media_type === "image/png");
  options(element("artifact-picker"), manifest.artifacts.map((artifact, index) => [String(index), artifact.path]),
    String(manifest.artifacts.indexOf(preferred)));
  const findings = manifest.qa.findings;
  element("findings").replaceChildren(...(findings.length ? findings.map((finding) => make("li", finding.message, finding.severity)) :
    [make("li", manifest.qa.passed ? "Automated checks passed" : "Automated checks failed")]));
  const licenses = manifest.provenance.licenses;
  element("licenses-details").hidden = !licenses.length;
  element("licenses").replaceChildren(...licenses.map((license) => make("li", license.identifier +
    (license.commercial_use_reviewed ? " · reviewed" : " · export review required"))));
  element("review-controls").hidden = !state.scopes.has("review");
  element("approve-asset").disabled = !manifest.qa.passed;
  element("review-note").value = "";
  element("export-controls").hidden = !state.scopes.has("export.plan");
  clearPlan();
  const comparing = manifest.artifacts.filter((artifact) => artifact.media_type === "image/png");
  const revisionImages = state.assets.filter((item) => item.asset.asset_id === manifest.asset.asset_id &&
    item.manifest_digest !== digest && item.preview_sha256);
  const choices = [["", "None"], ...comparing.map((artifact) => [`${digest}:${artifact.sha256}`, artifact.path]),
    ...revisionImages.map((item) => [`${item.manifest_digest}:${item.preview_sha256}`, `Revision ${item.asset.revision}`])];
  element("compare-row").hidden = choices.length <= 2;
  options(element("compare-picker"), choices);
  element("compare-frame").hidden = true;
  element("compare-image").removeAttribute("src");
  status("", false, "artifact-status");
  if (!element("asset-detail").open) element("asset-detail").showModal();
  await renderArtifact();
}

function selectedArtifact() {
  return state.detail?.manifest.artifacts[Number(element("artifact-picker").value)];
}

async function renderComparison() {
  const detail = state.detail;
  const picker = element("compare-picker");
  const selection = picker.value;
  const frame = element("compare-frame");
  const img = element("compare-image");
  frame.hidden = true;
  img.removeAttribute("src");
  if (!detail || !selection) return;
  const [digest, sha] = selection.split(":");
  const url = await imageUrl(digest, sha, detail.project);
  if (state.detail !== detail || picker.value !== selection) return;
  img.src = url;
  img.alt = picker.selectedOptions[0]?.textContent || "Comparison image";
  frame.hidden = false;
}

async function renderArtifact() {
  const detail = state.detail;
  const artifact = selectedArtifact();
  const img = element("detail-image");
  const message = element("no-preview");
  resetModelPreview();
  img.hidden = true;
  img.removeAttribute("src");
  message.textContent = "Preview unavailable";
  message.hidden = false;
  if (artifact?.media_type === "model/gltf-binary") {
    await renderModel(detail, artifact, message);
    return;
  }
  if (artifact?.media_type !== "image/png") return;
  const url = await imageUrl(detail.digest, artifact.sha256, detail.project);
  if (state.detail !== detail || selectedArtifact() !== artifact) return;
  img.src = url;
  img.alt = artifact.path;
  img.hidden = false;
  message.hidden = true;
}

function resetModelPreview() {
  const frame = element("model-frame");
  frame.firstElementChild?.pause();
  frame.replaceChildren();
  frame.hidden = true;
  element("model-controls").hidden = true;
  if (modelUrl) URL.revokeObjectURL(modelUrl);
  modelUrl = undefined;
}

async function renderModel(detail, artifact, message) {
  message.textContent = "Loading 3D preview…";
  modelModule ??= import("./model-viewer.min.js").catch((error) => {
    modelModule = undefined;
    throw error;
  });
  const path = `${assetsPath(detail.digest, detail.project)}/artifacts/${artifact.sha256}`;
  const [blob] = await Promise.all([request(path, {blob: true}), modelModule]);
  if (state.detail !== detail || selectedArtifact() !== artifact) return;
  const frame = element("model-frame");
  const viewer = make("model-viewer");
  viewer.setAttribute("alt", detail.manifest.resolved_spec.spec.name);
  viewer.setAttribute("camera-controls", "");
  viewer.setAttribute("touch-action", "pan-y");
  viewer.setAttribute("interaction-prompt", "none");
  viewer.addEventListener("load", () => {
    if (!viewer.isConnected) return;
    const clips = viewer.availableAnimations;
    options(element("model-animation"), clips.map((clip) => [clip, clip]));
    element("model-controls").hidden = clips.length === 0;
    element("model-play").textContent = "Play";
    message.hidden = true;
  });
  viewer.addEventListener("error", () => {
    if (!viewer.isConnected) return;
    resetModelPreview();
    message.textContent = "3D preview unavailable. You can download the model or select a sprite preview.";
    message.hidden = false;
  });
  modelUrl = URL.createObjectURL(blob);
  message.hidden = true;
  frame.hidden = false;
  frame.append(viewer);
  viewer.src = modelUrl;
}

function clearPlan() {
  state.plan = null;
  element("export-plan").hidden = true;
  element("apply-export").hidden = true;
}

async function review(decision) {
  const detail = state.detail;
  await request(`/v1/projects/${encodeURIComponent(detail.project)}/assets/review`, {method: "POST", body: {
    manifest_digest: detail.digest, decision, note: element("review-note").value,
  }});
  clearPlan();
  status(decision === "approved" ? "Revision approved" : "Revision rejected", false, "artifact-status");
  if (state.view === "library") await refreshLibrary();
}

element("connect-form").addEventListener("submit", (event) => {
  event.preventDefault();
  status("", false, "connect-error");
  busy(element("connect-button"), connect, "connect-error");
});
window.addEventListener("artelvyn-desktop-connect", ({detail}) => {
  if (!element("connect-dialog").open || typeof detail !== "string" || !detail) return;
  busy(element("connect-button"), () => connect(detail), "connect-error");
});
window.addEventListener("artelvyn-desktop-project", ({detail}) => {
  if (!state.project) {
    busy(element("connect-button"), () => connect(state.token, detail), "connect-error");
    return;
  }
  request("/v1/projects").then((projects) => {
    state.projects = projects;
    options(element("project-picker"), projects.map(({project_id}) => [project_id, project_id]), state.project.project_id);
    status(`Choose ${detail} in the project list`);
  }).catch((error) => status(error.message, true));
});
window.addEventListener("artelvyn-desktop-error", ({detail}) => {
  status(detail, true, state.project ? "global-status" : "connect-error");
});
element("connect-dialog").addEventListener("cancel", (event) => event.preventDefault());
element("disconnect").addEventListener("click", () => {
  batchComposer.clear();
  state.token = "";
  state.project = null;
  state.detail = null;
  state.assets = [];
  state.animationAssets = [];
  state.animationAssetsRequest = null;
  state.jobs = [];
  thumbnails.disconnect();
  releaseImages();
  element("workspace").inert = true;
  element("workspace").hidden = true;
  element("connect-dialog").showModal();
});
element("project-picker").addEventListener("change", (event) => {
  busy(event.currentTarget, () => chooseProject(event.currentTarget.value));
});
for (const button of document.querySelectorAll("[data-view]")) {
  button.addEventListener("click", () => openView(button.dataset.view));
}
element("refresh").addEventListener("click", () => busy(element("refresh"), refreshView));
let animationSearchTimer;
element("animation-search").addEventListener("input", () => {
  clearTimeout(animationSearchTimer);
  animationSearchTimer = setTimeout(() => refreshAnimationAssets().catch((error) => status(error.message, true)), 175);
});
for (const input of Object.values(fields)) input.addEventListener("input", () => {
  if (input === fields.kind) {
    element("animation-search").value = "";
    rebuildKind();
    refreshAnimationAssets().catch((error) => status(error.message, true));
  }
  else {
    if (input === fields.style && state.draft && !state.editingJson) delete state.draft.style_version;
    updateDraft();
    if ([fields.style, fields.workflow].includes(input)) inspectWorkflow();
  }
});
element("spec-editor").addEventListener("input", () => { state.editingJson = true; });
element("editable-field").addEventListener("change", updateDraft);
element("mesh-source").addEventListener("change", updateDraft);
element("mesh-cleanup").addEventListener("change", (event) => {
  if (state.draft?.kind !== "image-to-3d" || state.editingJson) return;
  if (event.currentTarget.checked) state.draft.surface_cleanup = true;
  else delete state.draft.surface_cleanup;
  writeJson();
});
element("mesh-resolution").addEventListener("change", (event) => {
  if (state.draft?.kind !== "image-to-3d" || state.editingJson) return;
  state.draft.resolution = Number(event.currentTarget.value);
  writeJson();
});
element("mesh-size").addEventListener("input", (event) => {
  if (state.draft?.kind !== "image-to-3d" || state.editingJson) return;
  state.draft.size_m = Number.isFinite(event.currentTarget.valueAsNumber) ? event.currentTarget.valueAsNumber : null;
  writeJson();
});
element("mesh-texture").addEventListener("change", (event) => {
  if (state.draft?.kind !== "image-to-3d" || state.editingJson) return;
  const value = event.currentTarget.value;
  if (value) state.draft.texture_px = Number(value);
  else delete state.draft.texture_px;
  writeJson();
});
element("mesh-budget").addEventListener("input", (event) => {
  if (state.draft?.kind !== "image-to-3d" || state.editingJson) return;
  const budget = event.currentTarget.valueAsNumber;
  if (Number.isFinite(budget)) state.draft.triangle_budget = budget;
  else delete state.draft.triangle_budget;
  writeJson();
});
element("reference-field").addEventListener("change", (event) => {
  if (!state.draft || state.editingJson) return;
  const value = event.currentTarget.value;
  if (fields.workflow.value === "sdxl-pose") {
    state.draft.pose.reference_id = value;
  } else if (fields.workflow.value === "triposr-mesh") {
    state.draft.reference_id = value;
  } else if (value) {
    state.draft.generation.init_image = value;
  } else {
    delete state.draft.generation.init_image;
  }
  writeJson();
});
element("apply-json").addEventListener("click", () => busy(element("apply-json"), async () => {
  applySpec(JSON.parse(element("spec-editor").value));
  status("Specification applied");
}));
element("open-spec-file").addEventListener("click", () => element("spec-file").click());
element("save-spec-file").addEventListener("click", () => busy(element("save-spec-file"), () => {
  const spec = state.editingJson ? JSON.parse(element("spec-editor").value) : state.draft;
  if (!spec || Array.isArray(spec) || typeof spec !== "object") throw new Error("Choose a valid asset specification object");
  const slug = typeof spec.asset_id === "string" && spec.asset_id.length <= 80 && /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(spec.asset_id);
  downloadJson(spec, slug ? `${spec.asset_id}.json` : "artelvyn-draft.json", 524288);
}));
element("spec-file").addEventListener("change", (event) => {
  const file = event.currentTarget.files[0];
  if (!file) return;
  if (file.size > 524288) { status("The specification file exceeds 512 KiB", true); return; }
  file.text().then((text) => { applySpec(JSON.parse(text)); status("Specification loaded"); })
    .catch((error) => status(error.message, true));
  event.currentTarget.value = "";
});
element("validate").addEventListener("click", () => busy(element("validate"), async () => {
  const plan = await request("/v1/specs/validate", {method: "POST", body: readSpec()});
  element("resolved-summary").textContent = `${plan.workflow_id} · Style ${plan.style_version}`;
  element("prompt-details").hidden = !plan.prompt;
  element("compiled-prompt").textContent = plan.prompt ? `${plan.prompt.positive}\n\nNegative prompt\n${plan.prompt.negative}` : "";
  element("resolved-panel").hidden = false;
  status("Specification validated");
}));
element("asset-form").addEventListener("submit", (event) => {
  event.preventDefault();
  busy(element("submit"), async () => {
    const spec = readSpec();
    const serialized = JSON.stringify(spec);
    if (state.submission?.serialized !== serialized) state.submission = {serialized, id: crypto.randomUUID()};
    const job = await request("/v1/jobs", {method: "POST", body: {request_id: state.submission.id, spec}});
    state.submission = null;
    state.activeJob = job.job_id;
    openView("queue");
    status(`Queued ${job.asset_id}`);
  });
});
element("cancel-job").addEventListener("click", () => busy(element("cancel-job"), async () => {
  await request(`/v1/jobs/${state.activeJob}/cancel`, {method: "POST"});
  await refreshJobs();
}));
let librarySearchTimer;
element("asset-search").addEventListener("input", () => {
  renderLibrary(true);
  clearTimeout(librarySearchTimer);
  librarySearchTimer = setTimeout(() => refreshLibrary().catch((error) => status(error.message, true)), 175);
});
element("style-profile-picker").addEventListener("change", showStyleProfile);
element("new-style").addEventListener("click", () => {
  element("style-editor").value = JSON.stringify(styleDraft(), null, 2);
  element("style-editor").focus();
});
element("next-style-version").addEventListener("click", () => {
  const choice = element("style-profile-picker").value;
  const current = state.styles.find((profile) => profile.style_id === choice);
  const [major, minor, patch] = current.version.split(".");
  const next = {...current, version: `${major}.${minor}.${BigInt(patch) + 1n}`};
  element("style-editor").value = JSON.stringify(next, null, 2);
  element("style-editor").focus();
});
element("style-form").addEventListener("submit", (event) => {
  event.preventDefault();
  busy(element("save-style"), async () => {
    const project = state.project;
    const profile = JSON.parse(element("style-editor").value);
    const saved = await request(projectPath("/styles"), {method: "POST", body: profile});
    if (state.project !== project) return;
    await refreshStyles(saved.style_id);
    status(`Saved ${saved.style_id} ${saved.version}`);
  });
});
element("reference-form").addEventListener("submit", (event) => {
  event.preventDefault();
  busy(element("register-reference"), async () => {
    const file = element("reference-file").files[0];
    const id = element("reference-id").value;
    if (!file || file.size > 32 * 1024 * 1024) throw new Error("Choose a PNG or OpenRaster file no larger than 32 MiB");
    const media = file.name.toLowerCase().endsWith(".ora") ? "image/openraster" : "image/png";
    await request(`${projectPath("/references")}/${encodeURIComponent(id)}`, {method: "PUT", rawBody: file,
      extraHeaders: {"Content-Type": media, "X-Artelvyn-Rights": encodeURIComponent(element("reference-rights").value),
        "X-Artelvyn-Commercial-Use-Reviewed": String(element("reference-commercial").checked)}});
    element("reference-form").reset();
    await refreshReferences();
    status(`Registered ${id}`);
  });
});
element("close-asset").addEventListener("click", () => element("asset-detail").close());
element("asset-detail").addEventListener("close", () => { state.detail = null; resetModelPreview(); clearPlan(); });
element("artifact-picker").addEventListener("change", () => renderArtifact().catch((error) => status(error.message, true, "artifact-status")));
element("compare-picker").addEventListener("change", () => renderComparison().catch((error) => status(error.message, true, "artifact-status")));
element("model-animation").addEventListener("change", (event) => {
  const viewer = element("model-frame").firstElementChild;
  viewer.animationName = event.currentTarget.value;
  viewer.currentTime = 0;
});
element("model-play").addEventListener("click", (event) => {
  const viewer = element("model-frame").firstElementChild;
  if (viewer.paused) {
    viewer.animationName = element("model-animation").value;
    viewer.play();
  } else {
    viewer.pause();
  }
  event.currentTarget.textContent = viewer.paused ? "Play" : "Pause";
});
element("download-artifact").addEventListener("click", () => busy(element("download-artifact"), async () => {
  const artifact = selectedArtifact();
  const detail = state.detail;
  const url = await imageUrl(detail.digest, artifact.sha256, detail.project);
  downloadFile(url, artifact.path.split("/").at(-1));
}, "artifact-status"));
element("approve-asset").addEventListener("click", () => busy(element("approve-asset"), () => review("approved"), "artifact-status"));
element("reject-asset").addEventListener("click", () => busy(element("reject-asset"), () => review("rejected"), "artifact-status"));
element("export-destination").addEventListener("change", clearPlan);
element("plan-export").addEventListener("click", () => busy(element("plan-export"), async () => {
  clearPlan();
  const detail = state.detail;
  const destination = element("export-destination").value;
  const result = await request(`/v1/projects/${encodeURIComponent(detail.project)}/assets/exports/plan`, {method: "POST", body: {
    manifest_digest: detail.digest, destination,
  }});
  if (state.detail !== detail || element("export-destination").value !== destination) return;
  state.plan = result;
  const plan = result.plan;
  const conflict = plan.conflicts.length ? `\nConflicts\n${plan.conflicts.join("\n")}` : "";
  element("export-plan").textContent = `${plan.relative_path}\n\n${plan.files.join("\n")}${conflict}`;
  element("export-plan").hidden = false;
  element("apply-export").hidden = !state.scopes.has("export.apply") || Boolean(plan.conflicts.length);
  status(plan.conflicts.length ? "The destination contains conflicting files" : "Export plan ready", Boolean(plan.conflicts.length), "artifact-status");
}, "artifact-status"));
element("apply-export").addEventListener("click", () => busy(element("apply-export"), async () => {
  const {plan, digest} = state.plan;
  const result = await request(`/v1/projects/${encodeURIComponent(plan.project_id)}/assets/exports/apply`, {method: "POST", body: {
    manifest_digest: plan.manifest_digest, destination: plan.destination, plan_digest: digest,
  }});
  clearPlan();
  status(`Exported ${result.relative_path}`, false, "artifact-status");
}, "artifact-status"));

window.addEventListener("pagehide", releaseImages);
window.setInterval(refreshHardware, 20000);
window.setInterval(async () => {
  if (!state.token || !state.project || state.view !== "queue" || state.refreshPending || document.hidden) return;
  state.refreshPending = true;
  try { await refreshJobs(); } catch (error) { status(error.message, true); }
  finally { state.refreshPending = false; }
}, 2400);
element("connect-dialog").showModal();
