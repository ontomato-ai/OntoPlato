<script setup>
/**
 * 文档抽取结果弹框：文档 → 分片 → 原文 → 知识 → 本体，一屏看完。
 *
 * 用户反馈（2026-09-19）：原来是在列表里点开一行、面板挤在行内，看原文、看分片、看产出、
 * 看本体要来回滚动，太不方便。改成大弹框：左侧分片清单（可筛选、可连着翻），右侧是选中
 * 分片的**完整原文** + 该分片产出的知识 + 关联的本体；所有数字来自平台，缺定位就如实说。
 */
import { computed, ref, watch } from 'vue'
import { ReloadOutlined, LeftOutlined, RightOutlined, FileTextOutlined } from '@ant-design/icons-vue'
import api from '@/api'
import {
  buildDocumentDrilldown,
  chunkPositionLabel,
  documentCoverageNotices,
  documentCoverageSummary,
  filterChunkRows,
  stepChunkIndex,
} from './documentExtractionDrilldown.js'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: Number, default: 0 },
  sourceId: { type: Number, default: 0 },
  sourceName: { type: String, default: '' },
})

const emit = defineEmits(['update:open'])

const PAGE_SIZE = 50

const loading = ref(false)
const loadError = ref('')
const view = ref(null)
const filter = ref('all')
const selectedChunkIndex = ref(null)
let requestSequence = 0

const filterOptions = computed(() => {
  const rows = view.value?.chunks || []
  const cited = rows.filter((row) => row.cited).length
  return [
    { key: 'all', label: t('全部分片'), count: rows.length },
    { key: 'cited', label: t('已产出'), count: cited },
    { key: 'uncited', label: t('未产出'), count: rows.length - cited },
  ]
})

const visibleChunks = computed(() => filterChunkRows(view.value?.chunks || [], filter.value))
const summaryParts = computed(() => documentCoverageSummary(view.value))
const notices = computed(() => documentCoverageNotices(view.value))
const selectedChunk = computed(
  () => visibleChunks.value.find((row) => row.chunkIndex === selectedChunkIndex.value) || null,
)
const positionLabel = computed(() => chunkPositionLabel(visibleChunks.value, selectedChunkIndex.value))
const canStepBack = computed(() => positionLabel.value.position > 1)
const canStepForward = computed(
  () => positionLabel.value.position > 0 && positionLabel.value.position < positionLabel.value.total,
)

async function load({ append = false } = {}) {
  const projectId = Number(props.projectId)
  const sourceId = Number(props.sourceId)
  if (!Number.isFinite(projectId) || projectId <= 0 || !Number.isFinite(sourceId) || sourceId <= 0) return
  const sequence = ++requestSequence
  loading.value = true
  loadError.value = ''
  try {
    const offset = append ? Number(view.value?.nextOffset || 0) : 0
    const payload = await api.knowledge.getDocumentChunks(projectId, sourceId, {
      chunk_offset: offset,
      chunk_limit: PAGE_SIZE,
    })
    if (sequence !== requestSequence) return
    const next = buildDocumentDrilldown(payload || {})
    if (append && view.value) {
      next.chunks = [...view.value.chunks, ...next.chunks]
      next.uncitedChunks = [...view.value.uncitedChunks, ...next.uncitedChunks]
    }
    view.value = next
    if (!append) selectedChunkIndex.value = next.chunks[0]?.chunkIndex ?? null
  } catch (error) {
    if (sequence !== requestSequence) return
    loadError.value = error?.message || t('分片明细加载失败')
    if (!append) view.value = null
  } finally {
    if (sequence === requestSequence) loading.value = false
  }
}

function close() {
  emit('update:open', false)
}

function selectChunk(row) {
  selectedChunkIndex.value = row.chunkIndex
}

