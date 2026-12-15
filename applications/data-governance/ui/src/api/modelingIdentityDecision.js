// The first request either saves a safe edit or returns a typed no-write decision.
// Re-submit only the frozen operation, once, after an explicit user choice.
export async function withIdentityDraftDecision(config, send, choose) {
  const frozen = { ...config, data: JSON.parse(JSON.stringify(config.data)), silentError: true }
  try { return await send(frozen) } catch (error) {
    const detail = error?.response?.data?.detail
    if (error?.response?.status !== 409 || detail?.code !== 'identity_decision_required' || !detail.feedback?.decision_ref) throw error
    if (!await choose(detail.feedback)) {
      throw Object.assign(new Error('已保留原设置，没有保存。'), { code: 'identity_edit_cancelled' })
    }
    return send({ ...frozen, data: { ...frozen.data, identity_decision: 'draft_only', identity_decision_ref: detail.feedback.decision_ref } })
  }
}
