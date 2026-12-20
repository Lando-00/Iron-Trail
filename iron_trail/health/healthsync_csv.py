"""Health Sync premium CSV adapter (Phase 3.4 — placeholder).

Health Sync (appyhapps) premium can export Samsung Health data to local CSV
files. The schema differs from Samsung's official ZIP export — typically
simpler files, one per metric. This adapter will be implemented once we
have a real Health Sync export to verify the column names against.

For now this module exists so ``ingest.load_health`` can dispatch on format
without ``ImportError`` and ``healthsync_csv.is_healthsync_csv`` is callable
as a no-op detector.
"""
from __future__ import annotations

from typing import Any

from . import schema as hsch


def is_healthsync_csv(source: Any) -> bool:
    """Return ``True`` if ``source`` looks like a Health Sync premium export.

    Phase 3.4 — until then this is a no-op that returns ``False`` so
    ``ingest.load_health`` falls through to Samsung ZIP detection.
    """
    # When implemented, this will sniff the first row(s) of the file to
    # recognise the Health Sync header signature.
    _ = source
    return False


def parse(source: Any) -> hsch.HealthRawBundle:
    """Parse a Health Sync premium export.

    Phase 3.4 — not yet implemented. Raises ``NotImplementedError`` to flag
    accidental routing here before the adapter ships.
    """
    raise NotImplementedError(
        "Health Sync CSV adapter is scheduled for Phase 3.4. "
        "For now, please use the official Samsung Health 'Download personal "
        "data' ZIP export from the Samsung Health app: "
        "Settings → Download personal data."
    )
