"""Run a batch in a local studio and record the result of each asset request."""

import argparse
import json
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from artelvyn.client import ArtelvynClient
from artelvyn.domain import BatchReceipt, BatchSubmission, JobEvent
from artelvyn.storage import atomic_write, default_home


def run(client, batch, timeout):
    hardware = client.request("GET", "/v1/hardware")
    started = time.monotonic()
    receipt = BatchReceipt.model_validate(client.request("POST", "/v1/batches", batch))
    pending = {item.job_id: item for item in receipt.jobs}
    specs = {item.spec.asset_id: item.spec for item in batch.items}
    runs = {}
    while pending and time.monotonic() - started < timeout:
        for job_id in list(pending):
            state = client.status(job_id)
            pending[job_id] = state
            if state.state in {"queued", "running"}:
                continue
            spec = specs[state.asset_id]
            record = {"asset_id": state.asset_id, "kind": spec.kind, "faction": spec.faction, "job_id": str(job_id),
                      "state": state.state, "error": state.error}
            events = [JobEvent.model_validate(item) for item in client.request("GET", f"/v1/jobs/{job_id}/events")]
            if events:
                began = next((event for event in events if event.stage == "starting"), events[0])
                record["worker_elapsed_s"] = round((datetime.fromisoformat(events[-1].at) - datetime.fromisoformat(began.at)).total_seconds(), 3)
            if state.state == "succeeded":
                result = client.request("GET", f"/v1/jobs/{job_id}/manifest")
                manifest = result["manifest"]
                record.update(manifest_digest=result["manifest_digest"], qa=manifest["qa"],
                              workflow=manifest["workflow"]["workflow_id"], provider=manifest["provenance"]["provider"])
            runs[state.asset_id] = record
            print(f'{state.asset_id} {state.state}', flush=True)
            del pending[job_id]
        if pending:
            time.sleep(0.75)
    for item in pending.values():
        runs[item.asset_id] = {"asset_id": item.asset_id, "job_id": str(item.job_id), "state": item.state}
    return {"project_id": batch.project_id, "request_id": str(batch.request_id), "hardware": hardware,
            "elapsed_s": round(time.monotonic() - started, 3), "timed_out": bool(pending),
            "runs": [runs[item.spec.asset_id] for item in batch.items]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--home", type=Path, default=default_home())
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args()
    if args.timeout < 1:
        parser.error("Timeout must be positive")
    batch = BatchSubmission.model_validate_json(args.file.read_bytes()).model_copy(update={"request_id": uuid4()})
    with ArtelvynClient(args.home, args.port) as client:
        report = run(client, batch, args.timeout)
    atomic_write(args.report, (json.dumps(report, indent=2) + "\n").encode())
    return int(any(item["state"] != "succeeded" or not item["qa"]["passed"] for item in report["runs"]))


if __name__ == "__main__":
    raise SystemExit(main())
