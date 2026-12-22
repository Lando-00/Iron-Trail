"""High-level health-data entry point.

This module is the public ``load_health()`` dispatcher used by the rest of
the app (sidebar uploader, scripts). It does format detection, routes to the
right adapter, and returns a :class:`HealthRawBundle`. Streamlit caching
lives on the sidebar layer, not here — this module is pure logic.
"""
from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from . import healthsync_csv, samsung_zip
from . import schema as hsch


SUPPORTED_FORMATS = ("samsung_zip", "healthsync_csv")


def detect_format(source: Any) -> str | None:
    """Sniff ``source`` and return the matching adapter name, or ``None``."""
    # Resolve to a peek-able view of the data so we can test multiple formats
    # without exhausting a single-shot stream.
    if isinstance(source, (str, Path)):
        path = Path(source)
        if not path.exists():
            return None
        if path.suffix.lower() == ".zip":
            return "samsung_zip" if samsung_zip.is_samsung_zip(path) else None
        if path.suffix.lower() == ".csv":
            return "healthsync_csv" if healthsync_csv.is_healthsync_csv(path) else None
        return None

    if isinstance(source, (bytes, bytearray)):
        buf = bytes(source)
        if buf[:2] == b"PK":  # ZIP magic
            return "samsung_zip" if samsung_zip.is_samsung_zip(io.BytesIO(buf)) else None
        return "healthsync_csv" if healthsync_csv.is_healthsync_csv(io.BytesIO(buf)) else None

    if hasattr(source, "read"):
        # File-like — copy once and re-use.
        pos = source.tell() if source.seekable() else 0
        buf = source.read()
        if source.seekable():
            source.seek(pos)
        return detect_format(buf)

    return None


def load_health(source: Any, *, format: str | None = None) -> hsch.HealthRawBundle:
    """Load a health export from ``source``.

    Parameters
    ----------
    source
        ``Path``, ``str``, ``bytes``, or file-like object.
    format
        One of ``SUPPORTED_FORMATS``. When ``None`` the format is auto-detected.

    Returns
    -------
    HealthRawBundle
        Raw long-format DataFrames. ``HealthRawBundle.empty()`` if the format
        cannot be detected — this keeps the rest of the app branchable on
        ``bundle.is_empty()`` rather than on ``None``.
    """
    if format is None:
        format = detect_format(source)

    if format == "samsung_zip":
        return samsung_zip.parse(source)
    if format == "healthsync_csv":
        return healthsync_csv.parse(source)

    return hsch.HealthRawBundle.empty()
