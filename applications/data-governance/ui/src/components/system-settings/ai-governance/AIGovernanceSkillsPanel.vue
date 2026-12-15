<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { message } from 'ant-design-vue'
import { skills as skillsApi } from '@/api'
import { useAuthzStore } from '@/stores/authz'
import { t } from '@/i18n'

const authzStore = useAuthzStore()
const isSuperuser = computed(() => authzStore.isSuperuser)

// Skill 修改权限（与后端 _assert_skill_mutable 保持一致）：
// builtin=只读；system_published=仅超管；project_published/user_published=成员/本人可改删。
function canModify(skill: any) {
  const scope = String(skill.source_scope || skill.dimension || '').toLowerCase()
  if (scope === 'builtin') return false
  if (scope === 'system_published') return isSuperuser.value
  return true
}

const skillCategoryMap: Record<string, string> = {
  knowledge_extraction: t('知识工程'),
  ontology_modeling: t('本体建模'), mapping_rule_design: t('数据映射'),
  data_quality_assessment: t('质量评估'),
}

const loading = ref(false)
const skills = ref<any[]>([])
const selectedSkill = ref<any>(null)
const fileTree = ref<any[]>([])
const selectedFile = ref<any>(null)
const fileLoading = ref(false)
const fileContent = ref('')
const skillMarkdownContent = ref('')

// 编辑器双 Tab
const editorTab = ref<'body' | 'governance'>('body')

// 创建/编辑弹窗
const dlgVisible = ref(false)
const dlgMode = ref<'create'|'edit'>('create')
const dlgLoading = ref(false)
const dlgForm = ref({ name: '', skill_id: '', description: '', system_prompt: '', category: 'general', is_package: false })
const editSkillId = ref('')

// 导入弹窗
const importVisible = ref(false); const importing = ref(false)
const importFile = ref<File|null>(null); const importResult = ref<any>(null)

const packageFileFolders = ['references', 'templates', 'scripts', 'assets', 'subagents']
const packageFileFolderLabel = 'references/、templates/、scripts/、assets/、subagents/'

const categoryLabel: Record<string, string> = {
  general: t('通用'), data_access: t('数据接入'), knowledge: t('知识工程'),
  ontology: t('本体建模'), mapping: t('数据映射'), quality: t('质量评估'), sync: t('数据同步'),
}

async function load() {
  loading.value = true
  try {
    const res = await skillsApi.list()
    const list = res?.skills || res?.data?.skills || []
    skills.value = list.map((s: any) => ({
      ...s,
      label: s.display_name || s.name || s.skill_id,
      category: skillCategoryMap[s.skill_id] || s.category || s.config?.category || '其他',
      key: s.skill_id,
      isScaffolded: !!s.config?.is_scaffolded,
    }))
  } catch (_: any) { message.error(t('加载失败')) } finally { loading.value = false }
}

function supportEntries(record: any, key: 'platform_support' | 'workbench_support') {
  const value = record?.[key] || record?.config?.[key] || {}
  return Object.entries(value).map(([name, status]) => ({ name, status }))
}

function normalizeStringList(value: any) {
  if (!value) return []
  if (Array.isArray(value)) return value.filter(Boolean).map((item) => String(item))
  if (typeof value === 'string') return value ? [value] : []
  return []
}

// 治理清单：从 manifest 视角展示（工具授权已解耦，这里只列 subagents 只读域与刷新事件）
function governanceGroups(record: any) {
  const config = record?.config || {}
  const subagents = Array.isArray(config.subagents) ? config.subagents : []
  const refreshEvents = normalizeStringList(config.business_refresh_events)
  const ruleRefs = normalizeStringList(record?.rule_refs || record?.rule_domains || config?.rule_refs)
  return [
    { label: t('入口动作'), items: normalizeStringList(record?.entry_actions), render: 'chip' },
    { label: t('刷新事件'), items: refreshEvents, render: 'chip' },
    { label: t('规则域'), items: ruleRefs, render: 'chip' },
    {
      label: t('子代理'),
      items: subagents.map((s: any) => t('{0}（只读工具 {1} 个）', [s.name, (s.tool_refs || []).length])),
      render: 'chip',
    },
  ].filter((group) => group.items.length)
}

