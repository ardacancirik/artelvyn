from __future__ import annotations

import json
import socket
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import uvicorn
from pydantic import ValidationError

from .api import create_app, local_token
from .errors import ArtelvynError
from .service import managed_worker
from .storage import exclusive_lock
from .studio import Studio


@contextmanager
def desktop_api(studio: Studio, port: int, token: str) -> Iterator[str]:
    try:
        listener = socket.create_server(("127.0.0.1", port))
    except OSError as exc:
        raise ArtelvynError("SERVICE_NOT_READY", f"Could not bind the desktop service to 127.0.0.1:{port}. Choose a free --port.") from exc
    with listener:
        bound_port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(create_app(studio, token), host="127.0.0.1", port=bound_port,
                                               access_log=False, log_level="warning", timeout_graceful_shutdown=5))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, name="artelvyn-api", daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if not thread.is_alive() or time.monotonic() >= deadline:
                    raise ArtelvynError("SERVICE_NOT_READY", "The desktop API could not start")
                time.sleep(0.025)
            yield f"http://127.0.0.1:{bound_port}/studio"
        finally:
            server.should_exit = True
            thread.join(timeout=8)
            if thread.is_alive():
                server.force_exit = True
                thread.join(timeout=2)


def open_desktop(home: Path, port: int) -> None:
    if sys.platform != "win32":
        raise ArtelvynError("UNSUPPORTED_PLATFORM", "The desktop Studio requires Windows. Use artelvyn ui for the browser Studio.")
    try:
        import webview
        from webview.menu import Menu, MenuAction
    except ImportError as exc:
        raise ArtelvynError("DESKTOP_NOT_READY", "Install the desktop extra with uv sync --extra desktop") from exc

    studio = Studio(home)
    with exclusive_lock(studio.home / "service.lock"):
        token = local_token(studio.home, create=True)
        with desktop_api(studio, port, token) as url, managed_worker(studio.home, hidden=True):
            with TemporaryDirectory(prefix="desktop-", dir=studio.home, ignore_cleanup_errors=True) as profile:
                webview.settings["ALLOW_FILE_URLS"] = False
                webview.settings["ALLOW_DOWNLOADS"] = True
                chosen_renderer = None

                def notify(event: str, detail: str) -> None:
                    window.run_js(f"if (location.href === {json.dumps(url)}) {{ window.dispatchEvent("
                                  f"new CustomEvent({json.dumps(event)}, {{detail: {json.dumps(detail)}}})); }}")

                def open_game_folder() -> None:
                    selected = window.create_file_dialog(webview.FileDialog.FOLDER)
                    if not selected:
                        return
                    try:
                        _, config = studio.initialize_project(Path(selected[0]))
                    except ValidationError:
                        notify("artelvyn-desktop-error", "The selected folder contains an invalid artelvyn.json")
                    except (ArtelvynError, OSError) as exc:
                        notify("artelvyn-desktop-error", str(exc))
                    else:
                        notify("artelvyn-desktop-project", config.project_id)

                def require_webview2(renderer):
                    nonlocal chosen_renderer
                    chosen_renderer = renderer
                    return renderer == "edgechromium"

                def sign_in():
                    notify("artelvyn-desktop-connect", token)

                menu = [Menu("Project", [MenuAction("Open Game Folder…", open_game_folder)])]
                window = webview.create_window("Artelvyn", url, width=1280, height=860, min_size=(460, 560), menu=menu)
                window.events.initialized += require_webview2
                window.events.loaded += sign_in
                webview.start(gui="edgechromium", private_mode=True, storage_path=profile)
                if chosen_renderer != "edgechromium":
                    raise ArtelvynError("DESKTOP_NOT_READY", "Install the Microsoft Edge WebView2 Evergreen Runtime")
