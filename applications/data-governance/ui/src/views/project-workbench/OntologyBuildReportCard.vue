<template>
  <div class="build-report-card">
    <strong>{{ data.objectLabel }}</strong>
    <p class="build-report-summary">{{ data.rationale || $t('对象定义中尚未说明这个对象代表的业务事项。') }}</p>
    <div class="build-report-object">
      <span>{{ $t('属性') }} {{ data.attributeCount }}</span>
      <span>{{ $t('取值已配置') }} {{ data.mappedAttributeCount }}
      </span>
      <span>{{ $t('规则已就绪') }} {{ data.executableAttributeCount }}</span>
      <span>{{ $t('关系') }} {{ data.relations.length }}</span>
      <span v-if="data.gapItems.length">{{ $t('待补充') }} {{ data.gapItems.length }}</span>
    </div>
    <footer class="build-report-actions">
      <a-button size="small" type="primary" @click="openReport">{{ $t('查看对象报告') }}</a-button>
      <a-dropdown>
        <a-button size="small">{{ $t('导出映射') }}</a-button>
        <template #overlay><a-menu @click="handleExportClick">
          <a-menu-item key="export_lineage_spec">{{ $t('映射规范 JSON') }}</a-menu-item>
          <a-menu-item key="export_lineage_instances">{{ $t('实例血缘 NDJSON') }}</a-menu-item>
        </a-menu></template>
      </a-dropdown>
    </footer>
    <a-modal v-model:open="open" :width="760" :title="`${data.objectLabel} · ${$t('对象建设报告')}`" wrap-class-name="object-build-report-modal">
      <article class="object-report-body">
        <section><h3>{{ $t('对象定义') }}</h3><p>{{ data.objectName }} · {{ data.rationale || $t('对象定义中尚未说明这个对象代表的业务事项。') }}</p><small v-if="data.basis">{{ $t('依据来源') }}：{{ $t(data.basis) }}</small></section>
        <p v-if="refreshing" role="status">正在读取服务器上已保存的模型…</p>
        <a-alert v-else-if="refreshError" type="warning" message="未能读取最新模型，以下暂为上次加载的结果。" />
        <ObjectPrincipleReview v-if="open" :report="data" :changes="!refreshing && !refreshError ? changes : null" />
        <section><h3>{{ $t('对象关系') }} ({{ data.relations.length }})</h3>
          <dl v-for="rel in data.relations" :key="rel.key"><dt>{{ rel.label }} <small>{{ rel.from }} → {{ rel.to }}</small></dt><dd>{{ rel.rationale || $t('关系定义中尚未说明在什么业务条件下连接两端对象。') }}</dd><dd v-if="rel.basis">{{ $t('依据来源') }}：{{ $t(rel.basis) }}</dd></dl>
        </section>
        <section v-if="data.issues.length"><h3>{{ $t('当前对象的治理待办') }}</h3><ul><li v-for="issue in data.issues" :key="issue">{{ issue }}</li></ul></section>
      </article>
      <template #footer>
        <a-button type="link" @click="openGlobalReport">{{ $t('查看整个本体的报告') }}</a-button>
        <a-button v-if="data.nextActions.length || data.issues.length" :disabled="refreshing || refreshError" type="primary" @click="prepareDraft">{{ $t('让 AI 完善此对象') }}</a-button>
        <a-button @click="open = false">{{ $t('关闭') }}</a-button>
      </template>
    </a-modal>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { t } from '@/i18n'
import { buildObjectReportRepair, changesSinceRepair, rememberReport } from './objectReportRepair.js'
import ObjectPrincipleReview from './ObjectPrincipleReview.vue'

const props = defineProps({ section: { type: Object, required: true } })
const emit = defineEmits(['section-action'])
const data = computed(() => props.section.data)
const open = ref(false)
const refreshing = ref(false), refreshError = ref(false)
const changes = computed(() => open.value ? changesSinceRepair(data.value) : null)
let request = 0
watch(() => JSON.stringify([data.value.projectId,data.value.ontologyId,data.value.objectName]), () => { ++request; open.value = false; refreshing.value = false })
async function openReport() {
  const ticket = ++request
  open.value = true; refreshError.value = false
  if (!data.value.refreshReport) return
  refreshing.value = true
  try {
    const model = await data.value.refreshReport(data.value.projectId, data.value.ontologyId)
    if (ticket === request && !model) refreshError.value = true
  } catch { if (ticket === request) refreshError.value = true }
  finally { if (ticket === request) refreshing.value = false }
}
function prepareDraft() {
  rememberReport(data.value)
  open.value = false
  emit('section-action', { key: 'prepare_object_report_draft', label: t('让 AI 完善此对象'), draft: buildObjectReportRepair(data.value) })
}
function openGlobalReport() {
  open.value = false
  emit('section-action', { key: 'open_modeling_report', label: t('查看整个本体的报告') })
}
function handleExportClick({ key }) { emit('section-action', { key, label: t('导出映射') }) }
</script>

<style scoped>
.build-report-card { padding: 12px; border: 1px solid #dbe3ef; border-radius: 10px; background: #fbfcff; }
.build-report-summary { margin: 6px 0; color: #475569; line-height: 1.6; }
.build-report-object, .build-report-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.build-report-object { color: #526074; font-size: 12px; }
.build-report-actions { margin-top: 10px; }
.object-report-body { max-height: 65vh; overflow: auto; overscroll-behavior: contain; overflow-wrap: anywhere; }
.object-report-body section + section { margin-top: 16px; }
.object-report-body h3 { font-size: 14px; margin: 0 0 6px; }
.attribute-report-heading { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.attribute-report-help { color: #586578; line-height: 1.7; }
.object-report-body dd { margin-top: 4px; line-height: 1.7; }
.object-report-body dl { margin: 0; padding: 6px 0; border-bottom: 1px solid #edf0f5; }
.object-report-body dd, .object-report-body small { margin: 0; color: #586578; }
.object-report-body ul { margin: 0; padding-inline-start: 20px; }
</style>
