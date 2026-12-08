<script setup>
// 问数跳转落点：一个人有多个项目时不猜，先让用户选。
// 单个项目时后端会直接给 target_path，这里立即跳过去。
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import api from '@/api'
import { t } from '@/i18n'

const route = useRoute()
const router = useRouter()
const loading = ref(true)
const error = ref('')
const projects = ref([])

async function enterProject(projectId) {
  await router.replace(`/project/${projectId}/workbench`)
}

onMounted(async () => {
  const entryContext = String(route.query.entry_context || '').trim()
  if (!entryContext) {
    error.value = t('缺少入口上下文，请从问数系统重新进入')
    loading.value = false
    return
  }
  try {
    const result = await api.sso.getProjectEntry(entryContext)
    if (result?.target_path) {
      await router.replace(result.target_path)
      return
    }
    projects.value = Array.isArray(result?.projects) ? result.projects : []
  } catch (err) {
    error.value = err?.message || t('读取可进入的项目失败')
  } finally {
    loading.value = false
  }
})

function pick(project) {
  message.loading(t('正在进入「{0}」', [project.name]), 0.6)
  enterProject(project.id)
}
</script>

<template>
  <div class="project-entry-page">
    <a-spin :spinning="loading">
      <div class="card">
        <h1>{{ $t('选择要进入的项目') }}</h1>
        <p class="hint"> {{ $t('你在数据治理平台里有多个项目，问数系统无法替你决定进哪一个。选择后会直接进入该项目的本体工作台。') }} </p>
        <div
          v-if="error"
          class="error-block"
        >
          {{ error }}
        </div>
        <div
          v-else-if="projects.length"
          class="project-list"
        >
          <button
            v-for="project in projects"
            :key="project.id"
            class="project-item"
            type="button"
            @click="pick(project)"
          >
            <span class="project-name">{{ project.name }}</span>
            <span class="project-id">#{{ project.id }}</span>
          </button>
        </div>
        <div
          v-else-if="!loading"
          class="error-block"
        > {{ $t('当前账号没有可进入的项目，请联系管理员把你加入项目。') }} </div>
      </div>
    </a-spin>
  </div>
</template>

<style scoped>
.project-entry-page {
  min-height: 100vh;
  display: grid;
  place-items: center;
  background: #f8fafc;
  padding: 32px 16px;
}
.card {
  width: 520px;
  max-width: 100%;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  padding: 28px;
}
h1 {
  margin: 0 0 8px;
  font-size: 20px;
}
.hint {
  margin: 0 0 16px;
  color: #64748b;
  font-size: 13px;
  line-height: 20px;
}
.project-list {
  display: grid;
  gap: 10px;
}
.project-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 14px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #f8fafc;
  cursor: pointer;
  text-align: left;
  font-size: 14px;
  color: #0f172a;
}
.project-item:hover {
  border-color: #93c5fd;
  background: #eff6ff;
}
.project-id {
  color: #94a3b8;
  font-size: 12px;
}
.error-block {
  padding: 12px 14px;
  border: 1px solid #fecaca;
  border-radius: 10px;
  background: #fef2f2;
  color: #b91c1c;
  font-size: 13px;
}
</style>
