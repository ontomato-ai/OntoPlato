<script setup>
import { message } from 'ant-design-vue'
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { CheckCircleFilled } from '@ant-design/icons-vue'
import { useUserStore } from '@/stores/user'
import { auth } from '@/api'
import { t } from '@/i18n'
import { securityQuestionLabel } from '@/utils/securityQuestions'
import LanguageSwitcher from '@/components/common/LanguageSwitcher.vue'

const router = useRouter()
const userStore = useUserStore()

const formData = reactive({
  username: '',
  password: ''
})

const showPassword = ref(false)
const rememberMe = ref(true)
const loading = ref(false)
// 用户 2026-10-19：没有邮件/短信能力，「忘记密码」改为密保问题两段式自助找回。
const forgotPasswordOpen = ref(false)
const forgotStep = ref('account')
const forgotPasswordLoading = ref(false)
const forgotAccount = ref('')
const challengeToken = ref('')
const questionCodes = ref([])
const questionAnswers = reactive({})
const newPasswordForm = reactive({
  password: '',
  confirmPassword: ''
})

const handleLogin = async () => {
  if (!formData.username || !formData.password) {
    message.warning(t('请输入账号和密码'))
    return
  }
  
  loading.value = true
  try {
    await userStore.login(formData.username, formData.password)
    message.success(t('登录成功'))
    // 用户 2026-09-30（BUG 修复）：platform-projects 路由已随平台层下沉删除，登录后跳它必然导航失败 ——
// 表现就是「登录成功 + 一个失败提示」，切语言重渲染后才落到正确页面。
// 正确落点：走 `/`，由 resolveProjectEntry 解析到最近项目的三栏工作台。
  router.push('/')
  } catch (error) {
    message.error(error.message || t('登录失败，请检查账号密码'))
  } finally {
    loading.value = false
  }
}

function resetForgotState() {
  forgotStep.value = 'account'
  challengeToken.value = ''
  questionCodes.value = []
  Object.keys(questionAnswers).forEach((code) => { delete questionAnswers[code] })
  newPasswordForm.password = ''
  newPasswordForm.confirmPassword = ''
}

function openForgotPassword() {
  forgotAccount.value = formData.username.trim()
  forgotPasswordLoading.value = false
  resetForgotState()
  forgotPasswordOpen.value = true
}

function closeForgotPassword() {
  forgotPasswordOpen.value = false
  resetForgotState()
}

function backToAccountStep() {
  challengeToken.value = ''
  questionCodes.value = []
  Object.keys(questionAnswers).forEach((code) => { delete questionAnswers[code] })
  newPasswordForm.password = ''
  newPasswordForm.confirmPassword = ''
  forgotStep.value = 'account'
}

async function submitForgotAccount() {
  const account = forgotAccount.value.trim()
  if (!account) {
    message.warning(t('请输入账号或企业邮箱'))
    return
  }
  forgotPasswordLoading.value = true
  try {
    const data = await auth.startSecurityQuestionReset(account)
    challengeToken.value = data?.challenge_token || ''
    questionCodes.value = Array.isArray(data?.codes) ? data.codes : []
    Object.keys(questionAnswers).forEach((code) => { delete questionAnswers[code] })
    questionCodes.value.forEach((code) => { questionAnswers[code] = '' })
    newPasswordForm.password = ''
    newPasswordForm.confirmPassword = ''
    forgotStep.value = 'questions'
  } catch (error) {
    message.error(error.message || t('该账号未设置密保问题，请联系系统管理员重置密码'))
  } finally {
    forgotPasswordLoading.value = false
  }
}

async function submitSecurityAnswers() {
  if (newPasswordForm.password.length < 8) {
    message.warning(t('新密码至少需要 8 个字符'))
    return
  }
  if (newPasswordForm.password !== newPasswordForm.confirmPassword) {
    message.warning(t('两次输入的密码不一致'))
    return
  }
  if (questionCodes.value.some(code => !String(questionAnswers[code] || '').trim())) {
    message.warning(t('请填写完整的密保答案'))
    return
  }
  forgotPasswordLoading.value = true
  try {
    await auth.confirmSecurityQuestionReset({
      challenge_token: challengeToken.value,
      answers: questionCodes.value.map(code => ({
        code,
        answer: String(questionAnswers[code] || '').trim(),
      })),
      new_password: newPasswordForm.password,
    })
    formData.username = forgotAccount.value.trim()
    forgotStep.value = 'done'
    message.success(t('密码已重置，请使用新密码登录'))
  } catch (error) {
    message.error(error.message || t('密保答案不正确，请重试'))
  } finally {
    forgotPasswordLoading.value = false
  }
}
</script>

