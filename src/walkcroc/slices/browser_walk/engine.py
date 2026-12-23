"""Browser engine selection: Camoucat (formerly Camoufox) launcher.

The upstream project renamed Camoufox to Camoucat in December 2026;
the `camoufox` package remains as a compat wrapper. This module picks
whichever launcher is installed, reports whether the paired browser
binary is present without downloading anything, and supplies the
fetch command the daemon runs at init when provisioning is needed.
"""

from __future__ import annotations

import importlib
from typing import Any

_ENVIRONMENTS = (("camoucat", "Camoucat"), ("camoufox", "Camoufox"))


def _import_sync_api(module_name: str) -> object | None:
    try:
        return importlib.import_module(f"{module_name}.sync_api")
    except Exception:
        return None


def _launcher() -> tuple[type[Any], str] | None:
    for module_name, class_name in _ENVIRONMENTS:
        module = _import_sync_api(module_name)
        if module is None:
            continue
        found = getattr(module, class_name, None) or getattr(module, "Camoucat", None)
        if isinstance(found, type):
            return found, module_name
    return None


def launcher_class() -> type[Any]:
    """The Camoucat (or legacy Camoufox) sync launcher class."""
    picked = _launcher()
    if picked is None:
        msg = "no browser launcher installed (camoucat or camoufox required)"
        raise RuntimeError(msg)
    return picked[0]


def package_available() -> bool:
    """True when a browser launcher package can be imported."""
    return _launcher() is not None


def browser_present() -> bool:
    """True when the paired browser binary is installed (never downloads)."""
    picked = _launcher()
    if picked is None:
        return False
    module_name = picked[1]
    try:
        path_module = importlib.import_module(f"{module_name}.pkgman")
    except Exception:
        return False
    path_fn = getattr(path_module, f"{module_name}_path", None)
    if path_fn is None:
        return False
    try:
        path_fn(download_if_missing=False)
    except Exception:
        return False
    pkgman = getattr(path_module, "PKGMAN", None)
    launch = getattr(pkgman, "launch_path", None)
    if launch is None:
        return True
    try:
        launch()
    except Exception:
        return False
    return True


def fetch_module() -> str | None:
    """Module whose CLI installs the paired browser (`-m <module> fetch`)."""
    picked = _launcher()
    return picked[1] if picked is not None else None
