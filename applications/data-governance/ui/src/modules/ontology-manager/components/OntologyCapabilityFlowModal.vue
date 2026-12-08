<script setup>
import { computed } from 'vue'
import {
  ApiOutlined,
  AuditOutlined,
  CheckCircleFilled,
  DatabaseOutlined,
  EditOutlined,
  FileDoneOutlined,
  FlagOutlined,
  LockOutlined,
  LoginOutlined,
  MinusCircleOutlined,
  SafetyCertificateOutlined,
  ThunderboltOutlined,
  UserSwitchOutlined,
} from '@ant-design/icons-vue'
import {
  capabilityBindingSummary,
  capabilityDataScopeSummary,
  capabilityPermissionSummary,
  isCompleteExecutionBinding,
  summarizeCapabilityEffects,
  summarizeCapabilityValue,
} from '../domain/ontologyCapabilityDraft.js'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  kind: { type: String, default: 'action' },
  capability: { type: Object, default: () => ({}) },
  objectKey: { type: String, default: '' },
  objectName: { type: String, default: '' },
})
const emit = defineEmits(['update:open'])

const isAction = computed(() => props.kind !== 'function')
const capability = computed(() => props.capability || {})

function statusOf(ok, missing = t('待配置')) {
  return { ok: Boolean(ok), label: Boolean(ok) ? t('已就绪') : missing }
}

const executionOk = computed(() => {
  const value = capability.value
  if (isAction.value) return isCompleteExecutionBinding(value.execution_binding, 'action')
  if (String(value.execution_mode || '').toLowerCase() === 'sandbox_code') {
    return Boolean(value.published_version_id)
  }
  return isCompleteExecutionBinding(value.execution_binding, 'function')
})

const semanticRefs = computed(() => {
  const anchor = capability.value.capability_anchor || {}
  const refs = anchor.semantic_refs || []
  if (Array.isArray(refs)) return refs
  const text = String(anchor.semantic || '')
  return text.split(/[,\n，、;；]+/).map(item => item.trim()).filter(Boolean).map(ref => ({ ref }))
})

const effects = computed(() => Array.isArray(capability.value.effects) ? capability.value.effects : [])
const requiredInputs = computed(() => {
  const preconditions = capability.value.preconditions || {}
  const value = preconditions.required_inputs || preconditions.required || []
  return Array.isArray(value) ? value : value ? [String(value)] : []
})

