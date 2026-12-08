<template>
  <a-modal
    :open="open"
    width="min(1120px, calc(100vw - 48px))"
    :footer="null"
    :destroy-on-close="false"
    wrap-class-name="ontology-sync-impact-modal"
    @update:open="$emit('update:open', $event)"
  >
    <section class="sync-impact-shell">
      <header class="sync-impact-header">
        <div>
          <span class="sync-impact-kicker">{{ $t('能力边界说明') }}</span>
          <h2>{{ $t('本体变更的同步影响') }}</h2>
          <p> {{ $t('把当前工作稿相对最近已发布版本的变更，翻译成各目标系统实际会执行的结构收敛动作， 并标注不支持、需要人工绕行的项。') }} </p>
        </div>
      </header>

      <div v-if="loading" class="sync-impact-loading" :aria-label="$t('正在计算结构变更影响')">
        <a-spin />
        <span>{{ $t('正在对比版本并计算结构变更影响…') }}</span>
      </div>

      <a-alert
        v-else-if="error"
        type="warning"
        show-icon
        :message="error"
        :description="$t('可能是项目尚未发布任何版本，或版本信息不完整。发布首个版本后再查看。')"
      />

      <template v-else>
        <a-alert
          v-if="m3HardChanges.length"
          type="warning"
          show-icon
          :message="$t('检测到 M3 硬边界变更')"
          :description="$t('以下变更 M3 原生不支持：\u007b0\u007d。建议在数据同步页为当前本体创建蓝绿命名空间（旧命名空间保留用于回滚），全量同步后切换默认命名空间。', [m3HardChanges.join('、')])"
        />

        <section class="sync-impact-intents">
          <h3>{{ $t('本次结构变更') }}</h3>
          <p v-if="!hasAnyIntent" class="sync-impact-empty">{{ $t('当前工作稿与最近已发布版本结构一致，无结构变更。') }}</p>
          <div v-else class="sync-impact-intent-grid">
            <div v-for="group in intentGroups" :key="group.key" class="sync-impact-intent-card">
              <header>
                <strong>{{ group.label }}</strong>
                <span>{{ group.count }}</span>
              </header>
              <ul v-if="group.items.length">
                <li v-for="item in group.items" :key="item">
                  <template v-if="group.renamed">{{ item.from }} → {{ item.to }}</template>
                  <template v-else>{{ item }}</template>
                </li>
              </ul>
              <p v-else class="sync-impact-intent-none">{{ $t('无') }}</p>
            </div>
          </div>
        </section>

        <section class="sync-impact-matrix">
          <h3>{{ $t('各目标系统的收敛动作') }}</h3>
          <p>{{ $t('下表说明每类结构变更在 M3、PostgreSQL、MySQL 三种目标里会执行的动作与能力边界。') }}</p>
          <a-table
            :columns="matrixColumns"
            :data-source="matrixRows"
            :pagination="false"
            size="middle"
            row-key="intent"
          />
        </section>

        <section class="sync-impact-note">
          <h3>{{ $t('说明') }}</h3>
          <ul>
            <li><strong>{{ $t('rename 保留数据') }}</strong>{{ $t('：M3 用') }} <code>alter class rename</code>{{ $t('，SQL 用') }} <code>RENAME COLUMN / RENAME TO</code>{{ $t('，均保留原数据。') }}</li>
            <li><strong>{{ $t('破坏性变更走 review') }}</strong>{{ $t('：对象/属性的删除、重命名、类型变更默认不会自动同步（') }}<code>ontology_change.auto_scope=additive_only</code>{{ $t('），需在数据同步页确认后执行。') }}</li>
            <li><strong>{{ $t('M3 硬边界') }}</strong>{{ $t('：字段类型变更、对象/关系重命名 M3 原生不支持，需换命名空间或删旧建新。') }}</li>
          </ul>
        </section>
      </template>
    </section>
  </a-modal>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { ontology } from '@/api'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: null },
  ontologyId: { type: [Number, String], default: null },
})
defineEmits(['update:open'])

