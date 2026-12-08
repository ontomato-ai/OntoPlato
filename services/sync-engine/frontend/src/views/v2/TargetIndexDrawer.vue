<template>
  <a-drawer
    :open="open"
    :width="drawerWidth"
    :body-style="{ padding: '16px' }"
    destroy-on-close
    @close="emit('update:open', false)"
  >
    <template #title>
      <div class="idx-head">
        <strong>索引维护</strong>
        <span>只维护主键与外键方向索引</span>
      </div>
    </template>

    <a-spin :spinning="loading" size="small">
      <div class="idx-stack">
        <section class="idx-card">
          <header class="idx-card__head">
            <div class="idx-card__title">
              <strong>{{ target?.name || `目标 #${target?.id}` }}</strong>
              <span>{{ typeLabel }}<template v-if="targetSchema"> · {{ targetSchema }}</template></span>
            </div>
            <a-tag :color="enabled ? 'blue' : 'default'">{{ enabled ? '已启用' : '已关闭' }}</a-tag>
          </header>

          <div class="idx-state">
            <span class="idx-state__dot" :class="`is-${statusMeta.tone}`" />
            <div class="idx-state__text">
              <strong>{{ statusMeta.label }}</strong>
              <span>{{ statusMeta.hint }}</span>
            </div>
          </div>

          <dl v-if="facts.length" class="idx-facts">
            <div v-for="fact in facts" :key="fact.label">
              <dt>{{ fact.label }}</dt>
              <dd>{{ fact.value }}</dd>
            </div>
          </dl>

          <div v-if="counts.length" class="idx-counts">
            <div v-for="item in counts" :key="item.key" class="idx-count">
              <em>{{ item.value }}</em>
              <small>{{ item.label }}</small>
            </div>
          </div>

          <div v-if="statusError" class="idx-fail">
            <WarningOutlined class="idx-fail__icon" />
            <div class="idx-fail__body">
              <strong>{{ statusError.message }}</strong>
              <span v-if="statusError.hint">{{ statusError.hint }}</span>
            </div>
            <a-button v-if="statusError.action === 'edit'" size="small" @click="emit('edit')">
              去编辑目标
            </a-button>
            <a-button v-else size="small" @click="load">重试</a-button>
          </div>

          <a-alert
            v-if="status.last_error"
            type="warning"
            show-icon
            :message="status.last_error"
            class="idx-alert"
          />
          <a-alert
            v-if="intentWarnings.length"
            type="info"
            show-icon
            class="idx-alert"
            :message="`计划告警 ${intentWarnings.length} 条`"
            :description="intentWarnings.slice(0, 4).join('；')"
          />

          <div v-if="actionError" class="idx-fail">
            <WarningOutlined class="idx-fail__icon" />
            <div class="idx-fail__body">
              <strong>{{ actionError.message }}</strong>
              <span v-if="actionError.hint">{{ actionError.hint }}</span>
            </div>
            <a-button v-if="actionError.action === 'edit'" size="small" @click="emit('edit')">
              去编辑目标
            </a-button>
            <a-button v-else-if="actionError.action === 'publish'" size="small" @click="emit('publish')">
              去数据发布
            </a-button>
            <a-button v-else size="small" @click="bootstrap">重试</a-button>
          </div>

          <footer class="idx-card__actions">
            <a-button size="small" type="primary" :loading="acting === 'bootstrap'" @click="bootstrap">
              立即补索引
            </a-button>
            <a-button
              size="small"
              :disabled="status.status !== 'failed'"
              :loading="acting === 'retry'"
              @click="retry"
            >
              重试
            </a-button>
            <a-button size="small" type="text" :loading="loading" @click="load">刷新</a-button>
          </footer>
        </section>

        <section class="idx-card">
          <header class="idx-card__head">
            <div class="idx-card__title">
              <strong>索引体检</strong>
              <span>从目标库现场读，不依赖发布计划</span>
            </div>
            <a-button size="small" :loading="reportLoading" @click="loadReport">体检</a-button>
          </header>

          <div v-if="reportError" class="idx-fail">
            <WarningOutlined class="idx-fail__icon" />
            <div class="idx-fail__body">
              <strong>{{ reportError.message }}</strong>
              <span v-if="reportError.hint">{{ reportError.hint }}</span>
            </div>
            <a-button v-if="reportError.action === 'edit'" size="small" @click="emit('edit')">
              去编辑目标
            </a-button>
            <a-button v-else size="small" @click="loadReport">重试</a-button>
          </div>

          <p v-if="!report && !reportError" class="idx-empty">
            正在读目标库目录…
          </p>
          <template v-else-if="report">
            <div v-if="report.readiness" class="idx-readiness" :class="`is-${report.readiness.status}`">
              <span class="idx-readiness__dot" />
              <div class="idx-readiness__body">
                <strong>{{ report.readiness.message }}</strong>
                <span v-if="report.readiness.hint">{{ report.readiness.hint }}</span>
              </div>
              <a-button
                v-if="report.readiness.action === 'publish'"
                size="small"
                @click="emit('publish')"
              >去数据发布</a-button>
              <a-button
                v-else-if="report.readiness.action === 'bootstrap'"
                size="small"
                type="primary"
                :loading="acting === 'bootstrap'"
                @click="bootstrap"
              >立即补索引</a-button>
            </div>

            <p v-for="note in report.notes || []" :key="note" class="idx-note">{{ note }}</p>

            <div class="idx-group">
              <div class="idx-group__head">
                <span>缺失的主键</span>
                <em>{{ (report.missing_primary_key || []).length }}</em>
              </div>
              <p v-if="!(report.missing_primary_key || []).length" class="idx-empty">平台表都有主键。</p>
              <div
                v-for="item in report.missing_primary_key || []"
                :key="`pk-${item.table}`"
                class="idx-item"
              >
                <div class="idx-item__main">
                  <code>{{ item.table }}</code>
                  <span>没有主键，身份唯一性没有保障</span>
                </div>
                <span class="idx-item__tag is-warn">需重新发布</span>
              </div>
            </div>

            <div class="idx-group">
              <div class="idx-group__head">
                <span>缺失的外键方向索引</span>
                <em>{{ (report.missing_foreign_key || []).length }}</em>
              </div>
              <p v-if="!(report.missing_foreign_key || []).length" class="idx-empty">外键方向都有可用索引。</p>
              <div
                v-for="item in report.missing_foreign_key || []"
                :key="`fk-${item.table}-${item.columns.join('_')}`"
                class="idx-item"
              >
                <div class="idx-item__main">
                  <code>{{ item.table }}</code>
                  <span>{{ item.columns.join(', ') }}</span>
                </div>
                <span class="idx-item__meta">约 {{ item.estimated_rows }} 行 · {{ item.seq_scan }} 次全表扫</span>
              </div>
            </div>

            <div class="idx-group">
              <div class="idx-group__head">
                <span>未被使用过的平台索引</span>
                <em>{{ (report.unused || []).length }}</em>
              </div>
              <p v-if="!(report.unused || []).length" class="idx-empty">没有长期未命中的平台索引。</p>
              <div v-for="item in report.unused || []" :key="`u-${item.index}`" class="idx-item">
                <div class="idx-item__main">
                  <code>{{ item.table }}</code>
                  <span>{{ item.columns.join(', ') }}</span>
                </div>
                <span class="idx-item__tag">idx_scan = 0</span>
              </div>
            </div>
          </template>
        </section>
      </div>
    </a-spin>
  </a-drawer>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { WarningOutlined } from '@ant-design/icons-vue'
