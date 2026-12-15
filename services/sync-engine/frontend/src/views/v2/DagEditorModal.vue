<template>
  <a-modal
    :open="open"
    width="min(1100px, calc(100vw - 24px))"
    :style="{ top: '24px' }"
    class="dag-editor-modal"
    @cancel="close"
  >
    <template #title>
      <div class="dag-modal-heading">
        <span class="dag-eyebrow">自定义流程 · 流程编排</span>
        <h3>{{ initialAsset ? '更新流程版本' : '新建流程' }}</h3>
        <p>把脚本、条件、汇总按顺序串起来；标准同步是独立完整管道，请从「概览」的数据发布进入运行。</p>
      </div>
    </template>

    <div class="dag-editor-body">
      <div class="dag-mode-switch" role="tablist" aria-label="流程创建模式">
        <button
          type="button"
          role="tab"
          :aria-selected="mode === 'quick'"
          :class="{ active: mode === 'quick' }"
          @click="switchMode('quick')"
        >
          <strong>快速创建</strong>
          <span>只跑一个脚本，两步完成</span>
        </button>
        <button
          type="button"
          role="tab"
          :aria-selected="mode === 'advanced'"
          :class="{ active: mode === 'advanced' }"
          @click="switchMode('advanced')"
        >
          <strong>高级编排</strong>
          <span>多步骤、条件、汇总</span>
        </button>
      </div>

      <div v-if="mode === 'quick'" class="dag-guide-strip dag-guide-strip--quick">
        <article>
          <b>1</b>
          <div><strong>选择一个已发布脚本</strong><span>脚本可以先由 AI 生成或手动编写</span></div>
        </article>
        <article>
          <b>2</b>
          <div><strong>命名并发布</strong><span>系统自动创建一个单节点流程</span></div>
        </article>
      </div>
      <div v-else class="dag-guide-strip">
        <article>
          <b>1</b>
          <div><strong>给流程起名</strong><span>让团队知道它是做什么的</span></div>
        </article>
        <article>
          <b>2</b>
          <div><strong>从上到下添加步骤</strong><span>每一步做一件事，后一步可以等前一步</span></div>
        </article>
        <article>
          <b>3</b>
          <div><strong>发布并校验</strong><span>先连接校验看连接，再正式运行</span></div>
        </article>
      </div>

      <p class="dag-version-note">
        版本说明：流程不选全局本体版本。每个脚本节点固定自己的脚本版本和血缘快照；后续本体变更不会改写历史运行。
      </p>
      <a-alert
        v-if="initialAsset"
        type="info"
        show-icon
        :message="autoLatestScripts ? '已自动选择同名脚本的最新版本；发布后更新当前流程，不会创建新的逻辑流程。' : '可以直接替换脚本节点的脚本版本；发布后更新当前流程版本，无需新建流程。'"
      />

      <a-form layout="vertical" class="dag-editor-form">
        <a-form-item label="流程名称" required>
          <a-input
            v-model:value="name"
            placeholder="例如：客户主数据清洗后同步到 PostgreSQL"
            :maxlength="100"
          />
          <p class="dag-field-help">建议写清“做什么 + 目标”，例如「订单清洗后写入数仓」。</p>
        </a-form-item>

        <a-form-item label="版本说明" required>
          <a-input
            v-model:value="versionNote"
            :maxlength="200"
            show-count
            placeholder="写清这次改了什么，例如：新增订单状态条件，失败时跳过汇总"
          />
          <p class="dag-field-help">发布后自动生成 v{{ nextVersionNo }}；版本说明随版本固定用于团队追溯。</p>
        </a-form-item>

        <div v-if="mode === 'advanced'" class="dag-builder-grid">
          <main class="dag-builder-main">
            <div class="dag-builder-head">
              <div>
                <strong>执行步骤</strong>
                <span>从上往下执行；有依赖的步骤会等上游完成后再开始。</span>
              </div>
              <a-tag v-if="nodes.length" color="blue">{{ nodes.length }} 个步骤</a-tag>
            </div>

            <div v-if="nodes.length" class="dag-inline-order">
              <span>执行顺序</span>
              <template v-for="(node, index) in nodes" :key="node.id">
                <b>{{ index + 1 }} {{ nodeMeta(node.kind).title }}</b>
                <i v-if="index < nodes.length - 1">→</i>
              </template>
            </div>

            <div v-if="!nodes.length" class="dag-start">
              <div class="dag-start-copy">
                <strong>先添加第一个步骤</strong>
                <span>先问自己：这一步是“跑代码”，还是“判断要不要继续 / 汇总结果”。</span>
              </div>
              <div class="dag-type-grid">
                <button
                  v-for="type in nodeTypes"
                  :key="type.key"
                  type="button"
                  class="dag-type-card"
                  :class="{ 'is-disabled': !typeAvailable(type.key) }"
                  :disabled="!typeAvailable(type.key)"
                  :title="typeUnavailableHint(type.key)"
                  @click="addNode(type.key)"
                >
                  <span :class="['dag-type-icon', `is-${type.key}`]">
                    <component :is="type.icon" />
                  </span>
                  <span class="dag-type-copy">
                    <strong>{{ type.title }}</strong>
                    <span>{{ type.description }}</span>
                    <em>{{ type.example }}</em>
                  </span>
                  <PlusOutlined class="dag-type-add" />
                </button>
              </div>
              <p v-if="!scriptOptions.length" class="dag-start-tip">
                还没有可用的脚本版本：先到「脚本」页新建并发布脚本，再回来编排流程。
              </p>
            </div>

            <div v-else class="dag-timeline">
              <article v-for="(node, index) in nodes" :key="node.id" class="dag-step">
                <div class="dag-step-marker">
                  <span>{{ index + 1 }}</span>
                  <i v-if="index < nodes.length - 1" />
                </div>

                <div class="dag-node-card">
                  <header class="dag-node-head">
                    <span :class="['dag-type-icon', `is-${node.kind}`]">
                      <component :is="nodeMeta(node.kind).icon" />
                    </span>
                    <div class="dag-node-title">
                      <div class="dag-node-title-line">
                        <strong>第 {{ index + 1 }} 步 · {{ nodeMeta(node.kind).title }}</strong>
                        <a-tag>{{ nodeMeta(node.kind).tag }}</a-tag>
                      </div>
                      <span>{{ nodeSummary(node) }}</span>
                    </div>
                    <a-button type="text" danger size="small" @click="removeNode(index)">删除</a-button>
                  </header>

                  <div class="dag-node-body">
                    <template v-if="node.kind === 'script'">
                      <a-form-item label="使用哪个脚本版本" required>
                        <a-select
                          v-model:value="node.scriptId"
                          :options="scriptOptions"
                          placeholder="选择已发布且验证通过的脚本"
                          show-search
                          option-filter-prop="label"
                        />
                        <p class="dag-field-help">脚本只使用发布时绑定的目标连接；没有脚本？先到「脚本」页新建并发布。</p>
                      </a-form-item>
                    </template>


                    <template v-else-if="node.kind === 'condition'">
                      <div class="dag-condition-note">
                        条件不满足时，依赖它的后续步骤会跳过；条件只支持“某个输出字段等于某个值”。
                      </div>
                      <div class="dag-condition-grid">
                        <a-form-item label="判断哪个上游步骤" required>
                          <a-select
                            v-model:value="node.condition.source"
                            :options="dependencyOptions(node)"
                            placeholder="选择上游步骤"
                            @change="value => ensureDepends(node, value)"
                          />
                        </a-form-item>
                        <a-form-item label="看哪个输出字段" required>
                          <a-input v-model:value="node.condition.pathText" placeholder="例如：status" />
                        </a-form-item>
                        <a-form-item label="值等于" required>
                          <a-input v-model:value="node.condition.equalsText" placeholder="例如：ok / true / 1" />
                        </a-form-item>
                      </div>
                    </template>

                    <template v-else>
                      <div class="dag-summary-note">
                        汇总步骤只收集前面步骤的结果，不执行额外逻辑；适合在流程末尾留下统一结果。
                      </div>
                    </template>

                    <a-form-item
                      v-if="node.kind !== 'condition'"
                      label="等哪些步骤先完成？"
                    >
                      <a-select
                        v-model:value="node.dependsOn"
                        mode="multiple"
                        :options="dependencyOptions(node)"
                        placeholder="可选；不选则立即开始"
                        option-filter-prop="label"
                      />
                      <p class="dag-field-help">选择同名脚本的更高版本即可直接更新当前流程，不需要另建流程。</p>
                      <p class="dag-field-help">不选 = 可以立即开始；选择 = 等这些步骤完成后再执行。默认已自动接上一步。</p>
                    </a-form-item>
                    <div v-else class="dag-auto-dependency">
                      已自动依赖条件来源步骤，无需再选。
                    </div>
                  </div>
                </div>
              </article>

              <div class="dag-add-row">
                <span>继续添加下一步</span>
                <div class="dag-add-actions">
                  <button
                    v-for="type in nodeTypes"
                    :key="type.key"
                    type="button"
                    class="dag-add-chip"
                    :class="{ 'is-disabled': !typeAvailable(type.key) }"
                    :disabled="!typeAvailable(type.key)"
                    :title="typeUnavailableHint(type.key)"
                    @click="addNode(type.key)"
                  >
                    <component :is="type.icon" />
                    {{ type.addLabel }}
                  </button>
                </div>
              </div>
            </div>
          </main>

          <aside class="dag-builder-aside">
            <section class="dag-aside-card">
              <div class="dag-aside-title">
                <strong>执行顺序预览</strong>
                <span>发布前先看一遍</span>
              </div>
              <ol v-if="nodes.length" class="dag-preview-list">
                <li v-for="(node, index) in nodes" :key="node.id">
                  <b>{{ index + 1 }}</b>
                  <span>{{ nodeSummary(node) }}</span>
                  <em>{{ nodeMeta(node.kind).title }}</em>
                </li>
              </ol>
              <p v-else class="dag-aside-empty">添加步骤后，这里会显示实际执行顺序。</p>
            </section>

            <section v-if="nodes.length" class="dag-aside-card">
              <div class="dag-aside-title">
                <strong>版本快照</strong>
                <span>发布时固定</span>
              </div>
              <div class="dag-snapshot-list">
                <div v-for="(node, index) in nodes" :key="node.id" class="dag-snapshot-row">
                  <span>第 {{ index + 1 }} 步</span>
                  <strong>{{ snapshotLabel(node) }}</strong>
                </div>
              </div>
            </section>

            <section class="dag-aside-card">
              <div class="dag-aside-title">
                <strong>发布前检查</strong>
                <span>{{ issues.length ? `${issues.length} 项待处理` : '可以发布' }}</span>
              </div>
              <div v-if="issues.length" class="dag-issue-list">
                <div v-for="issue in issues" :key="issue" class="dag-issue">
                  <CloseCircleOutlined />
                  <span>{{ issue }}</span>
                </div>
              </div>
              <div v-else class="dag-ready">
                <CheckCircleOutlined />
                <span>名称和步骤都完整，可以发布流程版本。</span>
              </div>
            </section>

            <a-alert
              type="info"
              show-icon
              message="发布后先点「校验连接」"
              description="连接校验只检查连接、执行器和流程结构，不执行用户 SQL；通过后再正式运行。"
            />
          </aside>
        </div>

        <div v-else class="dag-quick-panel">
          <a-form-item label="选择要运行的脚本" required>
            <a-select
              v-model:value="quickScriptId"
              :options="scriptOptions"
              placeholder="选择已发布且验证通过的脚本"
              show-search
              option-filter-prop="label"
            />
            <p class="dag-field-help">
              脚本可以先由 AI 生成、手动编写或上传文件；还没有脚本？先到「脚本」页新建并发布。
            </p>
          </a-form-item>

          <article v-if="quickScript" class="dag-quick-script">
            <div class="dag-quick-script-head">
              <span class="dag-type-icon is-script"><CodeOutlined /></span>
              <div>
                <strong>{{ quickScript.name || '未命名脚本' }}</strong>
                <span>版本 {{ quickScript.id.slice(0, 8) }} · {{ scriptLanguageLabel(quickScript) }}</span>
                <span v-if="quickScript.lineage_checksum">血缘快照 {{ quickScript.lineage_checksum.slice(0, 8) }}</span>
              </div>
              <a-tag :color="originMeta(quickScript.origin).color">{{ originMeta(quickScript.origin).label }}</a-tag>
            </div>
            <div class="dag-quick-preview">
              <span>发布后得到</span>
              <strong>1 个步骤：运行「{{ quickScript.name || '所选脚本' }}」</strong>
              <em>如需多步骤、条件或汇总，再切换到「高级编排」。</em>
            </div>
          </article>
          <a-alert
            v-else-if="!scriptOptions.length"
            type="warning"
            show-icon
            message="还没有可用的脚本版本"
            description="先到「脚本」页新建并发布一个脚本，再回来编排流程。"
          />
        </div>

        <a-alert
          v-if="error"
          type="error"
          show-icon
          :message="error"
          class="dag-editor-alert"
        />
      </a-form>
    </div>

    <template #footer>
      <div class="dag-modal-footer">
        <span :class="{ 'is-blocked': issues.length }">
          {{ issues.length
            ? `还有 ${issues.length} 项待补全：${issues[0]}${issues.length > 1 ? ' 等' : ''}`
            : (mode === 'quick'
                ? '快速模式会创建一个单节点流程；发布后先校验连接，再运行。'
                : '发布后会生成新的固定版本；已有运行仍绑定原版本。') }}
        </span>
        <a-space>
          <a-button @click="close">取消</a-button>
          <a-button type="primary" :loading="publishing" :disabled="!canPublish" @click="publish">
            发布流程版本
          </a-button>
        </a-space>
      </div>
    </template>
  </a-modal>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import {
  BranchesOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  CodeOutlined,
  PlusOutlined,
  ProfileOutlined,
} from '@ant-design/icons-vue'
import { scriptExecution } from '@/api'
import { unwrap } from './v2Utils.js'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: null },
  scripts: { type: Array, default: () => [] },
  initialAsset: { type: Object, default: null },
  initialScriptId: { type: String, default: '' },
  autoLatestScripts: { type: Boolean, default: false },
})
const emit = defineEmits(['update:open', 'saved'])

