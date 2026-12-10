<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { skills as skillsApi } from '@/api'
import { useAuthzStore } from '@/stores/authz'
import { t } from '@/i18n'
import BuiltinSkillMarkdownEditor from './BuiltinSkillMarkdownEditor.vue'

const props = defineProps<{
  open: boolean
  projectId?: number | null
}>()
const emit = defineEmits<{ (e: 'update:open', v: boolean): void }>()

const authzStore = useAuthzStore()
const isSuperuser = computed(() => authzStore.isSuperuser)

const loading = ref(false)
const loadError = ref('')
const skills = ref<any[]>([])
const search = ref('')
const editingBuiltin = ref<{ id: string; label: string } | null>(null)
const fusionShell = import.meta.env.VITE_DATAGOV_SHELL === 'ontoplato'

const detailOpen = ref(false)
const detailLoading = ref(false)
const detailSkill = ref<any>(null)
const detailContent = ref('')
const detailError = ref('')

async function openSkillDetail(skill: any) {
  if (!skill) return
  detailSkill.value = skill
  detailContent.value = ''
  detailError.value = ''
  detailOpen.value = true
  detailLoading.value = true
  try {
    const res = await skillsApi.getContent(skill.skill_id)
    const content = typeof res === 'string' ? res : (res?.content ?? res?.data?.content ?? res?.markdown ?? '')
    detailContent.value = String(content || '')
  } catch (err: any) {
    detailError.value = err?.response?.data?.message || err?.message || t('技能详情加载失败')
  } finally {
    detailLoading.value = false
  }
}

function platformOrigin() {
  // 优先用宿主注入的来源；同源部署下再尝试读 parent（跨域会抛异常）。
  const embed = window.__DATAGOV_EMBED_CONTEXT__
  if (embed?.origin) return embed.origin
  try {
    if (window.parent && window.parent !== window) return window.parent.location.origin
  } catch { /* 跨域读不到 */ }
  return window.parent === window ? window.location.origin : ''
}

const canOpenPlatformSkillLibrary = computed(() => Boolean(platformOrigin()))

function openPlatformSkillLibrary() {
  const origin = platformOrigin()
  if (!origin) return
  window.open(origin + '/#/ontology/skills', '_blank', 'noopener,noreferrer')
}

const EDIT_CLICK_COUNT = 5
const EDIT_CLICK_GAP_MS = 1000
let editClicks: { skillId: string; count: number; lastAt: number } | null = null

function resetEditClicks() {
  editClicks = null
}

function onEditHotspotClick(skill: any) {
  if (!props.open || !isSuperuser.value || skill.source_scope !== 'builtin' || editingBuiltin.value) return

  const now = performance.now()
  const count = editClicks?.skillId === skill.skill_id && now - editClicks.lastAt <= EDIT_CLICK_GAP_MS
    ? editClicks.count + 1
    : 1
  if (count < EDIT_CLICK_COUNT) {
    editClicks = { skillId: skill.skill_id, count, lastAt: now }
    return
  }

  resetEditClicks()
  editingBuiltin.value = { id: skill.skill_id, label: skill.display_name || skill.name || skill.skill_id }
}

const pageSize = ref(12)  // 用户 2026-09-30：原为常量，导致分页"选每页大小"不可写、无反应
const page = ref(1)

const uploading = ref(false)
const uploadFile = ref<File | null>(null)
const uploadScope = ref<'system' | 'project' | 'user'>('user')
const uploadResult = ref<any>(null)

const scopeLabel: Record<string, string> = {
  builtin: t('内置'),
  system_published: t('全系统'),
  project_published: t('本项目'),
  user_published: t('仅自己'),
}
const scopeTone: Record<string, string> = {
  builtin: 'default',
  system_published: 'blue',
  project_published: 'purple',
  user_published: 'green',
}

const scopeOptions = computed(() => {
  const options = [
    { value: 'user', label: t('仅自己（全局跨项目）'), desc: t('只有你本人，在任何项目都能用') },
    { value: 'project', label: t('本项目'), desc: t('仅当前项目内的成员可用') },
  ]
  if (isSuperuser.value) {
    options.push({ value: 'system', label: t('全系统'), desc: t('所有用户、所有项目可用') })
  }
  return options
})

const filteredSkills = computed(() => {
  const q = search.value.trim().toLowerCase()
  if (!q) return skills.value
  return skills.value.filter((s: any) =>
    [s.display_name, s.name, s.skill_id, s.description, (s.when_to_use || []).join(' ')]
      .join(' ')
      .toLowerCase()
      .includes(q),
  )
})

