<template>
  <div class="perf-panel">
    <div class="perf-header">
      <div>
        <h3>{{ $t('参数配置') }}</h3>
        <p>{{ $t('根据服务器 CPU / 内存 / 磁盘能力自动调配并发参数；调整后立即生效，无需重启或重新部署。') }}</p>
      </div>
    </div>

    <a-spin :spinning="loading">
      <a-tabs v-model:activeKey="activeTab">
        <a-tab-pane key="dynamic" :tab="$t('动态调度')">
          <div class="perf-mode-row">
            <span class="perf-mode-hint">{{ $t('推荐值由服务器能力自动计算；直接改数值会自动切到手动覆盖，保存后生效。') }}</span>
            <a-segmented
              v-model:value="modeModel"
              :options="[
                { label: $t('自动自适应（推荐）'), value: 'auto' },
                { label: $t('手动覆盖'), value: 'manual' },
              ]"
              :disabled="loading || saving"
            />
          </div>

          <!-- 用户 2026-10-22：只给「推荐/当前」不够，现场不知道每个值该配多少、为什么。
               这里给出配置顺序与判断依据；每个字段卡片再给一条「怎么配」。 -->
          <section class="perf-guide">
            <strong>{{ $t('怎么配（建议顺序）') }}</strong>
            <ol>
              <li>{{ $t('默认保持「自动自适应」，不需要手工设置；手动覆盖只用于明确的瓶颈（如 M3 限流、源库连接不足）。') }}</li>
              <li>{{ $t('先定位瓶颈：单次同步慢通常是源读/目标写入/单批大小问题，不要先加「全局并发」。') }}</li>
              <li>{{ $t('一次只改一项，观察 5~10 分钟 CPU、内存、数据库连接数和目标端超时，再决定下一步。') }}</li>
              <li>{{ $t('推荐值按宿主 CPU / 内存计算，不按业务数据量；数据量大不等于并发要调高。') }}</li>
            </ol>
          </section>

          <!-- 宿主能力压缩成一行 chip：原来三张大卡片占掉首屏近 1/3，真实参数被挤到折叠区以下 -->
          <section class="perf-host-chips">
            <span
              v-for="chip in hostChips"
              :key="chip.key"
              class="perf-host-chip"
              :title="chip.title"
            >
              <em>{{ chip.label }}</em>
              <strong>{{ chip.value }}</strong>
              <small v-if="chip.hint">{{ chip.hint }}</small>
            </span>
            <span class="perf-host-chips-note">{{ $t('宿主能力是推荐值的计算依据') }}</span>
          </section>

          <section
            v-for="group in paramGroups"
            :key="group.key"
            class="perf-params"
          >
            <header class="perf-params-header">
              <strong>{{ group.title }}</strong>
              <span>{{ group.note }}</span>
              <a-button
                v-if="group.key === 'concurrency' && modeModel === 'manual' && hasAnyOverride"
                type="link"
                size="small"
                :disabled="loading || saving"
                @click="resetAllOverrides"
              >{{ $t('全部恢复推荐') }}</a-button>
            </header>
            <div class="perf-param-grid">
              <article
                v-for="item in group.items"
                :key="item.key"
                class="perf-param-card"
                :class="{ 'is-overridden': hasOverride(item.key) }"
              >
                <div class="perf-param-card-head">
                  <strong>{{ item.label }}</strong>
                  <a-button
                    v-if="hasOverride(item.key)"
                    type="link"
                    size="small"
                    :disabled="loading || saving"
                    @click="resetOverride(item.key)"
                  >{{ $t('恢复推荐') }}</a-button>
                </div>
                <p class="perf-param-card-desc">
                  {{ item.description }}
                </p>
                <p v-if="item.advice" class="perf-param-card-advice">
                  <span>{{ $t('怎么配') }}</span>{{ item.advice }}
                </p>
                <div class="perf-param-card-control">
                  <a-input-number
                    :value="inputValue(item)"
                    :min="item.min"
                    :max="item.max"
                    :step="item.step || 1"
                    :precision="0"
                    :controls="false"
                    :disabled="loading || saving"
                    class="perf-param-input"
                    @change="value => handleOverrideInput(item.key, value)"
                  />
                  <span class="perf-param-unit">{{ item.unit }}</span>
                </div>
                <p class="perf-param-card-foot">
                  <span>{{ $t('推荐') }} <b :title="String(recommendedValue(item.key))">{{ formatParamValue(item, recommendedValue(item.key)) }}</b></span>
                  <span>{{ $t('当前') }} <b :title="String(effectiveValue(item.key))">{{ formatParamValue(item, effectiveValue(item.key)) }}</b></span>
                  <span
                    v-if="isPending(item)"
                    class="perf-param-card-foot-pending"
                  >{{ $t('待保存') }} <b>{{ formatParamValue(item, inputValue(item)) }}</b></span>
                </p>
              </article>
            </div>
          </section>

          <div class="perf-footer">
            <a-button
              type="primary"
              :loading="saving"
              :disabled="loading || saving || !hasPendingChanges"
              @click="save"
            > {{ $t('保存并立即生效') }} </a-button>
            <span
              v-if="hasPendingChanges"
              class="perf-pending-hint"
            > {{ $t('有未保存的修改') }} </span>
            <span class="perf-status"> {{ $t('主服务即时生效；数据同步服务通过通知在数秒内应用，并每 60 秒轮询兜底。') }} <template v-if="status?.updated_at"> {{ $t('最近调整：\u007b0\u007d', [formatTime(status.updated_at)]) }}
              </template>
            </span>
          </div>
        </a-tab-pane>

        <a-tab-pane key="config" :tab="$t('配置文件参数')">
          <section class="perf-config-ref">
            <div class="perf-config-howto"> {{ $t('以下参数无法在本页面动态调整，需要在部署配置文件中修改并重启对应服务：在部署目录的') }} <code>.env</code> {{ $t('或') }} <code>docker-compose.yml</code> {{ $t('中对应服务的') }} <code>environment</code> {{ $t('段修改环境变量，然后执行') }} <code>{{ $t('docker compose up -d --force-recreate <服务名>') }}</code> {{ $t('使其生效。 下方“默认”列为本部署 Compose 配置中的取值；带“动态可调”标记的参数同时也可以在“动态调度”页手动覆盖。') }} </div>
            <a-collapse v-if="configReferenceGroups.length" :bordered="false" :default-active-key="[]">
              <a-collapse-panel
                v-for="group in configReferenceGroups"
                :key="group.scope"
                :header="$t('\u007b0\u007d（\u007b1\u007d 项）', [group.scope, group.items.length])"
              >
                <div
                  v-for="item in group.items"
                  :key="item.keys"
                  class="perf-ref-item"
                >
                  <div class="perf-ref-item-head">
                    <code class="perf-ref-key">{{ item.keys }}</code>
                    <span class="perf-ref-default">{{ $t('默认：\u007b0\u007d', [item.default]) }}</span>
                    <span
                      class="perf-ref-tag"
                      :class="item.restart ? 'perf-ref-tag-restart' : 'perf-ref-tag-dynamic'"
                    >
                      {{ item.restart ? $t('重启生效') : $t('动态可调') }}
                    </span>
                  </div>
                  <p class="perf-ref-desc">{{ item.description }}</p>
                </div>
              </a-collapse-panel>
            </a-collapse>
          </section>
        </a-tab-pane>

        <a-tab-pane
          key="default-target"
          :tab="$t('数据同步默认目标系统')"
        >
          <SystemDefaultTargetPanel />
        </a-tab-pane>
      </a-tabs>
    </a-spin>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { systemSettings } from '@/api/index.js'
