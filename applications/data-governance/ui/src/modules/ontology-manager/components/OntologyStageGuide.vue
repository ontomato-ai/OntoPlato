<script setup>
import { computed } from 'vue'
import {
  ApartmentOutlined,
  ApiOutlined,
  BookOutlined,
  CheckCircleFilled,
  NodeIndexOutlined,
  RocketOutlined,
  TeamOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons-vue'
import { t } from '@/i18n'

const props = defineProps({
  overview: { type: Object, default: () => ({}) },
  catalog: { type: Object, default: null },
  publishedVersions: { type: Array, default: () => [] },
  workingCopyState: { type: Object, default: () => ({ key: 'draft', label: t('草稿'), versionLabel: '' }) },
})
const emit = defineEmits(['navigate'])

const STAGE_ICONS = {
  modeling: ApartmentOutlined,
  mapping: NodeIndexOutlined,
  capabilities: ThunderboltOutlined,
  release: RocketOutlined,
  services: ApiOutlined,
  consumers: TeamOutlined,
}

const stages = computed(() => {
  const overview = props.overview || {}
  const catalog = props.catalog || {}
  const summary = catalog?.summary || {}
  const published = props.publishedVersions || []
  const latestPublished = published[0] || null
  const capabilityCount = Number(summary.capability_count || 0)
  const bindingCount = Number(summary.active_consumer_count || 0)
  const objectCount = overview.objects?.length || 0
  const mappingCount = overview.stats?.mappingDefinitionCount || 0
  const serviceAvailable = String(catalog?.service_status || '') === 'available'

  return [
    {
      key: 'modeling',
      order: 1,
      title: t('建模与结构'),
      caption: t('定义对象、属性、关系与业务域'),
      done: objectCount > 0,
      meta: t('{0} 个对象', [objectCount]),
      target: 'objects',
      actionLabel: t('查看对象与关系'),
    },
    {
      key: 'mapping',
      order: 2,
      title: t('数据映射'),
      caption: t('源字段映射到本体属性'),
      done: mappingCount > 0,
      meta: t('{0} 条字段映射', [mappingCount]),
      target: 'mapping',
      actionLabel: t('打开映射画布'),
    },
    {
      key: 'capabilities',
      order: 3,
      title: t('能力定义'),
      caption: t('Action / Function（可选）'),
      optional: true,
      done: capabilityCount > 0,
      meta: capabilityCount > 0 ? t('已发布 {0} 项能力', [capabilityCount]) : t('无能力也可对外提供数据'),
      target: 'capabilities',
      actionLabel: t('定义 Action / Function'),
    },
    {
      key: 'release',
      order: 4,
      title: t('发布固化'),
      caption: t('候选校验、确认并固化'),
      done: published.length > 0,
      meta: latestPublished ? t('已固化 {0}', [latestPublished.version]) : t('尚未固化'),
      target: 'versions',
      actionLabel: t('版本与变更'),
    },
    {
      key: 'services',
      order: 5,
      title: t('对外服务'),
      caption: t('语义版本包、MCP、能力调用'),
      done: published.length > 0 && serviceAvailable,
      meta: t('{0}/{1} 项可用', [summary.callable_count ?? 0, summary.total_count ?? 0]),
      target: 'services',
      actionLabel: t('打开服务目录'),
    },
    {
      key: 'consumers',
      order: 6,
      title: t('应用与消费'),
      caption: t('应用绑定、密钥与审计'),
      done: bindingCount > 0,
      meta: bindingCount > 0 ? t('{0} 个活跃绑定', [bindingCount]) : t('尚无应用绑定'),
      target: 'applications',
      actionLabel: t('绑定应用'),
    },
  ]
})

const currentStage = computed(() => (
  stages.value.find(item => !item.done && !item.optional)
  || stages.value.find(item => !item.done)
  || null
))
const doneCount = computed(() => stages.value.filter(item => item.done).length)
const progressPercent = computed(() => Math.round((doneCount.value / stages.value.length) * 100))

function stageStatus(stage) {
  if (stage.done) return 'done'
  if (currentStage.value?.key === stage.key) return 'current'
  return 'pending'
}

function stageIcon(stage) {
  return STAGE_ICONS[stage.key] || ApartmentOutlined
}

function openStage(stage) {
  emit('navigate', stage.target)
}
</script>

<template>
  <section class="stage-guide">
    <header class="stage-guide__header">
      <div>
        <span>{{ $t('全链路引导') }}</span>
        <h2>{{ $t('从建模到消费，分阶段完成本体能力落地') }}</h2>
        <p>{{ $t('当前工作稿：') }}<strong>{{ workingCopyState.versionLabel }}</strong>{{ $t('。每个阶段完成后会自动点亮下一阶段；Action / Function 属于可选能力，本体本身即对外提供数据服务。') }}</p>
      </div>
      <div class="stage-guide__progress">
        <strong>{{ doneCount }} / {{ stages.length }}</strong>
        <a-progress
          :percent="progressPercent"
          :show-info="false"
          :stroke-width="6"
          status="active"
        />
        <span>{{ $t('阶段完成度') }}</span>
        <button type="button" class="stage-guide__help" @click="emit('navigate', 'guide')">
          <BookOutlined /> {{ $t('查看使用说明') }} </button>
      </div>
    </header>
    <div class="stage-guide__flow">
      <article
        v-for="stage in stages"
        :key="stage.key"
        class="stage-card"
        :class="`stage-card--${stageStatus(stage)}`"
      >
        <div class="stage-card__index">
          <CheckCircleFilled v-if="stage.done" />
          <component :is="stageIcon(stage)" v-else />
        </div>
        <div class="stage-card__body">
          <div class="stage-card__heading">
            <strong>{{ stage.order }} · {{ stage.title }}</strong>
            <em v-if="stage.optional" class="stage-card__optional">{{ $t('可选') }}</em>
          </div>
          <span class="stage-card__caption">{{ stage.caption }}</span>
          <small class="stage-card__meta">{{ stage.meta }}</small>
        </div>
        <button
          type="button"
          class="stage-card__action"
          @click="openStage(stage)"
        >
          {{ stageStatus(stage) === 'current' ? $t('开始本阶段') : stage.actionLabel }}
        </button>
      </article>
    </div>
  </section>
</template>

<style scoped>
.stage-guide {
  display: grid;
  gap: 12px;
  margin-bottom: 14px;
  padding: 14px 16px;
  border: 1px solid #dfe6f5;
  border-radius: 8px;
  background: linear-gradient(180deg, #fbfcff 0%, #f7f9fd 100%);
}
.stage-guide__header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 18px;
}
.stage-guide__header > div:first-child {
  display: grid;
  gap: 3px;
  min-width: 0;
}
.stage-guide__header span {
  color: #6b7c9e;
  font-size: 11px;
  font-weight: 650;
  letter-spacing: .5px;
}
.stage-guide__header h2 {
  margin: 0;
  color: #22304b;
  font-size: 15px;
}
.stage-guide__header p {
  margin: 2px 0 0;
  color: #667085;
  font-size: 12px;
  line-height: 1.6;
}
.stage-guide__header p strong {
  color: #344054;
}
.stage-guide__progress {
  display: grid;
  min-width: 150px;
  gap: 3px;
  justify-items: end;
}
.stage-guide__progress strong {
  color: #4b46dc;
  font-size: 16px;
}
.stage-guide__progress .ant-progress {
  width: 150px;
}
.stage-guide__progress span {
  color: #8a95a6;
  font-size: 10px;
}
.stage-guide__help {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  margin-top: 3px;
  padding: 3px 8px;
  border: 1px solid #d8e0eb;
  border-radius: 5px;
  background: #fff;
  color: #245dc7;
  cursor: pointer;
  font-size: 11px;
}
.stage-guide__help:hover {
  border-color: #9db4df;
  background: #f8fbff;
  color: #4b46dc;
}
.stage-guide__flow {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 8px;
}
.stage-card {
  position: relative;
  display: grid;
  grid-template-rows: auto minmax(0, 1fr) auto;
  gap: 6px;
  min-height: 122px;
  padding: 10px 11px;
  border: 1px solid #e3e8f2;
  border-radius: 7px;
  background: #fff;
}
.stage-card::after {
  position: absolute;
  top: 50%;
  right: -9px;
  z-index: 1;
  width: 8px;
  height: 8px;
  border-top: 1px solid #c3cddd;
  border-right: 1px solid #c3cddd;
  background: transparent;
  content: '';
  transform: translateY(-50%) rotate(45deg);
}
.stage-card:last-child::after {
  display: none;
}
.stage-card__index {
  display: inline-grid;
  width: 22px;
  height: 22px;
  place-items: center;
  border-radius: 50%;
  background: #eef1f7;
  color: #718096;
  font-size: 12px;
}
.stage-card__heading {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px;
}
.stage-card__heading strong {
  color: #344054;
  font-size: 12px;
  white-space: nowrap;
}
.stage-card__optional {
  color: #9aa4b3;
  font-size: 10px;
  font-style: normal;
}
.stage-card__caption {
  color: #667085;
  font-size: 11px;
  line-height: 1.5;
}
.stage-card__meta {
  color: #8a95a6;
  font-size: 10px;
}
.stage-card__action {
  justify-self: start;
  padding: 2px 0;
  border: 0;
  background: transparent;
  color: #245dc7;
  cursor: pointer;
  font-size: 11px;
}
.stage-card__action:hover {
  color: #4b46dc;
  text-decoration: underline;
}
.stage-card--done {
  border-color: #cfe8da;
  background: #f5fbf7;
}
.stage-card--done .stage-card__index {
  background: #e7f6ee;
  color: #16704a;
}
.stage-card--current {
  border-color: #a5b4fc;
  box-shadow: 0 0 0 3px rgba(79, 70, 229, .08);
  background: #f6f7ff;
}
.stage-card--current .stage-card__index {
  background: #4b46dc;
  color: #fff;
}
.stage-card--current .stage-card__action {
  color: #4b46dc;
  font-weight: 650;
}
.stage-card--pending .stage-card__action {
  color: #667085;
}
@media (max-width: 1240px) {
  .stage-guide__flow {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .stage-card::after {
    display: none;
  }
}
@media (max-width: 680px) {
  .stage-guide__flow {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .stage-guide__header {
    flex-direction: column;
  }
  .stage-guide__progress {
    justify-items: start;
  }
}
</style>
