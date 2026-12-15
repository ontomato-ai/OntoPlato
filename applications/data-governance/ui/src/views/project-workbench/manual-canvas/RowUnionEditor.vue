<template>
  <div class="union-extras" @mousedown.stop>
    <details v-if="Object.keys(plan.constants || {}).length">
      <summary>已有来源标记</summary>
      <fieldset v-for="(values, name) in plan.constants" :key="name">
        <legend>{{ name }}</legend>
        <label v-for="(table,i) in tables" :key="table.key">{{ table.tableName }}
          <input :value="values[i]" :disabled="busy" @change="updateMarker(name, i, $event)">
        </label>
      </fieldset>
    </details>
    <details @toggle="onToggle">
      <summary>样例试跑（不生成数据）</summary>
      <label>用哪些字段判断是不是同一条记录？<select multiple v-model="keyFields"><option v-for="n in names" :key="n" :value="n">{{ n }}</option></select></label>
      <div v-if="collisions.length" role="status">本次样例中有 {{ collisions.length }} 组相同的业务编号出现在不同来源表，如 {{ collisions[0].join(' + ') }}。这些记录是同一条业务记录，还是各自独立？
        <select :value="decision" :disabled="busy" @change="recordDecision($event.target.value)"><option value="">暂未选择（只保存在草稿）</option><option value="separate">是不同记录：按来源分别保留</option><option value="same">是同一条记录：先设置合并规则</option></select>
      </div><p v-else-if="samples && keyFields.length">这批样例中没有发现不同来源使用相同业务编号；正式生成时仍会检查完整数据。</p>
      <span v-if="loading">正在读取样本…</span><span v-else-if="error" role="status">{{ error }}</span>
      <div v-else-if="samples" class="union-samples" data-card-scroll>
        <table v-if="samples.length"><thead><tr><th>来源表</th><th v-for="name in names" :key="name">{{ name }}</th></tr></thead>
          <tbody><tr v-for="(row,i) in samples" :key="i"><td>{{ row.source }}</td><td v-for="name in names" :key="name">{{ row.values[name] ?? '—' }}</td></tr></tbody>
        </table><span v-else>来源表未返回样本</span>
      </div>
      <button v-if="!loading" type="button" @click="preview">重新取样</button>
    </details>
  </div>
</template>
<script setup>
import { computed, ref, watch } from 'vue'
import { fetchTableSamples } from './manualCanvasData'
import { copyPlan, projectBranch, crossBranchSampleKeys } from './rowUnion.js'
const props = defineProps({plan:Object, tables:Array, projectId:Number, busy:Boolean})
const emit = defineEmits(['save'])
const loading = ref(false), error = ref(''), samples = ref(null), expanded = ref(false)
const names = computed(() => [...new Set([...props.plan.columns.map(c=>c.target).filter(Boolean), ...Object.keys(props.plan.constants || {})])])
const keyFields = ref([])
const collisions = computed(() => crossBranchSampleKeys(samples.value, keyFields.value))
const decision = computed(() => JSON.stringify(props.plan.grainDecision?.fields) === JSON.stringify(keyFields.value)
  && JSON.stringify(props.plan.grainDecision?.sources) === JSON.stringify(props.plan.sources) ? props.plan.grainDecision.choice : '')
function recordDecision(choice) {
  const plan = copyPlan(props.plan)
  plan.grainDecision = {choice, fields:[...keyFields.value], sources:[...plan.sources]}
  emit('save', plan) // Draft intent, not authority to replace mappings or migrate IDs.
}
function updateMarker(name, branch, event) {
  const plan = copyPlan(props.plan)
  plan.constants[name][branch] = event.target.value
  event.target.value = props.plan.constants[name][branch]
  emit('save', plan)
}
async function preview() {
  const plan = props.plan
  loading.value = true
  error.value = ''
  try {
    const rows = await Promise.all(props.tables.map(async (table,i) => {
      const {rows} = await fetchTableSamples(table, props.projectId, 3, true)
      return projectBranch(plan, i, rows).map(values => ({source:table.tableName, branch:table.key, values}))
    }))
    if (props.plan === plan) samples.value = rows.flat()
  } catch (e) { if (props.plan === plan) error.value = e.message || '读取样本失败，请重新取样' }
  finally { if (props.plan === plan) loading.value = false }
}
function onToggle(event) {
  expanded.value = event.target.open
  if (expanded.value && !samples.value && !loading.value) preview()
}
watch(() => props.plan, () => {
  keyFields.value = (props.plan.grainDecision?.fields || keyFields.value).filter(n => names.value.includes(n))
  samples.value = null
  loading.value = false
  error.value = ''
  if (expanded.value) preview()
})
</script>
<style scoped>
.union-extras{padding:0 7px 5px;font-size:11px;color:#526079}.union-extras summary{cursor:pointer;padding:3px}.union-extras label{display:grid;gap:2px}.union-samples{overflow:auto;max-height:140px}.union-samples td,.union-samples th{padding:2px 4px;white-space:nowrap}.union-extras input{min-width:0;width:100%}
</style>