import { formatAppDateTime } from '@/utils/time.js'
import SystemDefaultTargetPanel from '@/components/system-settings/SystemDefaultTargetPanel.vue'
import { t } from '@/i18n'

const loading = ref(false)
const saving = ref(false)
const status = ref(null)
const modeModel = ref('auto')
const overrides = ref({})
const activeTab = ref('dynamic')

const concurrencyMetadata = [
  { key: 'ai_runtime_max_concurrent_executions', label: t('AI 工作台并发执行'), description: t('多用户同时对话 / 建模时，允许同时执行的 Harness 任务数'), min: 1, max: 32, advice: t('默认按 CPU 给（约 CPU/2、上限 8）。多用户同时对话/建模才调大；调大前确认模型 API 配额与内存，过大只会让单次请求排队更久。') },
  { key: 'data_sync_pipeline_max_concurrent_runs', label: t('同步管道全局并发'), description: t('数据同步 + MQL 导出共用的管道运行闸门'), min: 1, max: 8, advice: t('默认约 CPU/2（1~8）。这是同时在跑的同步/MQL 总量；受源库连接数、目标端吞吐、控制库压力限制，通常 2~4。同步变慢先查单批/目标端，不要盲加。') },
  { key: 'release_worker_concurrency', label: t('发布任务并发'), description: t('同时执行的发布批次数量'), min: 1, max: 16, advice: t('默认约 CPU 核数（1~16）。受目标端连接与数据库连接池限制，建议不超过 CPU 核数；调大前先确认源库 max_connections 和目标端限流。') },
  { key: 'manual_export_concurrency', label: t('MQL 导出并发'), description: t('同时进行的手工 MQL 导出数量'), min: 1, max: 8, advice: t('默认约 CPU/2（1~8）。MQL 导出是磁盘/对象存储 IO 型，2~4 通常足够；调大只会抢磁盘带宽，不会更快。') },
  { key: 'm3_write_max_concurrency', label: t('M3 写入并发'), description: t('向 M3/ONN 写入对象与关系数据的并发度'), min: 1, max: 16, advice: t('默认约 CPU/2（2~8）。受 M3 服务端连接/限流影响，4~8 较稳；出现 M3 查询/写入超时就调小，而不是调大。') },
  { key: 'm3_write_max_inflight_rows', label: t('M3 在途行数'), description: t('单轮并发窗口内最多在途的记录数'), min: 100, max: 100000, advice: t('默认 2000。单轮在途 ≈ 写入并发 × 单批行数；太大占内存和目标连接，1000~2000 足够；与「M3 写入并发」一起看。') },
  { key: 'llm_structuring_auto_max_concurrency', label: t('LLM 结构化并发'), description: t('文本结构化抽取的自动并发上限'), min: 1, max: 16, advice: t('默认约 CPU/2（2~8）。受模型 API 配额/限流限制，通常 2~4；出现 429/超时就调小。') },
  { key: 'data_sync_source_database_pool_size', label: t('源读连接池'), description: t('数据同步服务读取来源数据的连接池大小（每次执行新建，即时生效）'), min: 1, max: 8, advice: t('默认 min(4, CPU/4)。每个同步执行读取源库的连接数；不能超过源库剩余 max_connections，通常 2~4。源库有其他业务时保持小值。') },
]

