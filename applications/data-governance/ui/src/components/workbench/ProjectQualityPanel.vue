<script setup>
import { computed, ref, watch } from 'vue'
import { useDataAccessStore } from '@/stores/data-access'
import api from '@/api'
import { t } from '@/i18n'

/**
 * 项目级质量中心面板（方案 §10.6 的 `quality.center`）。
 *
 * 定位：**项目级总览**——未处理问题数 / 其中阻断数 / 按数据来源分布，数据来自已核实的
 * `GET /v1/quality/findings/summary`（与顶栏「数据质量」徽标同源同口径）。
 * 报告明细、维度、运行控制等**完整质量中心**仍由既有 `WorkbenchQualityCenterModal`
 * 承担，这里只给它一个入口——不在面板里重造一份（避免两套口径）。
 */
const props = defineProps({
  projectId: { type: Number, default: 0 },
  active: { type: Boolean, default: false },
})

const emit = defineEmits(['open-full'])

const dataAccessStore = useDataAccessStore()

const loading = ref(false)
const errorText = ref('')
const summary = ref(null)
const loadedKey = ref('')

const hasProject = computed(() => Number(props.projectId || 0) > 0)
const openCount = computed(() => Number(summary.value?.open_count || 0))
const blockingCount = computed(() => Number(summary.value?.blocking_count || 0))
const byDatasource = computed(() => {
  const raw = summary.value?.by_datasource
  if (!raw || typeof raw !== 'object') return []
  return Object.entries(raw)
    .map(([id, counts]) => ({
      id,
      name: datasourceName(id),
      open: Number(counts?.open_count || 0),
      blocking: Number(counts?.blocking_count || 0),
    }))
    .sort((a, b) => (b.blocking - a.blocking) || (b.open - a.open))
})

/** 数据来源 id → 名称；映射不到就退回 #id（不编造名字）。 */
function datasourceName(id) {
  const key = String(id)
  const list = Array.isArray(dataAccessStore.dataSources) ? dataAccessStore.dataSources : []
  const hit = list.find(item => String(item?.id ?? item?.datasource_id ?? '') === key)
  return String(hit?.name || hit?.datasource_name || hit?.title || t('数据来源 #{0}', [key]))
}

async function loadSummary() {
  if (!hasProject.value) return
  loading.value = true
  errorText.value = ''
  try {
    const [res] = await Promise.all([
      api.quality.findingsSummary(props.projectId),
      dataAccessStore.fetchConnectors(props.projectId),
    ])
    summary.value = res?.data || res || null
    loadedKey.value = String(props.projectId)
  } catch (error) {
    errorText.value = error?.message || t('加载数据质量问题失败')
    summary.value = null
  } finally {
    loading.value = false
  }
}

watch(
  () => [props.active, props.projectId],
  () => {
    if (!props.active) return
    if (loadedKey.value === String(props.projectId)) return
    void loadSummary()
  },
  { immediate: true },
)
</script>

