<script setup>
/**
 * 对象「物化口径」（`identity_rule.row_policy`）的**唯一共享控件**（用户 2026-10-09 建立，
 * 2026-10-10 按用户口径改为「结论优先」）。
 *
 * 归一化铁律：语义只声明一次 —— 所有入口（对象编辑弹框、手动建模工作台/画布、映射规则画布…）
 * 都用这一个控件读写同一个字段，禁止各写一套单选。
 *
 * **用户 2026-10-10 口径（本轮改动）**：
 * 1. 能由数据判定的**平台自己判定并锁定**，不让用户选；
 * 2. 只在确实是业务意图决策时才让用户选，且必须给出**依据（数据）、区别、用途、影响**；
 * 3. 没有依据时不提供"拍脑袋选择"，而是引导先跑「校验身份样本」拿数据。
 *
 * 判定规则本身在 `objectRowPolicyDecision.js`（纯函数，有单测）；本组件只负责呈现。
 *
 * 取值：
 * - `per_row`（默认）：每行一个身份，身份必须逐行唯一；目标端对象数 = 行数；
 * - `distinct_by_identity`：**去重维对象** —— 源里同一身份多行是预期的，物化时按身份收敛为一行
 *   （典型场景：库存台账 `dds_mkt_in_stock_detail` 里隐含的仓库维度，500 行台账只有 329 个仓库）。
 *
 * 平台侧会把该字段提升为一等字段 `object_row_policy`（`services/object_row_policy.py`）
 * 随发布计划下发给 data-sync 的四个目标（M3 / 达梦 / MySQL / PostgreSQL）。
 */
import { computed } from 'vue'
import { t } from '@/i18n'
import {
  ROW_POLICY_DISTINCT,
  ROW_POLICY_PER_ROW,
  normalizeRowPolicy,
  resolveRowPolicyDecision,
} from './objectRowPolicyDecision.js'

const props = defineProps({
  /** `identity_rule.row_policy`；缺省/非法一律按 per_row 展示。 */
  modelValue: { type: String, default: ROW_POLICY_PER_ROW },
  /** 只读回显（属性弹框 / 编辑抽屉等处使用）。 */
  readonly: { type: Boolean, default: false },
  /** 紧凑模式（嵌在密集表单里时不显示说明文案）。 */
  hideHint: { type: Boolean, default: false },
  /** 归一化后的样本指标（`readRowPolicyEvidence` 的返回值）；没有依据时传 null。 */
  evidence: { type: Object, default: null },
  /** 是否已经跑过样本校验（跑过但无样本 ⇒ 允许人工判断，并明确标注"无数据依据"）。 */
  validationAttempted: { type: Boolean, default: false },
  /**
   * 说明文字摆哪（用户 2026-10-14：「这些说明文字能否在第三栏、每个表单的右侧显示？不然太长了」）：
   * 默认 `false` = 照旧摆在结论/单选**下方**（其它宿主零改动）；
   * `true` = 摆在**右侧一列，且是绝对定位浮层**（悬停/聚焦才显示，完全不占行高，
   * 口径见 `ObjectIdentityPanel` 的 `.identity-row__hint`）。
   * ⚠️ 早期实现是 `1fr ｜ 340px` 两列，控件 22px 高、气泡 148px 高 ⇒ 行高被气泡撑到 176px，
   *    控件下方空出一大片（用户 2026-10-19：「右侧第三栏显示 tips 的时候，中间这一个地方太空了」）。
   */
  inlineHint: { type: Boolean, default: false },
})

const emit = defineEmits(['update:modelValue'])

const policy = computed(() => normalizeRowPolicy(props.modelValue))

const decision = computed(() => resolveRowPolicyDecision({
  evidence: props.evidence,
  validationAttempted: props.validationAttempted,
  current: policy.value,
}))

/** 锁定/未校验时展示的结论值；可选时展示用户当前值。 */
const displayPolicy = computed(() => (
  decision.value.mode === 'selectable' ? policy.value : decision.value.effective
))

const policyLabel = (value) => (
  normalizeRowPolicy(value) === ROW_POLICY_DISTINCT ? t('去重维对象') : t('逐行对象')
)

