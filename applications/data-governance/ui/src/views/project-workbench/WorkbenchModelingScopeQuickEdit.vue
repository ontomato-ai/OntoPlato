<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { t } from '@/i18n'

const props = defineProps({
  anchor: { type: Object, default: () => ({ x: 0, y: 0 }) },
  node: { type: Object, default: null },
  open: { type: Boolean, default: false },
  previewing: { type: Boolean, default: false },
  saving: { type: Boolean, default: false },
  scope: { type: Object, default: () => ({}) },
})

const emit = defineEmits([
  'confirm-save',
  'review-reference',
  'preview-impact',
  'refresh-scope',
  'update:open',
])

const directState = ref('inherit')
const impact = ref(null)
const reviewRefs = ref(false)
const needsDecision = computed(() => impact.value?.feedback?.disposition === 'needs_decision')
let generation = 0
let previewTimer
const panelRef = ref(null)
const reason = ref('')
const revisionConflict = ref(false)
const options = [
  { label: t('继承'), value: 'inherit' },
  { label: t('参与'), value: 'include' },
  { label: t('排除'), value: 'exclude' },
]
const panelStyle = computed(() => {
  const width = 340
  const height = impact.value ? 340 : 286
  const viewportWidth = typeof window === 'undefined' ? 1440 : window.innerWidth
  const viewportHeight = typeof window === 'undefined' ? 900 : window.innerHeight
  return {
    left: `${Math.max(12, Math.min(Number(props.anchor?.x || 0) + 8, viewportWidth - width - 12))}px`,
    top: `${Math.max(12, Math.min(Number(props.anchor?.y || 0) + 8, viewportHeight - height - 12))}px`,
  }
})
const baselineState = computed(() => props.node?.modelingScope?.directState || 'inherit')
const baselineReason = computed(() => String(props.node?.modelingScope?.reason || '').trim())
const editable = computed(() => Boolean(props.node) && props.scope?.can_edit === true)
// 原因只做留痕（2026-09-16 用户拍板）：不再要求「排除/参与例外必须填原因」才能预览或保存。
const canPreview = computed(() => editable.value)
const changed = computed(() => (
  directState.value !== baselineState.value
  || (directState.value !== 'inherit' && reason.value.trim() !== baselineReason.value)
))
const canSave = computed(() => editable.value && changed.value && !revisionConflict.value && Boolean(impact.value?.impact_hash))

watch(() => [props.open, props.node?.key], ([open]) => {
  if (!open) return
  directState.value = props.node?.modelingScope?.directState || 'inherit'
  reason.value = props.node?.modelingScope?.reason || ''
  impact.value = null
  revisionConflict.value = false
}, { immediate: true })

watch([directState, reason, () => props.node?.key, () => props.open, () => props.scope?.revision], () => {
  generation++; clearTimeout(previewTimer)
  impact.value = null; reviewRefs.value = false; revisionConflict.value = false
  if (props.open && props.scope?.inline_preview !== false && changed.value && canPreview.value) previewTimer = setTimeout(preview, 250)
}, { flush: 'sync' })

// 点面板外面或按 Esc 直接关闭：这是轻量浮层，不弹「放弃编辑」确认。
function handlePointerDown(event) {
  const panel = panelRef.value
  if (panel && event.target instanceof Node && panel.contains(event.target)) return
  emit('update:open', false)
}

function handleKeydown(event) {
  if (event.key === 'Escape') emit('update:open', false)
}

watch(() => props.open, (open) => {
  if (typeof document === 'undefined') return
  if (open) {
    document.addEventListener('pointerdown', handlePointerDown, true)
    document.addEventListener('keydown', handleKeydown)
    return
  }
  document.removeEventListener('pointerdown', handlePointerDown, true)
  document.removeEventListener('keydown', handleKeydown)
}, { immediate: true })

onBeforeUnmount(() => {
  generation++; clearTimeout(previewTimer)
  if (typeof document === 'undefined') return
  document.removeEventListener('pointerdown', handlePointerDown, true)
  document.removeEventListener('keydown', handleKeydown)
})

function changePayload() {
  const node = props.node || {}
  return {
    target_type: node.nodeType,
    datasource_id: Number(node.datasourceId || node.rawSource?.id || 0),
    ...(node.nodeType !== 'datasource' ? {
      table_schema_id: Number(node.tableSchemaId || node.raw?.id || 0) || undefined,
      table_name: node.tableName || node.raw?.table_name || undefined,
    } : {}),
    ...(node.nodeType === 'field' ? {
      field_key: node.modelingScope?.fieldKey || node.raw?.source_ref?.physical_key || node.title,
      field_name: node.title || node.raw?.name,
    } : {}),
    direct_state: directState.value,
    reason: reason.value.trim() || undefined,
  }
}

function requestPayload() {
  return {
    changes: [changePayload()],
    expected_revision: Number(props.scope?.revision || 0),
  }
}