// 关系上下文预算已从「参数配置」移除（2026-10-22 终态）：
// 关系上下文解析改为平台内部固定安全上限 + data-sync 小批/自动拆分，
// 不再让现场按内存去调每批行数/字节/扇出（调大只会更容易 OOM）。

// 每个参数的展示单位与输入步进（数字输入框旁边显示单位；滑块已移除）
const UNIT_BY_KEY = {
  ai_runtime_max_concurrent_executions: '个',
  data_sync_pipeline_max_concurrent_runs: '个',
  release_worker_concurrency: '个',
  manual_export_concurrency: '个',
  m3_write_max_concurrency: '个',
  m3_write_max_inflight_rows: '行',
  llm_structuring_auto_max_concurrency: '个',
  data_sync_source_database_pool_size: '个',
}

const STEP_BY_KEY = {
  m3_write_max_inflight_rows: 100,
}

for (const item of concurrencyMetadata) {
  item.unit = UNIT_BY_KEY[item.key] || ''
  item.step = item.step || STEP_BY_KEY[item.key] || 1
}

const paramGroups = computed(() => [
  {
    key: 'concurrency',
    title: t('并发参数'),
    note: t('推荐值由服务器能力自动计算；手动模式下可逐项覆盖。'),
    items: concurrencyMetadata,
  },
])

