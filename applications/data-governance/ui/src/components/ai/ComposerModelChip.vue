<!--
  AI 对话框底部的「当前模型」入口（对齐 deepseek-harness 的会话级模型选择）。

  口径（2026-10-08 用户第四次反馈后定版）：
  - **没有会话也能选模型**：有会话 id 时选的是"本会话用哪条模型"
    （`conversation_sessions.model_config_id`，下一轮生效）；**还没有会话 id（新建对话前）**时
    选的是"我的默认模型"（用户级偏好 `GET/PUT /v1/ai/model-preference`，null = 清空回平台默认）。
    旧的"开始对话后可选模型"只读死胡同已删除（用户："为什么要开始了才可以切换模型？"）。
  - **只显示"当前在用哪个模型"**：chip 上只有模型标识 + 一个指示可点的箭头，**不显示端点/URL**
    （用户明确说冗余）；下拉里的候选项也不再带主机名。
  - **不再有"跟随平台默认"这个并列选项**：它长得像一个模型，容易被误读。改为
    「列表里那条平台默认的模型 = 跟随默认」——选中它就解绑（`model_config_id=null`），
    这样"恢复默认"的能力没丢，但界面上不再多一个概念；平台默认那条带 `平台默认` 标签。
  - **只列通用大模型**（`scene=default`）：轻量模型是平台内部角色（标题/结构化），
    不进用户可见的模型切换列表；候选卡片不含 base_url / api_key。
  - **只有会话所有者能改本会话的绑定**（`can_switch=false` 时退化成只读说明）；
    用户级默认模型是"我自己的偏好"，登录用户都能改（后端也只要求登录）。
  - 「把当前模型设为平台默认」是平台级写入：入口由后端 `can_promote`（会话所有者 + 能管理
    模型配置）决定，前端不能只按"绑定≠平台默认"就给，否则非管理员点了吃 403。
    用户级偏好载荷（`/ai/model-preference`）不返回 `can_promote`，所以新建对话前没有这个入口。
  - 候选多于 4 条时下拉里给搜索框（匹配 label / model_name），overlay 因此用自定义 div。
