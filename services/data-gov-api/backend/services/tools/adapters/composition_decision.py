"""Authenticated resume only: no flag in composition_plan is user authorization."""

from services.tools.adapters.modeling_decision_input import ask_bound_choice


def ask_composition_decision(project, ontology, payload, feedback):
    user = payload.get("current_user_id")
    thread = payload.get("conversation_id")
    if not user or not thread:
        raise ValueError("需从当前用户的建模对话确认本次合并操作。")
    collisions = feedback["overlapping_key_count"]
    replacing = (
        feedback["affected_mappings"]
        if payload.get("replace_existing_mappings")
        else []
    )
    detail = []
    if collisions:
        detail.append(
            f"发现 {collisions} 组相同的业务编号同时出现在不同来源表中（例如两张表都有同一个任务编号）。当前方案会按来源分别生成对象。请确认这些记录是不是同一条业务记录；如果是同一条，还要先确定合并后各字段以哪个来源为准。"
        )
    if replacing:
        detail.append(f"若继续生成，还会替换 {len(replacing)} 条现有字段对应关系：" + "、".join(replacing[:10]))
    options = [{"value": "later", "label": "先不生成，保留现有数据和字段对应关系"}]
    if collisions:
        options.append({"value": "same", "label": "是同一条记录，先不生成，等我设置合并规则"})
    apply_label = "是不同记录，按来源分别生成" if collisions else "生成合并结果"
    if replacing:
        apply_label = (
            "是不同记录，按来源分别生成并替换字段对应关系"
            if collisions
            else "生成合并结果并替换字段对应关系"
        )
    options.append({"value": "apply", "label": apply_label})
    return ask_bound_choice(
        project=project,
        actor=user,
        thread=thread,
        operation="union",
        effect=feedback["effect_hash"],
        header="合并数据",
        question="；".join(detail),
        options=options,
    )