const name = ref('')
const versionNote = ref('')
const versionGroup = ref('')
const nextVersionNo = computed(() => {
  const current = Number(props.initialAsset?.payload?.version_no || 0)
  return current > 0 ? current + 1 : 1
})
const nodes = ref([])
const mode = ref('quick')
const quickScriptId = ref('')
const error = ref('')
const publishing = ref(false)

const nodeTypes = [
  {
    key: 'script',
    title: '脚本',
    tag: '自定义代码',
    addLabel: '脚本',
    description: '运行一段自定义代码，做标准规则表达不了的转换、清洗或外部调用。',
    example: '适合：特殊编码、聚合、调用外部 API',
    icon: CodeOutlined,
  },
  {
    key: 'condition',
    title: '条件',
    tag: '判断是否继续',
    addLabel: '条件',
    description: '看上游输出的某个字段，等于指定值时才继续执行后续步骤。',
    example: '适合：status = ok 才继续',
    icon: BranchesOutlined,
  },
  {
    key: 'summary',
    title: '汇总',
    tag: '收集结果',
    addLabel: '汇总',
    description: '收集前面步骤的结果，作为整条流程的统一输出，不执行额外逻辑。',
    example: '适合：流程末尾统一输出',
    icon: ProfileOutlined,
  },
]