-->
<template>
  <span class="composer-model-controls">
  <a-dropdown v-model:open="menuOpen" :trigger="['click']" placement="topRight">
    <button
      type="button"
      class="composer-model-chip"
      :class="{ readonly: !canSwitch && !isPlatformManaged }"
      :title="chipTitle"
      @click="loadIfNeeded"
    >
      <span class="composer-model-chip-text">{{ chipLabel }}</span>
      <!-- 用户 2026-09-30：原来是**实心三角** `▾`（视觉偏重），改为 **空心线条箭头**（stroke-only chevron，DSH 风格）；
           展开时整体旋转 180°（CSS transition），不换图标。 -->
      <span
        class="composer-model-chevron"
        :class="{ 'is-open': menuOpen }"
        aria-hidden="true"
      >
        <svg
          width="10"
          height="10"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
          stroke-linecap="round"
          stroke-linejoin="round"
        >
          <polyline points="6 9 12 15 18 9" />
        </svg>
      </span>
    </button>
    <template #overlay>
      <div
        v-if="isPlatformManaged"
        class="composer-model-readonly"
        @click.stop
      >
        <template v-if="platformStatusReason === 'configured'">
          <div>
            {{ $t('当前域平台默认模型') }}：{{ payload?.model_name }}
            <small
              v-if="payload?.context_window_k"
              class="composer-model-option-note"
            >{{ payload.context_window_k }}K</small>
          </div>
          <small>{{ $t('由平台按域统一管理，在平台「系统设置 → 模型配置」中修改后立即生效。') }}</small>
        </template>
        <template v-else-if="platformStatusReason === 'not_configured'">
          <div>{{ $t('当前域尚未配置平台默认模型') }}</div>
          <small v-if="canManagePlatformModels">
            {{ $t('请前往平台「系统设置 → 模型配置」为本域设置默认模型。') }}
          </small>
          <small v-else>
            {{ $t('请联系本域管理员在平台「系统设置 → 模型配置」中配置。') }}
          </small>
          <button
            v-if="canManagePlatformModels"
            type="button"
            class="composer-model-item"
            @click="handleOpenPlatformConfig"
          >
            {{ $t('前往平台模型配置') }}
          </button>
        </template>
        <template v-else>
          <div>{{ $t('格物尚未接入本域的平台模型') }}</div>
          <small>{{ $t('请联系管理员检查运行时模型推理连接配置。') }}</small>
        </template>
      </div>
      <div
        v-else-if="canSwitch"
        class="composer-model-menu"
        :class="{ 'has-search': showCandidateSearch }"
        @click.stop
      >
        <!-- 可切换分支：自定义 overlay（候选可能有几十条，a-menu 里塞不下搜索框）。
             注意：`template #overlay` 的**第一个节点绝对不能是注释** —— ant-design-vue 的 Dropdown
             只取 `slots.overlay()[0]`（ant-design-vue/es/dropdown/dropdown.js 的 `renderOverlay`），
             开发态 Vue 会保留模板注释，取到注释就等于整个下拉内容为空（生产构建剥注释，所以只在
             dev/Vite 下暴露）。说明文字只能写在分支 div 内部，不能放在两个分支之前。 -->
        <div
          v-if="showCandidateSearch"
          class="composer-model-search-wrap"
        >
          <a-input
            v-model:value="candidateQuery"
            size="small"
            allow-clear
            :placeholder="$t('搜索模型')"
            :aria-label="$t('搜索模型')"
          />
        </div>
        <div class="composer-model-list">
          <button
            v-for="item in visibleCandidates"
            :key="`cfg:${item.id}`"
            type="button"
            class="composer-model-item"
            :class="{ 'is-current': isCurrent(item) }"
            @click="handleCandidateClick(item)"
          >
            <span class="composer-model-check">
              <!-- 用户 2026-09-30：勾选标记用**图标**（CheckOutlined），不要用文字 `✓`（字重/基线在不同字体下会跳动）。 -->
              <CheckOutlined v-if="isCurrent(item)" />
            </span>
            <!-- 主标题＝**模型标识**（deepseek-v4-pro），不是配置名：
                 配置名（如"通用大模型"）与场景名同名时，用户会以为这里列的是"场景"而不是"模型"。 -->
            <span class="composer-model-name">{{ item.model_name || item.label }}</span>
            <small
              v-if="profileAlias(item)"
              class="composer-model-alias"
            >{{ profileAlias(item) }}</small>
            <!-- 用户 2026-09-30：**不再显示「平台默认」标签** —— 模型后面挂这个标记冗余（是否默认在别处已表达）。 -->
            <small
              v-if="item.context_window_k"
              class="composer-model-option-note"
            >{{ item.context_window_k }}K</small>
          </button>
          <p
            v-if="showCandidateSearch && !visibleCandidates.length"
            class="composer-model-empty"
          >
            {{ $t('没有匹配的模型') }}
          </p>
          <template v-if="!candidates.length">
            <p class="composer-model-empty platform-empty-hint">
              {{ $t('尚未配置可用模型；配置后这里会列出可切换的模型。') }}
            </p>
          </template>
        </div>
        
        <button
          type="button"
          class="composer-model-item"
          @click="handleOpenConfig"
        >
          {{ $t('大模型配置') }}
        </button>
      </div>
      <!-- 只读展示：**只有"有会话但不是所有者"**会走到这里（没有可点的动作，就不给下拉）。
           新建对话前**不再**是只读：那时选的是"我的默认模型"，可以改。 -->
      <div v-else class="composer-model-readonly">
        <div>{{ $t('当前模型') }}：{{ chipLabel }}</div>
        <small>{{ readonlyHint }}</small>
        
      </div>
    </template>
  </a-dropdown>
  </span>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { message } from 'ant-design-vue'
import { aiRuntime } from '@/api'
import { isDraftConversationId } from '@/utils/askSubmission.js'
import { useWorkbenchLayoutStore } from '@/stores/workbench-layout'
import { t as i18nT } from '@/i18n'
import {
  filterLlmModelCandidates,
  shouldShowLlmCandidateSearch,
} from '@/utils/llmModelCandidates.js'
// 用户 2026-09-30：下拉里的"当前项"标记改用**图标勾**（原来是文字 ✓，字重/基线在不同字体下不稳）。
import { CheckOutlined } from '@ant-design/icons-vue'

