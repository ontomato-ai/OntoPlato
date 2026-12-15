function firstPresent(...values) {
  return values.find(value => value !== undefined && value !== null && value !== '')
}

export function mergePreviewTableRecords(base = null, overlay = {}) {
  if (!base) return { ...overlay }

  const merged = { ...base, ...overlay }
  const datasourceType = firstPresent(
    overlay.datasourceType,
    overlay.datasource_type,
    overlay.rawSource?.type,
    base.datasourceType,
    base.datasource_type,
    base.rawSource?.type,
  )
  const datasourceName = firstPresent(
    overlay.datasourceName,
    overlay.datasource_name,
    overlay.rawSource?.name,
    base.datasourceName,
    base.datasource_name,
    base.rawSource?.name,
  )

  if (datasourceType !== undefined) {
    merged.datasourceType = datasourceType
  }
  if (datasourceName !== undefined) {
    merged.datasourceName = datasourceName
  }
  return merged
}
