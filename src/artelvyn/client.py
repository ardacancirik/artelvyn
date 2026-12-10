from __future__ import annotations

from pathlib import Path
from uuid import UUID

import httpx
from pydantic import BaseModel

from .api import local_token
from .domain import (
    AssetKind, BatchReceipt, BatchSubmission, BatchValidation, JobStatus, JobSubmission, LibraryItem, ManifestReceipt,
    RegisteredReference, ReviewFilter,
)
from .errors import ArtelvynError


class ArtelvynClient:
    """Small synchronous client for the studio's local REST contract."""

    def __init__(self, home: Path, port: int = 8770, token: str | None = None):
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=15, trust_env=False,
                                 headers={"Authorization": f"Bearer {token if token is not None else local_token(home)}"})

    def __enter__(self) -> ArtelvynClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.http.close()

    def request(self, method: str, path: str, body: BaseModel | dict | None = None, *, raw: bool = False,
                params: dict[str, str | int] | None = None):
        payload = body.model_dump(mode="json") if isinstance(body, BaseModel) else body
        try:
            response = self.http.request(method, path, json=payload, params=params)
        except httpx.HTTPError as exc:
            raise ArtelvynError("SERVICE_NOT_READY", "The local Artelvyn service is unreachable", retryable=True) from exc
        if response.is_error:
            try:
                data = response.json()
            except ValueError:
                data = {}
            error = data.get("error", {})
            raise ArtelvynError(error.get("code", "INVALID_REQUEST"), error.get("message", str(data.get("detail", response.status_code))),
                             retryable=error.get("retryable", False))
        return response.content if raw else response.json()

    def submit(self, submission: JobSubmission) -> JobStatus:
        return JobStatus.model_validate(self.request("POST", "/v1/jobs", submission))

    def status(self, job_id: UUID) -> JobStatus:
        return JobStatus.model_validate(self.request("GET", f"/v1/jobs/{job_id}"))

    def validate_batch(self, submission: BatchSubmission) -> BatchValidation:
        return BatchValidation.model_validate(self.request("POST", "/v1/batches/validate", submission))

    def batch_status(self, project_id: str, request_id: UUID) -> BatchReceipt:
        return BatchReceipt.model_validate(self.request("GET", f"/v1/projects/{project_id}/batches/{request_id}"))

    def assets(self, project_id: str, *, limit: int = 30, query: str | None = None, kind: AssetKind | None = None,
               decision: ReviewFilter | None = None) -> list[LibraryItem]:
        params = {key: value for key, value in dict(limit=limit, query=query, kind=kind, decision=decision).items()
                  if value is not None}
        return [LibraryItem.model_validate(item) for item in self.request("GET", f"/v1/projects/{project_id}/assets", params=params)]

    def revision(self, project_id: str, asset_id: str, revision: int) -> ManifestReceipt:
        return ManifestReceipt.model_validate(self.request("GET", f"/v1/projects/{project_id}/assets/by-revision/{asset_id}/{revision}"))

    def references(self, project_id: str) -> list[RegisteredReference]:
        return [RegisteredReference.model_validate(item) for item in self.request("GET", f"/v1/projects/{project_id}/references")]

    def recent_jobs(self, project_id: str, *, limit: int = 30) -> list[JobStatus]:
        return [JobStatus.model_validate(item) for item in self.request("GET", f"/v1/projects/{project_id}/jobs", params={"limit": limit})]
