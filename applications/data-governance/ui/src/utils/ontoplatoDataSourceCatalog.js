// OntoPlato 域连接配置的显示投影。不要把连接对象、端点或凭据透传给治理页面。
const PUBLIC_ADAPTER = /^[a-z][a-z0-9_-]{0,63}$/

export function toOntoPlatoDataSourceCatalog(config) {
  const type = config?.dataAdapter
  if (!type) return []
  if (typeof type !== 'string' || !PUBLIC_ADAPTER.test(type)) {
    throw new TypeError('Invalid OntoPlato data adapter type')
  }
  if (type !== 'multi') return [{ id: 'domain', adapterType: type }]

  const sources = config.multiDataSource?.dataSources
  if (!Array.isArray(sources)) throw new TypeError('Invalid OntoPlato multi-source configuration')
  const ids = new Set()
  return sources.map(source => {
    const id = source?.id
    const adapterType = source?.adapterType
    if (typeof id !== 'string' || !id.trim() || ids.has(id)
        || typeof adapterType !== 'string' || !PUBLIC_ADAPTER.test(adapterType) || adapterType === 'multi') {
      throw new TypeError('Invalid OntoPlato source entry')
    }
    ids.add(id)
    return { id, adapterType }
  })
}