const pagedSkills = computed(() => {
  // ⚠️ 这里必须用 `pageSize.value`：script 里 ref 不会自动解包。
  // 曾经写成 `(page - 1) * pageSize`（Ref 对象参与乘法）→ start 变成 NaN，
  // `slice(NaN, NaN)` 永远返回空数组，界面就是「24 个 Skill 但一张卡都没有」+
  // 「第 1 / NaN 页」（用户 2026-10-22 真机）。
  const size = Number(pageSize.value) || 12
  const current = Math.max(1, Number(page.value) || 1)
  const start = (current - 1) * size
  return filteredSkills.value.slice(start, start + size)
})

const groupedSkills = computed(() => {
  const groups: Record<string, any[]> = {}
  for (const s of pagedSkills.value) {
    const scope = s.source_scope || 'builtin'
    if (!groups[scope]) groups[scope] = []
    groups[scope].push(s)
  }
  return groups
})

const totalPages = computed(() => {
  const size = Number(pageSize.value) || 12
  return Math.max(1, Math.ceil(filteredSkills.value.length / size))
})

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const res = await skillsApi.list({
      project_id: props.projectId || undefined,
      include_builtin: isSuperuser.value || undefined,
    }, { noCache: true })
    const list = res?.skills || res?.data?.skills || []
    skills.value = list
  } catch (error: any) {
    // 用户 2026-09-30：原来这里 `skills.value = []` **静默吞掉**错误 ——
    // 真机表现是"点开 Skill 目录什么都没有"，用户以为是功能坏了，
    // 实际多为后端容器正在重启（502）等瞬时故障。现在保留错误并给出「重试」入口。
    skills.value = []
    const status = Number(error?.response?.status || 0)
    const detail = String(error?.response?.data?.message || error?.message || '').trim()
    loadError.value = status
      ? t('技能目录加载失败（HTTP {0}）{1}', [status, detail ? `：${detail}` : ''])
      : t('技能目录加载失败{0}', [detail ? `：${detail}` : ''])
  } finally {
    loading.value = false
  }
}

function onFilePicked(file: File) {
  uploadFile.value = file
  uploadResult.value = null
}

async function doUpload() {
  if (!uploadFile.value) { message.warning(t('请先选择 SKILL.md / ZIP 文件')); return }
  uploading.value = true
  uploadResult.value = null
  try {
    const r = await skillsApi.importSkill(uploadFile.value, props.projectId || undefined, uploadScope.value)
    uploadResult.value = r
    message.success(r?.message || t('Skill \'{0}\' 导入成功，已立即生效', [r?.data?.name || '']))
    uploadFile.value = null
    await load()
  } catch (e: any) {
    uploadResult.value = { error: e?.response?.data?.message || e?.message || t('导入失败') }
    message.error(uploadResult.value.error)
  } finally {
    uploading.value = false
  }
}

async function removeSkill(skill: any) {
  const scope = skill.source_scope
  // 内置与全系统技能不可从工作台删除；本项目/仅自己可删（全系统仅管理员在治理中心处理）。
  if (scope === 'builtin') { message.warning(t('内置 Skill 不可删除')); return }
  if (scope === 'system_published' && !isSuperuser.value) { message.warning(t('只有管理员可以删除全系统 Skill')); return }
  try {
    await skillsApi.delete(skill.skill_id, {
      ...(props.projectId ? { project_id: props.projectId } : {}),
      scope: scope === 'user_published' ? 'user' : (scope === 'project_published' ? 'project' : 'system'),
    })
    message.success(t('已删除'))
    await load()
  } catch (e: any) {
    message.error(e?.response?.data?.message || t('删除失败'))
  }
}

watch([isSuperuser, page, pageSize, search], resetEditClicks)

watch(() => props.open, (v) => {
  resetEditClicks()
  editingBuiltin.value = null
  if (v) { load(); uploadResult.value = null; uploadFile.value = null; uploadScope.value = 'user'; page.value = 1; search.value = '' }
})

watch(search, () => {
  // 搜索/清空后回到第一页，避免停在越界页码
  page.value = 1
})

watch([filteredSkills, pageSize], () => {
  const size = Number(pageSize.value) || 12
  const pages = Math.max(1, Math.ceil(filteredSkills.value.length / size))
  if (Number(page.value) > pages) page.value = pages
})
</script>

