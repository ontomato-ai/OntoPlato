<template>
  <div class="mcp-preview-page">
    <div class="mcp-preview-card">
      <div class="mcp-preview-badge">交互原型 · 独立预览</div>
      <h1>手动建模画布</h1>
      <p>
        一张可缩放画布分左右两区：左侧是数据来源表卡（字段 + 样例值），右侧是本体对象卡（小属性节点），
        中间用映射条把表和对象对齐。点表 / 字段会同时定位右侧和对照面板；右侧固定面板做字段映射、样例、
        定义描述与建议；逐表 / 逐对象确认在面板里进行，画布始终保留。
      </p>
      <div class="mcp-preview-meta">
        <span v-if="projectId">项目：{{ projectId }}</span>
        <span v-else>未指定项目（使用内置演示数据）</span>
        <span>正式画布未做任何改动</span>
        <span>滚轮缩放 · 拖空白平移 · 拖卡片移动</span>
      </div>
      <div class="mcp-preview-actions">
        <a-button type="primary" @click="open = true">重新打开原型</a-button>
        <a-button v-if="projectId" @click="backToWorkbench">回到工作台</a-button>
      </div>
      <p class="mcp-preview-hint">
        也可以直接访问 <code>/canvas-preview/项目ID</code>（例如 <code>/canvas-preview/34</code>）打开指定项目的真实数据。
      </p>
    </div>

    <ManualModelingCanvasPrototypeV3
      v-model:open="open"
      :project-id="projectId"
      :project-name="projectName"
      @close="open = false"
    />
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ManualModelingCanvasPrototypeV3 from './ManualModelingCanvasPrototypeV3.vue'

const route = useRoute()
const router = useRouter()

const projectId = computed(() => Number(route.params.projectId || route.query.project_id || 0) || 0)
const projectName = computed(() => String(route.query.project_name || ''))
const open = ref(true)

function backToWorkbench() {
  router.push(`/project/${projectId.value}/workbench?view=ontology`)
}
</script>

<style scoped>
.mcp-preview-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background:
    radial-gradient(circle at 18% 16%, rgba(59, 130, 246, 0.16), transparent 42%),
    radial-gradient(circle at 82% 78%, rgba(99, 102, 241, 0.14), transparent 46%),
    #f1f4f9;
}

.mcp-preview-card {
  width: min(640px, 92vw);
  padding: 30px 32px;
  border: 1px solid #e2e8f0;
  border-radius: 18px;
  background: rgba(255, 255, 255, 0.92);
  box-shadow: 0 24px 70px rgba(15, 23, 42, 0.14);
}

.mcp-preview-badge {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 11px;
  color: #1d4ed8;
  background: #eff6ff;
  border: 1px solid #bfdbfe;
}

.mcp-preview-card h1 {
  margin: 12px 0 8px;
  font-size: 26px;
  color: #0f172a;
  letter-spacing: 0.3px;
}

.mcp-preview-card p {
  margin: 0;
  font-size: 13px;
  line-height: 1.75;
  color: #475569;
}

.mcp-preview-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 14px;
}

.mcp-preview-meta span {
  padding: 2px 9px;
  border-radius: 6px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 11px;
}

.mcp-preview-actions {
  display: flex;
  gap: 8px;
  margin-top: 18px;
}

.mcp-preview-hint {
  margin-top: 16px !important;
  font-size: 11.5px !important;
  color: #94a3b8 !important;
}

.mcp-preview-hint code {
  padding: 1px 5px;
  border-radius: 4px;
  background: #f1f5f9;
  color: #334155;
}
</style>


