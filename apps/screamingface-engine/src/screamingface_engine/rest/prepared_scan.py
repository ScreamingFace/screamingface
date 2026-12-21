"""The pool the HTTP side runs a prepared root's static scan on (Unit 6, C14).

FEATURE: Router Recipe extension, Unit 6 prepared inputs. The root ``GET /?q=`` and ``POST /runs``
scan a root on the App's pool: the process's bounded pool (`runs.scan_pool`), or the one a test
sets on ``app.state.prepared_scan`` to hold or fill its slots.
"""

from __future__ import annotations

from fastapi import Request

from screamingface_engine.runs.scan_pool import PREPARED_SCAN, ScanPool


def app_scan_pool(request: Request) -> ScanPool:
    """The pool this request's App scans prepared roots on."""
    pool: ScanPool = getattr(request.app.state, "prepared_scan", PREPARED_SCAN)
    return pool


__all__ = ["app_scan_pool"]