const props = withDefaults(defineProps<{
  /**
   * 当前会话 id。
   *
   * 为空（新建对话前）时**不是**只读：这时 chip 代表「我的默认模型」（用户级偏好），
   * 可以照常切换，只是写的是 `PUT /v1/ai/model-preference` 而不是会话绑定。
   */
  conversationId?: string
}>(), {
  conversationId: '',
})

const layoutStore = useWorkbenchLayoutStore()
const route = useRoute()
const loading = ref(false)
const saving = ref(false)
const promoting = ref(false)
const payload = ref<Record<string, any> | null>(null)
// 自定义 overlay 后要自己管开合（a-menu 会自动关，纯 div 不会）。
const menuOpen = ref(false)
const candidateQuery = ref('')

const currentProjectId = computed<number | null>(() => {
  const raw = route.params?.projectId ?? route.query?.projectId
  const parsed = Number(raw)
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null
})
const isPlatformManaged = computed(() => Boolean(payload.value?.platform_managed))
const platformStatusReason = computed(() => String(payload.value?.status_reason || ''))
const canManagePlatformModels = computed(() => Boolean(payload.value?.can_manage_platform_models))

/** 有会话 = 选"本会话用哪条"；无会话 = 选"我的默认模型"。语义不同、接口也不同。 */
const hasConversation = computed(() => Boolean(props.conversationId))
/**
 * 真正**走会话级绑定**的判据：本机草稿会话（`draft_…`）在后端不存在，
 * 对它调会话模型接口必然 404（真机 2026-10-13：新会话里切换模型静默失败、chip 不变）。
 * 草稿要跟"无会话"一样落到用户级默认偏好上。
 */
const usesConversationBinding = computed(() => (
  hasConversation.value && !isDraftConversationId(props.conversationId)
))
/** 选中项的 id：有会话 = 本会话绑定（null = 跟随默认）；无会话 = 我的默认模型（null = 未设置）。 */
const boundId = computed<number | null>(() => {
  const value = payload.value?.model_config_id
  if (value === null || value === undefined) return null
  // 绑定指向的档案已被删除/停用：后端 `binding_missing=true`，实际生效已回落到
  // 用户默认/平台默认（2026-11-01）。此时不能再拿旧绑定 id 去勾选候选，否则
  // 弹框勾选与底部 chip 显示的回落模型对不上。
  if (payload.value?.binding_missing) return null
  return Number(value)
})
/**
 * 实际生效的模型 id：**会话绑定 → 我的默认 → 平台默认**（与后端 `effective` 一致）。
 *
 * 2026-11-01 真机：会话没有绑定、但用户设置了「我的默认模型」时，chip 显示的是
 * 用户默认（如 Qwen3 128K），列表却按 `is_active` 勾了平台默认（deepseek-flash
 * 1000K）——底部与弹框选中的不是同一条。这里统一成同一个 effective id。
 */
const effectiveId = computed<number | null>(() => {
  if (boundId.value !== null) return boundId.value
  const platformDefault = payload.value?.platform_default_model_id
  if (!usesConversationBinding.value) {
    return platformDefault === null || platformDefault === undefined
      ? null
      : Number(platformDefault)
  }
  const userDefault = payload.value?.user_default_model_id
  if (userDefault !== null && userDefault !== undefined) return Number(userDefault)
  return platformDefault === null || platformDefault === undefined
    ? null
    : Number(platformDefault)
})
/** 生效模型的来源，用于 tooltip 解释"为什么是这条"（会话绑定 / 我的默认 / 平台默认）。 */
const effectiveSource = computed<'conversation' | 'user_default' | 'platform_default'>(() => {
  if (boundId.value !== null) return 'conversation'
  const userDefault = payload.value?.user_default_model_id
  if (
    usesConversationBinding.value
    && userDefault !== null
    && userDefault !== undefined
  ) {
    return 'user_default'
  }
  return 'platform_default'
})
/**
 * 能不能改。
 *
 * - 有会话：后端 `can_switch`（会话所有者）；
 * - 无会话：用户级默认是"我自己的偏好"，登录用户都能改 → 恒为 true
 *   （否则首帧 payload 还没回来时会闪一下只读态）。
 */
