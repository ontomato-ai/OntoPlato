<template>
  <a-form layout="vertical" :disabled="disabled" class="plan-editor">
    <section class="plan-section">
      <h4>主表与分组</h4>
      <div class="field-grid">
        <a-form-item label="结果表名称" html-for="joint-name"><a-input id="joint-name" v-model:value="plan.name" placeholder="输入结果表名称" :maxlength="80" /></a-form-item>
        <a-form-item label="主表"><span class="source-name">{{ mainTable?.alias || derivation.table_name }}</span></a-form-item>
        <template v-if="editable">
          <a-form-item label="主表记录键" html-for="joint-source-keys"><a-select id="joint-source-keys" v-model:value="derivation.source_key_fields" mode="multiple" :options="fields" placeholder="选择能识别一行的字段" /></a-form-item>
          <a-form-item label="业务分组键" html-for="joint-group-keys"><a-select id="joint-group-keys" :value="joint.group_fields" mode="multiple" :options="fields" placeholder="按哪些字段联合抽取" @change="setGroups" /></a-form-item>
          <a-form-item class="wide" label="提供给模型的主表字段" html-for="joint-inputs"><a-select id="joint-inputs" v-model:value="binding.input_fields" mode="multiple" :options="fields" placeholder="选择参与抽取的字段" /></a-form-item>
        </template>
      </div>
    </section>
    <template v-if="editable">
      <section class="plan-section">
        <header><h4>关联来源</h4><a-button size="small" @click="addRole"><PlusOutlined />添加来源或中间表</a-button></header>
        <p v-if="!joint.sources?.length" class="section-note">当前只使用主表。可添加关联表，或通过中间表连接其他来源。</p>
        <div v-for="(role,i) in joint.sources" :key="i" class="edit-card">
          <header><strong>{{ findTable(role)?.alias || role.table_name || '新来源' }}</strong><a-button size="small" type="text" danger @click="joint.sources.splice(i,1)">移除角色</a-button></header>
          <div class="field-grid">
            <a-form-item label="来源表或中间表" :html-for="'joint-table-'+i"><a-select :id="'joint-table-'+i" :value="findTable(role)?.key" :options="tableOptions" show-search option-filter-prop="label" placeholder="选择来源表或中间表" @change="selectRoleTable(role,$event)" /></a-form-item>
            <a-form-item label="证据角色名" :html-for="'joint-role-'+i"><a-input :id="'joint-role-'+i" v-model:value="role.role" aria-label="证据角色名" /></a-form-item>
            <a-form-item class="wide" label="上游角色" :html-for="'joint-parent-'+i"><a-select :id="'joint-parent-'+i" v-model:value="role.parent_role" :options="upstreamOptions(i)" /></a-form-item>
            <a-form-item label="上游关联字段" :html-for="'joint-driver-'+i"><a-select :id="'joint-driver-'+i" mode="multiple" v-model:value="role.driver_fields" :options="roleFields(role.parent_role)" placeholder="选择上游表的关联字段" /></a-form-item>
            <a-form-item label="本表匹配字段" :html-for="'joint-match-'+i"><a-select :id="'joint-match-'+i" mode="multiple" v-model:value="role.match_fields" :options="columnsOf(findTable(role))" placeholder="按相同顺序选择" /></a-form-item>
            <a-form-item label="本表记录键" :html-for="'joint-record-'+i"><a-select :id="'joint-record-'+i" mode="multiple" v-model:value="role.row_key_fields" :options="columnsOf(findTable(role))" placeholder="选择本表稳定键" /></a-form-item>
            <a-form-item label="证据字段" :html-for="'joint-proof-'+i"><a-select :id="'joint-proof-'+i" mode="multiple" v-model:value="role.fields" :options="columnsOf(findTable(role))" placeholder="选择可引用的字段" /></a-form-item>
          </div>
        </div>
      </section>
      <section class="plan-section">
        <h4>抽取要求</h4>
        <a-textarea v-model:value="joint.instructions" aria-label="业务抽取要求" :auto-size="{minRows:2,maxRows:6}" placeholder="描述要提取的业务信息和判断依据" />
      </section>
      <section class="plan-section">
        <header><h4>输出字段</h4><a-button size="small" @click="addField"><PlusOutlined />添加输出字段</a-button></header>
        <p v-if="!binding.fields.length" class="section-note">添加需要写入结果表的字段，选择类型并填写抽取依据。</p>
        <div v-for="(field,i) in binding.fields" :key="i" class="edit-card output">
          <header><strong>{{ field.attribute || '新字段' }}</strong><a-button size="small" type="text" danger @click="removeField(i)">移除</a-button></header>
          <div class="field-grid">
            <a-form-item label="结果字段名" :html-for="'joint-attribute-'+i"><a-input :id="'joint-attribute-'+i" :value="field.attribute" @change="rename(field,$event.target.value)" /></a-form-item>
            <a-form-item label="输出类型" :html-for="'joint-type-'+i"><a-select :id="'joint-type-'+i" :value="field.value_schema?.items?.type === 'object' ? 'records' : field.type" :options="typeOptions" @change="chooseType(field,$event)" /></a-form-item>
            <a-form-item class="wide" label="抽取依据" :html-for="'joint-instruction-'+i"><a-input :id="'joint-instruction-'+i" v-model:value="field.extraction_instruction" placeholder="填写该字段的抽取依据" /></a-form-item>
          </div>
          <ExtractionShapeEditor v-if="['array','object'].includes(field.value_schema?.type)" :shape="field.value_schema" @change="schema=>field.value_schema=schema" />
        </div>
      </section>
    </template>
  </a-form>
