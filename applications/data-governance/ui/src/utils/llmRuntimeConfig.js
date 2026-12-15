/**
 * 大模型运行时配置的纯函数（可单测）。
 *
 * **超时口径（2026-10-08 起）**：`timeout_seconds` 在模型档案上是**可选覆盖**。
 * 未填 = 跟随「AI 运行策略」（策略里的模型请求超时 → 场景默认 300/60/30），
 * 因此这里**不再强制补齐**——强制补齐会把"跟随"变成"把当时的默认值钉死在档案上"，
 * 改平台策略时这些档案不会跟着变（这正是本次要解耦掉的耦合）。
 */

const DEFAULT_TIMEOUT_SECONDS = Object.freeze({
  default: 300,
  lightweight: 60,
  embedding: 30,
})

export function defaultLlmTimeoutSeconds(scene = 'default') {
  return DEFAULT_TIMEOUT_SECONDS[scene] ?? DEFAULT_TIMEOUT_SECONDS.default
}

/** 是否设置了模型请求超时覆盖（空 = 跟随运行策略）。 */
export function hasLlmTimeoutOverride(config = {}) {
  const value = config?.timeout_seconds ?? config?.timeout
  return value !== null && value !== undefined && value !== ''
}

export function normalizeLlmRuntimeConfig(config = {}, scene = 'default') {
  const payload = config && typeof config === 'object' ? { ...config } : {}
  const rawTimeout = payload.timeout_seconds ?? payload.timeout
  delete payload.timeout
  if (!hasLlmTimeoutOverride({ timeout_seconds: rawTimeout })) {
    delete payload.timeout_seconds
    return payload
  }
  const numericTimeout = Number(rawTimeout)
  if (!Number.isFinite(numericTimeout) || numericTimeout <= 0) {
    // 非法值按"未覆盖"处理，读路径会用策略/场景默认兜底。
    delete payload.timeout_seconds
    return payload
  }
  payload.timeout_seconds = Math.min(3600, Math.max(30, Math.trunc(numericTimeout)))
  return payload
}

/** 策略里的模型请求超时（可空 = 不覆盖）。 */
function policyTimeoutSeconds(runtimePolicy = {}) {
  const raw = runtimePolicy?.model_request_timeout_seconds
  if (raw === null || raw === undefined || raw === '') return null
  const numeric = Number(raw)
  if (!Number.isFinite(numeric) || numeric <= 0) return null
  return Math.min(3600, Math.max(30, Math.trunc(numeric)))
}

/**
 * 该模型档案**当前生效**的请求超时与来源（供配置页显示"跟随策略"）。
 *
 * source：
 * - `config`：档案上的**有意义的覆盖**（与生效默认不同）；
 * - `folded_default`：档案里存着值，但**与当前生效默认同值**——等于没信息，
 *   UI 按"跟随策略"呈现，用户保存时会自动折掉（2026-10-08 决定）；
 * - `policy`：跟随 AI 运行策略里的平台级数值；
 * - `scene_default`：策略未设置，用场景默认 300/60/30。
 *
 * @param {object} config 档案的 config JSON
 * @param {string} scene 场景 id
 * @param {object} runtimePolicy AI 运行策略（可为空）
 * @returns {{seconds: number, source: 'config'|'folded_default'|'policy'|'scene_default'}}
 */
export function resolveEffectiveLlmTimeout(config = {}, scene = 'default', runtimePolicy = {}) {
  const stored = config?.timeout_seconds ?? config?.timeout
  const policySeconds = policyTimeoutSeconds(runtimePolicy)
  const fallback = policySeconds ?? defaultLlmTimeoutSeconds(scene)
  if (hasLlmTimeoutOverride({ timeout_seconds: stored })) {
    const numeric = Number(stored)
    if (Number.isFinite(numeric) && numeric > 0) {
      const effective = Math.min(3600, Math.max(30, Math.trunc(numeric)))
      return {
        seconds: effective,
        source: effective === fallback ? 'folded_default' : 'config',
      }
    }
  }
  if (policySeconds !== null) return { seconds: policySeconds, source: 'policy' }
  return { seconds: defaultLlmTimeoutSeconds(scene), source: 'scene_default' }
}

/** 是否属于"有意义的超时覆盖"（决定编辑弹框里的覆盖开关是否默认打开）。 */
export function hasEffectiveLlmTimeoutOverride(config = {}, scene = 'default', runtimePolicy = {}) {
  return resolveEffectiveLlmTimeout(config, scene, runtimePolicy).source === 'config'
}
