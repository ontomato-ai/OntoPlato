<script setup lang="ts">
import { ref, onMounted, reactive } from 'vue'
import { useRoute } from 'vue-router'
import api from '@/api'
import AIGovernanceSidebar from './ai-governance/AIGovernanceSidebar.vue'
import AIGovernanceToolsPanel from './ai-governance/AIGovernanceToolsPanel.vue'
import AIGovernanceSkillsPanel from './ai-governance/AIGovernanceSkillsPanel.vue'
import AIGovernanceAgentsPanel from './ai-governance/AIGovernanceAgentsPanel.vue'
import type { NavItemWithCount } from './ai-governance/AIGovernanceSidebar.vue'
import { t } from '@/i18n'

/**
 * 用户 2026-09-30：平台管理层下沉后，AI 治理中心在项目右栏只保留 **TOOL 列表** 展示。
 * 传 `only-section`（如 "tools"）时：隐藏左侧分区导航，只渲染该分区内容；
 * 不传时行为与原来完全一致（系统设置页里 AI 治理中心仍是多分区两栏）。
 *
 * 2026-11-02（通用 Agent 平台改造 §5）：新增第 3 个分区「Agent」——用户自定义 Agent 管理。
 * 分区顺序：Skill 包 / Tool 包 / Agent。
 */
const props = defineProps<{ onlySection?: string }>()

const route = useRoute()
const activeSection = ref(props.onlySection || 'skills')

const navItems = reactive<NavItemWithCount[]>([
  { key: 'skills', label: t('Skill 包'), count: 0, sub: t('backend/skills 文件资产') },
  { key: 'tools', label: t('Tool 包'), count: 0, sub: t('backend/tools 确定性能力') },
  { key: 'agents', label: t('Agent'), count: 0, sub: t('用户自定义 Agent（内置只读）') },
])

/** Agent 计数 = 内置 + 我的 + 当前项目共享（`scope=all` 一次取回，与面板列表同口径）。 */
async function fetchAgentCount() {
  const projectId = Number(route.params.projectId || 0)
  try {
    const payload: any = await api.aiAgents.list({
      scope: 'all',
      ...(projectId ? { project_id: projectId } : {}),
    })
    const items = Array.isArray(payload?.items) ? payload.items : []
    navItems[2].count = items.length
  } catch {
    navItems[2].count = 0
  }
}

async function fetchCounts() {
  try {
    const [skillRes, toolRes] = await Promise.all([
      api.skills.list().catch(() => ({ skills: [] })),
      api.toolManagement.list().catch(() => ({ tools: [] })),
    ])
    navItems[0].count = (skillRes.skills || skillRes.data?.skills || []).length
    const tools = toolRes.tools || toolRes.data?.tools || []
    navItems[1].count = tools.length
  } catch {}
  // only-section 模式只渲染一个分区：非 Agent 分区时不必为计数多打 2~3 个 Agent 接口。
  if (!props.onlySection || props.onlySection === 'agents') await fetchAgentCount()
}

onMounted(() => { fetchCounts() })
</script>

<template>
  <div class="panel-root">
    <AIGovernanceSidebar v-if="!props.onlySection" :items="navItems" :active-key="activeSection" @select="activeSection = $event" />
    <div class="content">
      <AIGovernanceSkillsPanel v-if="activeSection==='skills'" />
      <AIGovernanceToolsPanel v-else-if="activeSection==='tools'" />
      <AIGovernanceAgentsPanel
        v-else-if="activeSection==='agents'"
        @count-change="navItems[2].count = $event"
      />
    </div>
  </div>
</template>

<style scoped>
.panel-root { display: flex; gap: 16px; min-height: 100%; align-items: stretch; }
/* 页面留白只在这一层给一次（docs/architecture/2026-09-30-页面与列表布局规范.md 第 1 节：14/16/12）。 */
.content { flex: 1; min-width: 0; background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 14px 16px 12px; overflow-y: auto; }
</style>
