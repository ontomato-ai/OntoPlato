<script setup>
import { computed, ref, reactive, onMounted } from 'vue'
import { message } from 'ant-design-vue'
import { useRouter } from 'vue-router'
import { useUserStore } from '@/stores/user'
import api from '@/api'
import { t } from '@/i18n'
import {
  MAX_SECURITY_QUESTIONS,
  MIN_SECURITY_QUESTIONS,
  SECURITY_QUESTION_CODES,
  securityQuestionLabel,
} from '@/utils/securityQuestions'

const router = useRouter()
const userStore = useUserStore()

const profileForm = reactive({
  name: '',
  email: ''
})

const showChangePasswordModal = ref(false)
// 用户 2026-09-30：资料修改也走弹框（与"修改密码"一致）—— 页面只读，改动都在弹框里完成。
const showEditProfileModal = ref(false)
const profileSubmitting = ref(false)
const passwordSubmitting = ref(false)
const passwordForm = reactive({
  oldPassword: '',
  newPassword: '',
  confirmPassword: ''
})

// 用户 2026-10-19：密保问题（无邮件/短信能力下的自助找回密码）
const securityStatus = reactive({
  configured: false,
  codes: [],
  catalog: []
})
const showSecurityQuestionsModal = ref(false)
const securitySubmitting = ref(false)
const securityForm = reactive({
  currentPassword: '',
  questions: []
})
const securityQuestionText = computed(() => (
  securityStatus.configured
    ? t('已设置 {0} 个密保问题', [securityStatus.codes.length])
    : t('未设置（忘记密码时无法自助找回）')
))
const securityQuestionOptions = computed(() => {
  const catalog = Array.isArray(securityStatus.catalog) && securityStatus.catalog.length
    ? securityStatus.catalog
    : SECURITY_QUESTION_CODES.map(code => ({ code }))
  return catalog.map(item => ({
    value: item.code,
    label: securityQuestionLabel(item.code, t),
  }))
})

onMounted(() => {
  if (userStore.userInfo) {
    profileForm.name = userStore.userInfo.name || userStore.userInfo.username || '用户'
    profileForm.email = userStore.userInfo.email || ''
  }
  loadSecurityQuestions()
})

async function loadSecurityQuestions() {
  try {
    const data = await api.auth.getSecurityQuestions()
    securityStatus.configured = !!data?.configured
    securityStatus.codes = Array.isArray(data?.codes) ? data.codes : []
    securityStatus.catalog = Array.isArray(data?.catalog) ? data.catalog : []
  } catch {
    // 失败文案由 request 拦截器统一提示；保持默认未设置状态
  }
}

function securityQuestionOptionsFor(index) {
  const taken = securityForm.questions
    .filter((item, itemIndex) => itemIndex !== index && item.code)
    .map(item => item.code)
  return securityQuestionOptions.value.filter(option => !taken.includes(option.value))
}

function openSecurityQuestionsModal() {
  securityForm.currentPassword = ''
  const configured = Array.isArray(securityStatus.codes) ? securityStatus.codes : []
  const rows = configured.length
    ? configured.map(code => ({ code, answer: '' }))
    : [{ code: '', answer: '' }, { code: '', answer: '' }]
  while (rows.length < MIN_SECURITY_QUESTIONS) rows.push({ code: '', answer: '' })
  securityForm.questions = rows.slice(0, MAX_SECURITY_QUESTIONS)
  showSecurityQuestionsModal.value = true
}

function addSecurityQuestion() {
  if (securityForm.questions.length >= MAX_SECURITY_QUESTIONS) return
  securityForm.questions.push({ code: '', answer: '' })
}

function removeSecurityQuestion(index) {
  if (securityForm.questions.length <= MIN_SECURITY_QUESTIONS) return
  securityForm.questions.splice(index, 1)
}