const canSwitch = computed(() => {
  if (isPlatformManaged.value) return false
  return usesConversationBinding.value ? Boolean(payload.value?.can_switch) : true
})
const candidates = computed<Record<string, any>[]>(() => payload.value?.candidates || [])
/** 候选 >4 条才给搜索框（少了直接看更快）。 */
const showCandidateSearch = computed(() => shouldShowLlmCandidateSearch(candidates.value))
const visibleCandidates = computed(() => (
  filterLlmModelCandidates(candidates.value, candidateQuery.value)
))
const chipLabel = computed(() => {
  if (isPlatformManaged.value) {
    if (platformStatusReason.value === 'configured' && payload.value?.model_name) {
      return String(payload.value.model_name)
    }
    if (platformStatusReason.value === 'not_configured') {
      return i18nT('未配置模型')
    }
    return i18nT('模型未接入')
  }
  // chip 上显示**模型标识**（deepseek-v4-pro）：配置名可能是"通用大模型"这种与场景同名的
  // 兜底名，显示它等于没告诉用户"现在用的是哪个模型"（2026-10-08 用户第三次反馈）。
  const label = String(payload.value?.model_name || payload.value?.model_label || '')
  if (label) return label
  return candidates.value.length ? i18nT('模型') : i18nT('配置模型')
})
/** chip 的 tooltip：模型标识（+ 必要时补的别名），不再向用户暴露"配置"这种内部说法。 */
const currentProfileName = computed(() => String(payload.value?.model_label || ''))
/**
 * 只读态的说明。
 *
 * 现在**只有**"有会话但不是所有者"会走到只读分支（无会话时选的是"我的默认模型"，
 * 登录用户都能改），所以这里不再有第二种文案。
 */
const readonlyHint = computed(() => i18nT('只有会话所有者可以切换本会话使用的模型'))
const chipTitle = computed(() => {
  if (isPlatformManaged.value) {
    if (platformStatusReason.value === 'configured') {
      return i18nT('当前域平台默认模型：{0}', [chipLabel.value])
    }
    if (platformStatusReason.value === 'not_configured') {
      return i18nT('当前域尚未配置平台默认模型')
    }
    return i18nT('格物尚未接入本域的平台模型')
  }
  if (!usesConversationBinding.value) {
    // 无会话 / 本机草稿会话：说的是"我的默认模型"，不是"本会话用什么"（2026-10-08 用户第四次反馈）
    return i18nT('我的默认模型：{0}；点击可修改', [chipLabel.value])
  }
  const suffix = effectiveSource.value === 'user_default'
    ? i18nT('（我的默认）')
    : (effectiveSource.value === 'platform_default' ? i18nT('（平台默认）') : '')
  // 只在"别名比模型标识多带信息"时补一句（同名模型挂多个网关时靠它区分）；
  // 用户看不到"配置"这类内部概念，别名只作为模型的一个括注出现。
  const alias = currentProfileName.value && currentProfileName.value !== chipLabel.value
    ? `（${currentProfileName.value}）`
    : ''
  return i18nT('当前模型：{0}{1}{2}；点击可切换（下一轮生效）', [chipLabel.value, alias, suffix])
})
const canPromote = computed(() => {
  const defaultId = payload.value?.platform_default_model_id
  // 写权限在后端判定（`can_promote`：只有会话所有者 + 能管理模型配置的人）：
  // 前端不能只按"绑定≠平台默认"就给入口，否则非管理员点一次吃一个 403。
  // 用户级偏好载荷没有这个字段 → 新建对话前不出现该入口（那是平台级写入，不属于"我的默认"）。
  return Boolean(payload.value?.can_promote)
    && boundId.value !== null
    && defaultId !== boundId.value
})

/** 哪条是"当前在用"：与实际生效模型（绑定 → 我的默认 → 平台默认）严格同一条。 */
function isCurrent(item: Record<string, any>) {
  const target = effectiveId.value
  if (target !== null) return Number(item?.id) === target
  return Boolean(item?.is_active)
}

/**
 * 配置名（作为次要说明）。
 *
 * 只在**它比模型名多带信息**时才显示：配置名与模型名相同、或就是场景兜底名
 * （"通用大模型"/"轻量模型"/"向量嵌入模型"）时留空——否则每行都会拖一个没用的尾巴
 * （2026-10-08 用户反馈"别显示通用大模型，显示模型标识"）。
 */
