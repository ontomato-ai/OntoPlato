// 仅迁移已知的旧品牌色。不转换整段源码、选择器、字符串、URL 或状态色。
const shades = new Map(Object.entries({
  '#312e81': '#18377f', '#3730a3': '#1f419e', '#4338ca': '#254dbd',
  '#4f46e5': '#315fdb', '#5145c3': '#315fdb', '#5450e8': '#315fdb',
  '#6255d8': '#315fdb', '#6366f1': '#4476e7', '#818cf8': '#6594f1',
  '#a5b4fc': '#92b4f5', '#c7d2fe': '#c1d4fb', '#e0e7ff': '#e3eeff',
  '#e2e8ff': '#e3eeff', '#eef2ff': '#eff5ff', '#f5f6ff': '#f2f7ff',
  '#f5f3ff': '#f2f7ff', '#f4f2ff': '#f2f7ff', '#e9d5ff': '#c1d4fb',
  '#ede9fe': '#e3eeff', '#c4b5fd': '#92b4f5',
}))
const triplets = new Map([
  ['79,70,229', '49, 95, 219'], ['99,102,241', '68, 118, 231'],
  ['67,56,202', '37, 77, 189'],
])

export function mapAccentValue(value) {
  if (!/#[0-9a-f]{6}|rgba?\(/i.test(value)) return value
  return value.replace(
    /url\((?:[^()"']|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')*\)|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|#[0-9a-f]{6}(?![\w-])|\brgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?=\s*[,\)])/gi,
    (token, r, g, b) => {
      if (token.startsWith('#')) return shades.get(token.toLowerCase()) ?? token
      if (r === undefined) return token
      const rgb = triplets.get(`${r},${g},${b}`)
      return rgb ? token.slice(0, token.indexOf('(') + 1) + rgb : token
    },
  )
}

export function ontoplatoAccentPlugin() {
  return {
    postcssPlugin: 'datagov-ontoplato-accent',
    Declaration(decl) {
      // 仅处理自有样式，不修改依赖、SVG 资源或文档内容。
      const source = decl.source?.input?.file?.replaceAll('\\', '/') ?? ''
      if (source.includes('/src/') && !source.includes('/node_modules/')) {
        decl.value = mapAccentValue(decl.value)
      }
    },
  }
}