<template>
  <a-modal
    :open="open"
    :footer="null"
    width="860px"
    :title="$t('Skill 目录')"
    @cancel="emit('update:open', false)"
  >
    <div class="skill-catalog" @click="resetEditClicks">
      <div class="catalog-toolbar">
        <a-input
          v-model:value="search"
          class="catalog-search"
          :placeholder="$t('搜索 Skill 名称 / 描述')"
          allow-clear
        />
        <div class="catalog-toolbar-right">
          <a-button
            v-if="fusionShell && canOpenPlatformSkillLibrary"
            type="link"
            size="small"
            class="platform-skill-link"
            @click="openPlatformSkillLibrary"
          >
            {{ $t('前往本体管理器技能库 ↗') }}
          </a-button>
          <span class="catalog-count">{{ $t('\u007b0\u007d 个 Skill', [skills.length]) }}</span>
        </div>
      </div>

      <div class="upload-card">
        <div class="upload-title">{{ $t('上传 Skill（立即生效）') }}</div>
        <div class="upload-row">
          <a-upload
            :before-upload="(file: File) => { onFilePicked(file); return false }"
            :show-upload-list="false"
            accept=".md,.zip"
          >
            <a-button>{{ $t('选择 SKILL.md / ZIP') }}</a-button>
          </a-upload>
          <span v-if="uploadFile" class="upload-file-name">📄 {{ uploadFile.name }}</span>
          <a-select v-model:value="uploadScope" class="upload-scope" style="width: 220px">
            <a-select-option v-for="opt in scopeOptions" :key="opt.value" :value="opt.value">
              <div class="scope-option">
                <span class="scope-option-label">{{ opt.label }}</span>
                <span class="scope-option-desc">{{ opt.desc }}</span>
              </div>
            </a-select-option>
          </a-select>
          <a-button type="primary" :loading="uploading" @click="doUpload">{{ $t('上传并生效') }}</a-button>
        </div>
        <div v-if="uploadResult?.error" class="upload-error">❌ {{ uploadResult.error }}</div>
      </div>

      <a-spin :spinning="loading">
        <!-- 用户 2026-09-30：加载失败时**明确告知 + 一键重试**，不再静默显示成"暂无 Skill"。 -->
        <div v-if="loadError && !loading" class="catalog-load-error">
          <span>{{ loadError }}</span>
          <a-button size="small" type="primary" ghost @click="load()">{{ $t('重试') }}</a-button>
        </div>
        <a-empty v-else-if="!skills.length && !loading" :description="$t('暂无 Skill')" />
        <template v-else>
          <div class="scope-groups catalog-scroll-area">
            <section v-for="(items, scope) in groupedSkills" :key="scope" class="scope-group">
              <div class="scope-group-head">
                <a-tag :color="scopeTone[scope] || 'default'">{{ scopeLabel[scope] || scope }}</a-tag>
                <span class="scope-group-count">{{ items.length }}</span>
              </div>
              <div class="skill-grid">
                <div v-for="skill in items" :key="skill.skill_id" class="skill-card skill-card--clickable" @click="openSkillDetail(skill)">
                  <div class="skill-card-title">
                    <span class="skill-name">{{ skill.display_name || skill.name || skill.skill_id }}</span>
                    <span class="skill-version">v{{ skill.version || '1.0.0' }}</span>
                    <span
                      v-if="isSuperuser && skill.source_scope === 'builtin'"
                      class="skill-edit-hotspot"
                      aria-hidden="true"
                      @click.left.stop="onEditHotspotClick(skill)"
                    ></span>
                    <a-button
                      v-if="skill.source_scope !== 'builtin' && (skill.source_scope === 'user_published' || skill.source_scope === 'project_published' || isSuperuser)"
                      type="link" size="small" danger @click.stop="removeSkill(skill)"
                    > {{ $t('删除') }} </a-button>
                  </div>
                  <div class="skill-desc">{{ skill.description || $t('暂无描述') }}</div>
                </div>
              </div>
            </section>
          </div>
          <div v-if="filteredSkills.length > pageSize" class="catalog-pagination">
            <a-pagination
              v-model:current="page"
              :total="filteredSkills.length"
              v-model:page-size="pageSize"
              :show-size-changer="true"
              :page-size-options="[10, 12, 20, 50, 100]"
              size="small"
              show-less-items
            />
            <span class="catalog-pagination-total">{{ $t('共 \u007b0\u007d 个，第 \u007b1\u007d / \u007b2\u007d 页', [filteredSkills.length, page, totalPages]) }}</span>
          </div>
        </template>
      </a-spin>
    </div>
  </a-modal>
  <a-drawer
    v-model:open="detailOpen"
    :width="640"
    :title="detailSkill?.display_name || detailSkill?.name || detailSkill?.skill_id || $t('Skill 详情')"
    destroy-on-close
  >
    <div v-if="detailSkill" class="skill-detail">
      <div class="skill-detail-meta">
        <a-tag :color="scopeTone[detailSkill.source_scope] || 'default'">{{ scopeLabel[detailSkill.source_scope] || detailSkill.source_scope }}</a-tag>
        <span class="skill-detail-version">v{{ detailSkill.version || '1.0.0' }}</span>
        <span class="skill-detail-id">{{ detailSkill.skill_id }}</span>
      </div>
      <p v-if="detailSkill.description" class="skill-detail-desc">{{ detailSkill.description }}</p>
      <a-spin :spinning="detailLoading">
        <div v-if="detailError" class="catalog-load-error">{{ detailError }}</div>
        <pre v-else-if="detailContent" class="skill-detail-md">{{ detailContent }}</pre>
        <a-empty v-else-if="!detailLoading" :description="$t('暂无技能正文内容')" />
      </a-spin>
    </div>
  </a-drawer>
  <BuiltinSkillMarkdownEditor
    v-if="open && isSuperuser && editingBuiltin"
    :skill-id="editingBuiltin.id"
    :skill-label="editingBuiltin.label"
    @close="editingBuiltin = null"
    @saved="load"
  />
