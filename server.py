#!/usr/bin/env python3
"""Tiny web server (standard library only) for the dashboard.

    python server.py --config config.toml --port 8787

Binds to 127.0.0.1 by default. There is no login: expose it only through Tailscale
(see README steps), never directly to the internet.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from config import load_config
from service import DEFAULT_RECORD_URL, Service

HERE = pathlib.Path(__file__).parent
STATIC = {
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
    "/favicon-32.png": ("favicon-32.png", "image/png"),
    "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png"),
}


def make_handler(svc):
    class Handler(BaseHTTPRequestHandler):
        server_version = "bcdash"

        def log_message(self, fmt, *args):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

        def _send(self, status, body, ctype="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status, obj):
            self._send(status, json.dumps(obj, default=str).encode())

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif path == "/api/data":
                svc.maybe_refresh()  # refresh-on-open if the data is old
                self._json(200, svc.snapshot())
            elif path in STATIC:
                name, ctype = STATIC[path]
                self._send(200, (HERE / name).read_bytes(), ctype)
            elif path == "/healthz":
                self._json(200, {"ok": True})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):
            # A custom header forces a CORS preflight for cross-site requests, which we
            # never answer, so other websites can't trigger renewals through your browser.
            if self.headers.get("x-bcdash") != "1":
                return self._json(403, {"error": "missing x-bcdash header"})
            length = int(self.headers.get("content-length") or 0)
            if length > 100_000:
                return self._json(413, {"error": "body too large"})
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self._json(400, {"error": "invalid JSON"})
            if not isinstance(body, dict):
                return self._json(400, {"error": "expected a JSON object"})
            path = self.path.split("?", 1)[0]
            if path == "/api/refresh":
                return self._json(200, svc.request_refresh())
            if path == "/api/renew":
                try:
                    return self._json(200, svc.renew(body.get("card"), body.get("checkout_ids") or []))
                except KeyError:
                    return self._json(404, {"error": "unknown card"})
                except ValueError as e:
                    return self._json(400, {"error": str(e)})
            return self._json(404, {"error": "not found"})

    return Handler


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8787)
    args = ap.parse_args()

    cfg, cards = load_config(args.config)
    svc = Service(cards,
                  due_soon_days=cfg.get("due_soon_days", 3),
                  refresh_minutes=cfg.get("refresh_minutes", 720),
                  stale_minutes=cfg.get("stale_minutes", 180),
                  record_url_template=cfg.get("record_url_template", DEFAULT_RECORD_URL),
                  timezone=cfg.get("timezone", "America/Toronto"))
    svc.start()
    httpd = ThreadingHTTPServer((args.host, args.port), make_handler(svc))
    httpd.daemon_threads = True
    print(f"Serving on http://{args.host}:{args.port}  ({len(cards)} cards)", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        svc.stop()


if __name__ == "__main__":
    main()
