"""Loopback FastAPI surface: auth, middleware and routes."""

from __future__ import annotations

import os
import threading
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.responses import Response

from walkcroc.daemon import lifecycle, policy
from walkcroc.daemon.api.doctor import doctor_payload
from walkcroc.daemon.api.live import DaemonState, event_log_path
from walkcroc.daemon.api.responses import (
    HealthOut,
    PlanRequest,
    ScrapeRequest,
    emails_payload,
    plan_payload,
    tree_payload,
)
from walkcroc.daemon.api.status import snapshot, spec_summaries
from walkcroc.daemon.api.today import today_block
from walkcroc.daemon.api.version import VERSION
from walkcroc.kernel.graph import GraphDB


def _require_auth(state: DaemonState, request: Request) -> None:
    expected = lifecycle.read_token(state.state_dir) or ""
    reason = policy.authorize(
        request.headers.get("Authorization"),
        request.headers.get("Host", ""),
        expected,
        state.port,
    )
    if reason is None:
        return
    lifecycle.append_event(
        event_log_path(state.state_dir),
        "auth.failed",
        {"reason": reason, "path": request.url.path},
    )
    status = 403 if reason == "bad_host" else 401
    raise HTTPException(status_code=status, detail=reason)


def _install_error_handlers(app: FastAPI, state: DaemonState) -> None:
    @app.exception_handler(HTTPException)
    async def _http_error(request: Request, exc: HTTPException) -> JSONResponse:
        del request
        return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})

    semaphore = threading.Semaphore(16)

    @app.middleware("http")
    async def _middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = uuid.uuid4().hex
        if not semaphore.acquire(blocking=False):
            return JSONResponse(
                status_code=503,
                content={"error": "saturated"},
                headers={"X-Request-Id": request_id},
            )
        try:
            response = await call_next(request)
        except Exception as e:
            lifecycle.append_event(
                event_log_path(state.state_dir),
                "daemon.handler_error",
                {"detail": f"{type(e).__name__}: {e}"[:300]},
            )
            return JSONResponse(
                status_code=500,
                content={"error": "internal"},
                headers={"X-Request-Id": request_id},
            )
        finally:
            semaphore.release()
        response.headers["X-Request-Id"] = request_id
        return response