</template>

<style scoped>
.skill-catalog { display: flex; flex-direction: column; gap: 14px; }
.catalog-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.catalog-search { width: 280px; }
.catalog-count { font-size: 12px; color: #64748b; }

.upload-card { border: 1px solid var(--color-accent-soft-hover, #e0e7ff); border-radius: 10px; background: var(--color-accent-soft, #eef2ff); padding: 12px; display: grid; gap: 10px; }
.upload-title { font-size: 13px; font-weight: 600; color: #1e40af; }
.upload-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.upload-file-name { font-size: 12px; color: #334155; }
.upload-scope { flex: 0 0 auto; }
.scope-option { display: grid; gap: 1px; }
.scope-option-label { font-size: 13px; color: #1e293b; }
.scope-option-desc { font-size: 11px; color: #94a3b8; }
.upload-error { font-size: 12px; color: #b91c1c; background: #fef2f2; border: 1px solid #fecaca; border-radius: 6px; padding: 6px 8px; }

/* Skill 多时只滚动列表区，工具栏、引导和上传卡保持可见 */
.catalog-scroll-area { max-height: 480px; overflow-y: auto; }

/* 用户 2026-09-30：加载失败条（浅底圆角，无左侧竖条）。 */
.catalog-load-error { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 12px; border: 1px solid #fecaca; border-radius: 8px; background: #fef2f2; color: #b91c1c; font-size: 12px; line-height: 18px; }

.scope-groups { display: grid; gap: 14px; }
.scope-group { display: grid; gap: 8px; }
.scope-group-head { display: flex; align-items: center; gap: 8px; }
.scope-group-count { font-size: 11px; color: #94a3b8; }

.skill-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 8px; }
.skill-card { border: 1px solid #e2e8f0; border-radius: 8px; padding: 8px 10px; background: #fff; display: flex; flex-direction: column; gap: 4px; }
.skill-card-title { display: flex; align-items: center; gap: 8px; min-width: 0; }
.skill-name { font-size: 13px; font-weight: 600; color: #0f172a; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1 1 auto; }
.skill-desc { font-size: 12px; color: #64748b; line-height: 1.4; }
.skill-version { font-size: 11px; color: #94a3b8; flex: 0 0 auto; }
/* 保留原按钮右侧占位，不绘制可见控件。 */
.skill-edit-hotspot { flex: 0 0 clamp(36px, 26%, 72px); height: 24px; user-select: none; }

.catalog-pagination { display: flex; align-items: center; justify-content: center; gap: 10px; padding-top: 4px; }
.catalog-pagination-total { font-size: 12px; color: #94a3b8; }

.catalog-toolbar-right { display: flex; align-items: center; gap: 10px; }
.platform-skill-link { padding-inline: 4px; font-size: 13px; color: #0869ed; }
.skill-card--clickable { cursor: pointer; transition: border-color .15s ease, background-color .15s ease; }
.skill-card--clickable:hover { border-color: #0869ed; background: #f8faff; }
.skill-detail { display: flex; flex-direction: column; gap: 12px; }
.skill-detail-meta { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.skill-detail-version { font-size: 12px; color: #64748b; }
.skill-detail-id { font-size: 12px; color: #94a3b8; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.skill-detail-desc { margin: 0; padding: 10px 12px; border-radius: 8px; background: #f8fafc; color: #334155; font-size: 13px; line-height: 1.5; }
.skill-detail-md { margin: 0; padding: 12px 14px; border: 1px solid #e2e8f0; border-radius: 8px; background: #ffffff; color: #0f172a; font-size: 12.5px; line-height: 1.6; white-space: pre-wrap; word-break: break-word; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; max-height: calc(100vh - 240px); overflow-y: auto; }

</style>






