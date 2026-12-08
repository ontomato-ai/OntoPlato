<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import api from '@/api'
import { useUserStore } from '@/stores/user'
import { t } from '@/i18n'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

const token = computed(() => String(route.query.invite || route.params.token || '').trim())
const loading = ref(false)
const submitting = ref(false)
const invitation = ref(null)
const loadError = ref('')
const form = reactive({
  username: '',
  full_name: '',
  email: '',
  password: '',
  confirmPassword: '',
})
const usernamePattern = /^[A-Za-z0-9_.-]{3,100}$/
const emailPattern = /^[^\s@]+@[^\s@]+\.[^\s@]+$/

const invitationTitle = computed(() => invitation.value?.name || t('注册邀请'))
const departmentName = computed(() => invitation.value?.department_name || t('指定组织'))

async function loadInvitation() {
  if (!token.value) {
    loadError.value = t('邀请链接缺少必要参数')
    return
  }
  loading.value = true
  loadError.value = ''
  try {
    invitation.value = await api.auth.previewTrainingInvitation(token.value)
  } catch (error) {
    loadError.value = error?.message || t('邀请链接不可用')
  } finally {
    loading.value = false
  }
}

async function submitRegister() {
  const username = form.username.trim()
  const email = form.email.trim()
  if (!username || !form.password) {
    message.warning(t('请填写账号和密码'))
    return
  }
  if (!usernamePattern.test(username)) {
    message.warning(t('登录账号至少 3 位，只能包含字母、数字、下划线、横线或点'))
    return
  }
  if (email && !emailPattern.test(email)) {
    message.warning(t('请输入正确的邮箱格式'))
    return
  }
  if (form.password.length < 6) {
    message.warning(t('密码至少 6 位'))
    return
  }
  if (form.password !== form.confirmPassword) {
    message.warning(t('两次输入的密码不一致'))
    return
  }
  submitting.value = true
  try {
    const data = await api.auth.registerByTrainingInvitation({
      token: token.value,
      username,
      password: form.password,
      full_name: form.full_name.trim() || username,
      email: email || null,
    })
    await userStore.applyLoginResponse(data)
    message.success(t('注册成功'))
    // 同上（用户 2026-09-30）：平台层路由已删除，统一走 `/` 由 resolveProjectEntry 解析落点。
    router.push('/')
  } catch (error) {
    message.error(error?.message || t('注册失败'))
  } finally {
    submitting.value = false
  }
}

onMounted(loadInvitation)
</script>

<template>
  <div class="training-register-page">
    <div class="register-shell">
      <section class="register-hero">
        <img
          src="/uino-logo-white.png"
          alt="UINO Logo"
          class="brand-logo"
        >
        <div class="hero-copy">
          <span>Data Governance Invitation</span>
          <h1>{{ $t('加入数据治理平台') }}</h1>
          <p>{{ $t('使用管理员发放的邀请链接注册账号，登录后可创建项目，或参与已有项目的治理工作。') }}</p>
        </div>
      </section>

      <section class="register-panel">
        <div
          v-if="loading"
          class="state-card"
        > {{ $t('正在校验邀请链接...') }} </div>
        <div
          v-else-if="loadError"
          class="state-card error"
        >
          <strong>{{ $t('邀请链接不可用') }}</strong>
          <span>{{ loadError }}</span>
          <button @click="router.push({ name: 'login' })"> {{ $t('返回登录') }} </button>
        </div>
        <template v-else>
          <header class="panel-header">
            <span>{{ $t('注册邀请') }}</span>
            <h2>{{ invitationTitle }}</h2>
            <p>{{ $t('你将加入 \u007b0\u007d。注册后默认获得平台普通用户权限，可创建自己的项目。', [departmentName]) }}</p>
          </header>

          <form
            class="register-form"
            @submit.prevent="submitRegister"
          >
            <label>
              <span>{{ $t('登录账号') }}</span>
              <input
                v-model="form.username"
                autocomplete="username"
                :placeholder="$t('建议使用姓名拼音、工号或企业账号')"
              >
            </label>
            <label>
              <span>{{ $t('姓名') }}</span>
              <input
                v-model="form.full_name"
                autocomplete="name"
                :placeholder="$t('用于成员识别，可不填')"
              >
            </label>
            <label>
              <span>{{ $t('邮箱') }}</span>
              <input
                v-model="form.email"
                type="email"
                autocomplete="email"
                :placeholder="$t('可选')"
              >
            </label>
            <label>
              <span>{{ $t('密码') }}</span>
              <input
                v-model="form.password"
                type="password"
                autocomplete="new-password"
                :placeholder="$t('至少 6 位')"
              >
            </label>
            <label>
              <span>{{ $t('确认密码') }}</span>
              <input
                v-model="form.confirmPassword"
                type="password"
                autocomplete="new-password"
                :placeholder="$t('再次输入密码')"
              >
            </label>
            <button
              type="submit"
              :disabled="submitting"
            >
              {{ submitting ? $t('正在注册...') : $t('注册并进入系统') }}
            </button>
          </form>
        </template>
      </section>
    </div>
  </div>
