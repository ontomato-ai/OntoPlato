"""API 时间字段类型。

数据库中的 naive datetime 仍有两种既有语义。响应 Schema 必须按字段选择类型，
不能通过全局 datetime encoder 猜测语义。
"""

from datetime import datetime
from typing import Annotated

from pydantic import PlainSerializer

from app.time_utils import legacy_local_datetime_iso, utc_datetime_iso


UtcApiDatetime = Annotated[
    datetime,
    PlainSerializer(utc_datetime_iso, return_type=str, when_used="json"),
]

LegacyLocalApiDatetime = Annotated[
    datetime,
    PlainSerializer(legacy_local_datetime_iso, return_type=str, when_used="json"),
]
