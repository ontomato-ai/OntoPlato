<script setup>
import { computed } from 'vue'
const props = defineProps({ report: {type:Object, required:true}, changes: {type:Object,default:null} })
const analysis = computed(() => props.report.analysis)
const labels = {review:'待核对 · 不计分',complete:'已记录 · 不计分',pass:'✓ 满足',fail:'✕ 不满足',unknown:'证据不足',na:'不适用'}
</script>
<template>
  <section class="principle-review">
    <h3>建模原则分析</h3>
    <p>本报告逐项展示 12 条原则的对象级证据。P03、P04、P11 具备系统自动阻断判据；其余条目用于治理复核，不并入项目自动通过率。判定使用已保存的对象定义、属性、关系和业务资料，不使用聊天中的承诺。证据不足表示缺少可核对的依据，不表示来源表没有数据，也不表示同步失败。</p>
    <aside v-if="changes" class="comparison" aria-label="与上次交给 AI 的报告对比">
      <b>与上次交给 AI 时的报告对比</b>
      <p v-if="changes.definition">对象定义已更新。</p>
      <p v-if="changes.attributes.length">属性说明有变化：{{ changes.attributes.join('、') }}。</p>
      <p>{{ changes.verdicts.length ? changes.verdicts.join('；') : '12 条原则的判定结果未变。' }}</p>
      <p v-if="changes.evidence.length">依据已变化、判定未变：{{ changes.evidence.join('、') }}。下方列出了仍待核实的内容。</p>
      <p v-else-if="!changes.verdicts.length && !changes.definition && !changes.attributes.length">本次读取时，对象定义、属性说明和各条原则的依据均无变化。生成聊天草稿本身不会修改模型。</p>
    </aside>
    <header><strong>对象证据覆盖 {{ analysis.score ?? '—' }} / 100</strong><span>满足 {{ analysis.passed }} · 不满足 {{ analysis.failed }} · 证据不足 {{ analysis.unknown }} · 不适用 {{ analysis.na }}</span></header>
    <small>对象级证据覆盖只统计对象上已有明确结论的条目；它不是项目原则自动评分，也不是发布或同步通过率。目前有明确对象证据 {{ analysis.passed + analysis.failed }} / {{ analysis.scoredTotal }} 项。</small>
    <ol><li v-for="rule in analysis.results" :key="rule.code" :data-rule="rule.code">
      <div class="rule-head"><b>{{ rule.code }} · {{ rule.title }}</b><span class="verdict" :class="rule.status">{{ labels[rule.status] }}</span></div>
      <p class="criterion">检查内容 · {{ rule.criterion }}</p>
      <p><strong>已核对的内容</strong>　{{ rule.evidence }}</p>
      <dl v-for="(f,i) in rule.findings" :key="i"><dt>待核实的内容</dt><dd>{{ f.gap }}</dd><dt>对使用的影响</dt><dd>{{ f.impact }}</dd><dt>建议处理方式</dt><dd>{{ f.action }}</dd></dl>
    </li></ol>
    <section v-if="analysis.findings.some(f=>!f.code.startsWith('P'))"><h3>同步与实例检查</h3><p>字段有去向、图上有关系，与能否写入目标数据库是两件事。下列检查不重复计入建模分数。</p>
      <div v-for="f in analysis.findings.filter(f=>!f.code.startsWith('P'))" :key="f.code+f.gap" class="operational"><b>{{ f.title }}</b><dl><dt>待核实的内容</dt><dd>{{ f.gap }}</dd><dt>对使用的影响</dt><dd>{{ f.impact }}</dd><dt>建议处理方式</dt><dd>{{ f.action }}</dd></dl></div>
    </section>
  </section>
</template>
<style scoped>
.comparison {background:#f0f7ff;border-radius:6px;padding:10px;margin:8px 0}
header,.rule-head {display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap} header {background:#f4f5ff;padding:10px;border-radius:6px} header strong {color:#4338ca}
ol {list-style:none;padding:0} li,.operational {border-bottom:1px solid #e5e7eb;padding:12px 0} p {margin:4px 0;color:#334155}.criterion,small {color:#586578}.verdict {font-weight:600;border-radius:4px;padding:2px 7px;background:#eff2f5;color:#445265}.pass {color:#166534;background:#ecfdf5}.fail {color:#991b1b;background:#fef2f2}.unknown {color:#92400e;background:#fffbeb}
dl {display:grid;grid-template-columns:max-content 1fr;gap:4px 12px;background:#f8fafc;padding:8px 10px;border-radius:5px;margin:6px 0 0} dt {font-weight:600;color:#475569} dd {margin:0;line-height:1.55}
</style>
