"""共享执行器中的内置同步进程入口：python -m app.worker。"""
from __future__ import annotations

import asyncio
import os
import signal


async def serve() -> None:
    os.environ["DATA_SYNC_SERVICE_ROLE"] = "worker"
    from .main import app
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stopped.set)
        except NotImplementedError:  # Windows 开发环境没有 Unix 信号事件 API。
            pass
    async with app.router.lifespan_context(app):
        async def pulse():
            from pathlib import Path
            import time
            while True:
                marker = os.getenv('EXECUTOR_LOOP_HEARTBEAT')
                if marker: Path(marker).write_text(str(time.time()))
                await asyncio.sleep(5)
        heart = asyncio.create_task(pulse())
        waiting = asyncio.create_task(stopped.wait())
        try:
            done, _ = await asyncio.wait([waiting, heart, *app.state.execution_tasks], return_when=asyncio.FIRST_COMPLETED)
        finally:
            heart.cancel()
            await asyncio.gather(heart,return_exceptions=True)
        if waiting not in done:
            waiting.cancel()
            await asyncio.gather(waiting, return_exceptions=True)
            for task in done:
                task.result()
            raise RuntimeError("同步后台消费者提前退出")


if __name__ == "__main__":
    asyncio.run(serve())
