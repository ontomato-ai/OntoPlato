"""文本编码探测：中文企业现场文件大量是 GBK/GB18030，平台不能一律按 UTF-8 硬读。

2026-10-15 真机：一份 GBK 台账在整个链路上三次报
`'utf-8' codec can't decode byte 0xbf in position 0: invalid start byte` ——
`read_file` / `inspect_workbook` / `import_normalized_workbook` 全被拒，
最后是 AI 自己用 `execute` 跑 python 探测编码（事件原文 `== gbk OK ==`）转存 UTF-8 才导入成功。
"能不能读中文文件"不该靠模型临时写脚本兜底。

口径（确定性，不猜语义）：
- **先看 BOM**：UTF-8 BOM 开头 → `utf-8-sig`（否则 BOM 会变成首个单元格里的 `\\ufeff`）；
- 否则按 `utf-8` → `gb18030` → `gbk` 顺序试解码（gb18030 是 GBK 超集，放前面更稳）；
- 只对**文件头部样本**做试解码（默认 64KB），任一候选能解码即采用；
- 全部失败时抛 `UnicodeDecodeError` 并把试过的编码列清楚——**不要**静默 `errors="replace"` 把乱码写进库里。

注意（2026-10-15 自测踩坑）：`utf-8-sig` 解码**无 BOM 的 UTF-8 文件同样成功**，
所以不能把它放在候选链首位，否则普通 UTF-8 文件会被误报成 `utf-8-sig`；BOM 必须单独判。
"""
from __future__ import annotations

import codecs
from pathlib import Path
from typing import Union

#: 无 BOM 时的试解码顺序（gb18030 是 GBK 超集，放前面更稳）
ENCODING_CANDIDATES: tuple[str, ...] = ("utf-8", "gb18030", "gbk")

#: 默认编码（空文件 / 读不到时）
DEFAULT_ENCODING = "utf-8"

#: 带 BOM 时使用的编码
BOM_ENCODING = "utf-8-sig"

#: 试解码的样本字节数：足够覆盖表头与前若干行，又不必整文件读两遍
SAMPLE_BYTES = 64 * 1024


def detect_text_encoding(file_path: Union[str, Path]) -> str:
    """返回最适合该文件的编码名（默认 `utf-8`）。"""
    path = Path(str(file_path))
    try:
        with open(path, "rb") as handle:
            sample = handle.read(SAMPLE_BYTES)
    except OSError:
        return DEFAULT_ENCODING
    if not sample:
        return DEFAULT_ENCODING
    if sample.startswith(codecs.BOM_UTF8):
        return BOM_ENCODING
    for encoding in ENCODING_CANDIDATES:
        try:
            sample.decode(encoding)
            return encoding
        except (UnicodeDecodeError, LookupError):
            continue
    # 样本就解不开：交给调用方按默认编码打开并如实报错（错误信息里带候选清单）
    raise UnicodeDecodeError(
        DEFAULT_ENCODING,
        sample,
        0,
        1,
        f"无法识别文本编码（已试：{BOM_ENCODING}、{'、'.join(ENCODING_CANDIDATES)}）：{path.name}",
    )


def read_text_auto(file_path: Union[str, Path]) -> tuple[str, str]:
    """读取文本并返回 `(内容, 实际编码)`。"""
    encoding = detect_text_encoding(file_path)
    return Path(str(file_path)).read_text(encoding=encoding), encoding


def decode_bytes_auto(
    value: bytes | bytearray,
    *,
    encodings: tuple[str, ...] = ENCODING_CANDIDATES,
) -> tuple[str, str]:
    """把数据库驱动返回的字节按候选编码解码，返回 `(文本, 实际编码)`。

    与 `detect_text_encoding` 同一口径：先 UTF-8，再 GB18030（GBK 超集），最后
    GBK；**全部失败时抛 `UnicodeDecodeError`**，绝不静默 ``errors="replace"``
    把 ``U+FFFD`` 写进业务库（2026-10-19 内网达梦：二进制/非 UTF-8 文本被静默
    替换成 ``�``，AI 拿它当字段证据，反复生成都过不了门禁）。
    """

    raw = bytes(value)
    if not raw:
        return "", DEFAULT_ENCODING
    for encoding in encodings:
        try:
            return raw.decode(encoding), encoding
        except (UnicodeDecodeError, LookupError):
            continue
    raise UnicodeDecodeError(
        DEFAULT_ENCODING,
        raw,
        0,
        min(1, len(raw)),
        f"无法按文本解码数据库字节（已试：{'、'.join(encodings)}）",
    )


__all__ = [
    "BOM_ENCODING",
    "DEFAULT_ENCODING",
    "ENCODING_CANDIDATES",
    "SAMPLE_BYTES",
    "decode_bytes_auto",
    "detect_text_encoding",
    "read_text_auto",
]
