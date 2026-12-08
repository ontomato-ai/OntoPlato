<template>
  <component
    :is="inline ? 'div' : 'a-modal'"
    v-bind="panelShellProps"
  >
    <template #title>
      <div class="ontology-issues-modal-title">
        <strong>{{ $t('本体问题清单') }}</strong>
        <span v-if="issueCount">{{ $t('共 \u007b0\u007d 项', [issueCount]) }}</span>
      </div>
    </template>

    <div class="ontology-issues-modal-body">
      <!-- 内联形态（本体模型面板的「问题清单」子视图）没有弹框标题栏，这里补一份同样的标题 -->
      <div
        v-if="inline"
        class="ontology-issues-modal-title ontology-issues-inline-title"
      >
        <strong>{{ $t('本体问题清单') }}</strong>
        <span v-if="issueCount">{{ $t('共 \u007b0\u007d 项', [issueCount]) }}</span>
      </div>
      <section
        v-if="verdict"
        class="ontology-issues-verdict"
        :class="`ontology-issues-verdict--${verdict.level}`"
        :aria-label="$t('本体质量结论')"
      >
        <div class="ontology-issues-verdict-copy">
          <strong>{{ verdict.title }}</strong>
          <span>{{ verdict.detail }}</span>
        </div>
        <div class="ontology-issues-verdict-actions">
          <a-button
            v-if="ignoredCount"
            size="small"
            :type="showIgnored ? 'default' : 'link'"
            @click="showIgnored = !showIgnored"
          >
            {{ showIgnored ? $t('隐藏已忽略') : $t('已忽略 \u007b0\u007d 项', [ignoredCount]) }}
          </a-button>
          <a-button
            v-if="pendingCount"
            type="primary"
            size="small"
            @click="emitAiHandle(pendingIssues)"
          >
            <AiSparkleIcon /> {{ $t('交 AI 处理（\u007b0\u007d）', [pendingCount]) }} </a-button>
        </div>
      </section>

      <div v-if="visibleGroups.length" class="ontology-issue-groups">
        <div class="ontology-issues-summary">
          <span>{{ $t('\u007b0\u007d 类问题', [visibleGroups.length]) }}</span>
          <span v-if="highRiskCount" class="is-error">{{ $t('高风险 \u007b0\u007d 项', [highRiskCount]) }}</span>
          <span v-if="pendingCount">{{ $t('待处理 \u007b0\u007d 项', [pendingCount]) }}</span>
        </div>

        <a-tabs v-model:active-key="activeIssueTab" class="ontology-issue-tabs" size="small">
          <a-tab-pane v-for="group in visibleGroups" :key="group.key">
            <template #tab>
              <span class="ontology-issue-tab-label">
                {{ group.label }}
                <em>{{ group.count }}</em>
              </span>
            </template>

            <section class="ontology-issue-group">
              <div class="ontology-issue-list">
              <article
                v-for="issue in group.items"
                :key="issue.key"
                class="ontology-issue-row"
                :class="[`ontology-issue-row--${issue.tone}`, { 'is-ignored': isIgnoredIssue(issue) }]"
              >
                <div class="ontology-issue-row-head">
                  <div class="ontology-issue-heading">
                    <span class="ontology-issue-level">{{ issue.levelLabel }}</span>
                    <strong>{{ issue.title }}</strong>
                    <a-tag v-if="isIgnoredIssue(issue)" color="default">{{ $t('已忽略') }}</a-tag>
                  </div>
                </div>

                <div v-if="issue.locationParts.length" class="ontology-issue-location">
                  <span
                    v-for="part in issue.locationParts"
                    :key="part.label"
                    class="ontology-issue-location__chip"
                  >
                    <em>{{ part.label }}</em>{{ part.value }}
                  </span>
                </div>
                <div v-else-if="issue.location" class="ontology-issue-location ontology-issue-location--plain">
                  {{ issue.locationLabel }}：{{ issue.location }}
                </div>

                <dl class="ontology-issue-facts">
                  <div>
                    <dt>{{ $t('问题') }}</dt>
                    <dd>{{ issue.problem }}</dd>
                  </div>
                  <div>
                    <dt>{{ $t('影响') }}</dt>
                    <dd>{{ issue.impact }}</dd>
                  </div>
                  <div v-if="issue.context.length">
                    <dt>{{ $t('依据') }}</dt>
                    <dd>{{ issue.context.join('；') }}</dd>
                  </div>
                  <div class="ontology-issue-action">
                    <dt>{{ $t('处理方式') }}</dt>
                    <dd>{{ issue.action }}</dd>
                  </div>
                </dl>

                <div class="ontology-issue-row-actions">
                  <a-button
                    v-if="canLocateIssue(issue)"
                    type="link"
                    size="small"
                    @click="$emit('locate', issue)"
                  > {{ $t('定位') }} </a-button>
                  <a-button type="link" size="small" @click="emitAiHandle([issue])">
                    <AiSparkleIcon /> {{ $t('AI 处理') }} </a-button>
                  <a-button
                    v-if="!isIgnoredIssue(issue)"
                    type="link"
                    size="small"
                    :disabled="!issue.issueKey"
                    :title="issue.issueKey ? '' : $t('该问题没有可持久化的标识，无法标记忽略')"
                    @click="$emit('disposition', { issue, status: 'ignored' })"
                  > {{ $t('忽略') }} </a-button>
                  <a-button
                    v-else
                    type="link"
                    size="small"
                    @click="$emit('disposition', { issue, status: 'reopen' })"
                  > {{ $t('重新打开') }} </a-button>
                </div>
              </article>
              </div>
            </section>
          </a-tab-pane>
        </a-tabs>
      </div>
      <a-empty
        v-else
        :description="showIgnored && issueCount ? $t('没有符合当前展示条件的问题。') : $t('当前没有需要优先处理的问题')"
      />
    </div>
  </component>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import AiSparkleIcon from '@/components/icons/AiSparkleIcon.vue'