/** 依据（数据）：把判定用到的事实原样摆出来，不含糊。 */
const basisText = computed(() => {
  const metrics = decision.value.metrics
  if (!metrics || metrics.uniqueRate === null) {
    if (decision.value.basis === 'no_sample_available') {
      return t('已跑样本校验，但没有拿到可用样本（源不可采样或受控样本为空），这里只能由你判断。')
    }
    return t('尚未用数据判定：点下面的「校验身份样本」按项目受控样本判定，判定后这里会自动定下来。')
  }
  const rate = `${metrics.uniqueRate.toFixed(1)}%`
  if (decision.value.basis === 'unique_in_sample') {
    return t('依据：受控样本扫描 \u007b0\u007d 行，得到 \u007b1\u007d 个不同身份（唯一率 \u007b2\u007d，空值率 \u007b3\u007d%）——身份逐行唯一，没有可收敛的重复行。', [
      metrics.scanned,
      metrics.distinct,
      rate,
      metrics.emptyRate.toFixed(1),
    ])
  }
  return t('依据：受控样本扫描 \u007b0\u007d 行，却只有 \u007b1\u007d 个不同身份（唯一率 \u007b2\u007d，空值率 \u007b3\u007d%）——同一个身份在源里重复出现。', [
    metrics.scanned,
    metrics.distinct,
    rate,
    metrics.emptyRate.toFixed(1),
  ])
})

/** 区别 / 用途 / 影响：让用户明白选下去会发生什么。 */
const differenceText = computed(() => (
  displayPolicy.value === ROW_POLICY_DISTINCT
    ? t('区别与影响：同一身份的多行会**收敛成一行**写入目标端（对象数 = 身份数），适合"台账里隐含的维度"这类来源；代价是丢掉同一身份的逐行明细，需要明细的属性不要放在这个对象上。')
    : t('区别与影响：源里每一行都会生成一个对象（对象数 = 行数），明细不丢；代价是身份必须逐行唯一，出现重复身份时目标端会出现重复/冲突对象。')
))

/** 可选时给一句"为什么需要你选"的说明，避免用户以为平台在偷懒。 */
const whyAskText = computed(() => (
  decision.value.basis === 'duplicated_in_sample'
    ? t('这里必须你判断：身份重复有两种可能——① 这个对象本来就是"去重维"（按身份收敛）；② 身份字段选错了（应该换更唯一的字段）。平台不会替你猜，改完身份字段重新校验即可自动判定。')
    : ''
))

function onChange(event) {
  if (props.readonly || decision.value.mode !== 'selectable') return
  emit('update:modelValue', normalizeRowPolicy(event?.target?.value))
}

/**
 * 三段说明的显示条件（原来散在模板的两个分支里，且 locked 与 selectable 分支的规则不同）。
 * 抽出来是为了让"摆下方"与"摆右侧"两种排布**共用同一份文案**，不复制粘贴。
 */
const showBasis = computed(() => !props.hideHint)
const showDifference = computed(() => (
  !props.hideHint
  && (decision.value.mode === 'locked' ? decision.value.basis === 'unique_in_sample' : true)
))
const showWhyAsk = computed(() => (
  !props.hideHint && decision.value.mode !== 'locked' && Boolean(whyAskText.value)
))
const hasNotes = computed(() => showBasis.value || showDifference.value || showWhyAsk.value)
</script>

<template>
  <div class="object-row-policy" :class="{ 'is-inline': inlineHint }">
    <div class="object-row-policy__main">
      <!-- 只读回显：只给结论值 -->
      <template v-if="readonly">
        <span class="object-row-policy__value">{{ policyLabel(policy) }}</span>
      </template>

      <!-- 平台已按数据判定：给出结论 + 依据，不提供选择（用户 2026-10-10） -->
      <template v-else-if="decision.mode === 'locked'">
        <div class="object-row-policy__conclusion">
          <span class="object-row-policy__value">{{ policyLabel(displayPolicy) }}</span>
          <span v-if="decision.basis === 'unique_in_sample'" class="object-row-policy__fixed">{{ $t('平台已按数据定好，无需选择') }}</span>
        </div>
      </template>

      <!-- 真实决策点：给依据 + 区别/用途/影响，并预选推荐值 -->
      <template v-else>
        <div class="object-row-policy__choice">
          <a-radio-group
            :value="displayPolicy"
            button-style="solid"
            size="small"
            @change="onChange"
          >
            <a-radio-button :value="ROW_POLICY_PER_ROW"> {{ $t('逐行对象') }} </a-radio-button>
            <a-radio-button :value="ROW_POLICY_DISTINCT"> {{ $t('去重维对象') }} </a-radio-button>
          </a-radio-group>
          <span class="object-row-policy__recommend">{{ $t('推荐：{0}', [policyLabel(decision.recommended)]) }}</span>
        </div>
      </template>
    </div>

    <!-- 说明：默认在下方（其它宿主不变）；`inline-hint` 时在右侧一列 -->
    <div v-if="hasNotes" class="object-row-policy__notes">
      <div v-if="showBasis" class="object-row-policy__basis">{{ basisText }}</div>
      <div v-if="showDifference" class="object-row-policy__hint">{{ differenceText }}</div>
      <div v-if="showWhyAsk" class="object-row-policy__hint">{{ whyAskText }}</div>
    </div>
  </div>
