<template>
  <a-modal
    :open="open"
    width="min(520px, calc(100vw - 32px))"
    :closable="!submitting"
    :mask-closable="false"
    :footer="null"
    wrap-class-name="workbench-first-publish-modal"
    @update:open="handleOpenChange"
  >
    <template #title>
      <div class="first-publish-title">
        <strong>{{ modalTitle }}</strong>
        <span v-if="!publishedVersion">{{ modalSubtitle }}</span>
      </div>
    </template>

    <!-- 成功后：只说明「接下来去哪」，不再要求用户回到待提交版本里点第二次发布 -->
    <div v-if="publishedVersion" class="first-publish-body">
      <p class="first-publish-done">
        {{ $t('\u007b0\u007d 已固化。后续字段映射规则、数据同步与对外服务都以已发布版本为准； 草稿可以继续迭代，改动会形成下一个版本。', [publishedVersion]) }} </p>
      <a-spin v-if="delivery?.loading" size="small" tip="正在检查同步目标" />
      <p v-if="delivery?.error">{{ delivery.error }}</p>
      <div v-for="item in delivery?.items || []" :key="item.target_id">
        <strong>{{ item.name }}</strong> · {{ item.space || ('#' + item.target_id) }}
        <span v-if="item.batchId"> · 初始化批次 #{{ item.batchId }}</span>
        <a-button v-else-if="['first_sync', 'isolated_rebuild'].includes(item.state)" type="link"
          size="small" :loading="item.loading" @click="emit('initialize-target', item)">
          {{ item.state === 'first_sync' ? '首次同步' : '在独立空间重建' }}
        </a-button>
        <span v-else>{{ item.state === 'ready' ? ' · 已初始化' : item.message }}</span>
      </div>
      <div class="first-publish-tips">
        <p><strong>{{ $t('下一步') }}</strong>{{ $t('：去「数据同步」把已发布本体按映射规则发布到目标系统。') }}</p>
      </div>
    </div>

    <!-- 需要先记录风险豁免 / 必须先修复问题：发布本身是一次点击，但豁免与修复是治理决策，不能替用户拍板 -->
    <div v-else-if="blockedHint" class="first-publish-body">
      <p class="first-publish-done">{{ blockedHint }}</p>
      <div class="first-publish-tips">
        <template v-if="blockedKind === 'fix'">
          <p><strong>{{ $t('去哪处理') }}</strong>{{ $t('：打开「本体发布检查」，如果显示上次结果，请点「运行发布检查」，再查看「阻断发布」中的对象和处理方式。') }}</p>
          <p><strong>{{ $t('之后怎么发布') }}</strong>{{ $t('：问题清零后回到「本体发布检查 → 发布本体版本」，一次点击即可完成发布。') }}</p>
        </template>
        <template v-else-if="blockedKind === 'inspect'"><p>{{ $t('请到「版本与发布」查看该版本的检查记录，必要时重新检查。') }}</p></template>
        <template v-else>
          <p><strong>{{ $t('去哪处理') }}</strong>{{ $t('：项目产物入口的版本治理 →「待提交版本」里对该版本点「记录风险豁免」。') }}</p>
          <p><strong>{{ $t('之后怎么发布') }}</strong>{{ $t('：回到「本体发布检查 → 发布本体版本」，一次点击即可完成发布。') }}</p>
        </template>
      </div>
    </div>

    <div v-else-if="preparing" class="first-publish-body" role="status" aria-live="polite">
      <a-spin />
      <p>{{ $t('正在准备发布版本信息，请稍候…') }}</p>
    </div>
    <div v-else-if="prepareError" class="first-publish-body" role="alert">
      <p class="first-publish-error">{{ prepareError }}</p>
    </div>
    <div v-else class="first-publish-body">
      <div class="first-publish-field">
        <label>{{ $t('版本名称') }}</label>
        <a-input :value="version" disabled />
        <span class="first-publish-hint">{{ $t('系统自动分配下一个版本号。') }}</span>
      </div>

      <div class="first-publish-field">
        <label>{{ $t('版本说明') }}<span class="first-publish-required">*</span></label>
        <a-textarea
          :value="description"
          :rows="3"
          :maxlength="500"
          :status="descriptionError ? 'error' : undefined"
          show-count
          :placeholder="$t('例如，增加销售商机的所在省份，数据来源映射稍后补充。')"
          @update:value="handleDescriptionChange"
        />
        <!-- 必填校验就地提示：全局反馈是右上角通知，字段级错误留在字段旁边更贴近操作 -->
        <span v-if="descriptionError" class="first-publish-error">{{ descriptionError }}</span>
      </div>

      <div class="first-publish-tips">
        <p><strong>{{ $t('发布的意义') }}</strong>{{ $t('：固化一份不可回改、可对比可回滚的正式版本；映射规则、数据同步和对外服务都引用已发布版本，未发布时无法开始数据同步。') }}</p>
        <p>{{ $t('需要交接或晚些发布时，可先保存为待提交版本。') }}</p>
      </div>
    </div>

    <div class="first-publish-footer">
      <template v-if="publishedVersion">
        <a-button @click="handleOpenChange(false)">{{ $t('知道了') }}</a-button>
        <a-button type="primary" @click="$emit('go-to-sync')"> {{ $t('去数据同步') }} </a-button>
      </template>
      <template v-else-if="blockedHint">
        <a-button @click="handleOpenChange(false)">{{ $t('稍后处理') }}</a-button>
        <a-button type="primary" @click="$emit('go-to-governance')">
          {{ blockedKind === 'fix' ? $t('去处理问题') : $t('去版本治理处理') }}
        </a-button>
      </template>
      <template v-else-if="preparing || prepareError">
        <a-button @click="handleOpenChange(false)">{{ $t('关闭') }}</a-button>
        <a-button v-if="prepareError" type="primary" @click="$emit('retry')">{{ $t('重试') }}</a-button>
        <a-button v-else type="primary" loading disabled>{{ $t('正在准备') }}</a-button>
      </template>
      <template v-else>
        <a-button :disabled="submitting" @click="submit(true)">{{ $t('保存为待提交版本') }}</a-button>
        <a-button type="primary" :loading="submitting" @click="submit"> {{ $t('确认并发布') }} </a-button>
      </template>
    </div>
  </a-modal>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  version: { type: String, default: '' },
  submitting: { type: Boolean, default: false },
  preparing: { type: Boolean, default: false },
  prepareError: { type: String, default: '' },
  // 项目还没有任何已发布版本：文案强调「第一个正式版本」
  firstPublish: { type: Boolean, default: false },
  // 发布检查要求先记录风险豁免等治理动作时的提示（非空则切换到引导态）
  blockedHint: { type: String, default: '' },
  // 'waiver' 去版本治理记录豁免 / 'fix' 去本体发布检查修复问题
  blockedKind: { type: String, default: 'waiver' },
  // 发布成功后由父级写入版本号，弹框切换成「已发布」引导态
  publishedVersion: { type: String, default: '' },
  delivery: { type: Object, default: null },
})