import { buildOntologyIssueGroups } from './ontologyIssuePresentation.js'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  issues: { type: Array, default: () => [] },
  /**
   * 内联形态（方案 §10.6/§10.9 ⑥）：本体模型面板的「问题清单」子视图直接内嵌本组件，
   * 不再开弹框。同一份内容两处复用——不复制第二套展示逻辑。
   */
  inline: { type: Boolean, default: false },
})

/** 弹框形态的壳属性；内联形态下换成普通容器，内容完全一致。 */
const panelShellProps = computed(() => (props.inline
  ? { class: 'ontology-issues-inline' }
  : {
      open: props.open,
      width: 'min(960px, calc(100vw - 32px))',
      footer: null,
      destroyOnClose: false,
      wrapClassName: 'workbench-ontology-issues-modal',
      'onUpdate:open': value => emit('update:open', value),
    }))

const emit = defineEmits(['update:open', 'locate', 'ai-handle', 'disposition'])

const groupedIssues = computed(() => buildOntologyIssueGroups(props.issues))
const activeIssueTab = ref('')
const showIgnored = ref(false)
const allIssueItems = computed(() => groupedIssues.value.flatMap(group => group.items))
const ignoredCount = computed(() => allIssueItems.value.filter(isIgnoredIssue).length)
const pendingIssues = computed(() => allIssueItems.value.filter(issue => !isIgnoredIssue(issue)))
const pendingCount = computed(() => pendingIssues.value.length)
const issueCount = computed(() => allIssueItems.value.length)
const highRiskCount = computed(() => pendingIssues.value.filter(issue => issue.tone === 'error').length)
const visibleGroups = computed(() => groupedIssues.value
  .map(group => ({
    ...group,
    items: group.items.filter(issue => showIgnored.value || !isIgnoredIssue(issue)),
  }))
  .filter(group => group.items.length)
  .map(group => ({ ...group, count: group.items.length })))

const verdict = computed(() => {
  if (!issueCount.value) return null
  if (!pendingCount.value) {
    return {
      level: 'success',
      title: t('本体问题已全部处置'),
      detail: t('待处理问题为 0；已忽略的问题可以随时重新打开。'),
    }
  }
  const blockingText = highRiskCount.value ? t('{0} 项高风险、', [highRiskCount.value]) : ''
  return {
    level: highRiskCount.value ? 'danger' : 'warning',
    title: t('本体质量待处理：{0}共 {1} 项问题', [blockingText, pendingCount.value]),
    detail: t('可以逐条定位修复、交给 AI 处理；确认不处理的问题可以标记忽略，之后随时恢复。'),
  }
})

function isIgnoredIssue(issue = {}) {
  return String(issue?.status || '').includes('忽略') || issue?.disposition?.status === 'ignored'
}

function canLocateIssue(issue = {}) {
  return Boolean(
    issue.ontologyObjectKey || issue.ontologyObjectName
    || issue.attributeKey || issue.attributeName
    || issue.relationshipKey
    || (issue.datasourceId && issue.tableName),
  )
}

function emitAiHandle(issues = []) {
  const targets = (issues || []).filter(Boolean)
  if (!targets.length) return
  emit('ai-handle', targets)
}

watch(visibleGroups, (groups) => {
  if (!groups.some(group => group.key === activeIssueTab.value)) {
    activeIssueTab.value = groups[0]?.key || ''
  }
}, { immediate: true })

watch(() => props.open, (nextOpen) => {
  if (nextOpen) showIgnored.value = false
})
</script>

<style scoped>
/* 内联形态（本体模型面板的「问题清单」子视图，方案 §10.6/§10.9 ⑥）：
   同一个组件在画布容器里占满剩余空间，内容与弹框完全一致。 */
.ontology-issues-inline {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #fff;
}

.ontology-issues-inline .ontology-issues-modal-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
}

.ontology-issues-inline-title {
  padding: 10px 12px 8px;
}

