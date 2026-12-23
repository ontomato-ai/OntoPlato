<template>
  <a-modal
    :open="open"
    :width="760"
    :mask-closable="!committing"
    :closable="!committing"
    :keyboard="!committing"
    wrap-class-name="quick-table-mapping-modal"
    :title="$t('映射为本体对象')"
    :ok-text="okText"
    :ok-button-props="{ disabled: !canCommit, loading: committing }"
    :cancel-text="$t('取消')"
    @ok="handleConfirm"
    @cancel="handleCancel"
  >
    <div class="qtm-body">
      <div v-if="loading" class="qtm-loading">{{ $t('正在按表结构生成映射预览…') }}</div>

      <template v-else>
        <div v-if="loadError" class="qtm-error">
          <ExclamationCircleOutlined />
          <span>{{ loadError }}</span>
        </div>

        <template v-else>
          <!-- 口径说明：这条路是零 AI 的确定性直映，写的是本体工作稿（不是发布） -->
          <p class="qtm-intro"> {{ $t('按确定性 1:1 直映把选中的表写进本体：') }}<b>{{ $t('表 → 对象') }}</b>、<b>{{ $t('列 → 属性') }}</b>、
            <b>{{ $t('主键 → 身份规则') }}</b>、<b>{{ $t('外键 → 关系') }}</b>{{ $t('，不调用大模型，确认后直接写入（本体工作稿）。') }} </p>

          <div class="qtm-summary">
            <span class="qtm-chip">{{ $t('新建对象') }} <b>{{ summary.create_entity_count || 0 }}</b></span>
            <span class="qtm-chip">{{ $t('复用已有对象') }} <b>{{ summary.reuse_entity_count || 0 }}</b></span>
            <span class="qtm-chip">{{ $t('属性') }} <b>{{ summary.attribute_count || 0 }}</b></span>
            <span class="qtm-chip">{{ $t('关系') }} <b>{{ summary.relationship_count || 0 }}</b></span>
            <span v-if="summary.existing_relationship_count" class="qtm-chip is-muted"> {{ $t('已存在关系') }} <b>{{ summary.existing_relationship_count }}</b>{{ $t('（不重写）') }} </span>
            <span v-if="summary.skipped_table_count" class="qtm-chip is-warn"> {{ $t('跳过') }} <b>{{ summary.skipped_table_count }}</b> {{ $t('张表') }} </span>
          </div>

          <div
            v-for="source in datasources"
            :key="source.datasource_id"
            class="qtm-source"
          >
            <div class="qtm-source-head">
              <strong>{{ source.datasource_name || $t('数据来源 \u007b0\u007d', [source.datasource_id]) }}</strong>
              <span class="qtm-source-type">{{ source.datasource_type || '' }}</span>
            </div>

            <div v-if="source.success === false" class="qtm-error">
              <ExclamationCircleOutlined />
              <span>{{ source.error }}</span>
            </div>

            <table v-else-if="source.tables.length" class="qtm-table">
              <thead>
                <tr>
                  <th>{{ $t('数据表') }}</th>
                  <th>{{ $t('本体对象') }}</th>
                  <th>{{ $t('属性') }}</th>
                  <th>{{ $t('状态') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in source.tables" :key="row.table_name">
                  <td class="qtm-cell-table">{{ row.table_name }}</td>
                  <td>
                    <span class="qtm-object-name">{{ row.name_zh }}</span>
                    <span class="qtm-object-key">{{ row.class_name }}</span>
                  </td>
                  <td>
                    {{ row.attribute_count }}
                    <span v-if="row.new_attribute_count && row.existing_entity" class="qtm-cell-note"> {{ $t('（新增 \u007b0\u007d）', [row.new_attribute_count]) }} </span>
                  </td>
                  <td>
                    <span
                      class="qtm-status"
                      :class="row.status === 'reuse' ? 'is-reuse' : 'is-create'"
                    >
                      {{ row.status_label }}
                    </span>
                  </td>
                </tr>
              </tbody>
            </table>

            <div v-if="source.relationships?.length" class="qtm-relations">
              <span class="qtm-relations-title">{{ $t('将建立 \u007b0\u007d 条关系：', [source.relationships.length]) }}</span>
              <span
                v-for="rel in source.relationships"
                :key="rel.candidate_key"
                class="qtm-relation"
              >
                {{ rel.source_table }} → {{ rel.target_table }}（{{ rel.predicate_zh || rel.predicate || $t('归属于') }}）
              </span>
            </div>
          </div>

          <div v-if="skippedTables.length" class="qtm-skipped">
            <div class="qtm-skipped-head">
              <ExclamationCircleOutlined />
              <strong>{{ $t('以下 \u007b0\u007d 张表本次不映射', [skippedTables.length]) }}</strong>
            </div>
            <ul class="qtm-skipped-list">
              <li v-for="item in skippedTables" :key="`${item.datasource_id}-${item.table_name}`">
                <b>{{ item.table_name }}</b>：{{ item.reason }}
              </li>
            </ul>
            <a-button
              v-if="semanticRecognitionDatasourceIds.length"
              size="small"
              @click="emit('run-semantic-recognition', semanticRecognitionDatasourceIds)"
            > {{ $t('先去语义识别（补字段中文语义）再回来映射') }} </a-button>
          </div>

          <div v-if="warnings.length" class="qtm-error">
            <ExclamationCircleOutlined />
            <span>{{ warnings.join('；') }}</span>
          </div>

          <p v-if="!canCommit" class="qtm-blocked"> {{ $t('当前选中的表都没有可写入的对象（见上方「本次不映射」原因），确认按钮已停用。') }} </p>
        </template>
      </template>
    </div>
  </a-modal>
</template>

<script setup>
/**
 * 资源树「表 → 本体对象」一键映射的确认弹窗（用户 2026-09-29）。
 *
 * 事实源是后端只读预览 `POST /v1/ontology/table-mapping-preview`：把选中表会新建/复用
 * 哪些对象、带出哪些关系、哪些表被跳过（建模范围外 / 缺字段说明）如实展示给用户，
 * 确认后再调 `table-mapping-commit` 确定性写入。弹窗自己不做任何命名/关系推导。
 */
import { computed, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { ExclamationCircleOutlined } from '@ant-design/icons-vue'

import api from '@/api'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: 0 },
  ontologyId: { type: [Number, String], default: 0 },
  // [{ datasource_id, datasource_name, table_names: [...] }]
  selections: { type: Array, default: () => [] },
})

