"use strict";

const batchComposer = (() => {
  const drafts = new Map();
  const nodes = new Map();
  const maxFileBytes = 4 * 1024 * 1024;
  const slug = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
  const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
  const activeStates = new Set(["queued", "running"]);
  let editing = null;
  let frame = 0;

  function current() {
    const project = state.project.project_id;
    if (!drafts.has(project)) drafts.set(project, {items: [], selected: null, requestId: null, receipt: null, validation: null});
    return drafts.get(project);
  }

  function executionStages(items) {
    const stages = [];
    const pending = new Map(items.map((item) => [item.spec.asset_id, item]));
    const finished = new Set();
    while (pending.size) {
      const stage = [...pending.values()].filter((item) => item.after.every((parent) => finished.has(parent)));
      if (!stage.length) throw new Error("These prerequisites create a dependency cycle");
      stages.push(stage);
      for (const {spec} of stage) {
        pending.delete(spec.asset_id);
        finished.add(spec.asset_id);
      }
    }
    return stages;
  }

  function importItems(data) {
    if (!data || typeof data !== "object" || data.project_id !== state.project.project_id) {
      throw new Error("Choose a batch file for the current project");
    }
    if ((data.schema_version !== undefined && data.schema_version !== "1.0.0") ||
        typeof data.request_id !== "string" || !uuid.test(data.request_id) ||
        Object.keys(data).some((key) => !["schema_version", "project_id", "request_id", "items"].includes(key))) {
      throw new Error("Choose an Artelvyn batch specification with a request ID");
    }
    if (!Array.isArray(data.items) || !data.items.length || data.items.length > 128) {
      throw new Error("Add between 1 and 128 assets to the batch");
    }
    const ids = new Set();
    const items = data.items.map((item) => {
      if (!item?.spec || item.spec.project_id !== data.project_id || typeof item.spec.asset_id !== "string" ||
          item.spec.asset_id.length > 80 || !slug.test(item.spec.asset_id) || ids.has(item.spec.asset_id) ||
          Object.keys(item).some((key) => key !== "spec" && key !== "after")) {
        throw new Error("Batch assets need unique IDs and must belong to the current project");
      }
      const after = item.after === undefined ? [] : item.after;
      if (!Array.isArray(after) || after.length > 127 || new Set(after).size !== after.length) {
        throw new Error("Each batch prerequisite can appear only once");
      }
      ids.add(item.spec.asset_id);
      return {spec: item.spec, after};
    });
    if (items.some(({after}) => after.some((id) => !ids.has(id)))) throw new Error("Choose prerequisites from this batch");
    executionStages(items);
    return items;
  }

  function payload(draft) {
    if (!draft.items.length) throw new Error("Add an asset to the batch first");
    draft.requestId ??= crypto.randomUUID();
    return {schema_version: "1.0.0", project_id: state.project.project_id, request_id: draft.requestId, items: draft.items};
  }

  function replaceItems(draft, items) {
    if (JSON.stringify(items) === JSON.stringify(draft.items)) return;
    executionStages(items);
    draft.items = items;
    draft.requestId = draft.receipt = draft.validation = null;
  }

  function queueDrawing() {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(drawEdges);
  }

  function drawEdges() {
    if (state.view !== "batch" || !state.project) return;
    const canvas = element("batch-edges");
    const bounds = element("batch-map").getBoundingClientRect();
    if (!bounds.width || !bounds.height) return;
    const scale = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.ceil(bounds.width * scale);
    canvas.height = Math.ceil(bounds.height * scale);
    const ink = canvas.getContext("2d");
    ink.scale(scale, scale);
    const draft = current();
    for (const {spec, after} of draft.items) {
      const target = nodes.get(spec.asset_id).getBoundingClientRect();
      for (const parent of after) {
        const from = nodes.get(parent).getBoundingClientRect();
        const x = from.right - bounds.left;
        const destination = target.left - bounds.left - 4;
        const y = from.top + from.height / 2 - bounds.top;
        const end = target.top + target.height / 2 - bounds.top;
        const bend = (x + destination) / 2;
        const highlighted = spec.asset_id === draft.selected || parent === draft.selected;
        ink.strokeStyle = ink.fillStyle = highlighted ? "#98e8b2" : "#526775";
        ink.lineWidth = highlighted ? 2 : 1;
        ink.beginPath();
        ink.moveTo(x, y);
        ink.bezierCurveTo(bend, y, bend, end, destination, end);
        ink.stroke();
        ink.beginPath();
        ink.moveTo(destination + 3, end);
        ink.lineTo(destination - 4, end - 3.5);
        ink.lineTo(destination - 4, end + 3.5);
        ink.fill();
      }
    }
  }

  function showInspector(draft) {
    const asset = draft.items.find((item) => item.spec.asset_id === draft.selected);
    element("batch-inspector").hidden = !asset;
    if (!asset) return;
    element("batch-job-title").textContent = asset.spec.asset_id;
    const plan = draft.validation?.execution_order.find((item) => item.asset_id === asset.spec.asset_id);
    element("batch-job-workflow").textContent = plan ? `${plan.workflow_id} v${plan.workflow_version} · Style ${plan.style_version}` :
      asset.spec.generation?.recipe || kindNames[asset.spec.kind] || "Asset specification";
    const choices = draft.items.filter((item) => item !== asset);
    element("batch-prerequisites").replaceChildren(...choices.map(({spec}) => {
      const label = make("label", undefined, "checkbox");
      const input = make("input");
      input.type = "checkbox";
      input.checked = asset.after.includes(spec.asset_id);
      input.disabled = !state.scopes.has("generate") || draft.submitting;
      input.value = spec.asset_id;
      input.addEventListener("change", () => {
        const after = input.checked ? [...asset.after, spec.asset_id] : asset.after.filter((id) => id !== spec.asset_id);
        try {
          replaceItems(draft, draft.items.map((item) => item === asset ? {...asset, after} : item));
          render();
          element("batch-prerequisites").querySelector(`input[value="${CSS.escape(spec.asset_id)}"]`)?.focus();
          status("");
        } catch (error) {
          input.checked = !input.checked;
          status(error.message, true);
        }
      });
      label.append(input, document.createTextNode(spec.asset_id));
      return label;
    }));
    if (!choices.length) element("batch-prerequisites").append(make("p", "Add a second asset to set prerequisites.", "muted"));
    for (const id of ["batch-edit-spec", "batch-remove-asset"]) {
      element(id).disabled = !state.scopes.has("generate") || draft.submitting;
    }
  }

  function showRun(draft) {
    for (const {spec} of draft.items) {
      const badge = nodes.get(spec.asset_id)?.querySelector(".job-state");
      if (!badge) continue;
      const job = draft.receipt?.jobs.find(({asset_id}) => asset_id === spec.asset_id);
      badge.hidden = !job;
      if (job) {
        badge.textContent = job.state;
        badge.className = `job-state state-${job.state}`;
      }
    }
    const jobs = draft.receipt?.jobs || [];
    const active = jobs.some((job) => activeStates.has(job.state));
    const succeeded = jobs.filter((job) => job.state === "succeeded").length;
    const unsuccessful = jobs.filter((job) => ["failed", "cancelled"].includes(job.state)).length;
    element("batch-progress").hidden = !jobs.length;
    element("batch-progress").textContent = jobs.length ? `${succeeded} of ${jobs.length} succeeded` +
      (unsuccessful ? ` · ${unsuccessful} failed or cancelled` : "") : "";
    element("batch-open-job").hidden = !jobs.some((job) => job.asset_id === draft.selected);
    element("new-batch-run").hidden = !jobs.length || active || !state.scopes.has("generate");
    element("submit-batch").hidden = Boolean(jobs.length);
    queueDrawing();
  }

  function render() {
    const draft = current();
    const hasItems = Boolean(draft.items.length);
    const canGenerate = state.scopes.has("generate") && !draft.submitting;
    element("empty-batch").hidden = hasItems;
    element("batch-map").hidden = !hasItems;
    element("batch-add-asset").disabled = !canGenerate || draft.items.length >= 128;
    element("open-batch").disabled = Boolean(draft.submitting);
    element("save-batch").disabled = !hasItems;
    for (const id of ["validate-batch", "submit-batch"]) element(id).disabled = !hasItems || !canGenerate;
    nodes.clear();
    element("batch-stages").replaceChildren(...executionStages(draft.items).map((items, index) => {
      const stage = make("div", undefined, "batch-stage");
      stage.append(make("h3", `Stage ${index + 1}`));
      for (const {spec} of items) {
        const button = make("button", undefined, "batch-node");
        button.type = "button";
        button.setAttribute("aria-pressed", String(spec.asset_id === draft.selected));
        button.append(make("strong", typeof spec.name === "string" && spec.name ? spec.name : spec.asset_id),
          make("small", spec.asset_id), make("span", "", "job-state"));
        button.addEventListener("click", () => {
          nodes.get(draft.selected)?.setAttribute("aria-pressed", "false");
          draft.selected = spec.asset_id;
          button.setAttribute("aria-pressed", "true");
          showInspector(draft);
          showRun(draft);
        });
        nodes.set(spec.asset_id, button);
        stage.append(button);
      }
      return stage;
    }));
    showInspector(draft);
    showRun(draft);
  }

  async function refreshRun(draft) {
    const project = state.project;
    const id = draft.receipt?.request_id;
    if (!id || draft.refreshing) return;
    draft.refreshing = true;
    try {
      const receipt = await request(projectPath(`/batches/${id}`));
      if (state.project !== project || current() !== draft || draft.requestId !== id) return;
      draft.receipt = receipt;
      if (state.view === "batch") showRun(draft);
    } finally {
      draft.refreshing = false;
    }
  }

  function leaveSpecEdit() {
    editing = null;
    element("add-to-batch").textContent = "Add to batch";
    element("add-to-batch").disabled = !state.scopes.has("generate");
    element("cancel-batch-edit").hidden = true;
  }

  element("add-to-batch").addEventListener("click", () => busy(element("add-to-batch"), () => {
    const draft = current();
    if (draft.submitting) throw new Error("Wait for the batch to finish queuing");
    const spec = structuredClone(readSpec());
    const id = editing;
    if (spec.asset_id !== id && draft.items.some((item) => item.spec.asset_id === spec.asset_id)) {
      throw new Error("That asset ID is already in this batch");
    }
    if (!id && draft.items.length >= 128) throw new Error("A batch can contain at most 128 assets");
    const items = id ? draft.items.map((item) => ({spec: item.spec.asset_id === id ? spec : item.spec,
      after: item.after.map((parent) => parent === id ? spec.asset_id : parent)})) : [...draft.items, {spec, after: []}];
    replaceItems(draft, items);
    draft.selected = spec.asset_id;
    leaveSpecEdit();
    openView("batch");
  }));
  element("batch-add-asset").addEventListener("click", () => {
    leaveSpecEdit();
    for (const field of [fields.name, fields.id, fields.description, fields.seed]) field.value = "";
    rebuildKind();
    openView("create");
    fields.name.focus();
  });
  element("batch-edit-spec").addEventListener("click", () => busy(element("batch-edit-spec"), () => {
    const draft = current();
    const item = draft.items.find(({spec}) => spec.asset_id === draft.selected);
    applySpec(structuredClone(item.spec));
    editing = item.spec.asset_id;
    element("add-to-batch").textContent = "Update batch asset";
    element("cancel-batch-edit").hidden = false;
    openView("create");
  }));
  element("cancel-batch-edit").addEventListener("click", () => {
    leaveSpecEdit();
    openView("batch");
  });
  element("batch-remove-asset").addEventListener("click", () => {
    const draft = current();
    const id = draft.selected;
    replaceItems(draft, draft.items.filter(({spec}) => spec.asset_id !== id)
      .map(({spec, after}) => ({spec, after: after.filter((parent) => parent !== id)})));
    draft.selected = draft.items[0]?.spec.asset_id ?? null;
    leaveSpecEdit();
    render();
    (nodes.get(draft.selected) || element("batch-add-asset")).focus();
  });

  element("open-batch").addEventListener("click", () => element("batch-file").click());
  element("batch-file").addEventListener("change", (event) => {
    const file = event.currentTarget.files[0];
    event.currentTarget.value = "";
    if (!file) return;
    const project = state.project;
    busy(element("open-batch"), async () => {
      if (file.size > maxFileBytes) throw new Error("The batch file exceeds 4 MiB");
      const data = JSON.parse(await file.text());
      if (state.project !== project) return;
      if (current().submitting) throw new Error("Wait for the batch to finish queuing");
      const items = importItems(data);
      drafts.set(project.project_id, {items, requestId: data.request_id.toLowerCase(), selected: items[0].spec.asset_id,
        receipt: null, validation: null});
      leaveSpecEdit();
      render();
      status("Batch loaded");
    });
  });
  element("save-batch").addEventListener("click", () => busy(element("save-batch"), () => {
    const body = payload(current());
    downloadJson(body, `${body.project_id}-batch.json`, maxFileBytes);
  }));
  element("validate-batch").addEventListener("click", () => busy(element("validate-batch"), async () => {
    const project = state.project;
    const draft = current();
    const captured = draft.items;
    const body = payload(draft);
    const validation = await request("/v1/batches/validate", {method: "POST", body});
    if (state.project !== project || current() !== draft || draft.items !== captured) return;
    draft.validation = validation;
    showInspector(draft);
    const count = validation.execution_order.length;
    status(`Batch validated · ${count} ${count === 1 ? "asset" : "assets"}`);
  }));
  element("submit-batch").addEventListener("click", () => busy(element("submit-batch"), async () => {
    const project = state.project;
    const draft = current();
    const body = payload(draft);
    draft.submitting = true;
    render();
    try {
      const receipt = await request("/v1/batches", {method: "POST", body});
      draft.receipt = receipt;
      const count = receipt.jobs.length;
      if (state.project === project && state.view === "batch") status(`Tracking batch · ${count} ${count === 1 ? "job" : "jobs"}`);
    } finally {
      draft.submitting = false;
      if (state.project === project && state.view === "batch") render();
    }
  }));
  element("new-batch-run").addEventListener("click", () => {
    const draft = current();
    draft.requestId = draft.receipt = null;
    showRun(draft);
    element("submit-batch").focus();
  });
  element("batch-open-job").addEventListener("click", () => {
    const draft = current();
    const job = draft.receipt.jobs.find((item) => item.asset_id === draft.selected);
    state.activeJob = job.job_id;
    openView("queue");
  });

  element("batch-viewport").addEventListener("scroll", queueDrawing, {passive: true});
  new ResizeObserver(queueDrawing).observe(element("batch-viewport"));
  window.setInterval(() => {
    if (!state.project || state.view !== "batch" || document.hidden) return;
    const draft = current();
    if (draft.receipt?.jobs.some((job) => activeStates.has(job.state))) refreshRun(draft).catch((error) => status(error.message, true));
  }, 2400);

  return {
    leaveSpecEdit,
    clear() { drafts.clear(); nodes.clear(); leaveSpecEdit(); },
    async refresh() { const draft = current(); render(); await refreshRun(draft); },
  };
})();
