<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import { formatAppDateTime, parseAppTimestamp } from '@/utils/time.js'
import { t } from '@/i18n'

const loading = ref(false)
const saving = ref(false)
const invitations = ref([])
const departmentTree = ref([])
const form = reactive({
  department_id: null,
  max_uses: 50,
  expires_days: 7,
})

const origin = computed(() => window.location.origin)
const departmentTreeData = computed(() => buildDepartmentTree(departmentTree.value))

function buildRegisterLink(token) {
  return `${origin.value}/register?invite=${encodeURIComponent(token)}`
}

function buildDepartmentTree(nodes = [], parentPath = '') {
  return (nodes || []).map((node) => {
    const title = node.name || node.title || t('未命名组织')
    const path = parentPath ? `${parentPath} / ${title}` : title
    return {
      title,
      value: node.id,
      key: node.id,
      searchText: path,
      children: buildDepartmentTree(node.children || [], path),
    }
  })
}

function formatDate(value) {
  return value ? formatAppDateTime(value) : '-'
}

function selectedDepartmentName() {
  const targetId = form.department_id
  if (!targetId) return t('平台')
  const walk = (nodes = []) => {
    for (const node of nodes || []) {
      if (node.id === targetId || String(node.id) === String(targetId)) {
        return node.name || node.title || t('组织')
      }
      const child = walk(node.children || [])
      if (child) return child
    }
    return ''
  }
  return walk(departmentTree.value) || t('平台')
}

function buildInvitationName() {
  const now = new Date()
  const month = String(now.getMonth() + 1).padStart(2, '0')
  const day = String(now.getDate()).padStart(2, '0')
  const hour = String(now.getHours()).padStart(2, '0')
  const minute = String(now.getMinutes()).padStart(2, '0')
  return t('{0}注册邀请 {1}-{2} {3}:{4}', [selectedDepartmentName(), month, day, hour, minute])
}

function statusText(invitation) {
  if (!invitation.is_active) return t('已停用')
  if (parseAppTimestamp(invitation.expires_at, NaN) <= Date.now()) return t('已过期')
  if (invitation.remaining_uses <= 0) return t('已满员')
  return t('可注册')
}

function canCopy(invitation) {
  return Boolean(invitation.token && (invitation.copy_available ?? (
    invitation.is_active
    && Number(invitation.remaining_uses || 0) > 0
    && parseAppTimestamp(invitation.expires_at, NaN) > Date.now()
  )))
}

async function loadData() {
  loading.value = true
  try {
    const [inviteList, deptTree] = await Promise.all([
      api.trainingInvitations.list(),
      api.departments.getTree(),
    ])
    invitations.value = inviteList || []
    departmentTree.value = deptTree || []
  } finally {
    loading.value = false
  }
}

async function createInvitation() {
  saving.value = true
  try {
    const expiresAt = new Date(Date.now() + Number(form.expires_days || 7) * 24 * 60 * 60 * 1000)
    const created = await api.trainingInvitations.create({
      name: buildInvitationName(),
      department_id: form.department_id || null,
      max_uses: Number(form.max_uses || 50),
      expires_at: expiresAt.toISOString(),
    })
    invitations.value = [created, ...invitations.value]
    await navigator.clipboard?.writeText(buildRegisterLink(created.token)).catch(() => {})
    message.success(t('邀请链接已创建，可复制给需要注册的用户'))
  } catch (error) {
    message.error(error?.message || t('创建邀请失败'))
  } finally {
    saving.value = false
  }
}

async function copyLink(invitation) {
  if (!canCopy(invitation)) {
    message.warning(t('该邀请已停用、过期或达到人数上限，不能复制链接'))
    return
  }
  try {
    await navigator.clipboard.writeText(buildRegisterLink(invitation.token))
    message.success(t('注册链接已复制'))
  } catch (error) {
    message.error(error?.message || t('复制链接失败'))
  }
}

async function toggleInvitation(invitation) {
  const nextActive = !invitation.is_active
  try {
    const updated = await api.trainingInvitations.update(invitation.id, { is_active: nextActive })
    invitations.value = invitations.value.map(item => item.id === updated.id ? updated : item)
    message.success(nextActive ? t('邀请已启用') : t('邀请已停用'))
  } catch (error) {
    message.error(error?.message || t('操作失败'))
  }
}

onMounted(loadData)
</script>

