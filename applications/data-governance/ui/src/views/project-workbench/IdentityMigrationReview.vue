<template>
  <a-modal :open="open" :width="790" :title="$t('身份变更影响清单')" :footer="null" @cancel="emit('update:open', false)">
    <a-alert v-if="error" type="error" :message="error" show-icon />
    <template v-if="job">
      <p>{{ $t('发布基线') }} #{{ job.baseline_id }} · {{ $t('候选修订') }} #{{ job.revision_id }} · {{ label }}</p>
      <p v-if="job.report.rows != null">{{ $t('分析行数') }} {{job.report.rows}} · {{ $t('身份变化') }} {{job.report.changed}} · {{ $t('缺失') }} {{job.report.missing}} · {{ $t('合并') }} {{job.report.merges}} · {{ $t('拆分') }} {{job.report.splits}} · {{ $t('重复') }} {{job.report.duplicate_pairs}} · {{ $t('标识重叠') }} {{job.report.overlaps}}</p>
      <p v-if="job.report.relationships?.length">{{ $t('关联关系') }}　{{ job.report.relationships.join('、') }}</p>
      <p v-for="(reason, entity) in job.report.unsupported" :key="entity">{{entity}} · {{reasonLabel(reason)}}</p>
      <a-table v-if="rows.length" size="small" table-layout="fixed" :columns="columns" :data-source="rows" :pagination="false" row-key="id" :scroll="{ y: 320 }" />
      <a-checkbox v-if="job.status==='ready'" v-model:checked="coverageConfirmed">{{ $t('我已核对所有同步目标的历史 ID 均有对应记录，并确认分析至发布期间来源身份输入保持稳定。') }}</a-checkbox>
      <p v-if="job.status==='ready'">{{ $t('确认后，该修订同步对象和关系时，将按清单沿用已有对象 ID。重新生成发布候选后生效。') }}</p>
    </template>
    <footer>
      <a-button :loading="busy" @click="load(false)">{{ $t('刷新') }}</a-button>
      <a-button v-if="cursor" :disabled="busy" @click="load(true)">{{ $t('下一页') }}</a-button>
      <a-popconfirm v-if="job?.status==='ready'" :title="$t('确认此清单并保留目标库已有 ID？')" @confirm="approve">
        <a-button type="primary" :disabled="busy || !coverageConfirmed">{{ $t('确认身份别名') }}</a-button>
      </a-popconfirm>
    </footer>
  </a-modal>
</template>
<script setup>
import { computed, ref, watch } from 'vue'
import api from '@/api'
import { t } from '@/i18n'
const props=defineProps({open:Boolean,projectId:Number,candidateId:Number})
const emit=defineEmits(['update:open'])
const job=ref(null),rows=ref([]),cursor=ref(null),busy=ref(false),error=ref('')
const coverageConfirmed=ref(false)
let generation=0
const label=computed(()=>t(({queued:'排队中',scanning:'正在分析',ready:'待确认',approved:'已确认',blocked:'需要处理冲突',failed:'分析失败'})[job.value?.status] || '正在读取'))
const columns=computed(()=>[['entity','对象类型',120],['source_row_id','来源行',90],['old_id','旧 ID',null],['new_id','新 ID',null]].map(([key,title,width])=>({key,dataIndex:key,title:t(title),width,ellipsis:true})))
const reasonLabel=key=>t(({empty_source_requires_target_reconciliation:'来源没有活动行，需要核对目标已有实例',source_snapshot_required:'来源缺少一致性快照',entity_rename_requires_target_mapping:'需明确目标对象改名映射',source_row_correspondence_required:'需核对两版来源的行对应关系',object_boundary_changed:'对象边界发生变化',materialized_identity_inputs_required:'需要已物化的身份输入',source_revision_changed:'来源版本已经变化',unsupported_identity_semantics:'身份规则需要显式转换'})[key] || key)
async function load(next){
  const ticket=++generation
  busy.value=true;error.value=''
  try{
    const item=job.value && job.value.status!=='failed' ? job.value : await api.ontology.requestIdentityMigration(props.projectId,props.candidateId)
    const page=await api.ontology.readIdentityMigration(props.projectId,item.id,next?cursor.value:0)
    if(ticket!==generation)return
    job.value=page;rows.value=page.rows;cursor.value=page.next_cursor
  }catch(e){if(ticket===generation)error.value=e?.message||t('影响清单读取失败')}
  finally{if(ticket===generation)busy.value=false}
}
async function approve(){
  if(busy.value || !coverageConfirmed.value || job.value?.status!=='ready')return
  const ticket=++generation
  busy.value=true;error.value=''
  try{const result=await api.ontology.approveIdentityMigration(props.projectId,job.value.id,job.value.fingerprint,coverageConfirmed.value);if(ticket===generation)job.value=result}
  catch(e){if(ticket===generation)error.value=e?.message||t('确认失败')}
  finally{if(ticket===generation)busy.value=false}
}
watch(()=>[props.open,props.projectId,props.candidateId],()=>{generation++;coverageConfirmed.value=false;job.value=null;rows.value=[];cursor.value=null;error.value='';if(props.open&&props.candidateId)load(false)},{immediate:true})
</script>
<style scoped>p{margin:12px 0}footer{display:flex;justify-content:flex-end;gap:8px;margin-top:16px}</style>