function unwrapData(res: any) {
  return res?.data?.data || res?.data || res || {}
}

async function getSkillFileTree(skill: any) {
  const skillId = skill.skill_id
  const tree = [
    { key: 'SKILL.md', title: 'SKILL.md', path: 'SKILL.md', kind: 'file' },
    ...packageFileFolders.map((folder) => ({
      key: folder, title: `${folder}/`, path: folder, kind: 'folder', children: [] as any[],
    })),
  ]
  try {
    const fileRes = unwrapData(await skillsApi.getFiles(skillId))
    const files = Array.isArray(fileRes) ? fileRes : (fileRes.files || [])
    const folders = new Map(tree.filter((node: any) => node.kind === 'folder').map((node: any) => [node.key, node]))
    for (const file of files) {
      const path = String(file?.path || file?.file_path || file?.name || '').replace(/\\/g, '/')
      if (!path || path === 'SKILL.md') continue
      const [folder, ...rest] = path.split('/')
      if (!packageFileFolders.includes(folder) || !rest.length) continue
      const folderNode = folders.get(folder)
      folderNode?.children.push({ key: path, title: rest.join('/'), path, kind: 'file', size: file?.size })
    }
    tree.forEach((node: any) => {
      if (node.children?.length) node.children.sort((a: any, b: any) => a.title.localeCompare(b.title))
    })
  } catch { /* keep standard package folders */ }
  fileTree.value = tree
  return tree
}

async function getSkillFileContent(node: any) {
  if (!selectedSkill.value || !node || node.kind === 'folder') return
  fileLoading.value = true
  selectedFile.value = node
  try {
    const res = await skillsApi.getFileContent(selectedSkill.value.skill_id, node.path)
    fileContent.value = unwrapData(res).content || ''
  } catch (e: any) {
    fileContent.value = ''
    message.error(e?.response?.data?.message || t('文件加载失败'))
  } finally {
    fileLoading.value = false
  }
}

function openCreate() {
  dlgMode.value = 'create'; editSkillId.value = ''
  selectedSkill.value = null; selectedFile.value = null
  fileTree.value = []; fileContent.value = ''; skillMarkdownContent.value = ''
  editorTab.value = 'body'
  dlgForm.value = { name: '', skill_id: '', description: '', system_prompt: '', category: 'general', is_package: false }
  dlgVisible.value = true
}

async function openEdit(skill: any) {
  dlgMode.value = 'edit'; editSkillId.value = skill.skill_id
  selectedSkill.value = skill; fileContent.value = ''; selectedFile.value = null
  editorTab.value = 'body'
  await getSkillFileTree(skill)
  dlgForm.value = { name: skill.label, skill_id: skill.skill_id, description: skill.description || '',
    system_prompt: '', category: skill.category, is_package: !!skill.isScaffolded }
  dlgVisible.value = true; dlgLoading.value = true
  try {
    const res = await skillsApi.getContent(skill.skill_id)
    const content = res?.data?.content || res?.content || ''
    skillMarkdownContent.value = content
    fileContent.value = content
    if (content) {
      const m = content.match(/^---\s*\n.*?\n---\s*\n(.*)/s)
      dlgForm.value.system_prompt = m ? m[1].trim() : content.trim()
    } else {
      dlgForm.value.system_prompt = skill.description || ''
    }
  } catch { /* keep empty */ }
  finally { dlgLoading.value = false }
}

async function submitDlg() {
  if (!dlgForm.value.name || !dlgForm.value.description) { message.warning(t('请填写名称和描述')); return }
  dlgLoading.value = true
  try {
    if (dlgMode.value === 'create') {
      if (!dlgForm.value.skill_id) { message.warning(t('请填写标识')); dlgLoading.value = false; return }
      await skillsApi.create(dlgForm.value)
    } else {
      const existing = skillMarkdownContent.value || ''
      const nextContent = existing.match(/^---\s*\n.*?\n---\s*\n/s)
        ? existing.replace(/^---\s*\n(.*?)\n---\s*\n[\s\S]*$/s, (_all, frontmatter) => `---\n${frontmatter}\n---\n\n${dlgForm.value.system_prompt.trim()}\n`)
        : dlgForm.value.system_prompt.trim()
      await skillsApi.updateFile(editSkillId.value, { file_path: 'SKILL.md', content: nextContent })
    }
    message.success(dlgMode.value === 'create' ? t('创建成功') : t('已更新'))
    dlgVisible.value = false; await load()
  } catch (e: any) { message.error(e?.response?.data?.message || t('操作失败')) }
  finally { dlgLoading.value = false }
}

