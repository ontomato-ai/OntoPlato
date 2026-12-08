/**
 * 用户级默认模型偏好（`GET/PUT /v1/ai/model-preference`）的纯函数工具。
 *
 * 背景（2026-10-08 P1，`docs/superpowers/specs/2026-10-08-大模型分层与运行策略分离设计.md` §6）：
 * 多网关场景下每个用户可能想默认走自己那套模型，于是生效模型的解析链变成
 *   会话绑定（conversation）→ 用户默认（user_default）→ 平台默认（platform_default）。
 * 后端在 `GET /v1/ai/conversations/{id}/model` 的 `source` 字段里表达"当前生效来源"，
 * 本模块只做**纯数据规范化**，不持有状态、不发请求、不依赖 i18n
 * （纯 `.js` 模块里引 `@/i18n` 会让 node:test 成批崩，见 docs/lessons/bugs.md 2026-10-08）。
 */

/** 后端统一响应信封（BaseResponse）→ 业务数据。 */
export function unwrapModelPreferenceResponse(response) {
  return response?.data?.data ?? response?.data ?? response ?? null
}

/**
 * 归一化 `GET/PUT /v1/ai/model-preference` 的返回体。
 *
 * 返回 `modelConfigId === null` 表示"没有用户默认"（跟随平台默认）。
 */
export function normalizeModelPreference(response) {
  const data = unwrapModelPreferenceResponse(response) || {}
  const rawId = data.model_config_id
  const parsed = rawId === null || rawId === undefined || rawId === ''
    ? null
    : Number(rawId)
  return {
    modelConfigId: Number.isFinite(parsed) ? parsed : null,
    modelLabel: String(data.model_label || data.model_name || ''),
    modelName: String(data.model_name || ''),
    connectionName: String(data.connection_name || ''),
    endpointHost: String(data.endpoint_host || ''),
    // 偏好指向的档案已被删除/不再是通用场景：后端此时已按解析链回退平台默认。
    missing: Boolean(data.missing),
  }
}

/** 会话模型"生效来源"：只认后端给的三个取值，其余一律按平台默认。 */
export function normalizeModelSource(source) {
  const value = String(source || '').trim().toLowerCase()
  if (value === 'conversation' || value === 'user_default' || value === 'platform_default') {
    return value
  }
  return 'platform_default'
}

/** 是否是"本会话自己指定了模型"（前端既有判断的口径，保持向后兼容）。 */
export function isConversationBound(source) {
  return normalizeModelSource(source) === 'conversation'
}

/**
 * 当前生效的是否就是"用户默认"那一档：
 * 会话**没有**绑定（`model_config_id` 为 null）且来源是 `user_default`。
 */
export function isUserDefaultEffective(payload) {
  const data = payload || {}
  const bound = data.model_config_id
  if (bound !== null && bound !== undefined && bound !== '') return false
  return normalizeModelSource(data.source) === 'user_default'
}

/**
 * 模型档位描述：`标签（连接名 · 主机名）`。
 * 只拼标签与主机名，**不出现完整 URL / 密钥**（与后端文案同一口径）。
 */
export function describeModelPreference(preference) {
  const data = preference || {}
  const label = String(
    data.modelLabel ?? data.label ?? data.model_label ?? ''
  ).trim()
  const detail = [
    data.connectionName ?? data.connection_name,
    data.endpointHost ?? data.endpoint_host,
  ]
    .map((item) => String(item || '').trim())
    .filter(Boolean)
    .join(' · ')
  if (!label) return detail
  return detail ? `${label}（${detail}）` : label
}
