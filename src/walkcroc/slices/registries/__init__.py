"""Registries slice: npm and PyPI maintainer deposits, seed-scoped."""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Callable, Iterator
from typing import Any, cast

import httpx

from walkcroc.kernel.context import SliceContext, SliceResult
from walkcroc.kernel.scheduling import on_target

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _get_json(base_url: str, path: str, params: dict[str, str]) -> dict[str, Any]:
    if urllib.parse.urlparse(base_url).scheme not in ("http", "https"):
        msg = f"refusing non-http registry endpoint: {base_url}"
        raise ValueError(msg)
    with httpx.Client(timeout=25) as client:
        resp = client.get(
            base_url + path,
            params=params,
            headers={"User-Agent": "Mozilla/5.0 (lead-research)"},
        )
        resp.raise_for_status()
        return cast(dict[str, Any], resp.json())


def _deposit(
    ctx: SliceContext,
    result: SliceResult,
    name: str,
    email: str,
    label: str,
    source: str,
) -> None:
    email = email.strip().lower()
    if not _EMAIL_RE.fullmatch(email):
        return
    if not on_target(email, ctx.seeds):
        result.skipped += 1
        return
    person = name.strip() if name and name.strip() else email.split("@")[0]
    if ctx.deposit_email(email, source, person=person):
        ctx.graph.add_edge("person", person, "maintainer_of", "repo", label, source)
        result.emails += 1
    else:
        result.skipped += 1


def _npm_section(ctx: SliceContext, result: SliceResult, domain: str) -> None:
    token = domain.split(".")[0]
    npm_src = f"{ctx.config.npm_base_url}/-/v1/search?text={token}"
    try:
        data = _get_json(
            ctx.config.npm_base_url, "/-/v1/search", {"text": token, "size": "10"}
        )
        objects = cast(list[dict[str, Any]], data.get("objects", []))
        for obj in objects[:10]:
            pkg = cast(dict[str, Any], obj.get("package", {}))
            name = pkg.get("name")
            if not name:
                continue
            label = f"npm:{name}"
            ctx.graph.upsert_node(
                "repo",
                label,
                {
                    "registry": "npm",
                    "name": name,
                    "homepage": pkg.get("links", {}).get("npm", ""),
                },
            )
            maintainers = cast(list[dict[str, Any]], pkg.get("maintainers", []) or [])
            for m in maintainers:
                if m.get("email"):
                    _deposit(
                        ctx,
                        result,
                        m.get("name") or "",
                        m["email"],
                        label,
                        f"{ctx.config.npm_base_url}/package/{name}",
                    )
    except Exception as e:
        result.errors += 1
        ctx.log_failure(
            "registries", npm_src, f"{type(e).__name__}: {e}", domain=domain
        )


def _deposit_field(
    ctx: SliceContext,
    result: SliceResult,
    info: dict[str, Any],
    field: str,
    label: str,
    token: str,
    seen: set[str],
) -> None:
    raw = info.get(field) or ""
    for name, email in re.findall(r"([^<>]+)<([^>]+)>", raw) or [(None, raw)]:
        for e in _EMAIL_RE.findall(email or ""):
            if e.lower() not in seen:
                seen.add(e.lower())
                _deposit(
                    ctx,
                    result,
                    (name or "").strip(),
                    e,
                    label,
                    f"{ctx.config.pypi_base_url}/project/{token}/",
                )


def _pypi_section(ctx: SliceContext, result: SliceResult, domain: str) -> None:
    token = domain.split(".")[0]
    pypi_src = f"{ctx.config.pypi_base_url}/pypi/{token}/json"
    try:
        data = _get_json(ctx.config.pypi_base_url, f"/pypi/{token}/json", {})
        info = cast(dict[str, Any], data.get("info", {}) or {})
        label = f"pypi:{token}"
        ctx.graph.upsert_node(
            "repo",
            label,
            {
                "registry": "pypi",
                "name": token,
                "homepage": info.get("home_page") or info.get("project_url") or "",
            },
        )
        seen: set[str] = set()
        for field in ("maintainer_email", "author_email"):
            _deposit_field(ctx, result, info, field, label, token, seen)
    except Exception as e:
        result.errors += 1
        ctx.log_failure(
            "registries", pypi_src, f"{type(e).__name__}: {e}", domain=domain
        )


def collect(ctx: SliceContext) -> SliceResult:
    result = SliceResult()
    for domain in sorted(ctx.seeds):
        if ctx.stop.is_set():
            break
        _npm_section(ctx, result, domain)
        _pypi_section(ctx, result, domain)
    return result


def quanta(
    ctx: SliceContext, domains: list[str] | None = None
) -> Iterator[tuple[str, Callable[[], SliceResult]]]:
    for domain in sorted(domains or ctx.seeds):
        yield "registries", (lambda d=domain: _one(ctx, d))


def _one(ctx: SliceContext, domain: str) -> SliceResult:
    result = SliceResult()
    if ctx.stop.is_set():
        return result
    _npm_section(ctx, result, domain)
    _pypi_section(ctx, result, domain)
    return result
