"""Serves the web UI (hq/ui, docs/design/ui.md): static files at /ui, `/` redirects there."""
import mimetypes
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

UI_DIR = Path(__file__).parent / "ui"
# The platform's MIME table may lack these or have other ones; a module script needs a JavaScript type.
for _type, _suffix in (("text/javascript", ".js"), ("text/css", ".css"), ("font/woff2", ".woff2"),
                       ("image/svg+xml", ".svg")):
    mimetypes.add_type(_type, _suffix)


class _UIFiles(StaticFiles):
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"  # revalidate (ETag), so edits show on reload
        return response


def install(app: FastAPI) -> None:
    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        return RedirectResponse("/ui/")

    app.mount("/ui", _UIFiles(directory=UI_DIR, html=True), name="ui")
