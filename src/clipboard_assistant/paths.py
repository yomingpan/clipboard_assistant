"""Utilities for resolving project resources at runtime."""
from __future__ import annotations

import sys
from pathlib import Path


def _bundle_root() -> Path | None:
    """Return the PyInstaller extraction directory if running from a bundle."""
    base = getattr(sys, "_MEIPASS", None)
    if not base:
        return None
    try:
        return Path(base)
    except TypeError:
        return None


def project_root() -> Path:
    """Resolve the project root both for dev runs and bundled executables."""
    bundle = _bundle_root()
    if bundle:
        return bundle
    # src/clipboard_assistant/ -> src -> project root
    return Path(__file__).resolve().parents[2]


def resource_path(name: str) -> Path:
    """Return the absolute path to a bundled/static resource."""
    root = project_root()
    candidate = root / name
    if candidate.exists():
        return candidate
    # Fall back to the package directory for development overrides
    return Path(__file__).resolve().parent / name


def config_path() -> Path:
    """Return the preferred config.yaml path, supporting legacy layout."""
    root = project_root()
    primary = root / "config" / "config.yaml"
    if primary.exists():
        return primary
    legacy = root / "config.yaml"
    if legacy.exists():
        return legacy
    return primary
