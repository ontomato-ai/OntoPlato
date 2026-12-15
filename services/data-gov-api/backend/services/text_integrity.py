"""业务文本完整性：识别"已经坏掉"的文本，避免把它当成业务语义继续使用。

背景（2026-10-19 内网达梦现场）：单个字段的字段名/注释/样本值在某个转码边界
被解成 ``U+FFFD``（``�``）后，平台仍把它当正常文本喂给 AI；AI 要么照抄乱码，
要么按字面"修复"成另一个字符，随后被确定性门禁拒掉，形成"改一版 → 被拒 →
再改一版"的长循环。

这里的判据只认**确定是坏的**字符，不做"像不像乱码"的模糊猜测（避免把正常
中文/拉丁文本误判）：

- ``U+FFFD`` REPLACEMENT CHARACTER：解码失败时标准库/驱动的明确产物；
- C0/C1 控制字符（保留制表、换行、回车）：标识符/说明里出现即不可能是正常业务文本；
- 孤立代理项（U+D800..U+DFFF）：JSON/数据库编码里都会出问题的非法 Unicode。

本模块只回答"坏没坏、坏在哪"，不负责修复或猜测原文。
"""

from __future__ import annotations

from typing import Any

#: Unicode 替换字符：`errors="replace"` 或驱动解码失败时的产物。
REPLACEMENT_CHARACTER = "\ufffd"

#: `text_integrity_issues` 的稳定问题码（供审计/测试使用）。
REPLACEMENT_CHARACTER_CODE = "replacement_character"
CONTROL_CHARACTER_CODE = "control_character"
SURROGATE_CHARACTER_CODE = "surrogate_character"

#: 允许出现在业务说明里的空白控制字符（制表/换行/回车）。
_ALLOWED_WHITESPACE_CONTROLS = frozenset({"\t", "\n", "\r"})


def text_integrity_issues(value: Any) -> list[str]:
    """返回文本的确定性编码问题码；空串/非字符串视为无问题。"""

    if not isinstance(value, str) or not value:
        return []
    issues: list[str] = []
    if REPLACEMENT_CHARACTER in value:
        issues.append(REPLACEMENT_CHARACTER_CODE)
    if any(
        (ord(char) < 32 and char not in _ALLOWED_WHITESPACE_CONTROLS)
        or 0x7F <= ord(char) <= 0x9F
        for char in value
    ):
        issues.append(CONTROL_CHARACTER_CODE)
    if any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        issues.append(SURROGATE_CHARACTER_CODE)
    return issues


def is_text_corrupted(value: Any) -> bool:
    """文本是否含确定性编码问题（U+FFFD / 控制字符 / 孤立代理项）。"""

    return bool(text_integrity_issues(value))


def contains_replacement_character(value: Any) -> bool:
    """是否含 U+FFFD（调用方需要区分"乱码替换"与其它控制字符时使用）。"""

    return isinstance(value, str) and REPLACEMENT_CHARACTER in value


__all__ = [
    "CONTROL_CHARACTER_CODE",
    "REPLACEMENT_CHARACTER",
    "REPLACEMENT_CHARACTER_CODE",
    "SURROGATE_CHARACTER_CODE",
    "contains_replacement_character",
    "is_text_corrupted",
    "text_integrity_issues",
]