const nodes = computed(() => {
  const value = capability.value
  const list = []

  const inputSummary = summarizeCapabilityValue(value.input_schema)
  list.push({
    key: 'entry',
    icon: LoginOutlined,
    tone: 'neutral',
    title: t('调用入口'),
    status: inputSummary && inputSummary !== '未声明' ? statusOf(true) : statusOf(false, t('未声明输入')),
    facts: [
      isAction.value
        ? t('调用方以服务密钥（ontology.services.invoke）发起，Action 必须携带幂等键')
        : t('调用方以服务密钥（ontology.services.invoke）发起，按输入 Schema 传参'),
      t('输入：{0}', [inputSummary || t('未声明')]),
    ],
  })

  list.push({
    key: 'target',
    icon: DatabaseOutlined,
    tone: 'primary',
    title: t('作用对象（语义依据，自动）'),
    status: statusOf(semanticRefs.value.length > 0 || Boolean(props.objectKey), t('未绑定对象')),
    facts: [
      props.objectName && props.objectKey ? `${props.objectName} · ${props.objectKey}` : (props.objectKey || t('未绑定本体对象')),
      semanticRefs.value.length ? t('关联 {0} 项对象/属性依据', [semanticRefs.value.length]) : t('尚无关联属性'),
    ],
  })

  const permissionText = capabilityPermissionSummary(value.permission_policy)
  list.push({
    key: 'permission',
    icon: LockOutlined,
    tone: 'primary',
    title: t('权限门禁'),
    status: statusOf(true),
    facts: [
      permissionText,
      isAction.value ? (value.requires_confirmation ? t('需要人工确认后才会真正执行') : t('无需二次确认')) : t('只读 / 计算能力，不写业务数据'),
    ],
  })

  if (isAction.value && value.requires_confirmation) {
    list.push({
      key: 'confirm',
      icon: UserSwitchOutlined,
      tone: 'warning',
      title: t('人工确认'),
      status: statusOf(true),
      facts: [
        t('第一次调用返回 waiting_confirmation 状态'),
        t('确认后携带同一幂等键再次调用，才进入实际执行'),
      ],
    })
  }

  if (isAction.value) {
    list.push({
      key: 'preconditions',
      icon: MinusCircleOutlined,
      tone: 'neutral',
      title: t('前置条件'),
      status: statusOf(requiredInputs.value.length > 0, t('无前置条件（可选）')),
      facts: requiredInputs.value.length
        ? [t('必须提供：{0}', [requiredInputs.value.join('、')])]
        : [t('未声明额外前置条件，直接进入执行')],
    })
  } else {
    list.push({
      key: 'scope',
      icon: SafetyCertificateOutlined,
      tone: 'primary',
      title: t('可读取的数据范围'),
      status: statusOf(true),
      facts: [
        capabilityDataScopeSummary(value.data_scope, value.purity),
        String(value.purity || '').toLowerCase() === 'external' ? t('外部计算：调用外部只读接口') : t('平台受限运行环境，不连接外部业务系统'),
      ],
    })
  }

  const executionFacts = isAction.value
    ? [capabilityBindingSummary(value.execution_binding) || t('执行绑定待配置')]
    : String(value.execution_mode || '').toLowerCase() === 'sandbox_code'
      ? [value.published_version_id ? t('平台受限代码 · 已发布代码版本 #{0}', [value.published_version_id]) : t('平台受限代码 · 待生成并发布代码版本')]
      : [capabilityBindingSummary(value.execution_binding) || t('外部执行绑定待配置')]
  list.push({
    key: 'execution',
    icon: ThunderboltOutlined,
    tone: 'warning',
    title: isAction.value ? t('执行（业务系统接口）') : t('执行（代码 / 外部接口）'),
    status: statusOf(executionOk.value),
    facts: executionFacts,
  })

  if (isAction.value) {
    const effectFacts = effects.value.length
      ? effects.value.map(item => {
          const path = item.path || t('未知属性')
          const source = String(item.source || 'literal')
          if (source === 'literal') return `${path} ← ${String(item.value ?? '')}`
          if (source === 'input') return t('{0} ← 输入参数 {1}', [path, String(item.value ?? '')])
          if (source === 'object_field') return t('{0} ← 对象属性 {1}', [path, String(item.value ?? '')])
          if (source === 'current_user') return t('{0} ← 当前用户', [path])
          if (source === 'now') return t('{0} ← 当前时间', [path])
          return `${path} ← ${String(item.value ?? '')}`
        })
      : [t('未声明状态变化')]
    list.push({
      key: 'effects',
      icon: EditOutlined,
      tone: 'warning',
      title: t('状态变化（副作用）'),
      status: statusOf(effects.value.length > 0, t('未声明状态变化')),
      facts: effectFacts,
    })
  } else {
    const outputSummary = summarizeCapabilityValue(value.output_schema)
    list.push({
      key: 'output',
      icon: FileDoneOutlined,
      tone: 'primary',
      title: t('返回结果'),
      status: statusOf(Boolean(outputSummary && outputSummary !== '未声明'), t('未声明返回结构')),
      facts: [t('输出：{0}', [outputSummary || t('未声明')]), value.expression ? t('简单表达式：{0}', [value.expression]) : t('由代码版本实现')],
    })
  }

  const feedback = value.runtime_feedback || {}
  const invocationCount = Number(feedback.invocation_count || 0)
  const successCount = Number(feedback.success_count || 0)
  list.push({
    key: 'audit',
    icon: AuditOutlined,
    tone: 'neutral',
    title: t('审计与运行反馈'),
    status: statusOf(true),
    facts: [
      invocationCount ? t('已调用 {0} 次 · 成功 {1} 次', [invocationCount, successCount]) : t('尚未在本版本下实际调用'),
      t('每次调用都会写入“调用审计”，输入输出按安全策略脱敏'),
    ],
  })

  const statusText = { draft: t('草稿'), active: t('生效'), deprecated: t('已废弃') }[String(value.status || '').toLowerCase()] || t('未标记')
  list.push({
    key: 'end',
    icon: value.status === 'active' ? CheckCircleFilled : FlagOutlined,
    tone: value.status === 'active' ? 'success' : 'neutral',
    title: t('结束 · 当前状态'),
    status: statusOf(true),
    facts: [
      t('能力状态：{0}', [statusText]),
      isAction.value ? t('生效并通过固化版本发布后，能力进入服务目录供应用调用') : t('生效并通过固化版本发布后，能力进入服务目录供应用调用'),
    ],
  })

  return list
})

function close() {
  emit('update:open', false)
}
</script>

