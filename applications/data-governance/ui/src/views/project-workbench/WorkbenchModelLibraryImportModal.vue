<template>
  <a-modal
    :open="open"
    :title="$t('导出为本体行业模板')"
    width="720px"
    :mask-closable="false"
    wrap-class-name="workbench-import-library-modal-wrap"
    @cancel="closeModal"
  >
    <a-empty
      v-if="!classes.length"
      :description="$t('当前没有本体对象可发布为行业模板')"
      style="padding: 32px 0"
    />
    <div
      v-else
      class="workbench-import-library-modal"
    >
      <!-- 入口来自画布「导出 → 导出为本体行业模板」：先讲清它会做什么、影响谁，再让用户选行业与范围 -->
      <a-alert
        type="info"
        show-icon
        class="import-library-intro"
        :message="$t('把当前本体导出为行业模板（发布到资产中心 · 模型库）')"
        :description="$t('勾选要沉淀的对象与关系，选择目标行业模型库后发布。发布后：① 新建项目时可选用该行业模板作为本体草稿起点；② 只写模型库，不改动当前项目的本体（当前本体与已发布版本都不受影响）；③ 重复对象会按 class_name 跳过，不会覆盖已有模板对象。')"
      />
      <a-form
        layout="vertical"
        class="import-library-form"
      >
        <a-form-item
          :label="$t('目标行业')"
          required
        >
          <div
            class="import-industry-picker"
            :class="{ selected: hasIndustrySelected }"
          >
            <div class="import-industry-picker-main">
              <div class="import-industry-picker-label"> {{ $t('行业模型库') }} </div>
              <div
                class="import-industry-picker-value"
                :class="{ placeholder: !hasIndustrySelected }"
              >
                {{ hasIndustrySelected ? selectedIndustryLabel : $t('请选择要纳入的行业模型库') }}
              </div>
            </div>
            <a-select
              v-model:value="targetIndustryId"
              :options="industryOptions"
              :loading="industryLoading"
              :filter-option="filterImportIndustryOption"
              :not-found-content="industryNotFoundContent"
              :placeholder="$t('请选择要纳入的行业模型库')"
              option-filter-prop="label"
              show-search
              style="width: 220px"
            />
          </div>
        </a-form-item>
      </a-form>

      <section class="import-library-section compact-tree-section">
        <div class="import-library-section-head compact-tree-head">
          <div>
            <div class="import-library-section-title"> {{ $t('选择域和对象') }} </div>
            <div class="import-library-section-desc"> {{ $t('可按域批量选择，也可以只同步当前确认过的对象；默认收起所有业务域，点域标题展开查看。') }} </div>
          </div>
          <div class="import-tree-head-actions">
            <a-checkbox
              :checked="allObjectsSelected"
              :indeterminate="someObjectsSelected"
              @change="event => toggleSelectAllObjects(event.target.checked)"
            > {{ $t('全选（\u007b0\u007d/\u007b1\u007d 个对象）', [selectedObjectCount, totalObjectCount]) }} </a-checkbox>
            <a-button
              type="link"
              size="small"
              @click="toggleAllDomainsExpand(!allDomainsExpanded)"
            >
              {{ allDomainsExpanded ? $t('收起全部业务域') : $t('展开全部业务域') }}
            </a-button>
          </div>
        </div>
        <div class="import-tree-panel">
          <div class="import-tree-scroll compact">
            <template
              v-for="domain in domains"
              :key="domain.id"
            >
              <div class="import-tree-group">
                <div
                  class="import-tree-domain"
                  @click="toggleDomainExpand(domain.id)"
                >
                  <div class="import-tree-domain-main">
                    <span
                      class="import-expand-icon"
                      :class="{ collapsed: !expandedDomains[domain.id] }"
                    >
                      <svg
                        width="12"
                        height="12"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        stroke-width="2"
                      >
                        <polyline points="6 9 12 15 18 9" />
                      </svg>
                    </span>
                    <span
                      class="import-tree-domain-dot"
                      :style="{ background: domainColor(domain.id) }"
                    />
                    <a-checkbox
                      :checked="selectedDomains.includes(domain.id)"
                      @change="event => onDomainToggle(domain.id, event.target.checked)"
                      @click.stop
                    >
                      <span class="import-domain-name">{{ domain.name }}</span>
                    </a-checkbox>
                    <span class="import-domain-row-fill" />
                    <span class="import-domain-count">
                      {{ $t('\u007b0\u007d 对象', [(domainClassMap.get(domain.id) || []).length]) }} </span>
                  </div>
                </div>

                <div
                  v-show="expandedDomains[domain.id]"
                  class="import-tree-objects compact"
                >
                  <div
                    v-for="cls in (domainClassMap.get(domain.id) || [])"
                    :key="cls.class_name"
                    class="import-tree-object"
                    :class="{ selected: selectedClassSet.has(cls.class_name) }"
                    @click.stop
                  >
                    <span class="import-tree-indent" />
                    <span
                      class="import-tree-dot"
                      :style="{ background: domainColor(domain.id) }"
                    />
                    <a-checkbox
                      :checked="selectedClasses.includes(cls.class_name)"
                      @change="event => onClassToggle(cls.class_name, domain.id, event.target.checked)"
                    >
                      <span class="import-obj-alias">{{ cls.class_alias || cls.name_zh || cls.class_name }}</span>
                      <span class="import-obj-name">{{ cls.class_name }}</span>
                    </a-checkbox>
                  </div>
                </div>
              </div>
            </template>
          </div>
        </div>
      </section>
    </div>

    <template #footer>
      <div class="import-footer">
        <span class="import-footer-count"> {{ $t('已选 \u007b0\u007d 个对象', [selectedObjectCount]) }} </span>
        <div class="import-footer-actions">
          <a-button @click="closeModal"> {{ $t('取消') }} </a-button>
          <a-button
            type="primary"
            :loading="importing"
            :disabled="isSubmitDisabled"
            @click="doImportToLibrary"
          > {{ $t('发布为行业模板') }} </a-button>
        </div>
      </div>
    </template>
  </a-modal>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: Number, default: 0 },
  ontologyId: { type: Number, default: 0 },
  ontologyGraph: { type: Object, default: () => ({}) },
})

