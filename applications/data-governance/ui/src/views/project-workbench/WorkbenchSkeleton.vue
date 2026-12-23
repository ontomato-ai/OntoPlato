<script setup>
/**
 * 通用工作台骨架屏（用户 2026-09-25 重做）：
 * 只表达**当前工作台的结构**，不表达任何模块内容（不画图谱/不画表格/不画卡片），
 * 因此数据来源、本体模型、知识资产、问数语义、资料库、数据同步等模块**共用这一个组件**。
 *
 * 结构照最新布局来（左右两列第一行等高、左树垂直拉通、左树底部固定两半操作区）：
 *   左列：搜索行（40px）→ 树行若干 → 批量操作通栏（28px）→ 底部两半操作区（40px）
 *   右列：模块功能条（40px）→ 画布色块 + 左下角统计条
 * 颜色只取壳层现有灰阶（#f1f5f9 / #eef1f5），活动感用一条极轻的流光，克制、不抢眼。
 */
defineProps({
  /** 树行条数：列表长的模块（数据来源/本体）可多给几行 */
  treeRows: { type: Number, default: 8 },
})
</script>

<template>
  <div
    class="workbench-skeleton"
    aria-busy="true"
    aria-live="polite"
    :aria-label="$t('内容加载中')"
  >
    <!-- 左列：资源树 -->
    <aside class="wk-sk-left">
      <!-- 第一行：搜索（与右列功能条等高 40px） -->
      <div class="wk-sk-row wk-sk-row--head">
        <span class="wk-sk-bar wk-sk-bar--search" />
      </div>

      <div class="wk-sk-tree">
        <div
          v-for="row in treeRows"
          :key="row"
          class="wk-sk-treerow"
          :style="{ paddingLeft: `${8 + ((row % 3) * 14)}px` }"
        >
          <span class="wk-sk-dot" />
          <span
            class="wk-sk-bar"
            :style="{ width: `${52 + ((row * 13) % 34)}%` }"
          />
        </div>
      </div>

      <!-- 批量操作通栏（不显眼的一条） -->
      <div class="wk-sk-row wk-sk-row--batch">
        <span class="wk-sk-bar wk-sk-bar--tiny" />
      </div>

      <!-- 底部固定操作区：两等分 + 中间一条分割线 -->
      <div class="wk-sk-actions">
        <span class="wk-sk-bar wk-sk-bar--action is-primary" />
        <span class="wk-sk-bar wk-sk-bar--action" />
      </div>
    </aside>

    <!-- 右列：功能条 + 画布 -->
    <section class="wk-sk-right">
      <div class="wk-sk-row wk-sk-row--head wk-sk-row--toolbar">
        <span class="wk-sk-bar wk-sk-bar--btn" />
        <span class="wk-sk-bar wk-sk-bar--btn" />
        <span class="wk-sk-bar wk-sk-bar--btn" />
      </div>

      <div class="wk-sk-canvas">
        <span class="wk-sk-block" />
        <span class="wk-sk-block wk-sk-block--wide" />
        <span class="wk-sk-block" />
        <!-- 左下角统计条 -->
        <span class="wk-sk-statusbar" />
      </div>
    </section>
  </div>
</template>

<style scoped>
/* 两列比例与真实工作台一致：左列由外层 grid 的 leftPanelTrackWidth 决定，
   这里用同样的 320px 起手，窄屏自适应（骨架屏只是过渡态，不追求逐像素一致）。 */
.workbench-skeleton {
  position: absolute;
  inset: 0;
  z-index: 3;
  display: grid;
  grid-template-columns: 320px minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
  background: #fff;
}

.wk-sk-left,
.wk-sk-right {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.wk-sk-left { border-right: 1px solid #eef1f5; }
.wk-sk-right { grid-column: 2; }

/* 行高与真实首行一致：40px（左列搜索行 / 右列功能条） */
.wk-sk-row {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 10px;
}
.wk-sk-row--head { height: 40px; }
.wk-sk-row--toolbar { justify-content: flex-start; gap: 6px; }
.wk-sk-row--batch {
  height: 28px;
  justify-content: center;
  border-top: 1px solid #f1f3f7;
}

.wk-sk-tree {
  flex: 1 1 auto;
  min-height: 0;
  padding: 6px 0;
  overflow: hidden;
}
.wk-sk-treerow {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 30px;
  padding-right: 10px;
}

/* 底部两等分操作区（与真实一致：40px、中间 1px 分割线） */
.wk-sk-actions {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: center;
  height: 40px;
  border-top: 1px solid #eef1f5;
}
.wk-sk-actions > .wk-sk-bar--action {
  flex: 1 1 50%;
  height: 14px;
  margin: 0 22px;
  border-radius: 4px;
}
.wk-sk-actions > .wk-sk-bar--action + .wk-sk-bar--action {
  border-left: 0;
}
.wk-sk-actions::after {
  content: '';
  order: 0;
}

.wk-sk-canvas {
  position: relative;
  flex: 1 1 auto;
  min-height: 0;
  margin: 12px;
  border-radius: 10px;
  background: #fafbfc;
  border: 1px solid #f1f3f7;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px;
  overflow: hidden;
}

/* 骨架元素：统一的浅灰底 + 极轻流光（不做花哨动画） */
.wk-sk-bar,
.wk-sk-dot,
.wk-sk-block,
.wk-sk-statusbar {
  display: block;
  background: #eef1f5;
  border-radius: 6px;
  position: relative;
  overflow: hidden;
}
.wk-sk-bar::after,
.wk-sk-block::after,
.wk-sk-statusbar::after {
  content: '';
  position: absolute;
  inset: 0;
  transform: translateX(-100%);
  background: linear-gradient(90deg, rgba(255, 255, 255, 0) 0%, rgba(255, 255, 255, .55) 50%, rgba(255, 255, 255, 0) 100%);
  animation: wk-sk-shimmer 1.6s ease-in-out infinite;
}
@keyframes wk-sk-shimmer {
  100% { transform: translateX(100%); }
}
@media (prefers-reduced-motion: reduce) {
  .wk-sk-bar::after,
  .wk-sk-block::after,
  .wk-sk-statusbar::after { animation: none; }
}

.wk-sk-bar { height: 12px; }
.wk-sk-bar--search { width: 100%; max-width: 200px; height: 26px; border-radius: 6px; }
.wk-sk-bar--tiny { width: 54px; height: 10px; }
.wk-sk-bar--btn { width: 84px; height: 26px; border-radius: 6px; }
.wk-sk-bar--action.is-primary { background: #e3e6fb; }
.wk-sk-dot { width: 10px; height: 10px; border-radius: 3px; flex: 0 0 auto; }

.wk-sk-block { height: 56px; margin-right: 28%; }
.wk-sk-block--wide { height: 96px; margin-right: 0; }
.wk-sk-statusbar {
  position: absolute;
  left: 16px;
  bottom: 14px;
  width: 62%;
  height: 26px;
  border-radius: 7px;
}

@media (max-width: 1280px) {
  .workbench-skeleton { grid-template-columns: 260px minmax(0, 1fr); }
}
</style>
