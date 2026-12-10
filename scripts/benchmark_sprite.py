"""Record cold and warm runs of a real local sprite recipe."""

import argparse
import json
import statistics
import subprocess
import threading
import time
from pathlib import Path
from uuid import uuid4

import psutil

from artelvyn.client import ArtelvynClient
from artelvyn.domain import JobSubmission, SpriteSpec
from artelvyn.storage import default_home


class Resources:
    def __init__(self, processes: list[int]):
        self.processes = processes
        self.peak_vram_mib = 0
        self.peak_rss_bytes = 0
        self.samples = 0
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.sample, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join(timeout=5)

    def sample(self):
        while not self.stop.is_set():
            participants = {}
            for pid in self.processes:
                try:
                    parent = psutil.Process(pid)
                    participants.update((item.pid, item) for item in (parent, *parent.children(recursive=True)))
                except psutil.Error:
                    continue
            rss = 0
            for process in participants.values():
                try:
                    rss += process.memory_info().rss
                except psutil.Error:
                    continue
            self.peak_rss_bytes = max(self.peak_rss_bytes, rss)
            try:
                probe = subprocess.run(
                    ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits", "-i", "0"],
                    capture_output=True, text=True, check=True, timeout=3,
                )
                self.peak_vram_mib = max(self.peak_vram_mib, int(probe.stdout.strip()))
                self.samples += 1
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            self.stop.wait(0.25)


def benchmark(client, spec, count, pids, *, first_cold):
    runs = []
    for index in range(count):
        with Resources(pids) as resources:
            started = time.perf_counter()
            job = client.submit(JobSubmission(spec=spec, request_id=uuid4()))
            deadline = time.monotonic() + 300
            while job.state in ("queued", "running") and time.monotonic() < deadline:
                time.sleep(0.25)
                job = client.status(job.job_id)
            elapsed = time.perf_counter() - started
        record = {
            "job_id": str(job.job_id), "state": job.state, "candidate": index, "cold": first_cold and index == 0,
            "elapsed_s": round(elapsed, 3), "peak_device_vram_mib": resources.peak_vram_mib if resources.samples else None,
            "peak_process_tree_rss_mib": round(resources.peak_rss_bytes / 2**20, 2) if pids else None,
            "error": job.error,
        }
        if job.state == "succeeded":
            result = client.request("GET", f"/v1/jobs/{job.job_id}/manifest")
            record["manifest_digest"] = result["manifest_digest"]
            record["qa"] = result["manifest"]["qa"]
        runs.append(record)
        print(json.dumps(record), flush=True)
    successful_warm = [record["elapsed_s"] for record in runs if not record["cold"] and record["state"] == "succeeded"]
    return {
        "runs": runs,
        "warm_median_s": statistics.median(successful_warm) if successful_warm else None,
        "warm_p95_s": (statistics.quantiles(successful_warm, n=20, method="inclusive")[-1]
                       if len(successful_warm) > 1 else None),
        "sampling_note": "Dedicated VRAM includes all processes on NVIDIA device 0. The first run is cold when the provider was restarted.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=default_home())
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=11)
    parser.add_argument("--pid", type=int, action="append", default=[])
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--already-warm", action="store_true")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("At least one run is required")
    spec = SpriteSpec.model_validate_json(args.spec.read_bytes())
    with ArtelvynClient(args.home, args.port) as client:
        report = benchmark(client, spec, args.runs, args.pid, first_cold=not args.already_warm)
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return int(any(record["state"] != "succeeded" for record in report["runs"]))


if __name__ == "__main__":
    raise SystemExit(main())