const emit = defineEmits(['update:open', 'imported'])

const targetIndustryId = ref(null)
const industryOptions = ref([])
const industryLoading = ref(false)
const selectedDomains = ref([])
const selectedClasses = ref([])
const expandedDomains = ref({})
const importing = ref(false)

const domains = computed(() => {
  const rawDomains = Array.isArray(props.ontologyGraph?.domains) ? props.ontologyGraph.domains : []
  const domainIds = new Set(classes.value.map(item => item.domain).filter(Boolean))
  const normalized = rawDomains.map((domain, index) => ({
    ...domain,
    id: domain.id || domain.domain_id || domain.key || domain.name || `domain-${index}`,
    name: domain.name || domain.domain_name || domain.label || `业务域 ${index + 1}`,
  }))
  const knownIds = new Set(normalized.map(item => item.id))
  for (const domainId of domainIds) {
    if (!knownIds.has(domainId)) normalized.push({ id: domainId, name: String(domainId) })
  }
  if (!normalized.length && classes.value.length) {
    normalized.push({ id: '__default__', name: '未分域对象' })
  }
  return normalized
})

const classes = computed(() => {
  const rawClasses = Array.isArray(props.ontologyGraph?.classes) ? props.ontologyGraph.classes : []
  return rawClasses
    .map((cls, index) => ({
      ...cls,
      class_name: cls.class_name || cls.name || cls.key || `class_${index + 1}`,
      class_alias: cls.class_alias || cls.alias || cls.name_zh || cls.label || '',
      domain: cls.domain || cls.domain_id || cls.domain_name || '__default__',
    }))
    .filter(cls => cls.class_name)
})

const relationships = computed(() => (
  Array.isArray(props.ontologyGraph?.relationships) ? props.ontologyGraph.relationships : []
))

