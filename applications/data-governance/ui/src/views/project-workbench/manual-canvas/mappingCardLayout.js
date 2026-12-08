export function canvasPointFromClient(clientX, clientY, worldRect, zoom) {
  return { x: (clientX - worldRect.left) / zoom, y: (clientY - worldRect.top) / zoom }
}

export function placeMappingOperation(sourcePorts, targetPorts, { operationWidth, mappingGap }) {
  if (!sourcePorts.length || !targetPorts.length) return null
  const left = Math.max(...sourcePorts) + mappingGap
  const right = Math.min(...targetPorts) - mappingGap
  if (right - left < 64) return null
  const width = Math.min(operationWidth, right - left)
  return { x: (left + right - width) / 2, width }
}