async function saveSecurityQuestions() {
  if (!securityForm.currentPassword) {
    message.warning(t('请填写当前密码'))
    return
  }
  const questions = securityForm.questions
    .map(item => ({ code: String(item.code || '').trim(), answer: String(item.answer || '').trim() }))
    .filter(item => item.code || item.answer)
  if (questions.length < MIN_SECURITY_QUESTIONS) {
    message.warning(t('请选择至少 2 个问题并填写答案，忘记密码时可凭答案重置。'))
    return
  }
  if (questions.some(item => !item.code || !item.answer)) {
    message.warning(t('请选择密保问题并填写答案'))
    return
  }
  if (new Set(questions.map(item => item.code)).size !== questions.length) {
    message.warning(t('密保问题不能重复'))
    return
  }
  if (questions.some(item => item.answer.length < 2)) {
    message.warning(t('密保答案至少需要 2 个字符'))
    return
  }
  if (securitySubmitting.value) return
  securitySubmitting.value = true
  try {
    const data = await api.auth.updateSecurityQuestions({
      current_password: securityForm.currentPassword,
      questions,
    })
    securityStatus.configured = !!data?.configured
    securityStatus.codes = Array.isArray(data?.codes) ? data.codes : []
    showSecurityQuestionsModal.value = false
    message.success(t('密保问题已保存'))
  } catch {
    // 失败文案（如「当前密码错误」）由 request 拦截器统一提示；保持弹框打开便于重试。
  } finally {
    securitySubmitting.value = false
  }
}

async function saveProfile() {
  const nextName = String(profileForm.name || '').trim()
  if (!nextName) {
    message.warning(t('请输入您的姓名'))
    return
  }
  if (profileSubmitting.value) return
  profileSubmitting.value = true
  try {
    // 2026-10-19 修复：这里原先只改本地表单并弹「已保存」，刷新即丢；
    // 改为真实调用 PUT /v1/auth/me（后端只开放姓名，邮箱/部门仍由 SSO 与管理员维护）。
    await userStore.updateProfile({ full_name: nextName })
    profileForm.name = nextName
    showEditProfileModal.value = false
    message.success(t('基础信息已保存'))
  } catch {
    // 失败文案由 request 拦截器统一提示；保持弹框打开便于重试。
  } finally {
    profileSubmitting.value = false
  }
}

async function changePassword() {
  if (!passwordForm.oldPassword || !passwordForm.newPassword || !passwordForm.confirmPassword) {
    message.warning(t('请填写完整的密码信息'))
    return
  }
  if (passwordForm.newPassword !== passwordForm.confirmPassword) {
    message.error(t('两次输入的新密码不一致'))
    return
  }
  if (passwordForm.newPassword.length < 8) {
    message.error(t('新密码长度不能少于8位'))
    return
  }
  if (passwordSubmitting.value) return
  passwordSubmitting.value = true
  try {
    // 2026-10-19 修复：这里原先只是 setTimeout 弹「密码修改成功」，**从未调用后端接口**，
    // 所以密码实际没变（旧密码仍可登录、新密码登不上）。改为真实调用 /v1/auth/change-password，
    // 原密码校验、口令策略与落库都交给后端。
    await api.auth.changePassword(passwordForm.oldPassword, passwordForm.newPassword)
    showChangePasswordModal.value = false
    passwordForm.oldPassword = ''
    passwordForm.newPassword = ''
    passwordForm.confirmPassword = ''
    // 后端改密会 bump token_version，当前 access/refresh token 立即失效；
    // 主动清本地会话并回登录页，避免下一个请求才 401 被踢。
    userStore.clearSession()
    message.success(t('密码修改成功，请使用新密码重新登录'))
    router.replace({ name: 'login' })
  } catch {
    // 失败文案（如「原密码错误」）由 request 拦截器统一提示；保持弹窗打开便于重试。
  } finally {
    passwordSubmitting.value = false
  }
}
</script>