const domainClassMap = computed(() => {
  const map = new Map()
  for (const domain of domains.value) {
    map.set(domain.id, classes.value.filter(cls => cls.domain === domain.id))
  }
  return map
})

const selectedClassSet = computed(() => new Set(selectedClasses.value))
const selectedObjectCount = computed(() => selectedClasses.value.length)
const totalObjectCount = computed(() => classes.value.length)
// 快捷全选：默认所有业务域都收起，用户不必逐个展开就能一次选全（或一次清空）
const allObjectsSelected = computed(() => (
  totalObjectCount.value > 0 && selectedObjectCount.value === totalObjectCount.value
))
const someObjectsSelected = computed(() => (
  selectedObjectCount.value > 0 && !allObjectsSelected.value
))
const allDomainsExpanded = computed(() => (
  domains.value.length > 0 && domains.value.every(domain => expandedDomains.value[domain.id])
))
const selectedIndustryLabel = computed(() => industryOptions.value.find(item => item.value === targetIndustryId.value)?.label || '')
const hasIndustrySelected = computed(() => Boolean(targetIndustryId.value))
const industryNotFoundContent = computed(() => (
  industryLoading.value
    ? t('正在加载行业模型库...')
    : t('没有匹配的行业模型库。空行业也可以直接选择；若列表为空，请先到资产中心维护模型库。')
))
const isSubmitDisabled = computed(() => (
  !targetIndustryId.value || !selectedClasses.value.length || importing.value
))

const relatedRelationships = computed(() => {
  if (!selectedClasses.value.length) return []
  const selected = new Set(selectedClasses.value)
  return relationships.value.filter(relation => (
    selected.has(resolveRelationEndpoint(relation, 'from'))
    && selected.has(resolveRelationEndpoint(relation, 'to'))
  ))
})

watch(() => props.open, (open) => {
  if (!open) return
  resetSelection()
  loadIndustries()
}, { immediate: true })

function resetSelection() {
  targetIndustryId.value = null
  selectedDomains.value = []
  selectedClasses.value = []
  const expanded = {}
  // 默认全部业务域都收起（对象多时一屏铺满反而看不清），要某个域的内容再点开；
  // 想一次选全用上面的「全选」，不必逐个展开。
  for (const domain of domains.value) expanded[domain.id] = false
  expandedDomains.value = expanded
}

/** 快捷全选/全不选：一次覆盖所有业务域下的对象（域收起与否不影响） */
function toggleSelectAllObjects(checked) {
  if (!checked) {
    selectedDomains.value = []
    selectedClasses.value = []
    return
  }
  const allDomainIds = []
  const allClassNames = []
  for (const domain of domains.value) {
    const domainClasses = domainClassMap.value.get(domain.id) || []
    if (!domainClasses.length) continue
    allDomainIds.push(domain.id)
    for (const cls of domainClasses) {
      if (cls.class_name && !allClassNames.includes(cls.class_name)) allClassNames.push(cls.class_name)
    }
  }
  selectedDomains.value = allDomainIds
  selectedClasses.value = allClassNames
}

/** 展开/收起全部业务域（与"全选"解耦：选哪一个、看哪一层各自独立） */
function toggleAllDomainsExpand(expand) {
  const next = {}
  for (const domain of domains.value) next[domain.id] = Boolean(expand)
  expandedDomains.value = next
}

async function loadIndustries() {
  industryLoading.value = true
  try {
    const response = await api.modelLibrary.listIndustries()
    const rows = Array.isArray(response) ? response : []
    industryOptions.value = rows.map(item => ({
      label: item.name,
      value: item.id,
      description: item.description || '',
      searchText: [item.name, item.description, item.id].filter(Boolean).join(' ').toLowerCase(),
    }))
  } catch (error) {
    message.error(error?.message || t('获取模型库行业列表失败'))
  } finally {
    industryLoading.value = false
  }
}

function closeModal() {
  emit('update:open', false)
}