const loading = ref(false)
const error = ref('')
const structureChanges = ref(null)

async function loadImpact() {
  if (!props.open || !props.projectId || !props.ontologyId) return
  loading.value = true
  error.value = ''
  structureChanges.value = null
  try {
    const response = await ontology.getVersionDiff(props.projectId, props.ontologyId)
    const data = response?.data || response
    structureChanges.value = data?.structure_changes || null
    if (!structureChanges.value) error.value = t('未获取到结构变更信息')
  } catch (e) {
    error.value = e?.response?.data?.detail || e?.message || t('计算结构变更影响失败')
  } finally {
    loading.value = false
  }
}

watch(() => props.open, (open) => { if (open) loadImpact() })

const sc = computed(() => structureChanges.value || {})

const intentGroups = computed(() => {
  const list = (v) => (Array.isArray(v) ? v : [])
  const renamePairs = (v) => Object.entries(v || {}).map(([from, to]) => ({ from, to }))
  const objectRenamed = renamePairs(sc.value.object_renamed)
  const attributeRenamed = renamePairs(sc.value.attribute_renamed)
  const relationshipRenamed = renamePairs(sc.value.relationship_renamed)
  const groups = [
    { key: 'object', label: t('对象'), count: 0, items: [], renamed: false },
    { key: 'attribute', label: t('属性'), count: 0, items: [], renamed: false },
    { key: 'relationship', label: t('关系'), count: 0, items: [], renamed: false },
  ]
  const objectAdded = list(sc.value.object_added).map(item => item?.entity_key || item?.class_name || item?.name)
  const objectRemoved = list(sc.value.object_removed).map(item => item?.entity_key || item?.class_name || item?.name)
  const attributeAdded = list(sc.value.attribute_added).map(item => item?.entity_key || item?.name || item?.attribute_key)
  const attributeRemoved = list(sc.value.attribute_removed).map(item => item?.entity_key || item?.name || item?.attribute_key)
  const attributeTypeChanged = list(sc.value.attribute_type_changed).map(item => item?.name || item?.attribute_key)
  const relationshipAdded = list(sc.value.relationship_added).map(item => item?.relationship_key || item?.edge_name || item?.name)
  const relationshipRemoved = list(sc.value.relationship_removed).map(item => item?.relationship_key || item?.edge_name || item?.name)
  groups[0].items = [
    ...objectAdded.map(n => `+ ${n}`),
    ...objectRemoved.map(n => `- ${n}`),
    ...objectRenamed.map(r => `${r.from} → ${r.to}`),
  ]
  groups[1].items = [
    ...attributeAdded.map(n => `+ ${n}`),
    ...attributeRemoved.map(n => `- ${n}`),
    ...attributeRenamed.map(r => `${r.from} → ${r.to}`),
    ...attributeTypeChanged.map(n => `~ ${n}`),
  ]
  groups[2].items = [
    ...relationshipAdded.map(n => `+ ${n}`),
    ...relationshipRemoved.map(n => `- ${n}`),
    ...relationshipRenamed.map(r => `${r.from} → ${r.to}`),
  ]
  groups.forEach(g => { g.count = g.items.length })
  return groups
})

const hasAnyIntent = computed(() => intentGroups.value.some(g => g.count > 0))

// M3 硬边界变更：类型变更 / 对象重命名 / 关系重命名，M3 原生不支持，需换命名空间或删旧建新。
const m3HardChanges = computed(() => {
  const list = (v) => (Array.isArray(v) ? v : [])
  const items = []
  const typeChanged = list(sc.value.attribute_type_changed)
  const objectRenamed = Object.entries(sc.value.object_renamed || {})
  const relationshipRenamed = Object.entries(sc.value.relationship_renamed || {})
  if (typeChanged.length) items.push(t('属性类型变更 {0} 处', [typeChanged.length]))
  if (objectRenamed.length) items.push(t('对象重命名 {0} 处', [objectRenamed.length]))
  if (relationshipRenamed.length) items.push(t('关系重命名 {0} 处', [relationshipRenamed.length]))
  return items
})

