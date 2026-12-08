<template>
  <a-modal
    :open="open"
    :title="title"
    width="860px"
    :footer="null"
    destroy-on-close
    @cancel="$emit('close')"
  >
    <div class="structure-review">
      <a-alert
        v-if="report?.hint"
        :type="alertType"
        show-icon
        :message="report.hint"
        :description="reportDescription"
        class="structure-review__summary"
      />

      <div class="structure-review__counts">
        <a-tag color="orange">安全处理 {{ counts.auto }}</a-tag>
        <a-tag color="red">人工确认 {{ counts.review }}</a-tag>
        <a-tag color="blue">同步时处理 {{ counts.pending_sync }}</a-tag>
        <a-tag>提示 {{ counts.info }}</a-tag>
      </div>

      <section v-if="reviewItems.length" class="structure-review__section">
        <header>
          <strong>需要人工确认</strong>
          <span>这些项目不会由安全迁移自动处理</span>
        </header>
        <article v-for="(item, index) in reviewItems" :key="itemKey(item, index)" class="structure-review__item is-review">
          <div class="structure-review__item-head">
            <strong>{{ item.table || '-' }}<template v-if="item.column">.{{ item.column }}</template></strong>
            <a-tag color="red">{{ item.code || 'review' }}</a-tag>
          </div>
          <p>{{ item.detail || '-' }}</p>
          <div class="structure-review__action">
            <span>建议动作</span>
            <em>{{ item.code === 'pk_mismatch' ? '请目标库管理员在维护窗口核对表的 object_id、重复值和空值，修复主键后回到这里重新检测。' : (item.action || item.detail || '在目标库核对该表结构后重新检测。') }}</em>
          </div>
        </article>
      </section>

      <section v-if="autoItems.length" class="structure-review__section">
        <header>
          <strong>安全结构处理</strong>
          <span>只处理约束和历史非空列，不删除数据</span>
        </header>
        <article v-for="(item, index) in autoItems" :key="itemKey(item, index)" class="structure-review__item">
          <div class="structure-review__item-head">
            <strong>{{ item.table || '-' }}<template v-if="item.column">.{{ item.column }}</template></strong>
            <a-tag color="orange">{{ item.code || 'auto' }}</a-tag>
          </div>
          <p>{{ item.detail || '-' }}</p>
        </article>
      </section>

      <section v-if="pendingItems.length" class="structure-review__section">
        <header>
          <strong>同步时自动处理</strong>
          <span>建表、补列等动作不需要提前迁移</span>
        </header>
        <article v-for="(item, index) in pendingItems" :key="itemKey(item, index)" class="structure-review__item">
          <div class="structure-review__item-head">
            <strong>{{ item.table || '-' }}<template v-if="item.column">.{{ item.column }}</template></strong>
            <a-tag color="blue">{{ item.code || 'sync' }}</a-tag>
          </div>
          <p>{{ item.detail || '-' }}</p>
        </article>
      </section>

      <section v-if="infoItems.length" class="structure-review__section">
        <header>
          <strong>历史数据与提示</strong>
          <span>不会阻断本次同步，仅用于确认和追溯</span>
        </header>
        <article v-for="(item, index) in infoItems" :key="itemKey(item, index)" class="structure-review__item">
          <div class="structure-review__item-head">
            <strong>{{ item.table || '-' }}</strong>
            <a-tag>{{ item.code || 'info' }}</a-tag>
          </div>
          <p>{{ item.detail || '-' }}</p>
        </article>
      </section>

      <a-empty v-if="!allItems.length && report?.status !== 'unknown' && report?.status !== 'unreachable'" description="本次结构预检没有发现问题" />

      <footer class="structure-review__footer">
        <a-button :loading="loading" @click="$emit('recheck')">重新检测</a-button>
        <a-button type="primary" @click="$emit('close')">知道了</a-button>
      </footer>
    </div>
  </a-modal>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  open: { type: Boolean, default: false },
  target: { type: Object, default: () => ({}) },
  report: { type: Object, default: () => ({}) },
  loading: { type: Boolean, default: false },
})
defineEmits(['close', 'recheck'])

const title = computed(() => `目标结构检查 · ${props.target?.name || props.target?.target_key || '目标'}`)
const counts = computed(() => ({
  auto: props.report?.counts?.auto ?? (props.report?.auto || []).length,
  review: props.report?.counts?.review ?? (props.report?.review || []).length,
  pending_sync: props.report?.counts?.pending_sync ?? (props.report?.pending_sync || []).length,
  info: props.report?.counts?.info ?? (props.report?.info || []).length,
}))
const reviewItems = computed(() => props.report?.review || [])
const autoItems = computed(() => props.report?.auto || [])
const pendingItems = computed(() => props.report?.pending_sync || [])
const infoItems = computed(() => props.report?.info ?? props.report?.data_drift ?? [])
const allItems = computed(() => [...reviewItems.value, ...autoItems.value, ...pendingItems.value, ...infoItems.value])
const alertType = computed(() => ['unknown', 'unreachable'].includes(props.report?.status) ? 'error' : reviewItems.value.length ? 'warning' : autoItems.value.length ? 'info' : 'success')
const reportDescription = computed(() => {
  if (['unknown', 'unreachable'].includes(props.report?.status)) return '请检查目标连接后重新检测。'
  if (reviewItems.value.length) {
    return '人工确认项必须按清单处理或明确调整同步范围；系统不会用临时确认绕过目标主键和关系契约。'
  }
  if (autoItems.value.length) return '可在「目标系统」里查看迁移预演并执行安全结构升级。'
  return '当前目标结构可供同步。'
})
function itemKey(item, index) {
  return `${item.code || 'item'}:${item.table || ''}:${item.column || ''}:${index}`
}
</script>

<style scoped>
.structure-review { display: flex; flex-direction: column; gap: 14px; }
.structure-review__summary { margin: 0; }
.structure-review__counts { display: flex; flex-wrap: wrap; gap: 8px; }
.structure-review__section { border: 1px solid #e8ecf3; border-radius: 10px; overflow: hidden; }
.structure-review__section > header { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; padding: 10px 12px; background: #f8fafc; border-bottom: 1px solid #eef2f7; }
.structure-review__section > header span { color: #64748b; font-size: 12px; }
.structure-review__item { padding: 10px 12px; border-bottom: 1px solid #f1f5f9; }
.structure-review__item:last-child { border-bottom: 0; }
.structure-review__item.is-review { background: #fffafa; }
.structure-review__item-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.structure-review__item p { margin: 6px 0 0; color: #475569; line-height: 1.6; }
.structure-review__action { display: flex; gap: 8px; margin-top: 7px; color: #64748b; font-size: 12px; }
.structure-review__action em { color: #b45309; font-style: normal; font-weight: 600; }
.structure-review__footer { display: flex; justify-content: flex-end; gap: 8px; padding-top: 2px; }
</style>
