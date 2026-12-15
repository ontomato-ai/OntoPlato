<template>
  <section class="sync-v2-page">
    <header class="v2-page-head">
      <div>
        <h2>数据工具</h2>
        <p>单项同步、ontomap、MQL 导出/导入、PostgreSQL/达梦 SQL 导出都集中在这里。</p>
      </div>
      <div class="tools-head-actions">
        <a-button size="small" :loading="loading" @click="load">刷新</a-button>
      </div>
    </header>

    <a-tabs v-model:activeKey="activeTab" class="tools-tabs">
      <a-tab-pane key="single" tab="单项同步">
        <section class="tool-card">
          <div class="tool-hero">
            <div>
              <h3>单项同步 / ontomap</h3>
              <p>不想跑整条标准同步时，可以单独发布本体结构、生成或推送 ontomap、同步业务术语/知识、管理命名空间。</p>
            </div>
          </div>
          <div class="single-tool-picker">
            <button
              v-for="tool in singleTools"
              :key="tool.key"
              type="button"
              :class="{ active: singleTool === tool.key }"
              @click="singleTool = tool.key"
            >
              <strong>{{ tool.label }}</strong>
              <span>{{ tool.hint }}</span>
            </button>
          </div>
          <div class="single-tool-body">
            <NamespaceManagement v-if="singleTool === 'namespace'" />
            <MetadataManagement v-else-if="singleTool === 'structure'" />
            <SmartQaJsonRuleSync v-else-if="singleTool === 'ontomap'" />
            <SmartQaSemanticSync v-else-if="singleTool === 'term'" asset-type="term" />
            <SmartQaSemanticSync v-else-if="singleTool === 'knowledge'" asset-type="knowledge" />
          </div>
        </section>
      </a-tab-pane>

      <a-tab-pane key="mql-export" tab="MQL 导出">
        <ManualExport />
      </a-tab-pane>

      <a-tab-pane key="mql-import" tab="MQL 导入">
        <MQLImport />
      </a-tab-pane>

      <a-tab-pane key="sql-export" tab="SQL 导出">
        <section class="tool-card">
          <div class="tool-hero">
            <div>
              <h3>导出目标 SQL</h3>
              <p>从已保存的 PostgreSQL / 达梦目标导出建表与数据 SQL；导出过程流式下载，不落服务端临时大文件。</p>
            </div>
          </div>
          <div class="sql-export-grid">
            <a-form-item label="目标系统" required>
              <a-select
                v-model:value="sqlTargetId"
                :options="sqlTargetOptions"
                placeholder="选择 PostgreSQL / 达梦目标"
                show-search
                option-filter-prop="label"
              />
            </a-form-item>
            <a-form-item label="导出内容">
              <a-radio-group v-model:value="sqlIncludeData">
                <a-radio :value="true">结构和数据</a-radio>
                <a-radio :value="false">仅结构</a-radio>
              </a-radio-group>
            </a-form-item>
            <a-form-item v-if="sqlTargetIsPostgresql && sqlIncludeData" label="数据格式">
              <a-select v-model:value="sqlDataFormat" :options="sqlFormatOptions" />
            </a-form-item>
          </div>
          <a-alert
            v-if="sqlTargetIsPostgresql && sqlIncludeData && sqlDataFormat === 'copy'"
            type="info"
            show-icon
            class="tool-alert"
            message="COPY 模式只适合 psql -f 导入"
            description="普通数据库客户端不支持 COPY FROM stdin，会把数据行当 SQL 执行；需要通用客户端导入时请切回 INSERT。"
          />
          <a-button
            type="primary"
            :disabled="!sqlTargetId"
            @click="openSqlExport"
          >
            导出 SQL
          </a-button>
          <p class="tool-note">
            达梦目标固定使用 INSERT 格式，下载后请用 disql 执行；导出文件末尾会标记是否有表读取失败。
          </p>
        </section>
      </a-tab-pane>
    </a-tabs>

    <SqlExportProgressModal
      v-model:open="sqlExportOpen"
      :project-id="projectId"
      :target="sqlTarget"
      :include-data="sqlIncludeData"
      :data-format="sqlTargetIsPostgresql ? sqlDataFormat : 'insert'"
    />
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { message } from 'ant-design-vue'
import { useProjectStore } from '@/stores/project'
import api from '@/api'
import { unwrap } from './v2Utils.js'
import ManualExport from '@/views/application/ManualExport.vue'
import SqlExportProgressModal from './SqlExportProgressModal.vue'
import MQLImport from '@/views/application/MQLImport.vue'
import MetadataManagement from '@/views/application/MetadataManagement.vue'
import SmartQaJsonRuleSync from '@/views/application/SmartQaJsonRuleSync.vue'
import SmartQaSemanticSync from '@/views/application/SmartQaSemanticSync.vue'
import NamespaceManagement from '@/views/application/NamespaceManagement.vue'

