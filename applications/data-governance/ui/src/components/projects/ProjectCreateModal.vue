<script setup>
import { computed, markRaw, nextTick, reactive, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import {
  AppstoreOutlined,
  CheckOutlined,
  CloseOutlined,
  FolderOpenOutlined,
  PlusOutlined,
} from '@ant-design/icons-vue'
import { useProjectStore } from '@/stores/project'
import api from '@/api'
import { t } from '@/i18n'

const open = defineModel('open', { type: Boolean, default: false })
const emit = defineEmits(['created'])

const projectStore = useProjectStore()
const creating = ref(false)
const selectedTemplate = ref(null)
const projectTemplates = ref([])
const projectTemplatesLoading = ref(false)
const templatesLoaded = ref(false)
// 用户 2026-09-30：本次加载是否失败（用于给出"重试"入口，并与"真的没有模板"区分）。
const templatesFailed = ref(false)
const projectForm = reactive({ name: '', description: '' })
const nameInput = ref(null)
// 用户 2026-10-10：左栏支持按「行业名 / 关键字（说明、标识、标签）」检索。
const industrySearch = ref('')

/** 空白项目 = 「不选行业模板」这一档。 */
const blankProjectTemplate = {
  id: 'blank',
  name: t('空白项目'),
  summary: t('不预置对象与关系，从零开始'),
  tags: [t('完全自定义')],
  bgColor: '#f1f5f9',
  icon: markRaw(PlusOutlined),
  namePlaceholder: t('我的数据治理项目'),
  formDescription: '',
  data: null,
}

function getIndustryTemplateColor(index) {
  const colors = ['#fef3c7', '#dbeafe', '#d1fae5', '#fee2e2', '#ede9fe', '#fce7f3', '#e0f2fe']
  return colors[index % colors.length]
}

/** 左栏列表：空白项目永远排第一（默认选中 = 不选行业模板）。 */
const templateOptions = ref([])

function buildTemplateOptions() {
  templateOptions.value = [blankProjectTemplate, ...projectTemplates.value]
}

const filteredTemplateOptions = computed(() => {
  const query = industrySearch.value.trim().toLowerCase()
  if (!query) return templateOptions.value
  return templateOptions.value.filter((tpl) => {
    const haystack = [tpl.name, tpl.summary, tpl.id, ...(tpl.tags || [])]
      .filter(Boolean)
      .join(' ')
      .toLowerCase()
    return haystack.includes(query)
  })
})

// ── 第三栏：所选行业模型的动态预览 ──────────────────────────────
// 用户 2026-10-10：**不选模板（空白项目）时不显示预览栏**——没有模型可预览，
// 弹框回到「左选模板 / 右填信息」两栏；选中行业模板后才展开第三栏。
const showPreviewPane = computed(() => Boolean(
  selectedTemplate.value
  && selectedTemplate.value.id !== 'blank'
  && selectedTemplate.value.data,
))

const previewCache = new Map()
const previewModel = ref(null)
const previewLoading = ref(false)
const previewFailed = ref(false)
let previewRequestVersion = 0

const previewStats = computed(() => {
  const model = previewModel.value
  const objects = Array.isArray(model?.objects) ? model.objects : []
  return {
    objects: objects.length,
    properties: objects.reduce((sum, item) => sum + ((item?.properties || []).length), 0),
    relationships: Array.isArray(model?.relationships) ? model.relationships.length : 0,
    domains: Array.isArray(model?.domains) ? model.domains.length : 0,
  }
})

const previewObjects = computed(() => {
  const objects = Array.isArray(previewModel.value?.objects) ? previewModel.value.objects : []
  return objects.map((item, index) => ({
    key: item?.id ?? `${item?.class_name || 'object'}-${index}`,
    alias: item?.class_alias || item?.class_name || t('未命名对象'),
    className: item?.class_name || '',
    domain: displayDomainName(item?.domain_name),
    propertyCount: (item?.properties || []).length,
  }))
})

/** 模型库里不少模板把业务域存成 `domain_0` / `domain_sap_asset` 这类内部占位名，
 *  直接展示会给用户看内部标识——这类值一律不显示（有真实中文域名的才显示）。 */
function displayDomainName(value) {
  const name = String(value || '').trim()
  if (!name) return ''
  return /^domain[_-]?[0-9a-z_]*$/i.test(name) ? '' : name
}

async function loadPreview(tpl) {
  const version = (previewRequestVersion += 1)
  previewFailed.value = false

  if (!tpl || tpl.id === 'blank' || !tpl.data) {
    previewModel.value = null
    previewLoading.value = false
    return
  }
  const cached = previewCache.get(tpl.data)
  if (cached) {
    previewModel.value = cached
    previewLoading.value = false
    return
  }
  previewModel.value = null
  previewLoading.value = true
  try {
    const res = await api.modelLibrary.getGraph(tpl.data)
    if (version !== previewRequestVersion) return
    previewCache.set(tpl.data, res)
    previewModel.value = res
  } catch {
    if (version !== previewRequestVersion) return
    previewFailed.value = true
  } finally {
    if (version === previewRequestVersion) previewLoading.value = false
  }
}

function resetForm() {
  industrySearch.value = ''
  projectForm.name = ''
  projectForm.description = ''
  buildTemplateOptions()
  selectedTemplate.value = blankProjectTemplate
  void loadPreview(blankProjectTemplate)
}

function closeModal() {
  if (!creating.value) open.value = false
}

function selectTemplate(tpl) {
  selectedTemplate.value = tpl
}

async function loadProjectTemplates() {
  projectTemplatesLoading.value = true
  templatesFailed.value = false
  try {
    const res = await api.modelLibrary.listIndustries()
    const industries = Array.isArray(res) ? res : []
    projectTemplates.value = industries.map((item, index) => ({
      id: `industry_${item.id}`,
      name: item.name,
      summary: item.description || t('初始化可编辑本体草稿，包含预置对象、属性和关系'),
      tags: [t('行业模板'), t('可编辑草稿')],
      bgColor: getIndustryTemplateColor(index),
      icon: markRaw(AppstoreOutlined),
      namePlaceholder: t('{0}数据治理', [item.name]),
      formDescription: item.description || t('{0}行业模板将作为本体草稿起点，后续可结合业务知识继续完善。', [item.name]),
      data: item.id,
    }))
    // 用户 2026-09-30：**只有成功才标记"已加载"**。
    templatesLoaded.value = true
  } catch {
    // 用户 2026-09-30（BUG 修复）：原来在 finally 里无条件 `templatesLoaded = true`，
    // 于是**一次失败（超时/502/网络抖动）就被永久缓存成空列表**，之后每次打开弹窗都不再重试
    // —— 这正是用户反馈"行业模板总是加载不出来"的根因（接口实测本身是 200、约 320ms，很快）。
    // 现在失败时保持 templatesLoaded=false 并置 templatesFailed，下次打开弹窗会**自动重试**，
    // 界面上也给出"加载失败 + 重试"的明确入口。
    projectTemplates.value = []
    templatesFailed.value = true
  } finally {
    projectTemplatesLoading.value = false
    buildTemplateOptions()
    // 失败/空时列表里只剩"空白项目"，保证默认选中项仍然有效。
    if (!templateOptions.value.some(tpl => tpl.id === selectedTemplate.value?.id)) {
      selectedTemplate.value = blankProjectTemplate
      void loadPreview(blankProjectTemplate)
    }
  }
}

async function handleCreateProject() {
  const projectName = projectForm.name.trim().replace(/\s+/g, ' ')
  if (!projectName) {
    message.warning(t('请输入项目名称'))
    return
  }

  const duplicatedProject = projectStore.projects.some(project => (
    String(project.name || '').trim().toLowerCase() === projectName.toLowerCase()
    && project.status !== 'deleted'
  ))
  if (duplicatedProject) {
    message.warning(t('项目名称「{0}」已存在，请换一个名称', [projectName]))
    return
  }

  creating.value = true
  try {
    const payload = {
      name: projectName,
      description: projectForm.description.trim(),
      work_dir: `./projects/${projectName.replace(/\s+/g, '_')}`,
      industry_template_id: selectedTemplate.value?.data || null,
    }
    const savedProject = await projectStore.createProject(payload)
    open.value = false
    message.success(t('项目创建成功'))
    emit('created', savedProject)
  } catch (err) {
    message.error(err?.message || err?.response?.data?.detail || t('项目创建失败'))
  } finally {
    creating.value = false
  }
}

// 右栏预览跟随左栏选择动态刷新（同一模板重复选中不重复请求：loadPreview 内部有缓存与版本号）。
watch(selectedTemplate, (tpl) => {
  void loadPreview(tpl)
})

watch(open, (isOpen) => {
  if (!isOpen) return
  resetForm()
  if (!templatesLoaded.value && !projectTemplatesLoading.value) {
    void loadProjectTemplates()
  }
  void nextTick(() => nameInput.value?.focus())
})
</script>

<template>
  <teleport to="body">
    <div
      v-if="open"
      class="project-create-overlay"
      @click.self="closeModal"
    >
      <!-- 用户 2026-10-10：**单屏三栏**。原「先选模板 → 再填信息」两步向导在透传模式下线后
           第二步只剩两个输入框，显得很空；改为：
             左栏 = 行业模板检索 + 选择（可"不选"= 空白项目）；
             中栏 = 所选行业模型的动态预览（对象/属性/关系）——由左栏选择驱动，必须相邻；
             右栏 = 项目信息表单（与右下角「创建项目」按钮同侧）。
           一屏完成，不再有上一步/下一步。 -->
      <div
        class="project-create-modal"
        :class="{ 'project-create-modal--with-preview': showPreviewPane }"
        role="dialog"
        aria-modal="true"
        :aria-label="$t('新建项目')"
      >
        <div class="project-create-header">
          <h3>{{ $t('新建项目') }}</h3>
          <button
            type="button"
            class="project-create-close"
            :aria-label="$t('关闭')"
            @click="closeModal"
          >
            <CloseOutlined />
          </button>
        </div>

        <div
          class="project-create-body"
          :class="{ 'project-create-body--with-preview': showPreviewPane }"
        >
          <!-- 左栏：行业模板（可选，可检索） -->
          <section class="template-pane">
            <div class="pane-head">
              <strong>{{ $t('行业模板') }}</strong>
              <span>{{ $t('可选，作为本体草稿起点') }}</span>
            </div>

            <label class="template-search">
              <svg
                width="13"
                height="13"
                viewBox="0 0 16 16"
                fill="none"
                stroke="currentColor"
                stroke-width="1.6"
                aria-hidden="true"
              >
                <circle cx="7" cy="7" r="4.2" />
                <path d="M10.2 10.2L14 14" stroke-linecap="round" />
              </svg>
              <input
                v-model="industrySearch"
                type="search"
                :placeholder="$t('搜索行业或关键字')"
                :aria-label="$t('搜索行业或关键字')"
              >
            </label>

            <div
              v-if="projectTemplatesLoading"
              class="template-loading"
            > {{ $t('正在加载行业模板...') }} </div>

            <template v-else>
              <div
                v-if="templatesFailed"
                class="template-notice"
              >
                <span>{{ $t('行业模板加载失败') }}</span>
                <button
                  type="button"
                  class="template-retry"
                  :disabled="projectTemplatesLoading"
                  @click="loadProjectTemplates"
                > {{ $t('重新加载行业模板') }} </button>
              </div>
              <div
                v-else-if="projectTemplates.length === 0"
                class="template-notice"
              >
                <span>{{ $t('暂无行业模板可用') }}</span>
              </div>

              <div
                v-if="filteredTemplateOptions.length"
                class="template-list"
                role="radiogroup"
                :aria-label="$t('行业模板')"
              >
                <button
                  v-for="tpl in filteredTemplateOptions"
                  :key="tpl.id"
                  type="button"
                  class="template-card"
                  role="radio"
                  :aria-checked="selectedTemplate?.id === tpl.id"
                  :class="{ selected: selectedTemplate?.id === tpl.id }"
                  @click="selectTemplate(tpl)"
                >
                  <span
                    class="template-icon"
                    :style="{ background: tpl.bgColor }"
                  >
                    <component :is="tpl.icon" />
                  </span>
                  <span class="template-info">
                    <strong>{{ tpl.name }}</strong>
                    <span class="template-description">{{ tpl.summary }}</span>
                  </span>
                  <span
                    v-if="selectedTemplate?.id === tpl.id"
                    class="template-check"
                  >
                    <CheckOutlined />
                  </span>
                </button>
              </div>
              <div
                v-else
                class="template-no-match"
              >
                <FolderOpenOutlined class="template-no-match-icon" />
                <span>{{ $t('没有匹配的行业模板') }}</span>
              </div>
            </template>
          </section>

          <!-- 中栏：所选行业模型预览。**只在选中行业模板时出现**（用户 2026-10-10：
               不选模板 = 没有模型可预览，这一栏整栏不显示，弹框回到两栏）。
               预览由左栏选择驱动，必须与选择**相邻**；放在最右会隔着表单栏，看着割裂。 -->
          <section
            v-if="showPreviewPane"
            class="preview-pane"
          >
            <div class="pane-head">
              <strong>{{ $t('行业模型预览') }}</strong>
              <span>{{ selectedTemplate?.name }}</span>
            </div>

            <div
              v-if="previewLoading"
              class="preview-state"
            > {{ $t('正在加载行业模型...') }} </div>

            <div
              v-else-if="previewFailed"
              class="preview-state"
            >
              <span>{{ $t('行业模型加载失败') }}</span>
              <button
                type="button"
                class="template-retry"
                @click="loadPreview(selectedTemplate)"
              > {{ $t('重试') }} </button>
            </div>

            <template v-else>
              <div class="preview-stats">
                <span>{{ $t('对象') }}<strong>{{ previewStats.objects }}</strong></span>
                <span>{{ $t('属性') }}<strong>{{ previewStats.properties }}</strong></span>
                <span>{{ $t('关系') }}<strong>{{ previewStats.relationships }}</strong></span>
              </div>
              <div
                v-if="previewObjects.length"
                class="preview-list"
              >
                <div
                  v-for="obj in previewObjects"
                  :key="obj.key"
                  class="preview-object"
                >
                  <span class="preview-object-main">
                    <strong>{{ obj.alias }}</strong>
                    <small v-if="obj.domain">{{ obj.domain }}</small>
                  </span>
                  <span class="preview-object-count">{{ obj.propertyCount }} {{ $t('属性') }}</span>
                </div>
              </div>
              <div
                v-else
                class="preview-state"
              >
                <span>{{ $t('该行业暂无对象定义') }}</span>
              </div>
            </template>
          </section>

          <!-- 右栏：项目信息（放最右 = 填写与右下角「创建项目」按钮同侧，动线顺） -->
          <section class="form-pane">
            <div class="pane-head">
              <strong>{{ $t('配置项目信息') }}</strong>
            </div>

            <div class="project-form-group">
              <label for="new-project-name">{{ $t('项目名称') }} <span>*</span></label>
              <input
                id="new-project-name"
                ref="nameInput"
                v-model="projectForm.name"
                class="project-form-input"
                :placeholder="selectedTemplate?.namePlaceholder || $t('输入项目名称')"
                @keyup.enter="handleCreateProject"
              >
            </div>
            <div class="project-form-group project-form-group--grow">
              <label for="new-project-description">{{ $t('项目描述') }}</label>
              <textarea
                id="new-project-description"
                v-model="projectForm.description"
                class="project-form-input project-form-textarea"
                :placeholder="selectedTemplate?.formDescription || $t('简要描述项目目标')"
              />
            </div>

            <div class="form-note">
              <span>{{ $t('行业模板只作为起点，之后仍可自由调整对象、属性与关系。') }}</span>
              <span>{{ $t('项目创建后，您将自动成为项目所有者。') }}</span>
            </div>
          </section>
        </div>

        <div class="project-create-footer">
          <button
            type="button"
            class="project-create-secondary"
            :disabled="creating"
            @click="closeModal"
          > {{ $t('取消') }} </button>
          <button
            type="button"
            class="project-create-primary"
            :disabled="!projectForm.name.trim() || creating"
            @click="handleCreateProject"
          >
            {{ creating ? $t('创建中...') : $t('创建项目') }}
          </button>
        </div>
      </div>
    </div>
  </teleport>
</template>

<style scoped>
.project-create-overlay {
  position: fixed;
  inset: 0;
  z-index: 1400;
  display: grid;
  place-items: center;
  padding: 24px;
  background: rgba(15, 23, 42, 0.42);
}

.project-create-modal {
  /* 默认两栏（左 320 / 右表单自适应）：不选模板时没有模型可预览，不占第三栏。
     选中行业模板后由 --with-preview 展开到三栏（左 320 / 中 440 / 右 420）。 */
  width: min(760px, 100%);
  transition: width 180ms ease;
  /* 高度跟随内容（各栏自定义上限），不预留大块空白。 */
  height: auto;
  max-height: min(84vh, 680px);
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid rgba(226, 232, 240, 0.9);
  border-radius: 12px;
  background: #fff;
  box-shadow: 0 24px 64px rgba(15, 23, 42, 0.2);
}

.project-create-modal--with-preview {
  width: min(1180px, 100%);
}

.project-create-header,
.project-create-footer {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
}

.project-create-header {
  justify-content: space-between;
  min-height: 58px;
  padding: 0 20px 0 24px;
  border-bottom: 1px solid #f1f5f9;
}

.project-create-header h3 {
  margin: 0;
  color: #0f172a;
  font-size: 17px;
  font-weight: 600;
}

.project-create-close {
  width: 32px;
  height: 32px;
  display: grid;
  place-items: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #94a3b8;
  cursor: pointer;
}

.project-create-close:hover {
  background: #f1f5f9;
  color: #475569;
}

/* 栏与栏只用**背景色差异**区分，不加任何竖向分隔线/竖条。
   两栏：左=模板检索/列表（浅底）/ 右=表单（白底）。
   三栏（--with-preview）：左=模板 / 中=模型预览（与选择相邻）/ 右=表单。
   列宽：左 320（模板名 + 两行说明）/ 中 440（对象名 + 属性数）/ 右 420（表单）。 */
.project-create-body {
  flex: 1 1 auto;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 320px) minmax(0, 1fr);
  align-items: stretch;
}

