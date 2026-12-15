// 结构化「提问 → 回答」解析与展示：供 AI 对话信息流里的用户回答区块
// （user_response）与 ASK 卡已解决态逐条渲染，多问题/长回答不再挤成单行。
import { t } from '@/i18n'

/**
 * 把持久化的结构化回答（ConversationMessage.structured_payload 里的
 * answer + questions）解析成可展示的「问题 → 答案」行列表。
 *
 * answer: { answers: [{ id, selected: [...], custom?, skipped? }, ...] }
 * questions: [{ id, header, question, input_kind, options: [{value,label,...}], is_secret }, ...]
 *
 * 返回 [{ id, label, question, value, skipped }]，label 用问题 header（无 header
 * 回退问题正文/id）；选项值回译成选项 label；跳过项标注「已跳过」。
 */
export function resolveAskAnswerRows(payload = {}) {
  const questions = Array.isArray(payload?.questions) ? payload.questions : []
  const answer = payload?.answer
  const answers = answer && typeof answer === 'object' && Array.isArray(answer.answers)
    ? answer.answers
    : []
  if (!answers.length) return []
  const questionById = new Map(questions.map(question => [String(question?.id || ''), question]))
  const rows = []
  for (const rawItem of answers) {
    const id = String(rawItem?.id || '')
    const question = questionById.get(id) || {}
    const label = String(question.header || question.question || id || '').trim()
    if (!label) continue
    let value = ''
    let skipped = Boolean(rawItem?.skipped)
    if (skipped) {
      value = t('已跳过')
    } else {
      const selected = Array.isArray(rawItem?.selected) ? rawItem.selected : []
      const options = Array.isArray(question.options) ? question.options : []
      const resolveOptionLabel = optionValue => {
        const found = options.find(option => String(option?.value ?? option?.label ?? option ?? '') === String(optionValue))
        return found ? String(found.label ?? found.value ?? optionValue) : String(optionValue)
      }
      const parts = selected.map(resolveOptionLabel)
      if (rawItem?.custom) parts.push(String(rawItem.custom))
      // 用「上传文件」回答时正文可能是空的：把文件名展示出来，别让回答区块看起来是空的
      const fileNames = (Array.isArray(rawItem?.files) ? rawItem.files : [])
        .map(file => String(file?.name || '').trim())
        .filter(Boolean)
      if (fileNames.length) parts.push(t('已上传：{0}', [fileNames.join('、')]))
      value = parts.join('、')
    }
    rows.push({
      id,
      label,
      question: String(question.question || '').trim(),
      value,
      skipped,
    })
  }
  return rows
}