import api from '@/api'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], required: true },
  target: { type: Object, default: null },
})
const emit = defineEmits(['update:open', 'refresh', 'edit', 'publish'])

const loading = ref(false)
const reportLoading = ref(false)
const acting = ref('')
const status = ref({})
const report = ref(null)
const statusError = ref(null)
const reportError = ref(null)
const actionError = ref(null)

function normalizeError(error) {
  const detail = error?.apiDetail
  if (detail && typeof detail === 'object') {
    return {
      code: detail.code || 'unknown',
      message: detail.message || error?.message || '操作失败',
      hint: detail.hint || '',
      action: detail.action || null,
    }
  }
  return {
    code: 'unknown',
    message: error?.message || '操作失败',
    hint: '',
    action: null,
  }
}

// 嵌在主平台右侧面板里，innerWidth 是 iframe 宽度而不是整屏。
const drawerWidth = computed(() => (window.innerWidth < 720 ? '100%' : 640))
const typeLabel = computed(() => {
  const map = { postgresql: 'PostgreSQL', mysql: 'MySQL', dm: '达梦' }
  return map[props.target?.target_type] || props.target?.target_type || '数据库'
})
const targetSchema = computed(() => String(props.target?.config?.schema || '').trim())
const enabled = computed(() => status.value.enabled !== false)
const counts = computed(() => {
  const raw = status.value.result?.counts || {}
  const labels = { created: '新建', covered: '已覆盖', dropped: '清理', retained: '保留', absent: '已不存在' }
  return Object.entries(labels)
    .filter(([key]) => raw[key])
    .map(([key, label]) => ({ key, label, value: raw[key] }))
})
const facts = computed(() => {
  const items = []
  if (status.value.generation) items.push({ label: '代次', value: String(status.value.generation) })
  if (status.value.attempt_count) {
    items.push({ label: '尝试', value: `${status.value.attempt_count}/${status.value.max_attempts || 3}` })
  }
  if (status.value.prune) items.push({ label: '清理', value: '已开启' })
  if (status.value.updated_at) items.push({ label: '更新', value: formatTime(status.value.updated_at) })
  return items
})
const intentWarnings = computed(() => {
  const raw = status.value.result?.warnings || []
  return raw.map(item => (item?.code ? `${item.code}${item.table ? `（${item.table}）` : ''}` : String(item)))
})

