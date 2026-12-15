<script setup>
import { computed, watch } from 'vue'
import { EllipsisOutlined, PlusOutlined, SearchOutlined, WarningOutlined } from '@ant-design/icons-vue'
import { t } from '@/i18n'
import { formatAppDate } from '@/utils/time'
import { KNOWLEDGE_STATUS_LABELS } from './knowledgeAssetStatus.js'
import { buildFlowListRows, filterFlowListRows, paginateFlowList } from './knowledgeFlowList.js'

const props = defineProps({
  flows: { type: Array, required: true },
})
const state = defineModel({ type: Object, required: true })
const emit = defineEmits(['open', 'rename', 'delete', 'create'])
const statusOptions = computed(() => [
  { value: '', label: t('全部状态') },
  ...Object.entries(KNOWLEDGE_STATUS_LABELS).map(([value, label]) => ({ value, label })),
])
const rows = computed(() => buildFlowListRows(props.flows))
const filtered = computed(() => filterFlowListRows(rows.value, state.value.query, state.value.status))
const displayed = computed(() => paginateFlowList(filtered.value, state.value.page, state.value.pageSize))

watch(() => displayed.value.page, page => {
  if (page !== state.value.page) state.value = { ...state.value, page }
}, { immediate: true })

function updateFilters(changes) {
  state.value = { ...state.value, ...changes, page: 1 }
}

function changePage(page, pageSize) {
  state.value = { ...state.value, page: pageSize === state.value.pageSize ? page : 1, pageSize }
}

function flowName(row) {
  return row.name || t('未命名流程')
}

function riskDescription(flow) {
  return Array.isArray(flow.risk_reasons) && flow.risk_reasons.length
    ? flow.risk_reasons.join('\n')
    : t('该流程存在待检查的问题')
}

function showTotal(total) {
  return t('共 {0} 项', [total])
}
</script>

<template>
  <section class="flow-list" :aria-label="$t('业务流程列表')">
    <div class="flow-list__controls">
      <a-input
        :value="state.query"
        :placeholder="$t('搜索流程名称或参与者')"
        :aria-label="$t('搜索流程名称或参与者')"
        allow-clear
        @update:value="query => updateFilters({ query })"
      >
        <template #prefix><SearchOutlined /></template>
      </a-input>
      <a-select
        :value="state.status"
        :options="statusOptions"
        :aria-label="$t('筛选流程状态')"
        class="flow-list__filter"
        @update:value="status => updateFilters({ status })"
      />
      <a-button type="primary" @click="emit('create')">
        <template #icon><PlusOutlined /></template>
        {{ $t('新建流程') }}
      </a-button>
    </div>

    <div v-if="filtered.length" class="flow-list__table-wrap">
      <table class="flow-list__table">
        <colgroup>
          <col class="flow-list__name-col" />
          <col class="flow-list__status-col" />
          <col class="flow-list__summary-col" />
          <col class="flow-list__date-col" />
          <col class="flow-list__action-col" />
        </colgroup>
        <thead>
          <tr>
            <th scope="col">{{ $t('流程名称') }}</th>
            <th scope="col">{{ $t('状态') }}</th>
            <th scope="col">{{ $t('流程概况') }}</th>
            <th scope="col">{{ $t('更新时间') }}</th>
            <th scope="col">{{ $t('操作') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in displayed.rows" :key="row.flow.id">
            <td>
              <button
                type="button"
                class="flow-list__name"
                :title="[flowName(row), row.flow.description].filter(Boolean).join('\n')"
                @click="emit('open', row.flow.id)"
              >{{ flowName(row) }}</button>
            </td>
            <td><a-tag :color="row.status.tone">{{ row.status.effectiveLabel }}</a-tag></td>
            <td>
              {{ $t('{0} 节点 · {1} 泳道', [row.nodeCount, row.laneCount]) }}
              <a-tooltip v-if="row.flow.has_risk" :title="riskDescription(row.flow)" overlay-class-name="knowledge-flow-risk-tooltip">
                <span class="flow-list__risk" tabindex="0" role="img" :aria-label="riskDescription(row.flow)">
                  <WarningOutlined />
                </span>
              </a-tooltip>
            </td>
            <td>{{ formatAppDate(row.updatedAt, { year: 'numeric', month: '2-digit', day: '2-digit' }) || '—' }}</td>
            <td>
              <a-dropdown :trigger="['click']" placement="bottomRight">
                <a-button type="text" size="small" :aria-label="$t('{0}的操作', [flowName(row)])">
                  <template #icon><EllipsisOutlined /></template>
                </a-button>
                <template #overlay>
                  <a-menu>
                    <a-menu-item key="open" @click="emit('open', row.flow.id)">{{ $t('打开画布') }}</a-menu-item>
                    <a-menu-item key="rename" @click="emit('rename', row.flow)">{{ $t('重命名') }}</a-menu-item>
                    <a-menu-item key="delete" danger @click="emit('delete', row.flow)">{{ $t('删除') }}</a-menu-item>
                  </a-menu>
                </template>
              </a-dropdown>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <a-empty v-else :description="$t('没有符合条件的业务流程')" class="flow-list__empty">
      <a-button @click="updateFilters({ query: '', status: '' })">{{ $t('清空筛选') }}</a-button>
    </a-empty>

    <a-pagination
      class="flow-list__pagination"
      size="small"
      :current="displayed.page"
      :page-size="state.pageSize"
      :total="filtered.length"
      :show-size-changer="true"
      :page-size-options="['10', '20', '50', '100']"
      :show-total="showTotal"
      @change="changePage"
    />
  </section>
</template>

<style scoped>
.flow-list {
  flex: 1;
  min-height: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 14px 16px 12px;
}

.flow-list__controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.flow-list__controls :deep(.ant-input-affix-wrapper) {
  flex: 1 1 168px;
  min-width: 0;
  max-width: 360px;
}

.flow-list__filter { flex: 0 0 108px; }
.flow-list__controls > .ant-btn { margin-inline-start: auto; }

.flow-list__table-wrap {
  min-height: 0;
  overflow: auto;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.flow-list__table {
  width: 100%;
  table-layout: fixed;
  border-collapse: separate;
  border-spacing: 0;
  text-align: start;
}

.flow-list__name-col { width: auto; min-width: 96px; }
.flow-list__status-col { width: 80px; }
.flow-list__summary-col { width: 146px; }
.flow-list__date-col { width: 120px; }
.flow-list__action-col { width: 58px; }

.flow-list__table th,
.flow-list__table td {
  height: 46px;
  padding: 0 10px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  border-bottom: 1px solid #edf1f5;
}

.flow-list__table th {
  position: sticky;
  top: 0;
  z-index: 1;
  background: #f5f7fa;
  color: #475569;
  font-weight: 600;
}

.flow-list__table tbody tr:last-child td { border-bottom: 0; }
.flow-list__table tbody tr:hover { background: #f8faff; }
.flow-list__table :is(th, td):last-child { text-align: center; }
.flow-list__table :deep(.ant-tag) { margin-inline-end: 0; }

.flow-list__name {
  display: block;
  max-width: 100%;
  padding: 2px 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  text-align: start;
  font: inherit;
  font-weight: 600;
  color: #3730a3;
  border: 0;
  background: none;
  cursor: pointer;
}

.flow-list__name:hover { text-decoration: underline; }
.flow-list__risk { margin-inline-start: 4px; color: #a15c09; }
.flow-list__empty { margin: 44px 0; }
.flow-list__pagination {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  margin-top: auto;
}

:global(.knowledge-flow-risk-tooltip .ant-tooltip-inner) { white-space: pre-line; }
</style>
