import { createUuid } from '../../utils/uuid.js'

// 导入请求一经提交即冻结；恢复仅查询原作业或重发原 key，避免重复创建项目。
export function createImportAttempt(file, options, randomUUID = createUuid) {
  return Object.freeze({ file, options: Object.freeze({ ...options }), key: randomUUID() })
}

const SOURCE_DEPENDENTS = ['datasources.schemas', 'datasources.api_resources', 'datasources.assets', 'datasources.files', 'datasources.rows', 'datasources.credentials']
export function sectionDependencies(info = {}) {
  const dependencies = { ...Object.fromEntries(SOURCE_DEPENDENTS.map(key => [key, ['datasources.definitions']])),
    'business.question_validations': ['business.questions'], ...(info.section_dependencies || {}) }
  for (const section of info.sections || []) {
    if (Array.isArray(section.dependencies)) dependencies[section.key] = section.dependencies
  }
  return dependencies
}

export function selectImportSections(selected, key, checked, info = {}) {
  const next = new Set(selected)
  const available = new Set((info.sections || []).map(section => section.key))
  const dependencies = sectionDependencies(info)
  if (checked) {
    const add = item => {
      if (next.has(item)) return
      next.add(item)
      for (const dependency of dependencies[item] || []) if (available.has(dependency)) add(dependency)
    }
    add(key)
  } else {
    next.delete(key)
    let changed = true
    while (changed) {
      changed = false
      for (const item of next) if ((dependencies[item] || []).some(dependency => !next.has(dependency))) {
        next.delete(item)
        changed = true
      }
    }
  }
  return [...next]
}

export function missingImportDependencies(selected, info = {}) {
  const dependencies = sectionDependencies(info)
  return selected.flatMap(key => (dependencies[key] || []).filter(dependency => !selected.includes(dependency)).map(dependency => ({ key, dependency })))
}

export function isUncertainImportSubmit(error) {
  if (!error?.response) return true
  return [502, 503, 504].includes(Number(error.response.status))
}

export function importPhase(run) {
  if (!run || run.status === 'staged') return 'confirming'
  if (run.status === 'needs_action' || run.post_import_compile?.status === 'failed') return 'needs_action'
  if (run.status === 'rebuilt') return 'rebuilt'
  if (['running', 'queued'].includes(run.post_import_compile?.status)) return 'rebuilding'
  return 'committed'
}

// 界面只投影允许展示的字段，不序列化 config、凭据路径或后端异常对象。
export function safePackageText(value) {
  if (typeof value !== 'string' && typeof value !== 'number') return ''
  return String(value)
    .replace(/(?:https?|postgres(?:ql)?|mysql|mongodb|redis):\/\/[^\s]+/gi, '[连接信息已隐藏]')
    .replace(/((?:password|passwd|pwd|secret|token|api[_-]?key|authorization|credential|sign|密码|口令)["']?\s*[=:：]\s*)(?:"[^"]*"|'[^']*'|[^\s,;，；}]+)/gi, '$1[已隐藏]')
    .replace(/Bearer\s+[^\s,;]+/gi, 'Bearer [已隐藏]')
    .slice(0, 600)
}

export function sourceReadinessRows(data = {}) {
  const sources = data.datasource_readiness || data.sources || data.completeness?.sources || data.row_completeness?.sources || []
  return (Array.isArray(sources) ? sources : []).map((source, index) => ({
    key: String(source.datasource_ref || source.datasource_id || source.ref || index),
    name: safePackageText(source.name || source.datasource_name || source.datasource_ref || source.ref || `数据来源 ${index + 1}`),
    dataMode: safePackageText(source.data_mode || 'unknown'),
    completeness: typeof source.completeness === 'string' ? safePackageText(source.completeness)
      : (source.completeness?.complete ?? source.complete) === true ? '完整' : (source.completeness?.complete ?? source.complete) === false ? '不完整' : '未声明',
    readiness: safePackageText(typeof source.readiness === 'string' ? source.readiness : source.readiness?.status || 'unknown'),
    needsRefill: Boolean(source.needs_refill),
    warnings: (Array.isArray(source.warnings) ? source.warnings : []).map(safePackageText).filter(Boolean),
  }))
}

export function importRequestConfig(file, options, idempotencyKey) {
  if (!idempotencyKey) throw new Error('导入请求缺少幂等标识')
  const data = new FormData()
  data.append('file', file)
  if (options.packagePassword) data.append('package_password', options.packagePassword)
  if (options.projectName) data.append('project_name', options.projectName)
  if (options.targetProjectId) data.append('target_project_id', String(options.targetProjectId))
  // 必选本体分区显式传递，避免空字符串被后端解释成「全部分区」。
  data.append('sections', options.sections)
  data.append('mode', options.mode)
  return { url: '/v1/ontology/package/import', method: 'POST', data,
    headers: { 'Idempotency-Key': idempotencyKey }, projectId: options.targetProjectId || undefined,
    timeout: 300000, silentError: true, silentBusinessError: true }
}
