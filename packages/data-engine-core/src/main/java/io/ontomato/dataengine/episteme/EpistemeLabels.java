package io.ontomato.dataengine.episteme;

import java.util.Map;

/** Chinese presentation names keep physical identifiers stable for existing files and integrations. */
public final class EpistemeLabels {
    private EpistemeLabels() {}
    public static final Map<String, String> CLASSES = Map.of(
        "episteme_space", "知识空间", "episteme_document", "知识文档", "episteme_version", "文档版本",
        "episteme_passage", "知识段落", "episteme_mention", "对象提及", "episteme_assertion", "文档声称",
        "episteme_extraction", "知识抽取记录", "episteme_term", "业务术语", "episteme_feedback", "知识反馈");
    private static final Map<String, String> FIELDS = Map.ofEntries(
        Map.entry("payload", "操作参数"), Map.entry("idempotency_key", "幂等标识"), Map.entry("id", "标识"), Map.entry("title", "名称"), Map.entry("owner_id", "责任人标识"),
        Map.entry("labels", "敏感标签"), Map.entry("state", "状态"), Map.entry("space_id", "所属知识空间"),
        Map.entry("document_id", "所属文档"), Map.entry("version_id", "所属版本"), Map.entry("passage_id", "证据段落"),
        Map.entry("document_type", "文档类型"), Map.entry("current_version_id", "当前生效版本"),
        Map.entry("current_parse_revision", "当前解析修订"), Map.entry("effective_from", "生效时间"),
        Map.entry("effective_to", "失效时间"), Map.entry("review_at", "复审日期"), Map.entry("revision", "修订号"),
        Map.entry("filename", "文件名称"), Map.entry("mime", "媒体类型"), Map.entry("file_hash", "文件摘要"),
        Map.entry("media_ref", "原文件引用"), Map.entry("version_no", "版本号"), Map.entry("parse_revision", "解析修订号"),
        Map.entry("parser_version", "解析器版本"), Map.entry("processing_state", "处理状态"), Map.entry("run_ref", "入库运行"),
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
        case "save-space" -> "维护知识空间"; case "register" -> "登记文档版本"; case "update-document" -> "更新文档信息";
        case "submit-parsed" -> "解析文档与切分段落"; case "submit-extracted" -> "抽取提及与文档声称";
        case "index" -> "构建检索索引"; case "review" -> "审阅知识关联"; case "publish" -> "发布文档版本";
        case "offline" -> "下线知识文档"; case "save-term" -> "维护业务术语"; case "feedback" -> "提交知识反馈";
        default -> key;
    }; }
}