<template>
  <div class="account-center-page">
    <!-- 用户 2026-09-30（按用户反馈重做）：
         ①**不上下割裂** —— 原来「基础信息 / 安全设置」两张卡各带标题条，视觉被切成两段；现在合成**一张卡**，
           身份、资料、密码共用同一套行样式（左标签 + 右值 + 行尾动作），读下来是一条；
         ②**编辑交互统一** —— 页面**只读展示**，资料与密码的修改**都走弹框**，不再有"页面上直接改"的地方；
         ③标题名改小 —— 右栏 TAB 与用户菜单里由「个人账户中心」改为「账户」。 -->
    <div class="account-card">
      <div class="account-row account-row--identity">
        <div class="account-avatar">
          {{ (userStore.userInfo?.name || userStore.userInfo?.username || 'U')[0] }}
        </div>
        <div class="account-id">
          <span class="account-name">{{ userStore.userInfo?.name || userStore.userInfo?.username || $t('用户') }}</span>
          <span class="account-sub">{{ $t('数据管理部 / 平台研发组') }}</span>
        </div>
      </div>

      <div class="account-row">
        <div class="account-label">{{ $t('姓名') }}</div>
        <div class="account-value">{{ profileForm.name || '—' }}</div>
        <a-button
          class="account-action"
          @click="showEditProfileModal = true"
        > {{ $t('编辑资料') }} </a-button>
      </div>

      <div class="account-row">
        <div class="account-label">{{ $t('企业邮箱') }}</div>
        <div class="account-value">{{ profileForm.email || '—' }}</div>
      </div>

      <div class="account-row">
        <div class="account-label">{{ $t('所属部门') }}</div>
        <div class="account-value">{{ $t('数据管理部 / 平台研发组') }}</div>
      </div>

      <div class="account-row">
        <div class="account-label">{{ $t('登录密码') }}</div>
        <div class="account-value account-value--muted">{{ $t('建议定期更改密码以确保账户安全') }}</div>
        <a-button
          class="account-action"
          @click="showChangePasswordModal = true"
        > {{ $t('修改密码') }} </a-button>
      </div>

      <div class="account-row">
        <div class="account-label">{{ $t('密保问题') }}</div>
        <div
          class="account-value"
          :class="{ 'account-value--muted': !securityStatus.configured }"
        >{{ securityQuestionText }}</div>
        <a-button
          class="account-action"
          @click="openSecurityQuestionsModal"
        > {{ securityStatus.configured ? $t('更新密保问题') : $t('设置密保问题') }} </a-button>
      </div>
    </div>

    <!-- 编辑资料弹窗（与"修改密码"一致：页面只读，改动都在弹框里完成） -->
    <a-modal
      v-model:open="showEditProfileModal"
      :title="$t('编辑资料')"
      width="480px"
      :ok-text="$t('保存')"
      :cancel-text="$t('取消')"
      :confirm-loading="profileSubmitting"
      @ok="saveProfile"
    >
      <div class="modal-form">
        <div class="form-group">
          <label>{{ $t('姓名') }}</label>
          <a-input
            v-model:value="profileForm.name"
            :placeholder="$t('请输入您的姓名')"
          />
        </div>
        <div class="form-group">
          <label>{{ $t('企业邮箱') }}</label>
          <a-input
            v-model:value="profileForm.email"
            disabled
          />
          <span class="hint">{{ $t('邮箱与企业SSO绑定，如需修改请联系IT支持') }}</span>
        </div>
        <div class="form-group">
          <label>{{ $t('所属部门') }}</label>
          <a-input
            :value="$t('数据管理部 / 平台研发组')"
            disabled
          />
          <span class="hint">{{ $t('部门信息由管理员维护') }}</span>
        </div>
      </div>
    </a-modal>

    <!-- 密保问题弹窗（2026-10-19：无邮件/短信能力下的自助找回密码） -->
    <a-modal
      v-model:open="showSecurityQuestionsModal"
      :title="securityStatus.configured ? $t('更新密保问题') : $t('设置密保问题')"
      width="520px"
      :ok-text="$t('保存')"
      :cancel-text="$t('取消')"
      :confirm-loading="securitySubmitting"
      @ok="saveSecurityQuestions"
      @cancel="showSecurityQuestionsModal = false"
    >
      <div class="modal-form">
        <p class="hint">
          {{ $t('请选择至少 2 个问题并填写答案，忘记密码时可凭答案重置；未设置或忘记答案时请联系系统管理员重置密码。') }}
        </p>
        <div
          v-for="(item, index) in securityForm.questions"
          :key="index"
          class="form-group security-question-row"
        >
          <label>{{ $t('问题 {0}', [index + 1]) }}</label>
          <a-select
            v-model:value="item.code"
            :options="securityQuestionOptionsFor(index)"
            :placeholder="$t('请选择密保问题')"
          />
          <a-input
            v-model:value="item.answer"
            class="security-question-answer"
            :placeholder="$t('请输入答案')"
            :maxlength="100"
          />
          <a-button
            v-if="securityForm.questions.length > MIN_SECURITY_QUESTIONS"
            type="link"
            danger
            size="small"
            @click="removeSecurityQuestion(index)"
          > {{ $t('移除') }} </a-button>
        </div>
        <a-button
          v-if="securityForm.questions.length < MAX_SECURITY_QUESTIONS"
          type="dashed"
          block
          @click="addSecurityQuestion"
        > {{ $t('添加一个问题') }} </a-button>
        <div class="form-group">
          <label>{{ $t('当前密码') }} <span class="required">*</span></label>
          <a-input-password
            v-model:value="securityForm.currentPassword"
            :placeholder="$t('请输入当前密码')"
          />
          <span class="hint">
            {{ securityStatus.configured ? $t('更新密保问题需要重新填写全部答案') : $t('设置后忘记密码可自助找回') }}
          </span>
        </div>
      </div>
    </a-modal>

    <!-- 修改密码弹窗 -->
    <a-modal
      v-model:open="showChangePasswordModal"
      :title="$t('修改登录密码')"
      width="480px"
      :ok-text="$t('确认修改')"
      :cancel-text="$t('取消')"
      :confirm-loading="passwordSubmitting"
      @ok="changePassword"
      @cancel="showChangePasswordModal = false"
    >
      <div class="password-modal-body">
        <div class="form-group">
          <label>{{ $t('原密码') }} <span class="required">*</span></label>
          <a-input-password
            v-model:value="passwordForm.oldPassword"
            :placeholder="$t('请输入当前密码')"
          />
        </div>
        <div class="form-group">
          <label>{{ $t('新密码') }} <span class="required">*</span></label>
          <a-input-password
            v-model:value="passwordForm.newPassword"
            :placeholder="$t('至少8位，包含字母和数字')"
          />
        </div>
        <div class="form-group">
          <label>{{ $t('确认新密码') }} <span class="required">*</span></label>
          <a-input-password
            v-model:value="passwordForm.confirmPassword"
            :placeholder="$t('请再次输入新密码')"
          />
        </div>
      </div>
    </a-modal>
  </div>
