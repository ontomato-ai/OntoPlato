export function createUploadFileKey(file) {
  const name = file?.name || ''
  const size = Number(file?.size || 0)
  const lastModified = Number(file?.lastModified || 0)
  return `${name}|${size}|${lastModified}`
}

export function appendUniqueUploadItems(existingItems = [], files = [], options = {}) {
  const createId = typeof options.createId === 'function'
    ? options.createId
    : () => `upload_${Date.now()}_${Math.random().toString(16).slice(2)}`
  const next = [...existingItems]
  const existingKeys = new Set(
    next
      .filter((item) => item?.uploadStatus !== 'failed' && item?.file)
      .map((item) => createUploadFileKey(item.file)),
  )

  files.forEach((file, index) => {
    const key = createUploadFileKey(file)
    if (existingKeys.has(key)) return
    existingKeys.add(key)
    next.push({
      id: createId(file, index),
      file,
      fileName: file.name,
      fileSize: file.size,
      progress: 0,
      uploadStatus: 'queued',
      parseStatus: 'waiting',
      destination: 'conversation_attachment',
    })
  })

  return next
}