<template>
  <div class="login-container">
    <!-- 语言切换：登录页也要能切，否则非中文用户在第一屏就卡住了 -->
    <div class="login-language">
      <LanguageSwitcher variant="compact" />
    </div>
    <div class="login-content">
      <!-- 左侧：品牌信息展示区 -->
      <div class="login-brand">
        <div class="brand-header">
          <img
            src="/uino-logo-white.png"
            alt="UINO Logo"
            class="brand-logo"
          >
        </div>
        <div class="brand-body">
          <h1>{{ $t('格物 Metron') }}</h1>
          <p class="brand-desc">
            Data Governance Platform
          </p>
          
          <div class="feature-list">
            <div class="feature-item">
              <svg
                width="20"
                height="20"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
              >
                <path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z" />
                <polyline points="3.27 6.96 12 12.01 20.73 6.96" />
                <line
                  x1="12"
                  y1="22.08"
                  x2="12"
                  y2="12"
                />
              </svg>
              <span>{{ $t('基于大模型的多源异构数据接入与映射') }}</span>
            </div>
            <div class="feature-item">
              <svg
                width="20"
                height="20"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
              >
                <circle
                  cx="18"
                  cy="5"
                  r="3"
                />
                <circle
                  cx="6"
                  cy="12"
                  r="3"
                />
                <circle
                  cx="18"
                  cy="19"
                  r="3"
                />
                <line
                  x1="8.59"
                  y1="13.51"
                  x2="15.42"
                  y2="17.49"
                />
                <line
                  x1="15.41"
                  y1="6.51"
                  x2="8.59"
                  y2="10.49"
                />
              </svg>
              <span>{{ $t('多人协同的本体建模与可视化编辑') }}</span>
            </div>
            <div class="feature-item">
              <svg
                width="20"
                height="20"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
              >
                <polyline points="22 12 18 12 15 21 9 3 6 12 2 12" />
              </svg>
              <span>{{ $t('亿级数据高效映射与一键发布本体数据引擎') }}</span>
            </div>
          </div>
        </div>
        <div class="brand-footer">
          <p>{{ $t('© 2026 UINO 优锘科技 版权所有 v1.4.0') }}</p>
        </div>
      </div>

      <!-- 右侧：登录表单区 -->
      <div class="login-panel">
        <div class="login-form-wrapper">
          <div class="form-header">
            <h2>{{ $t('欢迎登录') }}</h2>
            <p>{{ $t('请使用您的企业账号登录系统') }}</p>
          </div>

          <form
            class="login-form"
            @submit.prevent="handleLogin"
          >
            <div class="form-group">
              <label class="form-label">{{ $t('账号 / 邮箱') }}</label>
              <div class="input-wrapper">
                <svg
                  width="16"
                  height="16"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                  class="input-icon"
                >
                  <path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2" />
                  <circle
                    cx="12"
                    cy="7"
                    r="4"
                  />
                </svg>
                <input
                  v-model="formData.username"
                  type="text"
                  class="custom-input"
                  :placeholder="$t('请输入您的账号或企业邮箱')"
                  required
                >
              </div>
            </div>

            <div class="form-group">
              <label class="form-label">{{ $t('密码') }}</label>
              <div class="input-wrapper">
                <svg
                  width="16"
                  height="16"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                  class="input-icon"
                >
                  <rect
                    x="3"
                    y="11"
                    width="18"
                    height="11"
                    rx="2"
                    ry="2"
                  />
                  <path d="M7 11V7a5 5 0 0 1 10 0v4" />
                </svg>
                <input
                  v-model="formData.password"
                  :type="showPassword ? 'text' : 'password'"
                  class="custom-input"
                  :placeholder="$t('请输入密码')"
                  required
                >
                <button
                  type="button"
                  class="eye-btn"
                  @click="showPassword = !showPassword"
                >
                  <svg
                    v-if="!showPassword"
                    width="16"
                    height="16"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="2"
                  >
                    <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
                    <circle
                      cx="12"
                      cy="12"
                      r="3"
                    />
                  </svg>
                  <svg
                    v-else
                    width="16"
                    height="16"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="2"
                  >
                    <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24" />
                    <line
                      x1="1"
                      y1="1"
                      x2="23"
                      y2="23"
                    />
                  </svg>
                </button>
              </div>
            </div>

            <div class="form-options">
              <label class="checkbox-label">
                <input
                  v-model="rememberMe"
                  type="checkbox"
                >
                <span class="checkbox-custom" />
                <span>{{ $t('保持登录状态') }}</span>
              </label>
              <a
                href="#"
                class="forgot-link"
                @click.prevent="openForgotPassword"
              >{{ $t('忘记密码？') }}</a>
            </div>

            <button
              type="submit"
              class="submit-btn"
              :disabled="loading"
              :class="{ 'is-loading': loading }"
            >
              <span v-if="!loading">{{ $t('登 录') }}</span>
              <div
                v-else
                class="loader"
              >
                <svg
                  width="20"
                  height="20"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                >
                  <path d="M21 12a9 9 0 1 1-6.219-8.56" />
                </svg>
                <span>{{ $t('正在登录...') }}</span>
              </div>
            </button>

            <p class="training-invite-note"> {{ $t('如需注册，请使用管理员发放的邀请链接。') }} </p>
          </form>
        </div>
      </div>
    </div>

    <a-modal
      v-model:open="forgotPasswordOpen"
      :title="$t('找回密码')"
      :footer="null"
      width="460px"
      :mask-closable="!forgotPasswordLoading"
      :closable="!forgotPasswordLoading"
      @cancel="closeForgotPassword"
    >
      <div
        v-if="forgotStep === 'account'"
        class="password-dialog"
      >
        <p class="password-dialog-desc"> {{ $t('输入登录账号或企业邮箱，下一步通过密保问题重置密码。') }} </p>
        <label class="dialog-field-label">{{ $t('账号 / 企业邮箱') }}</label>
        <a-input
          v-model:value="forgotAccount"
          size="large"
          :placeholder="$t('请输入账号或企业邮箱')"
          :maxlength="200"
          autocomplete="username"
          @press-enter="submitForgotAccount"
        />
        <p class="dialog-note"> {{ $t('未设置密保问题或忘记答案？请联系系统管理员重置密码。') }} </p>
        <div class="dialog-actions">
          <a-button @click="closeForgotPassword"> {{ $t('取消') }} </a-button>
          <a-button
            type="primary"
            :loading="forgotPasswordLoading"
            @click="submitForgotAccount"
          > {{ $t('下一步') }} </a-button>
        </div>
      </div>
      <div
        v-else-if="forgotStep === 'questions'"
        class="password-dialog"
      >
        <p class="password-dialog-desc"> {{ $t('请回答以下密保问题，并设置新密码。') }} </p>
        <div
          v-for="code in questionCodes"
          :key="code"
          class="security-question-item"
        >
          <label class="dialog-field-label">{{ securityQuestionLabel(code, t) }}</label>
          <a-input
            v-model:value="questionAnswers[code]"
            size="large"
            :placeholder="$t('请输入答案')"
            :maxlength="100"
          />
        </div>
        <label class="dialog-field-label dialog-field-label--spaced">{{ $t('新密码') }}</label>
        <a-input-password
          v-model:value="newPasswordForm.password"
          size="large"
          :placeholder="$t('至少 8 个字符')"
          :maxlength="72"
          autocomplete="new-password"
        />
        <label class="dialog-field-label dialog-field-label--spaced">{{ $t('确认新密码') }}</label>
        <a-input-password
          v-model:value="newPasswordForm.confirmPassword"
          size="large"
          :placeholder="$t('请再次输入新密码')"
          :maxlength="72"
          autocomplete="new-password"
          @press-enter="submitSecurityAnswers"
        />
        <p class="dialog-note"> {{ $t('未设置密保问题或忘记答案？请联系系统管理员重置密码。') }} </p>
        <div class="dialog-actions">
          <a-button
            :disabled="forgotPasswordLoading"
            @click="backToAccountStep"
          > {{ $t('返回') }} </a-button>
          <a-button
            type="primary"
            :loading="forgotPasswordLoading"
            @click="submitSecurityAnswers"
          > {{ $t('确认重置') }} </a-button>
        </div>
      </div>
      <div
        v-else
        class="password-request-result"
      >
        <CheckCircleFilled class="result-icon" />
        <p class="result-title"> {{ $t('密码已重置') }} </p>
        <p class="result-desc"> {{ $t('请使用新密码登录。') }} </p>
        <a-button
          type="primary"
          block
          @click="closeForgotPassword"
        > {{ $t('返回登录') }} </a-button>
      </div>
    </a-modal>
  </div>