const matrixColumns = [
  { title: t('变更类型'), dataIndex: 'intent', key: 'intent', width: 200 },
  { title: 'M3 / ONN', dataIndex: 'm3', key: 'm3' },
  { title: 'PostgreSQL', dataIndex: 'pg', key: 'pg' },
  { title: 'MySQL', dataIndex: 'mysql', key: 'mysql' },
]

const matrixRows = [
  { intent: t('新增对象'), m3: 'create class', pg: 'CREATE TABLE', mysql: 'CREATE TABLE', key: 'object_added' },
  { intent: t('删除对象'), m3: t('清空 + drop class'), pg: 'DROP TABLE（ddl_mode）', mysql: 'DROP TABLE（ddl_mode）', key: 'object_removed' },
  { intent: t('对象重命名'), m3: t('❌ 不支持（换命名空间/删旧建新）'), pg: t('RENAME TO（保留数据）'), mysql: t('RENAME TO（保留数据）'), key: 'object_renamed' },
  { intent: t('新增属性'), m3: 'add column', pg: 'ADD COLUMN', mysql: 'ADD COLUMN', key: 'attribute_added' },
  { intent: t('删除属性'), m3: t('drop column（丢数据）'), pg: 'DROP COLUMN（ddl_mode）', mysql: 'DROP COLUMN（ddl_mode）', key: 'attribute_removed' },
  { intent: t('属性重命名'), m3: t('rename（保留数据）'), pg: t('RENAME COLUMN（保留数据）'), mysql: t('RENAME COLUMN（保留数据）'), key: 'attribute_renamed' },
  { intent: t('属性类型变更'), m3: t('❌ 不支持（换命名空间/删旧建新）'), pg: 'ALTER COLUMN TYPE（ddl_mode）', mysql: 'MODIFY COLUMN（ddl_mode）', key: 'attribute_type_changed' },
  { intent: t('新增关系'), m3: 'create edge type', pg: t('关系表 / FK'), mysql: t('关系表 / FK'), key: 'relationship_added' },
  { intent: t('删除关系'), m3: 'drop edge type', pg: t('DROP FK / 表（ddl_mode）'), mysql: t('DROP FK / 表（ddl_mode）'), key: 'relationship_removed' },
  { intent: t('关系重命名'), m3: t('❌ 不支持（删旧建新）'), pg: t('关系表改名'), mysql: t('关系表改名'), key: 'relationship_renamed' },
]
</script>

<style scoped>
.sync-impact-shell { display: flex; flex-direction: column; gap: 20px; }
.sync-impact-header h2 { margin: 2px 0 4px; font-size: 18px; }
.sync-impact-header p { margin: 0; color: #64748b; font-size: 13px; }
.sync-impact-kicker { font-size: 12px; letter-spacing: 0.04em; color: #2563eb; font-weight: 600; }
.sync-impact-loading { display: flex; align-items: center; gap: 10px; color: #64748b; padding: 32px 0; justify-content: center; }
.sync-impact-empty { color: #94a3b8; }
.sync-impact-intent-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; }
.sync-impact-intent-card { border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px; background: #f8fafc; }
.sync-impact-intent-card header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
.sync-impact-intent-card header span { color: #2563eb; font-weight: 600; }
.sync-impact-intent-card ul { margin: 0; padding-left: 18px; color: #334155; font-size: 13px; }
.sync-impact-intent-none { margin: 0; color: #94a3b8; font-size: 13px; }
.sync-impact-matrix h3, .sync-impact-note h3 { margin: 0 0 4px; font-size: 15px; }
.sync-impact-matrix p, .sync-impact-note p { margin: 0 0 10px; color: #64748b; font-size: 13px; }
.sync-impact-note ul { margin: 0; padding-left: 18px; color: #475569; font-size: 13px; line-height: 1.8; }
.sync-impact-note code { background: #f1f5f9; padding: 1px 5px; border-radius: 4px; font-size: 12px; }
</style>