function profileAlias(item: Record<string, any>) {
  const name = String(item?.label || '').trim()
  const modelName = String(item?.model_name || '').trim()
  if (!name || name === modelName) return ''
  if (['通用大模型', '轻量模型', '向量嵌入模型'].includes(name)) return ''
  return name
}

/** 后端统一响应信封（BaseResponse）→ 业务数据。 */
function unwrap(response: any) {
  return response?.data?.data ?? response?.data ?? response
}

/**
 * 通用模型列表（`GET /v1/llm-configs?scene=default`）→ chip 候选项。
 *
 * 接口返回的是模型配置载荷（`name` = 显示名称），这里只取选择需要的字段，
 * 与有会话时的 `candidates` 保持同一形状（`model_name` 当主标题、`label` 当别名）。
 */
function preferenceCandidate(item: Record<string, any>) {
  return {
    id: Number(item?.id),
    model_name: String(item?.model_name || ''),
    label: String(item?.name || item?.model_name || ''),
    is_active: Boolean(item?.is_active),
    context_window_k: item?.config?.context_window_k ?? item?.context_window_k ?? null,
  }
}

/**
 * 把用户偏好 + 候选池折成 chip 载荷。
 *
 * 解析链与后端一致：我的默认模型 →（未设置 / 指向的模型已不可用）平台默认；
 * `model_config_id` 与有会话时的"绑定 id"同义（null = 跟随平台默认那条），
 * 这样 `isCurrent` / `handleCandidateClick` 两种模式可以共用。
 */
function buildPreferencePayload(
  preference: Record<string, any>,
  candidates: Record<string, any>[],
) {
  const platformDefault = candidates.find(item => item.is_active) || null
  const rawId = preference?.model_config_id
  // `missing`：偏好指向的模型已被删 / 不再是通用场景，后端已回落到平台默认
  const preferredId = (rawId === null || rawId === undefined || preference?.missing)
    ? null
    : Number(rawId)
  const preferred = preferredId === null
    ? null
    : (candidates.find(item => item.id === preferredId) || null)
  const effective = preferred || platformDefault
  return {
    model_config_id: preferred ? preferredId : null,
    model_name: String(preference?.model_name || effective?.model_name || ''),
    model_label: String(preference?.model_label || effective?.label || ''),
    platform_default_model_id: platformDefault ? platformDefault.id : null,
    can_switch: true,
    // 「设为平台默认」是平台级写入，用户级偏好接口不返回这个权限
    can_promote: false,
    candidates,
    source: preferred ? 'user_default' : 'platform_default',
  }
}

/** 无会话：读"我的默认模型" + 通用模型候选池，组装成与有会话时同构的载荷。 */
async function loadPreferencePayload() {
  const params = currentProjectId.value ? { project_id: currentProjectId.value } : {}
  const preference = unwrap(await aiRuntime.getModelPreference(params)) || {}
  if (preference?.platform_managed) {
    payload.value = preference
    return
  }
  const listRaw = await aiRuntime.listLlmConfigs({ scene: 'default' })
  const list = unwrap(listRaw)
  payload.value = buildPreferencePayload(
    preference,
    (Array.isArray(list) ? list : []).map(preferenceCandidate),
  )
}

async function load() {
  loading.value = true
  try {
    // 本机草稿会话（draft_…）在后端不存在：读会话绑定必然 404，退回用户级默认偏好读数。
    if (usesConversationBinding.value) {
      payload.value = unwrap(await aiRuntime.getConversationModel(props.conversationId))
    } else {
      await loadPreferencePayload()
    }
  } catch {
    // Preserve platform-managed state on transient refresh failure instead of
    // flipping back to standalone controls.
    if (payload.value?.platform_managed) {
      payload.value = {
        ...payload.value,
        status_reason: 'runtime_unreachable',
        model_name: '',
        model_label: '',
        can_switch: false,
      }
    } else {
      payload.value = null
    }
  } finally {
    loading.value = false
  }
}

function loadIfNeeded() {
  if (!loading.value && (!payload.value || isPlatformManaged.value)) void load()
}