</template>

<style scoped>
.login-container {
  min-height: 100vh;
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  background-color: #f0f2f5;
  background-image: 
    radial-gradient(at 0% 0%, hsla(253,16%,7%,1) 0, transparent 50%), 
    radial-gradient(at 50% 0%, hsla(225,39%,30%,1) 0, transparent 50%), 
    radial-gradient(at 100% 0%, hsla(339,49%,30%,1) 0, transparent 50%);
  padding: 20px;
}

.login-language {
  position: absolute;
  top: 18px;
  right: 20px;
  z-index: 5;
}

.login-content {
  display: flex;
  width: 100%;
  max-width: 1000px;
  height: 600px;
  background: #ffffff;
  border-radius: 16px;
  box-shadow: 0 25px 50px -12px rgba(0, 0, 0, 0.25);
  overflow: hidden;
}

/* 左侧品牌区 */
.login-brand {
  flex: 1.2;
  background: linear-gradient(135deg, #1e1b4b 0%, #312e81 100%);
  padding: 48px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  color: #ffffff;
  position: relative;
  overflow: hidden;
}

.login-brand::before {
  content: '';
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background: url('data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHdpZHRoPSI0MCIgaGVpZ2h0PSI0MCI+CjxyZWN0IHdpZHRoPSI0MCIgaGVpZ2h0PSI0MCIgZmlsbD0ibm9uZSIvPgo8Y2lyY2xlIGN4PSIyMCIgY3k9IjIwIiByPSIxIiBmaWxsPSJyZ2JhKDI1NSwgMjU1LCAyNTUsIDAuMSkiLz4KPC9zdmc+') repeat;
  pointer-events: none;
}

.brand-header {
  position: relative;
  z-index: 1;
}

.brand-logo {
  height: 28px;
  width: auto;
}

.brand-body {
  position: relative;
  z-index: 1;
  margin-top: -40px;
}

.brand-body h1 {
  font-size: 36px;
  font-weight: 700;
  margin: 0 0 8px;
  letter-spacing: -0.5px;
}

.brand-desc {
  font-size: 16px;
  color: #a5b4fc;
  margin: 0 0 48px;
  font-weight: 400;
}

.feature-list {
  display: flex;
  flex-direction: column;
  gap: 24px;
}

.feature-item {
  display: flex;
  align-items: center;
  gap: 16px;
  font-size: 15px;
  color: #e0e7ff;
}

.feature-item svg {
  color: #818cf8;
  flex-shrink: 0;
}

.brand-footer {
  position: relative;
  z-index: 1;
  font-size: 13px;
  color: #6366f1;
}

/* 右侧表单区 */
.login-panel {
  flex: 1;
  background: #ffffff;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 48px;
}

.login-form-wrapper {
  width: 100%;
  max-width: 360px;
}

.form-header {
  margin-bottom: 40px;
}

.form-header h2 {
  font-size: 28px;
  font-weight: 600;
  color: #0f172a;
  margin: 0 0 8px;
}

.form-header p {
  font-size: 14px;
  color: #64748b;
  margin: 0;
}

.login-form {
  display: flex;
  flex-direction: column;
  gap: 24px;
}

.form-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.form-label {
  font-size: 14px;
  font-weight: 500;
  color: #334155;
}

.input-wrapper {
  position: relative;
  display: flex;
  align-items: center;
}

.input-icon {
  position: absolute;
  left: 14px;
  color: #94a3b8;
  pointer-events: none;
}

.custom-input {
  width: 100%;
  height: 44px;
  padding: 0 40px;
  border: 1px solid #cbd5e1;
  border-radius: 8px;
  font-size: 15px;
  color: #0f172a;
  background: #ffffff;
  transition: all 0.2s ease;
}

.custom-input::placeholder {
  color: #94a3b8;
}

.custom-input:focus {
  outline: none;
  border-color: #6366f1;
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.1);
}