</template>
<script setup>
import { computed } from 'vue'
import { PlusOutlined } from '@ant-design/icons-vue'
import ExtractionShapeEditor from './ExtractionShapeEditor.vue'

const props = defineProps({ plan: {type:Object,required:true}, tables:{type:Array,required:true}, disabled:Boolean })
const derivation = computed(() => props.plan.instance_derivation)
const binding = computed(() => derivation.value.extraction)
const joint = computed(() => derivation.value.joint_extraction)
const editable = computed(() => Array.isArray(binding.value?.fields) && joint.value)
const findTable = r => props.tables.find(t => String(t.datasourceId) === String(r?.datasource_id) && t.tableName === r?.table_name)
const mainTable = computed(() => findTable({ datasource_id:props.plan.source_datasource_id, table_name:derivation.value.table_name }))
const columnsOf = t => (t?.fields || []).map(c => ({ value:c.name, label:c.alias ? `${c.alias} (${c.name})` : c.name }))
const fields = computed(() => columnsOf(mainTable.value))
const roleFields = role => role === 'anchor' ? fields.value : columnsOf(findTable(joint.value.sources?.find(s => s.role === role)))
const tableOptions = computed(() => props.tables.map(t => ({ value:t.key, label:`${t.datasourceName} / ${t.alias || t.tableName}` })))
const upstreamOptions = i => [{value:'anchor',label:'主表（anchor）'}, ...joint.value.sources.slice(0,i).map(s => ({value:s.role,label:s.role}))]
const typeOptions = Object.entries({string:'文本',number:'数值',integer:'整数',boolean:'布尔',array:'标量数组',records:'对象数组',object:'对象'}).map(([value,label])=>({value,label}))
function setGroups(names) {
  const projected=derivation.value.columns
  for (const old of joint.value.group_fields || []) if (!names.includes(old) && projected[old]===old) delete projected[old]
  joint.value.group_fields=names
  for (const name of names) if (!Object.values(projected).includes(name)) projected[name]=name
  props.plan.key_fields=[...Object.keys(projected).filter(key=>names.includes(projected[key])), ...(joint.value.member_key_fields || [])]
}
function addRole() {
  const roles = joint.value.sources ||= []
  let i=roles.length+1
  while (roles.some(r => r.role === 'role_'+i)) i++
  roles.push({role:'role_'+i,parent_role:'anchor',driver_fields:[],match_fields:[],row_key_fields:[],fields:[]})
}
function selectRoleTable(role,key) {
  const table=props.tables.find(t=>t.key===key)
  Object.assign(role,{ datasource_id:Number(table.datasourceId),table_name:table.tableName,match_fields:[],row_key_fields:[],fields:[] })
}
function rename(field,name) {
  const alias=Object.keys(binding.value.outputs).find(k=>binding.value.outputs[k]===field.attribute)
  if (alias) delete binding.value.outputs[alias]
  const dest=alias && alias!==field.attribute ? alias : name
  field.attribute=name
  if (name) binding.value.outputs[dest]=name
}
function removeField(i) {
  const [field]=binding.value.fields.splice(i,1)
  for (const [key,attr] of Object.entries(binding.value.outputs)) if (attr===field.attribute) delete binding.value.outputs[key]
}
function addField() { binding.value.fields.push({attribute:'',type:'string',value_schema:{type:'string'},extraction_instruction:''}) }
function chooseType(field,type) {
  const object={type:'object',properties:{id:{type:'string'}},required:['id']}
  field.type=type==='records'?'array':type
  field.value_schema=field.type==='array'?{type:'array',items:type==='records'?object:{type:'string'}}:type==='object'?object:{type}
}
</script>
<style scoped>
.plan-editor { display:grid; gap:12px }
.plan-section { padding:14px 16px; background:white; border:1px solid var(--color-border); border-radius:8px; min-width:0 }
.plan-section h4, .plan-section header { margin:0 0 12px }
.plan-section h4 { font-size:14px; font-weight:600; color:var(--text-primary) }
.plan-section header { display:flex; justify-content:space-between; align-items:center; gap:8px }
.plan-section header h4 { margin:0 }
.section-note { color:var(--text-secondary); font-size:13px; margin:0 }
.field-grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:10px 16px }
.wide { grid-column:1/-1 }
.field-grid :deep(.ant-form-item) { min-width:0; margin:0 }
.field-grid :deep(.ant-form-item-label) { padding-bottom:4px }
.field-grid :deep(.ant-form-item-label label) { color:var(--text-secondary); font-size:12px }
.source-name { display:block; padding:5px 10px; min-height:32px; border-radius:6px; color:var(--text-secondary); background:var(--color-neutral-soft); overflow-wrap:anywhere }
.edit-card { background:var(--color-background); border:1px solid var(--color-border); border-radius:6px; padding:12px; margin-top:8px }
.edit-card strong { font-size:13px; overflow-wrap:anywhere }
@media(max-width:650px) { .field-grid { grid-template-columns:minmax(0,1fr) } .plan-section { padding:12px } }
</style>