const STATUS_META = {
  not_scheduled: {
    label: '还没有同步过',
    tone: 'idle',
    hint: '下一次同步完成后会自动补索引；也可以点「立即补索引」直接读目标库。',
  },
  pending: { label: '已排队', tone: 'run', hint: '后台按目标串行执行，同一物理库不会并发做 DDL。' },
  running: { label: '执行中', tone: 'run', hint: '在线建索引不阻塞读写，但会占一部分 IO。' },
  retry: { label: '等待重试', tone: 'warn', hint: '上一次失败已退避，到时间会自动再试。' },
  completed: { label: '已完成', tone: 'ok', hint: '索引已按当前计划收敛。' },
  failed: { label: '失败', tone: 'bad', hint: '数据同步不受影响；可以点「重试」重新执行。' },
}
const statusMeta = computed(() => {
  const raw = status.value.status || 'not_scheduled'
  const meta = STATUS_META[raw] || { label: raw, tone: 'idle', hint: '' }
  if (raw === 'completed' && status.value.result?.status && status.value.result.status !== 'completed') {
    const detail = {
      disabled: '索引维护已关闭，本次没有执行。',
      policy_changed: '目标配置在同步之后改过，等下一次同步重新生成计划。',
      target_changed: '目标连接参数变了，这次计划作废。',
      superseded: '已有更新的同步结果，这次计划被取代。',
      target_unavailable: '目标已停用或删除。',
    }[status.value.result.status] || `结果：${status.value.result.status}`
    return { ...meta, hint: detail }
  }
  return meta
})