/**
 * 融合模式下模型归平台管理：把「大模型配置」交给平台打开，避免用户在这里改一份
 * 会被平台覆盖的副本。消息通道与 datagov:chat-open 相同，由面板中继到平台路由。
 */
function openPlatformModelConfig() {
  const embed = typeof window === 'undefined' ? null : window.__DATAGOV_EMBED_CONTEXT__
  const platformOrigin = embed?.origin
    || (window.location.port === '15175' ? window.location.origin.replace(':15175', ':3000') : '')
  const target = platformOrigin + '/#/settings/model-config'
  // 沙箱 iframe 不能直接改顶层地址：交给面板中继（它在本页面运行、可导航）。
  try {
    const previewToken = new URLSearchParams(window.location.search).get('datagovPreviewReady')
    if (previewToken && window.parent && window.parent !== window) {
      window.parent.postMessage({ type: 'datagov:open-route', path: '/settings/model-config', token: previewToken }, window.location.origin)
      return true
    }
  } catch { /* 继续尝试直接导航 */ }
  // 同源部署（生产）：直接带平台路由过去，用户回到模型设置页。
  try {
    if (window.top && window.top.location.origin === window.location.origin) {
      window.top.location.hash = '#/settings/model-config'
      return true
    }
  } catch { /* 跨域时继续尝试新标签 */ }
  // 预览跨域场景：浏览器可能同时拦住顶层导航与弹窗，明确告知去哪里配置，而不是静默失败。
  try {
    if (platformOrigin && window.open(target, '_blank', 'noopener')) return true
  } catch { /* 落到提示 */ }
  message.info(i18nT('模型由平台统一管理：请在平台「设置 → 模型配置」中维护'))
  return false
}

function openLlmConfig() {
  layoutStore.openPanel('platform.llm')
  layoutStore.toggleRight(true)
}

function handleOpenPlatformConfig() {
  closeMenu()
  openPlatformModelConfig()
}

/** 有会话：切换本会话使用的模型（下一轮生效）。 */
async function selectConversationModel(modelConfigId: number | null) {
  payload.value = unwrap(await aiRuntime.setConversationModel(props.conversationId, {
    model_config_id: modelConfigId,
  }))
  message.success(i18nT('已切换本会话模型，下一轮生效'))
}

/** 无会话：设置 / 清空"我的默认模型"（用户级偏好，只影响自己）。 */
async function selectDefaultModel(modelConfigId: number | null) {
  const next = unwrap(await aiRuntime.setModelPreference({ model_config_id: modelConfigId }))
  // 只更新这次写入影响的字段：候选池与"平台默认那条"沿用已加载的载荷
  const merged = buildPreferencePayload(next || {}, payload.value?.candidates || [])
  payload.value = { ...(payload.value || {}), ...merged }
  message.success(
    modelConfigId === null
      ? i18nT('已恢复跟随平台默认')
      : i18nT('已设为你的默认模型'),
  )
}

async function selectModel(modelConfigId: number | null) {
  if (saving.value) return
  // 草稿会话（还没发第一句）走用户级默认：会话接口对它必然 404，
  // 以前会静默失败、chip 不动（真机 2026-10-13）。
  if (!usesConversationBinding.value) {
    saving.value = true
    try {
      await selectDefaultModel(modelConfigId)
    } catch (error: any) {
      // 拦截器已统一提示，这里不重复弹（2026-10-08 去重口径）
      console.warn(i18nT('设置默认模型失败'), error)
    } finally {
      saving.value = false
    }
    return
  }
  if (!props.conversationId) return
  saving.value = true
  try {
    await selectConversationModel(modelConfigId)
  } catch (error: any) {
    console.warn(i18nT('切换模型失败'), error)
  } finally {
    saving.value = false
  }
}

/** 关掉下拉并清掉搜索词（下次打开是完整列表，不用先手动清空）。 */
function closeMenu() {
  menuOpen.value = false
  candidateQuery.value = ''
}

/**
 * 点某条模型。
 *
 * **选中"平台默认"那条 = 恢复跟随默认**（有会话解绑本会话、无会话清空我的默认，
 * 都是 `model_config_id=null`）：2026-10-08 用户指出原来的「跟随平台默认」并列选项
 * 像个模型、容易误读，于是合并成同一动作 —— 界面上少一个概念，能力不变。
 */
