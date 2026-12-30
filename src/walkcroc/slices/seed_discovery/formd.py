"""SEC Form D driven adapter: EDGAR EFTS issuer names -> validated domains."""

from __future__ import annotations

import re
from typing import Any, cast

import httpx

from walkcroc.kernel.context import SliceContext, SliceResult
from walkcroc.slices.seed_discovery.register import register_candidates

_FUND_WORDS = (
    "fund",
    "partners",
    "capital",
    "holdings",
    "arbitrage",
    "trust",
    "l.p.",
    "llc",
    "venture",
    "management",
)


def _slug(name: str) -> str:
    clean = re.sub(r"\(CIK.*?\)", "", name, flags=re.I)
    clean = re.sub(
        r"\b(inc|corp|corporation|ltd|llc|co|company)\b\.?", "", clean, flags=re.I
    )
    return re.sub(r"[^a-z0-9]", "", clean.lower())[:24]


def collect(ctx: SliceContext) -> SliceResult:
    result = SliceResult()
    cfg = ctx.config
    base = str(
        getattr(cfg, "seeds_formd_base_url", "https://efts.sec.gov/LATEST/search-index")
    ).rstrip("/")
    ua = str(getattr(cfg, "seeds_formd_user_agent", "") or "")
    if not ua:
        with (ctx.out_dir / "events.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(
                '{"event":"seed.source_unavailable","via":"formd",'
                '"reason":"missing_user_agent"}\n'
            )
        return result
    try:
        with httpx.Client(timeout=25, headers={"User-Agent": ua}) as client:
            params: dict[str, str] = {"q": '"Form D"', "forms": "D"}
            win_from = str(getattr(cfg, "seeds_window_from", "") or "")
            win_to = str(getattr(cfg, "seeds_window_to", "") or "")
            if win_from and win_to:
                params.update(
                    {"dateRange": "custom", "startdt": win_from, "enddt": win_to}
                )
            resp = client.get(base, params=params)
            resp.raise_for_status()
            data = cast(dict[str, Any], resp.json())
    except Exception as e:
        result.errors += 1
        ctx.log_failure("seeds:formd", base, f"{type(e).__name__}: {e}")
        return result
    hits = cast(dict[str, Any], data.get("hits") or {}).get("hits") or []
    names: list[str] = []
    for hit in cast(list[dict[str, Any]], hits):
        source = cast(dict[str, Any], hit.get("_source") or {})
        for name in cast(list[str], source.get("display_names") or []):
            low = name.lower()
            if any(word in low for word in _FUND_WORDS):
                continue
            names.append(str(name))
    slugs = [
        _slug(name)
        for name in names[: int(getattr(cfg, "seeds_formd_max_per_cycle", 100))]
    ]
    candidates = [
        f"https://{slug}.{tld}"
        for slug in slugs
        if len(slug) >= 3
        for tld in getattr(cfg, "seeds_formd_tlds", ["com", "io", "ai"])
    ]
    accepted = register_candidates(
        ctx,
        candidates,
        via="formd",
        source_url=base,
        max_total=int(getattr(cfg, "seeds_max_per_source_per_cycle", 100)),
        validate=bool(getattr(cfg, "seeds_validate", True)),
    )
    result.pages += len(names)
    result.emails += accepted
    return result
