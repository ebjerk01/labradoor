#!/usr/bin/env python3
"""A minimal own backend for a Labradoor module (stdlib only). See docs/modules.md → `backend`.

    lab-admin keygen mymod          # on the gateway: prints the key once
    LAB_KEY=<that key> LAB_MODULE=mymod LAB_FROM=<gateway ip> python3 example_backend.py

The module's manifest then points `backend.url` at http://<this host>:8200 (no `backend.auth`).
"""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import labauth  # sdk/python/labauth.py, copied next to this file

KEY = bytes.fromhex(os.environ["LAB_KEY"])
MODULE = os.environ.get("LAB_MODULE", "mymod")
FROM = os.environ.get("LAB_FROM", "")  # the gateway's address; empty = any (testing only)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        claims = None
        if not FROM or self.client_address[0] == FROM:
            claims = labauth.verify(self.headers.get(labauth.HEADER), KEY, MODULE)
        if not claims:  # per request: never keep the user on the handler or the connection
            return self.reply(401, {"error": "not signed by the gateway"})
        if self.path == "/api/status":
            return self.reply(200, {"ok": True, "user": claims["u"], "role": claims["r"]})
        self.reply(404, {"error": "no such route"})

    def reply(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8200"))), Handler).serve_forever()
