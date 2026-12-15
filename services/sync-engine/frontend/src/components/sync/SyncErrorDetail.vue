<template>
  <section v-if="text" class="sync-error-detail" role="region" :aria-label="title">
    <div class="sync-error-heading">
      <strong>{{ title }}</strong>
      <a-button size="small" :loading="copying" @click="copyError">复制错误详情</a-button>
    </div>
    <p class="sync-error-summary">{{ summary }}</p>
    <details :open="defaultOpen" @toggle="expanded = $event.target.open">
      <summary>{{ expanded ? '收起错误详情' : '展开错误详情' }}</summary>
      <pre tabindex="0" aria-label="完整错误详情">{{ text }}</pre>
    </details>
  </section>
</template>

<script setup>
import { computed, ref } from 'vue'
import { message } from 'ant-design-vue'

const props = defineProps({
  text: { type: String, default: '' },
  title: { type: String, default: '失败原因' },
  defaultOpen: { type: Boolean, default: false },
})
const expanded = ref(props.defaultOpen)
const copying = ref(false)
const summary = computed(() => String(props.text).split('\n')[0].slice(0, 280))

async function copyError() {
  copying.value = true
  try {
    let copied = false
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(props.text)
        copied = true
      }
    } catch { /* HTTP intranet pages and denied clipboard permissions use the fallback below. */ }
    if (!copied) {
      const previousFocus = document.activeElement
      const field = document.createElement('textarea')
      field.value = props.text
      field.readOnly = true
      field.style.cssText = 'position:fixed;top:0;left:0;opacity:0;pointer-events:none'
      document.body.appendChild(field)
      try {
        field.focus()
        field.select()
        copied = document.execCommand('copy')
      } finally {
        field.remove()
        previousFocus?.focus?.({ preventScroll: true })
      }
    }
    if (!copied) throw new Error('copy failed')
    message.success('错误详情已复制')
  } catch {
    message.warning('复制失败，请展开详情后手动选择复制')
  } finally {
    copying.value = false
  }
}
</script>

<style scoped>
.sync-error-detail {
  min-width: 0;
  margin: 12px 0;
  padding: 12px;
  border: 1px solid #fecaca;
  border-radius: 10px;
  background: #fef2f2;
  color: #991b1b;
  font-size: 12px;
}
.sync-error-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}
.sync-error-summary { margin: 8px 0; overflow-wrap: anywhere; }
summary { cursor: pointer; width: fit-content; }
pre {
  margin: 10px 0 0;
  padding: 10px;
  max-height: 320px;
  overflow: auto;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  background: #fff;
  border-radius: 6px;
  font-size: 11px;
  line-height: 1.65;
}
</style>
