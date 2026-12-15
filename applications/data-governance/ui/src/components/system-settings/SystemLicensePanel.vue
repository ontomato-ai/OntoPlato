<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { message, QRCode } from 'ant-design-vue'
import api from '@/api'
import { fetchLicenseStatus, isTransientLicenseStatus } from '@/utils/licensePolicy'
import { invalidateLicenseStatus } from '@/utils/licenseStatusCoordinator.js'
import { t } from '@/i18n'

const emit = defineEmits(['licensed'])

const loading = ref(false)
const activating = ref(false)
const status = reactive({
  licensed: false,
  code: '',
  message: '',
  data: null,
  checkedAt: '',
  unavailable: false,
})
const machineCode = ref('')
const showMachineQr = ref(false)
const qrByteLength = computed(() => new TextEncoder().encode(machineCode.value).length)
const licenseCode = ref('')

function unwrapLicensePayload(res) {
  return res?.data && (res.data.license || res.data.machineCode || res.data.ok !== undefined)
    ? res.data
    : (res || {})
}

const licenseInfo = computed(() => (
  status.data?.license
  || status.data?.machineCode?.license
  || {}
))

const remainingText = computed(() => {
  const seconds = licenseInfo.value?.remainingSeconds
  if (seconds === null || seconds === undefined) return '-'
  if (seconds <= 0) return t('已到期')
  const days = Math.floor(seconds / 86400)
  const hours = Math.floor((seconds % 86400) / 3600)
  return t('{0} 天 {1} 小时', [days, hours])
})

const expireText = computed(() => {
  const raw = licenseInfo.value?.authEndDate || String(licenseInfo.value?.authEndDateTime || '').slice(0, 8)
  if (!raw) return '-'
  const text = String(raw)
  return text.length === 8 ? `${text.slice(0, 4)}-${text.slice(4, 6)}-${text.slice(6, 8)}` : text
})

async function refreshStatus() {
  loading.value = true
  try {
    const res = await fetchLicenseStatus(() => api.license.getStatus())
    const data = unwrapLicensePayload(res)
    status.licensed = !!data.ok
    status.unavailable = isTransientLicenseStatus(data)
    status.code = data.code || ''
    status.message = data.message || ''
    status.data = data
    status.checkedAt = data.checkedAt || data.checked_at || ''
    machineCode.value = data.machineCode?.machineCode || data.machineCode?.clientCode?.[1] || ''
  } catch (e) {
    status.unavailable = true
    status.message = e?.response?.data?.message || e?.message || t('授权服务暂时不可用')
  } finally {
    loading.value = false
  }
}

async function fetchMachineCode() {
  loading.value = true
  try {
    const res = await api.license.getMachineCode()
    const data = unwrapLicensePayload(res)
    machineCode.value = data.machineCode || data.clientCode?.[1] || ''
    if (!machineCode.value) {
      message.error(t('获取机器码失败'))
      return
    }
    message.success(t('机器码已获取'))
  } catch (e) {
    message.error(e?.response?.data?.message || e?.message || t('获取机器码失败'))
  } finally {
    loading.value = false
  }
}

async function activateLicense() {
  if (!licenseCode.value.trim()) {
    message.warning(t('请输入授权码'))
    return
  }
  activating.value = true
  try {
    const res = await api.license.activate({
      lic: licenseCode.value.trim(),
    })
    const result = unwrapLicensePayload(res)
    if (result.ok !== true) {
      message.error(result.message || t('授权失败'))
      return
    }
    message.success(t('授权已提交'))
    invalidateLicenseStatus()
    await refreshStatus()
    if (status.licensed) {
      emit('licensed', status)
    }
  } catch (e) {
    message.error(e?.response?.data?.message || e?.message || t('授权失败'))
  } finally {
    activating.value = false
  }
}

onMounted(async () => {
  await refreshStatus()
})
</script>

