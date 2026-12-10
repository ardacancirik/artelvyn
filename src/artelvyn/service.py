from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from .storage import exclusive_lock


@contextmanager
def managed_worker(home: Path, *, hidden: bool = False) -> Iterator[None]:
    supervisor = uuid4()
    lease = home / "supervisors" / f"{supervisor}.lock"
    process = None
    try:
        with exclusive_lock(lease):
            flags_for_python = ["-B"] if sys.dont_write_bytecode else []
            args = [sys.executable, *flags_for_python, "-m", "artelvyn", "--home", str(home),
                    "worker", "--supervisor", str(supervisor)]
            flags = 0
            if os.name == "nt":
                flags = subprocess.CREATE_NEW_PROCESS_GROUP
                if hidden:
                    flags |= subprocess.CREATE_NO_WINDOW
            process = subprocess.Popen(args, creationflags=flags)
            yield
    finally:
        try:
            if process is not None and process.poll() is None:
                try:
                    process.wait(timeout=25)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        finally:
            lease.unlink(missing_ok=True)