</template>

<style scoped>
.training-register-page {
  min-height: 100vh;
  display: grid;
  place-items: center;
  padding: 32px;
  background: #eef3f8;
}

.register-shell {
  width: min(1040px, 100%);
  min-height: 640px;
  display: grid;
  grid-template-columns: minmax(0, 1fr) 420px;
  overflow: hidden;
  border-radius: 18px;
  background: #fff;
  box-shadow: 0 24px 70px rgba(15, 23, 42, 0.16);
}

.register-hero {
  display: grid;
  align-content: space-between;
  padding: 38px;
  color: #fff;
  background:
    linear-gradient(135deg, rgba(15, 23, 42, 0.92), rgba(37, 99, 235, 0.74)),
    radial-gradient(circle at 20% 20%, rgba(45, 212, 191, 0.45), transparent 32%),
    #0f172a;
}

.brand-logo {
  width: 126px;
  height: auto;
}

.hero-copy {
  max-width: 560px;
  display: grid;
  gap: 14px;
}

.hero-copy span {
  color: rgba(255, 255, 255, 0.72);
  font-size: 13px;
  font-weight: 700;
  letter-spacing: .08em;
  text-transform: uppercase;
}

.hero-copy h1 {
  margin: 0;
  font-size: 40px;
  line-height: 1.15;
}

.hero-copy p {
  max-width: 520px;
  margin: 0;
  color: rgba(255, 255, 255, 0.78);
  font-size: 15px;
  line-height: 28px;
}

.register-panel {
  display: grid;
  align-content: center;
  gap: 22px;
  padding: 38px;
}

.panel-header {
  display: grid;
  gap: 8px;
}

.panel-header span {
  color: #2563eb;
  font-size: 13px;
  font-weight: 700;
}

.panel-header h2 {
  display: -webkit-box;
  overflow: hidden;
  margin: 0;
  color: #0f172a;
  font-size: 24px;
  line-height: 1.35;
  overflow-wrap: anywhere;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.panel-header p {
  margin: 0;
  color: #64748b;
  font-size: 13px;
  line-height: 22px;
}

.register-form {
  display: grid;
  gap: 14px;
}

.register-form label {
  display: grid;
  gap: 6px;
}

.register-form label span {
  color: #334155;
  font-size: 13px;
  font-weight: 700;
}

.register-form input {
  height: 42px;
  padding: 0 12px;
  border: 1px solid #dbe3ef;
  border-radius: 10px;
  outline: none;
  color: #0f172a;
  background: #fbfdff;
}

.register-form input:focus {
  border-color: #2563eb;
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
}

.register-form button,
.state-card button {
  height: 42px;
  border: 0;
  border-radius: 10px;
  background: #2563eb;
  color: #fff;
  cursor: pointer;
  font-size: 14px;
  font-weight: 700;
}

.register-form button:disabled {
  cursor: not-allowed;
  opacity: .68;
}

.state-card {
  display: grid;
  gap: 12px;
  padding: 18px;
  border: 1px solid #dbe3ef;
  border-radius: 12px;
  color: #475569;
  background: #f8fafc;
}

.state-card strong {
  color: #0f172a;
}

.state-card.error {
  border-color: #fecaca;
  background: #fff7f7;
}

@media (max-width: 820px) {
  .training-register-page {
    padding: 16px;
  }

  .register-shell {
    grid-template-columns: 1fr;
  }

  .register-hero {
    min-height: 260px;
  }
}
</style>

