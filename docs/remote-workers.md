# Remote GPU workers

Status: design accepted with the SSH-tunnel transport (see "Transport"). Remote workers are optional and off by default.

## Goal

A second machine with a GPU claims and runs the GPU-bound step of a job: the ComfyUI image generation for sprites, or the
TripoSR reconstruction for `image-to-3d`. The studio keeps sole ownership of the registry, the blob store, reviews,
approvals, exports and grants. A remote worker never opens the SQLite registry, never reads approvals or tokens, and never
writes a manifest.

## Split of work

A remote worker is a *remote provider*, not a remote copy of `Worker`.

| Step | Where it runs |
| --- | --- |
| Resolve, submit, queue, dependency checks | Studio |
| Prepare provider inputs (reference, pose backdrop, pose guide, cutout) | Studio, at claim time |
| ComfyUI graph execution / TripoSR reconstruction | Remote worker |
| Pixel-grid recovery, palette, anchor, GLB checks, preview checks, optional Blender scene packing | Studio, at completion |
| QA, provenance, licenses, manifest, revision | Studio, at completion |

At completion the studio runs the normal `Worker._run` path with a provider that returns the uploaded bytes instead of
calling ComfyUI or TripoSR. Every check that guards a local job therefore also guards a remote job.

## Routing

`settings.json` gains an optional block:

```json
{"remote": {"workflows": ["sdxl-pixel", "sdxl-pose", "triposr-mesh"], "lease_s": 90}}
```

Only GPU workflows can be routed (`sdxl-pixel`, `sdxl-pose`, `sd15`, `triposr-mesh`). The local worker skips queued jobs
whose workflow is routed, so they wait for a remote claim. Without the block nothing changes.

## Credentials: the `worker` scope

`artelvyn project grant --scope worker` issues a project-scoped token that can only call `/v1/remote/*`. The scope cannot be
combined with any other scope, so a worker credential can never read the library, review, or export. The admin token and
grants are stored as SHA-256 digests in the registry, which the remote worker never sees.

## Lease and heartbeat

1. `POST /v1/remote/claim` with `{worker_id, capabilities}` picks the oldest ready, routed job in the grant's project whose
   provider matches a capability (`comfyui`, `triposr`). The job becomes `running`, `attempts` increments, and a lease row
   stores a random lease ID (only its SHA-256), the worker ID, and an expiry of `now + lease_s`. The response is a
   `RemoteTask`: job ID, lease ID, expiry, the resolved plan, the step timeout, and the digests of the staged inputs. With no
   work it returns `204`.
2. `POST /v1/remote/jobs/{job}/heartbeat` extends the lease and returns `cancel_requested`. Workers send it every
   `lease_s / 3` seconds.
3. Every lease operation sends the lease ID in the `X-Artelvyn-Lease` header, never in the URL.
4. Expired leases are swept on every remote call and on every local worker poll. A swept job becomes `cancelled` if
   cancellation was requested, `failed` with `REMOTE_LEASE_EXPIRED` after two attempts, and `queued` otherwise. Calls
   holding an expired lease receive `409 CONFLICT`.
5. On restart, the local worker's recovery leaves active leases alone and re-queues jobs whose completion was interrupted.

## Inputs by digest

At claim time the studio computes the exact bytes the provider would receive locally (reference PNG, pose backdrop and
flattened guide, or the cutout) and stages them under `<home>/remote/<job>/inputs/<sha256>`. The task lists them by role
and digest. `GET /v1/remote/jobs/{job}/inputs/{sha256}` serves only those staged digests for that lease. The remote worker
checks each digest before use.

## Uploads checked against digests

`PUT /v1/remote/jobs/{job}/uploads/{sha256}` streams at most 64 MiB. The studio hashes the body and rejects any mismatch
with `422 INTEGRITY_FAILED` before writing it to `<home>/remote/<job>/outputs/`. Staged uploads never enter the blob store
until the normal publish step accepts them.

## Completion and re-validation

`POST /v1/remote/jobs/{job}/complete` carries a `RemoteResult`: only digests and a few bounded version strings. The studio:

1. atomically moves the lease to `completing`, so it cannot complete twice or expire mid-check;
2. re-hashes each referenced upload from staging;
3. rebuilds the ComfyUI graph, weight list and licenses from its own pinned recipe, requires the reported ComfyUI version
   and every reported weight hash to equal the recipe, and rejects any extra or missing weight;
4. for TripoSR, requires the reported source, model revision, model file and runner hashes to equal the pinned constants;
5. runs the normal post-processing, QA and publish path, which repeats the plan, approval and cancellation checks.

Any failure fails the job with a studio-authored error. Free text from the worker is never stored or shown: version strings
match a short printable pattern, and the failure endpoint accepts only an error code from a fixed list.

## Cancellation

`artelvyn job cancel` sets `cancel_requested` as before. The next heartbeat returns it; the worker stops its provider (the
ComfyUI provider already interrupts its prompt) and calls `POST /v1/remote/jobs/{job}/fail` with code `CANCELLED`. If the
worker disappears instead, the lease sweep marks the job `cancelled`. A completion that arrives after cancellation is
rejected by the publish step.

## Transport

The API stays bound to `127.0.0.1`. The chosen transport is an SSH local forward started on the GPU machine:

```powershell
ssh -N -L 8770:127.0.0.1:8770 studio-host
```

The remote CLI then talks to its own loopback port, and `artelvyn worker remote` refuses any non-loopback URL. SSH
provides host authentication and encryption, and the studio exposes nothing new to the network. An opt-in TLS listener
remains a possible later addition; it would need certificate pinning on the worker and a listener that serves only
`/v1/remote/*`.

## Remote CLI

```powershell
artelvyn --home D:\ArtelvynWorker worker remote --token-file worker.token --worker-id gpu-box --capability comfyui
```

The worker's own `settings.json` configures its local ComfyUI and TripoSR runtime exactly as on a studio. Its recipes must
pin the same weights as the studio's recipes, or completion is rejected.
