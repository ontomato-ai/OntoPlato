<template>
  <a-modal
    :open="open"
    :title="$t('导出本体迁移包')"
    :width="620"
    :confirm-loading="exporting || preparing"
    :ok-button-props="{ disabled: preparing || !canExport }"
    :ok-text="$t('导出')"
    :cancel-text="$t('取消')"
    wrap-class-name="pkg-export-modal-wrap"
    @ok="handleExport"
    @cancel="handleCancel"
  >
    <div class="pkg-modal">
      <div v-if="preparing" class="pkg-preparing">
        <LoadingOutlined spin />
        <span>{{ $t('正在准备项目的最新本体信息…') }}</span>
      </div>
      <a-alert
        v-else-if="!ontologyId"
        type="warning"
        show-icon
        :message="$t('没有找到可导出的本体模型')"
        :description="$t('该项目可能尚未完成本体建模，请关闭后检查项目内容再重试。')"
      />
      <!-- 用户 2026-10-19：原"包里有什么"大卡片把弹框撑到 540+px，太长；
           改成一句话摘要 + popover 详情，正文只留真正要做的选择。 -->
      <div class="pkg-summary">
        <span>{{ $t('包含本体、映射与数据来源配置') }}</span>
        <a-popover
          trigger="click"
          placement="bottomLeft"
          :title="$t('包里有什么')"
        >
          <template #content>
            <ul class="pkg-popover-list">
              <li><strong>{{ $t('本体模型') }}</strong>{{ $t('：业务域、对象、属性、关系、动作与函数') }}</li>
              <li><strong>{{ $t('字段映射') }}</strong>{{ $t('：源表字段 → 本体属性') }}</li>
              <li><strong>{{ $t('数据映射') }}</strong>{{ $t('：映射包与规则配置') }}</li>
              <li><strong>{{ $t('数据来源') }}</strong>{{ $t('：连接配置与表结构；文件型数据来源连原件一起打包') }}</li>
              <li><strong>{{ $t('业务问题 / 问数语义') }}</strong>{{ $t('：可选项，在下面按需勾选') }}</li>
            </ul>
            <div class="pkg-note">{{ $t('不含知识素材。导入到目标环境时会新建一个项目。') }}</div>
          </template>
          <a class="pkg-summary-link">{{ $t('包里有什么？') }}</a>
        </a-popover>
      </div>

      <div class="pkg-columns">
        <div class="pkg-field">
          <div class="pkg-field-label">{{ $t('导出内容') }}</div>
          <a-checkbox v-model:checked="options.include_files">
            <span :title="$t('Excel / CSV / JSON 等文件型数据来源连原件一起打包')">{{ $t('文件型数据来源原件') }}</span>
          </a-checkbox>
          <a-checkbox
            v-model:checked="options.include_schemas"
            disabled
          >
            <span :title="$t('字段映射依赖它，去掉会导致映射无法校验')">{{ $t('数据来源表结构（必选）') }}</span>
          </a-checkbox>
          <a-checkbox v-model:checked="options.include_bundles">{{ $t('数据映射包') }}</a-checkbox>
          <a-checkbox v-model:checked="options.include_assets">{{ $t('物理资产目录') }}</a-checkbox>
        </div>

        <div class="pkg-field">
          <div class="pkg-field-label">
            {{ $t('可选治理资产') }}
            <span class="pkg-optional">{{ $t('不勾选则只导出本体') }}</span>
          </div>
          <a-checkbox v-model:checked="options.include_business_questions">{{ $t('业务问题（问题集、问题与依据）') }}</a-checkbox>
          <a-checkbox v-model:checked="options.include_analytics_semantics">{{ $t('问数语义（术语、规则、指标口径）') }}</a-checkbox>
          <div class="pkg-hint" :title="$t('这两项的「依据引用」指向知识素材，而知识素材不在迁移包内 —— 依据文字会保留，需要在目标环境另行迁移知识素材才能追溯原文')">
            {{ $t('依据引用不随包迁移，需另行迁移知识素材') }}
          </div>
        </div>
      </div>

      <div class="pkg-security">
        <a-checkbox v-model:checked="plaintextCredentials">
          {{ $t('包含数据来源凭据（明文：数据库密码 / API 密钥）') }}
        </a-checkbox>
        <div class="pkg-password-row">
          <span class="pkg-password-label">
            {{ $t('包口令') }}
            <span v-if="plaintextCredentials" class="pkg-required">{{ $t('必填') }}</span>
            <span v-else class="pkg-optional">{{ $t('可选（填了就加密）') }}</span>
          </span>
          <a-input-password
            v-model:value="password"
            :placeholder="plaintextCredentials ? $t('至少 8 位，导入时需要输入') : $t('留空则不加密')"
            autocomplete="new-password"
          />
        </div>
        <div
          v-if="plaintextCredentials"
          class="pkg-warn"
        >
          {{ $t('明文包等同于凭据载体，') }}<strong>{{ $t('必须设置口令加密') }}</strong>{{ $t('，并像密码一样保管导出文件；不需要目标环境直连就取消勾选，改为导入后补填。') }}
        </div>
        <div
          v-else
          class="pkg-hint"
        >
          {{ $t('凭据将被替换为占位符，导入后需在数据来源设置里补填密码/密钥；其余连接信息（地址、端口、库名、用户名）正常包含。') }}
        </div>
      </div>
    </div>
  </a-modal>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { LoadingOutlined } from '@ant-design/icons-vue'

