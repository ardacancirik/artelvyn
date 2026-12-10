from uuid import uuid4

import pytest

from artelvyn.domain import (
    ApplyExportRequest, Art, EffectGeometry, EffectSpec, ExportRequest, JobSubmission, OutputSpec, PackIndex, PackSpec,
    ProjectConfig, ReviewRequest, StyleProfile,
)
from artelvyn.errors import ArtelvynError
from artelvyn.storage import sha256_file
from artelvyn.studio import Studio
from artelvyn.worker import Worker


def test_pack_preserves_member_bytes_and_rechecks_exact_approvals(tmp_path):
    project = "pack-game"
    root = tmp_path / "game"
    root.mkdir()
    (root / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    studio = Studio(tmp_path / "studio")
    studio.register_project(root, ProjectConfig(project_id=project, destinations={"generated": "Assets/Generated"}))
    studio.add_style(StyleProfile(project_id=project, style_id="medieval", version="1.0.0",
                                  defaults=Art(palette=("#896745", "#CFCE93"))))
    worker = Worker(studio)
    common = dict(project_id=project, style_id="medieval", description="Original regression fixture")
    first = EffectSpec(kind="sprite-effect", asset_id="effect-one", name="One", geometry=EffectGeometry(pattern="sparkle"),
                       **common)
    second = first.model_copy(update={"asset_id": "effect-two", "output": OutputSpec(target="godot")})
    members = []
    for spec in (first, second):
        job = studio.submit(JobSubmission(request_id=uuid4(), spec=spec))
        assert worker.serve(once=True) == 1
        member_digest, member = studio.manifest_for_job(job.job_id)
        assert member.qa.passed
        members.append((member_digest, member))

    pack = PackSpec(kind="asset-pack", asset_id="effects", name="Effects pack", **common,
                    assets=tuple(member.asset for _, member in members), output=OutputSpec(target="godot"))
    with pytest.raises(ArtelvynError, match="Approve effect-one"):
        studio.resolve(pack)
    for value, _ in members:
        studio.review(project, ReviewRequest(manifest_digest=value, decision="approved"))
    with pytest.raises(ArtelvynError, match="match the pack's engine target"):
        studio.resolve(pack.model_copy(update={"output": OutputSpec(target="unity")}))

    job = studio.submit(JobSubmission(request_id=uuid4(), spec=pack))
    assert worker.serve(once=True) == 1
    value, manifest = studio.manifest_for_job(job.job_id)
    assert manifest.qa.passed and manifest.resolved_spec.pack_manifests == tuple(item[0] for item in members)
    studio.review(project, ReviewRequest(manifest_digest=value, decision="approved"))
    request = ExportRequest(manifest_digest=value, destination="generated")
    plan = studio.plan_export(project, request)
    apply = ApplyExportRequest(**request.model_dump(), plan_digest=plan.digest)
    studio.review(project, ReviewRequest(manifest_digest=members[0][0], decision="rejected"))
    with pytest.raises(ArtelvynError, match="Approve effect-one"):
        studio.apply_export(project, apply)
    assert not (root / plan.plan.relative_path).exists()

    studio.review(project, ReviewRequest(manifest_digest=members[0][0], decision="approved"))
    result = studio.apply_export(project, apply)
    bundle = root / result.relative_path
    index = PackIndex.model_validate_json((bundle / "pack.json").read_bytes())
    assert len(index.members) == 2
    for packed, (member_digest, member) in zip(index.members, members, strict=True):
        assert packed.manifest_digest == member_digest == sha256_file(bundle / packed.manifest_path)
        assert (bundle / packed.manifest_path).read_bytes() == studio.blobs.read(project, member_digest)
        member_folder = (bundle / packed.manifest_path).parent
        for artifact in member.artifacts:
            path = member_folder / artifact.path
            if artifact.exported:
                assert sha256_file(path) == artifact.sha256
            else:
                assert not path.exists()
    assert studio.apply_export(project, apply) == result
