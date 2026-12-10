from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile
from typing import Iterator

from pydantic import BaseModel

from .errors import ArtelvynError


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def encode(value: object) -> bytes:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def default_home() -> Path:
    if os.name == "nt" and "LOCALAPPDATA" in os.environ:
        return Path(os.environ["LOCALAPPDATA"]) / "Artelvyn"
    return Path.home() / ".local" / "share" / "artelvyn"


def safe_path(root: Path, relative: str) -> Path:
    """Resolve a POSIX bundle path while rejecting Windows aliases and links."""
    parts = relative.split("/")
    if any(
        not part or part in {".", ".."} or part.endswith((" ", "."))
        or any(ord(ch) < 32 or ch in '\\:<>"|?*' for ch in part)
        or PureWindowsPath(part).is_reserved()
        for part in parts
    ):
        raise ArtelvynError("INVALID_PATH", "Paths must be safe, project-relative names")
    current = root
    for part in parts:
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            continue
        except NotADirectoryError as exc:
            raise ArtelvynError("CONFLICT", "A file occupies an expected directory") from exc
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ArtelvynError("INVALID_PATH", "Links and Windows reparse points are outside project scope")
    return current


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix=".artelvyn-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            os.replace(temporary, path)
        finally:
            stream.close()
            temporary.unlink(missing_ok=True)


@contextmanager
def exclusive_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ArtelvynError("CONFLICT", f"Another process holds {path.name}", retryable=True) from exc
        # The operating system releases the lock when the descriptor closes, including after a crash.
        yield


class BlobStore:
    def __init__(self, root: Path):
        self.root = root

    def path(self, project_id: str, sha256: str) -> Path:
        return safe_path(self.root, f"{project_id}/blobs/{sha256[:2]}/{sha256}")

    def put(self, project_id: str, data: bytes) -> str:
        sha256 = digest(data)
        path = self.path(project_id, sha256)
        if not path.is_file() or sha256_file(path) != sha256:
            atomic_write(path, data)
        return sha256

    def read(self, project_id: str, sha256: str) -> bytes:
        try:
            data = self.path(project_id, sha256).read_bytes()
        except FileNotFoundError as exc:
            raise ArtelvynError("MISSING_ARTIFACT", "A referenced artifact is missing from local storage") from exc
        if digest(data) != sha256:
            raise ArtelvynError("INTEGRITY_FAILED", "A referenced artifact failed hash verification")
        return data


SCHEMA = """
CREATE TABLE projects (id TEXT PRIMARY KEY, root TEXT NOT NULL, config TEXT NOT NULL);
CREATE TABLE grants (token_sha TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), scopes TEXT NOT NULL);
CREATE TABLE styles (
    project_id TEXT REFERENCES projects(id), id TEXT, version TEXT, spec TEXT NOT NULL,
    PRIMARY KEY (project_id, id, version)
);
CREATE TABLE reference_assets (
    project_id TEXT REFERENCES projects(id), id TEXT, descriptor TEXT NOT NULL,
    PRIMARY KEY (project_id, id)
);
CREATE TABLE jobs (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), asset_id TEXT NOT NULL,
    request_id TEXT NOT NULL, request_sha TEXT NOT NULL, plan_sha TEXT NOT NULL, plan TEXT NOT NULL,
    workflow TEXT NOT NULL, state TEXT NOT NULL, stage TEXT NOT NULL, created_at TEXT NOT NULL,
    cancel_requested INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0, revision INTEGER, error TEXT,
    UNIQUE (project_id, request_id)
);
CREATE INDEX jobs_queue ON jobs(state, created_at, id);
CREATE TABLE job_events (
    cursor INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT REFERENCES jobs(id),
    at TEXT NOT NULL, stage TEXT NOT NULL, message TEXT NOT NULL
);
CREATE INDEX events_by_job ON job_events(job_id, cursor);
CREATE TABLE revisions (
    project_id TEXT REFERENCES projects(id), asset_id TEXT, revision INTEGER,
    job_id TEXT NOT NULL UNIQUE REFERENCES jobs(id), manifest_sha TEXT NOT NULL, manifest TEXT NOT NULL,
    PRIMARY KEY (project_id, asset_id, revision), UNIQUE (project_id, manifest_sha)
);
CREATE TABLE reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT, manifest_sha TEXT, decision TEXT, note TEXT, at TEXT,
    FOREIGN KEY (project_id, manifest_sha) REFERENCES revisions(project_id, manifest_sha)
);
CREATE TABLE exports (
    project_id TEXT, plan_sha TEXT, manifest_sha TEXT, receipt TEXT NOT NULL,
    PRIMARY KEY (project_id, plan_sha),
    FOREIGN KEY (project_id, manifest_sha) REFERENCES revisions(project_id, manifest_sha)
);
"""

BATCH_SCHEMA = """
CREATE TABLE batches (
    project_id TEXT REFERENCES projects(id), request_id TEXT, request_sha TEXT NOT NULL, job_ids TEXT NOT NULL,
    PRIMARY KEY (project_id, request_id)
);
CREATE TABLE job_dependencies (
    job_id TEXT REFERENCES jobs(id), parent_id TEXT REFERENCES jobs(id),
    PRIMARY KEY (job_id, parent_id)
);
"""

RIG_SOURCE_SCHEMA = """
CREATE TABLE rig_sources (
    project_id TEXT REFERENCES projects(id), id TEXT, descriptor TEXT NOT NULL,
    PRIMARY KEY (project_id, id)
);
"""

REMOTE_LEASE_SCHEMA = """
CREATE TABLE remote_leases (
    job_id TEXT PRIMARY KEY REFERENCES jobs(id), lease_sha TEXT NOT NULL UNIQUE, worker_id TEXT NOT NULL,
    capability TEXT NOT NULL, inputs TEXT NOT NULL, expires_at REAL NOT NULL, state TEXT NOT NULL
);
"""


class Registry:
    def __init__(self, home: Path):
        self.path = home / "registry.sqlite3"
        home.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("BEGIN IMMEDIATE")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            migrations = (SCHEMA, BATCH_SCHEMA, RIG_SOURCE_SCHEMA, REMOTE_LEASE_SCHEMA)
            if not 0 <= version <= len(migrations):
                raise ArtelvynError("UNSUPPORTED_SCHEMA", f"Unrecognized registry schema version {version}")
            for migration in migrations[version:]:
                for statement in migration.split(";"):
                    if statement.strip():
                        connection.execute(statement)
            if version < len(migrations):
                connection.execute(f"PRAGMA user_version = {len(migrations)}")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=10, isolation_level="DEFERRED")
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()
