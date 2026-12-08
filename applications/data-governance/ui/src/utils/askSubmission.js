/**
 * ASK 多问题向导的提交契约（与后端 `services/ai_runtime/user_input_contract.py`
 * 的 `normalize_ask_answer` 同口径）。
 *
 * 后端要求 `answer.answers[]` **覆盖全部问题**，且每条要么有 `selected` / `custom` /
 * `files`，要么显式 `skipped: true`；否则整批被拒（400「问题 X 缺少回答」）。
 *
 * 2026-10-12 真机（conv_98f37a7da383，3 题合批提问）：用户没有回答前两题、直接跳到
 * 最后一题点「跳过」，卡片提交的 answers 里前两题既无答案也无 skipped → 后端 400 →
 * 界面只显示「Harness Agent 执行失败：400」，用户看到的就是"跳过失败"。
 *
 * 因此这里把「哪些题还没作答」与「怎么落成合法载荷」抽成纯函数，由卡片两处调用：
 * - 点「跳过」（`declineUnanswered=true`）：当前题与**仍未作答的题**一并按「跳过」提交；
 * - 点「下一题 / 提交并继续」（`declineUnanswered=false`）：返回 `unansweredIds`，
 *   由卡片跳回第一道未作答的题并提示，绝不替用户默认放弃。
 */

export function buildAskAnswers({
  questions = [],
  drafts = {},
  selections = {},
  skipped = {},
  filesByQuestion = {},
  declineUnanswered = false,
} = {}) {
  const answers = []
  const unansweredIds = []
  for (const question of Array.isArray(questions) ? questions : []) {
    const id = String(question?.id || '').trim()
    if (!id) continue
    const selected = Array.isArray(selections?.[id]) ? selections[id] : []
    const custom = String(drafts?.[id] || '').trim()
    const files = Array.isArray(filesByQuestion?.[id]) ? filesByQuestion[id] : []
    const explicitlySkipped = Boolean(skipped?.[id])
    const answered = Boolean(selected.length || custom || files.length)
    if (!answered && !explicitlySkipped) unansweredIds.push(id)
    const item = { id, selected }
    if (custom) item.custom = custom
    if (files.length) {
      item.files = files.map(file => ({
        name: String(file?.name || ''),
        size: file?.size,
        type: String(file?.type || ''),
      }))
    }
    if (explicitlySkipped || (!answered && declineUnanswered)) item.skipped = true
    answers.push(item)
  }
  return { answers, unansweredIds }
}

/** 该 id 是否本机草稿会话（未落库，任何 /conversations/{id}/* 请求都必然 404）。 */
export function isDraftConversationId(conversationId) {
  return String(conversationId || '').trim().startsWith('draft_')
}
