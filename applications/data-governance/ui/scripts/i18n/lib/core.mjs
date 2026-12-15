/**
 * 多语言迁移工具链核心库
 *
 * 职责：把「源码里的中文文案」判定为三类，并给出可安全应用的改写编辑。
 *
 *  - tier1（自动改写）：位置足够确定是展示文案，例如模板文本、展示型属性、
 *    `message.success('保存成功')`、`label: '待处理'`、`return '已完成'`。
 *  - tier2（待人工/Agent 复核）：含中文但无法判定是展示还是数据/逻辑，例如
 *    数组字面量元素、非展示型对象属性值、普通函数实参。
 *  - skip（明确不改）：比较运算、switch、字符串方法参数、对象键、import 源等。
 *
 * 事实源口径：key 就是简体中文原文；模板里用 `$t(...)`，脚本里用 `t(...)`。
 */
import { parse as parseSfc } from '@vue/compiler-sfc'
import { parse as parseTemplate } from '@vue/compiler-dom'
import { parse as parseJs } from '@babel/parser'

export const HAN_PATTERN = /[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/

export function hasHan(value) {
  return typeof value === 'string' && HAN_PATTERN.test(value)
}

/** 模板里使用的翻译函数名（全局属性，无需 import） */
export const TEMPLATE_T = '$t'
/** 脚本里默认的翻译函数名 */
export const SCRIPT_T = 't'
/** 脚本里发生命名冲突时的别名 */
export const SCRIPT_T_ALIAS = 'i18nT'

/** 已迁移位置的翻译函数名（幂等保护用） */
const TRANSLATE_CALLEE_NAMES = new Set([SCRIPT_T, SCRIPT_T_ALIAS, '$t'])

/** 展示型属性名（模板属性 + 对象属性共用一套判定） */
const DISPLAY_NAMES = new Set([
  'label', 'text', 'title', 'tooltip', 'tip', 'tips', 'placeholder', 'placeholdertext',
  'description', 'desc', 'content', 'message', 'hint', 'help', 'note', 'remark', 'extra',
  'oktext', 'canceltext', 'emptytext', 'confirmtext', 'subtitle', 'header', 'footer',
  'summary', 'unit', 'suffix', 'prefix', 'warning', 'errortext', 'successtext',
  'arialabel', 'alt', 'heading', 'caption', 'badgetext', 'linktext',
  'emptydescription', 'confirmtitle', 'dialogtitle', 'modaltitle', 'intro', 'welcome',
  'tab', 'prompt', 'addonafter', 'addonbefore', 'checkedchildren', 'uncheckedchildren',
  'emptyhint', 'hinttext', 'labeltext', 'displaytext', 'statustext', 'titledesc',
])

/** 词尾是这些词的标识符，按展示文案处理（errorText / emptyDesc / columnLabel ...） */
const DISPLAY_WORD_SUFFIX = new Set([
  'text', 'label', 'title', 'message', 'msg', 'desc', 'description', 'tip', 'tips',
  'hint', 'help', 'note', 'remark', 'summary', 'caption', 'prompt', 'placeholder',
  'header', 'footer', 'warning', 'notice', 'subtitle', 'placeholdertext',
  'error', 'success', 'info', 'alert', 'empty',
])

/** 把 addon-after / addonAfter / ADDON_AFTER 统一拆成小写词 */
export function splitIdentifierWords(name) {
  return String(name)
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .replace(/([A-Z]+)([A-Z][a-z])/g, '$1 $2')
    .split(/[^A-Za-z0-9]+/)
    .filter(Boolean)
    .map(word => word.toLowerCase())
}

/** 明确承载数据（会进请求体/与后端枚举比对）的属性名，绝不自动翻译 */
const DATA_NAMES = new Set([
  'value', 'key', 'code', 'id', 'ids', 'type', 'status', 'state', 'field', 'fields',
  'prop', 'props', 'dataindex', 'column', 'columns', 'table', 'tables', 'source',
  'target', 'method', 'mode', 'action', 'actions', 'role', 'roles', 'permission',
  'permissions', 'path', 'url', 'uri', 'endpoint', 'host', 'port', 'protocol',
  'driver', 'dbtype', 'database', 'schema', 'format', 'encoding', 'charset',
  'operator', 'op', 'direction', 'level', 'category', 'categorycode', 'bizcode',
  'tag', 'tags', 'classname', 'nickname', 'entity', 'relation', 'attribute',
  'object', 'ontology', 'sql', 'script', 'expression', 'formula', 'regex',
  'pattern', 'name', 'fullname', 'alias', 'aliases', 'mapping', 'mappings',
  'config', 'params', 'args', 'payload', 'body', 'headers', 'query', 'where',
  'order', 'group', 'sort', 'aggregation', 'function', 'fieldtype', 'datatype',
  'valuetype', 'default', 'enums', 'syncpolicy', 'strategy', 'trigger', 'cron',
  'timezone', 'locale', 'lang', 'version', 'revision', 'ref', 'reference',
  'taskref', 'event', 'eventtype', 'kind', 'sortby', 'orderby',
  'separator', 'delimiter', 'keyword', 'keywords', 'token', 'secret', 'password',
])

/** 数据型字符串方法：参数几乎一定是数据，不是展示文案 */
const DATA_STRING_METHODS = new Set([
  'includes', 'indexOf', 'lastIndexOf', 'startsWith', 'endsWith', 'split',
  'replace', 'replaceAll', 'match', 'matchAll', 'search', 'test', 'localeCompare',
  'charAt', 'charCodeAt', 'padStart', 'padEnd', 'concat', 'join', 'trim',
  'toLowerCase', 'toUpperCase', 'normalize', 'repeat',
])

const COMPARISON_OPERATORS = new Set(['===', '!==', '==', '!=', '<', '>', '<=', '>='])

/** UI 提示调用：message.success / Modal.confirm / notification.error / alert ... */
const UI_CALL_SEGMENTS = /(message|notification|notify|toast|modal|dialog|alert|confirm|popconfirm|popup|messagebox)/i
const UI_CALL_METHODS = new Set([
  'success', 'error', 'warning', 'warn', 'info', 'loading', 'open', 'destroy',
  'confirm', 'alert', 'notice',
])

/** 判定一个属性名是否展示型（兼容 kebab / camel / 大写） */
export function isDisplayName(name) {
  if (!name) return false
  const raw = String(name)
  const normalized = raw.toLowerCase().replace(/[_\s-]/g, '')
  if (DISPLAY_NAMES.has(normalized)) return true
  const words = splitIdentifierWords(raw)
  if (!words.length) return false
  return DISPLAY_WORD_SUFFIX.has(words[words.length - 1])
}

export function isDataName(name) {
  if (!name) return false
  const normalized = String(name).toLowerCase().replace(/[_\s-]/g, '')
  return DATA_NAMES.has(normalized)
}

function propertyName(node) {
  const key = node?.key
  if (!key) return null
  if (key.type === 'Identifier') return key.name
  if (typeof key.value === 'string') return key.value
  return null
}

/** 收集成员表达式左值路径上的所有标识符（loadError.value → ['loadError','value']） */
function memberPathWords(node, out = []) {
  if (!node) return out
  if (node.type === 'Identifier') {
    out.push(node.name)
    return out
  }
  if (node.type === 'ThisExpression') return out
  if (node.type === 'MemberExpression' || node.type === 'OptionalMemberExpression') {
    memberPathWords(node.object, out)
    if (!node.computed && node.property?.type === 'Identifier') out.push(node.property.name)
    return out
  }
  return out
}

/** 所有属性值都是中文的对象字面量，按「状态/枚举 → 展示文案」映射处理 */
function isDisplayMap(objectNode) {
  const properties = objectNode?.properties || []
  if (properties.length < 2) return false
  return properties.every(property => (property.type === 'ObjectProperty'
    || property.type === 'Property')
    && isStringLiteralNode(property.value)
    && hasHan(property.value.value))
}

// ─────────────────────────── 编辑收集 ───────────────────────────

export class EditCollector {
  constructor(source) {
    this.source = source
    this.edits = []
  }

  add(start, end, text, kind, key) {
    if (start === end && !text) return
    this.edits.push({ start, end, text, kind, key })
  }

  /** 应用编辑（不重叠；重叠时保留先加入的，并记录冲突） */
  apply() {
    const sorted = [...this.edits].sort((a, b) => a.start - b.start || a.end - b.end)
    const result = []
    let cursor = -1
    const conflicts = []
    for (const edit of sorted) {
      if (edit.start < cursor) {
        conflicts.push(edit)
        continue
      }
      result.push(edit)
      cursor = edit.end
    }
    let output = ''
    let position = 0
    for (const edit of result) {
      output += this.source.slice(position, edit.start) + edit.text
      position = edit.end
    }
    output += this.source.slice(position)
    return { output, edits: result, conflicts }
  }
}

export function applyEditsToString(source, edits) {
  const collector = new EditCollector(source)
  for (const edit of edits) collector.add(edit.start, edit.end, edit.text, edit.kind, edit.key)
  return collector.apply().output
}

// ─────────────────────────── JS 分析 ───────────────────────────

const SKIP_KEYS = new Set([
  'loc', 'start', 'end', 'range', 'extra', 'leadingComments', 'trailingComments',
  'innerComments', 'comments', 'tokens', 'errors', 'parent',
])

/**
 * 遍历 AST。
 * @param {object} node
 * @param {Array} parents
 * @param {(node: object, parents: Array) => void} visit
 * @param {(node: object) => boolean} [shouldSkipChildren] 返回 true 时不再下探子节点
 *        （用于「整段已被替换」的节点，避免子节点再产生重叠编辑）
 */
function walkJs(node, parents, visit, shouldSkipChildren) {
  if (!node || typeof node !== 'object') return
  if (Array.isArray(node)) {
    for (const child of node) walkJs(child, parents, visit, shouldSkipChildren)
    return
  }
  if (typeof node.type !== 'string') return
  visit(node, parents)
  if (shouldSkipChildren && shouldSkipChildren(node)) return
  const nextParents = [...parents, node]
  for (const key of Object.keys(node)) {
    if (SKIP_KEYS.has(key) || key === 'type') continue
    const value = node[key]
    if (!value || typeof value !== 'object') continue
    if (Array.isArray(value)) {
      for (const child of value) {
        if (child && typeof child.type === 'string') walkJs(child, nextParents, visit, shouldSkipChildren)
      }
    } else if (typeof value.type === 'string') {
      walkJs(value, nextParents, visit, shouldSkipChildren)
    }
  }
}

function isStringLiteralNode(node) {
  return Boolean(node) && (node.type === 'StringLiteral' || (node.type === 'Literal' && typeof node.value === 'string'))
}

function isTemplateLiteralNode(node) {
  return Boolean(node) && node.type === 'TemplateLiteral'
}

function isStaticTemplate(node) {
  return isTemplateLiteralNode(node) && node.expressions.length === 0
}

/** 拼接链的最外层（父节点不再是同一条 `+` 链） */
function isTopmostConcat(node, parents) {
  const parent = parents[parents.length - 1]
  if (!parent) return true
  if (parent.type === 'BinaryExpression' && parent.operator === '+') return false
  return true
}

function buildCalleePath(callee) {
  if (!callee) return []
  if (callee.type === 'Identifier') return [callee.name]
  if (callee.type === 'MemberExpression' || callee.type === 'OptionalMemberExpression') {
    const objectPath = buildCalleePath(callee.object)
    const property = callee.property
    const name = !callee.computed && property && property.type === 'Identifier' ? property.name : null
    return name ? [...objectPath, name] : objectPath
  }
  if (callee.type === 'CallExpression') return buildCalleePath(callee.callee)
  return []
}

function isUiCall(callNode) {
  const path = buildCalleePath(callNode.callee)
  if (!path.length) return false
  if (UI_CALL_SEGMENTS.test(path.join('.'))) return true
  const last = path[path.length - 1]
  return UI_CALL_METHODS.has(last) && path.length >= 2
}

/**
 * 判定一个字符串/模板字面量（或一整条 `+` 拼接链）在脚本中的处置方式。
 *
 * 两步走：
 * 1. **硬跳过**：只看紧邻父节点——对象键、成员属性、import 源、比较运算、
 *    字符串方法参数等，这些位置的中文一定是数据或逻辑，绝不改写。
 * 2. **上溯透明父节点**再判定：三元、逻辑或、字符串拼接、括号、类型断言
 *    本身不改变「这句话是给用户看的还是给机器看的」，真正的语境在外层。
 *    不算这一步的话 `x ? '已完成' : '待处理'` 会全部落进待复核。
 *
 * @returns {{ action: 'translate'|'review'|'skip', reason: string }}
 */
export function classifyJsLiteral(node, parents) {
  const parent = parents[parents.length - 1]
  if (!parent) return { action: 'review', reason: 'no-parent' }

  // 幂等保护：已经被迁移过的位置不再处理（`t('中文')` 里的那个字面量）
  if (parent.type === 'CallExpression' && parent.arguments[0] === node) {
    const callee = parent.callee
    if (callee?.type === 'Identifier' && TRANSLATE_CALLEE_NAMES.has(callee.name)) {
      return { action: 'skip', reason: 'already-translated' }
    }
  }
  if (parent.type === 'ImportDeclaration' && parent.source === node) return { action: 'skip', reason: 'import-source' }
  if ((parent.type === 'ExportNamedDeclaration' || parent.type === 'ExportAllDeclaration') && parent.source === node) {
    return { action: 'skip', reason: 'export-source' }
  }
  if ((parent.type === 'ObjectProperty' || parent.type === 'ObjectMethod') && parent.key === node && !parent.computed) {
    return { action: 'skip', reason: 'object-key' }
  }
  if ((parent.type === 'MemberExpression' || parent.type === 'OptionalMemberExpression') && parent.property === node && !parent.computed) {
    return { action: 'skip', reason: 'member-property' }
  }
  if ((parent.type === 'ClassProperty' || parent.type === 'ClassMethod') && parent.key === node && !parent.computed) {
    return { action: 'skip', reason: 'class-key' }
  }
  if (parent.type === 'TSLiteralType' || parent.type === 'TSPropertySignature' || parent.type === 'TSTypeAliasDeclaration') {
    return { action: 'skip', reason: 'type-position' }
  }
  if (parent.type === 'BinaryExpression' && COMPARISON_OPERATORS.has(parent.operator)) {
    return { action: 'skip', reason: 'comparison' }
  }
  if (parent.type === 'SwitchCase') return { action: 'skip', reason: 'switch-case' }
  if (parent.type === 'CallExpression' && parent.arguments.includes(node)) {
    const path = buildCalleePath(parent.callee)
    const method = path[path.length - 1]
    if (method && DATA_STRING_METHODS.has(method)) return { action: 'skip', reason: `string-method:${method}` }
  }
  if (parent.type === 'TemplateLiteral') return { action: 'skip', reason: 'template-part' }

  // ── 上溯透明父节点 ──
  let index = parents.length - 1
  let effective = parent
  let child = node
  while (index > 0) {
    let transparent = false
    if (effective.type === 'ParenthesizedExpression') transparent = true
    else if (effective.type === 'TSAsExpression' || effective.type === 'TSNonNullExpression' || effective.type === 'TSSatisfiesExpression') transparent = true
    else if (effective.type === 'BinaryExpression' && effective.operator === '+') transparent = true
    else if (effective.type === 'LogicalExpression') transparent = true
    else if (effective.type === 'ConditionalExpression' && effective.test !== child) transparent = true
    else if (effective.type === 'SequenceExpression' && effective.expressions[effective.expressions.length - 1] === child) transparent = true
    if (!transparent) break
    child = effective
    index -= 1
    effective = parents[index]
  }

  const effectivePropName = propertyName(effective)

  // ── tier1：展示位置 ──
  if (effective.type === 'CallExpression' && effective.arguments.includes(child) && isUiCall(effective)) {
    return { action: 'translate', reason: 'ui-message' }
  }
  if ((effective.type === 'ObjectProperty' || effective.type === 'ObjectMethod')
    && effective.value === child && isDisplayName(effectivePropName)) {
    return { action: 'translate', reason: 'display-prop' }
  }
  if (effective.type === 'CallExpression' && effective.arguments.includes(child)) {
    if (DISPLAY_CALL_PATTERN.test(buildCalleePath(effective.callee).join('.'))) {
      return { action: 'translate', reason: 'display-call' }
    }
  }
  if (effective.type === 'NewExpression' && effective.arguments.includes(child)) {
    const callee = buildCalleePath(effective.callee).join('.')
    if (/(Error|Exception|Warning)$/.test(callee)) return { action: 'translate', reason: 'error-message' }
  }

  // 返回值 / 箭头函数体 / 赋值左值：常见于 getStatusLabel、state.message = ... 这类写法
  for (let cursor = index; cursor >= 0; cursor -= 1) {
    const current = parents[cursor]
    if (current.type === 'ReturnStatement') return { action: 'translate', reason: 'return-value' }
    if (current.type === 'ArrowFunctionExpression' && current.body === child) return { action: 'translate', reason: 'arrow-body' }
    if (current.type === 'JSXExpressionContainer') return { action: 'translate', reason: 'jsx-text' }
    if (current.type === 'VariableDeclarator') {
      const name = current.id?.name || ''
      if (isDisplayName(name) || /^[A-Z][A-Z0-9_]*$/.test(name)) return { action: 'translate', reason: 'constant-name' }
      break
    }
    if (current.type === 'AssignmentExpression') {
      const words = memberPathWords(current.left)
      if (words.some(word => isDisplayName(word))) return { action: 'translate', reason: 'assignment-display' }
      break
    }
  }

  if ((effective.type === 'ObjectProperty' || effective.type === 'ObjectMethod') && effective.value === child) {
    if (isDataName(effectivePropName)) return { action: 'skip', reason: `data-prop:${effectivePropName}` }
    const container = parents[index - 1]
    if (container && container.type === 'ObjectExpression' && isDisplayMap(container)) {
      return { action: 'translate', reason: 'display-map' }
    }
    return { action: 'review', reason: 'object-value' }
  }
  if (effective.type === 'AssignmentPattern' && effective.right === child) {
    if (isDisplayName(effective.left?.name)) return { action: 'translate', reason: 'default-param-display' }
    return { action: 'review', reason: 'unclassified:AssignmentPattern' }
  }
  if (effective.type === 'ArrayExpression' && effective.elements.includes(child)) {
    return { action: 'review', reason: 'array-element' }
  }
  if (effective.type === 'VariableDeclarator' && effective.init === child) {
    return { action: 'review', reason: 'variable-init' }
  }
  if (effective.type === 'ConditionalExpression' || effective.type === 'LogicalExpression') {
    return { action: 'review', reason: 'conditional' }
  }
  return { action: 'review', reason: `unclassified:${effective.type}` }
}

/** 把 `a + b + '中文'` 这类拼接链拆成消息 + 参数 */
export function decomposeConcat(node, source, shift = 0) {
  const parts = []
  const params = []
  const collect = (current) => {
    if (current.type === 'BinaryExpression' && current.operator === '+') {
      collect(current.left)
      collect(current.right)
      return
    }
    if (isStringLiteralNode(current)) {
      parts.push(current.value)
      return
    }
    parts.push(`{${params.length}}`)
    params.push(source.slice(current.start - shift, current.end - shift))
  }
  collect(node)
  return { message: parts.join(''), params }
}

export const DISPLAY_CALL_PATTERN = /(label|title|text|message|msg|notify|toast|tip|hint|display|describe|summary|prompt|warn|alert|confirm|error|info|success)/i

/** 把模板字面量转成 `{0} {1}` 形式的 key，并给出参数源码 */
export function templateLiteralToMessage(node, source, transformExpression, shift = 0) {
  const parts = []
  const params = []
  const quasis = node.quasis
  const expressions = node.expressions || []
  for (let index = 0; index < quasis.length; index += 1) {
    // 必须用 cooked：raw 会把 `\n`、`\\` 这些转义原样留下，
    // 于是「真实换行」变成字面量 `\n` 两个字符，界面会显示出反斜杠。
    const quasi = quasis[index].value
    parts.push(quasi.cooked ?? quasi.raw)
    if (index < expressions.length) {
      const expression = expressions[index]
      const raw = source.slice(expression.start - shift, expression.end - shift)
      params.push(transformExpression ? transformExpression(raw) : raw)
      parts.push(`{${index}}`)
    }
  }
  return { message: parts.join(''), params }
}

export function escapeSingleQuoted(value) {
  return String(value)
    .replace(/\\/g, '\\\\')
    .replace(/'/g, "\\'")
    .replace(/\r/g, '\\r')
    .replace(/\n/g, '\\n')
    .replace(/\u2028/g, '\\u2028')
    .replace(/\u2029/g, '\\u2029')
}

/**
 * 模板上下文中的字符串转义。
 *
 * 模板里的表达式最终会出现在两种「宿主」里：`{{ ... }}` 插值和 `"..."` 属性值，
 * 而 Vue 的解析器对它们都是朴素扫描——文案里出现 `}}`、`{{`、`"` 会把宿主提前截断
 * （实测：`placeholder="例如 {"a":1}"` 和 `$t('支持 {{id}} 占位符')` 都会炸）。
 * 因此这里把会干扰宿主解析的字符统一转成 `\uXXXX` 形式，运行时取值完全一致。
 */
export function escapeTemplateString(value) {
  return String(value)
    .replace(/\\/g, '\\\\')
    .replace(/'/g, '\\u0027')
    .replace(/"/g, '\\u0022')
    .replace(/\{/g, '\\u007b')
    .replace(/\}/g, '\\u007d')
    .replace(/\r/g, '\\r')
    .replace(/\n/g, '\\n')
    .replace(/\u2028/g, '\\u2028')
    .replace(/\u2029/g, '\\u2029')
}

function buildCall(calleeName, message, params, escaper = escapeSingleQuoted) {
  const literal = `'${escaper(message)}'`
  if (!params || !params.length) return `${calleeName}(${literal})`
  return `${calleeName}(${literal}, [${params.join(', ')}])`
}

/**
 * 分析一段 JS 源码，收集编辑与残留。
 * @param {object} options
 * @param {string} options.code JS 源码
 * @param {number} options.offset 该源码在文件中的绝对起始偏移
 * @param {string} options.calleeName 使用的翻译函数名（$t / t / i18nT）
 * @param {boolean} [options.displayContext] 表达式整体处于展示位置（如 :label="..."），
 *        此时把「待复核」的字符串升级为自动改写
 */
export function analyzeJs({ code, offset = 0, calleeName, filePath, onLeftover, displayContext = false, escaper = escapeSingleQuoted, lineOffset = 0 }) {
  const edits = []
  let hasTranslation = false
  let ast
  // 模板里的对象字面量表达式（`:class="{...}"` / `:pagination="{...}"`）直接按 Program 解析
  // 会被当成「带标签的语句块」而失败，于是整段表达式被跳过、里面的展示文案也就漏了。
  // 这里统一用括号包一层，位置换算时再减掉这 1 个字符。
  const wrapped = /^\s*\{/.test(code)
  const parseSource = wrapped ? `(${code})` : code
  const shift = wrapped ? 1 : 0
  const sliceNode = node => code.slice(node.start - shift, node.end - shift)
  try {
    ast = parseJs(parseSource, {
      sourceType: 'unambiguous',
      allowReturnOutsideFunction: true,
      allowAwaitOutsideFunction: true,
      plugins: [
        'typescript', 'jsx', 'decorators-legacy', 'classProperties',
        'classPrivateProperties', 'classPrivateMethods', 'topLevelAwait',
        'importAttributes',
      ],
    })
  } catch (error) {
    return { edits, hasTranslation, parseError: error }
  }

  /**
   * @param {object} node
   * @param {string} text 用于报告展示的原文
   * @param {{action: string, reason: string}} decision
   * @param {{text: string, key: string}} [replacement] 含插值时预构造的替换文本
   */
  const report = (node, text, decision, replacement) => {
    const lineInfo = node.loc?.start || { line: 0, column: 0 }
    const action = decision.action === 'review' && displayContext ? 'translate' : decision.action
    if (action === 'translate') {
      hasTranslation = true
      edits.push({
        start: offset + node.start - shift,
        end: offset + node.end - shift,
        text: replacement ? replacement.text : buildCall(calleeName, text, [], escaper),
        kind: 'js-string',
        key: replacement ? replacement.key : text,
      })
      return
    }
    if (onLeftover) {
      onLeftover({
        filePath,
        line: lineInfo.line + lineOffset,
        column: (lineInfo.column || 0) + 1,
        text: text.length > 120 ? `${text.slice(0, 120)}…` : text,
        action,
        reason: decision.reason || 'unknown',
      })
    }
  }

  const transformNestedExpression = (raw) => {
    if (!hasHan(raw)) return raw
    const nested = analyzeJs({ code: raw, offset: 0, calleeName, filePath, displayContext: true, escaper })
    if (nested.parseError || !nested.edits.length) return raw
    return applyEditsToString(raw, nested.edits)
  }

  const consumed = new Set()

  walkJs(ast.program, [], (node, parents) => {
    // 字符串拼接链整体处理：`'共' + n + '条'` → `t('共 {0} 条', [n])`
    if (node.type === 'BinaryExpression' && node.operator === '+' && isTopmostConcat(node, parents)) {
      const raw = sliceNode(node)
      if (hasHan(raw)) {
        const decision = classifyJsLiteral(node, parents)
        const { message, params } = decomposeConcat(node, code, shift)
        if (decision.action === 'translate' && hasHan(message)) {
          hasTranslation = true
          consumed.add(node)
          edits.push({
            start: offset + node.start - shift,
            end: offset + node.end - shift,
            text: buildCall(calleeName, message, params, escaper),
            kind: 'js-concat',
            key: message,
          })
          return
        }
        if (decision.action === 'review' && onLeftover) {
          const lineInfo = node.loc?.start || { line: 0, column: 0 }
          onLeftover({
            filePath,
            line: lineInfo.line + lineOffset,
            column: (lineInfo.column || 0) + 1,
            text: raw.length > 120 ? `${raw.slice(0, 120)}…` : raw,
            action: 'review',
            reason: 'concat-chain',
          })
        }
      }
      return
    }
    if (isStringLiteralNode(node)) {
      const text = node.value
      if (!hasHan(text)) return
      report(node, text, classifyJsLiteral(node, parents))
      return
    }
    if (!isTemplateLiteralNode(node)) return
    const raw = sliceNode(node)
    if (!hasHan(raw)) return
    const decision = classifyJsLiteral(node, parents)
    const { message, params } = templateLiteralToMessage(node, code, transformNestedExpression, shift)
    report(node, raw, decision, { text: buildCall(calleeName, message, params, escaper), key: message })
  }, node => consumed.has(node)
    || (isTemplateLiteralNode(node) && hasHan(sliceNode(node))))

  return { edits, hasTranslation, parseError: null }
}

// ─────────────────────────── 模板分析 ───────────────────────────

function collapseWhitespace(value) {
  return value.replace(/\s+/g, ' ').trim()
}

const TEMPLATE_SKIP_ATTRS = new Set([
  'class', 'style', 'ref', 'key', 'value', 'name', 'id', 'for', 'prop', 'type',
  'to', 'href', 'src', 'target', 'rel', 'size', 'mode', 'dataindex', 'field',
  'code', 'status', 'variant', 'theme', 'format', 'lang', 'slot', 'slot-scope',
  'is', 'tag', 'srcset', 'sizes', 'method', 'action', 'role', 'scope',
])

function shouldSkipAttribute(name) {
  if (!name) return true
  const lower = String(name).toLowerCase()
  if (lower.startsWith('data-') || lower.startsWith('on') || lower.startsWith('#')) return true
  return TEMPLATE_SKIP_ATTRS.has(lower)
}

function camelize(name) {
  return String(name).replace(/-([a-z])/g, (_, char) => char.toUpperCase())
}

/** 计算某个偏移在文件中的行号（1 起），用于把片段解析的行号换算回文件行号 */
function lineOfOffset(source, offset) {
  let line = 1
  for (let index = 0; index < offset && index < source.length; index += 1) {
    if (source.charCodeAt(index) === 10) line += 1
  }
  return line
}

/**
 * 分析 .vue 文件。
 * @returns {{ edits: Array, leftovers: Array, hasTranslation: boolean, parseError: Error|null }}
 */
export function analyzeVueFile({ filePath, source, onLeftover }) {
  const edits = []
  const leftovers = []
  let hasTranslation = false

  const { descriptor, errors } = parseSfc(source, { filename: filePath })
  if (errors && errors.length) {
    return { edits, leftovers, hasTranslation, parseError: errors[0] }
  }

  const pushLeftover = (info) => {
    leftovers.push(info)
    if (onLeftover) onLeftover(info)
  }

  if (descriptor.template) {
    const blockOffset = descriptor.template.loc.start.offset
    let ast = null
    try {
      ast = parseTemplate(descriptor.template.content, { comments: true })
    } catch (error) {
      return { edits, leftovers, hasTranslation, parseError: error }
    }

    const transformExpression = (expressionSource, absoluteStart, displayContext) => {
      if (!hasHan(expressionSource)) return null
      const local = analyzeJs({
        code: expressionSource,
        offset: absoluteStart,
        calleeName: TEMPLATE_T,
        filePath,
        onLeftover: pushLeftover,
        displayContext: Boolean(displayContext),
        escaper: escapeTemplateString,
        // 模板表达式是独立解析的片段，报告行号要换算回文件真实行号
        lineOffset: lineOfOffset(source, absoluteStart) - 1,
      })
      if (local.parseError) {
        pushLeftover({
          filePath,
          line: 0,
          column: 0,
          text: expressionSource.slice(0, 120),
          action: 'review',
          reason: 'expression-parse-error',
        })
        return null
      }
      for (const edit of local.edits) edits.push(edit)
      if (local.hasTranslation) hasTranslation = true
      return local
    }

    const handleRun = (run) => {
      const staticText = run.filter(node => node.type === 2).map(node => node.content).join('')
      const runStart = run[0].loc.start.offset
      const runEnd = run[run.length - 1].loc.end.offset

      if (!hasHan(staticText)) {
        for (const node of run) {
          if (node.type !== 5) continue
          const expression = node.content?.content || ''
          const absolute = blockOffset + node.content.loc.start.offset
          const trimmed = expression.trim()
          const singleLiteral = run.length === 1 && /^(['"])[\s\S]*\1$/.test(trimmed)
          const singleTemplate = run.length === 1 && /^`[^`]*`$/.test(trimmed)
          if ((singleLiteral || singleTemplate) && hasHan(trimmed)) {
            const inner = trimmed.slice(1, -1)
            edits.push({
              start: blockOffset + node.loc.start.offset,
              end: blockOffset + node.loc.end.offset,
              text: `{{ ${TEMPLATE_T}('${escapeTemplateString(inner)}') }}`,
              kind: 'template-interpolation',
              key: inner,
            })
            hasTranslation = true
            continue
          }
          transformExpression(expression, absolute, true)
        }
        return
      }

      const parts = []
      const params = []
      const leading = run[0].type === 2 ? run[0].content.match(/^\s*/)[0] : ''
      const trailing = run[run.length - 1].type === 2
        ? run[run.length - 1].content.match(/\s*$/)[0]
        : ''
      run.forEach((node, position) => {
        if (node.type === 2) {
          let text = node.content
          if (position === 0) text = text.slice(leading.length)
          if (position === run.length - 1) text = text.slice(0, Math.max(0, text.length - trailing.length))
          if (text) parts.push(text)
          return
        }
        const expression = node.content?.content || ''
        const local = analyzeJs({
          code: expression,
          offset: 0,
          calleeName: TEMPLATE_T,
          filePath,
          displayContext: true,
          escaper: escapeTemplateString,
          lineOffset: lineOfOffset(source, blockOffset + node.content.loc.start.offset) - 1,
        })
        let expressionText = expression
        if (!local.parseError && local.edits.length) expressionText = applyEditsToString(expression, local.edits)
        params.push(expressionText)
        parts.push(`{${params.length - 1}}`)
      })

      const message = collapseWhitespace(parts.join(''))
      if (!hasHan(message)) return
      const call = buildCall(TEMPLATE_T, message, params, escapeTemplateString)
      edits.push({
        start: blockOffset + runStart,
        end: blockOffset + runEnd,
        text: `${leading}{{ ${call} }}${trailing}`,
        kind: 'template-run',
        key: message,
      })
      hasTranslation = true
    }

    const handleElement = (node) => {
      for (const prop of node.props || []) {
        if (prop.type === 6) {
          const attrName = prop.name
          const value = prop.value
          if (!value || !hasHan(value.content)) continue
          if (shouldSkipAttribute(attrName)) {
            pushLeftover({
              filePath,
              line: prop.loc.start.line,
              column: prop.loc.start.column + 1,
              text: `${attrName}="${value.content.slice(0, 80)}"`,
              action: 'skip',
              reason: `attribute:${attrName}`,
            })
            continue
          }
          if (isDisplayName(attrName)) {
            edits.push({
              start: blockOffset + prop.loc.start.offset,
              end: blockOffset + prop.loc.end.offset,
              text: `:${attrName}="${TEMPLATE_T}('${escapeTemplateString(value.content)}')"`,
              kind: 'template-attribute',
              key: value.content,
            })
            hasTranslation = true
            continue
          }
          pushLeftover({
            filePath,
            line: prop.loc.start.line,
            column: prop.loc.start.column + 1,
            text: `${attrName}="${value.content.slice(0, 80)}"`,
            action: 'review',
            reason: `attribute-unclassified:${attrName}`,
          })
          continue
        }
        if (prop.type === 7) {
          const exp = prop.exp
          if (!exp) continue
          const expression = exp.content
          if (!hasHan(expression)) continue
          const absolute = blockOffset + exp.loc.start.offset
          const argName = prop.arg?.content || ''
          const displayDirective = prop.name === 'text' || prop.name === 'html'
            || (prop.name === 'bind' && (isDisplayName(argName) || isDisplayName(camelize(argName))))
          const trimmed = expression.trim()
          if (displayDirective && /^(['"])[\s\S]*\1$/.test(trimmed) && hasHan(trimmed)) {
            const inner = trimmed.slice(1, -1)
            edits.push({
              start: blockOffset + exp.loc.start.offset,
              end: blockOffset + exp.loc.end.offset,
              text: `${TEMPLATE_T}('${escapeTemplateString(inner)}')`,
              kind: 'template-directive',
              key: inner,
            })
            hasTranslation = true
            continue
          }
          transformExpression(expression, absolute, displayDirective)
        }
      }
      visitChildren(node.children)
    }

    function visitChildren(children) {
      if (!children || !children.length) return
      let index = 0
      while (index < children.length) {
        const node = children[index]
        if (node.type === 2 || node.type === 5) {
          const run = []
          while (index < children.length && (children[index].type === 2 || children[index].type === 5)) {
            run.push(children[index])
            index += 1
          }
          handleRun(run)
          continue
        }
        if (node.type === 1) handleElement(node)
        index += 1
      }
    }

    visitChildren(ast.children)
  }

  // ── 脚本 ──
  const scriptBlocks = [descriptor.script, descriptor.scriptSetup].filter(Boolean)
  const usesAlias = scriptBlocks.some(block => hasLocalTBinding(block.content))
  const scriptCallee = usesAlias ? SCRIPT_T_ALIAS : SCRIPT_T

  for (const block of scriptBlocks) {
    const result = analyzeJs({
      code: block.content,
      offset: block.loc.start.offset,
      calleeName: scriptCallee,
      filePath,
      onLeftover: pushLeftover,
      lineOffset: block.loc.start.line - 1,
    })
    if (result.parseError) {
      return { edits, leftovers, hasTranslation, parseError: result.parseError }
    }
    for (const edit of result.edits) edits.push(edit)
    if (result.hasTranslation) hasTranslation = true
  }

  if (scriptBlocks.length && edits.some(edit => edit.kind === 'js-string')) {
    const joined = scriptBlocks.map(block => block.content).join('\n')
    const binding = usesAlias ? SCRIPT_T_ALIAS : SCRIPT_T
    if (!hasI18nBinding(joined, binding)) {
      edits.push(buildScriptImportEdit(scriptBlocks[0], binding, joined))
    }
  }

  return { edits, leftovers, hasTranslation, parseError: null }
}

/**
 * 在脚本块里插入 `import { t } from '@/i18n'`（或别名形式）：
 * 优先插在最后一个 import 之后，没有 import 时插在首个代码字符之前，
 * 并按前后字符补足换行，避免出现 `import ...defineProps({` 这种粘连。
 * 注意：文件里可能已经有 `import { getIntlLocale } from '@/i18n'`，
 * 所以判断依据是「有没有导入这个绑定」，不是「有没有写过 @/i18n」。
 */
function buildScriptImportEdit(block, binding, existingCode = '') {
  const blockOffset = block.loc.start.offset
  const content = block.content
  const statement = binding === SCRIPT_T
    ? `import { ${SCRIPT_T} } from '@/i18n'`
    : `import { ${SCRIPT_T} as ${binding} } from '@/i18n'`
  void existingCode
  let ast = null
  try {
    ast = parseJs(content, {
      sourceType: 'unambiguous',
      plugins: ['typescript', 'jsx', 'decorators-legacy', 'classProperties', 'topLevelAwait'],
    })
  } catch {
    ast = null
  }
  let lastImportEnd = null
  if (ast) {
    for (const node of ast.program.body) {
      if (node.type === 'ImportDeclaration') lastImportEnd = node.end
    }
  }
  if (lastImportEnd !== null) {
    const next = content[lastImportEnd]
    const trailing = next === '\n' || next === '\r' || next === undefined ? '' : '\n'
    return {
      start: blockOffset + lastImportEnd,
      end: blockOffset + lastImportEnd,
      text: `\n${statement}${trailing}`,
      kind: 'js-import',
      key: '',
    }
  }
  const firstCode = content.search(/\S/)
  const at = firstCode < 0 ? content.length : firstCode
  return {
    start: blockOffset + at,
    end: blockOffset + at,
    text: `${statement}\n`,
    kind: 'js-import',
    key: '',
  }
}

/** 脚本里是否存在局部的 `t` 绑定（会与翻译函数重名） */
export function hasLocalTBinding(code) {
  let ast
  try {
    ast = parseJs(code, {
      sourceType: 'unambiguous',
      allowReturnOutsideFunction: true,
      plugins: ['typescript', 'jsx', 'decorators-legacy', 'classProperties', 'topLevelAwait'],
    })
  } catch {
    return false
  }
  let found = false
  walkJs(ast.program, [], (node, parents) => {
    if (found) return
    if (node.type === 'VariableDeclarator' && node.id?.type === 'Identifier' && node.id.name === 't') found = true
    else if (node.type === 'FunctionDeclaration' && node.id?.name === 't') found = true
    else if (node.type === 'FunctionExpression' && node.id?.name === 't') found = true
    else if (node.type === 'ArrowFunctionExpression' && node.params?.some(p => p.type === 'Identifier' && p.name === 't')) found = true
    else if ((node.type === 'FunctionDeclaration' || node.type === 'FunctionExpression') && node.params?.some(p => p.type === 'Identifier' && p.name === 't')) found = true
    else if (node.type === 'CatchClause' && node.param?.type === 'Identifier' && node.param.name === 't') found = true
    else if (node.type === 'ImportSpecifier' && node.local?.name === 't') {
      // 我们自己注入的 `import { t } from '@/i18n'` 不算冲突，
      // 否则重复跑 codemod 会把同一个文件误判成"重名"，改用别名却不再补 import。
      const declaration = parents.find(parent => parent.type === 'ImportDeclaration')
      if (declaration?.source?.value !== '@/i18n') found = true
    }
  })
  return found
}

/**
 * 判断某个翻译函数绑定是否已在脚本里 import 过。
 * @param {string} code
 * @param {string} binding 需要检查的本地名（`t` 或 `i18nT`）
 */
export function hasI18nBinding(code, binding) {
  let ast
  try {
    ast = parseJs(code, {
      sourceType: 'unambiguous',
      allowReturnOutsideFunction: true,
      plugins: ['typescript', 'jsx', 'decorators-legacy', 'classProperties', 'topLevelAwait'],
    })
  } catch {
    return /from\s+['"]@\/i18n['"]/.test(code)
  }
  let found = false
  walkJs(ast.program, [], (node, parents) => {
    if (found || node.type !== 'ImportSpecifier') return
    const declaration = parents.find(parent => parent.type === 'ImportDeclaration')
    if (declaration?.source?.value === '@/i18n' && node.local?.name === binding) found = true
  })
  return found
}