async function handleCandidateClick(item: Record<string, any>) {
  const id = Number(item?.id)
  if (!Number.isFinite(id)) return
  // 无会话（新建对话前）：「平台默认那条」= 恢复跟随平台默认（清空我的默认）。
  // 有会话时一律按「绑定该条」处理：若用户已设置「我的默认」，点平台默认行走解绑
  // 会让实际生效回到我的默认，用户点的行与底部 chip 显示不一致（2026-11-01 真机）。
  if (!usesConversationBinding.value && Boolean(item?.is_active)) {
    closeMenu()
    if (boundId.value === null) return
    await selectModel(null)
    return
  }
  closeMenu()
  if (id === effectiveId.value) return
  await selectModel(id)
}

/** 把当前绑定设为平台默认（后端 `can_promote` 已判定权限，这里才有入口）。 */
async function handlePromote() {
  if (boundId.value === null) return
  promoting.value = true
  try {
    await aiRuntime.setDefaultLlmConfig(boundId.value)
    message.success(i18nT('已设为平台默认模型'))
    await load()
  } catch (error: any) {
    console.warn(i18nT('设置平台默认失败'), error)
  } finally {
    promoting.value = false
  }
}

/** 打开右栏「大模型配置」标签。 */
function handleOpenConfig() {
  closeMenu()
  openLlmConfig()
}

watch(
  [() => props.conversationId, currentProjectId],
  () => { payload.value = null; void load() },
  { immediate: true },
)
</script>