const scriptOptions = computed(() => props.scripts
  .filter(asset => asset.kind === 'script' && asset.status === 'ready')
  .map(asset => ({ value: asset.id, label: `${asset.name || '脚本'} · v${asset.version_no || 1} · ${asset.id.slice(0, 8)}` })))
const quickScript = computed(() => props.scripts.find(asset => String(asset.id) === String(quickScriptId.value)) || null)

const issues = computed(() => {
  const result = []
  if (!String(name.value || '').trim()) result.push('还没有填写流程名称')
  if (!String(versionNote.value || '').trim()) result.push('还没有填写版本说明')
  if (mode.value === 'quick') {
    if (!quickScriptId.value) result.push('还没有选择要运行的脚本')
    return result
  }
  if (!nodes.value.length) result.push('还没有添加任何步骤')
  nodes.value.forEach((node, index) => {
    if (node.kind === 'script' && !node.scriptId) result.push(`第 ${index + 1} 步：还没有选择脚本版本`)
    if (node.kind === 'condition') {
      if (!node.condition.source) result.push(`第 ${index + 1} 步：还没有选择条件来源`)
      if (!String(node.condition.pathText || '').trim()) result.push(`第 ${index + 1} 步：还没有填写字段路径`)
      if (!String(node.condition.equalsText || '').trim()) result.push(`第 ${index + 1} 步：还没有填写比较值`)
    }
  })
  return result
})
const canPublish = computed(() => issues.value.length === 0)

