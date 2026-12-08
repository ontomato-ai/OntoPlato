import { t } from '@/i18n'
export const DOCUMENT_SOURCE_TYPE = 'document_source'

export const DOCUMENT_FILE_EXTENSIONS = ['txt', 'md', 'pdf', 'docx']

export function isDocumentSource(sourceOrType) {
  const type = typeof sourceOrType === 'string'
    ? sourceOrType
    : sourceOrType?.type || sourceOrType?.source_type
  return type === DOCUMENT_SOURCE_TYPE
}

export function getDocumentSourceTypeLabel(type) {
  return type === DOCUMENT_SOURCE_TYPE ? t('文档型建模源') : ''
}

export function getDocumentSourceStatusText(source = {}) {
  const status = source.parse_status
    || source.document_parse_status
    || source.modeling_status
    || source.knowledge_status
    || source.status
  const map = {
    connected: t('可解析'),
    pending: t('待解析'),
    parsing: t('解析中'),
    parsed: t('已解析'),
    completed: t('已解析'),
    failed: t('解析失败'),
    modeling_ready: t('可建模'),
    extracting_knowledge: t('知识提取中'),
    indexed: t('已索引'),
    extracted: t('已提取'),
  }
  return map[status] || status || t('待解析')
}

export function getDocumentInventory(source = {}) {
  const sectionCount = Number(source.section_count ?? source.sections_count ?? source.document_sections ?? 0)
  const chunkCount = Number(source.chunk_count ?? source.chunks_count ?? source.document_chunks ?? 0)
  if (chunkCount > 0 || sectionCount > 0) {
    return {
      value: chunkCount || sectionCount,
      label: chunkCount > 0 ? t('{0} 分块', [chunkCount]) : t('{0} 章节', [sectionCount]),
      summary: [
        sectionCount > 0 ? t('{0} 章节', [sectionCount]) : '',
        chunkCount > 0 ? t('{0} 分块', [chunkCount]) : '',
      ].filter(Boolean).join(' / '),
    }
  }
  return {
    value: t('不适用'),
    label: t('表数量'),
    summary: t('不适用'),
  }
}

export function canUseStructuredDataActions(sourceOrType) {
  return !isDocumentSource(sourceOrType)
}

export function buildDocumentPreviewModel(summary = {}) {
  const metadata = summary.document_metadata || summary.metadata || {}
  const chunks = Array.isArray(summary.chunks) ? summary.chunks : []
  const chapters = Array.isArray(summary.chapters) ? summary.chapters : []
  const sections = Array.isArray(summary.sections) ? summary.sections : []
  const parserType = metadata.parser_type || summary.parser_type || 'rule_based'
  const parserTypeTextMap = {
    rule_based: t('规则解析'),
    ai_assisted: t('AI 辅助解析'),
    ai: t('AI 解析'),
  }
  return {
    fileName: metadata.file_name || summary.file_name || '',
    mimeType: metadata.mime_type || summary.mime_type || '',
    encoding: metadata.encoding || summary.encoding || '',
    parserType,
    parserTypeText: parserTypeTextMap[parserType] || parserType,
    parseStatus: metadata.parse_status || summary.parse_status || summary.status || '',
    knowledgeStatus: metadata.knowledge_status || summary.knowledge_status || '',
    stats: {
      charCount: Number(metadata.char_count ?? summary.char_count ?? 0),
      chapterCount: Number(metadata.chapter_count ?? summary.chapter_count ?? chapters.length ?? 0),
      sectionCount: Number(metadata.section_count ?? summary.section_count ?? sections.length ?? 0),
      chunkCount: Number(metadata.chunk_count ?? summary.chunk_count ?? chunks.length ?? 0),
    },
    sections: sections.map((item, index) => ({
      title: item.title || t('章节 {0}', [index + 1]),
      level: item.level || 1,
    })),
    chapters: chapters.map((item, index) => ({
      chapterNo: item.chapter_no || item.chapterNo || index + 1,
      title: item.title || t('第 {0} 章', [index + 1]),
      lineNo: item.line_no || item.lineNo || '',
    })),
    chunks: chunks.map((item, index) => ({
      chunkIndex: item.chunk_index ?? item.chunkIndex ?? index,
      chapterTitle: item.chapter_title || item.chapterTitle || '',
      preview: item.summary || item.content || item.text || '',
      charCount: Number(item.char_count ?? item.charCount ?? 0),
      tokenCount: Number(item.token_count ?? item.tokenCount ?? 0),
    })),
    textPreview: summary.text_preview || summary.textPreview || '',
  }
}