<template>
  <div class="project-quality">
    <header class="project-quality__head">
      <span class="project-quality__title">{{ $t('质量中心') }}</span>
      <div class="project-quality__actions">
        <button
          type="button"
          class="project-quality__btn"
          :disabled="loading || !hasProject"
          @click="loadSummary"
        > {{ $t('刷新') }} </button>
        <button
          type="button"
          class="project-quality__btn project-quality__btn--primary"
          :title="$t('打开完整质量中心：报告明细、维度得分、运行控制')"
          @click="emit('open-full')"
        > {{ $t('完整质量中心') }} </button>
      </div>
    </header>

    <div class="project-quality__body">
      <p
        v-if="!hasProject"
        class="project-quality__hint"
      > {{ $t('请先选择项目。') }} </p>
      <p
        v-else-if="loading"
        class="project-quality__hint"
      > {{ $t('正在加载…') }} </p>
      <p
        v-else-if="errorText"
        class="project-quality__hint project-quality__hint--error"
      >
        {{ errorText }}
      </p>
      <template v-else>
        <div class="project-quality__cards">
          <div class="project-quality__card">
            <span class="project-quality__card-label">{{ $t('未处理问题') }}</span>
            <strong class="project-quality__card-value">{{ openCount }}</strong>
          </div>
          <div
            class="project-quality__card"
            :class="{ 'project-quality__card--danger': blockingCount > 0 }"
          >
            <span class="project-quality__card-label">{{ $t('其中阻断') }}</span>
            <strong class="project-quality__card-value">{{ blockingCount }}</strong>
          </div>
          <div class="project-quality__card">
            <span class="project-quality__card-label">{{ $t('涉及数据来源') }}</span>
            <strong class="project-quality__card-value">{{ byDatasource.length }}</strong>
          </div>
        </div>

        <p
          v-if="!byDatasource.length"
          class="project-quality__hint"
        > {{ $t('当前项目没有未处理的数据质量问题。报告明细与维度得分可在「完整质量中心」查看。') }} </p>
        <ul
          v-else
          class="project-quality__list"
        >
          <li
            v-for="item in byDatasource"
            :key="item.id"
            class="project-quality__item"
          >
            <span class="project-quality__item-name">{{ item.name }}</span>
            <span class="project-quality__item-counts">
              {{ $t('\u007b0\u007d 个未处理', [item.open]) }} <em
                v-if="item.blocking"
                class="project-quality__tag project-quality__tag--danger"
              >{{ $t('\u007b0\u007d 阻断', [item.blocking]) }}</em>
            </span>
          </li>
        </ul>
      </template>
    </div>
  </div>
</template>

<style scoped>
.project-quality {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: #fff;
}

.project-quality__head {
  flex: 0 0 auto;
  height: 40px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 0 12px;
  border-bottom: 1px solid #eef2f7;
}
.project-quality__title { font-size: 13px; font-weight: 600; color: #334155; }
.project-quality__actions { display: flex; align-items: center; gap: 6px; }

.project-quality__btn {
  border: 1px solid #dbe3ef;
  border-radius: 8px;
  background: #fff;
  color: #64748b;
  font-size: 12px;
  padding: 3px 8px;
  cursor: pointer;
}
.project-quality__btn:hover:not(:disabled) { background: #f1f5f9; color: #334155; }
.project-quality__btn:disabled { opacity: 0.6; cursor: default; }
.project-quality__btn--primary { color: #4f46e5; border-color: #c7d2fe; background: #eef2ff; }
.project-quality__btn--primary:hover:not(:disabled) { background: #e0e7ff; color: #4338ca; }

.project-quality__body {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  padding: 10px 12px 16px;
}

.project-quality__hint {
  margin: 8px 0 0;
  color: #64748b;
  font-size: 13px;
  line-height: 20px;
}
.project-quality__hint--error { color: #b91c1c; }

.project-quality__cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(96px, 1fr));
  gap: 8px;
  margin-bottom: 10px;
}
.project-quality__card {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 10px;
  border: 1px solid #e8edf5;
  border-radius: 10px;
  background: #fbfcfe;
}
.project-quality__card--danger { background: #fef2f2; border-color: #fecaca; }
.project-quality__card-label { font-size: 12px; color: #64748b; }
.project-quality__card-value { font-size: 20px; color: #1e293b; line-height: 24px; }
.project-quality__card--danger .project-quality__card-value { color: #b91c1c; }

.project-quality__list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 6px;
}
.project-quality__item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border: 1px solid #e8edf5;
  border-radius: 10px;
  background: #fbfcfe;
}
.project-quality__item-name {
  min-width: 0;
  font-size: 13px;
  color: #1e293b;
  overflow-wrap: anywhere;
}
.project-quality__item-counts {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: #64748b;
}
.project-quality__tag {
  font-style: normal;
  padding: 1px 6px;
  border-radius: 99px;
  background: #f1f5f9;
  color: #64748b;
}
.project-quality__tag--danger { background: #fee2e2; color: #b91c1c; }
</style>