function nodeMeta(kind) {
  return nodeTypes.find(item => item.key === kind) || nodeTypes[0]
}

function originMeta(origin) {
  return {
    ai_generated: { label: 'AI 生成', color: 'purple' },
    uploaded: { label: '上传文件', color: 'blue' },
    manual: { label: '人工编写', color: 'default' },
  }[origin] || { label: '未标记来源', color: 'default' }
}

function scriptLanguageLabel(asset) {
  return { python: 'Python', java: 'Java', javascript: 'JavaScript' }[asset?.language] || '脚本'
}

function snapshotLabel(node) {
  if (node.kind === 'script') {
    const script = props.scripts.find(item => String(item.id) === String(node.scriptId))
    if (!script) return '脚本版本未选择'
    return `脚本 ${String(script.id).slice(0, 8)} · 血缘 ${script.lineage_checksum ? String(script.lineage_checksum).slice(0, 8) : '未记录'}`
  }
  if (node.kind === 'condition') return '条件：仅判断上游输出'
  if (node.kind === 'summary') return '汇总：仅收集上游结果'
  return '无外部版本'
}

function switchMode(next) {
  if (next === mode.value) return
  if (next === 'quick') {
    const scriptNode = nodes.value.find(item => item.kind === 'script')
    if (scriptNode?.scriptId) quickScriptId.value = scriptNode.scriptId
    else if (!quickScriptId.value) quickScriptId.value = scriptOptions.value[0]?.value || ''
    mode.value = 'quick'
    return
  }
  if (quickScriptId.value && !nodes.value.length) {
    nodes.value = [{
      id: 'step1',
      kind: 'script',
      scriptId: quickScriptId.value,
      runId: undefined,
      dependsOn: [],
      condition: { source: undefined, pathText: '', equalsText: '' },
    }]
  }
  mode.value = 'advanced'
}