import api from '@/api'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: 0 },
  ontologyId: { type: [Number, String], default: 0 },
  ontologyNamespace: { type: String, default: '' },
  preparing: { type: Boolean, default: false },
})

const emit = defineEmits(['update:open', 'exported'])

const exporting = ref(false)
const password = ref('')
// 默认按「需要直接可用」导出：用户拍板允许明文带出，但必须配口令加密。
const plaintextCredentials = ref(true)
const options = ref({
  include_files: true,
  include_schemas: true,
  include_bundles: true,
  include_assets: true,
  // 可选治理资产：默认一起带走，用户可取消勾选退回「只导出本体」
  include_business_questions: true,
  include_analytics_semantics: true,
})

const canExport = computed(() => {
  if (props.preparing) return false
  if (!props.projectId || !props.ontologyId) return false
  if (plaintextCredentials.value && password.value.trim().length < 8) return false
  if (password.value && password.value.trim().length < 8) return false
  return true
})

watch(
  () => props.open,
  (value) => {
    if (value) {
      password.value = ''
      plaintextCredentials.value = true
    }
  },
)

function handleCancel() {
  emit('update:open', false)
}

async function handleExport() {
  if (props.preparing || !props.projectId || !props.ontologyId) return
  if (!canExport.value) {
    if (password.value && password.value.trim().length < 8) {
      message.warning(t('包口令至少 8 位'))
    } else {
      message.warning(t('请先设置至少 8 位的包口令'))
    }
    return
  }
  exporting.value = true
  try {
    const params = {
      credentials_mode: plaintextCredentials.value ? 'plaintext' : 'redacted',
      include_files: options.value.include_files,
      include_schemas: true,
      include_bundles: options.value.include_bundles,
      include_assets: options.value.include_assets,
      include_business_questions: options.value.include_business_questions,
      include_analytics_semantics: options.value.include_analytics_semantics,
    }
    const trimmed = password.value.trim()
    if (trimmed) params.package_password = trimmed

    const result = await api.ontology.createOntologyPackageExportJob(
      props.projectId,
      props.ontologyId,
      params,
    )
    if (result?.status === 'failed') message.error(t('打包任务提交失败，请在消息中心查看原因。'))
    else message.success(t('导出任务已提交，完成后可在通知中心下载文件。'))
    emit('exported', result)
    emit('update:open', false)
  } catch (error) {
    let detail = error?.message || t('导出失败')
    try {
      const raw = error?.response?.data
      if (raw instanceof Blob) {
        const text = await raw.text()
        const parsed = JSON.parse(text)
        detail = parsed?.message || parsed?.detail || detail
      } else if (raw?.message) {
        detail = raw.message
      }
    } catch {
      /* 保底用原始 message */
    }
    message.error(detail)
  } finally {
    exporting.value = false
  }
}
</script>