def _install_read_routes(app: FastAPI, state: DaemonState) -> None:
    @app.get("/api/health", response_model=HealthOut)
    def health() -> HealthOut:
        return HealthOut(
            status="ok",
            service="walkcroc",
            phase=state.phase,
            config_version=state.config_version,
            restart_required=state.restart_required,
            version=VERSION,
            pid=os.getpid(),
            uptime=round(time.time() - state.started_at, 3),
        )

    @app.get("/api/ready")
    def ready(request: Request) -> JSONResponse:
        _require_auth(state, request)
        db_ok = state.frontier.probe_write() if state.frontier else False
        fleet = state.fleet
        fleet_ok = fleet is None or (
            fleet.stats()["alive"] >= 1 and not fleet.stats()["unavailable"]
        )
        is_ready = db_ok and fleet_ok and state.phase == "running"
        return JSONResponse(
            status_code=200 if is_ready else 503,
            content={
                "ready": is_ready,
                "checks": {"db": db_ok, "fleet": fleet_ok},
                "phase": state.phase,
            },
        )

    @app.get("/api/stats")
    def stats(request: Request) -> dict[str, object]:
        _require_auth(state, request)
        snap = snapshot(state)
        return {
            "frontier": snap["frontier"],
            "graph": snap["graph"],
            "today": today_block(state),
        }

    @app.get("/api/doctor")
    def doctor(request: Request) -> dict[str, object]:
        _require_auth(state, request)
        return doctor_payload(state)

    @app.get("/api/emails")
    def emails(
        request: Request, domain: str = "", limit: int = 100, offset: int = 0
    ) -> dict[str, object]:
        _require_auth(state, request)
        return emails_payload(state, domain, min(1000, limit), max(0, offset))

    @app.get("/api/provenance")
    def provenance(
        request: Request, domain: str = "", email: str = ""
    ) -> dict[str, object]:
        _require_auth(state, request)
        graph = state.graph or GraphDB(state.out_dir / "graph.db")
        if email:
            return {"email": email, "found_on": graph.find_on(email)}
        if domain:
            return {"domain": domain, "seed_origin": graph.seed_origin(domain)}
        return {"error": "provide domain or email"}

    @app.get("/api/neighbors")
    def neighbors(
        request: Request,
        label: str = "",
        kind: str | None = None,
        hops: int = 1,
    ) -> JSONResponse:
        _require_auth(state, request)
        graph = state.graph or GraphDB(state.out_dir / "graph.db")
        if not label:
            return JSONResponse(
                status_code=404, content={"error": "not_found", "label": label}
            )
        if hops and hops > 1:
            found_hops = graph.multi_hop_neighbors(label, kind or None, hops, 200)
            if found_hops is None:
                return JSONResponse(
                    status_code=404, content={"error": "not_found", "label": label}
                )
            return JSONResponse(status_code=200, content=found_hops)
        found = graph.neighborhood(label, kind or None)
        if found is None:
            return JSONResponse(
                status_code=404, content={"error": "not_found", "label": label}
            )
        return JSONResponse(status_code=200, content=found)

    @app.get("/api/graph/pagerank")
    def graph_pagerank(
        request: Request, label: str = "", kind: str | None = None, top: int = 20
    ) -> JSONResponse:
        from walkcroc.kernel.graph.analysis import personalized_pagerank

        _require_auth(state, request)
        graph = state.graph or GraphDB(state.out_dir / "graph.db")
        found = personalized_pagerank(graph, label, kind or None, max(1, min(200, top)))
        if found is None:
            return JSONResponse(
                status_code=404, content={"error": "not_found", "label": label}
            )
        return JSONResponse(status_code=200, content=found)

    @app.get("/api/graph/communities")
    def graph_communities_ep(request: Request, limit: int = 20) -> dict[str, object]:
        from walkcroc.kernel.graph.analysis import communities as graph_communities

        _require_auth(state, request)
        graph = state.graph or GraphDB(state.out_dir / "graph.db")
        return graph_communities(graph, max(1, min(200, limit)))

    @app.get("/api/graph/path")
    def graph_path_ep(
        request: Request,
        from_label: str = "",
        to_label: str = "",
        from_kind: str | None = None,
        to_kind: str | None = None,
    ) -> JSONResponse:
        from walkcroc.kernel.graph.analysis import shortest_path as graph_shortest_path

        _require_auth(state, request)
        graph = state.graph or GraphDB(state.out_dir / "graph.db")
        found = graph_shortest_path(
            graph, from_label, to_label, from_kind or None, to_kind or None
        )
        if found is None:
            return JSONResponse(
                status_code=404,
                content={"error": "not_found", "from": from_label, "to": to_label},
            )
        return JSONResponse(status_code=200, content=found)

    @app.get("/api/graph/bridges")
    def graph_bridges_ep(request: Request, top: int = 20) -> dict[str, object]:
        from walkcroc.kernel.graph.analysis import bridges as graph_bridges

        _require_auth(state, request)
        graph = state.graph or GraphDB(state.out_dir / "graph.db")
        return graph_bridges(graph, max(1, min(200, top)))

    @app.get("/api/graph/cores")
    def graph_cores_ep(request: Request, limit: int = 100) -> dict[str, object]:
        from walkcroc.kernel.graph.analysis import cores as graph_cores

        _require_auth(state, request)
        graph = state.graph or GraphDB(state.out_dir / "graph.db")
        return graph_cores(graph, max(1, min(1000, limit)))

    @app.get("/api/graph/influence")
    def graph_influence_ep(request: Request, top: int = 20) -> dict[str, object]:
        from walkcroc.kernel.graph.analysis import influence as graph_influence

        _require_auth(state, request)
        graph = state.graph or GraphDB(state.out_dir / "graph.db")
        return graph_influence(graph, max(1, min(200, top)))

    @app.get("/api/graph/cliques")
    def graph_cliques_ep(
        request: Request, k: int = 3, limit: int = 20
    ) -> dict[str, object]:
        from walkcroc.kernel.graph.analysis import cliques as graph_cliques

        _require_auth(state, request)
        graph = state.graph or GraphDB(state.out_dir / "graph.db")
        return graph_cliques(graph, max(2, min(10, k)), max(1, min(200, limit)))

    @app.get("/api/tree")
    def tree(request: Request, domain: str = "") -> dict[str, object]:
        _require_auth(state, request)
        return tree_payload(state, domain)

    @app.get("/api/watch")
    def watch(request: Request) -> dict[str, object]:
        _require_auth(state, request)
        return {"today": today_block(state), **snapshot(state)}

    @app.get("/api/status")
    def status(request: Request) -> dict[str, object]:
        _require_auth(state, request)
        return {
            "mode": state.mode,
            "config_version": state.config_version,
            "restart_required": state.restart_required,
            "specs": spec_summaries(state, snapshot(state)),
        }


