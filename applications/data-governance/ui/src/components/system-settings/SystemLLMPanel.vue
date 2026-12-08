<script setup>
import LLMConfigForm from '@/components/settings/LLMConfigForm.vue'
</script>

<template>
  <div class="settings-panel">
    <div class="panel-body">
      <LLMConfigForm />
    </div>
  </div>
</template>

<style scoped>
/* 2026-10-08 真机修复：本面板在项目右栏 `window-host` 里渲染，而 `views/SystemSettings.vue`
   的 `.settings-panel/.panel-body` 样式是 **scoped** 的、不会继承过来。原来这里只写一句
   "样式继承自父组件"，真机后果：① 上下左右内边距全 0（内容贴边）；② `.panel-body` 只有 373px 高，
   外层 `.window-host-body` 又是 `overflow: hidden`，配置页滚轮实测 12 层祖先 scrollTop 恒为 0 ——
   **第三张卡（向量模型）落在视口外且永远够不到**。
   这里按兄弟面板（SystemAuditPanel/SystemLicensePanel）的约定补齐宿主样式：
   容器撑满 + 内容区自己滚 + 留内边距（底部多留，避免最后一个按钮贴边）。 */
.settings-panel {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background: #fff;
}

.panel-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 18px 24px 32px;
  box-sizing: border-box;
}

/* 细滚动条：右栏只有 ~690px，默认滚动条太笨重 */
.panel-body::-webkit-scrollbar { width: 8px; }
.panel-body::-webkit-scrollbar-thumb {
  background: #d8dee9;
  border-radius: 4px;
}
.panel-body::-webkit-scrollbar-thumb:hover { background: #c3ccd9; }
</style>

<style scoped>
/* 用户 2026-09-30：**大模型配置页宽度不对（太窄）** —— 实测 `.shell-right` 720px，而 `.settings-panel` 只有 **416px**，
   页内容因此被压到 368px、右侧留大片空白。根因同系统设置/资产中心：右栏内容区是 flex 行，
   面板根节点默认 `flex: 0 1 auto` **主轴不拉伸**。这里显式占满；内层同步。
   同时按布局规范第 1 条，页内边距对齐基准值 `14px 16px 12px`（原来是 18px 24px 32px，白吃宽度）。 */
.settings-panel {
  flex: 1 1 auto;
  width: 100%;
  min-width: 0;
}
.panel-body {
  width: 100%;
  min-width: 0;
  padding: 14px 16px 12px;
}
/* 卡片网格在窄栏里若出现多余空白，确保它自己占满内容宽（配合宿主已修） */
.panel-body > * { width: 100%; min-width: 0; }
</style>
