import { t } from '@/i18n'
const REPLACEMENT_CHARACTER = '\uFFFD'

function decodeWithEncoding(bytes, encoding) {
  const text = new TextDecoder(encoding, { fatal: true }).decode(bytes)
  if (text.includes(REPLACEMENT_CHARACTER)) {
    throw new Error(t('解码结果包含替换字符: {0}', [encoding]))
  }
  return text
}

function hasUtf16LeShape(bytes) {
  const sampleLength = Math.min(bytes.length, 128)
  if (sampleLength < 4) return false
  let zeroBytesAtOddPositions = 0
  for (let index = 1; index < sampleLength; index += 2) {
    if (bytes[index] === 0) zeroBytesAtOddPositions += 1
  }
  return zeroBytesAtOddPositions >= Math.floor(sampleLength / 8)
}

function hasUtf16BeShape(bytes) {
  const sampleLength = Math.min(bytes.length, 128)
  if (sampleLength < 4) return false
  let zeroBytesAtEvenPositions = 0
  for (let index = 0; index < sampleLength; index += 2) {
    if (bytes[index] === 0) zeroBytesAtEvenPositions += 1
  }
  return zeroBytesAtEvenPositions >= Math.floor(sampleLength / 8)
}

/**
 * Decode raw CSV bytes without silently replacing invalid byte sequences.
 * UTF-8 is preferred; GB18030 also covers common GBK exports.
 */
export function decodeCsvBytes(input) {
  const bytes = input instanceof Uint8Array ? input : new Uint8Array(input)
  if (!bytes.length) return ''

  const startsWith = (...values) => values.every((value, index) => bytes[index] === value)

  if (startsWith(0xff, 0xfe)) {
    try {
      return decodeWithEncoding(bytes.slice(2), 'utf-16le')
    } catch {
      throw new Error(t('无法识别 CSV 文件编码，请另存为 UTF-8、GBK 或 GB18030 编码后重试'))
    }
  }
  if (startsWith(0xfe, 0xff)) {
    try {
      return decodeWithEncoding(bytes.slice(2), 'utf-16be')
    } catch {
      throw new Error(t('无法识别 CSV 文件编码，请另存为 UTF-8、GBK 或 GB18030 编码后重试'))
    }
  }

  const candidates = []
  if (startsWith(0xef, 0xbb, 0xbf)) {
    candidates.push(['utf-8', bytes.slice(3)])
  } else if (hasUtf16LeShape(bytes)) {
    candidates.push(['utf-16le', bytes])
  } else if (hasUtf16BeShape(bytes)) {
    candidates.push(['utf-16be', bytes])
  }
  candidates.push(['utf-8', bytes], ['gb18030', bytes])

  for (const [encoding, candidateBytes] of candidates) {
    try {
      return decodeWithEncoding(candidateBytes, encoding)
    } catch {
      // Try the next common spreadsheet export encoding.
    }
  }

  throw new Error(t('无法识别 CSV 文件编码，请另存为 UTF-8、GBK 或 GB18030 编码后重试'))
}
