<script setup>
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import api from '@/api'
import { useUserStore } from '@/stores/user'
import { t } from '@/i18n'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const error = ref('')

function resolveSsoTargetPath(value) {
  const candidate = String(value || '').trim()
  if (
    !candidate
    || !candidate.startsWith('/')
    || candidate.startsWith('//')
    || /^(?:https?:|javascript:)/i.test(candidate)
  ) {
    // 用户 2026-09-30：平台管理层已下沉，/platform 只是历史哨兵 —— 它现在能工作**仅因为** router 里还留着
    // /platform* → / 的遗留重定向。不依赖兼容路径：兜底直接给 /，由 resolveProjectEntry 解析到项目工作台。
    return '/'
  }
  return candidate
}

onMounted(async () => {
  const ticket = route.query.ticket
  if (!ticket) {
    error.value = t('缺少登录票据')
    return
  }
  try {
    const data = await api.sso.consume(String(ticket))
    await userStore.applyLoginResponse(data)
    message.success(t('登录成功'))
    const targetPath = resolveSsoTargetPath(data?.target_path)
    await router.replace(targetPath)
  } catch (e) {
    error.value = e?.message || t('SSO 登录失败')
  }
})
</script>

<template>
  <div class="sso-page">
    <div class="box">
      <h1>{{ error ? $t('登录失败') : $t('正在登录') }}</h1>
      <p>{{ error || $t('正在校验问数平台登录票据...') }}</p>
    </div>
  </div>
</template>

<style scoped>
.sso-page { min-height: 100vh; display: grid; place-items: center; background: #f8fafc; }
.box { width: 360px; background: #fff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 28px; text-align: center; }
h1 { margin: 0 0 8px; font-size: 20px; }
p { margin: 0; color: #64748b; }
</style>

