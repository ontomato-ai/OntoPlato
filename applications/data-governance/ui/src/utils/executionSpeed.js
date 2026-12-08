/**
 * 执行链弹框「Token 输出速度」的纯函数（可单测，别把口径埋进图里）。
 *
 * 口径与后端 `services/ai_runtime/conversation_usage.py` 一致：
 * **解码速度 = 输出 token ÷（调用耗时 − 首 token 等待），按解码耗时加权**。
 * 因此跨轮次/跨调用再聚合时，分母必须是 `decode_ms` 合计，**不是各段速度的算术平均**
 * （短调用会被算术平均放大）。
 */

const numberOrNull = (value) => {
  if (value === null || value === undefined || value === '') return null
  const number = Number(value)
  return Number.isFinite(number) ? number : null
}

/** 一条速度明细是否可用于画点（有速度才算，缺样本不能画成 0）。 */
export function isSpeedSample(source) {
  const speed = numberOrNull(source?.output_tokens_per_second)
  return speed !== null && speed > 0
}

/**
 * 按轮次的速度点（整段会话的趋势）。
 *
 * @param {Array} turns 执行链弹框的轮次列表（`speed` 来自执行链索引接口）
 */
export function resolveTurnSpeedPoints(turns) {
  return (Array.isArray(turns) ? turns : [])
    .filter(turn => isSpeedSample(turn?.speed))
    .map(turn => ({
      key: String(turn.rootTraceId || turn.root_trace_id || ''),
      label: String(turn.label || ''),
      at: turn.startedAt || turn.started_at || null,
      speed: numberOrNull(turn.speed.output_tokens_per_second),
      ttft: numberOrNull(turn.speed.average_ttft_ms) ?? numberOrNull(turn.speed.first_ttft_ms),
      outputTokens: numberOrNull(turn.speed.output_tokens) || 0,
      decodeMs: numberOrNull(turn.speed.decode_ms) || 0,
      calls: numberOrNull(turn.speed.measured_calls) || 0,
    }))
}

/**
 * 按模型调用的速度点（当前这一轮内部）。
 *
 * @param {Array} calls 执行链 `token_usage`（每次调用一条）
 */
export function resolveCallSpeedPoints(calls) {
  return (Array.isArray(calls) ? calls : [])
    .filter(call => isSpeedSample(call))
    .map((call, index) => ({
      key: String(call.usage_id || `call-${index + 1}`),
      label: `#${index + 1}`,
      at: call.created_at || null,
      speed: numberOrNull(call.output_tokens_per_second),
      ttft: numberOrNull(call.ttft_ms),
      outputTokens: numberOrNull(call.output_tokens) || 0,
      decodeMs: decodeMsOf(call),
      calls: 1,
      model: String(call.model_name || ''),
    }))
}

/** 单次调用的解码耗时（与后端 `decode_window_ms_expression` 同式）。 */
export function decodeMsOf(call) {
  const duration = numberOrNull(call?.duration_ms)
  if (duration === null || duration <= 0) return 0
  const ttft = numberOrNull(call?.ttft_ms) || 0
  return Math.max(duration - Math.max(ttft, 0), 0)
}

/**
 * 把一组速度点再聚合成一个读数（加权口径，与后端一致）。
 * 没有可用样本时返回全 null——界面显示 `--`，不伪造成 0。
 */
export function aggregateSpeedPoints(points) {
  const samples = (Array.isArray(points) ? points : []).filter(point => Number(point?.speed) > 0)
  let outputTokens = 0
  let decodeMs = 0
  let calls = 0
  let ttftWeighted = 0
  let ttftWeight = 0
  for (const point of samples) {
    outputTokens += Number(point.outputTokens || 0)
    decodeMs += Number(point.decodeMs || 0)
    calls += Number(point.calls || 0)
    const ttft = numberOrNull(point.ttft)
    if (ttft !== null && ttft >= 0 && Number(point.calls || 0) > 0) {
      ttftWeighted += ttft * Number(point.calls)
      ttftWeight += Number(point.calls)
    }
  }
  return {
    sample_count: samples.length,
    output_tokens: outputTokens,
    decode_ms: decodeMs > 0 ? decodeMs : null,
    measured_calls: calls,
    output_tokens_per_second: decodeMs > 0 && outputTokens > 0
      ? Math.round(outputTokens / (decodeMs / 1000) * 100) / 100
      : null,
    average_ttft_ms: ttftWeight > 0 ? Math.round(ttftWeighted / ttftWeight * 10) / 10 : null,
    fastest: samples.length ? Math.max(...samples.map(point => Number(point.speed))) : null,
    slowest: samples.length ? Math.min(...samples.map(point => Number(point.speed))) : null,
  }
}