function typeAvailable(kind) {
  if (kind === 'script') return scriptOptions.value.length > 0
  return nodes.value.length > 0
}

function typeUnavailableHint(kind) {
  if (kind === 'script' && !scriptOptions.value.length) return '还没有已发布且验证通过的脚本'
  if ((kind === 'condition' || kind === 'summary') && !nodes.value.length) return '先添加一个步骤，再加条件或汇总'
  return ''
}

function scriptName(scriptId) {
  return props.scripts.find(asset => String(asset.id) === String(scriptId))?.name || ''
}

function nodeSummary(node) {
  if (node.kind === 'script') return node.scriptId ? (scriptName(node.scriptId) || '已选择脚本') : '选择要运行的脚本版本'
  if (node.kind === 'condition') {
    const sourceIndex = nodes.value.findIndex(item => item.id === node.condition.source)
    return sourceIndex >= 0 ? `判断第 ${sourceIndex + 1} 步的输出` : '判断上游输出'
  }
  return '收集前面步骤的结果'
}

function nextNodeId() {
  const used = new Set(nodes.value.map(node => node.id))
  let index = nodes.value.length + 1
  while (used.has(`step${index}`)) index += 1
  return `step${index}`
}

function addNode(kind) {
  const id = nextNodeId()
  const previous = nodes.value[nodes.value.length - 1]
  const node = {
    id,
    kind,
    scriptId: undefined,
    runId: undefined,
    dependsOn: [],
    condition: { source: undefined, pathText: '', equalsText: '' },
  }
  if (kind === 'condition') {
    node.condition.source = previous?.id
    node.dependsOn = previous ? [previous.id] : []
  } else if (kind === 'summary') {
    node.dependsOn = nodes.value.map(item => item.id)
  } else if (previous) {
    // 默认顺序执行：新步骤自动等上一步完成。
    node.dependsOn = [previous.id]
  }
  nodes.value.push(node)
}

function removeNode(index) {
  const removed = nodes.value[index]
  nodes.value.splice(index, 1)
  for (const node of nodes.value) {
    node.dependsOn = (node.dependsOn || []).filter(id => id !== removed.id)
    if (node.condition?.source === removed.id) node.condition.source = undefined
  }
}

function dependencyOptions(node) {
  const index = nodes.value.findIndex(item => item.id === node.id)
  return nodes.value
    .slice(0, Math.max(0, index))
    .map(item => ({
      value: item.id,
      label: `第 ${nodes.value.findIndex(current => current.id === item.id) + 1} 步 · ${nodeMeta(item.kind).title}`,
    }))
}

function ensureDepends(node, source) {
  if (!source) return
  const set = new Set(node.dependsOn || [])
  set.add(source)
  node.dependsOn = [...set]
}

function parseEquals(text) {
  const raw = String(text || '').trim()
  if (raw === 'true') return true
  if (raw === 'false') return false
  if (/^-?\d+(?:\.\d+)?$/.test(raw)) return Number(raw)
  return raw
}

function buildNodes() {
  return nodes.value.map(node => {
    if (node.kind === 'script') {
      return { id: node.id, kind: 'script', script_id: node.scriptId, depends_on: [...(node.dependsOn || [])] }
    }
    if (node.kind === 'condition') {
      const dependsOn = new Set(node.dependsOn || [])
      if (node.condition.source) dependsOn.add(node.condition.source)
      return {
        id: node.id,
        kind: 'condition',
        condition: {
          source: node.condition.source,
          path: String(node.condition.pathText || '').split('.').map(item => item.trim()).filter(Boolean),
          equals: parseEquals(node.condition.equalsText),
        },
        depends_on: [...dependsOn],
      }
    }
    return { id: node.id, kind: 'summary', depends_on: [...(node.dependsOn || [])] }
  })
}

