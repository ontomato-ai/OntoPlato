<template>
  <a-modal :open="true" title="按关联字段生成中间表" width="720px" centered :confirm-loading="busy" ok-text="生成中间表" cancel-text="取消" @ok="submit" @cancel="$emit('close')">
    <div class="join-body">
      <section v-for="(join, i) in joins" :key="tables[i+1].key">
        <h3>连接 {{ label(tables[i+1]) }}</h3>
        <label>连接方式<select v-model="join.type"><option value="left">左外连接 · 保留左边全部记录</option><option value="inner">内连接 · 只保留匹配记录</option><option value="right">右外连接 · 保留右边全部记录</option></select></label>
        <label>左表<select v-model="join.leftTable" @change="resetLeft(join)"><option v-for="t in tables.slice(0,i+1)" :key="t.key" :value="t.key">{{ label(t) }}</option></select></label>
        <div v-for="(condition, index) in [join, ...(join.conditions || [])]" :key="index">
        <div class="keys">
        <label>左侧关联字段<select v-model="condition.leftField" @change="setRuleRef(condition, 'left', '')"><option value="">请选择</option><option v-for="f in fields(join.leftTable)" :key="f.name">{{ f.name }}</option></select></label>
        <span>=</span><label>右侧关联字段<select v-model="condition.rightField" @change="setRuleRef(condition, 'right', '')"><option value="">请选择</option><option v-for="f in fields(tables[i+1].key)" :key="f.name">{{ f.name }}</option></select></label>
        <a-button v-if="index" type="link" size="small" @click="join.conditions.splice(index - 1, 1)">移除条件</a-button></div>
        <details v-if="condition.leftField && condition.rightField">
          <summary>连接键处理</summary>
          <label>比较类型<select v-model="condition.comparisonType"><option value="string">文本</option><option value="integer">整数</option><option value="decimal">数值</option><option value="date">日期</option><option value="boolean">布尔值</option></select></label>
          <div v-for="side in ['left', 'right']" :key="side">
            <label v-if="referenceOptions(join, condition, side, i).length">引用入线规则
              <select :value="condition[`${side}RuleRef`] || ''" @change="setRuleRef(condition, side, $event.target.value)">
                <option value="">独立配置</option>
                <option v-for="column in referenceOptions(join, condition, side, i)" :key="column.name" :value="column.name">{{ column.name }}</option>
              </select>
            </label>
            <a-button v-if="!condition[`${side}RuleRef`]" size="small" @click="editKeyRule(condition, side, side === 'left' ? join.leftTable : tables[i + 1].key)">{{ side === 'left' ? '左侧' : '右侧' }} · {{ condition[`${side}Rule`] ? '编辑处理步骤' : '配置处理步骤' }}</a-button>
            <a-button v-if="condition[`${side}Rule`]" type="link" size="small" @click="delete condition[`${side}Rule`]">恢复字段直取</a-button>
          </div>
        </details>
        </div>
        <a-button size="small" :disabled="(join.conditions || []).length >= 15" @click="addCondition(join)">添加等值条件</a-button>
      </section>
      <h3>中间表要保留哪些字段？</h3><fieldset v-for="(table, i) in tables" :key="table.key"><legend>{{ label(table) }}</legend><label v-for="f in fields(table.key)" :key="f.name"><input type="checkbox" v-model="selected[i]" :value="f.name">{{ f.name }}</label></fieldset>
      <p>同名输出字段自动加表名前缀。生成后可从中间表拖线到对象属性。</p><p v-if="error" role="alert">{{ error }}</p>
      <a-modal v-if="editingKey?.selecting" :open="true" title="选择规则输入" ok-text="配置处理步骤" @ok="editingKey.selecting = false" @cancel="editingKey = null">
        <a-select v-model:value="editingKey.extraFields" mode="multiple" :options="editingKey.options"
          style="width: 100%" placeholder="可添加同一行的其他字段" />
      </a-modal>
      <CanvasCompoundStepsEditor v-if="editingKey && !editingKey.selecting" :key="editingKey.side" :rule="keyEditorRule"
        :target-type="editingKey.join.comparisonType" :lookup-tables="lookupTables" :min-steps="1" @apply="applyKeyRule" @close="editingKey = null" />
    </div>
  </a-modal>