const emit = defineEmits(['update:open', 'committed', 'run-semantic-recognition'])

const loading = ref(false)
const committing = ref(false)
const loadError = ref('')
const preview = ref(null)

const summary = computed(() => preview.value?.summary || {})
const datasources = computed(() => preview.value?.datasources || [])
const warnings = computed(() => preview.value?.warnings || [])

const skippedTables = computed(() => {
  const rows = []
  for (const source of datasources.value) {
    for (const item of source.skipped_tables || []) {
      rows.push({
        datasource_id: source.datasource_id,
        datasource_name: source.datasource_name,
        table_name: item.table_name,
        reason: item.reason,
      })
    }
  }
  return rows
})

/** 因「字段缺少正式字段说明」被跳过的数据来源：可以一键去语义识别补齐。 */
const semanticRecognitionDatasourceIds = computed(() => {
  const ids = new Set()
  for (const row of skippedTables.value) {
    if (String(row.reason || '').includes('字段说明')) ids.add(Number(row.datasource_id))
  }
  return Array.from(ids).filter(Boolean)
})

const writableCount = computed(() => (
  Number(summary.value.create_entity_count || 0) + Number(summary.value.reuse_entity_count || 0)
))
const canCommit = computed(() => !loading.value && !loadError.value && writableCount.value > 0)
const okText = computed(() => (
  writableCount.value ? t('确认映射（{0} 个对象）', [writableCount.value]) : t('确认映射')
))

function normalizeSelections(selections = []) {
  return selections
    .map(item => ({
      datasource_id: Number(item.datasource_id || item.datasourceId || 0),
      table_names: (item.table_names || item.tableNames || []).map(name => String(name || '').trim()).filter(Boolean),
    }))
    .filter(item => item.datasource_id && item.table_names.length)
}

async function loadPreview() {
  const selections = normalizeSelections(props.selections)
  preview.value = null
  loadError.value = ''
  if (!props.projectId || !selections.length) {
    loadError.value = t('没有可映射的数据表')
    return
  }
  loading.value = true
  try {
    const response = await api.ontology.previewTableMapping(props.projectId, selections, {
      ontologyId: Number(props.ontologyId || 0),
    })
    const body = response?.data ?? response
    const data = body?.data ?? body
    if (!data || data.success === false) {
      loadError.value = data?.error || body?.message || t('映射预览生成失败')
      return
    }
    preview.value = data
  } catch (error) {
    loadError.value = error?.response?.data?.message || error?.response?.data?.detail || error?.message || t('映射预览生成失败')
  } finally {
    loading.value = false
  }
}