async function publish() {
  if (!canPublish.value) {
    error.value = issues.value[0] || '请先补全流程配置'
    return
  }
  publishing.value = true
  error.value = ''
  try {
    const payloadNodes = mode.value === 'quick'
      ? [{
          id: 'step1',
          kind: 'script',
          script_id: quickScriptId.value,
          depends_on: [],
        }]
      : buildNodes()
    const created = unwrap(await scriptExecution.publishDag(props.projectId, {
      name: String(name.value || '').trim(),
      version_group: versionGroup.value,
      change_note: String(versionNote.value || '').trim(),
      nodes: payloadNodes,
    })) || {}
    if (!created.id) throw new Error('发布失败：未返回流程版本')
    message.success('流程版本已发布')
    emit('saved', { id: created.id, name: name.value, kind: 'dag', status: 'ready' })
    close()
  } catch (err) {
    error.value = err?.message || '流程发布失败'
  } finally {
    publishing.value = false
  }
}

function reset() {
  name.value = props.initialAsset?.name || ''
  versionNote.value = ''
  versionGroup.value = String(props.initialAsset?.payload?.version_group || '')
  error.value = ''
  mode.value = props.initialAsset ? 'advanced' : 'quick'
  quickScriptId.value = props.initialScriptId || ''
  const payload = props.initialAsset?.payload || null
  if (payload?.nodes) {
    nodes.value = payload.nodes.map(node => ({
      id: node.id,
      kind: node.kind || 'script',
      scriptId: node.script_id,
      runId: node.run_id,
      dependsOn: Array.isArray(node.depends_on) ? [...node.depends_on] : [],
      condition: {
        source: node.condition?.source,
        pathText: Array.isArray(node.condition?.path) ? node.condition.path.join('.') : '',
        equalsText: node.condition ? String(node.condition.equals) : '',
      },
    }))
    if (props.autoLatestScripts) {
      for (const node of nodes.value) {
        if (node.kind !== 'script' || !node.scriptId) continue
        const current = props.scripts.find(item => String(item.id) === String(node.scriptId))
        const group = current?.version_group
        if (!group) continue
        const latest = props.scripts
          .filter(item => item.kind === 'script' && item.status === 'ready' && item.version_group === group)
          .sort((left, right) => Number(right.version_no || 1) - Number(left.version_no || 1))[0]
        if (latest) node.scriptId = latest.id
      }
    }
  } else if (props.initialScriptId) {
    nodes.value = [{
      id: 'step1',
      kind: 'script',
      scriptId: props.initialScriptId,
      runId: undefined,
      dependsOn: [],
      condition: { source: undefined, pathText: '', equalsText: '' },
    }]
  } else {
    nodes.value = []
  }
}

function close() {
  emit('update:open', false)
}

watch(() => props.open, open => {
  if (open) reset()
})
</script>

