<template>
  <a-modal
    :open="open"
    :title="$t('记录风险豁免')"
    width="min(680px, calc(100vw - 32px))"
    :confirm-loading="loading"
    :ok-button-props="{ disabled: !canSubmit }"
    :ok-text="$t('确认并记录')"
    :cancel-text="$t('取消')"
    :destroy-on-close="false"
    wrap-class-name="workbench-release-waiver-modal"
    @update:open="$emit('update:open', $event)"
    @ok="handleSubmit"
  >
    <div class="release-waiver-shell">
      <a-alert
        type="warning"
        show-icon
        :message="$t('确认后会立即生成风险豁免记录。')"
        :description="$t('记录将绑定当前待提交版本、本次检查结果和操作人。')"
      />
      <a-alert
        v-if="snapshotBindingError"
        type="error"
        show-icon
        :message="snapshotBindingError"
      />

      <div class="release-waiver-summary">
        <div>
          <span>{{ $t('待提交版本') }}</span>
          <strong>{{ candidate?.version || '-' }}</strong>
        </div>
        <div>
          <span>{{ $t('发布检查') }}</span>
          <strong>{{ releaseQualityLabel(candidate?.release_quality_status || snapshot?.quality_status) }}</strong>
        </div>
        <div>
          <span>{{ $t('记录范围') }}</span>
          <strong>{{ $t('\u007b0\u007d 个问题', [displayFindings.length]) }}</strong>
        </div>
      </div>

      <section class="release-waiver-problems">
        <strong>{{ $t('本次记录的问题') }}</strong>
        <div v-if="displayFindings.length" class="release-waiver-findings">
          <div
            v-for="finding in displayFindings"
            :key="finding.id || finding.finding_hash"
            class="release-waiver-finding"
          >
            <strong>{{ problem(finding).title }}</strong>
            <small v-if="findingLabel(finding)">{{ findingLabel(finding) }}</small>
            <span>{{ problem(finding).fact }}</span>
            <small v-if="finding.rule_owner">{{ $t('规则归属') }}：{{ finding.rule_owner }}</small>
            <small v-if="finding.change_basis">{{ $t('判断依据') }}：{{ finding.change_basis }}</small>
          </div>
        </div>
        <span v-else class="release-waiver-empty">{{ $t('当前没有可以记录豁免的问题。') }}</span>
        <small>{{ $t('系统会记录全部可豁免问题，不能缩小记录范围。') }}</small>
      </section>

      <a-form layout="vertical">
        <a-form-item :label="$t('豁免说明（选填）')">
          <a-textarea
            v-model:value="reason"
            :maxlength="1000"
            show-count
            :rows="3"
            :placeholder="$t('说明接受这些风险的原因，保存后会随本次豁免记录留痕')"
          />
        </a-form-item>
      </a-form>
    </div>
  </a-modal>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import {
  compactReleaseProblemFindings,
  releaseFindingSubject,
  releaseProblemPresentation,
  releaseQualityLabel,
} from './releaseValidationPresentation.js'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  candidate: { type: Object, default: null },
  snapshot: { type: Object, default: null },
  findings: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
})

const emit = defineEmits(['update:open', 'submit'])
const reason = ref('')
watch(() => [props.open, props.candidate?.id, props.snapshot?.id], () => { reason.value = '' })

const normalizedFindings = computed(() => (Array.isArray(props.findings) ? props.findings : []))
const waivableFindings = computed(() => normalizedFindings.value.filter(finding => {
  const status = String(finding?.status || '').toLowerCase()
  const severity = String(finding?.severity || '').toLowerCase()
  return status === 'failed'
    && severity === 'error'
    && finding?.waivable
    && (finding?.blocks_version_publish || finding?.blocks_data_sync)
}))
const requiredFindingIds = computed(() => waivableFindings.value
  .map(finding => Number(finding.id))
  .filter(id => Number.isInteger(id) && id > 0))
const displayFindings = computed(() => compactReleaseProblemFindings(waivableFindings.value))
const snapshotId = computed(() => Number(props.snapshot?.id || props.candidate?.active_validation_snapshot_id || 0))
const snapshotHash = computed(() => String(props.snapshot?.snapshot_hash || props.candidate?.validation_snapshot_hash || '').trim())
const snapshotBindingError = computed(() => {
  if (!snapshotId.value) return t('缺少最近一次检查记录，请先重新执行发布检查。')
  if (!snapshotHash.value) return t('检查结果不完整，请重新执行发布检查后再记录。')
  return ''
})
const canSubmit = computed(() => (
  !snapshotBindingError.value
  && !props.loading
  && requiredFindingIds.value.length > 0
))

function problem(finding) {
  return releaseProblemPresentation(finding)
}

/** 问题标识：结构化映射目标优先，否则退回明细里的对象/关系键名（同根因多条要靠它区分）。 */
function findingLabel(finding) {
  return problem(finding).target || releaseFindingSubject(finding)
}

function handleSubmit() {
  if (!canSubmit.value) return
  emit('submit', {
    validation_snapshot_id: snapshotId.value,
    validation_snapshot_hash: snapshotHash.value,
    finding_ids: requiredFindingIds.value,
    reason: reason.value.trim(),
  })
}
</script>

<style scoped>
.release-waiver-shell {
  display: grid;
  gap: 14px;
  max-height: min(72vh, 680px);
  min-height: 0;
  overflow-y: auto;
  padding-right: 4px;
}

.release-waiver-summary {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
  padding: 2px 0 12px;
  border-bottom: 1px solid #e2e8f0;
}

.release-waiver-summary > div {
  min-width: 0;
  display: grid;
  gap: 3px;
}

.release-waiver-summary span,
.release-waiver-problems small {
  color: #64748b;
  font-size: 11px;
}

.release-waiver-summary strong {
  color: #0f172a;
  font-size: 12px;
  overflow-wrap: anywhere;
}

.release-waiver-problems {
  display: grid;
  gap: 7px;
}

.release-waiver-problems > strong {
  color: #0f172a;
  font-size: 13px;
}

.release-waiver-findings {
  display: grid;
  max-height: 170px;
  overflow-y: auto;
  border-top: 1px solid #e2e8f0;
  border-bottom: 1px solid #e2e8f0;
}

.release-waiver-finding {
  min-width: 0;
  display: grid;
  gap: 2px;
  padding: 8px 0;
  border-top: 1px solid #f1f5f9;
}

.release-waiver-finding:first-child { border-top: 0; }
.release-waiver-finding strong { color: #334155; font-size: 12px; }
.release-waiver-finding small { color: #64748b; font-size: 11px; overflow-wrap: anywhere; }
.release-waiver-finding span { color: #64748b; font-size: 11px; line-height: 1.45; overflow-wrap: anywhere; }
.release-waiver-empty { color: #94a3b8; font-size: 12px; }
@media (max-width: 640px) {
  .release-waiver-summary { grid-template-columns: 1fr; }
}
</style>
