"""Serve the Figden release dashboard on this computer."""
import argparse
import json
import subprocess
import sys
from threading import Lock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import re

from .agent import HOME, db
from .cover import ditto_jpeg

ROOT = Path(__file__).resolve().parents[1]
CONNECT_LOCK = Lock()
connect_process = None
browser_action = None
FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}


def queue():
    connection = db()
    try:
        rows = connection.execute(
            """SELECT source_id, state, ref,
                      json_extract(payload, '$.title') AS title,
                      json_extract(payload, '$.release_date') AS release_date
               FROM queue ORDER BY rowid DESC"""
        )
        releases = [dict(row) for row in rows]
        queued = {release["source_id"] for release in releases}
        for manifest in sorted((HOME / "imports").glob("*/track.json"), key=lambda path: path.stat().st_mtime, reverse=True):
            try:
                track = json.loads(manifest.read_text(encoding="utf-8"))
                if track["source_id"] not in queued:
                    releases.append({key: track[key] for key in ("source_id", "title", "state")})
            except (OSError, ValueError, KeyError):
                continue
        return releases
    finally:
        connection.close()


class Dashboard(BaseHTTPRequestHandler):
    def send(self, data, content_type, status=200):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; media-src 'self' blob:; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        global connect_process, browser_action

        port = self.server.server_port
        host = self.headers.get("Host")
        if (host not in {f"127.0.0.1:{port}", f"localhost:{port}"}
                or self.headers.get("Origin") != f"http://{host}"
                or self.headers.get("X-Figden-Action") != "dashboard"):
            self.send_error(403)
            return
        if urlsplit(self.path).path == "/api/cover":
            self.make_cover()
            return
        if self.path not in {"/api/connect", "/api/import-liked"}:
            self.send_error(404)
            return
        action = self.path.rsplit("/", 1)[-1]
        args = ["connect", "--wait-for-close"]
        if action == "import-liked":
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 4096:
                    raise ValueError()
                title = json.loads(self.rfile.read(size))["title"].strip()
                if not 0 < len(title) <= 180 or any(ord(c) < 32 for c in title):
                    raise ValueError()
            except (ValueError, TypeError, KeyError, AttributeError):
                self.send_error(400)
                return
            args = ["import-liked", "--", title]
        with CONNECT_LOCK:
            if connect_process is not None and connect_process.poll() is None:
                self.send_error(409)
                return
            HOME.mkdir(mode=0o700, exist_ok=True)
            try:
                with (HOME / f"{action}.log").open("w", encoding="utf-8") as log:
                    connect_process = subprocess.Popen(
                        [sys.executable, str(ROOT / "agent.py"), *args],
                        stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                    )
                browser_action = action
            except OSError:
                self.send_error(500)
                return
        self.send(b'{"status":"starting"}', "application/json; charset=utf-8")

    def make_cover(self):
        url = urlsplit(self.path)
        draft_id = parse_qs(url.query).get("id", [""])[0]
        if not re.fullmatch(r"[a-f0-9-]{36}", draft_id):
            self.send_error(400)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 15_000_000:
                self.send_error(413)
                return
            body = self.rfile.read(length)
            folder = HOME / "dashboard-covers"
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            if self.headers.get_content_type() == "application/json":
                data = json.loads(body)
                from tempfile import TemporaryDirectory

                with TemporaryDirectory(dir=folder) as directory:
                    output = Path(directory) / "cover.jpg"
                    result = subprocess.run(
                        [sys.executable, str(ROOT / "agent.py"), "cover",
                         f"--mood={data['mood']}", "--output", str(output), "--", str(data["title"])],
                        capture_output=True, text=True, timeout=210,
                    )
                    if result.returncode:
                        self.send(result.stderr.encode(), "text/plain; charset=utf-8", 422)
                        return
                    jpeg = output.read_bytes()
            else:
                jpeg = ditto_jpeg(body)
            output = folder / f"{draft_id}.jpg"
            from tempfile import NamedTemporaryFile

            with NamedTemporaryFile(dir=folder, delete=False) as temporary:
                temporary.write(jpeg)
            temporary_path = Path(temporary.name)
            try:
                temporary_path.replace(output)
            finally:
                temporary_path.unlink(missing_ok=True)
            self.send(b'{"saved":true}', "application/json; charset=utf-8")
        except (ValueError, OSError, KeyError, TypeError, subprocess.TimeoutExpired):
            self.send(b"Use square artwork, or check your image API settings.", "text/plain; charset=utf-8", 422)

    def do_GET(self):
        port = self.server.server_port
        if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            self.send_error(403)
            return
        cover = re.fullmatch(r"/api/cover/([a-f0-9-]{36})", urlsplit(self.path).path)
        if cover:
            path = HOME / "dashboard-covers" / f"{cover[1]}.jpg"
            if path.is_file():
                self.send(path.read_bytes(), "image/jpeg")
            else:
                self.send_error(404)
        elif self.path == "/api/import-status":
            with CONNECT_LOCK:
                exit_code = connect_process.poll() if browser_action == "import-liked" else None
                state = "idle" if browser_action != "import-liked" else (
                    "waiting" if exit_code is None else "failed" if exit_code else "done"
                )
                result = {"state": state}
                if state in {"done", "failed"}:
                    log = (HOME / "import-liked.log").read_text(encoding="utf-8")
                    match = re.search(r'^\{\s*"imported":.*?^\}', log, re.M | re.S)
                    if match:
                        result.update(json.loads(match[0]))
            self.send(json.dumps(result).encode(), "application/json; charset=utf-8")
        elif self.path == "/api/releases":
            self.send(json.dumps(queue()).encode(), "application/json; charset=utf-8")
        elif self.path in FILES:
            filename, content_type = FILES[self.path]
            self.send((FRONTEND / filename).read_bytes(), content_type)
        else:
            self.send_error(404)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), Dashboard) as server:
        print(f"Figden dashboard: http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
