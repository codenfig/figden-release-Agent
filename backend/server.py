"""Serve the Figden release dashboard on this computer."""
import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .agent import db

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
        return [dict(row) for row in rows]
    finally:
        connection.close()


class Dashboard(BaseHTTPRequestHandler):
    def send(self, data, content_type):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        port = self.server.server_port
        if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            self.send_error(403)
            return
        if self.path == "/api/releases":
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