function preview() {
  if (!canPreview.value) {
    message.warning(t('当前资源不可编辑建模范围'))
    return
  }
  const current = ++generation
  emit('preview-impact', requestPayload(), {
    onSuccess: (data) => {
      if (current !== generation || !props.open) return
      impact.value = data
    },
    onError: (errorCode) => {
      if (current !== generation) return
      impact.value = null
      if (['scope_revision_conflict', 'scope_impact_changed'].includes(errorCode)) {
        revisionConflict.value = true
      }
    },
  })
}

function save() {
  if (!canSave.value) return
  const payload = requestPayload()
  const body = { ...payload, impact_hash: impact.value.impact_hash,
    ...(needsDecision.value ? {decision: 'apply_with_pending', decision_ref: impact.value.decision_ref} : {}) }
  emit('confirm-save', body, {
    onSuccess: () => emit('update:open', false),
    onError: (errorCode) => {
      if (errorCode === 'scope_decision_required') preview()
      if (['scope_revision_conflict', 'scope_impact_changed'].includes(errorCode)) revisionConflict.value = true
    },
  })
}

function refresh() {
  emit('refresh-scope', {
    onSuccess: () => {
      impact.value = null
      revisionConflict.value = false
    },
  })
}
</script>

<template>
  <Teleport to="body">
    <div
      v-if="open && node"
      ref="panelRef"
      class="modeling-scope-quick-edit"
      :style="panelStyle"
      role="dialog"
      :aria-label="$t('快捷设置本体建模范围')"
    >
      <div class="quick-edit-head">
        <div>
          <strong>{{ $t('设置建模范围') }}</strong>
          <span>{{ node.title }}</span>
        </div>
        <a-button
          type="text"
          size="small"
          :aria-label="$t('关闭快捷设置')"
          @click="emit('update:open', false)"
        >
          ×
        </a-button>
      </div>
      <a-alert
        v-if="revisionConflict"
        type="warning"
        show-icon
        :message="$t('范围已变化，请刷新后重新保存')"
      >
        <template #action>
          <a-button
            size="small"
            @click="refresh"
          > {{ $t('刷新') }} </a-button>
        </template>
      </a-alert>
      <a-segmented
        v-model:value="directState"
        block
        :options="options"
      />
      <a-textarea
        v-model:value="reason"
        :rows="2"
        :maxlength="2000"
        :placeholder="$t('标记原因（可选）')"
      />
      <div
        v-if="impact"
        class="quick-impact"
      >
        <span>{{ $t('\u007b0\u007d 项状态变化', [impact.effective_changes?.length || 0]) }}</span>
        <span>{{ $t('\u007b0\u007d 个后代受影响', [impact.affected_descendant_count || 0]) }}</span>
      </div>
      <div v-if="needsDecision" role="status">
        <strong>{{ impact.feedback.message }}</strong>
        <button type="button" @click="reviewRefs = !reviewRefs">{{ $t('查看受影响引用') }}</button>
        <ul v-if="reviewRefs" class="quick-refs"><li v-for="(ref, i) in impact.feedback.affected_refs" :key="i">{{ [ref.target_key || ref.mapping_key || ref.kind, ref.table_name, ref.field_name].filter(Boolean).join(' · ') }} <button v-if="ref.table_name || ref.mapping_id" type="button" @click="emit('update:open', false); emit('review-reference', ref)">{{ $t('先处理引用') }}</button></li></ul>
      </div>
      <div class="quick-edit-actions">
        <a-button @click="emit('update:open', false)"> {{ needsDecision ? $t('保留来源') : $t('取消') }} </a-button>
        <a-button
          :loading="previewing"
          :disabled="!canPreview"
          @click="preview"
        > {{ $t('预览影响') }} </a-button>
        <a-button
          type="primary"
          :loading="saving"
          :disabled="!canSave"
          @click="save"
        > {{ needsDecision ? $t('仍排除并保留待办') : $t('保存') }} </a-button>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.modeling-scope-quick-edit {
  position: fixed;
  z-index: 1100;
  display: grid;
  width: 340px;
  gap: 12px;
  padding: 14px;
  border: 1px solid #d9dee8;
  border-radius: 6px;
  background: #fff;
  box-shadow: 0 8px 24px rgb(15 23 42 / 16%);
}
.quick-edit-head,
.quick-edit-actions,
.quick-impact { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.quick-edit-head > div { display: grid; min-width: 0; gap: 2px; }
.quick-edit-head span { overflow: hidden; color: #687083; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.quick-impact { color: #687083; font-size: 12px; }
.quick-edit-actions { justify-content: flex-end; flex-wrap: wrap; }
.quick-refs { max-height: 120px; overflow: auto; }
.modeling-scope-quick-edit { max-height: 80vh; overflow: auto; }
</style>