<template>
  <div class="settings-panel">
    <div class="panel-header">
      <h2>{{ $t('产品授权') }}</h2>
      <p>{{ $t('查看授权状态、获取机器码并提交授权码。') }}</p>
    </div>

    <div class="panel-body">
      <div class="section">
        <div class="row">
          <span>{{ $t('授权状态') }}</span>
          <strong>{{ status.unavailable ? $t('状态待确认') : (status.licensed ? $t('已授权') : $t('未授权')) }}</strong>
        </div>
        <div class="row">
          <span>{{ $t('到期日期') }}</span>
          <strong>{{ expireText }}</strong>
        </div>
        <div class="row">
          <span>{{ $t('项目数') }}</span>
          <strong>{{ licenseInfo.projectLimit ?? '-' }}</strong>
        </div>
        <div class="row">
          <span>{{ $t('剩余时间') }}</span>
          <strong>{{ remainingText }}</strong>
        </div>
      </div>

      <div class="section">
        <div class="section-head">
          <h3>{{ $t('机器码') }}</h3>
          <div class="machine-code-actions">
            <button type="button" @click="fetchMachineCode" :disabled="loading">{{ $t('获取机器码') }}</button>
            <button type="button" :disabled="loading || !machineCode" :aria-expanded="showMachineQr && !!machineCode"
                    @click="showMachineQr = !showMachineQr">
              {{ showMachineQr && machineCode ? $t('收起二维码') : $t('查看二维码') }}
            </button>
          </div>
        </div>
        <textarea :value="machineCode" readonly rows="3" :aria-label="$t('机器码')" />
        <div v-if="showMachineQr && machineCode" class="machine-code-qr">
          <QRCode v-if="qrByteLength <= 2953" :value="machineCode" type="svg" :size="300"
                  :error-level="qrByteLength <= 2331 ? 'M' : 'L'" color="#000" bg-color="#fff"
                  :bordered="false" role="img" :aria-label="$t('机器码二维码')" />
          <p v-else role="status">{{ $t('机器码太长，请从上方文本框复制完整内容。') }}</p>
        </div>
      </div>

      <div class="section">
        <div class="section-head">
          <h3>{{ $t('授权码激活') }}</h3>
          <button @click="refreshStatus" :disabled="loading">{{ $t('刷新状态') }}</button>
        </div>
        <textarea v-model="licenseCode" rows="4" :placeholder="$t('粘贴授权码')" />
        <button class="primary" @click="activateLicense" :disabled="activating">{{ $t('提交授权') }}</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.settings-panel { background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; overflow: hidden; }
.panel-header { padding: 24px; border-bottom: 1px solid #e2e8f0; }
.panel-header h2 { margin: 0 0 8px; font-size: 18px; }
.panel-header p { margin: 0; color: #64748b; font-size: 14px; }
.panel-body { padding: 24px; display: grid; gap: 20px; }
.section { border: 1px solid #e2e8f0; border-radius: 8px; padding: 16px; }
.section-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.machine-code-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.machine-code-actions button:disabled { opacity: .5; cursor: not-allowed; }
.machine-code-qr { background: #fff; padding: 20px; display: flex; justify-content: center; }
.machine-code-qr :deep(.ant-qrcode) { max-width: 100%; height: auto !important; aspect-ratio: 1; }
.machine-code-qr :deep(svg) { width: 100%; height: auto; }
.section-head h3 { margin: 0; font-size: 15px; }
.row { display: flex; justify-content: space-between; gap: 16px; padding: 8px 0; border-bottom: 1px solid #f1f5f9; }
.row:last-child { border-bottom: 0; }
textarea { width: 100%; box-sizing: border-box; border: 1px solid #cbd5e1; border-radius: 6px; padding: 10px; resize: vertical; font-family: monospace; }
button { border: 1px solid #cbd5e1; background: #fff; border-radius: 6px; padding: 6px 12px; cursor: pointer; }
button.primary { margin-top: 12px; background: #111827; color: #fff; border-color: #111827; }
</style>
