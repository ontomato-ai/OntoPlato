export function getUploadedFilePreviewPayload(item = {}) {
  const payload = item?.parse_payload || item?.parsePayload
  return payload && typeof payload === 'object' && !Array.isArray(payload) ? payload : null
}

export function createDeferredPreviewState() {
  return {
    file_parse_status: 'deferred_to_ai',
    file_parse_error: null,
  }
}
