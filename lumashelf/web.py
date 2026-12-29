"""Read-only, loopback-only HTTP viewer. Files are addressed by index ID."""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import content, index


def serve(db, port):
    class Handler(BaseHTTPRequestHandler):
        def send(self, data, mime="application/json", code=200):
            self.send_response(code)
            self.send_header("Content-Type", mime)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'",
            )
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.headers.get("Host") not in {
                f"127.0.0.1:{port}",
                f"localhost:{port}",
            }:
                return self.send_error(403)
            request = urlsplit(self.path)
            args = {k: v[0] for k, v in parse_qs(request.query).items()}
            try:
                if request.path == "/":
                    return self.send(
                        Path(__file__).with_name("shelf.html").read_bytes(),
                        "text/html; charset=utf-8",
                    )
                items = {r["id"]: r for r in index.inventory(db) if r["active"]}
                if request.path == "/inventory":
                    data = [
                        dict(
                            id=r["id"],
                            name=Path(r["path"]).name,
                            kind=r["kind"],
                            title=r["title"],
                            folder=Path(r["path"]).parent.name,
                        )
                        for r in items.values()
                    ]
                elif request.path == "/search":
                    kind = args["kind"]
                    if kind not in ("paper", "image"):
                        raise ValueError("无效类型")
                    data = index.Search(db, kind).query(
                        args["q"][:500], min(int(args.get("k", 6)), 30)
                    )
                    for row in data:
                        row["name"] = Path(row.pop("path")).name
                elif request.path == "/preview":
                    item = items[int(args["id"])]
                    p = Path(item["path"])
                    if p.resolve() != p:
                        raise ValueError("路径已变更")
                    if item["kind"] == "paper":
                        with content.document(p) as doc:
                            page = doc[max(0, int(args.get("page", 1)) - 1)]
                            return self.send(
                                page.get_pixmap(dpi=110).tobytes("jpeg"), "image/jpeg"
                            )
                    img = content.image(p)
                    img.thumbnail((1440, 1080))
                    buf = BytesIO()
                    img.save(buf, "JPEG", quality=90)
                    return self.send(buf.getvalue(), "image/jpeg")
                else:
                    return self.send_error(404)
                self.send(json.dumps(data, ensure_ascii=False).encode())
            except (ConnectionResetError, BrokenPipeError):
                pass
            except Exception as exc:
                self.send(json.dumps({"error": str(exc)}).encode(), code=400)

    with HTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"LumaShelf · http://127.0.0.1:{port}", flush=True)
        server.serve_forever()
