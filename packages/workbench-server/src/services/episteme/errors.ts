import { HttpError } from "../../utils/errors";

const MESSAGES = {
  KNOWLEDGE_UPLOAD_LIMIT: [
    "知识服务拒绝了文件大小，请检查服务上传限制",
    "The knowledge service rejected the upload size. Check its configured request limit.",
  ],
  KNOWLEDGE_INVALID_RESPONSE: [
    "知识服务响应异常，请稍后重试",
    "Knowledge service returned an invalid response.",
  ],
  KNOWLEDGE_REQUEST_FAILED: [
    "知识服务请求失败，请稍后重试",
    "Knowledge service request failed.",
  ],
  KNOWLEDGE_CONFIG_UNAVAILABLE: [
    "当前域的知识库配置不可用",
    "Knowledge base configuration is unavailable.",
  ],
  KNOWLEDGE_PREVIEW_READONLY: [
    "预览环境下不能修改知识库数据",
    "Preview cannot write knowledge.",
  ],
  KNOWLEDGE_ACTION_FORBIDDEN: [
    "当前无权执行该知识库操作",
    "Knowledge action is unavailable.",
  ],
  KNOWLEDGE_ACTION_FAILED: [
    "知识库操作执行失败",
    "Knowledge action failed.",
  ],
  KNOWLEDGE_SOURCE_UNAVAILABLE: [
    "找不到对应的文档原文或当前无权访问",
    "Knowledge source is unavailable.",
  ],
  KNOWLEDGE_DOCUMENT_UNAVAILABLE: [
    "找不到该文档或当前无权访问",
    "Document is unavailable.",
  ],
  KNOWLEDGE_VERSION_UNAVAILABLE: [
    "找不到该文档版本或当前无权访问",
    "Document version is unavailable.",
  ],
  KNOWLEDGE_IMAGE_UNAVAILABLE: [
    "找不到该图像或当前无权访问",
    "Image is unavailable.",
  ],
  KNOWLEDGE_UPLOAD_INVALID: [
    "请上传 1 至 10 个文件，总大小不超过 64 MB",
    "Upload 1 to 10 files totaling at most 64 MiB.",
  ],
  KNOWLEDGE_NEW_VERSION_SINGLE_FILE: [
    "上传新版本一次只能选择一个文件",
    "Upload one file when creating a new version.",
  ],
  INGESTION_INCOMPLETE: [
    "文档入库尚未完成",
    "Knowledge ingestion has not completed.",
  ],
  KNOWLEDGE_RUN_FORBIDDEN: [
    "该处理任务不属于当前文档",
    "Ingestion run does not belong to this document.",
  ],
  KNOWLEDGE_PROCESSING_FAILED: [
    "文档处理失败，请检查文档内容后重试",
    "Document processing failed.",
  ],
  RERANK_INVALID: [
    "检索重排结果格式无效，请稍后重试",
    "Invalid reranker output.",
  ],
  KNOWLEDGE_EXTENSION_UNAVAILABLE: [
    "当前域未启用该知识库扩展功能",
    "Knowledge extension is unavailable.",
  ],
  KNOWLEDGE_CAPABILITY_UNAVAILABLE: [
    "当前知识库能力不可用",
    "Knowledge capability is unavailable.",
  ],
  KNOWLEDGE_EVALUATION_UNAVAILABLE: [
    "找不到该评测题或当前无权访问",
    "Evaluation is unavailable.",
  ],
  KNOWLEDGE_NO_EVIDENCE: [
    "当前证据不足，无法生成知识条目",
    "There is insufficient evidence to generate an article.",
  ],
  KNOWLEDGE_ARTICLE_UNAVAILABLE: [
    "找不到该知识条目或当前无权访问",
    "Article is unavailable.",
  ],
  KNOWLEDGE_ARTICLE_STALE: [
    "来源文档已变更，请先重新生成知识条目再编辑",
    "The article sources changed. Regenerate the article before editing.",
  ],
  KNOWLEDGE_PROPOSAL_UNAVAILABLE: [
    "找不到已应用的本体模式提案",
    "Approved schema proposal is unavailable.",
  ],
  KNOWLEDGE_MODEL_INVALID: [
    "模型返回的提案格式无效，请重试",
    "The knowledge model returned an invalid proposal structure.",
  ],
  PARSER_AUTH_REQUIRED: [
    "解析服务认证失败",
    "Parser service authentication required.",
  ],
  PARSER_FILE_LIMIT: [
    "文件大小超过解析服务限制",
    "Document exceeds the parser size limit.",
  ],
  PARSER_FORMAT_UNSUPPORTED: [
    "暂不支持解析该文件格式",
    "Unsupported document format.",
  ],
  PARSER_EMPTY_DOCUMENT: [
    "未在文档中提取到可读文本内容",
    "No readable text was found in the document.",
  ],
  PARSER_DEPENDENCY_MISSING: [
    "文档解析依赖未就绪，请联系管理员检查运行环境",
    "Document parser dependency is missing.",
  ],
  PARSER_FAILED: [
    "文档解析失败，请检查文件内容或格式后重试",
    "Document parsing failed.",
  ],
  PARSER_PREVIEW_UNSUPPORTED: [
    "该文件按文本段落展示，不支持按页图片预览",
    "This source uses structured text locations.",
  ],
} as const;

export type EpistemeErrorCode = keyof typeof MESSAGES;

export function isChineseLocale(locale?: string | null): boolean {
  return typeof locale === "string" && locale.trim().toLowerCase().startsWith("zh");
}

export function epistemeMessage(code: EpistemeErrorCode, locale?: string | null): string {
  const [zh, en] = MESSAGES[code];
  return isChineseLocale(locale) ? zh : en;
}

export function epistemeError(
  status: number,
  code: EpistemeErrorCode,
  locale?: string | null,
  details?: unknown,
): HttpError {
  return new HttpError(status, epistemeMessage(code, locale), code, details);
}

/** Localizes known legacy or upstream English failure strings returned from background runs. */
export function localizeRunError(raw: unknown, locale?: string | null): string | null {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  if (trimmed in MESSAGES) return epistemeMessage(trimmed as EpistemeErrorCode, locale);
  if (/^Document parsing failed\b/i.test(trimmed)) return epistemeMessage("PARSER_FAILED", locale);
  if (/^No readable text was found/i.test(trimmed)) return epistemeMessage("PARSER_EMPTY_DOCUMENT", locale);
  if (/^Unsupported document format/i.test(trimmed)) return epistemeMessage("PARSER_FORMAT_UNSUPPORTED", locale);
  if (/^Document exceeds|^File exceeds/i.test(trimmed)) return epistemeMessage("PARSER_FILE_LIMIT", locale);
  if (/^PARSER_DEPENDENCY_MISSING/.test(trimmed)) return epistemeMessage("PARSER_DEPENDENCY_MISSING", locale);
  if (/^Version is not ready to publish/i.test(trimmed)) {
    return isChineseLocale(locale)
      ? "该版本尚未处理完成，暂不能发布"
      : "This version has not finished processing and cannot be published yet.";
  }
  return trimmed;
}