const emit = defineEmits(['update:open', 'confirm', 'retry', 'go-to-sync', 'go-to-governance', 'initialize-target'])

const modalTitle = computed(() => {
  if (props.publishedVersion) return t('已发布 {0}', [props.publishedVersion])
  return props.firstPublish ? t('发布第一个正式版本') : t('发布本体版本')
})

const modalSubtitle = computed(() => (
  props.firstPublish
    ? t('确认草稿和版本说明后，系统将检查并保存正式版本')
    : t('把当前草稿固化为新版本，草稿可以继续迭代')
))

const description = ref('')
const descriptionError = ref('')

watch(() => props.open, (open) => {
  if (!open) return
  description.value = ''
  descriptionError.value = ''
})

function handleOpenChange(next) {
  if (props.submitting) return
  emit('update:open', Boolean(next))
}

function handleDescriptionChange(value) {
  description.value = value
  if (descriptionError.value) descriptionError.value = ''
}

function submit(saveForLater = false) {
  if (props.preparing || props.prepareError || props.submitting) return
  const trimmed = String(description.value || '').trim()
  if (!trimmed) {
    descriptionError.value = t('请填写版本说明，便于回溯这次固化了什么')
    return
  }
  descriptionError.value = ''
  emit('confirm', { description: trimmed, saveForLater: saveForLater === true })
}
</script>

<style scoped>
.first-publish-title {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.first-publish-title strong {
  color: #0f172a;
  font-size: 15px;
  font-weight: 600;
}

.first-publish-title span {
  color: #94a3b8;
  font-size: 12px;
  font-weight: 400;
}

.first-publish-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 4px 0 2px;
}

.first-publish-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.first-publish-field label {
  color: #475569;
  font-size: 13px;
  font-weight: 500;
}

.first-publish-required {
  margin-left: 2px;
  color: #ef4444;
}

.first-publish-hint {
  color: #94a3b8;
  font-size: 12px;
}

.first-publish-error {
  color: #ef4444;
  font-size: 12px;
}

/* 说明块用圆角卡片，不用左侧竖条（设计口径：禁止 border-left 装饰） */
.first-publish-tips {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #f8fafc;
}

.first-publish-tips p {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.first-publish-tips strong {
  color: #475569;
  font-weight: 600;
}

.first-publish-done {
  margin: 0;
  color: #334155;
  font-size: 13px;
  line-height: 20px;
}

.first-publish-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 16px;
}
</style>

