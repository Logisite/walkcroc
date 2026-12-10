#!/usr/bin/env python3
"""Regenerate leadcrawler.py (single-file) from src/leadcrawler (source of truth).

Concatenates modules in dependency order, strips intra-package imports
(names resolve globally in the flat file), emits SimpleNamespace shims
for the aliased intel modules (github_intel, dns_intel, ...), preserves
the engine CLI's main/build_parser before the console section overrides
them, and strips mid-file __main__ guards. Run after any src change:

    python3 build_singlefile.py
    python3 -m py_compile leadcrawler.py
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src" / "leadcrawler"
OUT = ROOT / "leadcrawler.py"

ORDER = [
    "core/config.py", "core/models.py", "fetch/robots.py", "parse/extract.py",
    "fetch/fetcher.py", "store/frontier.py", "store/graphdb.py",
    "fetch/sitemap.py", "intel/seeds.py", "intel/github.py",
    "intel/registries.py", "intel/dns.py", "intel/hn.py", "intel/archive.py",
    "intel/graphwalk.py", "engine/scheduler.py", "engine/engine.py",
    "engine/mega.py", "cli/cli.py", "cli/stats.py", "cli/ops.py",
    "cli/run.py", "cli/tools.py", "cli/watch.py", "cli/console.py",
]
SHIMS = {  # section -> alias used by engine/mega call sites
    "intel/seeds.py": "seedlib",
    "intel/github.py": "github_intel",
    "intel/registries.py": "registry_intel",
    "intel/dns.py": "dns_intel",
    "intel/hn.py": "hn_intel",
    "intel/archive.py": "archive_intel",
    "intel/graphwalk.py": "graphwalk",
}
# indented intra-package imports inside functions -> replacements (same indent)
INDENTED = [
    ("from ..intel import github as github_intel", "pass  # github_intel: global shim"),
    ("from ..core.config import load_config_from_env", "pass  # load_config_from_env: global"),
    ("from ..engine.mega import MegaCrawler", "pass  # MegaCrawler: global"),
    ("from .cli import main as engine_main", "engine_main = _cli_main"),
    ("from .stats import _default_out_dir", "pass  # _default_out_dir: global"),
    ("from .cli import apply_args, build_parser as engine_parser, collect_domains",
     "engine_parser = _cli_build_parser  # apply_args/collect_domains: globals"),
]
INTRA = re.compile(r"^(from\s+\.|from\s+\.\.|from\s+leadcrawler\b|import\s+leadcrawler\b)")


def clean(rel: str, text: str) -> str:
    out: list[str] = []
    skip_guard_body = False
    for line in text.splitlines():
        if re.match(r"^(if|elif)\s+__name__\s*==", line):
            skip_guard_body = True
            continue
        if skip_guard_body:
            if line.strip() == "" or line.startswith((" ", "\t")):
                continue
            skip_guard_body = False
        stripped = line.strip()
        indent = line[: len(line) - len(line.lstrip())]
        hit = next((r for src, r in INDENTED if stripped == src), None)
        if hit is not None:
            out.append(indent + hit)
            continue
        if INTRA.match(stripped) and not indent:
            continue  # top-level intra-package import: name is global now
        if stripped.startswith("from __future__"):
            continue
        if "TOOLS_DIR = Path(__file__).resolve().parents[2]" in line:
            line = line.replace(".parents[2]", ".parent")  # single file lives in tools/crawler/
        out.append(line)
    return "\n".join(out)


def public_names(text: str) -> list[str]:
    names = re.findall(r"^(?:def|class)\s+(\w+)", text, re.M)
    return [n for n in names if not n.startswith("__")]


def main() -> int:
    parts = [
        "#!/usr/bin/env python3",
        '"""leadcrawler — single-file module (generated from src/leadcrawler by build_singlefile.py; package is source of truth)."""',
        "from __future__ import annotations",
        "import types as _types",
        "",
    ]
    for rel in ORDER:
        text = (SRC / rel).read_text(encoding="utf-8")
        parts.append(f"# {'=' * 70}\n# SECTION: {rel}\n# {'=' * 70}\n")
        parts.append(clean(rel, text).rstrip())
        parts.append("")
        if rel in SHIMS:
            names = public_names(text)
            args = ", ".join(f"{n}={n}" for n in names)
            parts.append(f"{SHIMS[rel]} = _types.SimpleNamespace({args})  # single-file shim for {rel}")
            parts.append("")
        if rel == "cli/cli.py":
            parts.append("_cli_main = main  # console section below overrides `main`")
            parts.append("_cli_build_parser = build_parser")
            parts.append("")
    parts.append('if __name__ == "__main__":')
    parts.append("    raise SystemExit(main())  # console main (last section wins)")
    OUT.write_text("\n".join(parts) + "\n", encoding="utf-8")
    # config loader looks for generic_localparts.txt beside the .py file:
    # ship a copy next to leadcrawler.py so single-file deployments load it too
    import shutil

    shutil.copy2(SRC / "core" / "generic_localparts.txt", ROOT / "generic_localparts.txt")
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB) + generic_localparts.txt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
