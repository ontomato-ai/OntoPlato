<template>
  <section class="projection">
    <h4>成员字段</h4>
    <a-form v-if="derivation" layout="vertical" :disabled="disabled">
      <div class="projection-grid">
        <a-form-item label="成员表名称"><a-input :value="plan.name" @update:value="setName" /></a-form-item>
        <a-form-item label="父表中的数组列"><a-input :value="derivation.array_field" @update:value="setField('array_field',$event)" /></a-form-item>
        <a-form-item label="成员内部的业务键"><a-input :value="derivation.member_field" placeholder="标量数组可留空" @update:value="setField('member_field',$event)" /></a-form-item>
        <a-form-item label="成员键输出列"><a-input :value="derivation.member_key" @change="renameKey($event.target.value)" /></a-form-item>
      </div>
      <div v-if="Object.keys(derivation.member_columns || {}).length" class="mapped">
        <div v-for="(field,output) in derivation.member_columns" :key="output">
          <code>{{ field }}</code><ArrowRightOutlined /><strong>{{ output }}</strong>
        </div>
      </div>
    </a-form>
    <details><summary>编辑完整成员投影（JSON）</summary>
      <a-textarea :value="modelValue" :disabled="disabled" aria-label="成员投影计划" :rows="9" @update:value="emit('update:modelValue',$event)" />
    </details>
    <a-alert v-if="!derivation" type="warning" message="请在完整成员投影中填写有效的 JSON 计划。" show-icon />
    <a-alert v-if="preview" type="success" :message="'验证通过 · 可生成 '+preview.row_count+' 条成员记录'" show-icon />
  </section>
</template>
<script setup>
import { computed } from 'vue'
import { ArrowRightOutlined } from '@ant-design/icons-vue'
const props = defineProps({modelValue:String, preview:Object, disabled:Boolean})
const emit = defineEmits(['update:modelValue'])
const plan = computed(() => { try {return JSON.parse(props.modelValue)} catch {return null} })
const derivation = computed(() => plan.value?.instance_derivation)
const update = value => emit('update:modelValue', JSON.stringify(value,null,2))
const setName = name => update({...plan.value,name})
function setField(key,value) {
  const next={...derivation.value,[key]:value}
  if (key === 'member_field' && !value) delete next.member_field
  update({...plan.value,instance_derivation:next})
}
function renameKey(name) {
  const previous=derivation.value.member_key
  update({...plan.value,key_fields:plan.value.key_fields.map(key=>key===previous?name:key),
    instance_derivation:{...derivation.value,member_key:name}})
}
</script>
<style scoped>
.projection { background:white; border:1px solid var(--color-border); border-radius:8px; padding:16px; display:grid; gap:12px }
.projection h4 { margin:0; font-size:14px }
.projection-grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:10px 16px }
.projection-grid :deep(.ant-form-item) { margin:0 }
.projection-grid :deep(.ant-form-item-label) { padding-bottom:4px }
.mapped { margin-top:14px; display:grid; gap:6px }
.mapped div { display:flex; align-items:center; gap:10px; overflow-wrap:anywhere }
.mapped .anticon { color:var(--text-tertiary) }
.projection summary { color:var(--text-secondary); cursor:pointer; font-size:12px }
.projection textarea { margin-top:8px; font:12px/1.6 ui-monospace,monospace }
@media(max-width:650px) { .projection-grid { grid-template-columns:minmax(0,1fr) } }
</style>
