import { t } from '@/i18n'
export const API_CONNECTOR_TYPE = 'http_api'

// These keys belong to the provider-neutral HTTP contract. When an older
// backend returns a provider-shaped form at the http_api level, keep only
// these fields until the provider catalog is available again.
const GENERIC_API_FIELD_KEYS = new Set([
  'protocol',
  'timeout',
  'connect_timeout',
  'read_timeout',
  'verify_tls',
  'request',
  'response',
  'pagination',
  'incremental',
  'headers',
  'query',
  'body',
])

// These aliases are only accepted while reading old support matrices. They
// are never emitted as datasource identities.
const LEGACY_API_CONNECTOR_TYPES = new Set([
  'api_source',
])

function normalizeType(value) {
  return String(value || '').trim().toLowerCase()
}

function isApiConnector(item) {
  const category = String(item?.category || '').trim().toLowerCase()
  const type = normalizeType(item?.type)
  const providerIdentityPresent = Boolean(String(item?.provider_key || '').trim())
    || Array.isArray(item?.providers)
    || item?.provider_only === true
  const protocol = String(item?.protocol || '').trim().toLowerCase()
  return category === 'api'
    || type === API_CONNECTOR_TYPE
    || LEGACY_API_CONNECTOR_TYPES.has(type)
    || providerIdentityPresent
    || ['http', 'https', 'rest_json'].includes(protocol)
}

function providerIdentity(item) {
  const key = String(item?.provider_key || '').trim().toLowerCase()
  if (!key) return null
  return `${key}@${String(item?.provider_version || '1.0.0').trim()}`
}

function normalizeProvider(item = {}) {
  const providerKey = String(item.provider_key || '').trim().toLowerCase()
  if (!providerKey) return null
  return {
    ...item,
    provider_key: providerKey,
    provider_version: String(item.provider_version || '1.0.0').trim(),
    label: item.label || item.name || providerKey,
    form_schema: item.form_schema && typeof item.form_schema === 'object'
      ? item.form_schema
      : { fields: [] },
  }
}

function normalizeGenericFormSchema(formSchema, { hasProviders = false, legacyProviderShape = false } = {}) {
  const schema = formSchema && typeof formSchema === 'object' ? formSchema : {}
  const fields = Array.isArray(schema.fields) ? schema.fields : []
  const normalizedFields = fields.filter((field) => {
    if (!field || typeof field !== 'object') return false
    const key = String(field.key || '').trim().toLowerCase()
    const scope = String(field.scope || '').trim().toLowerCase()
    if (scope === 'provider') return false
    if (scope === 'generic') return true
    // A provider-shaped legacy item is cleared by the caller. This also
    // protects a canonical http_api item with an incorrectly flattened form
    // from leaking vendor fields such as deployment/app_key into the generic
    // form. Provider-specific fields belong under providers[].
    return GENERIC_API_FIELD_KEYS.has(key)
  })
  return {
    ...schema,
    fields: normalizedFields,
  }
}

function normalizeGenericConnector(item = {}, providers = []) {
  const formSchema = item.form_schema && typeof item.form_schema === 'object'
    ? item.form_schema
    : { fields: [] }
  const legacyProviderShape = Boolean(
    item.provider_key
    || (isApiConnector(item) && normalizeType(item.type) !== API_CONNECTOR_TYPE),
  )
  return {
    ...item,
    type: API_CONNECTOR_TYPE,
    name: legacyProviderShape ? t('API 接口') : (item.name || item.label || t('API 接口')),
    label: legacyProviderShape ? t('API 接口') : (item.label || item.name || t('API 接口')),
    category: 'api',
    form_schema: normalizeGenericFormSchema(formSchema, {
      hasProviders: providers.length > 0,
      legacyProviderShape,
    }),
    providers,
  }
}

/**
 * Normalize both the current support-matrix contract and the pre-http_api
 * contract. Vendor API fields must only live under providers[].
 */
export function normalizeConnectorSupportMatrix(matrix = {}) {
  const source = matrix && typeof matrix === 'object' && !Array.isArray(matrix)
    ? matrix
    : {}
  const inputConnectors = Array.isArray(matrix)
    ? matrix
    : (Array.isArray(source.connectors) ? source.connectors : [])
  const canonical = inputConnectors.find(item => (
    isApiConnector(item) && normalizeType(item.type) === API_CONNECTOR_TYPE
  ))
  const providerCandidates = []

  if (canonical?.provider_key) providerCandidates.push(canonical)
  if (Array.isArray(canonical?.providers)) providerCandidates.push(...canonical.providers)
  if (Array.isArray(source.api_providers)) providerCandidates.push(...source.api_providers)
  for (const item of inputConnectors) {
    if (!isApiConnector(item)) continue
    if (normalizeType(item.type) !== API_CONNECTOR_TYPE || item.provider_key) {
      // Older support matrices used the vendor connector type as the only
      // provider identity. Promote that type into the provider namespace
      // before constructing the canonical http_api entry.
      providerCandidates.push({
        ...item,
        provider_key: item.provider_key || normalizeType(item.type),
      })
    }
  }

  const providersByIdentity = new Map()
  for (const candidate of providerCandidates) {
    const provider = normalizeProvider(candidate)
    const identity = providerIdentity(provider)
    if (provider && identity && !providersByIdentity.has(identity)) {
      providersByIdentity.set(identity, provider)
    }
  }
  const providers = [...providersByIdentity.values()]
  const genericSource = canonical || inputConnectors.find(item => isApiConnector(item)) || {}
  const genericConnector = normalizeGenericConnector(
    genericSource,
    providers,
  )

  // A legacy provider-shaped connector must never retain its vendor fields at
  // the generic level; its form schema was moved into providers[] above.
  if (genericSource.provider_key) {
    genericConnector.form_schema = { fields: [] }
  }

  const connectors = []
  let insertedApi = false
  for (const item of inputConnectors) {
    if (!isApiConnector(item)) {
      connectors.push({ ...item })
      continue
    }
    if (!insertedApi) {
      connectors.push(genericConnector)
      insertedApi = true
    }
  }
  if (!insertedApi && providers.length) connectors.push(genericConnector)

  return {
    ...source,
    connectors,
    api_providers: providers,
  }
}

export default normalizeConnectorSupportMatrix