.project-create-body--with-preview {
  grid-template-columns: minmax(0, 320px) minmax(0, 1fr) minmax(0, 420px);
}

.template-pane,
.form-pane,
.preview-pane {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding: 18px 18px;
}

.template-pane,
.preview-pane {
  background: #f8fafc;
}

.template-pane {
  gap: 10px;
  overflow: hidden;
}

.form-pane {
  gap: 2px;
  overflow-y: auto;
}

.preview-pane {
  gap: 10px;
  overflow: hidden;
}

.pane-head {
  flex: 0 0 auto;
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
}

.pane-head strong {
  flex: 0 0 auto;
  color: #0f172a;
  font-size: 14px;
  font-weight: 600;
}

.pane-head span {
  min-width: 0;
  overflow: hidden;
  color: #94a3b8;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.template-search {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 0 10px;
  height: 32px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  color: #94a3b8;
}

.template-search input {
  min-width: 0;
  flex: 1;
  border: 0;
  outline: none;
  background: transparent;
  color: #1e293b;
  font: inherit;
  font-size: 13px;
}

.template-search:focus-within {
  border-color: #818cf8;
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.12);
}

.template-list {
  min-height: 0;
  flex: 1 1 auto;
  max-height: 340px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  overflow-y: auto;
  padding-right: 2px;
}

