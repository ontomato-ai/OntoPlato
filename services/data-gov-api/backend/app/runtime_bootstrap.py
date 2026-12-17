"""Runtime bootstrap helpers that must run before async runtime objects start."""

from __future__ import annotations

import asyncio
import sys


def ensure_windows_selector_event_loop_policy() -> None:
    """Use the Windows selector loop required by psycopg async connections."""
    if sys.platform == "win32" and hasattr(asyncio, "WindowsSelectorEventLoopPolicy"):
        current_policy = asyncio.get_event_loop_policy()
        if current_policy.__class__.__name__ != "WindowsSelectorEventLoopPolicy":
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def current_event_loop_is_psycopg_compatible() -> bool:
    """Return whether the currently running loop can host psycopg async IO."""
    if sys.platform != "win32":
        return True
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return True
    return loop.__class__.__name__ != "ProactorEventLoop"