const projectStore = useProjectStore()
const projectId = computed(() => Number(projectStore.currentProjectId || 0) || null)

const activeTab = ref('single')
const singleTool = ref('structure')
const singleTools = [
  { key: 'structure', label: '本体结构', hint: '单独发布对象/关系结构' },
  { key: 'ontomap', label: 'ontomap', hint: '标准/直连两种格式，可预览下载' },
  { key: 'term', label: '业务术语', hint: '单独同步术语' },
  { key: 'knowledge', label: '业务知识', hint: '单独同步知识' },
  { key: 'namespace', label: '命名空间', hint: '创建/检查/同步命名空间' },
]
const loading = ref(false)
const targets = ref([])

const sqlTargetId = ref(null)
const sqlIncludeData = ref(true)
const sqlDataFormat = ref('insert')
const sqlExportOpen = ref(false)
const sqlFormatOptions = [
  { label: 'INSERT（通用客户端）', value: 'insert' },
  { label: 'COPY（psql -f 推荐）', value: 'copy' },
]

const sqlTargetOptions = computed(() => targets.value
  .filter(target => ['postgresql', 'dm'].includes(String(target.target_type || '').toLowerCase()))
  .map(target => ({
    value: Number(target.id),
    label: `${target.name || target.target_key || target.id}（${target.target_type === 'dm' ? '达梦' : 'PostgreSQL'}）`,
  })))
const sqlTarget = computed(() => targets.value.find(target => Number(target.id) === Number(sqlTargetId.value)) || null)
const sqlTargetIsPostgresql = computed(() => String(sqlTarget.value?.target_type || '').toLowerCase() === 'postgresql')

async function load() {
  if (!projectId.value) return
  loading.value = true
  try {
    const targetsPayload = await api.application.getTargets(projectId.value).catch(() => null)
    const targetData = unwrap(targetsPayload)
    targets.value = Array.isArray(targetData?.items) ? targetData.items : (Array.isArray(targetData) ? targetData : [])
    if (!sqlTargetId.value) {
      sqlTargetId.value = sqlTargetOptions.value[0]?.value || null
    }
  } catch (error) {
    message.error(error?.message || '数据工具加载失败')
  } finally {
    loading.value = false
  }
}

function openSqlExport() {
  if (!sqlTarget.value || !projectId.value) {
    message.warning('请先选择目标系统')
    return
  }
  sqlExportOpen.value = true
}

onMounted(load)
</script>

<style scoped>
.v2-page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}
.tools-head-actions {
  flex: 0 0 auto;
  margin-left: auto;
}
.tools-tabs :deep(.ant-tabs-nav) {
  margin-bottom: 12px;
}
.tools-tabs :deep(.ant-tabs-tab) {
  font-size: 12.5px;
}
.tool-card {
  padding: 16px;
  border: 1px solid #e8ecf3;
  border-radius: 14px;
  background: #fff;
}
.tool-hero {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}
.tool-hero h3 {
  margin: 0;
  color: #111827;
  font-size: 16px;
}
.tool-hero p {
  margin: 5px 0 0;
  color: #64748b;
  font-size: 12px;
  line-height: 1.65;
}
.tool-stats {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  margin: 14px 0;
}
.tool-stats div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 10px 12px;
  border-radius: 10px;
  background: #f8fafc;
}
.tool-stats span {
  color: #94a3b8;
  font-size: 11px;
}
.tool-stats strong {
  color: #111827;
  font-size: 20px;
}
.tool-note {
  margin: 10px 0 0;
  color: #94a3b8;
  font-size: 11px;
  line-height: 1.65;
}
.single-tool-picker {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 14px 0;
}
.single-tool-picker button {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  padding: 9px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #f8fafc;
  text-align: left;
  cursor: pointer;
}
.single-tool-picker button strong {
  color: #475569;
  font-size: 12px;
}
.single-tool-picker button span {
  color: #94a3b8;
  font-size: 10.5px;
}
.single-tool-picker button.active {
  border-color: #a5b4fc;
  background: #eef2ff;
}
.single-tool-picker button.active strong {
  color: #4338ca;
}
.single-tool-body {
  min-width: 0;
}
.sql-export-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 14px;
  margin-top: 14px;
}
.tool-alert {
  margin: 4px 0 12px;
}
@media (max-width: 760px) {
  .tool-hero {
    flex-direction: column;
  }
  .tool-stats,
  .sql-export-grid {
    grid-template-columns: 1fr;
  }
}
</style>