async function load() {
  if (!props.target?.id) return
  loading.value = true
  statusError.value = null
  try {
    const payload = await api.application.getTargetIndexMaintenance(props.projectId, props.target.id)
    status.value = payload?.data || payload || {}
  } catch (error) {
    statusError.value = normalizeError(error)
  } finally {
    loading.value = false
  }
}

async function loadReport() {
  if (!props.target?.id) return
  reportLoading.value = true
  reportError.value = null
  try {
    const payload = await api.application.getTargetIndexRecommendations(props.projectId, props.target.id)
    report.value = payload?.data || payload || null
  } catch (error) {
    reportError.value = normalizeError(error)
  } finally {
    reportLoading.value = false
  }
}

async function bootstrap() {
  // 体检已经明确是配置问题：直接把同一条错误摆到状态卡，别再打一次目标库。
  if (reportError.value?.action === 'edit') {
    actionError.value = reportError.value
    return
  }
  acting.value = 'bootstrap'
  actionError.value = null
  try {
    await api.application.bootstrapTargetIndexMaintenance(props.projectId, props.target.id)
    message.success('补索引任务已入队')
    await load()
    loadReport()
    emit('refresh')
  } catch (error) {
    actionError.value = normalizeError(error)
  } finally {
    acting.value = ''
  }
}

async function retry() {
  acting.value = 'retry'
  actionError.value = null
  try {
    await api.application.retryTargetIndexMaintenance(props.projectId, props.target.id)
    message.success('已重新排队')
    await load()
    emit('refresh')
  } catch (error) {
    actionError.value = normalizeError(error)
  } finally {
    acting.value = ''
  }
}

function formatTime(value) {
  if (!value) return ''
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? String(value) : parsed.toLocaleString()
}

watch(
  () => [props.open, props.target?.id],
  ([open]) => {
    if (!open) return
    // 打开就体检：没有同步过、没有索引时，用户要立刻看到目标库的现状。
    report.value = null
    statusError.value = null
    reportError.value = null
    actionError.value = null
    load()
    loadReport()
  },
  { immediate: true },
)
</script>

<style scoped>
.idx-head strong {
  display: block;
  color: #1e293b;
  font-size: 15px;
  font-weight: 600;
}
.idx-head span {
  display: block;
  margin-top: 3px;
  color: #94a3b8;
  font-size: 11.5px;
  font-weight: 400;
}

.idx-stack {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.idx-card {
  padding: 15px 16px 16px;
  border: 1px solid #e8ecf3;
  border-radius: 12px;
  background: #fff;
}

.idx-card__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}
.idx-card__title {
  min-width: 0;
}
.idx-card__title strong {
  display: block;
  overflow: hidden;
  color: #1e293b;
  font-size: 13.5px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.idx-card__title span {
  display: block;
  margin-top: 2px;
  color: #94a3b8;
  font-size: 11.5px;
}

.idx-state {
  display: flex;
  gap: 9px;
  margin-top: 14px;
  padding: 11px 12px;
  border-radius: 10px;
  background: #f8fafc;
}
.idx-state__dot {
  flex: 0 0 auto;
  width: 7px;
  height: 7px;
  margin-top: 5px;
  border-radius: 50%;
  background: #94a3b8;
}
.idx-state__dot.is-ok {
  background: #16a34a;
}
.idx-state__dot.is-warn {
  background: #f59e0b;
}
.idx-state__dot.is-bad {
  background: #dc2626;
}
.idx-state__dot.is-run {
  background: #2563eb;
}
.idx-state__text {
  min-width: 0;
}
.idx-state__text strong {
  display: block;
  color: #1e293b;
  font-size: 12.5px;
  font-weight: 600;
}
.idx-state__text span {
  display: block;
  margin-top: 3px;
  color: #64748b;
  font-size: 11.5px;
  line-height: 1.65;
}

.idx-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 18px;
  margin: 12px 0 0;
}
.idx-facts > div {
  display: flex;
  align-items: baseline;
  gap: 6px;
}
.idx-facts dt {
  color: #94a3b8;
  font-size: 11.5px;
}
.idx-facts dd {
  margin: 0;
  color: #475569;
  font-size: 11.5px;
}

