"""原生 CDC 事件与阻塞读取器桥接层。

原生 CDC（binlog / 逻辑复制）都是**阻塞式**数据源：MySQL binlog 流、PostgreSQL
逻辑复制都是同步 socket 读取，无法直接在 asyncio 事件循环里 await。本模块提供：

- ``NativeCdcEvent``：统一的行级变更事件（insert/update/delete/ddl + before/after）。
- ``NativeCdcReader``：阻塞式读取器抽象，子类在独立线程里拉取事件。
- ``NativeCdcStreamBridge``：把阻塞读取器桥接到 asyncio，供 CDC 主循环 ``await``
  消费，天然带背压（有界队列）与优雅停止。

并发设计（关键）：读取线程与事件循环之间用**标准库 ``queue.Queue``** 通信，
两侧各自在自己的线程里做阻塞 put/get，不跨线程依赖 asyncio future——否则 stop 时
读取线程卡在 ``run_coroutine_threadsafe(...).result()`` 而事件循环卡在
``thread.join()`` 会互相等待形成死锁。
"""
from __future__ import annotations

import asyncio
import queue as _queue
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, Iterator, Optional

_SENTINEL = object()


@dataclass
class NativeCdcEvent:
    """一条原生 CDC 变更事件。

    ``event_type`` 取值：insert / update / delete（行级 DML）、ddl（结构变更信号，
    触发上层重拉 schema）。``before``/``after`` 为行镜像字典；delete 只有 before，
    insert 只有 after，update 两者都有（取决于 binlog_row_image 是否 FULL）。
    """
    table_name: str
    event_type: str  # insert | update | delete | ddl
    before: Optional[Dict[str, Any]] = None
    after: Optional[Dict[str, Any]] = None
    timestamp: Optional[datetime] = None
    source_position: Dict[str, Any] = field(default_factory=dict)
    transaction_id: Optional[str] = None
    schema_name: str = ""


class NativeCdcReader(ABC):
    """阻塞式原生 CDC 读取器。

    子类实现 ``stream_events``：从给定位置开始持续产出事件，直到 ``stop`` 被调用
    或连接断开。实现必须是**同步/阻塞**的，由 ``NativeCdcStreamBridge`` 放到线程里
    执行。
    """

    def __init__(self, *, tables: list[str], position: Optional[Dict[str, Any]] = None):
        self.tables = [str(t).strip() for t in (tables or []) if str(t).strip()]
        self.position = dict(position or {})
        self._stop = threading.Event()

    @abstractmethod
    def stream_events(self) -> Iterator[NativeCdcEvent]:
        """持续产出事件；线程里运行。"""

    def stop(self) -> None:
        """请求停止读取（线程安全，跨线程调用）。"""
        self._stop.set()

    def snapshot_position(self) -> Dict[str, Any]:
        """返回当前已读取到的安全位置，用于持久化检查点。

        子类应返回「已处理完的最后一条事件的位置」，而不是读取缓冲区里的下一位置。
        """
        return dict(self.position)


class NativeCdcStreamBridge:
    """把阻塞式读取器桥接到 asyncio，供 CDC 主循环消费。

    读取线程阻塞 put 到标准库队列（带超时，满则背压、被 stop 则退出）；事件循环
    用 ``asyncio.to_thread`` 阻塞 get。两者无跨线程 asyncio future 依赖，杜绝死锁。
    """

    def __init__(self, reader: NativeCdcReader, *, maxsize: int = 8192):
        self.reader = reader
        self._queue: "_queue.Queue[NativeCdcEvent]" = _queue.Queue(maxsize=maxsize)
        self._thread: Optional[threading.Thread] = None
        self._done = threading.Event()
        self._error: Optional[BaseException] = None

    def start(self) -> None:
        """在独立线程里启动读取，并把事件投递到线程安全队列。"""
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(
            target=self._run,
            name=f"native-cdc-{type(self.reader).__name__}",
            daemon=True,
        )
        self._thread.start()

    def _run(self) -> None:
        try:
            for event in self.reader.stream_events():
                if self.reader._stop.is_set():
                    break
                # 有界队列满时阻塞（背压）；用超时轮询以便响应 stop。
                while not self.reader._stop.is_set():
                    try:
                        self._queue.put(event, timeout=1.0)
                        break
                    except _queue.Full:
                        continue
        except BaseException as exc:  # noqa: BLE001 - 线程边界必须吞下所有异常并暴露
            self._error = exc
        finally:
            self._done.set()

    async def get(self) -> Optional[NativeCdcEvent]:
        """阻塞等待下一条事件；读取器结束且队列空时返回 None。"""
        while True:
            if self._error is not None:
                raise self._error
            if self._done.is_set() and self._queue.empty():
                return None
            try:
                return await asyncio.to_thread(self._queue.get, timeout=0.5)
            except _queue.Empty:
                continue

    def stop(self) -> None:
        """请求停止读取。

        只设置停止标志并让 reader 自行中断阻塞读（MySQL shutdown socket / PG
        select 轮询退出）。不做同步 join：join 会阻塞事件循环；reader 是 daemon
        线程，会在中断后自行退出并清理连接。
        """
        self.reader.stop()

    @property
    def finished(self) -> bool:
        return self._done.is_set()