<template>
  <div class="training-invite-panel">
    <header class="invite-header">
      <div>
        <!-- 用户 2026-09-30：标题层级收敛 —— 原来"小字眉标 + 一长句当标题"，
             现在 h2 就是页面名，长句降为说明文字。 -->
        <h2>{{ $t('邀请用户') }}</h2>
        <p>{{ $t('设置加入组织、可注册人数和有效期后生成链接。用户注册后成为平台普通用户，可创建项目或参与已有治理工作。') }}</p>
      </div>
    </header>

    <section class="invite-create">
      <div class="create-fields">
        <label>
          <span>{{ $t('加入组织') }}</span>
          <a-tree-select
            v-model:value="form.department_id"
            allow-clear
            show-search
            tree-default-expand-all
            tree-node-filter-prop="searchText"
            :placeholder="$t('选择注册后加入的组织')"
            :tree-data="departmentTreeData"
          />
        </label>
        <label>
          <span>{{ $t('可注册人数') }}</span>
          <input
            v-model.number="form.max_uses"
            type="number"
            min="1"
            max="1000"
          >
        </label>
        <label>
          <span>{{ $t('有效天数') }}</span>
          <input
            v-model.number="form.expires_days"
            type="number"
            min="1"
            max="90"
          >
        </label>
      </div>
      <!-- 用户 2026-09-30：生成按钮从"有效天数右侧"挪到表单的**独立动作行**（原来看起来像有效天数的附属）。 -->
      <div class="create-actions">
        <button
          class="primary-action"
          :disabled="saving"
          @click="createInvitation"
        >
          {{ saving ? $t('正在创建...') : $t('生成邀请链接') }}
        </button>
        <span class="create-hint">{{ $t('生成后可在下方邀请记录里复制链接') }}</span>
      </div>
    </section>

    <section class="invite-list">
      <div class="list-head">
        <strong>{{ $t('邀请记录') }}</strong>
        <button @click="loadData"> {{ $t('刷新') }} </button>
      </div>
      <div
        v-if="loading"
        class="empty"
      > {{ $t('正在加载...') }} </div>
      <div
        v-else-if="!invitations.length"
        class="empty"
      > {{ $t('暂无邀请。创建后复制链接发给需要注册的用户即可。') }} </div>
      <article
        v-for="item in invitations"
        v-else
        :key="item.id"
        class="invite-card"
      >
        <div class="invite-main">
          <div>
            <strong>{{ item.name }}</strong>
            <span>{{ item.department_name || $t('未绑定组织') }}</span>
          </div>
          <em :class="{ off: !canCopy(item) }">{{ statusText(item) }}</em>
        </div>
        <div class="invite-meta">
          <span>{{ $t('\u007b0\u007d / \u007b1\u007d 人', [item.used_count, item.max_uses]) }}</span>
          <span>{{ $t('到期：\u007b0\u007d', [formatDate(item.expires_at)]) }}</span>
        </div>
        <div class="invite-actions">
          <button
            :disabled="!canCopy(item)"
            @click="copyLink(item)"
          > {{ $t('复制链接') }} </button>
          <button @click="toggleInvitation(item)">
            {{ item.is_active ? $t('停用') : $t('启用') }}
          </button>
        </div>
      </article>
    </section>
  </div>
</template>

<style scoped>
.training-invite-panel {
  display: grid;
  gap: 18px;
  padding: 20px 24px 24px;
  background: #fff;
}

.invite-create,
.invite-list {
  background: #fff;
}

.invite-header {
  padding: 2px 0 10px;
  border-bottom: 1px solid #eef2f7;
}

.eyebrow {
  color: #2563eb;
  font-size: 13px;
  font-weight: 700;
}

.invite-header h2 {
  margin: 8px 0 6px;
  color: #0f172a;
  font-size: 22px;
  line-height: 1.35;
}

.invite-header p {
  max-width: 760px;
  margin: 0;
  color: #64748b;
  font-size: 13px;
  line-height: 22px;
}

.invite-create {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 16px;
  align-items: end;
  padding: 16px;
  border-radius: 14px;
  background: #f8fbff;
  box-shadow: inset 0 0 0 1px rgba(148, 163, 184, .18);
}

.create-fields {
  display: grid;
  grid-template-columns: minmax(260px, 1fr) 140px 140px;
  gap: 12px;
  align-items: end;
}

.create-fields label {
  min-width: 0;
  display: grid;
  gap: 6px;
}

.create-fields span {
  color: #334155;
  font-size: 13px;
  font-weight: 700;
}

.create-fields input {
  height: 34px;
  padding: 0 10px;
  border: 1px solid #dbe3ef;
  border-radius: 8px;
  outline: none;
}

.create-fields :deep(.ant-select-selector) {
  min-height: 34px;
  border-radius: 8px !important;
}

.primary-action,
.list-head button,
.invite-actions button {
  justify-self: start;
  height: 34px;
  padding: 0 13px;
  border: 1px solid #dbe3ef;
  border-radius: 8px;
  background: #fff;
  color: #334155;
  cursor: pointer;
  font-size: 13px;
  font-weight: 700;
}

.primary-action {
  border-color: #2563eb;
  background: #2563eb;
  color: #fff;
  white-space: nowrap;
}

.primary-action:disabled,
.invite-actions button:disabled {
  cursor: not-allowed;
  opacity: .55;
}

.invite-list {
  display: grid;
  gap: 10px;
  padding: 0;
}

.list-head,
.invite-main,
.invite-meta,
.invite-actions {
  display: flex;
  align-items: center;
}

.list-head {
  justify-content: space-between;
}

.list-head strong {
  color: #0f172a;
  font-size: 15px;
}

.invite-card {
  display: grid;
  gap: 10px;
  padding: 16px;
  border: 1px solid rgba(226, 232, 240, .9);
  border-radius: 14px;
  background: #fff;
  box-shadow: 0 12px 28px rgba(15, 23, 42, .04);
}