/** 切换筛选后选中项可能不在清单里 → 落到清单第一项，不留下空白右栏 */
function applyFilter(key) {
  filter.value = key
  const rows = filterChunkRows(view.value?.chunks || [], key)
  if (!rows.some((row) => row.chunkIndex === selectedChunkIndex.value)) {
    selectedChunkIndex.value = rows[0]?.chunkIndex ?? null
  }
}

function step(direction) {
  const next = stepChunkIndex(visibleChunks.value, selectedChunkIndex.value, direction)
  if (next !== null) selectedChunkIndex.value = next
}

watch(
  () => [props.open, props.projectId, props.sourceId],
  ([open]) => {
    if (!open) return
    filter.value = 'all'
    selectedChunkIndex.value = null
    view.value = null
    load()
  },
  { immediate: true },
)
</script>

<template>
  <a-modal
    :open="open"
    :width="1180"
    :footer="null"
    centered
    wrap-class-name="doc-drilldown-modal"
    :title="$t('文档抽取结果 · \u007b0\u007d', [view?.sourceName || sourceName || ''])"
    @cancel="close"
  >
    <div class="doc-drilldown">
      <div v-if="loading && !view" class="doc-drilldown__state">
        <a-spin size="small" />
        <span>{{ $t('正在读取分片与抽取结果') }}</span>
      </div>

      <div v-else-if="loadError" class="doc-drilldown__state doc-drilldown__state--error">
        <span>{{ loadError }}</span>
        <a-button size="small" @click="load()">{{ $t('重试') }}</a-button>
      </div>

      <template v-else-if="view">
        <header class="doc-drilldown__head">
          <span class="doc-drilldown__badge" :class="`tone-${view.badge.tone}`">{{ view.badge.label }}</span>
          <div class="doc-drilldown__facts">
            <span v-for="part in summaryParts" :key="part">{{ part }}</span>
          </div>
          <button
            class="doc-drilldown__refresh"
            type="button"
            :aria-label="$t('刷新分片明细')"
            :disabled="loading"
            @click="load()"
          >
            <ReloadOutlined :spin="loading" />
          </button>
        </header>

        <a-alert
          v-for="notice in notices"
          :key="notice"
          class="doc-drilldown__notice"
          type="warning"
          :message="notice"
          show-icon
        />

        <a-empty
          v-if="!view.chunkTotal"
          :description="$t('这份资料还没有解析出分片；文档解析在数据接入阶段完成。')"
        />

        <div v-else class="doc-drilldown__body">
          <aside class="doc-drilldown__aside" :aria-label="$t('分片清单')">
            <div class="doc-drilldown__filters" role="tablist" :aria-label="$t('分片筛选')">
              <button
                v-for="option in filterOptions"
                :key="option.key"
                type="button"
                role="tab"
                :aria-selected="filter === option.key"
                :class="{ active: filter === option.key }"
                @click="applyFilter(option.key)"
              >
                {{ option.label }} <span>{{ option.count }}</span>
              </button>
            </div>

            <p v-if="!visibleChunks.length" class="doc-drilldown__aside-empty">
              {{ filter === 'uncited' ? $t('每个分片都产出了知识') : $t('该筛选下没有分片') }}
            </p>

            <ul v-else class="doc-drilldown__list">
              <li v-for="row in visibleChunks" :key="row.chunkKey || `chunk-${row.chunkIndex}`">
                <button
                  type="button"
                  class="doc-drilldown__item"
                  :class="{ 'is-active': row.chunkIndex === selectedChunkIndex }"
                  :aria-current="row.chunkIndex === selectedChunkIndex ? 'true' : 'false'"
                  @click="selectChunk(row)"
                >
                  <span class="doc-drilldown__item-top">
                    <span class="doc-drilldown__index">#{{ row.chunkIndex }}</span>
                    <span class="doc-drilldown__chapter" :title="row.chapterTitle">
                      {{ row.chapterTitle || $t('未标注章节') }}
                    </span>
                  </span>
                  <span class="doc-drilldown__item-bottom">
                    <span v-if="row.anchorLabel" class="doc-drilldown__anchor">{{ row.anchorLabel }}</span>
                    <span class="doc-drilldown__size">{{ $t('\u007b0\u007d 字', [row.charCount]) }}</span>
                    <span class="doc-drilldown__result" :class="row.cited ? 'is-cited' : 'is-empty'">
                      {{ row.cited ? $t('产出 \u007b0\u007d 条', [row.knowledge.length]) : $t('未产出') }}
                    </span>
                  </span>
                </button>
              </li>
            </ul>

            <div v-if="view.truncated" class="doc-drilldown__more">
              <a-button size="small" :loading="loading" @click="load({ append: true })">{{ $t('加载更多分片') }}</a-button>
            </div>
          </aside>

          <section class="doc-drilldown__main" :aria-label="$t('分片原文与抽取结果')">
            <template v-if="selectedChunk">
              <header class="doc-drilldown__chunk-head">
                <div class="doc-drilldown__chunk-title">
                  <strong>#{{ selectedChunk.chunkIndex }}</strong>
                  <span>{{ selectedChunk.chapterTitle || $t('未标注章节') }}</span>
                  <span v-if="selectedChunk.anchorLabel" class="doc-drilldown__anchor">
                    {{ selectedChunk.anchorLabel }}
                  </span>
                  <span class="doc-drilldown__size">{{ $t('\u007b0\u007d 字', [selectedChunk.charCount]) }}</span>
                </div>
                <div class="doc-drilldown__stepper">
                  <span class="doc-drilldown__position"> {{ $t('第 \u007b0\u007d / \u007b1\u007d 个分片', [positionLabel.position, positionLabel.total]) }} </span>
                  <a-tooltip :title="$t('上一个分片')">
                    <a-button size="small" :disabled="!canStepBack" @click="step(-1)">
                      <LeftOutlined />
                    </a-button>
                  </a-tooltip>
                  <a-tooltip :title="$t('下一个分片')">
                    <a-button size="small" :disabled="!canStepForward" @click="step(1)">
                      <RightOutlined />
                    </a-button>
                  </a-tooltip>
                </div>
              </header>

              <div class="doc-drilldown__section">
                <div class="doc-drilldown__section-title">
                  <FileTextOutlined />
                  <span>{{ $t('原文') }}</span>
                  <span v-if="selectedChunk.contentTruncated" class="doc-drilldown__hint"> {{ $t('正文过长，已截断展示') }} </span>
                </div>
                <pre class="doc-drilldown__text">{{ selectedChunk.content || $t('（这个分片没有正文）') }}</pre>
              </div>

              <div class="doc-drilldown__section">
                <div class="doc-drilldown__section-title">
                  <span>{{ $t('这个分片产出的知识') }}</span>
                  <span class="doc-drilldown__hint">{{ $t('\u007b0\u007d 条', [selectedChunk.knowledge.length]) }}</span>
                </div>

                <div v-if="!selectedChunk.knowledge.length" class="doc-drilldown__none"> {{ $t('这个分片还没有产出任何知识。可能是目录、声明等无业务信息的片段；若确有业务事实，说明这一轮还没抽到。') }} </div>

                <div v-for="item in selectedChunk.knowledge" :key="item.key" class="doc-drilldown__knowledge">
                  <div class="doc-drilldown__knowledge-head">
                    <a-tag color="blue">{{ item.typeLabel }}</a-tag>
                    <strong>{{ item.name }}</strong>
                    <span class="doc-drilldown__confidence"> {{ $t('置信度 \u007b0\u007d%', [Math.round((item.confidence || 0) * 100)]) }} </span>
                    <span v-if="item.linkSourceLabel" class="doc-drilldown__link-source">
                      {{ item.linkSourceLabel }}
                    </span>
                  </div>
                  <p v-if="item.description" class="doc-drilldown__definition">{{ item.description }}</p>
                  <div v-if="item.endpoints?.length" class="doc-drilldown__endpoints">
                    {{ item.endpoints.join(' → ') }}
                  </div>
                  <p v-if="item.snippet" class="doc-drilldown__snippet">{{ $t('原文引用：\u007b0\u007d', [item.snippet]) }}</p>
                  <div v-if="item.ontologyTargets.length" class="doc-drilldown__targets">
                    <span class="doc-drilldown__targets-label">{{ $t('已建模为') }}</span>
                    <a-tag v-for="target in item.ontologyTargets" :key="`${target.type}-${target.key}`">
                      {{ target.typeLabel }} · {{ target.key }}
                    </a-tag>
                  </div>
                </div>
              </div>

              <div v-if="selectedChunk.ontologyTargets.length" class="doc-drilldown__section">
                <div class="doc-drilldown__section-title">
                  <span>{{ $t('这个分片关联到的本体') }}</span>
                  <span class="doc-drilldown__hint">{{ $t('\u007b0\u007d 项', [selectedChunk.ontologyTargets.length]) }}</span>
                </div>
                <div class="doc-drilldown__targets">
                  <a-tag
                    v-for="target in selectedChunk.ontologyTargets"
                    :key="`${target.type}-${target.key}`"
                    color="purple"
                  >
                    {{ target.typeLabel }} · {{ target.key }}
                  </a-tag>
                </div>
              </div>
            </template>

            <a-empty v-else :description="$t('左侧选一个分片查看原文与抽取结果')" />

            <div v-if="view.unplacedKnowledge.length" class="doc-drilldown__unplaced">
              <div class="doc-drilldown__unplaced-title">
                {{ $t('\u007b0\u007d 条知识没有分片定位（出处只能追溯到资料级）', [view.unplacedKnowledge.length]) }} </div>
              <ul>
                <li v-for="item in view.unplacedKnowledge" :key="item.key">
                  {{ item.typeLabel }} · {{ item.name }}
                </li>
              </ul>
            </div>
          </section>
        </div>
      </template>
    </div>
  </a-modal>
