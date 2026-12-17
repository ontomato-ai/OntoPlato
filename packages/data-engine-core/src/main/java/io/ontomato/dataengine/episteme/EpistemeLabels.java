package io.ontomato.dataengine.episteme;

import java.util.Map;

/** Chinese presentation names keep physical identifiers stable for existing files and integrations. */
public final class EpistemeLabels {
    private EpistemeLabels() {}
    public static final Map<String, String> CLASSES = Map.ofEntries(
        Map.entry("episteme_source", "知识同步来源"), Map.entry("episteme_source_item", "来源同步条目"),
        Map.entry("episteme_subscription", "知识变化订阅"), Map.entry("episteme_change", "知识变化"), Map.entry("episteme_notice", "知识通知回执"),
        Map.entry("episteme_space", "知识空间"), Map.entry("episteme_document", "知识文档"), Map.entry("episteme_version", "文档版本"),
        Map.entry("episteme_passage", "知识段落"), Map.entry("episteme_mention", "对象提及"), Map.entry("episteme_assertion", "文档声称"),
        Map.entry("episteme_extraction", "知识抽取记录"), Map.entry("episteme_term", "业务术语"), Map.entry("episteme_feedback", "知识反馈"),
        Map.entry("episteme_qa", "知识问答记录"), Map.entry("episteme_article", "知识条目"),
        Map.entry("episteme_proposal", "知识提案"), Map.entry("episteme_evaluation", "知识评测题"), Map.entry("episteme_evaluation_run", "知识评测结果"));
    private static final Map<String, String> FIELDS = Map.ofEntries(
        Map.entry("scope_type", "知识范围类型"), Map.entry("organization_id", "所属部门"), Map.entry("include_descendants", "包含下级部门"),
        Map.entry("access_json", "共享权限"), Map.entry("document_ids", "场景文档"),
        Map.entry("connector_id", "连接器"), Map.entry("source_id", "同步来源"), Map.entry("external_id", "外部标识"),
        Map.entry("scope_json", "订阅范围"), Map.entry("object_refs_json", "变化关联对象"), Map.entry("synced_at", "同步时间"),
        Map.entry("subscription_id", "知识订阅"), Map.entry("change_id", "知识变化"), Map.entry("model_snapshot", "抽取模型快照"),
        Map.entry("image_ref", "原图引用"), Map.entry("image_mime", "图像格式"), Map.entry("description_state", "图像描述状态"),
        Map.entry("fact_sources_json", "业务事实引用"), Map.entry("qa_id", "关联问答"), Map.entry("details_json", "提案内容"), Map.entry("applied_ref", "应用执行引用"),
        Map.entry("kind", "种类"), Map.entry("structure_json", "结构化内容"), Map.entry("origin_assertion_id", "原始声称"), Map.entry("applied_action_ref", "采纳执行记录"), Map.entry("evidence_state", "证据状态"),
        Map.entry("question", "问题"), Map.entry("answer", "回答"), Map.entry("route", "问题路由"), Map.entry("context_json", "上下文装配"),
        Map.entry("sources_json", "证据引用"), Map.entry("reviewed_by", "审阅人"), Map.entry("human_edited", "经人工修订"),
        Map.entry("evaluation_id", "评测题"), Map.entry("result_json", "评测结果"), Map.entry("configuration_json", "执行配置"),
        Map.entry("payload", "操作参数"), Map.entry("idempotency_key", "幂等标识"), Map.entry("id", "标识"), Map.entry("title", "名称"), Map.entry("owner_id", "责任人标识"),
        Map.entry("deleted_at", "删除时间"), Map.entry("deleted_by", "删除人"),
        Map.entry("labels", "敏感标签"), Map.entry("state", "状态"), Map.entry("space_id", "所属知识空间"),
        Map.entry("document_id", "所属文档"), Map.entry("version_id", "所属版本"), Map.entry("passage_id", "证据段落"),
        Map.entry("document_type", "文档类型"), Map.entry("current_version_id", "当前生效版本"),
        Map.entry("current_parse_revision", "当前解析修订"), Map.entry("effective_from", "生效时间"),
        Map.entry("effective_to", "失效时间"), Map.entry("review_at", "复审日期"), Map.entry("revision", "修订号"), Map.entry("updated_at", "更新时间"),
        Map.entry("filename", "文件名称"), Map.entry("mime", "媒体类型"), Map.entry("file_hash", "文件摘要"),
        Map.entry("media_ref", "原文件引用"), Map.entry("version_no", "版本号"), Map.entry("parse_revision", "解析修订号"),
        Map.entry("parser_version", "解析器版本"), Map.entry("chunking_json", "切片设置"), Map.entry("target_document_id", "目标文档"), Map.entry("note", "关系说明"), Map.entry("processing_state", "处理状态"), Map.entry("processing_error_code", "处理失败码"), Map.entry("run_ref", "入库运行"),
        Map.entry("created_by", "创建人"), Map.entry("created_at", "创建时间"), Map.entry("ordinal", "段落顺序"),
        Map.entry("text", "正文"), Map.entry("content_hash", "内容摘要"), Map.entry("heading_path", "标题路径"),
        Map.entry("location", "原文位置"), Map.entry("lineage_id", "段落沿革标识"), Map.entry("target_domain", "关联业务域"),
        Map.entry("target_class", "关联对象类型"), Map.entry("target_id", "关联对象标识"), Map.entry("property_name", "挂载属性"),
        Map.entry("start_offset", "起始位置"), Map.entry("end_offset", "结束位置"), Map.entry("confidence", "置信度"),
        Map.entry("confirmed_by", "确认人"), Map.entry("subject_class", "主体对象类型"), Map.entry("subject_id", "主体对象标识"),
        Map.entry("predicate", "声称属性或关系"), Map.entry("value_json", "声称值"), Map.entry("object_class", "客体对象类型"),
        Map.entry("object_id", "客体对象标识"), Map.entry("input_json", "抽取输入"), Map.entry("output_json", "抽取输出"),
        Map.entry("language", "语言"), Map.entry("target_kind", "关联目标种类"), Map.entry("source", "来源"),
        Map.entry("query", "检索问题"), Map.entry("helpful", "是否有用"), Map.entry("comment", "反馈内容"));
    public static String field(String key) { return FIELDS.getOrDefault(key, key); }
    public static String operation(String key) { return switch (key) {
        case "save-source" -> "维护同步来源"; case "save-source-item" -> "登记来源同步";
        case "save-subscription" -> "维护知识订阅"; case "ack-change" -> "标记知识通知已读";
        case "save-document-relation" -> "维护文档关系";
        case "move-document" -> "移动知识文档";
        case "delete-document" -> "删除知识文档"; case "restore-document" -> "恢复知识文档";
        case "save-space" -> "维护知识空间"; case "delete-space" -> "删除知识空间"; case "register" -> "登记文档版本"; case "update-document" -> "更新文档信息";
        case "submit-parsed" -> "解析文档与切分段落"; case "submit-extracted" -> "抽取提及与文档声称";
        case "index" -> "构建检索索引"; case "review" -> "审阅知识关联"; case "publish" -> "发布文档版本";
        case "offline" -> "下线知识文档"; case "save-term" -> "维护业务术语"; case "feedback" -> "提交知识反馈";
        case "save-qa" -> "记录知识问答"; case "review-qa" -> "审阅知识问答"; case "save-article" -> "维护知识条目";
        case "save-evaluation" -> "维护评测题"; case "save-evaluation-run" -> "记录评测结果"; case "review-feedback" -> "处理知识反馈";
        case "save-proposal" -> "登记知识提案"; case "review-proposal" -> "审阅知识提案"; case "apply-schema-proposal" -> "发布本体模式提案";
        case "adopt-proposal" -> "采纳新实例提案"; case "adopt-claim" -> "采纳文档声称";
        default -> key;
    }; }
}
