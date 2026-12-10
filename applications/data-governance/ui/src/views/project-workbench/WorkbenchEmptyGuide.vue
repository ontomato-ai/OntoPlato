<template>
  <section
    class="workbench-empty-guide"
    :data-onboarding="`empty-guide-${view}`"
    :data-ai-guide="`empty-guide-${view}`"
    :aria-label="guideAriaLabel"
  >
    <!-- 数据源模块且一条数据源都没有（用户 2026-09-25）：不再"左树 + 右画布"两栏，
         直接整幅展示平台接入能力，每张卡点一下就发起对应动作（最省事的引导）。 -->
    <div
      v-if="showCapabilityGrid"
      class="empty-guide-body empty-guide-body--capability"
    >
      <h3>{{ currentGuide.title }}</h3>
      <p>{{ currentGuide.description }}</p>
      <div class="empty-capability-grid">
        <button
          v-for="card in capabilityCards"
          :key="card.key"
          class="empty-capability-card"
          type="button"
          :aria-label="card.ariaLabel"
          @click="handlePrimaryAction(card.action)"
        >
          <component :is="card.icon" class="empty-capability-icon" />
          <span class="empty-capability-label">{{ card.label }}</span>
          <span class="empty-capability-desc">{{ card.description }}</span>
        </button>
      </div>
      <p class="empty-capability-footnote">
        {{ capabilityFootnote }}
      </p>
    </div>
    <div
      v-else
      class="empty-guide-body"
    >
      <h3>{{ currentGuide.title }}</h3>
      <p>{{ currentGuide.description }}</p>
      <WorkbenchEmptyActions
        :actions="currentGuide.actions"
        @action="handlePrimaryAction"
      />
    </div>
  </section>
</template>

<script setup>
import { computed } from 'vue'
import { ApartmentOutlined, DatabaseOutlined, PlusOutlined, ThunderboltOutlined, UploadOutlined } from '@ant-design/icons-vue'
import WorkbenchEmptyActions from './components/WorkbenchEmptyActions.vue'
import {
  CREATE_DATASOURCE_ACTION,
  getWorkbenchPrimaryActions,
  resolveWorkbenchActionTabForGraphView,
} from './workbenchConfig'
import { t } from '@/i18n'
import { useDataAccessStore } from '@/stores/data-access.js'

/**
 * 画布空状态（极简版，用户 2026-09-25）：
 * 只给「一句现状 + 一句下一步 + 必要入口」，不放卡片、徽标、步骤条等装饰性内容。
 * 文案必须对应系统里真实存在的动作（如数据源行上的「识别结构」），不要写"正在等待…"这类
 * 系统并不存在的中间态。
 */
const props = defineProps({
  view: { type: String, default: 'source' },
  hasDatasource: { type: Boolean, default: false },
  hasKnowledge: { type: Boolean, default: false },
  hasOntologyModel: { type: Boolean, default: false },
  sourceTableCount: { type: Number, default: 0 },
  datasourceCount: { type: Number, default: 0 },
  knowledgeCount: { type: Number, default: 0 },
  objectCount: { type: Number, default: 0 },
  relationCount: { type: Number, default: 0 },
})

const emit = defineEmits([
  'upload-file',
  'create-datasource',
  'upload-knowledge-document',
  'start-ai-modeling',
  'switch-view',
  'primary-action',
])

function primaryActionsForView(view = props.view) {
  return getWorkbenchPrimaryActions(resolveWorkbenchActionTabForGraphView(view))
}

const guides = computed(() => ({
  source: {
    title: props.hasDatasource ? t('还没有源结构') : t('还没有数据源'),
    description: props.hasDatasource
      ? t('在左侧数据源上执行「识别结构」后，这里会显示表和字段。')
      : t('上传文件或连接数据库后，这里会显示源表和字段。'),
    // 空状态只保留「上传文件 / 新增数据源」两条入口，「变更策略」属于接入后的进阶配置。
    actions: [
      ...primaryActionsForView('source').filter(a => a.key !== 'configure-project-change-policy'),
      CREATE_DATASOURCE_ACTION,
    ],
  },
  relation: {
    title: t('还没有本体模型'),
    description: t('完成建模后，对象和关系会在这里成图。'),
    actions: primaryActionsForView('relation'),
  },
  knowledge: {
    title: t('还没有知识资产'),
    description: t('上传文档、从数据源提取，或让 AI 访谈梳理——沉淀下来就是可复用的业务事实。'),
    actions: [
      {
        key: 'upload-knowledge-document',
        label: t('上传文档提取知识'),
        ariaLabel: t('上传文档提取知识'),
        iconKey: 'upload',
        eventName: 'knowledge-action',
        eventValue: 'upload-document',
      },
      {
        key: 'create-knowledge-extraction',
        label: t('从数据源提取知识'),
        ariaLabel: t('从数据源提取知识'),
        iconKey: 'plus',
        eventName: 'knowledge-action',
        eventValue: 'create-extraction',
      },
      {
        key: 'start-knowledge-interview',
        label: t('AI 访谈梳理'),
        ariaLabel: t('以访谈方式梳理业务需求'),
        iconKey: 'thunderbolt',
        eventName: 'knowledge-action',
        eventValue: 'start-interview',
      },
    ],
  },
  'analytics-semantics': {
    title: t('还没有问数语义'),
    description: t('问数语义是「业务怎么问」与「数据怎么算」之间的翻译层：术语、指标口径与查询规则都在这里。'),
    actions: [
      {
        key: 'extract-analytics-semantics',
        label: t('AI 抽取语义'),
        ariaLabel: t('AI 抽取问数语义'),
        iconKey: 'thunderbolt',
        eventName: 'analytics-semantic-action',
        eventValue: 'extract',
      },
      {
        key: 'create-analytics-semantic',
        label: t('手动新增语义'),
        ariaLabel: t('手动新增问数语义'),
        iconKey: 'plus',
        eventName: 'analytics-semantic-action',
        eventValue: 'create',
      },
    ],
  },
}))