function onDomainToggle(domainId, checked) {
  const domainClasses = domainClassMap.value.get(domainId) || []
  if (checked) {
    if (!selectedDomains.value.includes(domainId)) selectedDomains.value.push(domainId)
    for (const cls of domainClasses) {
      if (!selectedClasses.value.includes(cls.class_name)) selectedClasses.value.push(cls.class_name)
    }
    return
  }
  selectedDomains.value = selectedDomains.value.filter(id => id !== domainId)
  selectedClasses.value = selectedClasses.value.filter(
    className => !domainClasses.some(cls => cls.class_name === className)
  )
}

function onClassToggle(className, domainId, checked) {
  if (checked && !selectedClasses.value.includes(className)) {
    selectedClasses.value.push(className)
  }
  if (!checked) {
    selectedClasses.value = selectedClasses.value.filter(item => item !== className)
  }
  const domainClasses = domainClassMap.value.get(domainId) || []
  const allSelected = domainClasses.length > 0 && domainClasses.every(cls => selectedClasses.value.includes(cls.class_name))
  if (allSelected && !selectedDomains.value.includes(domainId)) {
    selectedDomains.value.push(domainId)
  } else if (!allSelected && selectedDomains.value.includes(domainId)) {
    selectedDomains.value = selectedDomains.value.filter(id => id !== domainId)
  }
}

function toggleDomainExpand(domainId) {
  expandedDomains.value = {
    ...expandedDomains.value,
    [domainId]: !expandedDomains.value[domainId],
  }
}

