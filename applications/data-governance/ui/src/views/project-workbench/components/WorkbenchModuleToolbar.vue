<script setup>
import { ApartmentOutlined, PlusOutlined, SafetyCertificateOutlined, SyncOutlined, UploadOutlined } from '@ant-design/icons-vue'

/**
 * 模块功能顶栏（用户 2026-09-25）：把「左树 + 右画布」模块的创建/配置/检查入口收敛成一条有次序的顶栏。
 * 布局（方案 A）：本组件是 .project-workbench（flex 列）的第一个块级子元素，下面才是 .workbench-grid，
 * 因此这里**不写任何 grid 定位**（上一版当 grid 子元素做，跟显式 grid-row 打架，把工作台整个弄没渲染）。
 */
defineProps({
  actions: { type: Array, default: () => [] },
  ariaLabel: { type: String, default: '模块功能' },
})
const emit = defineEmits(['run'])
const ICONS = { plus: PlusOutlined, upload: UploadOutlined, tool: SyncOutlined, scope: ApartmentOutlined, quality: SafetyCertificateOutlined }
function iconOf(action = {}) { return ICONS[action.iconKey] || null }
</script>

<template>
  <div v-if="actions.length" class="module-toolbar" role="toolbar" :aria-label="ariaLabel">
    <button
      v-for="action in actions"
      :key="action.key"
      type="button"
      class="module-toolbar-btn"
      :class="{ 'is-primary': action.tone === 'primary' }"
      :aria-label="action.ariaLabel || action.label"
      :title="action.tooltip || action.label"
      @click="emit('run', action.key)"
    >
      <component :is="iconOf(action)" v-if="iconOf(action)" />
      <span>{{ action.label }}</span>
    </button>
  </div>
</template>

<style scoped>
/* 用户 2026-09-25：这条只剩项目级低频动作（变更策略 / 建模范围 / 质量评估），
   做成又矮又轻的一条——幽灵按钮、无边框、去掉整条背景重量，避免一行"胶囊墙"显得样式奇怪。 */
.module-toolbar {
  flex: 0 0 auto;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  height: 40px;
  box-sizing: border-box;
  /* 用户 2026-09-25：改回**靠左**对齐。 */
  justify-content: flex-start;
  gap: 6px;
  padding: 4px 8px;
  border-bottom: 1px solid #f1f3f7;
  background: #fff;
}
/* 用户 2026-09-25：这三颗是**动作按钮**，不该长成胶囊（胶囊读起来像状态标签）。
   改为常规按钮形态：32px 高、6px 圆角、有描边、字重 500，视觉上更显眼；
   第一颗（变更策略）用实心靛蓝作为主操作，其余为描边次级按钮，层次清楚。 */
.module-toolbar-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  padding: 0 13px;
  border: 1px solid #dbe3ee;
  border-radius: 6px;
  background: #fff;
  color: #1e293b;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color .14s ease, border-color .14s ease, color .14s ease;
}
.module-toolbar-btn:hover { background: #f8faff; border-color: #a5b4fc; color: #4338ca; }
/* 用户 2026-09-25：这三颗是**次级**动作（项目级配置/检查），不再有实心主按钮。
   页面主体是"往树里新建/上传"，主按钮在左树底部操作区；这里若也做实心，主体就搞错了。
   is-primary 保留类名以便将来换位置，但视觉上等同次级。 */
.module-toolbar-btn.is-primary {
  border-color: #dbe3ee;
  background: #fff;
  color: #1e293b;
}
.module-toolbar-btn.is-primary:hover { background: #f8faff; border-color: #a5b4fc; color: #4338ca; }
</style>