async function handleConfirm() {
  const selections = normalizeSelections(props.selections)
  if (!selections.length || !canCommit.value) return
  committing.value = true
  try {
    const response = await api.ontology.commitTableMapping(props.projectId, selections, {
      ontologyId: Number(props.ontologyId || 0),
    })
    const body = response?.data ?? response
    const data = body?.data ?? body
    const failed = data?.failed || []
    if (failed.length) {
      message.warning(
        t('{0}：{1}', [data?.message || t('部分数据来源映射失败'), failed.map(item => `${item.datasource_name}（${item.error}）`).join('；')]),
      )
    } else {
      message.success(data?.message || t('已映射为本体对象'))
    }
    emit('committed', data)
    emit('update:open', false)
  } catch (error) {
    message.error(
      error?.response?.data?.message || error?.response?.data?.detail || error?.message || t('映射为本体对象失败'),
    )
  } finally {
    committing.value = false
  }
}

function handleCancel() {
  if (committing.value) return
  emit('update:open', false)
}

watch(
  () => [props.open, props.projectId, props.ontologyId, JSON.stringify(normalizeSelections(props.selections))],
  ([open]) => {
    if (!open) return
    loadPreview()
  },
  { immediate: true },
)
</script>

<style scoped>
.qtm-body { display: grid; gap: 12px; max-height: 62vh; overflow: auto; }
.qtm-loading { padding: 28px 0; text-align: center; color: #64748b; }
.qtm-intro { margin: 0; color: #475569; font-size: 13px; line-height: 1.6; }
.qtm-summary { display: flex; flex-wrap: wrap; gap: 8px; }
.qtm-chip {
  padding: 3px 10px;
  border-radius: 999px;
  background: #eef2ff;
  color: #3730a3;
  font-size: 12px;
}
.qtm-chip b { font-size: 13px; }
.qtm-chip.is-muted { background: #f1f5f9; color: #475569; }
.qtm-chip.is-warn { background: #fef3c7; color: #92400e; }
.qtm-source { border: 1px solid #eef2f7; border-radius: 8px; padding: 10px 12px; }
.qtm-source-head { display: flex; align-items: baseline; gap: 8px; margin-bottom: 8px; }
.qtm-source-type { color: #94a3b8; font-size: 12px; }
.qtm-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.qtm-table th {
  padding: 6px 8px;
  color: #64748b;
  font-weight: 500;
  text-align: left;
  background: #f8fafc;
}
.qtm-table td { padding: 6px 8px; border-top: 1px solid #f1f5f9; vertical-align: top; }
.qtm-cell-table { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; color: #0f172a; }
.qtm-cell-note { color: #94a3b8; font-size: 12px; }
.qtm-object-name { display: block; color: #0f172a; }
.qtm-object-key {
  display: block;
  color: #94a3b8;
  font-size: 12px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
.qtm-status { padding: 1px 8px; border-radius: 999px; font-size: 12px; white-space: nowrap; }
.qtm-status.is-create { background: #dcfce7; color: #166534; }
.qtm-status.is-reuse { background: #e0e7ff; color: #3730a3; }
.qtm-relations { margin-top: 8px; display: flex; flex-wrap: wrap; gap: 6px; font-size: 12px; color: #475569; }
.qtm-relations-title { color: #64748b; }
.qtm-relation { padding: 1px 8px; border-radius: 6px; background: #f1f5f9; }
.qtm-skipped { padding: 10px 12px; border: 1px solid #fde68a; border-radius: 8px; background: #fffbeb; }
.qtm-skipped-head { display: flex; align-items: center; gap: 6px; color: #92400e; margin-bottom: 6px; }
.qtm-skipped-list { margin: 0 0 8px; padding-left: 18px; color: #78350f; font-size: 12px; line-height: 1.7; }
.qtm-error { display: flex; align-items: center; gap: 6px; color: #b91c1c; font-size: 13px; }
.qtm-blocked { margin: 0; color: #b91c1c; font-size: 13px; }
</style>
