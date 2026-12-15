<script setup lang="ts">
/**
 * 安全与合规面板（三员管理 / 等保相关）—— 用户 2026-09-30。
 *
 * 用户要求："这些三员+等保的东西需要支持配置，用户可以打开，也可以关闭，不要弄成系统本身就只能这样。"
 * 所以这里做的全是**开关**：
 * - 所有开关**默认关闭**，未启用时平台行为与以前完全一致；
 * - 每个能力各自独立开关（三员分立 / 口令强度 / 登录失败锁定 / 会话超时）；
 * - 顶部提供「全部恢复默认（关闭）」，一键回到未启用状态。
 */
import { computed, onMounted, ref } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import { t } from '@/i18n'

const loading = ref(false)
const saving = ref(false)

const DEFAULT_POLICY = {
  three_admin_mode: false,
  password_policy_enabled: false,
  password_min_length: 8,
  password_require_mixed: true,
  login_lockout_enabled: false,
  login_max_attempts: 5,
  login_lockout_minutes: 15,
  session_timeout_enabled: false,
  session_idle_minutes: 30,
  audit_append_only: true,
}

const policy = ref({ ...DEFAULT_POLICY })

const threeAdminOn = computed(() => Boolean(policy.value.three_admin_mode))

function applyPolicy(data: any) {
  policy.value = { ...DEFAULT_POLICY, ...(data || {}) }
}

async function load() {
  loading.value = true
  try {
    const res: any = await api.securityPolicy.get()
    applyPolicy(res?.data?.policy || res?.policy)
  } catch {
    applyPolicy(null)
  } finally {
    loading.value = false
  }
}

async function save() {
  saving.value = true
  try {
    const res: any = await api.securityPolicy.update({ ...policy.value })
    applyPolicy(res?.data?.policy || res?.policy)
    message.success(t('安全与合规策略已保存'))
  } catch (error: any) {
    message.error(error?.message || t('保存失败，请稍后重试'))
  } finally {
    saving.value = false
  }
}

/** 一键回到"未启用"状态：所有开关关闭（口令长度等阈值保留默认值，便于下次再开）。 */
async function resetToDefault() {
  policy.value = { ...DEFAULT_POLICY }
  await save()
}

onMounted(load)
</script>

<template>
  <div class="security-panel">
    <div class="panel-intro">
      <h3 class="intro-title">{{ t('安全与合规') }}</h3>
      <p class="intro-text">
        {{ t('以下能力全部为可选项，默认关闭。未启用时平台行为与以前一致；随时可以关回原状。') }}
      </p>
    </div>

    <a-spin :spinning="loading">
      <!-- 三员分立 -->
      <section
        class="policy-card"
        :class="{ 'is-on': threeAdminOn }"
      >
        <header class="policy-head">
          <div class="policy-copy">
            <span class="policy-title">{{ t('三员分立') }}</span>
            <span class="policy-note">{{ t('开启后：审计日志只归审计管理员；系统管理员与安全管理员不得查看审计。') }}</span>
          </div>
          <a-switch v-model:checked="policy.three_admin_mode" />
        </header>
        <p class="policy-hint">
          {{ t('需要配合角色：先在「组织与权限」把人员分配到系统管理员 / 安全管理员 / 审计管理员。关闭本开关即恢复原行为。') }}
        </p>
      </section>

      <!-- 口令强度 -->
      <section
        class="policy-card"
        :class="{ 'is-on': policy.password_policy_enabled }"
      >
        <header class="policy-head">
          <div class="policy-copy">
            <span class="policy-title">{{ t('口令强度') }}</span>
            <span class="policy-note">{{ t('设置与重置口令时校验长度与字符种类（等保「身份鉴别」）。') }}</span>
          </div>
          <a-switch v-model:checked="policy.password_policy_enabled" />
        </header>
        <div
          class="policy-body"
          :class="{ 'is-disabled': !policy.password_policy_enabled }"
        >
          <label class="field">
            <span class="field-label">{{ t('最小长度') }}</span>
            <a-input-number
              v-model:value="policy.password_min_length"
              :min="6"
              :max="64"
              :disabled="!policy.password_policy_enabled"
              size="small"
            />
          </label>
          <label class="field">
            <span class="field-label">{{ t('需含字母与数字') }}</span>
            <a-switch
              v-model:checked="policy.password_require_mixed"
              :disabled="!policy.password_policy_enabled"
              size="small"
            />
          </label>
        </div>
      </section>

      <!-- 登录失败锁定 -->
      <section
        class="policy-card"
        :class="{ 'is-on': policy.login_lockout_enabled }"
      >
        <header class="policy-head">
          <div class="policy-copy">
            <span class="policy-title">{{ t('登录失败锁定') }}</span>
            <span class="policy-note">{{ t('连续登录失败达到阈值后锁定账号一段时间（等保「身份鉴别」）。') }}</span>
          </div>
          <a-switch v-model:checked="policy.login_lockout_enabled" />
        </header>
        <div
          class="policy-body"
          :class="{ 'is-disabled': !policy.login_lockout_enabled }"
        >
          <label class="field">
            <span class="field-label">{{ t('失败次数阈值') }}</span>
            <a-input-number
              v-model:value="policy.login_max_attempts"
              :min="1"
              :max="50"
              :disabled="!policy.login_lockout_enabled"
              size="small"
            />
          </label>
          <label class="field">
            <span class="field-label">{{ t('锁定时长（分钟）') }}</span>
            <a-input-number
              v-model:value="policy.login_lockout_minutes"
              :min="1"
              :max="1440"
              :disabled="!policy.login_lockout_enabled"
              size="small"
            />
          </label>
        </div>
      </section>

      <!-- 会话超时 -->
      <section
        class="policy-card"
        :class="{ 'is-on': policy.session_timeout_enabled }"
      >
        <header class="policy-head">
          <div class="policy-copy">
            <span class="policy-title">{{ t('会话空闲超时') }}</span>
            <span class="policy-note">{{ t('空闲超过设定时长需要重新登录（等保「身份鉴别」）。') }}</span>
          </div>
          <a-switch v-model:checked="policy.session_timeout_enabled" />
        </header>
        <div
          class="policy-body"
          :class="{ 'is-disabled': !policy.session_timeout_enabled }"
        >
          <label class="field">
            <span class="field-label">{{ t('空闲时长（分钟）') }}</span>
            <a-input-number
              v-model:value="policy.session_idle_minutes"
              :min="1"
              :max="1440"
              :disabled="!policy.session_timeout_enabled"
              size="small"
            />
          </label>
        </div>
      </section>

      <!-- 审计只追加 -->
      <section
        class="policy-card"
        :class="{ 'is-on': policy.audit_append_only }"
      >
        <header class="policy-head">
          <div class="policy-copy">
            <span class="policy-title">{{ t('审计日志只追加') }}</span>
            <span class="policy-note">{{ t('审计记录只能新增、不能修改或删除（等保「安全审计」，建议保持开启）。') }}</span>
          </div>
          <a-switch v-model:checked="policy.audit_append_only" />
        </header>
      </section>

      <footer class="panel-actions">
        <a-button @click="resetToDefault">
          {{ t('全部恢复默认（关闭）') }}
        </a-button>
        <a-button
          type="primary"
          :loading="saving"
          @click="save"
        >
          {{ t('保存') }}
        </a-button>
      </footer>
    </a-spin>
  </div>