const configReferenceGroups = computed(() => {
  const items = Array.isArray(status.value?.config_reference) ? status.value.config_reference : []
  const groups = []
  const byScope = new Map()
  for (const item of items) {
    const scope = String(item?.scope || t('其他配置'))
    if (!byScope.has(scope)) {
      const group = { scope, items: [] }
      byScope.set(scope, group)
      groups.push(group)
    }
    byScope.get(scope).items.push(item)
  }
  return groups
})

// 宿主能力压缩成一行 chip（三张大卡片曾占掉首屏近 1/3 高度）。
const hostChips = computed(() => {
  const host = status.value?.host || {}
  const memoryTotal = Number(host.memory_total_bytes || 0)
  const memoryAvailable = Number(host.memory_available_bytes || 0)
  const diskTotal = Number(host.disk_total_bytes || 0)
  const diskFree = Number(host.disk_free_bytes || 0)
  return [
    { key: 'cpu', label: t('CPU'), value: t('{0} 核', [host.cpu_count || '-']), hint: '', title: t('可用 CPU 核数（并发参数的依据）') },
    { key: 'memory', label: t('可用内存'), value: formatBytes(memoryAvailable), hint: memoryTotal ? t('总 {0}', [formatBytes(memoryTotal)]) : '', title: t('内存数据不可用') },
    { key: 'disk', label: t('数据卷'), value: formatBytes(diskFree), hint: diskTotal ? t('总 {0}', [formatBytes(diskTotal)]) : '', title: t('数据卷可用空间') },
  ]
})

function formatBytes(value) {
  const number = Number(value || 0)
  if (!number) return t('未知')
  if (number >= 1024 ** 3) return `${(number / 1024 ** 3).toFixed(1)} GB`
  if (number >= 1024 ** 2) return `${(number / 1024 ** 2).toFixed(0)} MB`
  return `${(number / 1024).toFixed(0)} KB`
}

function recommendedValue(key) {
  const recommended = status.value?.recommended || {}
  return recommended[key] ?? '-'
}

function effectiveValue(key) {
  const effective = status.value?.effective || {}
  return effective[key] ?? '-'
}

function hasOverride(key) {
  return key in overrides.value
}

const hasAnyOverride = computed(() => Object.keys(overrides.value || {}).length > 0)

// 切回「自动自适应」时清掉本地覆盖：auto 模式下覆盖值不生效，
// 留着会让卡片显示"已覆盖"却保存后没变化（同一类误解）。
watch(modeModel, (mode) => {
  if (mode === 'auto' && hasAnyOverride.value) {
    overrides.value = {}
  }
})

/** 数字输入框的当前值：已覆盖取覆盖值，否则取推荐值（auto 模式下也能看到可改的基准）。 */
function inputValue(item) {
  const raw = hasOverride(item.key) ? overrides.value[item.key] : recommendedValue(item.key)
  const number = Number(raw)
  if (Number.isFinite(number)) return number
  return Number(item.min) || 0
}

function formatParamValue(item, value) {
  if (value === undefined || value === null || value === '') return '-'
  const number = Number(value)
  if (!Number.isFinite(number)) return String(value)
  // 单位与数字用不换行空格连接：刻度文字在两端空间很窄，普通空格会让「16,384 MiB」折行。
  if (item?.key === 'relation_context_max_mib') return `${number.toLocaleString()}\u00a0MiB`
  // 上下文行数是 7~8 位数，直接展示会把指标列撑到压住滑块；改用「万」为单位，
  // 精确值放在 title 里（悬停可见）。
  if (item?.key === 'relation_context_max_rows' && number >= 100000) {
    const wan = number / 10000
    return `${wan >= 1000 ? Math.round(wan) : wan.toFixed(1)}\u00a0万`
  }
  if (number >= 10000) return number.toLocaleString()
  return String(number)
}

