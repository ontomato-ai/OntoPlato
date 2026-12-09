<template>
  <section class="fusion-source-panel" data-fusion-source-panel>
    <header class="fusion-source-head">
      <div>
        <h3>{{ $t('平台数据连接') }}</h3>
        <p class="fusion-source-sub">
          {{ $t('连接由平台统一纳管（只读）。需要新增或修改连接，请前往平台数据中心。') }}
        </p>
      </div>
      <a-select
        v-if="sources.length > 1"
        :value="activeSourceId"
        size="small"
        style="width: 200px"
        :options="sourceOptions"
        @change="onSourceChange"
      />
      <span v-else-if="sources.length === 1" class="fusion-source-chip">
        {{ sources[0].adapterType }}
      </span>
    </header>

    <div v-if="loading" class="fusion-source-state">{{ $t('正在读取平台表…') }}</div>
    <div v-else-if="error" class="fusion-source-state fusion-source-state--error">
      {{ error }}
      <button type="button" class="fusion-source-retry" @click="load">{{ $t('重试') }}</button>
    </div>
    <div v-else-if="!tables.length" class="fusion-source-state">
      {{ $t('该连接下没有可读取的表。') }}
    </div>

    <ul v-else class="fusion-table-list" data-fusion-table-list>
      <li v-for="table in tables" :key="table.name" class="fusion-table-item">
        <button type="button" class="fusion-table-row" @click="toggle(table.name)">
          <span class="fusion-table-name">{{ table.name }}</span>
          <span class="fusion-table-meta">{{ (table.columns || []).length }} {{ $t('字段') }}</span>
        </button>
        <ul v-if="expanded === table.name" class="fusion-column-list" data-fusion-column-list>
          <li v-for="column in table.columns || []" :key="column.name">
            {{ column.name }} · {{ column.type }}<template v-if="column.nullable"> · {{ $t('可空') }}</template>
          </li>
        </ul>
      </li>
    </ul>

    <footer class="fusion-source-foot">
      <span v-if="schema">{{ $t('架构') }}：{{ schema }}</span>
      <span v-if="asOf">{{ $t('读取于') }} {{ shortTime(asOf) }}</span>
    </footer>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { requestOntoPlatoSourceTables, requestOntoPlatoSources } from '@/utils/ontoplatoSourcesHandoff.js'

const sources = ref([])
const activeSourceId = ref('')
const tables = ref([])
const schema = ref('')
const asOf = ref('')
const expanded = ref('')
const loading = ref(true)
const error = ref('')

const sourceOptions = computed(() => sources.value.map(source => ({
  value: source.id,
  label: `${source.id}（${source.adapterType}）`,
})))

function toggle(name) {
  expanded.value = expanded.value === name ? '' : name
}

function shortTime(value) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const listing = await requestOntoPlatoSourceTables({
      limit: 50,
      datasourceId: activeSourceId.value || undefined,
    })
    tables.value = Array.isArray(listing?.tables) ? listing.tables : []
    schema.value = typeof listing?.schema === 'string' ? listing.schema : ''
    asOf.value = typeof listing?.asOf === 'string' ? listing.asOf : ''
  } catch (cause) {
    error.value = cause?.message || '平台表读取失败'
    tables.value = []
  } finally {
    loading.value = false
  }
}

function onSourceChange(value) {
  activeSourceId.value = String(value || '')
  expanded.value = ''
  void load()
}

onMounted(async () => {
  try {
    const catalogue = await requestOntoPlatoSources()
    sources.value = Array.isArray(catalogue) ? catalogue : []
    activeSourceId.value = sources.value[0]?.id || ''
  } catch {
    sources.value = []
  }
  await load()
})
</script>

<style scoped>
.fusion-source-panel {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
  padding: 16px 18px 12px;
  overflow: auto;
  background: #fff;
}

.fusion-source-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding-bottom: 12px;
  border-bottom: 1px solid #eef2f7;
}

.fusion-source-head h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: #0f172a;
}

.fusion-source-sub {
  margin: 4px 0 0;
  font-size: 12px;
  color: #64748b;
}

.fusion-source-chip {
  padding: 2px 10px;
  border-radius: 999px;
  background: #eff6ff;
  color: #1d4ed8;
  font-size: 12px;
}

.fusion-source-state {
  padding: 28px 0;
  font-size: 13px;
  color: #64748b;
}

.fusion-source-state--error {
  color: #b91c1c;
}

.fusion-source-retry {
  margin-left: 10px;
  border: 1px solid #fecaca;
  background: #fff;
  color: #b91c1c;
  border-radius: 6px;
  padding: 2px 10px;
  font-size: 12px;
  cursor: pointer;
}

.fusion-table-list {
  list-style: none;
  margin: 10px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.fusion-table-item {
  border-bottom: 1px solid #f6f8fb;
}

.fusion-table-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  width: 100%;
  padding: 8px 4px;
  border: 0;
  background: transparent;
  font: inherit;
  text-align: left;
  cursor: pointer;
  border-radius: 6px;
}

.fusion-table-row:hover {
  background: #f8fafc;
}

.fusion-table-name {
  font-size: 13px;
  color: #1e293b;
}

.fusion-table-meta {
  font-size: 12px;
  color: #94a3b8;
}

.fusion-column-list {
  list-style: none;
  margin: 2px 0 8px 14px;
  padding: 0;
  display: grid;
  gap: 2px;
  font-size: 12px;
  color: #475569;
}

.fusion-source-foot {
  display: flex;
  gap: 16px;
  margin-top: auto;
  padding-top: 10px;
  font-size: 12px;
  color: #94a3b8;
}
</style>
