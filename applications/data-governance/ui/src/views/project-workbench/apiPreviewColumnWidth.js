/** 受控样本的展示列宽：中文按双宽估算，长内容受上限约束，不让 URL/HTML 撑开表格。 */
export function apiPreviewColumnWidth(title, samples = []) {
  const measure = value => Array.from(String(value ?? '')).reduce(
    (sum, char) => sum + (/[^\x00-\xff]/.test(char) ? 2 : 1), 0,
  )
  const units = Math.max(measure(title), ...samples.slice(0, 32).map(measure))
  return Math.min(320, Math.max(120, Math.ceil(units * 7 + 28)))
}
