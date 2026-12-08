<template>
  <div class="standalone-setup">
    <h2>独立数据同步</h2>
    <p>使用部署管理员提供的访问密钥，导入主服务导出的项目血缘与语义快照。</p>
    <a-alert v-if="error" type="error" :message="error" show-icon />
    <a-space direction="vertical" style="width:100%">
      <a-input-password v-model:value="token" placeholder="管理员访问密钥" />
      <a-input-number v-model:value="projectId" :min="1" placeholder="项目 ID" />
      <input type="file" accept=".json,application/json" @change="selectSnapshot" />
      <a-space><a-button type="primary" :loading="busy" @click="importSnapshot">导入快照</a-button><a-button @click="enter">进入同步</a-button></a-space>
      <a-alert v-if="imported" type="success" message="快照已校验并导入，现有运行继续使用原版本。" />
    </a-space>
  </div>
</template>
<script setup>
import {ref} from 'vue'
import {useRouter} from 'vue-router'
import request from '@/utils/request'
import {useProjectStore} from '@/stores/project'
const projectStore=useProjectStore()
const router=useRouter(),token=ref(sessionStorage.getItem('standaloneAccessToken')||''),projectId=ref(1)
const snapshot=ref(null),error=ref(''),busy=ref(false),imported=ref(false)
async function selectSnapshot(event){
  try { snapshot.value=JSON.parse(await event.target.files[0].text());projectId.value=snapshot.value.project_id;error.value='' }
  catch { error.value='快照文件不是有效 JSON' }
}
function authorize(){
  if(!token.value.trim())throw new Error('请填写管理员访问密钥')
  sessionStorage.setItem('standaloneAccessToken',token.value.trim())
}
async function importSnapshot(){
  busy.value=true;error.value=''
  try { authorize();if(!snapshot.value)throw new Error('请先选择快照文件')
    await request({url:'/v1/application/lineage/snapshots',method:'POST',params:{project_id:projectId.value},data:{bundle:snapshot.value}});imported.value=true
  } catch(e){error.value=e.message}finally{busy.value=false}
}
function enter(){try{authorize();projectStore.setCurrentProject(projectId.value);router.push({name:'project-data-sync-plugin',query:{projectId:projectId.value}})}catch(e){error.value=e.message}}
</script>
<style scoped>.standalone-setup{max-width:680px;margin:40px auto;padding:16px}.standalone-setup p{color:#64748b}</style>