const currentGuide = computed(() => guides.value[props.view] || guides.value.source)
const guideAriaLabel = computed(() => t('工作台空状态：{0}', [currentGuide.value.title]))

/** 数据源 / 知识资产 / 本体模型 / 问数语义 空时，走"能力卡 + 快捷添加"布局（不用两栏空态）。 */
const showCapabilityGrid = computed(() => (
  (props.view === 'source' && !props.hasDatasource)
  || (props.view === 'knowledge' && !props.hasKnowledge)
  || (props.view === 'relation' && !props.hasOntologyModel)
  || props.view === 'analytics-semantics'
))

/** 能力卡的展示信息：只写真实存在的动作，以及它到底能做什么。 */
const ontologyCapabilityMeta = {
  // 用户 2026-09-30：本体空态只保留两种入口 ——「AI 建模」+「手动建模」。
  // 「一键建模」这个概念已过时（就是 AI 建模），文案改掉；「识别本体」整个入口不再需要，卡片删除。
  // key / eventValue 保持 'ai-build-ontology' 不变，动作链路不动。
  'ai-build-ontology': {
    label: t('AI 建模'),
    description: t('让 AI 依据数据源、知识与业务问题生成或更新本体模型（对象、属性、关系、业务域）'),
    icon: ThunderboltOutlined,
  },
  'manual-modeling': {
    label: t('手动建模'),
    // 2026-10-13：手动建模的主入口就是**画布**（工作台已收窄成「按数据源铺本体 / 批量字段映射」两条专用入口）
    description: t('在画布上手动拖拽建对象、属性与关系（零 AI），适合结构已经很清楚的情况'),
    icon: ApartmentOutlined,
  },
}

/** 问数语义能力卡的展示信息。 */
const analyticsCapabilityMeta = {
  'extract-analytics-semantics': {
    label: t('AI 抽取语义'),
    description: t('从数据源表、字段与已有知识里抽取术语、指标口径与查询规则'),
    icon: ThunderboltOutlined,
  },
  'create-analytics-semantic': {
    label: t('手动新增语义'),
    description: t('自己补一条术语 / 指标 / 规则，适合口径已经明确的情况'),
    icon: PlusOutlined,
  },
}

const knowledgeCapabilityMeta = {
  'upload-knowledge-document': {
    label: t('上传文档提取知识'),
    description: t('支持 Word / PDF / Excel / 文本，解析后自动抽取对象、关系与业务规则'),
    icon: UploadOutlined,
  },
  'create-knowledge-extraction': {
    label: t('从数据源提取知识'),
    description: t('基于已接入的数据源表与字段，抽取业务对象、术语和口径'),
    icon: DatabaseOutlined,
  },
  'start-knowledge-interview': {
    label: t('AI 访谈梳理'),
    description: t('逐题问答把业务背景、流程与规则聊清楚，边聊边沉淀为知识资产'),
    icon: ThunderboltOutlined,
  },
}

/** 本体建模的真实动作（eventName/eventValue 与 workbench-primary-action 契约一致）。 */
const ontologyCapabilityActions = [
  { key: 'ai-build-ontology', label: t('AI 建模'), ariaLabel: t('AI 建模'), eventName: 'tree-action', eventValue: 'ai-build-ontology' },
  { key: 'manual-modeling', label: t('手动建模'), ariaLabel: t('手动建模'), eventName: 'tree-action', eventValue: 'manual-modeling' },
]

