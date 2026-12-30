"""Thin daemon client: token from the state dir, HTTP only, no database."""

from __future__ import annotations

import os
from contextlib import suppress
from pathlib import Path
from typing import Any, cast

import httpx

from walkcroc.daemon import lifecycle


class ClientError(Exception):
    pass


class Client:
    def __init__(self, state_dir: Path, timeout: float = 5.0) -> None:
        self.state_dir = Path(state_dir)
        self.timeout = timeout
        self.info = lifecycle.read_service_info(self.state_dir)
        self.token = lifecycle.read_token(self.state_dir)

    def running(self) -> bool:
        if not self.info or not self.token:
            return False
        pid = self.info.get("pid")
        if not isinstance(pid, int):
            return False
        stored_start = self.info.get("proc_start")
        if (
            isinstance(stored_start, str)
            and stored_start
            and lifecycle.proc_starttime(pid) != stored_start
        ):
            return False
        with suppress(ProcessLookupError, PermissionError, OSError):
            os.kill(pid, 0)
            return True
        return False

    def _request(
        self, method: str, path: str, payload: object = None
    ) -> dict[str, Any]:
        if not self.running():
            msg = "daemon not running (no live service registry entry)"
            raise ClientError(msg)
        info = self.info or {}
        base = f"http://{info.get('host', '127.0.0.1')}:{info.get('port', 6799)}"
        headers = {"Authorization": f"Bearer {self.token}"}
        try:
            with httpx.Client(
                base_url=base, headers=headers, timeout=self.timeout
            ) as client:
                resp = client.request(method, path, json=payload)
                resp.raise_for_status()
                data: object = resp.json()
        except httpx.HTTPStatusError as e:
            detail = e.response.text.strip()[:300]
            msg = (
                f"daemon request failed: {method} {path} "
                f"-> {e.response.status_code}: {detail}"
            )
            raise ClientError(msg) from e
        except httpx.HTTPError as e:
            msg = f"daemon unreachable: {e}"
            raise ClientError(msg) from e
        if not isinstance(data, dict):
            msg = f"unexpected daemon response for {path}: {type(data).__name__}"
            raise ClientError(msg)
        return cast(dict[str, Any], data)

    def get(self, path: str) -> dict[str, Any]:
        return self._request("GET", path)

    def post(self, path: str) -> dict[str, Any]:
        return self._request("POST", path)

    def stats(self) -> dict[str, Any]:
        return self.get("/api/stats")

    def emails(
        self, domain: str = "", limit: int = 100, offset: int = 0
    ) -> dict[str, Any]:
        params = f"limit={limit}&offset={offset}"
        if domain:
            params = f"domain={domain}&{params}"
        return self.get(f"/api/emails?{params}")

    def neighbors(
        self, label: str, kind: str | None = None, hops: int = 1
    ) -> dict[str, Any]:
        path = f"/api/neighbors?label={label}&hops={hops}"
        if kind:
            path += f"&kind={kind}"
        return self.get(path)

    def _analysis_get(self, path: str) -> dict[str, Any]:
        previous = self.timeout
        self.timeout = 300.0
        try:
            return self.get(path)
        finally:
            self.timeout = previous

    def pagerank(
        self, label: str, kind: str | None = None, top: int = 20
    ) -> dict[str, Any]:
        path = f"/api/graph/pagerank?label={label}&top={top}"
        if kind:
            path += f"&kind={kind}"
        return self._analysis_get(path)

    def communities(self, limit: int = 20) -> dict[str, Any]:
        return self._analysis_get(f"/api/graph/communities?limit={limit}")

    def bridges(self, top: int = 20) -> dict[str, Any]:
        return self._analysis_get(f"/api/graph/bridges?top={top}")

    def cores(self, limit: int = 100) -> dict[str, Any]:
        return self._analysis_get(f"/api/graph/cores?limit={limit}")

    def influence(self, top: int = 20) -> dict[str, Any]:
        return self._analysis_get(f"/api/graph/influence?top={top}")

    def cliques(self, k: int = 3, limit: int = 20) -> dict[str, Any]:
        return self._analysis_get(f"/api/graph/cliques?k={k}&limit={limit}")

    def graph_path(
        self,
        from_label: str,
        to_label: str,
        from_kind: str | None = None,
        to_kind: str | None = None,
    ) -> dict[str, Any]:
        path = f"/api/graph/path?from_label={from_label}&to_label={to_label}"
        if from_kind:
            path += f"&from_kind={from_kind}"
        if to_kind:
            path += f"&to_kind={to_kind}"
        return self._analysis_get(path)

    def tree(self, domain: str) -> dict[str, Any]:
        return self.get(f"/api/tree?domain={domain}")

    def watch(self) -> dict[str, Any]:
        return self.get("/api/watch")

    def provenance(self, domain: str = "", email: str = "") -> dict[str, Any]:
        params = f"domain={domain}" if domain else f"email={email}"
        return self.get(f"/api/provenance?{params}")

    def reorganise(self) -> dict[str, Any]:
        previous = self.timeout
        self.timeout = 300.0
        try:
            return self.post("/api/reorganise")
        finally:
            self.timeout = previous

    def scrape(self, url: str) -> dict[str, Any]:
        previous = self.timeout
        self.timeout = 300.0
        try:
            return self._request("POST", "/api/scrape", {"url": url})
        except ClientError as e:
            return {"url": url, "error": str(e)}
        finally:
            self.timeout = previous

    def stop(self) -> dict[str, Any]:
        return self.post("/api/stop")

    def status(self) -> dict[str, Any]:
        return self.get("/api/status")

    def doctor(self) -> dict[str, Any]:
        return self.get("/api/doctor")

    def plan(self, spec_text: str) -> dict[str, Any]:
        try:
            return self._request("POST", "/api/plan", {"spec": spec_text})
        except ClientError as e:
            return {"valid": False, "errors": [str(e)]}