</template>

<style scoped>
.object-row-policy {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}
.object-row-policy__main { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.object-row-policy__notes { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
/* 说明摆右侧（`inlineHint`）：说明是**绝对定位的浮层**，不参与行高。
   口径与 `ObjectIdentityPanel` 的 `.identity-row__hint` 完全一致（宽度 340px、气泡尖、悬停/聚焦显示），
   这样「对象生成方式」这一行和其它四行同构：控件 22px 高 ⇒ 行高 22px，不再被 148px 的说明撑出空白。
   ⚠️ 早先这里是 `minmax(0,1fr) minmax(0,340px)` 两列（说明在流内），
      控件只有 22px 高、说明 148px 高 ⇒ 行高 176px、控件下方 126px 全空（用户 2026-10-19 截图）。 */
.object-row-policy.is-inline {
  display: block;
  position: relative;
}
/* 给右栏气泡留出位置：控件再长也不会被气泡压住。
   取 min(352px, 100% - 320px)：容器够宽时按 340px 气泡列留白；容器窄时优先保住控件 320px
   （`ObjectModal` 完整态的分栏只有 ~600px 宽，硬留 352px 会把单选组挤成两行）；容器更窄就归零，
   让气泡浮在控件上（那种宽度本来也放不下控件 + 气泡）。 */
.object-row-policy.is-inline .object-row-policy__main { padding-right: max(0px, min(352px, 100% - 320px)); }
.object-row-policy.is-inline .object-row-policy__notes {
  position: absolute;
  top: 0;
  right: 0;
  width: min(340px, 100%);
  opacity: 0;
  visibility: hidden;
  pointer-events: none;
  transition: opacity .12s ease;
}
.object-row-policy.is-inline:hover .object-row-policy__notes,
.object-row-policy.is-inline:focus-within .object-row-policy__notes {
  opacity: 1;
  visibility: visible;
  pointer-events: auto;
}
.object-row-policy__conclusion,
.object-row-policy__choice {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.object-row-policy__fixed {
  font-size: 12px;
  color: #64748b;
}
/* 结论值：**无边框浅底小标签**（用户 2026-10-19：「不知道哪个是按钮，哪个是状态」）——
   主色靛蓝（与保存按钮同族，色值统一走 `global.css` 的 `--color-accent-*`），不描边、无 hover，
   和按钮区分开。 */
.object-row-policy__value {
  display: inline-flex;
  align-items: center;
  padding: 2px 9px;
  border-radius: 6px;
  background: var(--color-accent-soft);
  color: var(--color-accent-hover);
  font-size: 12px;
  font-weight: 600;
  line-height: 20px;
  white-space: nowrap;
}
/* 「推荐：X」只是提示，不是状态也不是按钮 ⇒ 纯文字、不抢眼 */
.object-row-policy__recommend {
  font-size: 12px;
  color: #64748b;
}
/* 依据用浅底卡片承载，不用左侧竖条（用户设计口径） */
.object-row-policy__basis {
  padding: 6px 8px;
  border-radius: 6px;
  background: #f5f7fa;
  font-size: 12px;
  line-height: 1.6;
  color: #475569;
}
.object-row-policy__hint {
  font-size: 12px;
  line-height: 1.5;
  color: #94a3b8;
}
/* 说明摆右侧时也做成**指向左边控件的气泡**（与 `ObjectIdentityPanel` 的说明列同一观感，
   用户 2026-10-14：「像气泡一样对中间栏的东西进行提示，这样更有指向性」）。
   ⚠️ 只在 `is-inline` 下生效：默认（说明在下方）的宿主零改动。
   ⚠️ 这里**不要再写 `position`**：绝对定位 + 悬停显示已在上面的 `is-inline` 规则里定好，
      同名选择器"后写生效"，再写一次 `position: relative` 会把浮层改回流内、空白又回来。 */
.object-row-policy.is-inline .object-row-policy__notes {
  padding: 8px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #f8fafc;
  /* 浮层最多贴到行底：说明比控件高时允许溢出到下方空白右栏，但不撑行高 */
  max-height: 260px;
  overflow-y: auto;
}
.object-row-policy.is-inline .object-row-policy__notes::before,
.object-row-policy.is-inline .object-row-policy__notes::after {
  content: '';
  position: absolute;
  top: 11px;
  width: 0;
  height: 0;
  border-style: solid;
}
.object-row-policy.is-inline .object-row-policy__notes::before {
  left: -7px;
  border-width: 6px 7px 6px 0;
  border-color: transparent #e2e8f0 transparent transparent;
}
.object-row-policy.is-inline .object-row-policy__notes::after {
  left: -6px;
  border-width: 5px 6px 5px 0;
  border-color: transparent #f8fafc transparent transparent;
}
</style>
