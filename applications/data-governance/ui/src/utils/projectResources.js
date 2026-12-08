import { t } from '@/i18n'
const GENERATED_RESOURCE_KINDS = new Set(['artifact', 'generated_artifact'])

export function projectResourceKey(resource = {}) {
  return resource.resource_key
    || `${resource.type || 'resource'}:${resource.id || resource.resource_id || ''}`
}

export function normalizeProjectResource(resource = {}) {
  const metadata = resource.metadata && typeof resource.metadata === 'object'
    ? resource.metadata
    : {}
  const resourceKind = String(metadata.resource_kind || '').toLowerCase()
  const category = resource.type === 'artifact' || GENERATED_RESOURCE_KINDS.has(resourceKind)
    ? 'artifact'
    : 'file'
  const fileName = String(metadata.file_name || resource.label || resource.title || resource.id || '未命名资源')
  const downloadUrl = String(metadata.download_url || resource.download_url || '').trim()
  const conversationId = String(metadata.conversation_id || '').trim()
  const conversationTitle = String(metadata.conversation_title || '').trim()
  return {
    ...resource,
    category,
    conversation_id: conversationId,
    // 会话归属标签（用户 2026-09-25：列表全展示，但必须能看出产物属于哪个会话）；
    // 拿不到标题时退回会话 id 的短尾，避免长 uuid 撑爆列表。
    conversation_label: conversationTitle || (conversationId ? conversationId.slice(-8) : ''),
    created_at: metadata.created_at || '',
    download_url: downloadUrl,
    file_name: fileName,
    file_size: Number(metadata.file_size || metadata.content_size || 0),
    file_type: metadata.file_type || metadata.mime_type || '',
    id: String(resource.id || resource.resource_id || ''),
    label: resource.label || resource.title || fileName,
    metadata,
    mime_type: metadata.mime_type || metadata.file_type || '',
    preview_url: metadata.preview_url || resource.preview_url || downloadUrl,
    subtitle: resource.subtitle || resource.description || '',
    title: resource.title || resource.label || fileName,
  }
}

export function projectResourceTypeLabel(resource = {}) {
  const metadata = resource.metadata || {}
  if (resource.category === 'artifact') {
    return metadata.artifact_type === 'quality_report_html' ? t('HTML 报告')
      : metadata.artifact_type === 'quality_report_xlsx' ? t('Excel 台账')
        : metadata.artifact_type === 'interview_note' ? t('访谈纪要')
          : metadata.artifact_type === 'requirement_doc' ? t('需求文档')
            : metadata.artifact_type === 'process_doc' ? t('流程文档')
              : t('项目产物')
  }
  const moduleLabels = {
    ai_runtime: t('AI 附件'),
    conversation_attachment: t('对话附件'),
    data_access: t('数据文件'),
    knowledge_extraction: t('知识资料'),
  }
  return moduleLabels[metadata.module] || t('项目文件')
}

export function formatProjectResourceSize(value, precision = 1) {
  const size = Number(value || 0)
  if (!Number.isFinite(size) || size <= 0) return ''
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(precision)} KB`
  if (size < 1024 * 1024 * 1024) return `${(size / (1024 * 1024)).toFixed(precision)} MB`
  return `${(size / (1024 * 1024 * 1024)).toFixed(precision)} GB`
}
