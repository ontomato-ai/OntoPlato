function firstText(...values) {
  for (const value of values) {
    if (value == null) continue
    const text = String(value).trim()
    if (text) return text
  }
  return ''
}

export function normalizeOntologyDomain(domain = {}) {
  const domainKey = firstText(domain.domain_key, domain.domainKey, domain.id, domain.domain_id)
  const rawParentId = domain.parent_domain_id ?? domain.parentDomainId ?? null
  const parentKey = firstText(
    domain.parent_domain_key,
    domain.parentDomainKey,
    typeof rawParentId === 'string' ? rawParentId : '',
  )

  return {
    ...domain,
    id: domainKey,
    domain_key: domainKey,
    domain_id: domain.domain_id ?? domain.domainId ?? null,
    name: firstText(domain.name, domain.name_zh, domain.domain_name, domainKey),
    name_zh: firstText(domain.name_zh, domain.name, domain.domain_name),
    name_en: firstText(domain.name_en),
    parent_domain_db_id: typeof rawParentId === 'number' ? rawParentId : null,
    parent_domain_key: parentKey || null,
    parent_domain_id: parentKey || null,
  }
}
