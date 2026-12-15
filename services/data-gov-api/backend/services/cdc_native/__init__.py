"""原生 CDC 能力探测与事件读取器。

本包实现两类职责：
- ``probe``：对在线关系型数据源做原生 CDC 能力探测（MySQL binlog / PostgreSQL
  逻辑复制），产出 ``certify_native_cdc`` 所需的 probe 事实字典。
- ``base`` / ``mysql_binlog`` / ``postgres_logical``：阻塞式原生事件读取器，
  把 binlog / 逻辑复制的行级事件统一为 ``NativeCdcEvent``，供 ``CDCService``
  的流式循环消费。

原生读取器是阻塞 I/O，必须在独立线程运行并通过队列桥接到 asyncio，见
``base.NativeCdcStreamBridge``。
"""
from .base import NativeCdcEvent, NativeCdcReader, NativeCdcStreamBridge
from .probe import probe_native_cdc

__all__ = [
    "NativeCdcEvent",
    "NativeCdcReader",
    "NativeCdcStreamBridge",
    "probe_native_cdc",
]
