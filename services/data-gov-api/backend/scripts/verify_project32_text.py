"""一次性验证脚本：用项目 32 真实数据验证类型推断修复。

只读脚本，不改动数据库。从预先导出的 CSV 读取 session.Dialogue 的真实值，
用修复后的 analyze_field_type 验证长文本被识别为 text 而非 varchar。
"""

import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.field_type_contract import analyze_field_type


CSV_PATH = os.environ.get("DIALOGUE_CSV") or os.path.join(
    os.environ.get("TEMP", "/tmp"), "dialogue_samples.csv"
)


def main() -> None:
    with open(CSV_PATH, newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        values = [row[0] for row in reader if row and row[0].strip()]

    print(f"解析到 {len(values)} 个非空对话原文值")
    if not values:
        print("[结论] 未读取到值")
        return

    lengths = [len(v) for v in values]
    print(f"最短: {min(lengths)}, 最长: {max(lengths)}, 平均: {sum(lengths) / len(lengths):.0f}")
    over_255 = sum(1 for length in lengths if length > 255)
    print(f"超过255: {over_255}/{len(values)}")

    evidence = analyze_field_type(values, source_kind="excel")
    rec = evidence["recommended_type"]
    val = evidence["value_type"]
    status = evidence["status"]
    max_len = evidence["max_length"]
    over_count = evidence["over_255_count"]
    over_ratio = evidence["over_255_ratio"]
    samples = evidence["sample_values"]
    has_long = any(len(str(s)) > 255 for s in samples)
    print(f"推荐类型: {rec}")
    print(f"值域类型: {val}")
    print(f"状态: {status}")
    print(f"max_length: {max_len}")
    print(f"over_255_count: {over_count}")
    print(f"over_255_ratio: {over_ratio}")
    print(f"样本数: {len(samples)}")
    print(f"含长文本样本: {has_long}")

    if rec == "text":
        print("\n[结论] 修复生效：对话原文被正确识别为 text ✓")
    else:
        print(f"\n[结论] 未生效：对话原文仍为 {rec} ✗")


if __name__ == "__main__":
    main()