.eye-btn {
  position: absolute;
  right: 10px;
  width: 24px;
  height: 24px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: none;
  background: none;
  color: #94a3b8;
  cursor: pointer;
  padding: 0;
}

.eye-btn:hover {
  color: #64748b;
}

.form-options {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.checkbox-label {
  display: flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
  font-size: 14px;
  color: #475569;
}

.checkbox-label input {
  display: none;
}

.checkbox-custom {
  width: 16px;
  height: 16px;
  border: 1px solid #cbd5e1;
  border-radius: 4px;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.2s;
}

.checkbox-label input:checked + .checkbox-custom {
  background: #6366f1;
  border-color: #6366f1;
}

.checkbox-label input:checked + .checkbox-custom::after {
  content: '';
  width: 4px;
  height: 8px;
  border: solid white;
  border-width: 0 2px 2px 0;
  transform: rotate(45deg);
  margin-top: -2px;
}

.forgot-link {
  font-size: 14px;
  color: #6366f1;
  text-decoration: none;
  font-weight: 500;
}

.forgot-link:hover {
  text-decoration: underline;
}

.password-dialog-desc,
.result-desc {
  margin: 0 0 20px;
  color: #64748b;
  font-size: 14px;
  line-height: 1.7;
}

.dialog-field-label {
  display: block;
  margin-bottom: 8px;
  color: #334155;
  font-size: 14px;
  font-weight: 500;
}

.dialog-field-label--spaced {
  margin-top: 18px;
}

.dialog-note {
  margin: 10px 0 0;
  color: #94a3b8;
  font-size: 12px;
  line-height: 1.6;
}

.security-question-item {
  margin-bottom: 14px;
}

.dialog-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 24px;
}

