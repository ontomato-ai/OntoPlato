import request from '@/utils/request'
import { importRequestConfig } from '../components/ontology-package/importState.js'

export const ontologyPackageImport = {
  inspect(file, password = '') {
    const data = new FormData()
    data.append('file', file)
    if (password) data.append('package_password', password)
    return request({ url: '/v1/ontology/package/inspect', method: 'POST', data, timeout: 120000,
      silentError: true, silentBusinessError: true })
  },
  submit(attempt) {
    return request(importRequestConfig(attempt.file, attempt.options, attempt.key))
  },
  get(runId, projectId) {
    return request({ url: `/v1/ontology/package/import-runs/${encodeURIComponent(runId)}`,
      method: 'GET', projectId, noCache: true, silentError: true, silentBusinessError: true })
  },
  find(key, projectId) {
    return request({ url: '/v1/ontology/package/import-runs', method: 'GET',
      params: { idempotency_key: key }, projectId, noCache: true, silentError: true, silentBusinessError: true })
  },
  retry(runId, projectId) {
    return request({ url: `/v1/ontology/package/import-runs/${encodeURIComponent(runId)}/retry`,
      method: 'POST', projectId, silentError: true, silentBusinessError: true })
  },
}