</template>
<script setup>
import { computed, ref } from 'vue'
import CanvasCompoundStepsEditor from './CanvasCompoundStepsEditor.vue'
import { copyPlan, joinColumns, sourceFields, validateJoins } from './rowUnion.js'
const props = defineProps({ tables: Array, plan: Object, busy: Boolean, lookupTables: Array })
const emit = defineEmits(['save','close'])
const fields = key => sourceFields(props.tables.find(t => t.key === key))
const label = t => t.alias ? `${t.alias} (${t.tableName})` : t.tableName
const joins = ref(props.tables.slice(1).map((_,i) => copyPlan(props.plan.joins?.[i] || {type:'left',leftTable:props.tables[0].key,leftField:'',rightField:''})))
const selected = ref(props.tables.map((t,i) => props.plan.joins && i <= props.plan.joins.length ? props.plan.columns.filter(c=>c.projection?.table === t.key).map(c=>c.projection.field) : fields(t.key).map(f=>f.name)))
const error = ref('')
const editingKey = ref(null)
const keyEditorRule = computed(() => {
  const editor = editingKey.value
  if (!editor) return null
  return {
    ...editor.rule,
    sources: [editor.fieldName, ...editor.extraFields].map(fieldName => ({
      datasourceId: Number(editor.datasourceId), tableName: editor.tableName, fieldName,
    })),
  }
})
function resetLeft(join) {
  for (const condition of [join, ...(join.conditions || [])]) {
    condition.leftField = ''
    setRuleRef(condition, 'left', '')
  }
  editingKey.value = null
}
function addCondition(join) {
  join.conditions ||= []
  join.conditions.push({ leftField: '', rightField: '' })
}
function referenceOptions(join, condition, side, stage) {
  const branch = side === 'left' ? props.tables.findIndex(table => table.key === join.leftTable) : stage + 1
  return props.plan.columns.filter(column => column.inputs?.[branch] === condition[`${side}Field`]
    && column.inputRules?.[branch] && column.inputRules[branch].mode !== 'direct')
}
function setRuleRef(condition, side, value) {
  delete condition[`${side}Rule`]
  if (value) condition[`${side}RuleRef`] = value
  else delete condition[`${side}RuleRef`]
}
function editKeyRule(join, side, tableKey) {
  join.comparisonType ||= 'string'
  const { datasourceId, tableName } = props.tables.find(table => table.key === tableKey)
  const fieldName = join[`${side}Field`]
  editingKey.value = {
    join, side, fieldName, datasourceId, tableName, selecting: true,
    extraFields: (join[`${side}Rule`]?.params?.steps?.[0]?.params?.fields || [])
      .slice(1).map(ref => ref.field_name),
    options: fields(tableKey).filter(field => field.name !== fieldName).map(field => ({
      value: field.name, label: field.name,
    })),
    rule: {
      ...(join[`${side}Rule`] || { mode: 'direct', params: {} }),
      sources: [{ datasourceId, tableName, fieldName }],
      targets: [{ className: '连接条件', attributeName: fieldName }],
    },
  }
}
function applyKeyRule({ steps }) {
  const { join, side } = editingKey.value
  join[`${side}Rule`] = { mode: 'compound', params: { steps } }
  editingKey.value = null
}
function submit() {
  try {
    validateJoins(props.tables, joins.value)
    const columns = joinColumns(props.tables, selected.value, props.plan.columns)
    emit('save', {...props.plan, columns, joins:joins.value})
  } catch (e) { error.value = e.message }
}
</script>
<style scoped>
.join-body{max-height:65vh;overflow:auto}.join-body section,.join-body fieldset{padding:12px;margin:10px 0;border:1px solid #dbe2ed;border-radius:6px}.join-body h3{font-size:14px}.join-body label{display:inline-flex;align-items:center;gap:5px;margin:4px}.keys{display:flex;align-items:end;flex-wrap:wrap}.keys label{display:grid}.join-body select{max-width:240px;padding:4px;border:1px solid #cbd5e1;border-radius:4px}.join-body [role=alert]{color:#b42318}
</style>