<style scoped>
.composer-model-controls { display: inline-flex; align-items: center; gap: 4px; }
.composer-model-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  /* 用户 2026-10-09：190px 太宽（会随模型名一路撑开，把底部这一行挤得很宽）。
     收到 **124px** = 内边距 16 + 模型名 96（deepseek-v4-pro 在 12.5px 下的实测宽）+ 间隙 2 + 箭头 8 + 描边 2，
     刚好放下当前名字且不留余量；以后出现更长的模型名走省略号（完整名字在 hover 提示与下拉里）。 */
  max-width: 124px;
  padding: 3px 8px;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: #667085;
  cursor: pointer;
  font-size: 11px;
  line-height: 16px;
}
.composer-model-chip:hover { background: #f2f4f7; color: #344054; }
.composer-model-chip.readonly { cursor: default; }
.composer-model-chip-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
/* 只做"可点"的暗示，不抢文字（2026-10-08 用户要求 chip 只显示当前模型） */
.composer-model-chevron { color: #98a2b3; font-size: 9px; line-height: 1; }
.composer-model-check {
  flex: 0 0 12px;
  color: #4f46e5;
  font-size: 11px;
}
.composer-model-option {
  min-width: 0;
  overflow: hidden;
  color: #344054;
  text-overflow: ellipsis;
  white-space: nowrap;
}
/* 主标题：模型标识（deepseek-v4-pro） */
.composer-model-name {
  min-width: 0;
  overflow: hidden;
  color: #344054;
  text-overflow: ellipsis;
  white-space: nowrap;
}
/* 次要说明：配置名（只在它比模型名多带信息时出现） */
.composer-model-alias {
  flex: 0 1 auto;
  min-width: 0;
  margin-left: 6px;
  overflow: hidden;
  color: #98a2b3;
  font-size: 10px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.composer-model-option-note { margin-left: auto; color: #98a2b3; font-size: 10px; }
/* 当前在用：加粗 + 淡蓝底，一眼能看出"现在就是它" */
.composer-model-item.is-current { background: #f5f8ff; }
.composer-model-item.is-current .composer-model-name { color: #4338ca; font-weight: 600; }
.composer-model-tag {
  flex: 0 0 auto;
  margin-left: 6px;
  padding: 1px 6px;
  border-radius: 999px;
  background: #eef2f7;
  color: #64748b;
  font-size: 10px;
  line-height: 15px;
}
/* 自定义 overlay：圆角卡片 + 限高内滚动。
   用户 2026-10-10：原来是**固定 260px** —— 实测单条模型那一行只用掉 133px（勾 14 + 模型名 92 + 1000K 27），
   右侧 46% 全是空白，"有点过于宽"。改成**按内容收缩 + 上下限**：
   `max-content` 让面板贴着最长那一行走（本部署 ≈161px），最长一行也不会超过 240px（再长由模型名自己省略号）。 */
.composer-model-menu {
  width: max-content;
  min-width: 168px;
  max-width: 240px;
  padding: 6px;
  border-radius: 10px;
  background: #fff;
  box-shadow: 0 6px 18px rgba(15, 23, 42, 0.12);
}
/* 有搜索框时（候选 > 4）必须给**确定宽度**：a-input 是 width:100%，在 max-content 容器里会塌掉。 */
.composer-model-menu.has-search { width: 200px; }
.composer-model-search-wrap { padding: 2px 2px 6px; }
.composer-model-list { max-height: 260px; overflow-y: auto; }
.composer-model-item {
  display: flex;
  align-items: center;
  gap: 2px;
  width: 100%;
  padding: 6px 8px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  cursor: pointer;
  font-size: 12px;
  line-height: 18px;
  text-align: left;
}
.composer-model-item:hover { background: #f2f4f7; }
.composer-model-item:disabled { color: #98a2b3; cursor: default; }
.composer-model-item + .composer-model-item { margin-top: 1px; }
.composer-model-empty { margin: 6px 8px; color: #98a2b3; font-size: 11px; }
.composer-model-divider { height: 1px; margin: 4px 0; background: #eef2f7; }
.composer-model-readonly { display: grid; gap: 4px; padding: 8px 10px; max-width: 280px; font-size: 12px; color: #344054; }
.composer-model-readonly small { color: #98a2b3; font-size: 11px; }
</style>

<style scoped>
/* 用户 2026-09-30：勾选标记改为图标后的对齐与配色（原来是文字 ✓，基线/字重不稳）。
   注意：AntDV 图标是 `<span class="anticon"><svg/></span>`，**不要对 span 设 display:none**（会把图标一起藏掉）。 */
.composer-model-check {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 14px;
  min-width: 14px;
  color: #4f46e5;
  font-size: 12px;
}
</style>


<style scoped>
/* 用户 2026-09-30：模型 chip 的箭头 —— 由实心三角 `▾` 改为**空心线条箭头**（stroke-only SVG chevron，DSH 风格）。
   这里只补对齐与展开态旋转；颜色沿用父级（`currentColor`），不额外加重。 */
.composer-model-chevron {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: #98a2b3;
  transition: transform .16s ease;
}
.composer-model-chevron.is-open { transform: rotate(180deg); }
/* 用户 2026-10-09：箭头 10→8px（占位省 2px；stroke-width 2 在 8px 下仍然清晰） */
.composer-model-chevron svg { display: block; width: 8px; height: 8px; }
</style>

<style scoped>
/* 用户 2026-10-09：**模型选择器并入同一套灰色 token**（原来透明底、无边框、只有 22px 高，
   与左边"添加/技能/引用资源"不一致）。 */
.composer-model-chip {
  height: 28px;
  min-height: 28px;
  /* 用户 2026-10-09：横向内边距 10→8、与箭头的间隙 4→2、箭头 10→8px（见下方 chevron 规则）——
     模型名 96px 是宽度大头，这三处是唯一能省又不丢信息的地方（132px → 124px）。 */
  padding: 0 8px;
  display: inline-flex;
  align-items: center;
  gap: 2px;
  background: #f1f5f9;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  color: #475569;
  font-size: 12.5px;
  font-weight: 500;
  box-shadow: none;
  transition: background-color .14s ease, border-color .14s ease, color .14s ease;
}
.composer-model-chip:hover {
  background: #e2e8f0;
  border-color: #cbd5e1;
  color: #334155;
}
.composer-model-chip * {
  color: inherit;
}
</style>

<style scoped>
/* 用户 2026-10-09（第二轮）：模型选择器同步变浅，与左排保持同一套灰。 */
.composer-model-chip {
  background: #f8fafc;
  border-color: #eef2f7;
  color: #64748b;
}
.composer-model-chip:hover {
  background: #f1f5f9;
  border-color: #e2e8f0;
  color: #475569;
}
</style>
