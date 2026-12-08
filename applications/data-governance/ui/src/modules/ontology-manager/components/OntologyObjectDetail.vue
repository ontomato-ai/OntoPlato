<script setup>
import { computed, ref, watch } from 'vue'
import {
  ApartmentOutlined,
  EyeOutlined,
  LinkOutlined,
  ReadOutlined,
} from '@ant-design/icons-vue'
import OntologyDataPreview from './OntologyDataPreview.vue'
import OntologyObjectCapabilities from './OntologyObjectCapabilities.vue'
import { createOntologyTablePagination } from '../domain/ontologyManagerUi.js'
import {
  formatAttributeContractSummary,
  hydrateAttributeContractForm,
} from '@/views/project-workbench/attributeContractForm.js'
import { t } from '@/i18n'
import WorkbenchEnumDictionaryView from '@/views/project-workbench/WorkbenchEnumDictionaryView.vue'

const props = defineProps({
  projectId: { type: [Number, String], required: true },
  ontologyId: { type: [Number, String], required: true },
  object: { type: Object, default: null },
  relations: { type: Array, default: () => [] },
  mappings: { type: Array, default: () => [] },
  readOnly: { type: Boolean, default: false },
})

const emit = defineEmits(['select-object', 'capabilities-changed'])
const activeTab = ref('overview')
const detailOpen = ref(false)
const detailKind = ref('')
const detailItem = ref(null)
const attributePagination = createOntologyTablePagination(t('个属性'))
const fieldMappingPagination = createOntologyTablePagination(t('条映射'))
const dataMappingPagination = createOntologyTablePagination(t('个来源视图'))

