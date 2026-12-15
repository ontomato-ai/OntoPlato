"""Isolated embedded-license deployment-log probe.

The embedded SDK runs through JPype and a native licensing library. Keeping a
periodic SDK call inside the API process means a native crash can terminate the
whole backend. The host scheduler invokes this module in a short-lived child
process instead; a failed probe is reported, but cannot take the API down.
"""

from __future__ import annotations

import asyncio
import sys


async def run() -> int:
    from app.services.license_client import license_client

    result = await license_client.deployment_log()
    if result.ok:
        print(f"license deployment log ok code={result.code}")
        return 0
    print(
        f"license deployment log failed code={result.code} message={result.message}",
        file=sys.stderr,
    )
    return 1


def main() -> int:
    return asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(main())