</template>

<style scoped>
.account-center-page {
  max-width: 1000px;
  margin: 0 auto;
  padding: 32px 24px;
}

.page-header {
  margin-bottom: 28px;
}

.page-header h2 {
  font-size: 24px;
  font-weight: 700;
  color: #0f172a;
  margin: 0 0 6px;
}

.page-header p {
  font-size: 14px;
  color: #64748b;
  margin: 0;
}

.account-layout {
  display: flex;
  gap: 24px;
  align-items: flex-start;
}

/* 左侧导航 */
.account-nav {
  width: 240px;
  background: #fff;
  border-radius: 12px;
  border: 1px solid #e2e8f0;
  flex-shrink: 0;
  overflow: hidden;
}

.user-mini-card {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 20px 20px 16px;
  border-bottom: 1px solid #f1f5f9;
}

.user-mini-card .avatar-large {
  width: 48px;
  height: 48px;
  border-radius: 50%;
  background: linear-gradient(135deg, #4F46E5, #7c3aed);
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 20px;
  font-weight: 700;
  flex-shrink: 0;
}

.user-mini-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.user-mini-name {
  font-size: 14px;
  font-weight: 600;
  color: #0f172a;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.user-mini-role {
  font-size: 12px;
  color: #94a3b8;
}

.nav-items {
  padding: 8px;
}

.nav-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 8px;
  font-size: 14px;
  font-weight: 500;
  color: #475569;
  cursor: pointer;
  transition: all 0.15s;
  margin-bottom: 2px;
}

.nav-item:hover {
  background: #f8fafc;
  color: #1e293b;
}

.nav-item.active {
  background: #EEF2FF;
  color: #4F46E5;
}

/* 右侧内容 */
.account-content {
  flex: 1;
  min-width: 0;
}

.settings-panel {
  background: #fff;
  border-radius: 12px;
  border: 1px solid #e2e8f0;
}

.panel-header {
  padding: 24px 28px;
  border-bottom: 1px solid #e2e8f0;
}

.panel-header h3 {
  font-size: 17px;
  font-weight: 600;
  margin: 0 0 4px;
  color: #0f172a;
}

.panel-header p {
  margin: 0;
  font-size: 13px;
  color: #94a3b8;
}

.panel-body {
  padding: 28px;
}