.invite-main {
  justify-content: space-between;
  gap: 12px;
}

.invite-main div {
  min-width: 0;
  display: grid;
  gap: 3px;
}

.invite-main strong {
  color: #0f172a;
  font-size: 15px;
}

.invite-main span,
.invite-meta {
  color: #64748b;
  font-size: 12px;
}

.invite-main em {
  flex: 0 0 auto;
  padding: 4px 8px;
  border-radius: 999px;
  background: #dcfce7;
  color: #166534;
  font-style: normal;
  font-size: 12px;
  font-weight: 700;
}

.invite-main em.off {
  background: #f1f5f9;
  color: #64748b;
}

.invite-meta {
  gap: 14px;
}

.invite-actions {
  gap: 8px;
}

.empty {
  padding: 22px;
  border: 1px dashed rgba(148, 163, 184, .55);
  border-radius: 14px;
  color: #64748b;
  text-align: center;
  background: #fbfdff;
}

@media (max-width: 980px) {
  .invite-create {
    grid-template-columns: 1fr;
  }

  .create-fields {
    grid-template-columns: 1fr;
  }
}
</style>

<style scoped>
/* 用户 2026-09-30：本组件原来只在"整页系统设置"里用，现在作为**右栏标签**（~720px）独立打开，
   实测整体宽 766px > 右栏 720px（横向溢出）。按平台既有做法收敛：
   根节点占满 flex 主轴并允许收缩；创建表单等在窄栏里收成单列，不撑破右侧面板。 */
.training-invite-panel {
  flex: 1 1 auto;
  width: 100%;
  min-width: 0;
  max-width: 100%;
  overflow-x: hidden;
}
.training-invite-panel .create-fields,
.training-invite-panel .invite-list,
.training-invite-panel .invite-card {
  min-width: 0;
  max-width: 100%;
  grid-template-columns: 1fr;
}
</style>

<style scoped>
/* 用户 2026-09-30（站在用户视角优化 + 右栏 720px 适配）：
   原样是"整页设计"，塞进右栏后三处观感异常：
   ① 标题下大片空白（创建卡有 min-height 且内容被顶到底部）；
   ② 「生成邀请链接」飘在"有效天数"那一行右侧，看起来像它的附属；
   ③ 标题层级不清晰（小字眉标 + 一长句当标题）。
   现在收敛为：清晰标题 → 表单卡（字段纵向堆叠、动作独占一行）→ 邀请记录列表。 */
.training-invite-panel {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.training-invite-panel .eyebrow { display: none; }   /* 眉标与页面标题重复 */
.training-invite-panel .invite-header { padding: 0; }
.training-invite-panel .invite-header h2 {
  margin: 0 0 6px;
  font-size: 16px;
  font-weight: 650;
  color: #0f172a;
}
.training-invite-panel .invite-header p {
  margin: 0;
  font-size: 12.5px;
  line-height: 19px;
  color: #64748b;
}
/* 创建区：去掉把内容顶到底部的大块留白，做成一张正常的表单卡 */
.training-invite-panel .invite-create {
  display: flex;
  flex-direction: column;
  gap: 14px;
  height: auto;
  min-height: 0;
  align-content: start;
  align-items: stretch;
  justify-content: flex-start;
  padding: 16px;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  background: #fff;
}
.training-invite-panel .create-fields {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 0;
}
.training-invite-panel .create-fields label {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.training-invite-panel .create-fields label > span {
  font-size: 12.5px;
  color: #475569;
}
/* 动作行：主按钮靠左独占一行，右侧给一句结果提示 */
.training-invite-panel .create-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.training-invite-panel .create-actions .primary-action {
  align-self: flex-start;
  justify-self: start;
  min-width: 132px;
  height: 34px;
}
.training-invite-panel .create-hint {
  font-size: 12px;
  color: #94a3b8;
}
/* 邀请记录：区头一行 + 卡片列表 */
.training-invite-panel .invite-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 0;
}
.training-invite-panel .list-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.training-invite-panel .invite-card {
  padding: 14px 16px;
  border-radius: 12px;
  border: 1px solid #e2e8f0;
  background: #fff;
}
</style>

<style scoped>
/* 用户 2026-09-30（第六轮，真正的元凶）：该组件原有 `.create-fields { align-items: end }`
   是为**三列网格**做基线对齐用的；我把它改成纵向 flex 后没重置这一项，
   于是每个 label 缩到内容宽（实测 93px）并**靠右**，左侧留出大片空白（截图里的异常）。
   纵向表单要的是"标签整行铺满 + 左对齐"，因此显式重置对齐。 */
.training-invite-panel .create-fields {
  align-items: stretch;
  justify-content: flex-start;
}
.training-invite-panel .create-fields label {
  width: 100%;
  align-items: stretch;
}
.training-invite-panel .create-fields label > span { text-align: left; }
.training-invite-panel .create-fields input,
.training-invite-panel .create-fields :deep(.ant-select) { width: 100%; }
</style>