.password-request-result {
  padding: 8px 4px 4px;
  text-align: center;
}

.result-icon {
  color: #52c41a;
  font-size: 42px;
}

.result-title {
  margin: 14px 0 8px;
  color: #0f172a;
  font-size: 18px;
  font-weight: 600;
}

.submit-btn {
  height: 44px;
  background: linear-gradient(135deg, #4f46e5 0%, #4338ca 100%);
  color: white;
  border: none;
  border-radius: 8px;
  font-size: 16px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.2s ease;
  display: flex;
  align-items: center;
  justify-content: center;
  margin-top: 8px;
}

.submit-btn:hover:not(:disabled) {
  transform: translateY(-1px);
  box-shadow: 0 4px 12px rgba(79, 70, 229, 0.2);
}

.submit-btn:active:not(:disabled) {
  transform: translateY(0);
}

.submit-btn.is-loading {
  background: #a5b4fc;
  cursor: not-allowed;
}

.training-invite-note {
  margin: -8px 0 0;
  color: #64748b;
  font-size: 13px;
  text-align: center;
}

.loader {
  display: flex;
  align-items: center;
  gap: 8px;
}

.loader svg {
  animation: spin 1s linear infinite;
}

@keyframes spin {
  100% { transform: rotate(360deg); }
}

/* 响应式调整 */
@media (max-width: 900px) {
  .login-content {
    flex-direction: column;
    height: auto;
    max-width: 480px;
  }
  
  .login-brand {
    padding: 32px;
    flex: none;
  }
  
  .brand-body {
    margin-top: 24px;
    margin-bottom: 24px;
  }
  
  .login-panel {
    padding: 32px;
  }
}
</style>

