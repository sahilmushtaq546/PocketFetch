"""PocketFetch local-only browser app. Run with python app.py."""

import argparse
import json
import queue
import secrets
import shutil
import tempfile
import threading
import time
import webbrowser
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote

from engine import (
    INPUT_LIMIT,
    SITES,
    Cancelled,
    MediaError,
    convert,
    fetch,
    resolve_post,
    safe_title,
    validate,
)

STATIC = Path(__file__).resolve().parent
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
}
MEDIA = {"mp4": "video/mp4", "mp3": "audio/mpeg", "m4a": "audio/mp4"}
MAX_JOBS = 8
RETENTION = 60 * 60
FINAL = {"done", "failed", "cancelled"}


@dataclass
class Job:
    folder: Path
    title: str
    site: str
    fmt: str
    quality: str
    url: str = field(default="", repr=False)
    stage: str = "queued"
    progress: int = 0
    size: int = 0
    error: str = ""
    finished: float = 0
    readers: int = 0
    cancel: threading.Event = field(default_factory=threading.Event)

    @property
    def id(self):
        return self.folder.name

    @property
    def result(self):
        return self.folder / f"export.{self.fmt}"

    def view(self):
        return {
            key: getattr(self, key)
            for key in (
                "id",
                "title",
                "site",
                "fmt",
                "quality",
                "stage",
                "progress",
                "size",
                "error",
            )
        }


class Jobs:
    def __init__(self, root):
        self.root = Path(root)
        self.items = {}
        self.lock = threading.Lock()
        self.pending = queue.Queue()
        self.worker = threading.Thread(target=self._work, daemon=True)
        self.worker.start()

    def reserve(self, fmt, quality, url="", filename=""):
        validate(fmt, quality)
        site, url = resolve_post(url) if url else ("Local file", "")
        if not url and not filename:
            raise MediaError("Choose a file or paste a post link.")
        with self.lock:
            if len(self.items) >= MAX_JOBS:
                raise MediaError("Queue full. Remove a finished item first.")
            folder = self.root / secrets.token_hex(16)
            folder.mkdir(mode=0o700)
            job = Job(
                folder,
                site if url else safe_title(Path(filename).stem),
                site,
                fmt,
                quality,
                url,
                "queued" if url else "importing",
            )
            self.items[job.id] = job
            return job

    def submit(self, job):
        with self.lock:
            job.stage = "queued"
            self.pending.put(job)
            return job.view()

    def abort_import(self, job):
        with self.lock:
            self.items.pop(job.id, None)
        shutil.rmtree(job.folder, ignore_errors=True)

    def _process(self, job):
        def update(**changes):
            with self.lock:
                for key, value in changes.items():
                    if key == "progress":
                        value = max(value, job.progress)
                    setattr(job, key, value)

        success = False
        error = ""
        try:
            if job.cancel.is_set():
                raise Cancelled
            source = (
                fetch(job.url, job.fmt, job.quality, job.folder, job.cancel, update)
                if job.url
                else job.folder / "input"
            )
            output = convert(source, job.fmt, job.quality, job.cancel, update, bool(job.url))
            update(size=output.stat().st_size)
            success = True
        except Cancelled:
            pass
        except MediaError as exc:
            error = str(exc)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            error = "Could not process this media. Check free space, FFmpeg and yt-dlp."
        finally:
            # Intermediate and partial files never appear in the downloads endpoint.
            for entry in job.folder.iterdir():
                if success and entry == job.result:
                    continue
                if entry.is_file():
                    entry.unlink(missing_ok=True)
            with self.lock:
                job.url = ""
                if job.cancel.is_set():
                    job.result.unlink(missing_ok=True)
                    job.stage = "cancelled"
                elif success:
                    job.progress, job.stage = 100, "done"
                else:
                    job.error, job.stage = error, "failed"
                job.finished = time.monotonic()

    def _work(self):
        while (job := self.pending.get()) is not None:
            try:
                self._process(job)
            except Exception:  # noqa: BLE001 - isolate failures between queued jobs
                with self.lock:
                    job.url = ""
                    job.stage, job.error = "failed", "Could not finish file cleanup."
                    job.finished = time.monotonic()

    def action(self, action, key):
        with self.lock:
            job = self.items.get(key)
            if not job:
                raise MediaError("Item expired or already removed.")
            if action == "cancel":
                if job.stage not in FINAL:
                    job.cancel.set()
                return
            if action != "remove" or job.stage not in FINAL or job.readers:
                raise MediaError("Wait for this transfer to finish.")
            shutil.rmtree(job.folder)
            del self.items[key]

    def expire(self):
        now = time.monotonic()
        with self.lock:
            for key, job in list(self.items.items()):
                if job.finished and not job.readers and now - job.finished > RETENTION:
                    shutil.rmtree(job.folder, ignore_errors=True)
                    del self.items[key]

    def close(self):
        with self.lock:
            for job in self.items.values():
                job.cancel.set()
        self.pending.put(None)
        self.worker.join(timeout=10)