function openImport() { importFile.value = null; importResult.value = null; importVisible.value = true }
async function doImport() {
  if (!importFile.value) return; importing.value = true
  try {
    const r = await skillsApi.importSkill(importFile.value)
    importResult.value = r; message.success(r?.message || t('导入成功')); await load()
  } catch (e: any) { importResult.value = { error: e?.response?.data?.message || t('导入失败') }; message.error(e?.response?.data?.message || t('导入失败')) }
  finally { importing.value = false }
}
async function deleteUser(id: string) {
  try { await skillsApi.delete(id); skills.value = skills.value.filter(s => s.skill_id !== id); message.success(t('已删除')) }
  catch (e: any) { message.error(t('删除失败')) }
}

onMounted(() => load())
</script>

<template>
  <div class="skills-panel">
    <div class="contract-banner">
      <strong>{{ $t('SKILL.md 事实源') }}</strong>
      <span>{{ $t('SKILL.md 正文只承载方法论；工具由 AI 驱动发现，.data-gov 治理清单在运行时模型视图之外。') }}</span>
    </div>

    <div class="action-bar">
      <h3 class="section-title">{{ $t('Skill 能力目录') }}</h3>
      <a-space>
        <a-button v-if="isSuperuser" type="primary" @click="openCreate">{{ $t('创建 Skill') }}</a-button>
        <a-button @click="openImport">{{ $t('上传 Skill 包') }}</a-button>
      </a-space>
    </div>

    <a-spin :spinning="loading">
      <a-empty v-if="!skills.length && !loading" :description="$t('暂无 Skill')" />
      <div v-else class="skill-list">
        <div v-for="skill in skills" :key="skill.key" class="skill-row">
          <div class="skill-row-main">
            <div class="skill-row-title">
              <span class="skill-name">{{ skill.label }}</span>
              <code class="skill-id">{{ skill.skill_id }}</code>
              <a-tag v-if="skill.category" color="blue" class="skill-cat">{{ skill.category }}</a-tag>
            </div>
            <div class="skill-desc">{{ skill.description || $t('暂无描述') }}</div>
            <div v-if="skill.entry_actions?.length" class="skill-actions">
              <span v-for="action in skill.entry_actions" :key="action" class="action-chip">{{ action }}</span>
            </div>
          </div>
          <div class="skill-row-side">
            <span class="skill-version">v{{ skill.version || '1.0.0' }}</span>
            <a-space size="small">
              <a-button v-if="canModify(skill)" type="link" size="small" @click="openEdit(skill)">{{ $t('编辑') }}</a-button>
              <a-button v-if="canModify(skill)" type="link" size="small" danger @click="deleteUser(skill.skill_id)">{{ $t('删除') }}</a-button>
            </a-space>
          </div>
        </div>
      </div>
    </a-spin>

    <!-- 创建/编辑弹窗（双 Tab：正文 / 治理清单） -->
    <a-modal
      v-model:open="dlgVisible"
      :title="dlgMode === 'create' ? $t('创建 Skill') : $t('编辑 Skill')"
      :confirm-loading="dlgLoading"
      width="1080px"
      @ok="submitDlg"
      @cancel="dlgVisible = false"
    >
      <a-tabs v-model:activeKey="editorTab">
        <a-tab-pane key="body" :tab="$t('SKILL.md 正文')">
          <a-form layout="vertical" class="skill-editor-layout">
            <aside class="skill-editor-sidebar">
              <section class="editor-card">
                <div class="editor-card-title">{{ $t('基础描述') }}</div>
                <a-form-item :label="$t('名称')" required>
                  <a-input v-model:value="dlgForm.name" :placeholder="$t('如：客户数据分析')" />
                </a-form-item>
                <a-form-item v-if="dlgMode === 'create'" :label="$t('标识')" required>
                  <a-input v-model:value="dlgForm.skill_id" :placeholder="$t('如：customer-data-analysis')" />
                </a-form-item>
                <a-form-item :label="$t('分类')">
                  <a-select v-model:value="dlgForm.category">
                    <a-select-option v-for="(label, key) in categoryLabel" :key="key" :value="key">{{ label }}</a-select-option>
                  </a-select>
                </a-form-item>
                <a-form-item :label="$t('一句话描述')" required>
                  <a-textarea v-model:value="dlgForm.description" :rows="4" :placeholder="$t('说明这个 Skill 的目标、适用场景和边界')" />
                </a-form-item>
              </section>

              <section class="editor-card">
                <div class="editor-card-title">{{ $t('包内文件') }}</div>
                <div class="file-tree">
                  <div v-if="!fileTree.length" class="file-empty">{{ $t('创建后生成 SKILL.md；上传 ZIP 可携带 \u007b0\u007d。', [packageFileFolderLabel]) }}</div>
                  <div v-for="node in fileTree" :key="node.key" class="file-node">
                    <button
                      class="file-btn"
                      :class="{ active: selectedFile?.key === node.key }"
                      :disabled="node.kind === 'folder'"
                      type="button"
                      @click="getSkillFileContent(node)"
                    >
                      {{ node.title }}
                    </button>
                    <div v-if="node.children?.length" class="file-children">
                      <button
                        v-for="child in node.children"
                        :key="child.key"
                        class="file-btn child"
                        :class="{ active: selectedFile?.key === child.key }"
                        type="button"
                        @click="getSkillFileContent(child)"
                      >
                        {{ child.title }}
                      </button>
                    </div>
                  </div>
                </div>
              </section>
            </aside>

            <section class="skill-markdown-pane">
              <div class="markdown-pane-head">
                <div>
                  <div class="pane-title">SKILL.md</div>
                  <div class="pane-subtitle">{{ $t('正文只写方法论（做什么/怎么判断/什么顺序），不要写工具调用。') }}</div>
                </div>
                <a-tag color="blue">{{ dlgMode === 'create' ? $t('新建草稿') : $t('文件编辑') }}</a-tag>
              </div>
              <a-form-item :label="$t('Markdown 内容')">
                <a-textarea
                  v-model:value="dlgForm.system_prompt"
                  class="markdown-editor"
                  :rows="20"
                  :placeholder="$t('编写 Skill 的方法论正文。建议包含：定位、何时使用/不使用、执行流程、质量红线。')"
                />
              </a-form-item>
              <a-spin :spinning="fileLoading">
                <div class="markdown-viewer">
                  <div class="viewer-title">{{ selectedFile?.title || $t('文件查看器') }}</div>
                  <pre class="file-preview">{{ fileContent || $t('从左侧选择 references/、templates/、scripts/、assets/ 下的文件查看内容。') }}</pre>
                </div>
              </a-spin>
            </section>
          </a-form>
        </a-tab-pane>

        <a-tab-pane key="governance" :tab="$t('.data-gov 治理清单')" :disabled="dlgMode === 'create'">
          <div class="governance-pane">
            <div class="governance-banner">{{ $t('治理面内容仅用于授权与门禁，运行时模型视图排除它；工具由 AI 驱动发现。') }}</div>
            <a-spin :spinning="dlgLoading">
              <div v-if="selectedSkill" class="governance-groups">
                <section v-for="group in governanceGroups(selectedSkill)" :key="group.label" class="governance-card">
                  <div class="governance-title">{{ group.label }}</div>
                  <div class="chip-row">
                    <span v-for="item in group.items" :key="item" class="gov-chip">{{ item }}</span>
                  </div>
                </section>
                <section class="governance-card">
                  <div class="governance-title">{{ $t('运行支持') }}</div>
                  <div class="support-grid">
                    <div class="support-box">
                      <div class="support-title">{{ $t('平台支持') }}</div>
                      <div v-if="supportEntries(selectedSkill, 'platform_support').length" class="support-list">
                        <span v-for="item in supportEntries(selectedSkill, 'platform_support')" :key="item.name" class="support-chip">{{ item.name }}: {{ item.status }}</span>
                      </div>
                      <div v-else class="support-empty">{{ $t('未声明') }}</div>
                    </div>
                    <div class="support-box">
                      <div class="support-title">{{ $t('AI 工作台支持') }}</div>
                      <div v-if="supportEntries(selectedSkill, 'workbench_support').length" class="support-list">
                        <span v-for="item in supportEntries(selectedSkill, 'workbench_support')" :key="item.name" class="support-chip">{{ item.name }}: {{ item.status }}</span>
                      </div>
                      <div v-else class="support-empty">{{ $t('未声明') }}</div>
                    </div>
                  </div>
                </section>
              </div>
              <div v-else class="governance-empty">{{ $t('创建后生成治理清单。') }}</div>
            </a-spin>
          </div>
        </a-tab-pane>
      </a-tabs>
    </a-modal>

    <!-- 导入弹窗 -->
    <a-modal v-model:open="importVisible" :title="$t('上传 Skill 包')" width="520px" :footer="null">
      <p style="font-size:12px;color:#64748b;margin-bottom:16px">{{ $t('支持 openclaw 格式的 SKILL.md 或 ZIP 包。系统自动识别格式、安全扫描。') }}</p>
      <a-upload-dragger
        :before-upload="(file: File) => { importFile = file; return false }"
        :show-upload-list="false"
        accept=".md,.zip"
      >
        <p style="font-size:28px;margin-bottom:4px">📄</p>
        <p style="font-size:13px;color:#374151;margin:0">{{ $t('点击或拖拽 SKILL.md / ZIP 文件') }}</p>
        <p style="font-size:11px;color:#94a3b8;margin:4px 0 0">{{ $t('支持 openclaw 格式，自动识别转换') }}</p>
      </a-upload-dragger>
      <div v-if="importFile" style="margin-top:8px;padding:10px;background:#f0fdf4;border:1px solid #bbf7d0;border-radius:8px;font-size:13px;color:#166534">📄 {{ importFile.name }} ({{ (importFile.size / 1024).toFixed(1) }} KB)</div>
      <div v-if="importResult && !importResult.error" style="margin-top:12px;padding:10px 14px;border-radius:8px;font-size:13px;line-height:1.8;background:#f0fdf4;border:1px solid #bbf7d0;color:#166534">
        <div>✅ {{ importResult.message }}</div>
        <div>{{ $t('格式: \u007b0\u007d · 安全: \u007b1\u007d', [importResult.format === 'openclaw' ? $t('openclaw (已转换)') : $t('平台原生'), importResult.scan_status === 'clean' ? $t('✅ 通过') : $t('⚠️ 警告')]) }}</div>
      </div>
      <div v-if="importResult?.error" style="margin-top:12px;padding:10px 14px;border-radius:8px;font-size:13px;background:#fef2f2;border:1px solid #fecaca;color:#991b1b">❌ {{ importResult.error }}</div>
      <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:16px">
        <a-button @click="importVisible = false">{{ $t('关闭') }}</a-button>
        <a-button v-if="importFile && !importResult?.error" type="primary" :loading="importing" @click="doImport">{{ $t('确认导入') }}</a-button>
      </div>
    </a-modal>
  </div>
