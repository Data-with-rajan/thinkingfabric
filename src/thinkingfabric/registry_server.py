"""Registry Server — the Intelligence Fabric's first working slice
(WHITEPAPER.md's Intelligence Fabric diagram, ARCHITECTURE.md's federation
picture): a real HTTP server exposing a registry over the network, so a
Planner running on one machine can select and execute a capability
published from another.

Server-side storage is still a `LocalFileRegistry` (a real directory of
`*.yaml` files) — the "remote" part is the network boundary between client
and server, not a different storage mechanism. A production registry could
swap that storage without changing this HTTP contract at all, which is
exactly why `RegistryBackend` is a Protocol in the first place.

Deliberately built on the standard library (`http.server`), not a new web
framework dependency — four endpoints (publish/list/search/get) didn't
justify pulling in FastAPI/Flask the way A2A's actual protocol genuinely
required `a2a-sdk`. See `registry_remote.py` for the client half.

What this is NOT: multi-registry synchronization, conflict resolution, or
the "no registry is authoritative" federation model ARCHITECTURE.md's
diagram describes — this is one server, and a Planner talks to exactly one
RegistryBackend at a time (local or remote). Combining several is a later
increment; this slice proves the network boundary and the Protocol
abstraction actually work end to end.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from thinkingfabric.registry import DEFAULT_REGISTRY_DIR, LocalFileRegistry
from thinkingfabric.schema import ContractValidationError


def _make_handler(backend: LocalFileRegistry) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass  # keep test/CLI output clean; real request logging is a later concern

        def _send_json(self, status: int, payload: object) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802 (BaseHTTPRequestHandler's naming convention)
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            if parsed.path == "/contracts":
                self._send_json(200, backend.list_all())
            elif parsed.path == "/contracts/search":
                query = qs.get("q", [""])[0]
                self._send_json(200, backend.search(query))
            elif parsed.path == "/contracts/get":
                capability_id = qs.get("id", [None])[0]
                if capability_id is None:
                    self._send_json(400, {"error": "missing required query param 'id'"})
                    return
                version = qs.get("version", [None])[0]
                contract = backend.get(capability_id, version)
                if contract is None:
                    self._send_json(404, {"error": f"no capability '{capability_id}' (version={version})"})
                else:
                    self._send_json(200, contract)
            else:
                self._send_json(404, {"error": f"no such route: {parsed.path}"})

        def do_POST(self) -> None:  # noqa: N802
            if urlparse(self.path).path != "/contracts":
                self._send_json(404, {"error": f"no such route: {self.path}"})
                return
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length)
            try:
                contract = json.loads(body)
            except json.JSONDecodeError:
                self._send_json(400, {"error": "request body was not valid JSON"})
                return
            try:
                dest = backend.publish_contract(contract)
            except ContractValidationError as e:
                self._send_json(422, {"errors": e.errors})
                return
            self._send_json(201, {"key": dest.stem})

    return Handler


class RegistryServer:
    """A real, runnable registry HTTP server. Construct it, then either
    `.serve_forever()` in the foreground (what `tf registry-server start`
    does) or `.start()`/`.stop()` to run it in a background thread — the
    latter is what tests use so the test process can act as a client
    against a server it's also managing the lifecycle of, the same pattern
    `tests/fixtures/reverse_text_agent.py` uses for the A2A adapter tests."""

    def __init__(self, registry_dir: Path = DEFAULT_REGISTRY_DIR, host: str = "127.0.0.1", port: int = 0):
        self._backend = LocalFileRegistry(registry_dir)
        self._httpd = ThreadingHTTPServer((host, port), _make_handler(self._backend))
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        return self._httpd.server_address[1]

    @property
    def url(self) -> str:
        return f"http://{self._httpd.server_address[0]}:{self.port}"

    def start(self) -> None:
        """Run in a background daemon thread — for tests and programmatic use."""
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def serve_forever(self) -> None:
        """Run in the foreground, blocking — what `tf registry-server start` calls."""
        try:
            self._httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            self._httpd.server_close()