<style scoped>
.dag-modal-heading {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding-right: 24px;
}
.dag-eyebrow {
  color: #6366f1;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0;
}
.dag-modal-heading h3 {
  margin: 0;
  color: #111827;
  font-size: 20px;
  line-height: 1.4;
}
.dag-modal-heading p {
  margin: 2px 0 0;
  color: #64748b;
  font-size: 12px;
  line-height: 1.7;
}
.dag-editor-body {
  max-height: 70vh;
  overflow-y: auto;
  padding: 2px 4px 0;
}
.dag-version-note {
  margin: -8px 0 14px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #f8fafc;
  color: #64748b;
  font-size: 11px;
  line-height: 1.65;
}
.dag-mode-switch {
  display: flex;
  gap: 6px;
  margin-bottom: 14px;
  padding: 4px;
  width: fit-content;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  background: #f8fafc;
}
.dag-mode-switch button {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 1px;
  padding: 7px 14px;
  border: 0;
  border-radius: 9px;
  background: transparent;
  text-align: left;
  cursor: pointer;
}
.dag-mode-switch button strong {
  color: #475569;
  font-size: 12px;
}
.dag-mode-switch button span {
  color: #94a3b8;
  font-size: 10.5px;
}
.dag-mode-switch button.active {
  background: #fff;
  box-shadow: 0 2px 8px rgb(15 23 42 / 8%);
}
.dag-mode-switch button.active strong {
  color: #4338ca;
}
.dag-guide-strip {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  margin: 2px 0 18px;
}
.dag-guide-strip--quick {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
.dag-guide-strip article {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  padding: 10px 12px;
  border-radius: 10px;
  background: #f8fafc;
}
.dag-guide-strip b {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  flex: 0 0 20px;
  border-radius: 999px;
  background: #e0e7ff;
  color: #4338ca;
  font-size: 11px;
}
.dag-guide-strip div {
  display: flex;
  flex-direction: column;
  gap: 1px;
}
.dag-guide-strip strong {
  color: #334155;
  font-size: 12px;
}
.dag-guide-strip span {
  color: #94a3b8;
  font-size: 11px;
  line-height: 1.5;
}
.dag-editor-form :deep(.ant-form-item) {
  margin-bottom: 14px;
}
.dag-field-help {
  margin: 4px 0 0;
  color: #94a3b8;
  font-size: 11px;
  line-height: 1.6;
}
.dag-quick-panel {
  max-width: 620px;
  padding: 14px;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  background: #fbfdff;
}
.dag-quick-panel :deep(.ant-form-item) {
  margin-bottom: 12px;
}
.dag-quick-script {
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
}
.dag-quick-script-head {
  display: flex;
  align-items: center;
  gap: 9px;
}
.dag-quick-script-head > div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1 1 auto;
}
.dag-quick-script-head strong {
  color: #111827;
  font-size: 12.5px;
}
.dag-quick-script-head span {
  color: #94a3b8;
  font-size: 11px;
}
.dag-quick-preview {
  display: flex;
  flex-direction: column;
  gap: 3px;
  margin-top: 10px;
  padding: 9px 10px;
  border-radius: 8px;
  background: #f8fafc;
}
.dag-quick-preview span {
  color: #94a3b8;
  font-size: 10.5px;
}
.dag-quick-preview strong {
  color: #334155;
  font-size: 12px;
}
.dag-quick-preview em {
  color: #94a3b8;
  font-size: 10.5px;
  font-style: normal;
  line-height: 1.5;
}
.dag-builder-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 260px;
  gap: 18px;
  align-items: start;
}
.dag-builder-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}
.dag-builder-head div {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.dag-builder-head strong {
  color: #111827;
  font-size: 14px;
}
.dag-builder-head span {
  color: #94a3b8;
  font-size: 11px;
  line-height: 1.5;
}
.dag-inline-order {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 10px;
  padding: 8px 10px;
  border-radius: 9px;
  background: #f8fafc;
}
.dag-inline-order > span {
  color: #64748b;
  font-size: 11px;
}
.dag-inline-order b {
  padding: 2px 7px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 10.5px;
  font-weight: 500;
}
.dag-inline-order i {
  color: #cbd5e1;
  font-size: 10px;
  font-style: normal;
}
.dag-modal-footer > span.is-blocked {
  color: #b91c1c;
}
.dag-start {
  padding: 16px;
  border: 1px dashed #cbd5e1;
  border-radius: 12px;
  background: #fbfdff;
}
.dag-start-copy {
  display: flex;
  flex-direction: column;
  gap: 3px;
  margin-bottom: 12px;
}
.dag-start-copy strong {
  color: #111827;
  font-size: 14px;
}
.dag-start-copy span {
  color: #64748b;
  font-size: 12px;
  line-height: 1.7;
}
.dag-type-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}
.dag-type-card {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
  text-align: left;
  cursor: pointer;
  transition: border-color .16s ease, box-shadow .16s ease, transform .16s ease;
}
.dag-type-card:hover {
  border-color: #a5b4fc;
  box-shadow: 0 6px 16px rgb(79 70 229 / 8%);
  transform: translateY(-1px);
}
.dag-type-card.is-disabled,
.dag-type-card:disabled {
  opacity: .48;
  cursor: not-allowed;
  transform: none;
  box-shadow: none;
}
.dag-start-tip {
  margin: 10px 0 0;
  color: #94a3b8;
  font-size: 11px;
  line-height: 1.6;
}
.dag-add-chip.is-disabled,
.dag-add-chip:disabled {
  opacity: .45;
  cursor: not-allowed;
}
.dag-type-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  flex: 0 0 32px;
  border-radius: 9px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 16px;
}
.dag-type-icon.is-condition {
  background: #fffbeb;
  color: #b45309;
}
.dag-type-icon.is-summary {
  background: #f1f5f9;
  color: #475569;
}
.dag-type-copy {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1 1 auto;
}
.dag-type-copy strong {
  color: #111827;
  font-size: 12px;
}
.dag-type-copy span {
  color: #64748b;
  font-size: 11px;
  line-height: 1.55;
}
.dag-type-copy em {
  color: #94a3b8;
  font-size: 10.5px;
  font-style: normal;
  line-height: 1.5;
}
.dag-type-add {
  flex: 0 0 auto;
  margin-top: 3px;
  color: #94a3b8;
  font-size: 12px;
}
.dag-timeline {
  display: flex;
  flex-direction: column;
}
.dag-step {
  display: flex;
  align-items: stretch;
  gap: 10px;
}
.dag-step-marker {
  display: flex;
  flex-direction: column;
  align-items: center;
  flex: 0 0 24px;
  padding-top: 12px;
}
.dag-step-marker span {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: 999px;
  background: #4f46e5;
  color: #fff;
  font-size: 11px;
  font-weight: 600;
}
.dag-step-marker i {
  width: 2px;
  flex: 1 1 auto;
  min-height: 14px;
  margin-top: 4px;
  border-radius: 999px;
  background: #e2e8f0;
}
.dag-node-card {
  flex: 1 1 auto;
  min-width: 0;
  margin-bottom: 10px;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  background: #fff;
  overflow: hidden;
}
.dag-node-head {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 10px 12px;
  background: #f8fafc;
  border-bottom: 1px solid #eef2f7;
}
.dag-node-title {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1 1 auto;
}
.dag-node-title-line {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}
.dag-node-title-line strong {
  color: #111827;
  font-size: 12.5px;
}
.dag-node-title > span {
  color: #94a3b8;
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.dag-node-body {
  padding: 10px 12px 0;
}
.dag-node-body :deep(.ant-form-item) {
  margin-bottom: 10px;
}
.dag-condition-note,
.dag-summary-note {
  margin-bottom: 9px;
  padding: 7px 9px;
  border-radius: 8px;
  background: #f8fafc;
  color: #64748b;
  font-size: 11px;
  line-height: 1.6;
}
.dag-condition-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0 10px;
}
.dag-auto-dependency {
  padding: 2px 0 10px;
  color: #94a3b8;
  font-size: 11px;
}
.dag-add-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin: 2px 0 4px 34px;
  padding: 10px 12px;
  border-radius: 10px;
  background: #f8fafc;
}
.dag-add-row > span {
  color: #64748b;
  font-size: 11px;
}
.dag-add-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.dag-add-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  padding: 0 9px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #fff;
  color: #475569;
  font-size: 11px;
  cursor: pointer;
}
.dag-add-chip:hover {
  border-color: #a5b4fc;
  color: #4338ca;
}
.dag-builder-aside {
  display: flex;
  flex-direction: column;
  gap: 10px;
  position: sticky;
  top: 0;
}
.dag-aside-card {
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
}
.dag-aside-title {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}
.dag-aside-title strong {
  color: #111827;
  font-size: 12px;
}
.dag-aside-title span {
  color: #94a3b8;
  font-size: 10.5px;
}
.dag-aside-empty {
  margin: 0;
  color: #94a3b8;
  font-size: 11px;
  line-height: 1.6;
}
.dag-preview-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.dag-preview-list li {
  display: grid;
  grid-template-columns: 18px minmax(0, 1fr) auto;
  align-items: center;
  gap: 6px;
}
.dag-preview-list b {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 10px;
}
.dag-preview-list span {
  color: #475569;
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.dag-preview-list em {
  color: #94a3b8;
  font-size: 10px;
  font-style: normal;
}
.dag-snapshot-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.dag-snapshot-row {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 7px 8px;
  border-radius: 7px;
  background: #f8fafc;
}
.dag-snapshot-row span {
  color: #94a3b8;
  font-size: 10px;
}
.dag-snapshot-row strong {
  color: #475569;
  font-size: 10.5px;
  font-weight: 500;
  line-height: 1.5;
}
.dag-issue-list {
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.dag-issue,
.dag-ready {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  font-size: 11px;
  line-height: 1.55;
}
.dag-issue {
  color: #b91c1c;
}
.dag-ready {
  color: #15803d;
}
.dag-issue :deep(svg),
.dag-ready :deep(svg) {
  flex: 0 0 auto;
  margin-top: 1px;
}
.dag-editor-alert {
  margin-top: 12px;
}
.dag-modal-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  text-align: left;
}
.dag-modal-footer > span {
  color: #94a3b8;
  font-size: 11px;
  line-height: 1.6;
}
@media (max-width: 900px) {
  .dag-builder-grid {
    grid-template-columns: 1fr;
  }
  .dag-builder-aside {
    position: static;
  }
  .dag-guide-strip {
    grid-template-columns: 1fr;
  }
  .dag-type-grid {
    grid-template-columns: 1fr;
  }
  .dag-condition-grid {
    grid-template-columns: 1fr;
  }
}
</style>
