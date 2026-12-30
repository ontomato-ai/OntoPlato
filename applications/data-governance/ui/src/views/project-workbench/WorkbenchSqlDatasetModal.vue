<template>
  <!-- 只读 SQL 数据集（逻辑数据集）新建/刷新：把一条受控 SELECT 物化成项目内的可建模来源。
       口径：源库不给建视图权限、跨库 join、分片表 UNION、先 DISTINCT 再建对象——
       这些形态过去只能回源库改结构，现在在这里用一条只读查询表达即可。 -->
  <a-modal
    :open="open"
    :title="$t('新建只读 SQL 数据集')"
    :confirm-loading="loading"
    :ok-button-props="{ disabled: !canSubmit }"
    :ok-text="$t('执行并生成数据集')"
    :width="'min(880px, calc(100vw - 48px))'"
    wrap-class-name="workbench-sql-dataset-modal"
    @ok="handleSubmit"
    @cancel="handleClose"
  >
    <p class="sql-dataset-hint">
      {{ $t('只支持单条 SELECT / WITH 查询：平台会做只读校验（禁注释与一切写操作、DDL），并按行数上限截断；同名即整体刷新替换。') }}
    </p>

    <a-form layout="vertical" class="sql-dataset-form">
      <div class="sql-dataset-grid">
        <a-form-item :label="$t('数据集名称')" required>
          <a-input v-model:value="form.name" :placeholder="$t('如 订单分片合一')" />
        </a-form-item>
        <a-form-item :label="$t('在哪个数据来源上执行')" required>
          <a-select
            v-model:value="form.sourceDatasourceId"
            :options="datasourceOptions"
            :placeholder="$t('选择关系型数据来源')"
            show-search
          />
        </a-form-item>
      </div>

      <a-form-item :label="$t('只读查询（SELECT / WITH）')" required>
        <a-textarea
          v-model:value="form.sql"
          :rows="8"
          :placeholder="$t('例如：select id, name from orders_2025 union all select id, name from orders_2026')"
        />
      </a-form-item>

      <div class="sql-dataset-grid">
        <a-form-item :label="$t('稳定业务键列（可选，逗号分隔）')">
          <a-input v-model:value="form.keyFields" :placeholder="$t('如 id 或 tenant_id,order_no')" />
        </a-form-item>
        <a-form-item :label="$t('行数上限（可选）')">
          <a-input-number v-model:value="form.rowLimit" :min="1" :max="200000" style="width: 100%" :placeholder="$t('默认按服务上限')" />
        </a-form-item>
      </div>
    </a-form>
  </a-modal>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import { t } from '@/i18n'
import { isRelationalDatasourceType } from './workbenchConfig.js'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [String, Number], default: '' },
  // 项目下的数据来源节点（含 rawSource）：只挑执行只读查询的关系型源
  datasources: { type: Array, default: () => [] },
})

const emit = defineEmits(['update:open', 'saved'])

const loading = ref(false)
const form = reactive({
  name: '',
  sourceDatasourceId: undefined,
  sql: '',
  keyFields: '',
  rowLimit: null,
})

const datasourceOptions = computed(() => (props.datasources || [])
  .map(node => {
    const raw = node?.rawSource || node || {}
    const id = Number(raw.id || node?.datasourceId || 0)
    const type = String(raw.type || node?.datasourceType || '').toLowerCase()
    return { value: id || undefined, type, label: t('{0}（{1}）', [raw.name || node?.title || t('数据来源 {0}', [id]), type]) }
  })
  .filter(option => option.value && isRelationalDatasourceType(option.type)))

const canSubmit = computed(() => (
  Boolean(String(form.name || '').trim())
  && Boolean(Number(form.sourceDatasourceId || 0))
  && Boolean(String(form.sql || '').trim())
))

watch(() => props.open, (open) => {
  if (!open) return
  form.name = ''
  form.sql = ''
  form.keyFields = ''
  form.rowLimit = null
  if (!form.sourceDatasourceId && datasourceOptions.value.length) {
    form.sourceDatasourceId = datasourceOptions.value[0].value
  }
})

function notify(type, text) {
  const fn = message?.[type]
  if (typeof fn === 'function') fn(text)
}

function handleClose() {
  emit('update:open', false)
}

async function handleSubmit() {
  if (!canSubmit.value) {
    notify('warning', t('请填写数据集名称、执行数据来源与只读查询'))
    return
  }
  loading.value = true
  try {
    const keyFields = String(form.keyFields || '')
      .split(',')
      .map(item => item.trim())
      .filter(Boolean)
    const result = await api.dataAccess.createSqlDataset(Number(props.projectId), {
      name: String(form.name).trim(),
      sql: String(form.sql),
      source_datasource_id: Number(form.sourceDatasourceId),
      key_fields: keyFields,
      row_limit: form.rowLimit ? Number(form.rowLimit) : null,
    })
    const data = result?.data || result || {}
    notify('success', t('数据集已就绪：{0} 行', [data.row_count ?? 0]))
    emit('saved', data)
    emit('update:open', false)
  } catch (error) {
    notify('error', error?.response?.data?.detail || error?.message || t('数据集生成失败'))
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.sql-dataset-hint {
  margin: 0 0 12px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #f5f7fa;
  color: #475569;
  font-size: 12px;
  line-height: 1.6;
}

.sql-dataset-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

@media (max-width: 720px) {
  .sql-dataset-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