</template>

<style scoped>
.doc-drilldown {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.doc-drilldown__state {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 24px 4px;
  color: #64748b;
  font-size: 13px;
}

.doc-drilldown__state--error {
  color: #b91c1c;
}

.doc-drilldown__head {
  display: flex;
  align-items: center;
  gap: 10px;
}

/* 与「文档资料」列表同一套表达：浅底圆角标签 + 状态圆点，不用整块彩色背景 */
.doc-drilldown__badge {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 9px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #f8fafc;
  color: #475569;
  font-size: 12px;
  font-weight: 700;
}

.doc-drilldown__badge::before {
  content: '';
  flex: 0 0 auto;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #cbd5e1;
}

.doc-drilldown__badge.tone-good::before {
  background: #16a34a;
}

.doc-drilldown__badge.tone-partial::before {
  background: #d97706;
}

.doc-drilldown__badge.tone-low::before {
  background: #dc2626;
}

.doc-drilldown__facts {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 12px;
  color: #475569;
  font-size: 12px;
}

.doc-drilldown__refresh {
  margin-left: auto;
  width: 26px;
  height: 26px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: #475569;
  cursor: pointer;
}

.doc-drilldown__refresh:hover:not(:disabled) {
  background: #eef2ff;
  color: #4f46e5;
}

.doc-drilldown__notice {
  border-radius: 8px;
}

.doc-drilldown__body {
  display: flex;
  gap: 12px;
  align-items: stretch;
  min-height: 460px;
}

.doc-drilldown__aside {
  flex: 0 0 292px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px;
  border-radius: 10px;
  background: #f6f8ff;
  max-height: 62vh;
  overflow-y: auto;
}

.doc-drilldown__filters {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.doc-drilldown__filters button {
  min-height: 26px;
  padding: 0 9px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: #475569;
  cursor: pointer;
  font-size: 12px;
  font-weight: 600;
}

.doc-drilldown__filters button.active {
  background: #eef2ff;
  color: #4f46e5;
}

.doc-drilldown__aside-empty {
  margin: 0;
  padding: 10px 2px;
  color: #64748b;
  font-size: 12px;
}

.doc-drilldown__list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.doc-drilldown__item {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  border: 0;
  border-radius: 9px;
  background: #fff;
  box-shadow: 0 1px 2px rgba(15, 23, 42, .05);
  cursor: pointer;
  text-align: left;
}

.doc-drilldown__item:hover {
  background: #f8faff;
}

.doc-drilldown__item.is-active {
  background: #eef2ff;
  box-shadow: 0 0 0 1px #c7d2fe inset;
}

.doc-drilldown__item-top,
.doc-drilldown__item-bottom {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.doc-drilldown__index {
  flex: 0 0 auto;
  color: #64748b;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.doc-drilldown__chapter {
  flex: 1 1 auto;
  min-width: 0;
  color: #0f172a;
  font-size: 12.5px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.doc-drilldown__anchor {
  flex: 0 0 auto;
  padding: 1px 6px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 11px;
}

.doc-drilldown__size {
  flex: 0 0 auto;
  color: #94a3b8;
  font-size: 11px;
}

.doc-drilldown__result {
  flex: 0 0 auto;
  margin-left: auto;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
}

.doc-drilldown__result.is-cited {
  background: #eef2ff;
  color: #4338ca;
}

.doc-drilldown__result.is-empty {
  background: #f1f5f9;
  color: #64748b;
}

.doc-drilldown__more {
  display: flex;
  justify-content: center;
  padding-top: 2px;
}

.doc-drilldown__main {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-height: 62vh;
  overflow-y: auto;
  padding-right: 4px;
}

.doc-drilldown__chunk-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.doc-drilldown__chunk-title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  font-size: 13px;
  color: #0f172a;
}

.doc-drilldown__stepper {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.doc-drilldown__position {
  color: #64748b;
  font-size: 12px;
}

.doc-drilldown__section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.doc-drilldown__section-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: #0f172a;
  font-size: 13px;
  font-weight: 650;
}

.doc-drilldown__hint {
  color: #94a3b8;
  font-size: 12px;
  font-weight: 400;
}

.doc-drilldown__text {
  margin: 0;
  padding: 12px 14px;
  border-radius: 10px;
  background: #f8fafc;
  color: #1e293b;
  font-size: 12.5px;
  line-height: 22px;
  white-space: pre-wrap;
  word-break: break-word;
  font-family: inherit;
  max-height: 320px;
  overflow-y: auto;
}

.doc-drilldown__none {
  padding: 10px 12px;
  border-radius: 8px;
  background: #f8fafc;
  color: #64748b;
  font-size: 12px;
}

.doc-drilldown__knowledge {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 10px 12px;
  border-radius: 9px;
  background: #f8faff;
}

.doc-drilldown__knowledge-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 13px;
}

.doc-drilldown__confidence,
.doc-drilldown__link-source {
  color: #94a3b8;
  font-size: 12px;
}

.doc-drilldown__definition,
.doc-drilldown__endpoints {
  margin: 0;
  color: #475569;
  font-size: 12px;
  line-height: 19px;
}

.doc-drilldown__snippet {
  margin: 0;
  padding: 6px 9px;
  border-radius: 6px;
  background: #fff;
  color: #334155;
  font-size: 12px;
  line-height: 19px;
}

.doc-drilldown__targets {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.doc-drilldown__targets-label {
  color: #94a3b8;
  font-size: 12px;
}

.doc-drilldown__unplaced {
  padding: 10px 12px;
  border-radius: 8px;
  background: #fff7ed;
  color: #9a3412;
  font-size: 12px;
}

.doc-drilldown__unplaced-title {
  font-weight: 650;
  margin-bottom: 4px;
}

.doc-drilldown__unplaced ul {
  margin: 0;
  padding-left: 18px;
}
</style>
