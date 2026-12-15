"""Local backend runner with Windows-compatible asyncio bootstrap."""

from __future__ import annotations

import os

import uvicorn

from app.runtime_bootstrap import ensure_windows_selector_event_loop_policy


def main() -> None:
    ensure_windows_selector_event_loop_policy()
    uvicorn.run(
        "app.main:app",
        host=os.getenv("BACKEND_HOST", "0.0.0.0"),
        port=int(os.getenv("BACKEND_PORT", "18181")),
        # Keep process state stable; code changes take effect after an explicit restart.
        reload=False,
    )


if __name__ == "__main__":
    main()