</template>

<style scoped>
.skills-panel { display: flex; flex-direction: column; gap: 16px; }
.contract-banner {
  display: flex; gap: 10px; align-items: center;
  padding: 10px 12px; border: 1px solid #bfdbfe; border-radius: 8px;
  background: #eff6ff; color: #1e3a8a; font-size: 12px;
}
.contract-banner strong { color: #1d4ed8; }
.action-bar { display: flex; align-items: center; justify-content: space-between; }
.section-title { font-size: 15px; font-weight: 600; color: #0f172a; margin: 0; }

.skill-list { display: grid; gap: 1px; background: #eef2f7; border: 1px solid #e2e8f0; border-radius: 10px; overflow: hidden; }
.skill-row {
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding: 9px 12px; background: #fff;
}
.skill-row:not(:last-child) { border-bottom: 1px solid #f1f5f9; }
.skill-row:hover { background: #f8fafc; }
.skill-row-main { min-width: 0; display: grid; gap: 4px; }
.skill-row-title { display: flex; align-items: center; gap: 6px; min-width: 0; flex-wrap: wrap; }
.skill-name { font-size: 13px; font-weight: 600; color: #0f172a; }
.skill-id { font-size: 11px; color: #94a3b8; background: #f1f5f9; padding: 1px 6px; border-radius: 4px; }
.skill-cat { margin: 0; }
.skill-desc { font-size: 12px; color: #64748b; line-height: 1.5; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.skill-actions { display: flex; flex-wrap: wrap; gap: 4px; }
.action-chip { font-size: 11px; color: #1e40af; background: #eff6ff; border: 1px solid #dbeafe; border-radius: 999px; padding: 0 7px; }
.skill-row-side { flex: 0 0 auto; display: flex; align-items: center; gap: 8px; }
.skill-version { font-size: 11px; color: #94a3b8; }

/* 编辑器 */
.skill-editor-layout { display: grid; grid-template-columns: 320px minmax(0, 1fr); gap: 16px; margin-top: 4px; }
.skill-editor-sidebar { display: flex; flex-direction: column; gap: 12px; }
.editor-card { border: 1px solid #e2e8f0; border-radius: 8px; background: #f8fafc; padding: 12px; }
.editor-card-title { margin-bottom: 10px; color: #0f172a; font-size: 13px; font-weight: 600; }
.skill-markdown-pane { min-width: 0; border: 1px solid #e2e8f0; border-radius: 8px; background: #fff; padding: 14px; }
.markdown-pane-head { display: flex; justify-content: space-between; gap: 12px; margin-bottom: 12px; }
.pane-title { color: #0f172a; font-size: 14px; font-weight: 600; }
.pane-subtitle { margin-top: 2px; color: #64748b; font-size: 12px; }
.markdown-editor { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 13px; line-height: 1.7; }
.markdown-viewer { margin-top: 12px; }
.viewer-title { margin-bottom: 6px; color: #64748b; font-size: 12px; font-weight: 600; }
.file-tree { display: flex; flex-direction: column; gap: 4px; max-height: 280px; overflow: auto; }
.file-empty { color: #94a3b8; font-size: 12px; line-height: 1.6; }
.file-node { display: flex; flex-direction: column; gap: 3px; }
.file-children { display: flex; flex-direction: column; gap: 3px; padding-left: 12px; }
.file-btn {
  border: 0; background: transparent; color: #475569; text-align: left;
  font-size: 12px; padding: 4px 6px; border-radius: 4px; cursor: pointer;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.file-btn:disabled { color: #0f172a; cursor: default; font-weight: 600; }
.file-btn.child:hover, .file-btn.active { background: #dbeafe; color: #1d4ed8; }
.file-preview {
  min-height: 132px; max-height: 220px; overflow: auto; margin: 0; padding: 10px;
  border: 1px solid #e2e8f0; border-radius: 6px; background: #fff; color: #334155;
  font-size: 12px; line-height: 1.6; white-space: pre-wrap;
}

/* 治理清单 */
.governance-pane { display: flex; flex-direction: column; gap: 12px; }
.governance-banner {
  padding: 10px 12px; border: 1px solid #fde68a; border-radius: 8px;
  background: #fffbeb; color: #92400e; font-size: 12px;
}
.governance-groups { display: grid; gap: 10px; }
.governance-card { border: 1px solid #e2e8f0; border-radius: 8px; background: #f8fafc; padding: 12px; }
.governance-title { color: #0f172a; font-size: 13px; font-weight: 600; margin-bottom: 8px; }
.gov-chip { font-size: 11px; color: #334155; background: #fff; border: 1px solid #e2e8f0; border-radius: 999px; padding: 1px 8px; }
.chip-row { display: flex; flex-wrap: wrap; gap: 5px; }
.governance-empty { color: #94a3b8; font-size: 12px; padding: 20px; text-align: center; }

.support-grid { display: flex; flex-direction: column; gap: 10px; }
.support-box { min-height: 84px; padding: 10px; border: 1px solid #e2e8f0; border-radius: 8px; background: #fff; }
.support-title { font-size: 12px; font-weight: 600; color: #0f172a; margin-bottom: 8px; }
.support-list { display: flex; flex-wrap: wrap; gap: 6px; }
.support-chip { padding: 2px 7px; border: 1px solid #dbeafe; border-radius: 999px; background: #eff6ff; color: #1e40af; font-size: 11px; }
.support-empty { color: #94a3b8; font-size: 12px; }
</style>
