"""Create and export a CPU asset using the installed runtime."""
from pathlib import Path
from sys import argv
from uuid import uuid4

from artelvyn.domain import ApplyExportRequest, EffectSpec, ExportRequest, JobSubmission, ProjectConfig, ReviewRequest, StyleProfile
from artelvyn.storage import sha256_file
from artelvyn.studio import Studio
from artelvyn.worker import Worker


def main() -> None:
    home, game = map(Path, argv[1:])
    studio = Studio(home)
    studio.register_project(game, ProjectConfig(project_id="installer-smoke", destinations={"generated": "generated"}))
    studio.add_style(StyleProfile(project_id="installer-smoke", style_id="smoke", version="1.0.0",
                                  defaults={"palette": ["#273950", "#416EAB", "#A8B5C2"]}))
    spec = EffectSpec.model_validate({
        "project_id": "installer-smoke", "asset_id": "installed-ripple", "style_id": "smoke",
        "kind": "sprite-effect", "name": "Installed ripple", "description": "Verify the installed worker.",
        "geometry": {"pattern": "water-ripple", "sprite_px": 32, "frames": 4, "duration_ms": 400},
    })
    job = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
    assert Worker(studio).serve(once=True) == 1
    status = studio.status(job.job_id)
    assert status.state == "succeeded", status
    manifest, result = studio.manifest_for_job(job.job_id)
    assert result.qa.passed
    studio.review(spec.project_id, ReviewRequest(manifest_digest=manifest, decision="approved"))
    plan = studio.plan_export(spec.project_id, ExportRequest(manifest_digest=manifest, destination="generated"))
    receipt = studio.apply_export(spec.project_id, ApplyExportRequest(
        manifest_digest=manifest, destination="generated", plan_digest=plan.digest,
    ))
    folder = game / receipt.relative_path
    for artifact in result.artifacts:
        if artifact.exported:
            assert sha256_file(folder / artifact.path) == artifact.sha256
    print(f"Installed runtime generated, reviewed, and exported {spec.asset_id}")


if __name__ == "__main__":
    main()