</template>

<style scoped>
/* 极简卡片式：每项能力一张卡，卡片自身表达"开/关"，不用左侧竖条（平台规范）。 */
.security-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  /* 用户 2026-09-30：本面板**直接挂在右栏**（不像其它分区经过 SystemSettings 宿主、自带 24px 内边距），
     此前四周都是 0。这里补齐内边距：左右 24px 与平台口径一致，上方 16px（紧邻 TAB）、下方 24px。 */
  padding: 14px 16px 12px;
  flex: 1 1 auto;
  width: 100%;
  min-width: 0;
  overflow-y: auto;
}

.panel-intro { padding: 2px 2px 0; }
.intro-title { margin: 0 0 4px; font-size: 15px; font-weight: 650; color: #0f172a; }
.intro-text { margin: 0; font-size: 12.5px; line-height: 19px; color: #64748b; }

.policy-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
  transition: border-color .16s ease, background-color .16s ease;
}
.policy-card.is-on { border-color: var(--color-accent-border, #c7d2fe); background: #fbfcff; }

.policy-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.policy-copy { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.policy-title { font-size: 13.5px; font-weight: 600; color: #0f172a; }
.policy-note { font-size: 12px; line-height: 18px; color: #64748b; }
.policy-hint { margin: 0; font-size: 11.5px; line-height: 17px; color: #94a3b8; }

.policy-body { display: flex; align-items: center; gap: 18px; flex-wrap: wrap; }
.policy-body.is-disabled { opacity: .55; }
.field { display: inline-flex; align-items: center; gap: 8px; }
.field-label { font-size: 12px; color: #475569; }

.panel-actions { display: flex; justify-content: flex-end; gap: 8px; padding-top: 2px; }
</style>

<style scoped>
/* 用户 2026-09-30：卡片之间没有上下间距 —— 根因是 5 张 `.policy-card` 实际挂在 **a-spin 的容器**里
   （`.ant-spin-nested-loading > .ant-spin-container`，实测 display:block / gap:normal），
   而 `gap: 12px` 加在了外层 `.security-panel` 上，只作用于「标题 ↔ spin 块」。
   这里把间距加到**真正的父级**上（scoped 需要 :deep() 才能穿透到子组件内部元素）。 */
.security-panel :deep(.ant-spin-nested-loading),
.security-panel :deep(.ant-spin-container) {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
/* spin 包裹层不要自己撑出多余高度（否则底部留白/滚动条会怪） */
.security-panel :deep(.ant-spin-nested-loading) { min-height: 0; }
</style>

