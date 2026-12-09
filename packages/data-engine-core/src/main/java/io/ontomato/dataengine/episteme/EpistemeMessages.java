package io.ontomato.dataengine.episteme;

import io.ontomato.dataengine.service.OwnerRefusal;
import java.util.Locale;
import java.util.Map;
import org.springframework.context.i18n.LocaleContextHolder;

/** Localized refusal codes and messages owned by the Episteme knowledge service. */
public final class EpistemeMessages {
    private record Text(String zh, String en) {}

    private static final Map<String, Text> MESSAGES = Map.ofEntries(
        Map.entry("EPISTEME_VERSION_NOT_READY", new Text(
            "该版本尚未处理完成，暂不能发布",
            "This version has not finished processing and cannot be published yet")),
        Map.entry("EPISTEME_DOCUMENT_REVISION_CHANGED", new Text(
            "文档已被更新，请刷新后重试",
            "Document was updated by another change; reload and try again")),
        Map.entry("EPISTEME_FILE_TOO_LARGE", new Text(
            "文件大小超过 48 MB 限制",
            "File exceeds the 48 MiB limit")),
        Map.entry("EPISTEME_INVALID_DATE_RANGE", new Text(
            "失效时间必须晚于生效时间",
            "Effective end time must be after the start time")),
        Map.entry("EPISTEME_SPACE_OWNER_REQUIRED", new Text(
            "只有知识空间责任人可以修改空间信息",
            "Only the space owner can update space metadata")),
        Map.entry("EPISTEME_DOCUMENT_SPACE_MISMATCH", new Text(
            "文档不属于当前知识空间",
            "Document belongs to a different space")),
        Map.entry("EPISTEME_VERSION_DOCUMENT_MISMATCH", new Text(
            "该版本不属于当前文档",
            "Version belongs to another document")),
        Map.entry("EPISTEME_VERSION_NOT_READY_TO_EXTRACT", new Text(
            "该版本尚未完成解析，暂不能抽取",
            "Version is not ready to extract")),
        Map.entry("EPISTEME_OBJECT_UNAVAILABLE", new Text(
            "知识对象不存在或当前无权访问",
            "Knowledge object is unavailable")),
        Map.entry("EPISTEME_IDEMPOTENCY_CONFLICT", new Text(
            "同一请求标识不能用于不同的操作内容",
            "Idempotency key was reused for different input")),
        Map.entry("EPISTEME_ACTION_TARGET_MISMATCH", new Text(
            "操作目标与请求参数不一致",
            "Action target does not match payload")),
        Map.entry("EPISTEME_APPROVAL_REQUIRED", new Text(
            "该操作需要通过独立审批流程执行",
            "This operation requires its independent approval workflow")),
        Map.entry("EPISTEME_APPROVAL_DECISION_REQUIRED", new Text(
            "该操作需要人工审批通过后才能执行",
            "An approved human decision is required")),
        Map.entry("EPISTEME_LIVE_SOURCE_REQUIRED", new Text(
            "知识库操作必须在正式数据源上执行",
            "Episteme native Actions require the live knowledge data source")),
        Map.entry("EPISTEME_INVALID_PAYLOAD", new Text(
            "操作参数格式无效",
            "Invalid operation payload")),
        Map.entry("EPISTEME_PARSE_REVISION_STALE", new Text(
            "解析修订号已过期，请刷新后重试",
            "Parse revision must advance")),
        Map.entry("EPISTEME_PASSAGES_INVALID", new Text(
            "文档解析段落为空或数量超出限制",
            "Document has no readable passages or exceeds the allowed count")),
        Map.entry("EPISTEME_REVIEW_INVALID", new Text(
            "审阅类型或状态无效",
            "Invalid review kind or state")),
        Map.entry("EPISTEME_REVIEW_DOCUMENT_MISMATCH", new Text(
            "审阅记录不属于当前文档",
            "Review belongs to another document")),
        Map.entry("EPISTEME_ADOPTED_FACT_IMMUTABLE", new Text(
            "已采纳的事实需通过业务动作修改",
            "Adopted facts require their business Action for changes")),
        Map.entry("EPISTEME_TERM_SPACE_MISMATCH", new Text(
            "术语不属于当前知识空间",
            "Term belongs to another space")),
        Map.entry("EPISTEME_FEEDBACK_SPACE_MISMATCH", new Text(
            "反馈来源不属于当前知识空间",
            "Feedback source belongs to another space")),
        Map.entry("EPISTEME_EXTRACTION_INVALID", new Text(
            "知识抽取结果无效",
            "Invalid extraction data")),
        Map.entry("EPISTEME_EXTRACTION_MODEL_UNAVAILABLE", new Text(
            "知识抽取模型服务暂不可用，请检查模型配置",
            "Knowledge extraction model service is unavailable; check model configuration")),
        Map.entry("EPISTEME_ACTION_ID_IN_USE", new Text(
            "知识库动作标识已被占用",
            "Episteme Action ID is already in use")),
        Map.entry("EPISTEME_INVALID_FIELD", new Text(
            "知识库字段无效",
            "Unknown or invalid knowledge field")),
        Map.entry("EPISTEME_REQUIRED_PARAMETER", new Text(
            "缺少必填参数",
            "Missing required parameter")),
        Map.entry("EPISTEME_EXTENSION_DISABLED", new Text(
            "当前域未启用该知识库扩展功能",
            "The Episteme extension is disabled")),
        Map.entry("EPISTEME_EVIDENCE_REQUIRED", new Text(
            "确认操作需要至少一条来源依据",
            "Confirmation requires at least one evidence source")),
        Map.entry("EPISTEME_RECORD_NOT_PENDING", new Text(
            "只有待处理状态的记录可以执行审阅",
            "Only pending records can be reviewed")),
        Map.entry("EPISTEME_QUERY_INVALID", new Text(
            "知识库查询参数无效",
            "Invalid knowledge query")),
        Map.entry("EPISTEME_SEARCH_INVALID", new Text(
            "知识库检索参数无效",
            "Invalid knowledge search request")),
        Map.entry("EPISTEME_PACKAGE_UNAVAILABLE", new Text(
            "当前域尚未安装本体增强知识库",
            "Knowledge package is unavailable in this domain")),
        Map.entry("EPISTEME_SOURCE_FORBIDDEN", new Text(
            "原文包含超出当前权限范围的段落，无法下载完整原文件",
            "The source contains passages outside your permissions")),
        Map.entry("PARSER_FILE_LIMIT", new Text(
            "文件大小超过解析服务限制",
            "Document exceeds the parser size limit")),
        Map.entry("PARSER_FORMAT_UNSUPPORTED", new Text(
            "暂不支持解析该文件格式",
            "Unsupported document format")),
        Map.entry("PARSER_EMPTY_DOCUMENT", new Text(
            "未在文档中提取到可读文本内容",
            "No readable text was found in the document")),
        Map.entry("PARSER_DEPENDENCY_MISSING", new Text(
            "文档解析依赖未就绪，请联系管理员检查运行环境",
            "Document parser dependency is missing")),
        Map.entry("PARSER_FAILED", new Text(
            "文档解析失败，请检查文件内容或格式后重试",
            "Document parsing failed")),
        Map.entry("PARSER_UNAVAILABLE", new Text(
            "文档解析服务暂不可用，请稍后重试",
            "Document parser service is unavailable")),
        Map.entry("PARSER_INTERRUPTED", new Text(
            "文档解析被中断，请重试",
            "Document parsing was interrupted")),
        Map.entry("PARSER_NOT_CONFIGURED", new Text(
            "文档解析服务凭据未配置",
            "Parser service credential is not configured"))
    );

    private EpistemeMessages() {}

    public static String currentLanguage() {
        return LocaleContextHolder.getLocale().toLanguageTag();
    }

    public static boolean isChinese(String lang) {
        return lang != null && lang.trim().toLowerCase(Locale.ROOT).startsWith("zh");
    }

    public static String message(String lang, String code) {
        Text text = MESSAGES.get(code);
        if (text == null) {
            return isChinese(lang) ? "知识库请求被拒绝" : "Knowledge request refused";
        }
        return isChinese(lang) ? text.zh() : text.en();
    }

    public static String message(String lang, String code, String fallbackMessage) {
        Text text = MESSAGES.get(code);
        if (text != null) {
            return isChinese(lang) ? text.zh() : text.en();
        }
        if (fallbackMessage != null && !fallbackMessage.isBlank()) {
            return fallbackMessage;
        }
        return isChinese(lang) ? "知识库请求被拒绝" : "Knowledge request refused";
    }

    public static OwnerRefusal refusal(String lang, String code) {
        return new OwnerRefusal(code, message(lang, code));
    }

    public static OwnerRefusal refusal(String lang, String code, String fallbackMessage) {
        return new OwnerRefusal(code, message(lang, code, fallbackMessage));
    }
}
