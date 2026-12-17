// 本地物化表共用维护能力；staging 只表示归组导入的内部容器。
const LOCAL_TABLE_TYPES = new Set(['excel', 'csv', 'json', 'parquet', 'tsv', 'sql', 'staging'])
const normalizeSourceType = type => String(type || '').trim().toLowerCase()

export const canMaintainLocalSourceTable = type => LOCAL_TABLE_TYPES.has(normalizeSourceType(type))
export const canOpenSourceTableEditor = type => canMaintainLocalSourceTable(type) || normalizeSourceType(type) === 'http_api'
