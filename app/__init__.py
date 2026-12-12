"""better-ssh application package."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version


def _detect_version() -> str:
    """Return the installed distribution version, or "unknown" in a bare checkout."""
    try:
        return version("better-ssh")
    except PackageNotFoundError:
        return "unknown"


__version__ = _detect_version()

__all__ = ["__version__"]