.idx-counts {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 12px;
}
.idx-count {
  flex: 0 0 auto;
  min-width: 78px;
  padding: 8px 12px;
  border-radius: 9px;
  background: #f8fafc;
}
.idx-count em {
  display: block;
  color: #1e293b;
  font-size: 17px;
  font-style: normal;
  font-weight: 600;
  line-height: 1.3;
}
.idx-count small {
  display: block;
  margin-top: 1px;
  color: #94a3b8;
  font-size: 10.5px;
}

.idx-alert {
  margin-top: 12px;
}

.idx-card__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 14px;
  padding-top: 13px;
  border-top: 1px solid #f1f5f9;
}

.idx-group {
  margin-top: 16px;
}
.idx-group:first-of-type {
  margin-top: 14px;
}
.idx-group__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  padding-bottom: 7px;
  border-bottom: 1px solid #f1f5f9;
}
.idx-group__head span {
  color: #334155;
  font-size: 12px;
  font-weight: 500;
}
.idx-group__head em {
  color: #94a3b8;
  font-size: 11px;
  font-style: normal;
}

.idx-item {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 0;
  border-bottom: 1px dashed #f1f5f9;
}
.idx-item:last-child {
  border-bottom: none;
  padding-bottom: 2px;
}
.idx-item__main {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 4px 8px;
  min-width: 0;
}
.idx-item__main code {
  color: #4338ca;
  font-size: 11.5px;
}
.idx-item__main span {
  color: #64748b;
  font-size: 11.5px;
}
.idx-item__meta {
  flex: 0 0 auto;
  color: #94a3b8;
  font-size: 11px;
}
.idx-item__tag {
  flex: 0 0 auto;
  padding: 1px 7px;
  border-radius: 6px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 10.5px;
}
.idx-item__tag.is-warn {
  background: #fef3c7;
  color: #b45309;
}

.idx-empty {
  margin: 8px 0 0;
  color: #94a3b8;
  font-size: 11.5px;
  line-height: 1.7;
}
.idx-note {
  margin: 10px 0 0;
  color: #94a3b8;
  font-size: 11.5px;
  line-height: 1.7;
}
.idx-fail {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  margin-top: 12px;
  padding: 11px 12px;
  border: 1px solid #fecaca;
  border-radius: 10px;
  background: #fef2f2;
}
.idx-fail__icon {
  margin-top: 2px;
  color: #dc2626;
  font-size: 13px;
}
.idx-fail__body {
  flex: 1;
  min-width: 0;
}
.idx-fail__body strong {
  display: block;
  color: #b91c1c;
  font-size: 12px;
  font-weight: 600;
}
.idx-fail__body span {
  display: block;
  margin-top: 3px;
  color: #b91c1c;
  font-size: 11.5px;
  line-height: 1.65;
  opacity: 0.82;
}

.idx-readiness {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  margin-top: 14px;
  padding: 11px 12px;
  border-radius: 10px;
  background: #f8fafc;
}
.idx-readiness__dot {
  flex: 0 0 auto;
  width: 7px;
  height: 7px;
  margin-top: 5px;
  border-radius: 50%;
  background: #94a3b8;
}
.idx-readiness.is-ok .idx-readiness__dot {
  background: #16a34a;
}
.idx-readiness.is-needs_work .idx-readiness__dot {
  background: #f59e0b;
}
.idx-readiness__body {
  flex: 1;
  min-width: 0;
}
.idx-readiness__body strong {
  display: block;
  color: #1e293b;
  font-size: 12px;
  font-weight: 600;
}
.idx-readiness__body span {
  display: block;
  margin-top: 3px;
  color: #64748b;
  font-size: 11.5px;
  line-height: 1.65;
}
</style>
