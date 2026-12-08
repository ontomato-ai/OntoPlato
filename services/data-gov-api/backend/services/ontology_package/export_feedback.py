"""面向用户的打包任务反馈。原始异常由执行日志记录。"""

import re

LEGACY_COMPOSITION_FAILURE = "检测到旧版持久化合并中间表，但迁移包缺少可恢复的画布计划"


def export_failure_message(project_name, error):
    project = f"项目「{project_name}」" if project_name else "当前项目"
    if LEGACY_COMPOSITION_FAILURE in str(error or ""):
        return f"{project}的迁移包未生成。请重新发起导出。"
    return f"{project}的迁移包未生成。请重试，若仍失败，请联系管理员查看任务记录。"


def export_failure_reason(error):
    """仅从已知异常提取可公开的诊断，避免返回路径、SQL 或凭据。"""
    text = str(error or "").strip()
    if text.startswith(LEGACY_COMPOSITION_FAILURE):
        return "该次导出把 SQL 数据集识别为合并中间表，因缺少对应的合并配置而中止。请重新发起导出。"
    for prefix, label in (
        ("字段映射仍引用已不存在的数据源，无法安全导出：", "字段映射"),
        ("本体快照仍引用已不存在的数据源，无法安全导出：", "本体模型"),
    ):
        if text.startswith(prefix):
            ids = text.removeprefix(prefix)
            if re.fullmatch(r"[0-9]+(?:、[0-9]+)*", ids):
                return f"{label}引用了已不存在的数据源，数据源编号为 {ids}。"
    if text in {
        "部分合并规则引用了已不存在的数据源。请核对对应对象的来源后重试。",
        "凭据无法安全读取，已中止导出",
        "凭据脱敏校验失败，已中止导出",
        "明文包含凭据时必须设置迁移包口令（用于加密包文件）",
    }:
        return text
    if text.startswith("[Errno 28] "):
        return "打包所在的存储空间不足。请联系管理员清理空间后重试。"
    return "请将任务编号和通知编号提供给管理员，以便在后台日志中核对具体异常。"