function domainColor(domainId) {
  const colors = ['#6366f1', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6', '#06b6d4', '#ec4899']
  const index = domains.value.findIndex(domain => domain.id === domainId)
  return colors[Math.max(index, 0) % colors.length] || '#6366f1'
}

function filterImportIndustryOption(input, option) {
  const keyword = String(input || '').trim().toLowerCase()
  if (!keyword) return true
  const searchText = String(option?.searchText || option?.label || option?.value || '').toLowerCase()
  return searchText.includes(keyword)
}

function resolveImportDomainName(cls) {
  const domain = domains.value.find(item => item.id === cls.domain)
  return domain?.name || cls.domain || ''
}

function normalizeImportProperty(property, index) {
  if (!property) return null
  const nullable = property.nullable ?? property.is_nullable
  return {
    name: String(property.name || property.attr_key || property.attribute_name || property.field_name || '').trim(),
    alias: String(property.alias || property.name_zh || property.attribute_alias || property.label || '').trim(),
    type: String(property.type || property.data_type || property.field_type || 'varchar').trim() || 'varchar',
    description: String(property.description || '').trim(),
    primary_key: Boolean(property.primary_key || property.is_primary_key || property.identity_key),
    required: Boolean(property.required) || nullable === false,
    sort_order: Number.isFinite(Number(property.sort_order)) ? Number(property.sort_order) : index,
  }
}

function resolveImportRelationType(relation) {
  const explicitType = String(relation?.relation_type || '').trim()
  if (['has_many', 'has_one', 'belongs_to'].includes(explicitType)) return explicitType
  const cardinality = String(relation?.cardinality || '').trim().toLowerCase()
  if (['1:1', '1-1', 'one_to_one', 'one-to-one'].includes(cardinality)) return 'has_one'
  if (['n:1', 'many_to_one', 'many-to-one'].includes(cardinality)) return 'belongs_to'
  return 'has_many'
}

function resolveRelationEndpoint(relation, direction) {
  const keys = direction === 'from'
    ? ['from_class', 'from_class_name', 'source_class', 'source', 'sourceClass']
    : ['to_class', 'to_class_name', 'target_class', 'target', 'targetClass']
  for (const key of keys) {
    const value = String(relation?.[key] || '').trim()
    if (value) return value
  }
  return ''
}

async function doImportToLibrary() {
  if (!targetIndustryId.value) {
    message.warning(t('请选择目标行业'))
    return
  }
  if (!selectedClasses.value.length) {
    message.warning(t('请至少选择一个对象'))
    return
  }
  importing.value = true
  try {
    const selected = new Set(selectedClasses.value)
    const selectedClassPayload = classes.value
      .filter(cls => selected.has(cls.class_name))
      .map(cls => ({
        class_name: cls.class_name,
        class_alias: cls.class_alias || '',
        domain_name: resolveImportDomainName(cls),
        nickname: cls.nickname || '',
        description: cls.description || '',
        properties: (cls.properties || cls.attributes || [])
          .map((property, index) => normalizeImportProperty(property, index))
          .filter(Boolean),
      }))
    const relationshipPayload = relatedRelationships.value.map(relation => ({
      from_class_name: resolveRelationEndpoint(relation, 'from'),
      to_class_name: resolveRelationEndpoint(relation, 'to'),
      relation_type: resolveImportRelationType(relation),
      description: relation.description || relation.edge_alias || relation.edge_name || '',
    }))
    const response = await api.modelLibrary.importModel({
      industry_id: targetIndustryId.value,
      project_id: Number(props.projectId),
      ontology_id: Number(props.ontologyId),
      classes: selectedClassPayload,
      relationships: relationshipPayload,
    })
    message.success(response?.message || t('已发布为行业模板'))
    closeModal()
    emit('imported', response)
  } catch (error) {
    message.error(error?.message || t('发布为行业模板失败'))
  } finally {
    importing.value = false
  }
}
</script>

<style scoped>
.workbench-import-library-modal {
  display: grid;
  gap: 14px;
}

.import-library-form {
  margin: 0;
}

.import-industry-picker {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
}

.import-industry-picker.selected {
  border-color: #c7d2fe;
  background: #f8faff;
}

.import-industry-picker-label {
  color: #64748b;
  font-size: 11px;
}

.import-industry-picker-value {
  margin-top: 2px;
  color: #1e293b;
  font-size: 13px;
  font-weight: 720;
}

.import-industry-picker-value.placeholder {
  color: #94a3b8;
}

.import-library-section {
  display: grid;
  gap: 10px;
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
}

.import-library-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.import-library-section-title {
  color: #1e293b;
  font-size: 13px;
  font-weight: 760;
}

.import-library-section-desc {
  margin-top: 2px;
  color: #64748b;
  font-size: 12px;
}

/* 快捷全选 + 展开/收起全部：放在选区标题右侧（对象多也不用逐个展开） */
.import-tree-head-actions {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  gap: 8px;
}

.import-tree-head-actions :deep(.ant-checkbox-wrapper) {
  font-size: 12px;
  color: #334155;
  white-space: nowrap;
}

.import-tree-head-actions :deep(.ant-btn-link) {
  padding: 0;
  height: auto;
  font-size: 12px;
}

.import-tree-scroll {
  max-height: 260px;
  overflow: auto;
}

.import-tree-group {
  display: grid;
  gap: 4px;
}

.import-tree-domain,
.import-tree-object {
  min-width: 0;
  border-radius: 8px;
}

.import-tree-domain-main {
  min-height: 34px;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 8px;
  cursor: pointer;
}

.import-expand-icon {
  display: inline-flex;
  color: #64748b;
  transition: transform 0.16s ease;
}

.import-expand-icon.collapsed {
  transform: rotate(-90deg);
}

.import-tree-domain-dot,
.import-tree-dot {
  width: 7px;
  height: 7px;
  flex: 0 0 auto;
  border-radius: 999px;
}

.import-domain-name {
  color: #1e293b;
  font-weight: 700;
}

.import-domain-row-fill {
  flex: 1;
}

.import-domain-count {
  color: #94a3b8;
  font-size: 11px;
}

.import-tree-objects {
  display: grid;
  gap: 3px;
}

.import-tree-object {
  min-height: 30px;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 8px 0 28px;
}

.import-tree-object.selected {
  background: #eef2ff;
}

.import-tree-indent {
  width: 10px;
}

.import-obj-alias {
  color: #1e293b;
  font-size: 12px;
  font-weight: 680;
}

.import-obj-name {
  margin-left: 6px;
  color: #94a3b8;
  font-size: 11px;
}

.import-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.import-footer-count {
  color: #64748b;
  font-size: 12px;
}

.import-footer-actions {
  display: flex;
  gap: 8px;
}
</style>