class Server(ThreadingHTTPServer):
    def __init__(self, port, root):
        super().__init__(("127.0.0.1", port), Handler)
        self.hosts = {f"{host}:{self.server_port}" for host in ("127.0.0.1", "localhost")}
        self.token = secrets.token_hex(24)
        self.jobs = Jobs(root)

    def service_actions(self):
        self.jobs.expire()

    def server_close(self):
        super().server_close()
        if hasattr(self, "jobs"):
            self.jobs.close()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        # Never log post links, names or per-job download paths.
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(60)

    def _allowed(self, api=False):
        host = self.headers.get("Host")
        origin = self.headers.get("Origin")
        return (
            host in self.server.hosts
            and origin in (None, "http://" + host)
            and self.headers.get("Sec-Fetch-Site") in (None, "none", "same-origin")
            and (not api or self.headers.get("X-PocketFetch") == self.server.token)
        )

    def _headers(self, code, mime, size):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; frame-ancestors 'none'; object-src 'none'; "
            "base-uri 'none'; form-action 'self'",
        )
        self.end_headers()

    def _json(self, data, code=200):
        payload = json.dumps(data).encode()
        self._headers(code, "application/json", len(payload))
        self.wfile.write(payload)

    def do_GET(self):
        if not self._allowed(api=self.path.startswith("/api/")):
            return self._json({"error": "Open PocketFetch on this device and refresh."}, 403)
        if self.path in ASSETS:
            filename, mime = ASSETS[self.path]
            data = (STATIC / filename).read_bytes()
            if self.path == "/":
                data = data.replace(b"__TOKEN__", self.server.token.encode())
            self._headers(200, mime, len(data))
            return self.wfile.write(data)
        jobs = self.server.jobs
        if self.path == "/api/jobs":
            with jobs.lock:
                snapshot = [j.view() for j in reversed(list(jobs.items.values()))]
            return self._json({"jobs": snapshot, "sites": list(SITES)})
        if self.path.startswith("/file/"):
            key = self.path[6:]
            with jobs.lock:
                job = jobs.items.get(key)
                if job and job.stage == "done" and job.result.is_file():
                    job.readers += 1
                else:
                    job = None
            if job:
                try:
                    filename = quote(f"PocketFetch - {job.title}.{job.fmt}", safe="")
                    self.send_response(200)
                    self.send_header(
                        "Content-Disposition",
                        f"attachment; filename=\"PocketFetch.{job.fmt}\"; filename*=UTF-8''{filename}",
                    )
                    self.send_header("Content-Length", str(job.size))
                    self.send_header("Content-Type", MEDIA[job.fmt])
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                    self.end_headers()
                    with job.result.open("rb") as stream:
                        shutil.copyfileobj(stream, self.wfile, length=256 * 1024)
                except (OSError, TimeoutError):
                    pass
                finally:
                    with jobs.lock:
                        job.readers -= 1
                return
        return self._json({"error": "Item not found or expired."}, 404)

    def _import(self, length):
        if not 0 < length <= INPUT_LIMIT:
            raise MediaError("Select a nonempty file up to 512 MiB.")
        name = unquote(self.headers.get("X-Filename", "recording")[:700])
        jobs = self.server.jobs
        job = jobs.reserve(
            self.headers.get("X-Format"), self.headers.get("X-Quality"), filename=name
        )
        try:
            with (job.folder / "input").open("xb") as target:
                remaining = length
                while remaining > 0:
                    if job.cancel.is_set():
                        raise MediaError("Import cancelled.")
                    chunk = self.rfile.read(min(256 * 1024, remaining))
                    if not chunk:
                        raise MediaError("File transfer was interrupted.")
                    target.write(chunk)
                    remaining -= len(chunk)
            return jobs.submit(job)
        except Exception:
            jobs.abort_import(job)
            raise

    def do_POST(self):
        if not self._allowed(api=True):
            return self._json({"error": "Refresh PocketFetch and try again."}, 403)
        jobs = self.server.jobs
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if self.headers.get("Transfer-Encoding"):
                raise MediaError("Send a complete file or post URL.")
            if self.path == "/api/file":
                return self._json(self._import(length), 202)
            if not 0 < length < 8192 or self.headers.get_content_type() != "application/json":
                raise MediaError("Invalid request.")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise MediaError("Invalid request.")
            if self.path == "/api/link":
                job = jobs.reserve(data["fmt"], data["quality"], url=data["url"])
                return self._json(jobs.submit(job), 202)
            if self.path in ("/api/cancel", "/api/remove"):
                jobs.action(self.path[5:], data["id"])
                return self._json({"ok": True})
            return self._json({"error": "Unknown route."}, 404)
        except MediaError as exc:
            return self._json({"error": str(exc)}, 400)
        except (KeyError, ValueError, TypeError, RecursionError):
            return self._json({"error": "Check the input and try again."}, 400)
        except OSError:
            return self._json({"error": "Could not read the file. Check device storage."}, 500)


def main():
    parser = argparse.ArgumentParser(description="PocketFetch local media saver")
    parser.add_argument("--port", default=8765, type=int)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if not all(shutil.which(tool) for tool in ("ffmpeg", "ffprobe")):
        parser.error("Install FFmpeg and ffprobe first. See README.md.")
    with (
        tempfile.TemporaryDirectory(prefix="pocketfetch-") as tmp,
        Server(args.port, tmp) as server,
    ):
        url = f"http://127.0.0.1:{server.server_port}"
        print(f"PocketFetch is ready at {url}  •  Press Ctrl+C to stop.", flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("Cleaning up temporary files.")


if __name__ == "__main__":
    main()