.template-card {
  min-width: 0;
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 11px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  color: inherit;
  cursor: pointer;
  text-align: left;
  transition: border-color 0.15s ease, background 0.15s ease;
}

.template-card:hover,
.template-card.selected {
  border-color: #818cf8;
  background: #fff;
}

.template-card.selected {
  box-shadow: 0 0 0 1px #818cf8 inset;
}

.template-icon {
  width: 36px;
  height: 36px;
  flex: 0 0 36px;
  display: grid;
  place-items: center;
  border-radius: 8px;
  color: #475569;
  font-size: 17px;
}

.template-info {
  min-width: 0;
  flex: 1;
  display: grid;
  gap: 3px;
}

.template-info strong {
  color: #1e293b;
  font-size: 13px;
  font-weight: 600;
}

.template-description {
  display: -webkit-box;
  overflow: hidden;
  color: #64748b;
  font-size: 12px;
  line-height: 1.45;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.template-check {
  width: 19px;
  height: 19px;
  flex: 0 0 19px;
  display: grid;
  place-items: center;
  border-radius: 50%;
  background: #4f46e5;
  color: #fff;
  font-size: 11px;
}

.template-loading {
  padding: 28px 0;
  color: #94a3b8;
  font-size: 13px;
  text-align: center;
}

.template-notice {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #fff;
  color: #64748b;
  font-size: 12px;
}

.template-no-match {
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  color: #94a3b8;
  font-size: 12px;
  text-align: center;
}

.template-no-match-icon {
  font-size: 26px;
}

.template-retry {
  flex: 0 0 auto;
  padding: 3px 9px;
  border: 1px solid #c7d2fe;
  border-radius: 6px;
  background: #fff;
  color: #4f46e5;
  font-size: 12px;
  cursor: pointer;
}

/* 右栏预览 */
.preview-stats {
  flex: 0 0 auto;
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
}

.preview-stats > span {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  padding: 7px 4px;
  border-radius: 8px;
  background: #fff;
  color: #64748b;
  font-size: 11px;
  line-height: 1.2;
}

.preview-stats strong {
  color: #1e293b;
  font-size: 15px;
  font-weight: 600;
}

.preview-list {
  min-height: 0;
  flex: 1 1 auto;
  max-height: 340px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  overflow-y: auto;
  padding-right: 2px;
}

.preview-object {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #fff;
}

.preview-object-main {
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: 6px;
}

.preview-object-main strong {
  overflow: hidden;
  color: #1e293b;
  font-size: 13px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.preview-object-main small {
  flex: 0 0 auto;
  padding: 1px 6px;
  border-radius: 4px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 11px;
}

.preview-object-count {
  flex: 0 0 auto;
  color: #94a3b8;
  font-size: 11px;
}

.preview-state {
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 16px 8px;
  color: #94a3b8;
  font-size: 12px;
  line-height: 1.6;
  text-align: center;
}

.preview-state-icon {
  font-size: 26px;
}

/* 中栏表单 */
.project-form-group {
  margin-bottom: 14px;
}

/* 描述框吃满中栏剩余高度（用户 2026-10-10：中栏下方不该留一大片空白）。
   拖动改高度已关闭——它由布局决定，不靠手拖。 */
.project-form-group--grow {
  flex: 1 1 auto;
  min-height: 96px;
  display: flex;
  flex-direction: column;
  margin-bottom: 14px;
}

.project-form-group--grow .project-form-textarea {
  flex: 1 1 auto;
  min-height: 96px;
  resize: none;
}

.project-form-group > label {
  display: block;
  margin-bottom: 6px;
  color: #475569;
  font-size: 13px;
  font-weight: 500;
}

.project-form-group > label span {
  color: #ef4444;
}

.project-form-input {
  width: 100%;
  padding: 9px 11px;
  border: 1px solid #d1d5db;
  border-radius: 6px;
  box-sizing: border-box;
  color: #1e293b;
  font: inherit;
  font-size: 14px;
}

.project-form-input:focus {
  border-color: #6366f1;
  outline: 2px solid rgba(99, 102, 241, 0.1);
}

.project-form-textarea {
  resize: vertical;
}

.form-note {
  display: grid;
  gap: 4px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #f8fafc;
  color: #64748b;
  font-size: 12px;
  line-height: 1.6;
}

.project-create-footer {
  justify-content: flex-end;
  gap: 8px;
  padding: 12px 24px 18px;
  border-top: 1px solid #f1f5f9;
}

.project-create-primary,
.project-create-secondary {
  min-width: 88px;
  height: 36px;
  padding: 0 16px;
  border-radius: 6px;
  font-size: 14px;
  cursor: pointer;
}

.project-create-primary {
  border: 1px solid #4f46e5;
  background: #4f46e5;
  color: #fff;
}

.project-create-primary:hover:not(:disabled) {
  border-color: #4338ca;
  background: #4338ca;
}

.project-create-primary:disabled,
.project-create-secondary:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}

.project-create-secondary {
  border: 1px solid #dbe2ea;
  background: #fff;
  color: #475569;
}

.project-create-secondary:hover:not(:disabled) {
  border-color: #aeb9c8;
  background: #f8fafc;
}

/* 窄屏：三栏依次叠成一栏（列表/预览各自限高滚动），保证表单永远可见。 */
@media (max-width: 1080px) {
  .project-create-overlay {
    padding: 12px;
  }

  .project-create-modal {
    max-height: calc(100vh - 24px);
  }

  .project-create-body {
    grid-template-columns: minmax(0, 1fr);
    overflow-y: auto;
  }

  .template-pane {
    max-height: 300px;
  }

  .preview-pane {
    max-height: 300px;
  }

  .project-create-header {
    padding-left: 18px;
  }

  .project-create-footer {
    padding: 12px 18px 16px;
  }
}
</style>
