<script setup>
import { computed } from 'vue'

const props = defineProps({
  dictionary: { type: Object, default: null },
  allowedValues: { type: [Array, Object], default: null },
  showAllowedValues: Boolean,
})
const allowed = computed(() => Array.isArray(props.allowedValues) ? props.allowedValues : props.allowedValues?.values || [])
const items = computed(() => props.dictionary?.items || [])
</script>

<template>
  <section v-if="items.length || (showAllowedValues && allowed.length)" class="enum-dictionary-view">
    <div v-if="showAllowedValues && allowed.length" class="enum-dictionary-header">
      <strong>允许值</strong>
      <span class="enum-dictionary-values"><code v-for="(value, index) in allowed" :key="index">{{ value }}</code></span>
    </div>
    <template v-if="items.length">
      <div class="enum-dictionary-header">
        <strong>存储值与业务含义</strong>
        <a-tag :color="dictionary.completeness === 'confirmed' ? 'green' : 'default'">
          {{ dictionary.completeness === 'confirmed' ? '已确认完整' : '已观察，可能不完整' }}
        </a-tag>
      </div>
      <dl class="enum-dictionary-list">
        <div v-for="(item, index) in items" :key="index">
          <dt><code>{{ item.value }}</code></dt>
          <dd>{{ item.label }}</dd>
        </div>
      </dl>
    </template>
  </section>
</template>

<style scoped>
.enum-dictionary-view { display: grid; gap: 6px; margin: 6px 0; }
.enum-dictionary-header { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.enum-dictionary-list { display: grid; gap: 5px; max-height: 160px; overflow-y: auto; margin: 0; }
.enum-dictionary-list > div { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 2fr); gap: 8px; background: #f8fafc; border-radius: 6px; padding: 4px 8px; }
.enum-dictionary-list dd { overflow-wrap: anywhere; margin: 0; }
.enum-dictionary-list code, .enum-dictionary-values code { white-space: pre-wrap; overflow-wrap: anywhere; }
.enum-dictionary-values { display: inline-flex; flex-wrap: wrap; gap: 5px; }
.enum-dictionary-values code { background: #f1f5f9; border-radius: 5px; padding: 1px 5px; }
</style>
