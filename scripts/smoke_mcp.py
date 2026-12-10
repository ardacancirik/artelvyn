"""Verify a local service, scoped MCP connection, Blender job, and preview."""

import argparse
import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image

from artelvyn.api import create_grant
from artelvyn.client import ArtelvynClient
from artelvyn.domain import ProjectConfig, StyleProfile
from artelvyn.errors import ArtelvynError
from artelvyn.studio import Studio


EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


async def exercise(home, command, project_id, token_file):
    parameters = StdioServerParameters(
        command=sys.executable,
        args=command + ["mcp", "--project", project_id, "--token-file", str(token_file)],
    )
    async with stdio_client(parameters) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        names = {item.name for item in (await session.list_tools()).tools}
        assert {"list_capabilities", "list_registered_rigs", "validate_batch", "submit_batch", "get_batch_status", "submit_job",
                "get_job_status", "preview_asset",
                "list_project_assets", "inspect_asset_revision", "list_project_references", "preview_reference",
                "list_recent_jobs", "list_project_styles", "create_style_profile", "compare_assets"} <= names
        styles = await session.call_tool("list_project_styles", {})
        assert not styles.isError and styles.structuredContent["result"][0]["project_id"] == project_id, styles
        rigs = await session.call_tool("list_registered_rigs", {})
        assert not rigs.isError and rigs.structuredContent["result"] == [], rigs
        style_version = {**styles.structuredContent["result"][0], "version": "1.0.1"}
        assert (await session.call_tool("create_style_profile", {"profile": style_version})).isError
        references = await session.call_tool("list_project_references", {})
        assert not references.isError and references.structuredContent["result"][0]["reference_id"] == "smoke-reference", references
        reference_preview = await session.call_tool("preview_reference", {"reference_id": "smoke-reference"})
        assert not reference_preview.isError and reference_preview.content[0].type == "image", reference_preview
        spec = json.loads((EXAMPLES / "watchtower.json").read_text(encoding="utf-8"))
        denied = await session.call_tool("validate_asset_specification", {"spec": {**spec, "project_id": "other-game"}})
        assert denied.isError
        submitted = await session.call_tool("submit_job", {"spec": spec, "request_id": str(uuid4())})
        assert not submitted.isError, submitted
        job_id = submitted.structuredContent["job_id"]
        for _ in range(300):
            status = await session.call_tool("get_job_status", {"job_id": job_id})
            assert not status.isError, status
            if status.structuredContent["state"] not in ("queued", "running"):
                assert status.structuredContent["state"] == "succeeded", status
                break
            await asyncio.sleep(0.25)
        else:
            raise RuntimeError("MCP tower job did not complete")
        response = await session.call_tool("inspect_job_result", {"job_id": job_id})
        assert not response.isError and response.structuredContent, response
        result = response.structuredContent
        manifest = result["manifest"]
        assert manifest["qa"]["passed"]
        library = await session.call_tool("list_project_assets", {"query": spec["asset_id"], "decision": "unreviewed", "limit": 1})
        assert not library.isError and library.structuredContent["result"][0]["manifest_digest"] == result["manifest_digest"], library
        revision = await session.call_tool("inspect_asset_revision", manifest["asset"])
        assert not revision.isError and revision.structuredContent == result, revision
        recent = await session.call_tool("list_recent_jobs", {"limit": 1})
        assert not recent.isError and recent.structuredContent["result"][0]["job_id"] == job_id, recent
        views = [item for item in manifest["artifacts"] if item["role"] == "directional-sprite"]
        assert len(views) == 8
        assert len({(item["sprite"]["pivot_x"], item["sprite"]["pivot_y"]) for item in views}) == 1
        preview = await session.call_tool("preview_asset", {"manifest_digest": result["manifest_digest"],
                                                            "sha256": views[0]["sha256"]})
        assert not preview.isError and preview.content[0].type == "image", preview
        sprite = {"manifest_digest": result["manifest_digest"], "artifact_sha256": views[0]["sha256"]}
        comparison = await session.call_tool("compare_assets", {"selection": {"reference": sprite, "candidate": sprite}})
        assert not comparison.isError and comparison.structuredContent["exact_rgba"], comparison
        denied = await session.call_tool("review_asset", {"review": {"manifest_digest": result["manifest_digest"],
                                                                     "decision": "approved"}})
        assert denied.isError
        (home / "mcp-evidence.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        batch = json.loads((EXAMPLES / "effect-batch.json").read_text(encoding="utf-8"))
        batch_id = str(uuid4())
        batch["request_id"] = batch_id
        report = await session.call_tool("validate_batch", {"batch": batch})
        assert not report.isError, report
        assert [item["asset_id"] for item in report.structuredContent["execution_order"]] == ["campfire-embers", "campfire-smoke"]
        assert (await session.call_tool("get_batch_status", {"request_id": batch_id})).isError
        submitted_batch = await session.call_tool("submit_batch", {"batch": batch})
        assert not submitted_batch.isError, submitted_batch
        for _ in range(100):
            poll = await session.call_tool("get_batch_status", {"request_id": batch_id})
            assert not poll.isError, poll
            states = [job["state"] for job in poll.structuredContent["jobs"]]
            if all(state not in ("queued", "running") for state in states):
                assert states == ["succeeded", "succeeded"], poll
                break
            await asyncio.sleep(0.25)
        else:
            raise RuntimeError("The MCP batch did not complete")
        print(json.dumps({"mcp_tools": len(names), "job_id": job_id, "views": len(views),
                          "shared_pivot": views[0]["sprite"], "scope_enforced": True, "batch_states": states}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--port", type=int, default=18770)
    args = parser.parse_args()
    home = args.scratch.resolve() / str(uuid4())
    root = home / "game"
    root.mkdir(parents=True)
    studio = Studio(home)
    config = ProjectConfig.model_validate_json((EXAMPLES / "artelvyn.json").read_bytes())
    studio.register_project(root, config)
    studio.add_style(StyleProfile.model_validate_json((EXAMPLES / "style.json").read_bytes()))
    reference = home / "original.png"
    Image.new("RGB", (8, 8), "blue").save(reference)
    studio.register_reference(config.project_id, "smoke-reference", reference, "Original test image")
    token_file = home / "fixture.token"
    token_file.write_text(create_grant(studio, config.project_id, {"read", "generate"}), encoding="utf-8")
    command = ["-m", "artelvyn", "--home", str(home), "--port", str(args.port)]
    with (home / "service.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen([sys.executable, *command, "serve"], stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0)
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError(f"Artelvyn failed to start. See {log.name}.")
                try:
                    with ArtelvynClient(home, args.port) as client:
                        client.request("GET", "/v1/capabilities")
                    break
                except ArtelvynError:
                    time.sleep(0.25)
            else:
                raise RuntimeError(f"Artelvyn did not start in time. See {log.name}.")
            asyncio.run(exercise(home, command, config.project_id, token_file))
        finally:
            if process.poll() is None:
                process.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGTERM)
                process.wait(timeout=35)


if __name__ == "__main__":
    main()