function handleOverrideInput(key, value) {
  if (value === null || value === undefined || value === '') return
  const number = Math.round(Number(value))
  if (!Number.isFinite(number)) return
  const item = [...concurrencyMetadata, ...budgetMetadata].find(entry => entry.key === key)
  const minimum = Number(item?.min ?? 1)
  const maximum = Number(item?.max ?? number)
  const clamped = Math.min(maximum, Math.max(minimum, number))
  overrides.value = { ...overrides.value, [key]: clamped }
  // 关键交互：手动改任何一项就自动进入「手动覆盖」。否则用户改完数值、
  // 模式仍停在 auto，保存后并不会生效（历史上最容易被误解的一点）。
  if (modeModel.value !== 'manual') modeModel.value = 'manual'
}

// 「待保存」只在本地值和已生效值不一致时出现：保存成功后本地覆盖虽然还在，
// 但已经生效，再标"待保存"会让人以为没保存成功。
function isPending(item) {
  if (!hasOverride(item.key)) return false
  const pending = Number(overrides.value[item.key])
  const current = Number(effectiveValue(item.key))
  if (!Number.isFinite(pending)) return false
  if (!Number.isFinite(current)) return true
  return pending !== current
}

function resetOverride(key) {
  const next = { ...overrides.value }
  delete next[key]
  overrides.value = next
}

function resetAllOverrides() {
  overrides.value = {}
}

// 模式切换只更新本地选择，不触发任何持久化；
// 只有点击“保存并立即生效”才会写入后端。
const hasPendingChanges = computed(() => {
  const savedMode = status.value?.mode || 'auto'
  const savedOverrides = status.value?.overrides || {}
  return (
    modeModel.value !== savedMode ||
    JSON.stringify(overrides.value || {}) !== JSON.stringify(savedOverrides || {})
  )
})

async function save() {
  saving.value = true
  try {
    const payload = {
      mode: modeModel.value,
      overrides: modeModel.value === 'manual' ? { ...overrides.value } : {},
    }
    const response = await systemSettings.updateRuntimePerformance(payload)
    status.value = { ...(status.value || {}), ...(response?.data || response || {}) }
    overrides.value = (status.value?.overrides && { ...status.value.overrides }) || {}
    message.success(t('性能调度已保存并即时生效'))
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('保存失败'))
  } finally {
    saving.value = false
  }
}

function formatTime(value) {
  return value ? formatAppDateTime(value) : ''
}

