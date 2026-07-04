"""RemoteRegistry — the client half of the Intelligence Fabric's first
slice (see `registry_server.py`'s module docstring for the full picture).
A `RegistryBackend` that talks to a `RegistryServer` over real HTTP instead
of reading a local directory — everything that accepts a `RegistryBackend`
(the Planner, once wired via `planner.plan`'s `registry_backend` parameter)
works identically whether it's pointed at a `LocalFileRegistry` or this.

Uses only the standard library (`urllib.request`) for the client side too —
same reasoning as `registry_server.py`: no new dependency was justified for
four HTTP calls.
"""

from __future__ import annotations

import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from thinkingfabric.contract import load_and_validate
from thinkingfabric.schema import ContractValidationError


class RegistryConnectionError(Exception):
    """Raised when a RemoteRegistry can't reach its server at all — distinct
    from ContractValidationError (the server *was* reached and rejected the
    contract), so callers can tell "network problem" apart from "bad data"."""


class RemoteRegistry:
    """A RegistryBackend backed by a real HTTP call to a `RegistryServer`
    instance, rather than a local directory.

    Rejects anything that isn't http(s) at construction — a real gap
    bandit's B310 flagged correctly: `urllib.request.urlopen` will happily
    open a `file://` URL too, which would turn a caller-supplied
    `--registry-url` into an arbitrary local file read. Scheme-checked once
    here rather than suppressed, so every call this instance ever makes is
    covered, not just the one bandit happened to point at.
    """

    def __init__(self, base_url: str, timeout_s: float = 10.0):
        if not base_url.startswith(("http://", "https://")):
            raise ValueError(f"base_url must be http:// or https://, got: {base_url!r}")
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s

    def _request(self, method: str, path: str, body: dict | None = None) -> tuple[int, object]:
        url = f"{self.base_url}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = Request(url, data=data, method=method, headers=headers)
        try:
            with urlopen(req, timeout=self.timeout_s) as resp:  # nosec B310 - scheme is validated in __init__ above
                return resp.status, json.loads(resp.read())
        except HTTPError as e:
            return e.code, json.loads(e.read())
        except URLError as e:
            raise RegistryConnectionError(f"could not reach {self.base_url}: {e.reason}") from e

    def publish(self, contract_path: str | Path) -> str:
        """Validated client-side first (fail fast, same as
        LocalFileRegistry.publish), then POSTed as JSON. Returns the
        server's id@version key as a plain string — there's no local file
        to point a Path back to once the contract lives on a remote server."""
        contract = load_and_validate(contract_path)
        status, payload = self._request("POST", "/contracts", body=contract)
        if status == 422:
            raise ContractValidationError(payload["errors"])
        if status != 201:
            raise RegistryConnectionError(f"unexpected status {status} publishing to {self.base_url}: {payload}")
        return payload["key"]

    def list_all(self) -> list[dict]:
        _, payload = self._request("GET", "/contracts")
        return payload

    def search(self, query: str) -> list[dict]:
        _, payload = self._request("GET", f"/contracts/search?{urlencode({'q': query})}")
        return payload

    def get(self, capability_id: str, version: str | None = None) -> dict | None:
        params = {"id": capability_id}
        if version is not None:
            params["version"] = version
        status, payload = self._request("GET", f"/contracts/get?{urlencode(params)}")
        if status == 404:
            return None
        return payload