const attributes = computed(() => Array.isArray(props.object?.attributes) ? props.object.attributes : [])
const objectKey = computed(() => String(props.object?.key || ''))
const objectRelations = computed(() => props.relations.filter(relation => (
  String(relation.sourceObjectKey) === objectKey.value || String(relation.targetObjectKey) === objectKey.value
)))
const fieldMappings = computed(() => props.mappings.filter(mapping => (
  String(mappingObjectKey(mapping)) === objectKey.value
)))
const outgoingRelations = computed(() => objectRelations.value.filter(item => String(item.sourceObjectKey) === objectKey.value))
const incomingRelations = computed(() => objectRelations.value.filter(item => String(item.targetObjectKey) === objectKey.value))
const objectKnowledgeReferences = computed(() => Array.isArray(props.object?.knowledgeReferences) ? props.object.knowledgeReferences : [])
const allKnowledgeReferences = computed(() => {
  const rows = [
    ...objectKnowledgeReferences.value,
    ...attributes.value.flatMap(attribute => attribute.knowledgeReferences || []),
    ...objectRelations.value.flatMap(relation => relation.knowledgeReferences || []),
  ]
  const seen = new Set()
  return rows.filter(reference => {
    const key = reference.id || `${reference.knowledge_type}:${reference.knowledge_id}:${reference.target_type}:${reference.target_key}:${reference.reference_role}`
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
})

const typeLabels = {
  varchar: t('文本'),
  char: t('文本'),
  text: t('文本'),
  string: t('文本'),
  integer: t('整数'),
  int: t('整数'),
  bigint: t('整数'),
  number: t('数值'),
  decimal: t('数值'),
  float: t('数值'),
  double: t('数值'),
  boolean: t('是/否'),
  bool: t('是/否'),
  date: t('日期'),
  datetime: t('日期时间'),
  timestamp: t('日期时间'),
  json: t('结构化内容'),
}
const mappingTypeLabels = {
  direct: t('直接对应'),
  identity: t('身份标识'),
  merge: t('合并字段'),
  concat: t('合并字段'),
  split: t('拆分字段'),
  clean: t('清洗后对应'),
  cleanse: t('清洗后对应'),
  standardize: t('标准化后对应'),
  type_cast: t('类型转换'),
  transform: t('转换后对应'),
  enum_map: t('枚举转换'),
  date_format: t('日期格式转换'),
  null_normalize: t('空值标准化'),
  compute: t('计算生成'),
  expression: '计算生成',
  condition: t('条件规则'),
  reference_enrich: t('关联补全'),
  lookup: t('查表补全'),
  lookup_map: t('查表补全'),
  llm_structuring: t('文本结构化'),
  field_ignore: t('忽略字段'),
  field_delete: t('忽略字段'),
}

function targetPayload(mapping = {}) {
  return mapping.target && typeof mapping.target === 'object' ? mapping.target : mapping
}

function sourcePayload(mapping = {}) {
  return mapping.source && typeof mapping.source === 'object' ? mapping.source : mapping
}

function mappingObjectKey(mapping = {}) {
  const target = targetPayload(mapping)
  return target.entity_key || target.entityKey || target.class_name || mapping.target_class || mapping.target_entity_key || mapping.target_object || mapping.entity_key || ''
}

function mappingAttributeKey(mapping = {}) {
  const target = targetPayload(mapping)
  return target.attribute_name || target.attribute_key || target.attributeName || mapping.target_attribute || mapping.target_property || mapping.attribute_key || ''
}

function mappingObjectName(mapping = {}) {
  const target = targetPayload(mapping)
  return target.class_alias || target.class_name || mappingObjectKey(mapping) || props.object?.name || t('当前对象')
}

function mappingAttributeName(mapping = {}) {
  const target = targetPayload(mapping)
  return target.attribute_alias || target.attribute_name || target.attribute_key || mappingAttributeKey(mapping) || t('对象级映射')
}

function sourceEntries(mapping = {}) {
  const source = sourcePayload(mapping)
  const fields = Array.isArray(mapping.source_fields) ? mapping.source_fields.filter(item => item && typeof item === 'object') : []
  return fields.length ? fields : [source]
}

function sourceEntryLabel(entry = {}, includeField = true) {
  const datasource = entry.datasource_name || entry.datasource || entry.source_name || ''
  const table = entry.table_name || entry.table || entry.source_table || ''
  const field = entry.field_name || entry.field || entry.column_name || entry.column || ''
  return [datasource, table, includeField ? field : ''].filter(Boolean).join(' / ')
}

function mappingSource(mapping = {}) {
  const labels = sourceEntries(mapping).map(entry => sourceEntryLabel(entry)).filter(Boolean)
  return [...new Set(labels)].join('；') || t('未关联来源数据')
}

function mappingSourceTable(mapping = {}) {
  const labels = sourceEntries(mapping).map(entry => sourceEntryLabel(entry, false)).filter(Boolean)
  return [...new Set(labels)].join('；') || t('未关联来源表')
}

function attributeSource(attribute = {}) {
  const refs = Array.isArray(attribute.sourceFieldRefs) ? attribute.sourceFieldRefs : []
  const labels = refs.map(item => sourceEntryLabel(item)).filter(Boolean)
  return [...new Set(labels)].join('；') || t('未绑定来源数据')
}

function typeLabel(value) {
  const raw = String(value || '').trim()
  return typeLabels[raw.toLowerCase()] || raw || t('未定义')
}

function relationLabel(value) {
  const labels = {
    one_to_one: t('一对一'),
    one_to_many: t('一对多'),
    many_to_one: t('多对一'),
    many_to_many: t('多对多'),
  }
  return labels[String(value || '').toLowerCase()] || value || t('未标记')
}

function statusLabel(value) {
  return { draft: t('待完善'), ready: t('已就绪'), active: t('生效'), published: t('已发布'), ignored: t('已忽略'), unresolved: t('待处理') }[String(value || '').toLowerCase()] || value || t('已建立')
}

function mappingStatusLabel(mapping = {}) {
  if (mapping.status) return statusLabel(mapping.status)
  if (mapping.has_executable_rule) return t('规则已就绪')
  return t('待完善规则')
}

function mappingMethodLabel(mapping = {}) {
  const semantic = mapping.semantic_mapping && typeof mapping.semantic_mapping === 'object' ? mapping.semantic_mapping : {}
  const raw = String(mapping.rule_mapping_type || semantic.mapping_type || 'direct').trim().toLowerCase()
  return mappingTypeLabels[raw] || raw || t('直接对应')
}

function knowledgeLabel(reference = {}) {
  return reference.knowledgeLabel || reference.knowledge_label || t('{0} #{1}', [reference.knowledge_type || t('知识资产'), reference.knowledge_id || '-'])
}

function knowledgeRoleLabel(reference = {}) {
  return {
    object_definition: t('对象定义'),
    attribute_semantics: t('属性语义'),
    relationship_evidence: t('关系依据'),
    domain_semantics: t('分域语义'),
    mapping_evidence: t('映射依据'),
  }[reference.reference_role] || t('业务依据')
}

function openDetail(kind, item) {
  detailKind.value = kind
  detailItem.value = item
  detailOpen.value = true
}

function detailTitle() {
  return { attribute: t('属性详情'), relation: t('关系详情'), mapping: t('字段映射详情') }[detailKind.value] || t('详情')
}

function detailRows() {
  const item = detailItem.value || {}
  if (detailKind.value === 'attribute') return [
    [t('属性名称'), item.name || item.alias || item.key],
    [t('数据类型'), typeLabel(item.dataType || item.data_type || item.type)],
    [t('是否主标识'), item.isIdentity ? t('是') : t('否')],
    [t('是否允许为空'), item.nullable === false || item.is_required ? t('否') : t('是')],
    [t('业务说明'), item.description || t('未填写')],
    [t('来源数据'), attributeSource(item)],
  ]
  if (detailKind.value === 'relation') return [
    [t('关系名称'), item.name || t('未命名关系')],
    [t('关联方向'), `${item.sourceObjectName || item.sourceObjectKey || '-'} → ${item.targetObjectName || item.targetObjectKey || '-'}`],
    [t('关联基数'), relationLabel(item.cardinality)],
    [t('业务说明'), item.description || t('未填写')],
    [t('来源数据'), attributeSource(item)],
  ]
  return [
    [t('目标对象'), mappingObjectName(item)],
    [t('目标属性'), mappingAttributeName(item)],
    [t('来源数据'), mappingSource(item)],
    [t('映射方式'), mappingMethodLabel(item)],
    [t('当前状态'), mappingStatusLabel(item)],
    [t('规则说明'), item.rule_summary || item.semantic_mapping?.transform_description || t('按当前映射定义处理')],
  ]
}

function attributeContractSummary() {
  const item = detailItem.value || {}
  if (detailKind.value !== 'attribute') return ''
  const form = hydrateAttributeContractForm(item)
  return formatAttributeContractSummary(form, item.dataType || item.data_type || item.type)
}

function generationSummary() {
  const item = detailItem.value || {}
  if (detailKind.value !== 'attribute') return ''
  const generation = item.generation_spec || {}
  if (!Object.keys(generation).length) return t('未设置样例生成方式，将按属性类型默认生成。')
  const strategyLabels = {
    enum_choice: t('从允许值中选择'),
    template_sequence: t('按序号生成'),
    uniform: t('在范围内随机生成'),
    boolean_weighted: t('按比例生成真假值'),
  }
  const strategy = strategyLabels[generation.strategy] || t('按属性类型生成')
  const nullRate = Number(generation.null_rate)
  return Number.isFinite(nullRate) && nullRate > 0
    ? t('{0}；约 {1}% 为空', [strategy, Math.round(nullRate * 100)])
    : strategy
}

function detailJson() {
  return JSON.stringify(detailItem.value || {}, null, 2)
}

const dataMappingRows = computed(() => {
  const groups = new Map()
  for (const mapping of fieldMappings.value) {
    const source = mappingSourceTable(mapping)
    const key = `${source}::${mappingObjectKey(mapping) || objectKey.value}`
    if (!groups.has(key)) groups.set(key, {
      key,
      source,
      target: mappingObjectName(mapping),
      attributes: [],
      methods: [],
      readyCount: 0,
      total: 0,
    })
    const row = groups.get(key)
    row.total += 1
    row.attributes.push(mappingAttributeName(mapping))
    row.methods.push(mappingMethodLabel(mapping))
    if (mapping.has_executable_rule) row.readyCount += 1
  }
  return Array.from(groups.values()).map(row => ({
    ...row,
    attributes: [...new Set(row.attributes)].join('、') || t('对象级映射'),
    methods: [...new Set(row.methods)].join('、') || t('直接对应'),
    status: row.readyCount === row.total ? t('规则已就绪') : t('{0}/{1} 条规则已就绪', [row.readyCount, row.total]),
  }))
})

watch(objectKey, () => {
  activeTab.value = 'overview'
  detailOpen.value = false
})
</script>

<template>
  <section v-if="object" class="object-detail">
    <header class="object-header">
      <div class="object-header__identity">
        <span class="object-header__icon"><ApartmentOutlined /></span>
        <div>
          <span class="object-header__eyebrow">{{ $t('本体对象') }}</span>
          <div class="object-header__title-line">
            <h2>{{ object.name }}</h2>
            <code>{{ object.key }}</code>
          </div>
          <span class="object-header__path">{{ object.domainHierarchyPath || object.domainName }} / {{ object.name }}</span>
        </div>
      </div>
      <p v-if="object.description" class="object-header__description">{{ object.description }}</p>
      <div class="object-header__meta">
        <a-tag>{{ object.domainHierarchyPath || object.domainName }}</a-tag>
        <a-tag v-if="allKnowledgeReferences.length" color="blue"><ReadOutlined /> {{ $t('\u007b0\u007d 条知识依据', [allKnowledgeReferences.length]) }}</a-tag>
        <span v-if="readOnly">{{ $t('历史快照只读') }}</span>
      </div>
    </header>

    <section class="object-governance-status">
      <div class="object-governance-status__heading">
        <h3>{{ $t('治理摘要') }}</h3>
        <span>{{ $t('项目主本体工作副本') }}</span>
      </div>
      <div class="object-governance-status__grid">
        <div><strong>{{ $t('结构') }}</strong><span>{{ $t('\u007b0\u007d 个属性 · \u007b1\u007d 条关系', [attributes.length, objectRelations.length]) }}</span></div>
        <div><strong>{{ $t('字段映射') }}</strong><span>{{ $t('\u007b0\u007d 条属性映射', [fieldMappings.length]) }}</span></div>
        <div><strong>{{ $t('数据映射') }}</strong><span>{{ $t('\u007b0\u007d 个来源视图', [dataMappingRows.length]) }}</span></div>
      </div>
    </section>

    <a-tabs v-model:active-key="activeTab" class="object-tabs">
      <a-tab-pane key="overview" :tab="$t('总览')">
        <div class="overview-grid">
          <section class="detail-card">
            <h3>{{ $t('对象定义') }}</h3>
            <dl class="definition-list">
              <div><dt>{{ $t('业务域') }}</dt><dd>{{ object.domainHierarchyPath || object.domainName }}</dd></div>
              <div><dt>{{ $t('主标识属性') }}</dt><dd>{{ object.identityAttributeKeys?.join('、') || $t('未设置') }}</dd></div>
              <div><dt>{{ $t('属性数量') }}</dt><dd>{{ attributes.length }}</dd></div>
              <div><dt>{{ $t('来源视图') }}</dt><dd>{{ dataMappingRows.length || $t('未建立') }}</dd></div>
            </dl>
          </section>
          <section class="detail-card">
            <div class="detail-card__title"><h3>{{ $t('关联对象') }}</h3><span>{{ $t('\u007b0\u007d 条', [objectRelations.length]) }}</span></div>
            <div v-if="objectRelations.length" class="relation-summary">
              <button v-for="relation in objectRelations.slice(0, 5)" :key="relation.key" type="button" @click="openDetail('relation', relation)">
                <LinkOutlined /><span>{{ relation.name }}</span><small>{{ relation.sourceObjectName }} - {{ relation.targetObjectName }}</small>
              </button>
            </div>
            <a-empty v-else :image="false" :description="$t('尚未定义关系')" />
          </section>
        </div>
      </a-tab-pane>

      <a-tab-pane key="attributes" :tab="$t('属性')">
        <section class="tab-card">
          <div class="tab-card__header"><div><h3>{{ $t('属性列表') }}</h3><span>{{ $t('\u007b0\u007d 个属性', [attributes.length]) }}</span></div><span>{{ $t('以业务名称和治理状态为主') }}</span></div>
          <a-table :data-source="attributes" :pagination="attributePagination" size="small" row-key="key" :scroll="{ x: 760 }">
            <a-table-column :title="$t('属性')" key="name" :width="230"><template #default="{ record }"><strong>{{ record.name }}</strong><small v-if="record.description">{{ record.description }}</small><a-tag v-if="record.knowledgeReferences?.length" color="blue" class="knowledge-mini-tag"><ReadOutlined />{{ $t('依据') }}</a-tag></template></a-table-column>
            <a-table-column :title="$t('数据类型')" key="dataType" :width="130"><template #default="{ record }">{{ typeLabel(record.dataType) }}</template></a-table-column>
            <a-table-column :title="$t('身份属性')" key="identity" :width="110"><template #default="{ record }"><a-tag v-if="record.isIdentity" color="blue">{{ $t('主标识') }}</a-tag><span v-else>{{ $t('普通属性') }}</span></template></a-table-column>
            <a-table-column :title="$t('来源数据')" key="source"><template #default="{ record }"><span class="muted-cell">{{ attributeSource(record) }}</span></template></a-table-column>
            <a-table-column title="" key="actions" :width="56" fixed="right"><template #default="{ record }"><a-tooltip :title="$t('查看属性详情')"><a-button size="small" shape="circle" :aria-label="$t('查看属性详情')" @click="openDetail('attribute', record)"><EyeOutlined /></a-button></a-tooltip></template></a-table-column>
          </a-table>
        </section>
      </a-tab-pane>

      <a-tab-pane key="knowledge" :tab="$t('知识依据')">
        <section class="tab-card knowledge-reference-card">
          <div class="tab-card__header"><div><h3>{{ $t('知识依据') }}</h3><span>{{ $t('\u007b0\u007d 条正式关联', [allKnowledgeReferences.length]) }}</span></div><span>{{ $t('对象、属性与关系共用同一份关联事实') }}</span></div>
          <div v-if="allKnowledgeReferences.length" class="knowledge-reference-list">
            <article v-for="reference in allKnowledgeReferences" :key="reference.id || `${reference.knowledge_type}:${reference.knowledge_id}:${reference.target_key}`">
              <div><strong>{{ knowledgeLabel(reference) }}</strong><span>{{ knowledgeRoleLabel(reference) }} · {{ reference.target_key }}</span></div>
              <p>{{ reference.reason || $t('未记录说明') }}</p>
              <small v-if="reference.evidence_refs?.length">{{ $t('已定位 \u007b0\u007d 处原始资料', [reference.evidence_refs.length]) }}</small>
            </article>
          </div>
          <a-empty v-else :image="false" :description="$t('当前对象尚未关联知识依据')" />
        </section>
      </a-tab-pane>

      <a-tab-pane key="relations" :tab="$t('关系')">
        <section class="tab-card">
          <div class="tab-card__header"><div><h3>{{ $t('关系网络') }}</h3><span>{{ $t('\u007b0\u007d 条出向，\u007b1\u007d 条入向', [outgoingRelations.length, incomingRelations.length]) }}</span></div><span>{{ $t('以关联对象和业务含义为主') }}</span></div>
          <div v-if="objectRelations.length" class="relation-list relation-list--bounded">
            <article v-for="relation in objectRelations" :key="relation.key" class="relation-row">
              <button type="button" class="relation-node" @click="emit('select-object', relation.sourceObjectKey)">{{ relation.sourceObjectName }}</button>
              <LinkOutlined />
              <button type="button" class="relation-node" @click="emit('select-object', relation.targetObjectKey)">{{ relation.targetObjectName }}</button>
              <div><strong>{{ relation.name }}</strong><span>{{ relationLabel(relation.cardinality) }}</span></div>
              <a-tooltip :title="$t('查看关系详情')"><a-button size="small" shape="circle" :aria-label="$t('查看关系详情')" @click="openDetail('relation', relation)"><EyeOutlined /></a-button></a-tooltip>
            </article>
          </div>
          <a-empty v-else :description="$t('当前对象没有关联关系')" />
        </section>
      </a-tab-pane>

      <a-tab-pane key="actions" tab="Action">
        <section class="tab-card capability-tab-card">
          <div class="tab-card__header"><div><h3>Action</h3><span>{{ $t('会改变业务状态的操作') }}</span></div></div>
          <OntologyObjectCapabilities
            v-if="activeTab === 'actions'"
            :project-id="projectId"
            :ontology-id="ontologyId"
            :object-key="object.key"
            :rows="object"
            :read-only="readOnly"
            navigation-mode="external"
            active-kind="action"
            @changed="emit('capabilities-changed')"
          />
        </section>
      </a-tab-pane>

      <a-tab-pane key="functions" tab="Function">
        <section class="tab-card capability-tab-card">
          <div class="tab-card__header"><div><h3>Function</h3><span>{{ $t('查询、计算或派生业务结果') }}</span></div></div>
          <OntologyObjectCapabilities
            v-if="activeTab === 'functions'"
            :project-id="projectId"
            :ontology-id="ontologyId"
            :object-key="object.key"
            :rows="object"
            :read-only="readOnly"
            navigation-mode="external"
            active-kind="function"
            @changed="emit('capabilities-changed')"
          />
        </section>
      </a-tab-pane>

      <a-tab-pane key="field-mappings" :tab="$t('字段映射')">
        <section class="tab-card">
          <div class="tab-card__header"><div><h3>{{ $t('字段映射') }}</h3><span>{{ $t('\u007b0\u007d 条属性映射', [fieldMappings.length]) }}</span></div><span>{{ $t('源字段 → 对象属性') }}</span></div>
          <a-table v-if="fieldMappings.length" :data-source="fieldMappings" :pagination="fieldMappingPagination" size="small" row-key="id" :scroll="{ x: 760 }">
            <a-table-column :title="$t('目标属性')" key="target" :width="220"><template #default="{ record }"><strong>{{ mappingAttributeName(record) }}</strong><small>{{ mappingObjectName(record) }}</small></template></a-table-column>
            <a-table-column :title="$t('来源数据')" key="source"><template #default="{ record }"><span class="muted-cell">{{ mappingSource(record) }}</span></template></a-table-column>
            <a-table-column :title="$t('映射方式')" key="method" :width="140"><template #default="{ record }">{{ mappingMethodLabel(record) }}</template></a-table-column>
            <a-table-column :title="$t('状态')" key="status" :width="130"><template #default="{ record }"><a-tag>{{ mappingStatusLabel(record) }}</a-tag></template></a-table-column>
            <a-table-column title="" key="actions" :width="56" fixed="right"><template #default="{ record }"><a-tooltip :title="$t('查看字段映射详情')"><a-button size="small" shape="circle" :aria-label="$t('查看字段映射详情')" @click="openDetail('mapping', record)"><EyeOutlined /></a-button></a-tooltip></template></a-table-column>
          </a-table>
          <a-empty v-else :description="$t('当前对象尚未建立字段映射')" />
        </section>
      </a-tab-pane>

      <a-tab-pane key="data-mappings" :tab="$t('数据映射')">
        <section class="tab-card">
          <div class="tab-card__header"><div><h3>{{ $t('数据映射') }}</h3><span>{{ $t('\u007b0\u007d 个来源视图', [dataMappingRows.length]) }}</span></div><span>{{ $t('按源表查看记录如何进入对象') }}</span></div>
          <a-table v-if="dataMappingRows.length" class="data-mapping-table" :data-source="dataMappingRows" :pagination="dataMappingPagination" size="small" row-key="key" :scroll="{ x: 760, y: 360 }">
            <a-table-column :title="$t('来源数据')" key="source" :width="240"><template #default="{ record }"><strong>{{ record.source }}</strong><small>{{ $t('\u007b0\u007d 条字段映射', [record.total]) }}</small></template></a-table-column>
            <a-table-column :title="$t('目标对象')" key="target" :width="180"><template #default="{ record }">{{ record.target }}</template></a-table-column>
            <a-table-column :title="$t('写入属性')" key="attributes"><template #default="{ record }"><span class="muted-cell">{{ record.attributes }}</span></template></a-table-column>
            <a-table-column :title="$t('处理方式')" key="methods" :width="180"><template #default="{ record }"><span class="muted-cell">{{ record.methods }}</span></template></a-table-column>
            <a-table-column :title="$t('状态')" key="status" :width="150"><template #default="{ record }"><a-tag>{{ record.status }}</a-tag></template></a-table-column>
          </a-table>
          <a-empty v-else :description="$t('当前对象尚未形成数据映射')" />
        </section>
      </a-tab-pane>

      <a-tab-pane v-if="!readOnly" key="data" :tab="$t('数据')">
        <section class="tab-card data-preview-card">
          <OntologyDataPreview
            v-if="activeTab === 'data'"
            :project-id="projectId"
            :ontology-id="ontologyId"
            :object-key="object.key"
          />
        </section>
      </a-tab-pane>
    </a-tabs>

    <a-drawer v-model:open="detailOpen" :title="detailTitle()" width="min(620px, 90vw)">
      <div v-if="detailItem" class="asset-detail">
        <dl>
          <div v-for="[label, value] in detailRows()" :key="label"><dt>{{ label }}</dt><dd>{{ value }}</dd></div>
        </dl>
        <section v-if="detailKind === 'attribute'" class="attribute-contract-summary">
          <h4>{{ $t('取值约束') }}</h4>
          <p>{{ attributeContractSummary() }}</p>
          <WorkbenchEnumDictionaryView :dictionary="detailItem.constraint_spec?.enum_dictionary" />
          <h4>{{ $t('样例生成') }}</h4>
          <p>{{ generationSummary() }}</p>
        </section>
        <a-collapse class="technical-details" ghost>
          <a-collapse-panel key="technical" :header="$t('查看技术详情')">
            <pre>{{ detailJson() }}</pre>
          </a-collapse-panel>
        </a-collapse>
      </div>
    </a-drawer>
  </section>
  <a-empty v-else :description="$t('请选择一个本体对象')" />
</template>

<style scoped>
.object-detail { min-width: 0; font-size: 14px; }
.object-header { display: grid; grid-template-columns: minmax(260px, auto) minmax(0, 1fr) auto; align-items: center; gap: 16px; padding: 0 0 11px; border-bottom: 1px solid #e7ebf1; }
.object-header__identity { display: flex; min-width: 0; align-items: center; gap: 10px; }
.object-header__icon { display: grid; width: 32px; height: 32px; place-items: center; border-radius: 5px; background: #edf3ff; color: #315fc6; }
.object-header__identity > div { min-width: 0; display: grid; gap: 1px; }
.object-header__eyebrow { color: #738096; font-size: 10px; }
.object-header__title-line { display: flex; min-width: 0; align-items: baseline; gap: 8px; }
.object-header h2 { margin: 0; overflow: hidden; color: #1f2937; font-size: 17px; line-height: 1.35; text-overflow: ellipsis; white-space: nowrap; }
.object-header code { color: #8a95a6; font-size: 10px; }
.object-header__path { overflow: hidden; color: #8a95a6; font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.object-header__description { min-width: 0; max-width: 620px; margin: 0; overflow: hidden; color: #667085; font-size: 11px; line-height: 1.5; text-overflow: ellipsis; white-space: nowrap; }
.object-header__meta { display: inline-flex; flex: 0 0 auto; align-items: center; gap: 8px; color: #9b6010; font-size: 10px; }
.object-governance-status { margin: 12px 0 12px; }
.object-governance-status__heading { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; padding-bottom: 6px; border-bottom: 1px solid #e7ebf1; }
.object-governance-status__heading h3 { margin: 0; color: #344054; font-size: 13px; }
.object-governance-status__heading span { color: #8a95a6; font-size: 10px; }
.object-governance-status__grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; margin-top: 7px; }
.object-governance-status__grid > div { min-height: 44px; display: flex; align-items: baseline; gap: 8px; padding: 9px 11px; border: 1px solid #e3e8f0; border-radius: 5px; background: #fafbfd; }
.object-governance-status__grid strong { color: #344054; font-size: 11px; white-space: nowrap; }
.object-governance-status__grid span { overflow: hidden; color: #667085; font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.object-tabs { margin-top: 0; }
.overview-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.detail-card, .tab-card { padding: 15px; border: 1px solid #e7ebf1; border-radius: 8px; background: #fff; }
.detail-card h3, .tab-card h3 { margin: 0; color: #344054; font-size: 14px; }
.detail-card__title, .tab-card__header { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; margin-bottom: 13px; }
.detail-card__title > span, .tab-card__header > span, .tab-card__header div > span { color: #7a8495; font-size: 10px; }
.tab-card__header > div { display: grid; gap: 3px; }
.definition-list { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 13px 18px; margin: 0; }
.definition-list div { min-width: 0; }
.definition-list dt { color: #7a8495; font-size: 10px; }
.definition-list dd { margin: 4px 0 0; overflow: hidden; color: #344054; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.relation-summary { display: grid; }
.relation-summary button { display: grid; grid-template-columns: 18px minmax(0, 1fr); align-items: center; gap: 7px; padding: 8px 0; border: 0; border-bottom: 1px solid #edf0f4; background: transparent; color: #4c72c3; cursor: pointer; text-align: left; }
.relation-summary button:last-child { border-bottom: 0; }
.relation-summary span { overflow: hidden; color: #344054; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.relation-summary small { grid-column: 2; overflow: hidden; color: #7a8495; font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.tab-card { min-height: 230px; }
.tab-card strong { display: block; color: #344054; font-size: 12px; }
.tab-card small { display: block; margin-top: 2px; color: #8a95a6; font-size: 10px; line-height: 1.45; }
.knowledge-mini-tag { margin: 5px 0 0; font-size: 11px; }
.knowledge-reference-list { display: grid; gap: 0; }
.knowledge-reference-list article { display: grid; gap: 4px; padding: 11px 0; border-bottom: 1px solid #edf0f4; }
.knowledge-reference-list article:last-child { border-bottom: 0; }
.knowledge-reference-list article > div { display: flex; min-width: 0; align-items: baseline; justify-content: space-between; gap: 12px; }
.knowledge-reference-list article strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.knowledge-reference-list article span, .knowledge-reference-list article small { color: #7a8495; font-size: 12px; }
.knowledge-reference-list article p { margin: 0; color: #667085; font-size: 13px; line-height: 1.55; }
.muted-cell { display: block; max-width: 420px; overflow: hidden; color: #667085; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.relation-list { display: grid; gap: 8px; }
.relation-list--bounded { max-height: min(420px, calc(100vh - 360px)); overflow: auto; padding-right: 4px; scrollbar-gutter: stable; }
.relation-row { display: grid; grid-template-columns: minmax(110px, 1fr) 18px minmax(110px, 1fr) minmax(120px, .8fr) 32px; align-items: center; gap: 9px; padding: 10px; border: 1px solid #edf0f4; border-radius: 5px; }
.relation-row > .anticon { color: #5476bb; }
.relation-node { min-width: 0; overflow: hidden; padding: 0; border: 0; background: transparent; color: #344054; cursor: pointer; font-size: 12px; text-align: left; text-overflow: ellipsis; white-space: nowrap; }
.relation-node:hover { color: #245dc7; }
.relation-row div { display: grid; min-width: 0; gap: 2px; padding-left: 8px; border-left: 1px solid #edf0f4; }
.relation-row div strong, .relation-row div span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.relation-row div strong { color: #344054; font-size: 12px; }
.relation-row div span { color: #7a8495; font-size: 10px; }
.capability-tab-card { min-height: 360px; }
.data-preview-card { min-height: 520px; padding: 14px; }
.asset-detail { display: grid; gap: 18px; }
.asset-detail dl { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 13px 18px; margin: 0; }
.asset-detail dl div { min-width: 0; }
.asset-detail dt { color: #7a8495; font-size: 11px; }
.asset-detail dd { margin: 4px 0 0; overflow: hidden; color: #344054; font-size: 12px; line-height: 1.45; text-overflow: ellipsis; white-space: nowrap; }
.attribute-contract-summary { padding: 12px; border: 1px solid #e3e8f0; border-radius: 6px; background: #fafbfd; }
.attribute-contract-summary h4 { margin: 0 0 5px; color: #475467; font-size: 12px; }
.attribute-contract-summary h4:not(:first-child) { margin-top: 12px; }
.attribute-contract-summary p { margin: 0; color: #475467; font-size: 12px; line-height: 1.65; }
.technical-details { border-top: 1px solid #edf0f4; }
.technical-details pre { max-height: 320px; margin: 0; overflow: auto; padding: 10px; border-radius: 4px; background: #f7f8fa; color: #344054; font-size: 11px; line-height: 1.5; }
.object-detail .object-header__eyebrow,
.object-detail .object-header code,
.object-detail .object-header__path,
.object-detail .object-header__meta,
.object-detail .object-governance-status__heading span,
.object-detail .object-governance-status__grid span,
.object-detail .detail-card__title > span,
.object-detail .tab-card__header > span,
.object-detail .tab-card__header div > span,
.object-detail .definition-list dt,
.object-detail .relation-summary small,
.object-detail .tab-card small { font-size: 12px; }
.object-detail .object-header h2 { font-size: 18px; }
.object-detail .object-governance-status__heading h3,
.object-detail .detail-card h3,
.object-detail .tab-card h3,
.object-detail .tab-card strong,
.object-detail .relation-summary span,
.object-detail .relation-row div strong,
.object-detail .relation-node { font-size: 14px; }
.object-detail .object-governance-status__grid strong,
.object-detail .relation-row div span { font-size: 13px; }
.object-detail .muted-cell,
.object-detail .definition-list dd,
.object-detail .asset-detail dd { font-size: 13px; }
@media (max-width: 1000px) { .object-header { grid-template-columns: minmax(220px, auto) minmax(0, 1fr); }.object-header__meta { grid-column: 2; justify-content: flex-end; }.object-header__description { grid-column: 1 / -1; grid-row: 2; }.overview-grid { grid-template-columns: 1fr; } }
@media (max-width: 800px) { .object-governance-status__grid { grid-template-columns: 1fr; }.relation-row { grid-template-columns: minmax(100px, 1fr) 18px minmax(100px, 1fr) 32px; }.relation-row div { grid-column: 1 / -1; padding-top: 7px; padding-left: 0; border-top: 1px solid #edf0f4; border-left: 0; }.asset-detail dl, .definition-list { grid-template-columns: 1fr; }.object-header { grid-template-columns: 1fr; }.object-header__meta, .object-header__description { grid-column: auto; justify-content: flex-start; } }
</style>
