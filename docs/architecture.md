# Implemented architecture

```mermaid
flowchart LR
    MCP[MCP stdio] --> API[Loopback REST]
    CLI[CLI and Python SDK] --> API
    GUI[Browser studio] --> API
    API --> App[Project, style, job and review services]
    App --> DB[(SQLite WAL)]
    DB --> Worker[Exclusive worker process]
    Worker --> Comfy[Dedicated ComfyUI]
    Worker --> Blender[Background Blender]
    Worker --> Pixels[CPU pixel processing and QA]
    Pixels --> Registry[Hashed artifact store and manifests]
    Registry --> Export[Digest-bound export plan]
    Export --> Unity[Unity Editor package]
    Export --> Godot[Godot scenes and resources]
```

## Contracts

1. **Schemas.** `artelvyn spec schemas` emits the asset, batch, style, workflow and manifest contracts, plus schemas for format-specific exported metadata. The asset union uses `kind` to select a typed payload and rejects unrecognized fields. Style resolution applies global, faction, category, then per-asset fields. A style can lock selected fields against per-asset edits.
2. **Jobs.** Submission freezes the style revision, seed, references, provider configuration hash, and workflow definition. A project-scoped request UUID deduplicates retries with the same body. A batch can sequence jobs with `after` edges between asset IDs. To consume an existing asset, pin its `asset_id` and `revision` in `depends_on`.
3. **Execution.** A worker owns an exclusive process lock, claims jobs in a SQLite transaction, and uses a per-job scratch directory. Each external renderer or inference operation has a deadline and cancellation path. A restarted worker can replay an interrupted job once. One managed worker and an idle check on the dedicated ComfyUI queue serialize inference.
4. **Artifacts.** Each project has a separate SHA-256 blob store. A successful execution publishes a manifest and QA state. An approval refers to its exact digest. Workflows that require reviewed inputs recheck those reviews throughout their dependency chain. An export re-plans before writing, refuses different destination bytes, and publishes a versioned bundle through same-volume staging. Asset packs preserve each member's original manifest and relative paths.
5. **Permissions.** A local service token supports administrative CLI operations. Project grants can expose `read`, `generate`, `reference.write`, `style.write`, `review`, `export.plan`, or `export.apply`. A separate `worker` grant can only lease GPU steps through `/v1/remote/*` and cannot carry other scopes; see [Remote GPU workers](remote-workers.md). Agents use a project-bound MCP server. The browser studio uses the same scopes with an in-memory session token. Model selection and project destinations come from administrator-owned local settings and project bindings.

The core release uses independently installed ComfyUI over HTTP and invokes packaged Blender-side scripts through validated job files. Built-in workflows use fixed nodes and subprocess entry points. Local SDXL training freezes the dataset and checkpoint hashes, runs an independently installed trainer, and registers the resulting LoRA separately from generation jobs. Activation and rollback take effect at service startup.
