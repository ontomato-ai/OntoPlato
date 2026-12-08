/**
 * 工具参数 → 可读文本（用户 2026-10-27，真机）。
 *
 * 背景：工具卡的"标题后面的目标"和"脚本内容"都是直接把参数拼进字符串的。参数**大多数是字符串**，
 * 但**长文本会被平台截断成信封对象**：`{length, reason: 'large_text', preview: '...'}`。
 * 旧实现 `String(value)` 对对象得到 `[object Object]`（真机 194 条事件就是这样，只有长命令才出现，
 * 所以表现为"有时正常、有时全是 [object Object]"）。
 *
 * 这里给一个**只做格式化、不做业务判断**的纯函数：任何值都能变成一行可读文本，绝不产出 `[object Object]`。
 */

/** 展示信封/常见结构里"真正想显示的内容"优先取的键。 */
const TEXT_KEYS = [
  'preview', 'text', 'value', 'content',
  'command', 'cmd', 'script', 'code',
  'path', 'url', 'name', 'summary', 'label', 'title',
]

/**
 * @param {unknown} text
 * @returns {string}
 */
function normalizeInline(text) {
  return String(text || '').replace(/\s+/g, ' ').trim()
}

/**
 * 把任意值安全地展开成一行文本（递归处理数组/对象）。
 *
 * @param {unknown} value 任意参数值（字符串 / 数字 / 数组 / 对象 / 平台截断信封）
 * @param {number} [max] 文本上限（超出加省略号）
 * @returns {string}
 */
export function toolArgText(value, max = 60) {
  const text = normalizeInline(flattenToolArg(value))
  if (!text) return ''
  const limit = Math.max(1, Number(max) || 60)
  return text.length > limit ? `${text.slice(0, limit - 1)}…` : text
}

/**
 * 同 `toolArgText`，但不截断（给"脚本内容/命令全文"这类需要完整文本的地方用）。
 *
 * @param {unknown} value
 * @returns {string}
 */
export function toolArgFullText(value) {
  return String(flattenToolArg(value) || '').trim()
}

/**
 * @param {unknown} value
 * @param {number} [depth]
 * @returns {string}
 */
function flattenToolArg(value, depth = 0) {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  if (depth >= 4) return ''
  if (Array.isArray(value)) {
    return value
      .map((item) => flattenToolArg(item, depth + 1))
      .filter(Boolean)
      .join(' ')
  }
  if (typeof value === 'object') {
    for (const key of TEXT_KEYS) {
      const nested = value[key]
      if (nested === undefined || nested === null) continue
      const text = flattenToolArg(nested, depth + 1)
      if (text) return text
    }
    // 没有可识别的字段时退回紧凑 JSON（至少能看出结构，不会变成 [object Object]）
    try {
      return JSON.stringify(value)
    } catch {
      return ''
    }
  }
  return ''
}