async function load() {
  loading.value = true
  try {
    const response = await systemSettings.getRuntimePerformance()
    const data = response?.data || response || {}
    status.value = data
    modeModel.value = data.mode || 'auto'
    overrides.value = (data.overrides && { ...data.overrides }) || {}
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('性能调度配置加载失败'))
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.perf-panel {
  display: grid;
  gap: 16px;
  color: #0f172a;
}

.perf-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.perf-header h3 {
  margin: 0 0 4px;
  font-size: 16px;
}

.perf-header p {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.perf-panel :deep(.ant-tabs-content) {
  padding-top: 8px;
}

.perf-panel :deep(.ant-tabs-tabpane) {
  display: grid;
  gap: 12px;
}

/* 配置顺序说明：告诉现场"先调什么、怎么判断"，不再是只给推荐/当前两个数字。 */
.perf-guide {
  margin: 10px 0 4px;
  padding: 10px 14px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #f8fafc;
  color: #475569;
  font-size: 12px;
  line-height: 20px;
}

.perf-guide strong {
  display: block;
  margin-bottom: 2px;
  color: #1e293b;
  font-size: 12px;
}

.perf-guide ol {
  margin: 0;
  padding-left: 18px;
}

.perf-mode-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.perf-mode-hint {
  color: #64748b;
  font-size: 12px;
}

/* 宿主能力：一行紧凑 chip（原来三张大卡片占掉首屏近 1/3） */
.perf-host-chips {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 8px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #f8fafc;
}

.perf-host-chip {
  display: inline-flex;
  align-items: baseline;
  gap: 5px;
  padding-right: 10px;
  border-right: 1px solid #e2e8f0;
  color: #334155;
  font-size: 12px;
}

.perf-host-chip:last-of-type {
  border-right: none;
}

.perf-host-chip em {
  color: #64748b;
  font-style: normal;
}

.perf-host-chip strong {
  font-size: 13px;
  color: #1e293b;
}

.perf-host-chip small {
  color: #94a3b8;
  font-size: 11px;
}

.perf-host-chips-note {
  margin-left: auto;
  color: #94a3b8;
  font-size: 11px;
}

.perf-params {
  display: grid;
  gap: 8px;
}

.perf-params-header {
  display: flex;
  align-items: baseline;
  gap: 12px;
}

.perf-params-header strong {
  flex: none;
  font-size: 14px;
  white-space: nowrap;
}

.perf-params-header span {
  flex: 1;
  min-width: 0;
  color: #94a3b8;
  font-size: 12px;
  line-height: 1.6;
  text-align: right;
}

.perf-params-header .ant-btn {
  flex: none;
  height: auto;
  padding: 0;
  font-size: 12px;
}

/* 参数卡片：两列网格 + 数字输入框（滑块不好精确控制，改为可键入/可步进） */
.perf-param-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

@media (max-width: 1180px) {
  .perf-param-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

.perf-param-card {
  display: grid;
  gap: 6px;
  padding: 12px 14px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
}

.perf-param-card.is-overridden {
  border-color: #bfdbfe;
  background: #f8fbff;
}

.perf-param-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.perf-param-card-head strong {
  font-size: 13px;
  color: #1e293b;
}

.perf-param-card-head .ant-btn {
  height: auto;
  padding: 0;
  font-size: 12px;
}

.perf-param-card-desc {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.perf-param-card-advice {
  margin: 0;
  padding: 6px 8px;
  border-radius: 6px;
  background: #f1f5f9;
  color: #475569;
  font-size: 12px;
  line-height: 18px;
}

.perf-param-card-advice span {
  margin-right: 6px;
  color: #0f172a;
  font-weight: 600;
}

.perf-param-card-control {
  display: flex;
  align-items: center;
  gap: 8px;
}

.perf-param-input {
  width: 168px;
}

.perf-param-input :deep(.ant-input-number-input) {
  font-variant-numeric: tabular-nums;
}

/* 只要输入不要上下箭头：箭头在窄卡片里挤占宽度，还容易误触 */
.perf-param-input :deep(.ant-input-number-handler-wrap) {
  display: none;
}

.perf-param-unit {
  color: #94a3b8;
  font-size: 12px;
}

.perf-param-card-foot {
  display: flex;
  gap: 16px;
  margin: 0;
  color: #94a3b8;
  font-size: 12px;
}

.perf-param-card-foot b {
  color: #334155;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.perf-param-card-foot-pending b {
  color: #2563eb;
}

.perf-footer {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
  margin-top: 8px;
  padding-top: 14px;
  border-top: 1px solid #f1f5f9;
}

.perf-status {
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.perf-pending-hint {
  padding: 2px 10px;
  border-radius: 999px;
  background: #fef3c7;
  color: #92400e;
  font-size: 12px;
}

.perf-config-ref {
  display: grid;
  gap: 10px;
}

.perf-config-howto {
  padding: 10px 12px;
  border-radius: 8px;
  background: #f0f6ff;
  color: #475569;
  font-size: 12px;
  line-height: 20px;
}

.perf-config-howto code,
.perf-ref-key {
  padding: 1px 6px;
  border-radius: 4px;
  background: #e2e8f0;
  color: #0f172a;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 11px;
}

.perf-ref-item {
  display: grid;
  gap: 4px;
  padding: 10px 0;
  border-bottom: 1px dashed #e2e8f0;
}

.perf-ref-item:last-child {
  border-bottom: none;
}

.perf-ref-item-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.perf-ref-key {
  font-size: 12px;
}

.perf-ref-default {
  color: #64748b;
  font-size: 12px;
}

.perf-ref-tag {
  padding: 0 8px;
  border-radius: 999px;
  font-size: 11px;
  line-height: 18px;
}

.perf-ref-tag-restart {
  background: #fef3c7;
  color: #92400e;
}

.perf-ref-tag-dynamic {
  background: #dcfce7;
  color: #166534;
}

.perf-ref-desc {
  margin: 0;
  color: #475569;
  font-size: 12px;
  line-height: 19px;
}
</style>
