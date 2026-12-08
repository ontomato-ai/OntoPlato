<script setup lang="ts">
/**
 * 无项目工作台（用户 2026-09-30：**支持不选择项目**）。
 *
 * 口径：一进来就能**跟 AI 对话**了解系统、由 AI 协助创建项目；项目相关的动作按钮在无项目状态下置灰
 * （由 `AiWorkspaceEmptyState` 依据项目上下文判断）。
 *
 * 组成：顶部一条很窄的提示 + 新建/导入动作；下面就是**完整 AI 对话**
 * （`AiChatPanel`，与 `GlobalAIWorkbench` 同一用法：`projectId` 传 null、只做对话不做执行链）。
 * 原来这里是一张"开始使用"引导卡 —— 用户要求改成"对话为主、引导退成一行提示"。
 */
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAiRuntimeStore } from '@/stores/ai-runtime'
import { useProjectStore } from '@/stores/project'
import AiChatPanel from '@/components/ai/AiChatPanel.vue'
import ProjectCreateModal from '@/components/projects/ProjectCreateModal.vue'
import OntologyPackageImportModal from '@/components/ontology-package/OntologyPackageImportModal.vue'
import { t } from '@/i18n'
import { InfoCircleOutlined } from '@ant-design/icons-vue'

const router = useRouter()
const store = useAiRuntimeStore()
const projectStore = useProjectStore()

const createOpen = ref(false)
const importOpen = ref(false)

// 用户 2026-09-30：左栏模块菜单在无项目时被点 → 显示**页面内提示条**
// （实测静态 message toast 在部分时序下抓不到，页面内提示更可靠也更显眼）。
const needProjectHint = ref(false)
let hintTimer: ReturnType<typeof setTimeout> | null = null
function showNeedProjectHint() {
  needProjectHint.value = true
  if (hintTimer) clearTimeout(hintTimer)
  hintTimer = setTimeout(() => { needProjectHint.value = false }, 8000)
}
onMounted(() => { window.addEventListener('datagov:need-project', showNeedProjectHint) })
onBeforeUnmount(() => {
  window.removeEventListener('datagov:need-project', showNeedProjectHint)
  if (hintTimer) clearTimeout(hintTimer)
})

/** 兼容几种回调形态：直接给 id、给 project 对象、或包在 data 里。 */
function pickProjectId(payload: any): number | string | null {
  const id = payload?.id ?? payload?.project?.id ?? payload?.data?.id ?? payload?.project_id
  return id === undefined || id === null || id === '' ? null : id
}

async function enterProject(payload: any) {
  const id = pickProjectId(payload)
  await projectStore.fetchProjects()
  if (id !== null) router.replace(`/project/${id}/workbench`)
}
</script>

<template>
  <div class="start-workbench">
    <!-- 一行提示 + 两个动作（不占整屏，把空间让给对话） -->
    <div class="start-bar">
      <span class="start-bar-text">
        {{ t('还没有选择项目 —— 可以先跟 AI 聊聊这个平台能做什么；下面这些动作需要先有项目。') }}
      </span>
      <div class="start-bar-actions">
        <button
          type="button"
          class="start-bar-btn"
          @click="importOpen = true"
        >
          {{ t('导入本体迁移包') }}
        </button>
        <button
          type="button"
          class="start-bar-btn start-bar-btn--primary"
          @click="createOpen = true"
        >
          {{ t('新建项目') }}
        </button>
      </div>
    </div>

    <!-- 用户 2026-09-30：点了左栏模块菜单时的**页面内提示条**
         （淡琥珀底 + 圆角 + 图标；遵守"禁止左侧竖条"规范，不用 border-left）。 -->
    <div
      v-if="needProjectHint"
      class="start-hint"
    >
      <InfoCircleOutlined class="start-hint-icon" />
      <span class="start-hint-text">
        {{ t('请先创建或选择一个项目：点左上角项目名可以新建/导入，也可以直接在下面跟 AI 说，让它帮你建。') }}
      </span>
      <button
        type="button"
        class="start-bar-btn start-bar-btn--primary"
        @click="createOpen = true"
      >
        {{ t('新建项目') }}
      </button>
    </div>

    <!-- 完整 AI 对话（无项目：projectId 传 null） -->
    <div class="start-chat">
      <AiChatPanel
        :project-id="null"
        :conversation-id="store.workbenchConversationId"
        :surface-active="true"
        :execution-chain-enabled="false"
      />
    </div>

    <ProjectCreateModal
      v-model:open="createOpen"
      @created="enterProject"
    />
    <OntologyPackageImportModal
      v-model:open="importOpen"
      @imported="enterProject"
    />
  </div>
</template>

<style scoped>
/* 占满中栏：上面一行提示、下面整块对话 */
.start-workbench {
  flex: 1 1 auto;
  min-height: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.start-bar {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  border-bottom: 1px solid #eef2f7;
}
.start-bar-text { font-size: 12.5px; line-height: 18px; color: #64748b; min-width: 0; }
.start-bar-actions { display: inline-flex; align-items: center; gap: 8px; flex: 0 0 auto; }
.start-bar-btn {
  height: 30px;
  padding: 0 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  color: #334155;
  font-size: 12.5px;
  cursor: pointer;
  transition: border-color .16s ease, color .16s ease, background-color .16s ease;
}
.start-bar-btn:hover { border-color: var(--color-accent-border, #c7d2fe); color: var(--color-accent-hover, #4338ca); }
.start-bar-btn--primary {
  border-color: var(--color-accent, #4f46e5);
  background: var(--color-accent, #4f46e5);
  color: #fff;
}
.start-bar-btn--primary:hover { background: var(--color-accent-hover, #4338ca); border-color: var(--color-accent-hover, #4338ca); color: #fff; }
/* 对话区占满剩余高度 */
.start-chat { flex: 1 1 auto; min-height: 0; min-width: 0; display: flex; flex-direction: column; }
.start-chat > * { flex: 1 1 auto; min-height: 0; }
</style>

<style scoped>
/* 无项目工作台的页面内提示条（用户 2026-09-30）：淡琥珀底 + 圆角 + 图标，**不加左侧竖条**。 */
.start-hint {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 8px 14px 0;
  padding: 8px 12px;
  border: 1px solid #fde68a;
  border-radius: 10px;
  background: #fffbeb;
}
.start-hint-icon { color: #d97706; font-size: 14px; flex: 0 0 auto; }
.start-hint-text { flex: 1 1 auto; min-width: 0; font-size: 12.5px; line-height: 18px; color: #92400e; }
</style>