<template>
  <a-modal
    :open="open"
    :title="$t('\u007b0\u007d 执行链路', [isAction ? 'Action' : 'Function'])"
    width="min(760px, 94vw)"
    :footer="null"
    @cancel="close"
  >
    <section class="capability-flow">
      <header class="capability-flow__header">
        <div>
          <strong>{{ capability.name_zh || capability.name_en || (isAction ? capability.action_key : capability.function_key) || $t('未命名能力') }}</strong>
          <code>{{ isAction ? capability.action_key : capability.function_key }}</code>
        </div>
        <span class="capability-flow__hint">{{ $t('按“开始 → 门禁 → 执行 → 结果 → 审计”的顺序阅读；红色标记表示该环节尚未就绪。') }}</span>
      </header>

      <div class="capability-flow__chain">
        <article
          v-for="(node, index) in nodes"
          :key="node.key"
          class="flow-node"
          :class="`flow-node--${node.tone}`"
        >
          <div class="flow-node__rail">
            <span class="flow-node__icon"><component :is="node.icon" /></span>
            <span v-if="index < nodes.length - 1" class="flow-node__line" aria-hidden="true"></span>
          </div>
          <div class="flow-node__body">
            <div class="flow-node__heading">
              <strong>{{ index + 1 }}. {{ node.title }}</strong>
              <a-tag v-if="node.status.ok" color="green">{{ $t('已就绪') }}</a-tag>
              <a-tag v-else color="red">{{ node.status.label }}</a-tag>
            </div>
            <ul class="flow-node__facts">
              <li v-for="fact in node.facts" :key="fact">{{ fact }}</li>
            </ul>
          </div>
        </article>
      </div>

      <footer class="capability-flow__footer">
        <ApiOutlined />
        <span>{{ $t('对外调用统一走“服务目录”的固定版本端点；本图描述的是能力内部的处理链路。') }}</span>
      </footer>
    </section>
  </a-modal>
</template>

<style scoped>
.capability-flow { display: grid; gap: 14px; min-height: 320px; }
.capability-flow__header { display: grid; gap: 5px; }
.capability-flow__header > div { display: flex; align-items: baseline; gap: 8px; min-width: 0; }
.capability-flow__header strong { color: #1f2937; font-size: 15px; }
.capability-flow__header code { color: #64748b; font-size: 11px; }
.capability-flow__hint { color: #7a8495; font-size: 11px; line-height: 1.6; }
.capability-flow__chain { display: grid; gap: 0; max-height: 56vh; overflow-y: auto; padding-right: 6px; scrollbar-gutter: stable; }
.flow-node { display: grid; grid-template-columns: 34px minmax(0, 1fr); gap: 10px; min-width: 0; }
.flow-node__rail { display: grid; grid-template-rows: 30px minmax(0, 1fr); justify-items: center; min-height: 100%; }
.flow-node__icon { display: inline-grid; width: 30px; height: 30px; place-items: center; border-radius: 8px; background: #eef0ff; color: #4b46dc; font-size: 14px; }
.flow-node__line { width: 2px; min-height: 12px; background: #d7dded; }
.flow-node__body { display: grid; gap: 5px; min-width: 0; margin-bottom: 14px; padding: 10px 12px; border: 1px solid #e6eaf0; border-radius: 8px; background: #fff; }
.flow-node__heading { display: flex; align-items: center; gap: 8px; min-width: 0; }
.flow-node__heading strong { color: #344054; font-size: 13px; }
.flow-node__facts { display: grid; gap: 3px; margin: 0; padding-left: 18px; }
.flow-node__facts li { color: #526176; font-size: 12px; line-height: 1.6; overflow-wrap: anywhere; }
.flow-node--primary .flow-node__icon { background: #eaf1ff; color: #245dc7; }
.flow-node--warning .flow-node__icon { background: #fff4df; color: #b54708; }
.flow-node--success .flow-node__icon { background: #e7f6ee; color: #16704a; }
.flow-node--neutral .flow-node__icon { background: #f1f4fa; color: #526176; }
.flow-node--warning .flow-node__body { border-color: #efd39d; }
.flow-node--success .flow-node__body { border-color: #cfe8da; }
.capability-flow__footer { display: flex; align-items: center; gap: 8px; padding: 9px 12px; border: 1px solid #dbe5f4; border-radius: 7px; background: #f8fbff; color: #526176; font-size: 11px; line-height: 1.6; }
.capability-flow__footer .anticon { color: #3f6fd1; }
</style>
