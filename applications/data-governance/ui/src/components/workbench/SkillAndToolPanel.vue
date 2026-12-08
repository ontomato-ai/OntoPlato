<script setup lang="ts">
/**
 * 技能 + AI 工具 + Agent **三合一**面板（用户 2026-09-30 建；2026-11-02 增「Agent」）。
 *
 * 口径：多个分区合成一个页面，用平台通用的**顶部分段 TAB**切换（与知识资产/资料库同款），
 * **默认展示技能**；工具列表默认就要占满宽度，不能等展开某个工具才被撑开。
 *
 * 组成：技能＝`ProjectSkillsPanel`（**平台技能清单，不依赖项目**：后端 `/v1/skills` 返回的就是
 *       全部系统内置 Skill —— 实测传不传 `project_id` 都是同样 25 条，原来那句"本项目 Skill"是误称）；
 *       AI 工具＝`AIGovernanceToolsPanel`（自取数，无 props）；
 *       Agent＝`AIGovernanceAgentsPanel`（2026-11-02 通用 Agent 平台改造 §5：用户自定义 Agent 管理，
 *       自取数，项目上下文由路由参数提供）。
 */
import { computed, ref } from 'vue'
import { t as i18nT } from '@/i18n'
import ProjectSkillsPanel from './ProjectSkillsPanel.vue'
import AIGovernanceToolsPanel from '@/components/system-settings/ai-governance/AIGovernanceToolsPanel.vue'
import AIGovernanceAgentsPanel from '@/components/system-settings/ai-governance/AIGovernanceAgentsPanel.vue'
// 用户 2026-09-30（纠正）：改用**平台通用**的分段 TAB 组件（知识资产/资料库同款），
// 原来我自己手写了一套 .strip-tab，样式与全平台不一致 —— 统一走 WorkbenchSegmentedTabs。
import WorkbenchSegmentedTabs from '@/views/project-workbench/components/WorkbenchSegmentedTabs.vue'

const props = defineProps({
  projectId: { type: Number, default: 0 },
  active: { type: Boolean, default: false },
})

/** 默认技能（用户口径）。 */
const tab = ref<'skill' | 'tool' | 'agent'>('skill')
/* 用户 2026-09-30：条数统计**放到 TAB 文字后面**（列表上方不再单独占一块统计区域）。 */
const skillCount = ref(0)
const toolCount = ref(0)
const agentCount = ref(0)

const tabOptions = computed(() => [
  { key: 'skill', label: i18nT('技能'), count: skillCount.value },
  { key: 'tool', label: i18nT('AI 工具'), count: toolCount.value },
  { key: 'agent', label: i18nT('Agent'), count: agentCount.value },
])
</script>

<template>
  <div class="skill-tool-panel">
    <!-- 平台通用分段 TAB（与知识资产/资料库同款），默认停在「技能」。
         用户 2026-09-30：**外包一层居中容器** —— 原来靠 `.skill-tool-tabs { align-self:center }`，
         但该规则已不存在（只剩模板类名），于是它在纵向 flex 里被 stretch 拉满整栏，
         灰色轨道看起来"拉通了整栏"。按规范用 `display:flex; justify-content:center` 居中（组件自身 inline-flex 会贴合内容）。 -->
    <div class="skill-tool-tabs-wrap">
      <WorkbenchSegmentedTabs
        v-model="tab"
        size="sm"
        :options="tabOptions"
        :aria-label="i18nT('技能、工具与 Agent')"
      />
    </div>
    <div class="skill-tool-body">
      <!-- 用户 2026-09-30：技能是**平台级**清单（系统内置 Skill 为主），不再传 project-id；
           条数由子面板上抛，显示在 TAB 文字后面。 -->
      <ProjectSkillsPanel
        v-show="tab === 'skill'"
        :active="props.active"
        @count-change="skillCount = $event"
      />
      <AIGovernanceToolsPanel
        v-show="tab === 'tool'"
        @count-change="toolCount = $event"
      />
      <!-- 2026-11-02：Agent 分区（列表 + 新建/编辑/发布 + 用此 Agent 新开会话）。 -->
      <AIGovernanceAgentsPanel
        v-show="tab === 'agent'"
        @count-change="agentCount = $event"
      />
    </div>
  </div>
</template>

<style scoped>
/* 外层占满右栏主轴（右栏内容区是 flex 行，默认 flex:0 1 auto 不会拉伸）。 */
.skill-tool-panel {
  flex: 1 1 auto;
  width: 100%;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  /* 用户 2026-09-30：本面板**直接挂在右栏**（不经过 SystemSettings 宿主），
     实测 rootPadding = 0px —— 四周贴边。按平台口径自己给内边距。 */
  padding: 14px 16px 12px;
}
/* 用户 2026-09-30（纠正）：不再自写 TAB 样式 —— 统一用 `WorkbenchSegmentedTabs`（平台通用，
   知识资产/资料库同款）。截图对比后发现两处差异并对齐：
   ① 尺寸：面板内统一 `size="sm"`（36/28px，见布局规范第 2 条；画布顶栏才用 md）；
   ② 位置：居中**由父级负责**（外层 display:flex + justify-content:center）。 */
.skill-tool-tabs {
  flex: 0 0 auto;
  /* 规范（docs/architecture/2026-09-30-页面与列表布局规范.md 第 2 条）：面板内用 size="sm"，
     居中**由父级负责**（外层 display:flex + justify-content:center）；与下方内容间距 12px。 */
  display: flex;
  justify-content: center;
  margin: 0 0 12px;
}
.skill-tool-body {
  flex: 1 1 auto;
  min-height: 0;
  min-width: 0;
  width: 100%;
  overflow-y: auto;
}
</style>



<style scoped>
/* 用户 2026-09-30：分段 TAB 的**居中包装**（规范做法：组件自身 inline-flex 贴合内容，
   居中由父级负责）。修复"灰色轨道拉通整栏"——原因是原来的 align-self:center 规则已不存在，
   而它作为纵向 flex 的子项默认被 stretch 拉满。同时给 TAB 与内容 12px 间距。 */
.skill-tool-tabs-wrap {
  display: flex;
  justify-content: center;
  flex: 0 0 auto;
  padding-bottom: 12px;
}
</style>
