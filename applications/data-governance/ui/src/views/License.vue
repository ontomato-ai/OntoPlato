<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import SystemLicensePanel from '@/components/system-settings/SystemLicensePanel.vue'

const route = useRoute()
const router = useRouter()

const redirectTarget = computed(() => {
  const raw = route.query.redirect
  if (Array.isArray(raw)) return raw[0] || '/platform'
  return raw || '/platform'
})

function handleLicensed() {
  router.replace(redirectTarget.value)
}
</script>

<template>
  <main class="license-page">
    <section class="license-shell">
      <div class="license-header">
        <div>
          <p class="eyebrow">Product License</p>
          <h1>{{ $t('产品授权') }}</h1>
        </div>
        <button class="back-btn" type="button" @click="router.replace('/platform')"> {{ $t('返回平台') }} </button>
      </div>
      <SystemLicensePanel @licensed="handleLicensed" />
    </section>
  </main>
</template>

<style scoped>
.license-page {
  min-height: 100vh;
  background: #f6f8fb;
  color: #111827;
  padding: 40px 24px;
}

.license-shell {
  width: min(980px, 100%);
  margin: 0 auto;
}

.license-header {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 20px;
}

.eyebrow {
  margin: 0 0 6px;
  font-size: 12px;
  letter-spacing: 0;
  color: #64748b;
  text-transform: uppercase;
}

h1 {
  margin: 0;
  font-size: 28px;
  line-height: 1.2;
  font-weight: 700;
}

.back-btn {
  border: 1px solid #cbd5e1;
  background: #fff;
  color: #334155;
  border-radius: 6px;
  padding: 8px 14px;
  cursor: pointer;
}

@media (max-width: 640px) {
  .license-page {
    padding: 24px 12px;
  }

  .license-header {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