/* 基础信息 */
.profile-header {
  display: flex;
  align-items: center;
  gap: 20px;
  margin-bottom: 36px;
  padding-bottom: 28px;
  border-bottom: 1px solid #f1f5f9;
}

.profile-header .avatar-large {
  width: 72px;
  height: 72px;
  border-radius: 50%;
  background: linear-gradient(135deg, #4F46E5, #7c3aed);
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 28px;
  font-weight: 700;
  flex-shrink: 0;
}

.avatar-info {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.avatar-info .name {
  font-size: 20px;
  font-weight: 600;
  color: #0f172a;
}

.avatar-info .dept {
  font-size: 13px;
  color: #94a3b8;
}

.form-section {
  max-width: 480px;
}

.form-group {
  margin-bottom: 22px;
}

.form-group label {
  display: block;
  margin-bottom: 6px;
  font-size: 14px;
  font-weight: 500;
  color: #334155;
}

.hint {
  display: block;
  margin-top: 6px;
  font-size: 12px;
  color: #94a3b8;
}

.form-actions {
  margin-top: 32px;
  padding-top: 24px;
  border-top: 1px solid #f1f5f9;
}

.form-actions :deep(.ant-btn-primary) {
  background: #4F46E5;
  border-color: #4F46E5;
}
.form-actions :deep(.ant-btn-primary:hover) {
  background: #4338CA;
  border-color: #4338CA;
}

/* 安全设置 */
.security-list {
  display: flex;
  flex-direction: column;
}

.security-item {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 24px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
}

.security-icon {
  width: 44px;
  height: 44px;
  border-radius: 10px;
  background: #EEF2FF;
  color: #4F46E5;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.security-info {
  flex: 1;
}

.security-info h4 {
  margin: 0 0 4px;
  font-size: 15px;
  font-weight: 600;
  color: #0f172a;
}

.security-info p {
  margin: 0;
  font-size: 13px;
  color: #94a3b8;
}

/* 密码弹窗 */
.password-modal-body {
  padding-top: 16px;
}

.password-modal-body .form-group {
  margin-bottom: 20px;
}

.password-modal-body label {
  display: block;
  margin-bottom: 6px;
  font-size: 14px;
  font-weight: 500;
  color: #334155;
}

.required {
  color: #ef4444;
}

/* 响应式 */
@media (max-width: 768px) {
  .account-layout {
    flex-direction: column;
  }
  .account-nav {
    width: 100%;
  }
  .form-section {
    max-width: 100%;
  }
}
</style>

<style scoped>
/* 用户 2026-09-30：个人账户中心改为**项目右栏标签**后的窄栏适配 ——
   根节点占满 flex 主轴（右栏内容区是 flex 行，默认 flex:0 1 auto 会不拉伸而只占内容宽），
   内部过宽时在容器内滚动，不撑破右侧面板。 */
.account-center-page {
  flex: 1 1 auto;
  width: 100%;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow-x: hidden;
}
.account-center-page .account-layout {
  flex: 1 1 auto;
  width: 100%;
  min-width: 0;
  overflow-x: auto;
}
.account-center-page .account-content {
  min-width: 0;
  max-width: 100%;
}
</style>


<style scoped>
/* 用户 2026-09-30：个人账户中心**去掉左侧导航与 TAB** 后的版式 ——
   头像卡作页头（横向一条），两块内容上下直排，窄栏（右栏 720px）里一屏直读。 */
.account-center-page .account-layout {
  display: block !important;
  grid-template-columns: none !important;
}
.account-center-page .account-nav {
  width: auto !important;
  min-width: 0 !important;
  padding: 0 !important;
  border: 0 !important;
  margin-bottom: 12px;
}
.account-center-page .user-mini-card {
  display: flex;
  flex-direction: row;
  align-items: center;
  gap: 12px;
  padding: 12px 14px;
  border: 1px solid #eef2f7;
  border-radius: 12px;
  background: #fff;
}
.account-center-page .account-content {
  width: 100% !important;
  min-width: 0 !important;
  max-width: none !important;
}
.account-center-page .account-content .settings-panel + .settings-panel { margin-top: 12px; }
</style>


<style scoped>
/* 用户 2026-09-30：个人账户中心**对齐本系统当前风格**（扁平、紧凑、13px、无装饰性大块）——
   去页内大标题、去卡内大头像块后，这里把卡头与表单间距收到与其它面板一致。 */
.account-center-page { padding-top: 4px; }
.account-center-page .settings-panel { border-radius: 12px; }
.account-center-page .panel-header { padding: 12px 14px; }
.account-center-page .panel-header h3 { font-size: 14px; font-weight: 600; }
.account-center-page .panel-body { padding: 14px; }
.account-center-page .form-section { display: block; }
.account-center-page .form-group { margin-bottom: 12px; }
.account-center-page .form-group label { font-size: 13px; color: #334155; margin-bottom: 6px; display: block; }
.account-center-page :deep(.ant-input),
.account-center-page :deep(.ant-input-affix-wrapper) { font-size: 13px; }
.account-center-page .hint { font-size: 11px; color: #94a3b8; }
</style>

<style scoped>
/* 用户 2026-09-30：按**权威规范**《docs/architecture/2026-09-30-页面与列表布局规范.md》§1 对齐 ——
   ①页面留白**只在页面这一层给一次**：根节点 `14px 16px 12px`（实测自资料库）；
   ②内层（.account-layout / .account-content / .settings-panel / .panel-header / .panel-body）padding **一律归零**；
   ③面板之间改用**间距**分隔（规范只约束 padding，间距不属于留白叠加）；
   ④表单的呼吸感给在 `.form-section` 这一层（不在规范的归零清单内），避免字段贴着卡片边。 */
.account-center-page {
  padding: 14px 16px 12px !important;
}
.account-center-page .account-layout,
.account-center-page .account-content,
.account-center-page .settings-panel,
.account-center-page .panel-header,
.account-center-page .panel-body {
  padding: 0 !important;
}
.account-center-page .settings-panel {
  border: 1px solid #eef2f7;
  border-radius: 12px;
  background: #fff;
  overflow: hidden;
}
.account-center-page .panel-header {
  margin: 0;
  border-bottom: 1px solid #f1f5f9;
  padding: 10px 14px !important;   /* 卡头这一段是"标题条"，单独给一次内边距更贴近其它页面观感 */
}
.account-center-page .panel-header h3 { font-size: 14px; font-weight: 600; margin: 0; }
.account-center-page .settings-panel + .settings-panel { margin-top: 12px; }
.account-center-page .form-section { padding: 12px 14px; }
</style>

<style scoped>
/* 用户 2026-09-30（按用户反馈重做）：个人账户中心 = **一张卡 + 只读行 + 弹框编辑**。
   规范 §1：留白只在页面这一层给一次，内层一律 0。 */
.account-center-page { padding: 14px 16px 12px !important; }
.account-card {
  border: 1px solid #eef2f7;
  border-radius: 12px;
  background: #fff;
  overflow: hidden;
}
.account-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
  border-bottom: 1px solid #f5f7fa;
  min-height: 44px;
  box-sizing: border-box;
}
.account-row:last-child { border-bottom: 0; }
.account-row--identity { padding: 14px; gap: 12px; }
.account-avatar {
  width: 40px; height: 40px; flex: 0 0 40px;
  border-radius: 50%;
  background: #4f46e5;
  color: #fff;
  font-size: 16px; font-weight: 600;
  display: flex; align-items: center; justify-content: center;
}
.account-id { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.account-name { font-size: 14px; font-weight: 600; color: #0f172a; }
.account-sub { font-size: 12px; color: #94a3b8; }
.account-label { flex: 0 0 76px; font-size: 13px; color: #64748b; }
.account-value { flex: 1 1 auto; min-width: 0; font-size: 13px; color: #0f172a; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.account-value--muted { color: #94a3b8; }
.account-action { flex: 0 0 auto; font-size: 13px; }
.modal-form { display: flex; flex-direction: column; gap: 14px; }
.modal-form .form-group label { display: block; font-size: 13px; color: #334155; margin-bottom: 6px; }
.modal-form .hint { display: block; font-size: 11px; color: #94a3b8; margin-top: 4px; }
.modal-form .ant-select { width: 100%; }
.security-question-answer { margin-top: 8px; }
.security-question-row { display: flex; flex-direction: column; align-items: flex-start; gap: 0; }
.security-question-row > .ant-btn { padding-left: 0; }
</style>