const capabilityCards = computed(() => {
  if (props.view === 'knowledge') {
    return currentGuide.value.actions.map(action => ({
      key: action.key,
      label: knowledgeCapabilityMeta[action.key]?.label || action.label,
      description: knowledgeCapabilityMeta[action.key]?.description || '',
      ariaLabel: action.ariaLabel || action.label,
      icon: knowledgeCapabilityMeta[action.key]?.icon || UploadOutlined,
      action,
    }))
  }
  if (props.view === 'analytics-semantics') {
    return currentGuide.value.actions.map(action => ({
      key: action.key,
      label: analyticsCapabilityMeta[action.key]?.label || action.label,
      description: analyticsCapabilityMeta[action.key]?.description || '',
      ariaLabel: action.ariaLabel || action.label,
      icon: analyticsCapabilityMeta[action.key]?.icon || ThunderboltOutlined,
      action,
    }))
  }
  if (props.view === 'relation') {
    return ontologyCapabilityActions.map(action => ({
      key: action.key,
      label: ontologyCapabilityMeta[action.key]?.label || action.label,
      description: ontologyCapabilityMeta[action.key]?.description || '',
      ariaLabel: action.ariaLabel || action.label,
      icon: ontologyCapabilityMeta[action.key]?.icon || ThunderboltOutlined,
      action,
    }))
  }
  const uploadAction = primaryActionsForView('source').find(a => a.key === 'upload-file-datasource')
    || { key: 'upload-file-datasource', label: t('上传文件'), eventName: 'upload-file-datasource' }
  return [
    {
      key: 'upload-file-datasource',
      label: t('上传文件型数据源'),
      description: t('Excel / CSV / JSON / Parquet，解析入库后可直接参与建模与映射'),
      ariaLabel: t('上传文件型数据源'),
      icon: UploadOutlined,
      action: uploadAction,
    },
    {
      key: 'create-datasource',
      label: t('新增连接型数据源'),
      description: t('只读元数据与受控采样，不改动源库'),
      ariaLabel: t('新增连接型数据源'),
      icon: DatabaseOutlined,
      action: CREATE_DATASOURCE_ACTION,
    },
  ]
})

// 支持接入的类型以**后端连接器能力矩阵**为准（同一份事实源）。拿不到矩阵时
// 不再展示前端硬编码的名单：那份名单会多给出后端没有的类型、又漏掉插件提供的
// 类型（达梦、自定义连接器），属于误导。
const datasourceTypeLabels = computed(() => {
  const store = useDataAccessStore()
  const connectors = store.connectorSupportMatrix?.connectors || []
  const labels = connectors
    .filter(item => !['file', 'document'].includes(String(item.category || '').toLowerCase()))
    .map(item => item.label || item.name || item.type)
    .filter(Boolean)
  return labels.length ? [...new Set(labels)] : []
})

/** 底部一行能力说明：数据源列接入类型，知识/本体列会沉淀出的资产。 */
const capabilityFootnote = computed(() => {
  if (props.view === 'knowledge') return t('提取后会沉淀为：对象 · 关系 · 术语 · 规则 · 业务流程')
  if (props.view === 'relation') return t('建模成果：对象 · 属性 · 关系 · 业务域，并支撑字段映射与发布')
  if (props.view === 'analytics-semantics') return t('语义成果：业务术语 · 指标口径 · 查询规则，让问数能听懂业务话')
  if (!datasourceTypeLabels.value.length) return t('数据源类型以后端连接器目录为准')
  return t('支持接入：{0}', [datasourceTypeLabels.value.join(' · ')])
})

function handlePrimaryAction(action = {}) {
  emit('primary-action', action)
}
</script>

<style scoped>
.workbench-empty-guide {
  width: 100%;
  height: 100%;
  min-height: 0;
  display: grid;
  place-items: center;
  padding: 24px;
  background: #fff;
}

.empty-guide-body {
  max-width: 420px;
  display: grid;
  justify-items: center;
  gap: 4px;
  text-align: center;
}

.empty-guide-body h3 {
  margin: 0;
  color: #1e293b;
  font-size: 18px;
  font-weight: 700;
  line-height: 26px;
}

.empty-guide-body p {
  margin: 0;
  color: #64748b;
  font-size: 13.5px;
  line-height: 22px;
}

.empty-guide-body :deep(.workbench-empty-actions) {
  justify-content: center;
  margin-top: 12px;
}

/* 数据源空态的能力卡（用户 2026-09-25）：极简白卡 + hairline，hover 变靛蓝；不用投影。 */
.empty-guide-body--capability {
  max-width: 560px;
  gap: 6px;
}
.empty-capability-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 10px;
  width: 100%;
  margin-top: 14px;
}
.empty-capability-card {
  display: grid;
  justify-items: start;
  gap: 4px;
  padding: 14px 16px;
  border: 1px solid #e8ecf3;
  border-radius: 12px;
  background: #fff;
  text-align: left;
  cursor: pointer;
  transition: background-color .14s ease, border-color .14s ease;
}
.empty-capability-card:hover {
  background: #f8faff;
  border-color: #c7d2fe;
}
.empty-capability-icon {
  color: #4f46e5;
  font-size: 18px;
}
.empty-capability-label {
  color: #1f2937;
  font-size: 15px;
  font-weight: 600;
  line-height: 22px;
}
.empty-capability-desc {
  color: #94a3b8;
  font-size: 12px;
  line-height: 18px;
}
.empty-capability-footnote {
  margin: 12px 0 0;
  color: #b6c2d1;
  font-size: 11.5px;
  line-height: 18px;
}
</style>