def _install_command_routes(app: FastAPI, state: DaemonState) -> None:
    @app.post("/api/scrape")
    def scrape(request: Request, body: ScrapeRequest) -> JSONResponse:
        from walkcroc.daemon.api.scrape import scrape_payload

        _require_auth(state, request)
        payload, status = scrape_payload(state, body.url)
        return JSONResponse(status_code=status, content=payload)

    @app.post("/api/plan")
    def plan(request: Request, body: PlanRequest) -> JSONResponse:
        _require_auth(state, request)
        payload, status = plan_payload(state, body.spec)
        return JSONResponse(status_code=status, content=payload)

    @app.post("/api/reorganise")
    def reorganise(request: Request) -> dict[str, object]:
        _require_auth(state, request)
        from walkcroc.bootstrap.progress import maybe_reorganise
        from walkcroc.kernel.config import CrawlConfig
        from walkcroc.kernel.context import SliceContext
        from walkcroc.kernel.frontier import Frontier

        graph = state.graph or GraphDB(state.out_dir / "graph.db")
        frontier = state.frontier or Frontier(state.out_dir / "frontier.db")
        cfg = state.crawl_config or CrawlConfig(out_dir=state.out_dir)
        try:
            ctx = SliceContext(
                graph=graph,
                frontier=frontier,
                seeds=set(),
                config=cfg,
                out_dir=state.out_dir,
            )
            report = maybe_reorganise(ctx, set(), force=True)
        finally:
            if state.graph is None:
                graph.close()
            if state.frontier is None:
                frontier.close()
        if report is None:
            return {"ran": False, "reason": "disabled_or_no_domains"}
        return {
            "ran": True,
            "removed_junk_emails": report.get("removed_junk_emails"),
            "reclassified": report.get("reclassified"),
            "pruned_generic": report.get("pruned_generic"),
            "pruned_github_npm_noise": report.get("pruned_github_npm_noise"),
        }

    @app.post("/api/stop")
    def stop(request: Request) -> dict[str, object]:
        _require_auth(state, request)
        if state.phase in ("draining", "stopping", "stopped"):
            return {"stopping": True, "phase": state.phase}
        state.phase = "draining"
        state.stop.set()
        return {"stopping": True, "phase": state.phase}


def create_app(state: DaemonState) -> FastAPI:
    app = FastAPI(title="walkcroc", version=VERSION)
    _install_error_handlers(app, state)
    _install_read_routes(app, state)
    _install_command_routes(app, state)
    return app