.ontology-issues-modal-title {
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.ontology-issues-modal-title strong {
  color: #0f172a;
  font-size: 16px;
}

.ontology-issues-modal-title span {
  color: #64748b;
  font-size: 12px;
  font-weight: 400;
}

.ontology-issues-modal-body {
  max-height: min(640px, calc(88vh - 96px));
  padding: 2px 0 4px;
  overflow: auto;
}

.ontology-issues-verdict {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  margin: 2px 0 10px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 4px;
  background: #fff;
}

.ontology-issues-verdict--danger { border-color: #dc2626; }
.ontology-issues-verdict--warning { border-color: #d97706; }
.ontology-issues-verdict--success { border-color: #16a34a; }

.ontology-issues-verdict-copy {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.ontology-issues-verdict-copy strong {
  color: #0f172a;
  font-size: 13px;
  line-height: 20px;
}

.ontology-issues-verdict-copy span {
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.ontology-issues-verdict-actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
}

.ontology-issue-groups {
  min-width: 0;
}

.ontology-issues-summary {
  min-height: 32px;
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 0 4px 10px;
  border-bottom: 1px solid #e2e8f0;
  color: #64748b;
  font-size: 12px;
}

.ontology-issues-summary .is-error {
  color: #b91c1c;
}

.ontology-issue-tabs {
  min-width: 0;
}

.ontology-issue-tab-label {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.ontology-issue-tab-label em {
  min-width: 17px;
  padding: 0 4px;
  border-radius: 9px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 11px;
  font-style: normal;
  line-height: 17px;
  text-align: center;
}

.ontology-issue-tabs :deep(.ant-tabs-nav) {
  margin: 0 0 2px;
}

.ontology-issue-tabs :deep(.ant-tabs-tab) {
  padding: 8px 4px;
}

.ontology-issue-list {
  min-width: 0;
}

.ontology-issue-row {
  min-width: 0;
  display: grid;
  gap: 9px;
  padding: 12px 4px 13px;
  background: #fff;
}

.ontology-issue-row.is-ignored {
  background: #fafafa;
}

.ontology-issue-row.is-ignored .ontology-issue-heading,
.ontology-issue-row.is-ignored .ontology-issue-facts {
  opacity: .68;
}

.ontology-issue-row + .ontology-issue-row {
  border-top: 1px solid #edf1f5;
}

.ontology-issue-row-head {
  min-width: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
}

.ontology-issue-heading {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 9px;
}

.ontology-issue-heading strong {
  min-width: 0;
  overflow: hidden;
  color: #1e293b;
  font-size: 13px;
  line-height: 20px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ontology-issue-level {
  flex: 0 0 auto;
  min-width: 48px;
  display: inline-flex;
  justify-content: center;
  padding: 2px 6px;
  border-radius: 4px;
  background: #fff7ed;
  color: #b45309;
  font-size: 11px;
  font-weight: 700;
  line-height: 17px;
  white-space: nowrap;
}

.ontology-issue-row--error .ontology-issue-level {
  background: #fef2f2;
  color: #b91c1c;
}

.ontology-issue-row--info .ontology-issue-level {
  background: #eff6ff;
  color: #1d4ed8;
}

.ontology-issue-location {
  min-width: 0;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 6px;
  margin: 0 0 0 57px;
}

.ontology-issue-location__chip {
  max-width: 100%;
  display: inline-flex;
  align-items: baseline;
  gap: 5px;
  padding: 1px 8px;
  border-radius: 10px;
  background: #f8fafc;
  color: #334155;
  font-size: 12px;
  line-height: 19px;
  overflow-wrap: anywhere;
}

.ontology-issue-location__chip em {
  color: #94a3b8;
  font-size: 11px;
  font-style: normal;
}

.ontology-issue-location--plain {
  color: #475569;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
  line-height: 18px;
  overflow-wrap: anywhere;
}

.ontology-issue-facts {
  min-width: 0;
  display: grid;
  gap: 3px;
  margin: 0 0 0 57px;
}

.ontology-issue-facts > div {
  min-width: 0;
  display: grid;
  grid-template-columns: 56px minmax(0, 1fr);
  gap: 8px;
}

.ontology-issue-facts dt,
.ontology-issue-facts dd {
  margin: 0;
  font-size: 12px;
  line-height: 19px;
}

.ontology-issue-facts dt {
  color: #64748b;
  font-weight: 600;
}

.ontology-issue-facts dd {
  color: #475569;
}

.ontology-issue-action dd {
  color: #334155;
}

.ontology-issue-row-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 14px;
  margin: 2px 0 0 57px;
}

.ontology-issue-row-actions :deep(.ant-btn) {
  padding: 0;
  height: auto;
  font-size: 11px;
}

@media (max-width: 560px) {
  .ontology-issues-modal-title {
    align-items: flex-start;
    flex-direction: column;
    gap: 2px;
  }

  .ontology-issues-verdict {
    align-items: flex-start;
    flex-direction: column;
  }

  .ontology-issue-row-head {
    align-items: flex-start;
    flex-direction: column;
    gap: 4px;
  }

  .ontology-issue-heading strong {
    white-space: normal;
  }

  .ontology-issue-facts {
    margin-left: 0;
  }

  .ontology-issue-row-actions {
    margin-left: 0;
  }
}
</style>
