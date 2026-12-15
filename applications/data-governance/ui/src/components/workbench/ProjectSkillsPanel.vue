<script setup>
import { computed, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import { t } from '@/i18n'

/**
 * 技能清单面板（用户 2026-09-30 纠正）。
 *
 * 定位：**平台级**技能清单 —— 后端 `/v1/skills` 返回的就是全部系统内置 Skill
 * （实测传不传 `project_id` 都是同样 25 条，该参数不起过滤作用）。
 * 因此本面板**不再依赖项目**：没有打开项目也能正常列出技能（原来 `if (!hasProject) return`
 * 会让"零项目"状态下整页空白，且标题误称"本项目 Skill"）。
 * 每条技能的来源由 `source_scope` 标注（平台内置 / 全系统 / 本项目 / 个人）。
 * 仍然只读浏览 + 下载导出；编辑与上传归平台层。
 */
const props = defineProps({
  /** 兼容保留：调用方仍可能传项目号，但本面板不再据此过滤。 */
  projectId: { type: Number, default: 0 },
  active: { type: Boolean, default: false },
})

const loading = ref(false)
const errorText = ref('')
const skills = ref([])
const loadedKey = ref('')

const scopeLabels = {
  builtin: t('平台内置'),
  system_published: t('全系统'),
  project_published: t('本项目'),
  user_published: t('个人'),
}

// 用户 2026-09-30：`hasProject` 已删除 —— 技能清单不再依赖项目（见文件头注释）。

function scopeLabel(skill) {
  return scopeLabels[String(skill?.source_scope || '')] || t('未知来源')
}

function skillTitle(skill) {
  return skill?.display_name || skill?.name || skill?.skill_id || t('未命名 Skill')
}

async function loadSkills() {
  loading.value = true
  errorText.value = ''
  try {
    // 用户 2026-09-30：技能是平台级清单（系统内置为主），不再传 project_id（该参数不影响返回结果）。
    const res = await api.skills.list()
    const list = Array.isArray(res?.skills) ? res.skills : (Array.isArray(res?.data?.skills) ? res.data.skills : [])
    skills.value = list
    loadedKey.value = 'all'
  } catch (error) {
    errorText.value = error?.message || t('加载技能清单失败')
    skills.value = []
  } finally {
    loading.value = false
  }
}

function ensureLoaded() {
  // 用户 2026-09-30：不再要求"必须有项目" —— 平台级技能清单随时可加载。
  if (loadedKey.value === 'all') return
  void loadSkills()
}

watch(
  () => [props.active],
  () => {
    if (props.active) ensureLoaded()
  },
  { immediate: true },
)

async function downloadSkill(skill) {
  const skillId = skill?.skill_id
  if (!skillId) return
  try {
    const blob = await api.skills.download(skillId, { format: 'agent-skills' })
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `${skillId}-agent-skills.zip`
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    URL.revokeObjectURL(url)
  } catch (error) {
    message.error(error?.message || t('Skill 下载失败'))
  }
}

/** 平台内置技能**不提供下载**（用户 2026-09-30）：内置 Skill 随产品发版，导出没有意义。 */
function canDownload(skill) {
  return String(skill?.source_scope || '') !== 'builtin'
}

/* 用户 2026-09-30：技能清单加**搜索 + 来源筛选 + 分页**；条数上抛给外层 TAB 显示（列表上方不再单独放统计）。 */
const emit = defineEmits(['count-change'])
const keyword = ref('')
const scopeFilter = ref('all')
const page = ref(1)
const pageSize = ref(10)

const scopeOptions = computed(() => [
  { key: 'all', label: t('全部来源') },
  { key: 'builtin', label: t('平台内置') },
  { key: 'system_published', label: t('全系统') },
  { key: 'project_published', label: t('本项目') },
  { key: 'user_published', label: t('个人') },
])

const filteredSkills = computed(() => {
  let list = Array.isArray(skills.value) ? skills.value.slice() : []
  if (scopeFilter.value !== 'all') {
    list = list.filter((s) => String(s?.source_scope || '') === scopeFilter.value)
  }
  const q = keyword.value.trim().toLowerCase()
  if (q) {
    list = list.filter((s) => [s?.name, s?.display_name, s?.skill_id, s?.description]
      .filter(Boolean).join(' ').toLowerCase().includes(q))
  }
  return list
})

const pagedSkills = computed(() => {
  const start = (page.value - 1) * pageSize.value
  return filteredSkills.value.slice(start, start + pageSize.value)
})

watch([keyword, scopeFilter], () => { page.value = 1 })
watch(filteredSkills, (list) => { emit('count-change', list.length) }, { immediate: true })
</script>

<template>
  <div class="project-skills">
    <!-- 用户 2026-09-30：**去掉「技能清单」标题与「刷新」按钮**（标题与 TAB 重复；刷新由搜索/筛选自然替代）。 -->
    <div class="project-skills-toolbar">
      <a-input
        v-model:value="keyword"
        class="project-skills-search"
        :placeholder="$t('搜索技能名称或说明')"
        allow-clear
        size="small"
      />
      <a-select
        v-model:value="scopeFilter"
        class="project-skills-scope"
        size="small"
        :options="scopeOptions.map((o) => ({ value: o.key, label: o.label }))"
      />
    </div>

    <div class="project-skills-body">
      <p
        v-if="loading"
        class="project-skills-hint"
      > {{ $t('正在加载…') }} </p>
      <p
        v-else-if="errorText"
        class="project-skills-hint project-skills-hint--error"
      >
        {{ errorText }}
      </p>
      <p
        v-else-if="!filteredSkills.length"
        class="project-skills-hint"
      > {{ keyword || scopeFilter !== 'all' ? $t('没有匹配的技能，试试换个关键词或来源。') : $t('暂无可用 Skill。个人 Skill 可在「AI 资产中心」上传，平台内置 Skill 随产品发版。') }} </p>
      <ul
        v-else
        class="project-skills-list"
      >
        <li
          v-for="skill in pagedSkills"
          :key="skill.skill_id"
          class="project-skills-item"
        >
          <div class="project-skills-item-main">
            <div class="project-skills-item-title">
              <span>{{ skillTitle(skill) }}</span>
              <em class="project-skills-badge">{{ scopeLabel(skill) }}</em>
              <em
                v-if="skill.version"
                class="project-skills-badge project-skills-badge--muted"
              >v{{ skill.version }}</em>
            </div>
            <p class="project-skills-item-desc">
              {{ skill.description || $t('（无描述）') }}
            </p>
          </div>
          <!-- 平台内置技能不给下载按钮（用户 2026-09-30）。 -->
          <button
            v-if="canDownload(skill)"
            type="button"
            class="project-skills-action"
            :title="$t('导出为 Agent Skills 包（剔除平台治理元数据）')"
            @click="downloadSkill(skill)"
          > {{ $t('下载') }} </button>
        </li>
      </ul>
    </div>

    <!-- 分页统一系统规范：antd a-pagination、size=small、不显示页大小、右对齐。 -->
    <div
      v-if="filteredSkills.length > pageSize"
      class="project-skills-pager"
    >
      <a-pagination
        v-model:current="page"
        v-model:page-size="pageSize"
        :total="filteredSkills.length"
        size="small"
        :show-size-changer="true"
        :page-size-options="['10', '20', '50', '100']"
        :show-total="(total) => $t('共 \u007b0\u007d 项', [total])"
      />
    </div>
  </div>
</template>

<style scoped>
.project-skills {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: #fff;
}

.project-skills-head {
  flex: 0 0 auto;
  height: 40px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 12px;
  border-bottom: 1px solid #eef2f7;
}
.project-skills-title { font-size: 13px; font-weight: 600; color: #334155; }
.project-skills-refresh {
  border: 1px solid #dbe3ef;
  border-radius: 8px;
  background: #fff;
  color: #64748b;
  font-size: 12px;
  padding: 3px 8px;
  cursor: pointer;
}
.project-skills-refresh:hover:not(:disabled) { background: #f1f5f9; color: #334155; }
.project-skills-refresh:disabled { opacity: 0.6; cursor: default; }

.project-skills-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  padding: 10px 12px 16px;
}

.project-skills-hint {
  margin: 8px 0 0;
  color: #64748b;
  font-size: 13px;
  line-height: 20px;
}
.project-skills-hint--error { color: #b91c1c; }

.project-skills-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 8px;
}

.project-skills-item {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid #e8edf5;
  border-radius: 10px;
  background: #fbfcfe;
}
.project-skills-item:hover { background: #f5f7ff; border-color: #dbe3ef; }

.project-skills-item-main { flex: 1 1 auto; min-width: 0; }
.project-skills-item-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 600;
  color: #1e293b;
  flex-wrap: wrap;
}
.project-skills-badge {
  font-size: 11px;
  font-style: normal;
  font-weight: 500;
  padding: 1px 6px;
  border-radius: 99px;
  background: #eef2ff;
  color: #4f46e5;
}
.project-skills-badge--muted { background: #f1f5f9; color: #64748b; }

.project-skills-item-desc {
  margin: 4px 0 0;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
  overflow-wrap: anywhere;
}

.project-skills-action {
  flex: 0 0 auto;
  border: 1px solid #dbe3ef;
  border-radius: 8px;
  background: #fff;
  color: #4f46e5;
  font-size: 12px;
  padding: 4px 10px;
  cursor: pointer;
}
.project-skills-action:hover { background: #eef2ff; border-color: #c7d2fe; }
</style>

<style scoped>
/* 用户 2026-09-30：去掉标题/刷新后，顶部改为"搜索 + 来源筛选"工具条；
   分页统一系统规范（antd a-pagination、右对齐）。 */
.project-skills-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 0 0 auto;
  padding-bottom: 10px;
}
.project-skills-search { flex: 1 1 auto; min-width: 0; }
.project-skills-scope { flex: 0 0 auto; width: 118px; }
.project-skills-pager {
  display: flex;
  justify-content: flex-end;
  padding-top: 10px;
  flex: 0 0 auto;
}
</style>


