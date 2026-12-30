<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import {
  BarChartOutlined,
  BuildOutlined,
  CodeOutlined,
  DatabaseOutlined,
  FileSearchOutlined,
  FileTextOutlined,
  ToolOutlined,
} from '@ant-design/icons-vue'
import { t } from '@/i18n'

const emit = defineEmits<{
  (event: 'selectAction', action: Record<string, any>): void
}>()

// 页面会话内只提示一次（模块级变量随页面刷新重置）：
// 首次挂载且内容溢出时做一次「滑到最右再滑回」的暗示动画，之后切换空白会话不再重复。
const containerRef = ref<HTMLElement | null>(null)

/** 用户 2026-09-30：**"不选择项目"时整排快捷胶囊不显示** —— 这些能力都依赖当前项目。
 *  判据直接用路由（/project/<id>/… 才代表有项目），比层层传 projectId 更可靠。 */
const route = useRoute()
const projectless = computed(() => !/\/project\/\d+/.test(route.path || ''))
// 空会话下的通用能力快捷入口（非本体建模场景）：点击后把一段话预填进 AI 对话框。
// 这些能力对应平台已有的 Harness/Tool 体系，代表「这里能做任何事」。
// 提示词用「用户面向 AI 的口吻」（帮我…），并用【XX】占位让用户自己填。
const quickActions = [
  {
    key: 'data-analysis',
    label: t('数据分析'),
    icon: 'analysis',
    prompt: t('帮我分析一下【数据文件或数据来源】，从完整性、准确性、一致性、唯一性等维度检查，并指出关键发现。'),
    module: 'general_ai',
    action_key: 'analyze_data',
  },
  {
    key: 'no-data-modeling',
    label: t('无数据建模'),
    icon: 'build',
    prompt: t('帮我生成一个【行业/领域】的【业务场景】本体模型，没有源数据，直接建模，重点覆盖【关注点】。'),
    module: 'ontology_modeling',
    action_key: 'domain_driven_modeling',
  },
  {
    key: 'generate-report',
    label: t('生成报告'),
    icon: 'report',
    prompt: t('帮我基于【数据或分析目标】生成一份结构化分析报告，整理成可下载的文档。'),
    module: 'general_ai',
    action_key: 'generate_report',
  },
  {
    key: 'document-processing',
    label: t('文档处理'),
    icon: 'document',
    prompt: t('帮我解析【文档】，提取关键信息，整理成结构化摘要。'),
    module: 'knowledge_extraction',
    action_key: 'process_document',
  },
  {
    key: 'code-generation',
    label: t('代码生成'),
    icon: 'code',
    prompt: t('帮我写一段处理【数据处理/开发需求】的代码。'),
    module: 'general_ai',
    action_key: 'generate_code',
  },
  {
    key: 'custom-skill',
    label: t('自定义 Skill'),
    icon: 'skill',
    prompt: t('帮我创建一个【能力描述】的自定义 Skill。'),
    module: 'skill_creator',
    action_key: 'create_skill',
  },
]

function iconFor(key) {
  const icons = {
    analysis: BarChartOutlined,
    report: FileTextOutlined,
    document: FileSearchOutlined,
    code: CodeOutlined,
    skill: ToolOutlined,
    build: BuildOutlined,
    database: DatabaseOutlined,
  }
  return icons[key] || FileTextOutlined
}

function select(action) {
  emit('selectAction', action)
}

// 鼠标滚轮在快捷能力区域内左右滚动：垂直滚轮转为横向，触控板横向手势直接保留
function handleWheel(event) {
  const el = event.currentTarget
  if (!el) return
  const delta = Math.abs(event.deltaX) >= Math.abs(event.deltaY) ? event.deltaX : event.deltaY
  if (delta) el.scrollLeft += delta
}

// 用户 2026-09-29：**删除**首次挂载时的「自动滑到最右 → 停 → 滑回最左」暗示动画。
// 原意是提示"这里可以横向滑"，但打开新会话就自己左右滚动，观感像失控/卡顿，用户明确要求不要再自动滚动。
// 横向滚动仍保留**手动**方式：鼠标滚轮 / 触控板横向手势（见 handleWheel）。
</script>

<template>
  <div
    ref="containerRef"
      v-if="!projectless"
    class="ai-quick-actions"
    role="group"
    :aria-label="$t('快捷能力')"
    @wheel.prevent="handleWheel"
  >
    <button
      v-for="action in quickActions"
      :key="action.key"
      type="button"
      class="ai-quick-action"
      :title="action.label"
      @click="select(action)"
    >
      <span class="ai-quick-action__icon" aria-hidden="true">
        <component :is="iconFor(action.icon)" />
      </span>
      <span class="ai-quick-action__label">{{ action.label }}</span>
    </button>
  </div>
</template>

<style scoped>
.ai-quick-actions {
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 6px;
  padding: 8px 4px;
  overflow-x: auto;
  overflow-y: hidden;
  min-width: 0;
  max-width: 100%;
  scrollbar-width: none;
  -ms-overflow-style: none;
}

.ai-quick-actions::-webkit-scrollbar {
  display: none;
}

.ai-quick-action {
  flex: 0 0 auto;
  min-width: 0;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 9px;
  border: 1px solid #e8ecf3;
  border-radius: 999px;
  background: #fff;
  color: #475569;
  cursor: pointer;
  font: inherit;
  font-size: 12px;
  transition: border-color .15s ease, background .15s ease, color .15s ease, transform .15s ease;
}

.ai-quick-action:hover {
  transform: translateY(-1px);
  border-color: rgba(99, 102, 241, .4);
  background: #f5f7ff;
  color: #4f46e5;
}

.ai-quick-action__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 13px;
}

.ai-quick-action__label {
  white-space: nowrap;
}
</style>


