function modelUpdatedTime(model = {}) {
  const timestamp = Date.parse(model.updated_at || model.created_at || '')
  return Number.isFinite(timestamp) ? timestamp : 0
}

export function selectLatestOntologyModel(models = []) {
  return [...models]
    .filter(Boolean)
    .sort((a, b) => {
      const timeDiff = modelUpdatedTime(b) - modelUpdatedTime(a)
      if (timeDiff !== 0) return timeDiff
      return Number(b.id || 0) - Number(a.id || 0)
    })[0] || null
}
