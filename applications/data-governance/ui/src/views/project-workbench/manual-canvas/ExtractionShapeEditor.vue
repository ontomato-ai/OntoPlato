<template>
  <div class="shape-node">
    <a-space v-if="selectType" wrap>
      <a-select size="small" aria-label="成员类型" :value="shape.type" :options="types" @change="setType" />
      <a-checkbox :checked="!!shape.nullable" @change="patch({ nullable: $event.target.checked })">允许空值</a-checkbox>
    </a-space>
    <template v-if="shape.type === 'array'">
      <small class="shape-title">数组成员</small>
      <ExtractionShapeEditor :shape="shape.items || {type:'string'}" select-type @change="items=>patch({items})" />
    </template>
    <template v-if="shape.type === 'object'">
      <div v-for="(child,key) in shape.properties" :key="key" class="shape-property">
        <a-space wrap>
          <strong>{{ key }}</strong>
          <a-checkbox :checked="(shape.required || []).includes(key)" @change="requireKey(key,$event.target.checked)">必填</a-checkbox>
          <a-button size="small" type="link" @click="remove(key)">移除</a-button>
        </a-space>
        <ExtractionShapeEditor :shape="child" select-type @change="value=>patch({properties:{...shape.properties,[key]:value}})" />
      </div>
      <a-space wrap>
        <a-input size="small" v-model:value="newName" aria-label="成员属性名" placeholder="成员属性名" @press-enter="add" />
        <a-button size="small" :disabled="!canAdd" @click="add">添加属性</a-button>
      </a-space>
    </template>
  </div>
</template>
<script setup>
import { computed,ref } from 'vue'
const props=defineProps({shape:{type:Object,required:true},selectType:Boolean})
const emit=defineEmits(['change'])
const types=Object.entries({string:'文本',number:'数值',integer:'整数',boolean:'布尔',object:'对象',array:'数组',null:'空值'}).map(([value,label])=>({value,label}))
const newName=ref('')
const canAdd=computed(()=>newName.value.trim() && !Object.hasOwn(props.shape.properties || {},newName.value.trim()))
function patch(delta) { emit('change',{...props.shape,...delta}) }
function setType(type) {
  const shape={ type }
  if (props.shape.nullable) shape.nullable=true
  if (type==='array') shape.items={type:'string'}
  if (type==='object') shape.properties={}
  emit('change',shape)
}
function add() {
  if (!canAdd.value) return
  patch({properties:{...props.shape.properties,[newName.value.trim()]:{type:'string'}}})
  newName.value=''
}
function remove(key) {
  const properties={...props.shape.properties}
  delete properties[key]
  patch({properties,required:(props.shape.required || []).filter(name=>name!==key)})
}
function requireKey(key,checked) {
  const required=(props.shape.required || []).filter(name=>name!==key)
  patch({required:checked?[...required,key]:required})
}
</script>
<style scoped>
.shape-node { display:grid; gap:8px; margin-top:8px; min-width:0 }
.shape-node .shape-node { margin:0 }
.shape-title { color:var(--text-secondary); font-size:12px; font-weight:500 }
.shape-property { display:grid; grid-template-columns:minmax(0,auto) minmax(0,1fr); align-items:start; gap:8px 12px; padding:8px 10px; background:white; border:1px solid var(--color-border); border-radius:6px }
.shape-property:has(.shape-property) { grid-template-columns:minmax(0,1fr) }
.shape-property strong { overflow-wrap:anywhere; font:12px ui-monospace,monospace }
.shape-node :deep(.ant-select) { min-width:88px }
.shape-node :deep(.ant-space) { max-width:100%; min-width:0 }
@media(max-width:650px) { .shape-property { grid-template-columns:minmax(0,1fr) } }
</style>