<style scoped>
/* 用户 2026-10-19：弹框从 ~540px 压到 ~440px —— 一页里把该做的选择做完，不再被说明文字撑长。 */
.pkg-modal {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.pkg-preparing {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 8px;
  color: #475569;
  font-size: 13px;
  background: #f8fafc;
}

.pkg-summary {
  display: flex;
  line-height: 20px;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px;
  color: var(--ant-color-text-secondary, #4e5969);
  font-size: 13px;
  line-height: 20px;
}

.pkg-summary-link {
  color: var(--ant-color-primary, #4f46e5);
  font-size: 13px;
  white-space: nowrap;
}

.pkg-summary-link:hover { text-decoration: underline; }

.pkg-popover-list {
  max-width: 380px;
  margin: 0;
  padding-left: 18px;
  line-height: 1.75;
  color: var(--ant-color-text-secondary, #4e5969);
  font-size: 13px;
}

/* 导出内容 / 可选治理资产两列并排：原来纵向 6 行勾选，现在 4 行高度 */
.pkg-columns {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 16px;
}

.pkg-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.pkg-field :deep(.ant-checkbox-wrapper) {
  margin-inline-start: 0;
  font-size: 13px;
}

.pkg-field-label {
  display: flex;
  align-items: baseline;
  gap: 6px;
  margin-bottom: 2px;
  font-weight: 600;
  font-size: 13px;
  color: var(--ant-color-text, #1f2329);
}

.pkg-note {
  margin-top: 8px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--ant-color-text-tertiary, #86909c);
}

.pkg-hint {
  margin-top: 4px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--ant-color-text-tertiary, #86909c);
}

/* 凭据与口令收在一张浅底卡里：勾选、口令、风险提示是同一件事 */
.pkg-security {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 10px;
  border-radius: 10px;
  background: var(--ant-color-fill-quaternary, #f7f8fa);
}

.pkg-security :deep(.ant-checkbox-wrapper) {
  margin-inline-start: 0;
  font-size: 13px;
}

.pkg-password-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.pkg-password-label {
  flex: 0 0 auto;
  font-size: 13px;
  font-weight: 600;
  color: var(--ant-color-text, #1f2329);
}

.pkg-required {
  margin-left: 6px;
  font-size: 12px;
  font-weight: 400;
  color: var(--ant-color-error, #f53f3f);
}

.pkg-optional {
  margin-left: 6px;
  font-size: 12px;
  font-weight: 400;
  color: var(--ant-color-text-tertiary, #86909c);
}

.pkg-warn {
  border-radius: 8px;
  padding: 6px 10px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--ant-color-warning-text, #ad6800);
  background: var(--ant-color-warning-bg, #fff7e8);
}

@media (max-width: 720px) {
  .pkg-columns { grid-template-columns: minmax(0, 1fr); }
  .pkg-password-row { flex-direction: column; align-items: stretch; }
}
</style>

<style>
/* 弹框内容区/底栏收紧上下留白（AntD 默认 body 24px，对这个短表单偏高；wrap-class-name 已挂在 a-modal 上） */
.pkg-export-modal-wrap .ant-modal-body { padding: 12px 20px 0; }
.pkg-export-modal-wrap .ant-modal-footer { padding: 8px 20px 12px; }
.pkg-export-modal-wrap .ant-modal-footer .ant-btn + .ant-btn { margin-inline-start: 8px; }
</style>
