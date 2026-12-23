<script setup>
/**
 * 业务域竖排栏杆（用户 2026-10-13："这个业务域的切换，修改为建模画布一样的右侧的样式"）。
 *
 * 事实源＝**手动建模画布右画布那把栏杆**（`WorkbenchManualModelingCanvas.vue` 的
 * `.mmc-ds-rail.mmc-domain-rail`）：贴边缘、垂直居中、半透明、hover 变实并放宽到 210px 让名字看全；
 * 名字在左、计数在右，名字过长省略号。这里把那套值原样搬过来，让**本体模型（关系图谱）**
 * 也用它 ⇒ 两个本体视图"切业务域"的观感/交互一致（点一项＝只看这个域；再点或点「全部」＝回到全部）。
 *
 * 交互口径与画布一致：`emit('select', key)` / `emit('select-all')`，**不在组件里改状态**
 * （过滤/取景由各自页面负责）。
 */
defineProps({
  /** 栏顶小标题（画布＝「业务域」）。 */
  title: { type: String, default: '业务域' },
  /** 「全部」那一项的名字与计数。 */
  allLabel: { type: String, default: '全部' },
  allCount: { type: [Number, String], default: 0 },
  allActive: { type: Boolean, default: true },
  /** [{ key, label, count }] */
  items: { type: Array, default: () => [] },
  activeKey: { type: [String, Number], default: '' },
  /** 贴哪一侧（画布与图谱都在右侧） */
  side: { type: String, default: 'right' },
})
const emit = defineEmits(['select-all', 'select'])
</script>

<template>
  <div class="wb-domain-rail" :class="`is-${side}`" @pointerdown.stop>
    <div class="wb-domain-rail-head">{{ title }}</div>
    <button
      type="button"
      class="wb-domain-item"
      :class="{ 'is-on': allActive }"
      :title="`${allLabel}（${allCount}）`"
      @click="emit('select-all')"
    >
      <span class="wb-domain-name">{{ allLabel }}</span><b>{{ allCount }}</b>
    </button>
    <button
      v-for="item in items"
      :key="item.key"
      type="button"
      class="wb-domain-item"
      :class="{ 'is-on': String(activeKey) === String(item.key) }"
      :title="`${item.label}：${item.count}`"
      @click="emit('select', item.key)"
    >
      <span class="wb-domain-name">{{ item.label }}</span><b>{{ item.count }}</b>
    </button>
    <!-- 画布那把栏杆底部有「＋ 新建业务域」；图谱侧没有新建入口，用插槽留给调用方扩展 -->
    <slot name="extra" />
  </div>
</template>

<style scoped>
/* ⚠️ 这组值的事实源是手动建模画布的 `.mmc-ds-rail` / `.mmc-ds-item`（那边还有左画布「数据来源」栏杆共用），
   改那边请同步这里 —— 见 `docs/lessons/linked-changes.md`「业务域栏杆」。 */
.wb-domain-rail {
  position: absolute;
  top: 50%;
  transform: translateY(-50%);
  z-index: 17;
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 4px;
  min-width: 74px;
  max-width: 132px;
  max-height: 72%;
  overflow: auto;
  padding: 4px;
  border: 1px solid rgba(203, 213, 225, .8);
  border-radius: 10px;
  background: rgba(255, 255, 255, .72);
  backdrop-filter: blur(3px);
  opacity: .6;
  transition: opacity .16s ease, box-shadow .16s ease, max-width .18s ease;
}
.wb-domain-rail.is-right { right: 8px; }
.wb-domain-rail.is-left { left: 8px; }
.wb-domain-rail:hover {
  opacity: 1;
  max-width: 210px;
  box-shadow: 0 8px 20px rgba(15, 23, 42, .14);
}
.wb-domain-rail:hover .wb-domain-name { overflow: visible; text-overflow: clip; }
.wb-domain-rail-head { padding: 0 2px 2px; color: #94a3b8; font-size: 10px; text-align: center; }
.wb-domain-item {
  display: flex;
  flex-direction: row;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  width: 100%;
  padding: 3px 6px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: #475569;
  font-size: 11px;
  line-height: 1.3;
  cursor: pointer;
  white-space: nowrap;
}
.wb-domain-name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  text-align: left;
}
.wb-domain-item b { flex: none; color: #94a3b8; font-size: 9.5px; font-weight: 600; }
.wb-domain-item:hover { background: #eef2ff; color: #4338ca; }
.wb-domain-item.is-on { background: #4f46e5; border-color: #4f46e5; color: #fff; }
.wb-domain-item.is-on b { color: rgba(255, 255, 255, .82); }
</style>
