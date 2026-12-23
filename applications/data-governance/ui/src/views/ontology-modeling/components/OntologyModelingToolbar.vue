<script setup>
import { computed } from 'vue'
import { EyeOutlined, FileTextOutlined } from '@ant-design/icons-vue'
import WorkbenchCanvasHeader from '@/views/project-workbench/components/WorkbenchCanvasHeader.vue'
import { t } from '@/i18n'

const props = defineProps({
  model: { type: Object, default: null },
  canCreateObject: { type: Boolean, default: false },
  canEditStructure: { type: Boolean, default: false },
  canTriggerModeling: { type: Boolean, default: false },
  triggerModelingDisabledReason: { type: String, default: '' },
  createObjectDisabledReason: { type: String, default: '' },
  editStructureDisabledReason: { type: String, default: '' },
  visible: { type: Boolean, default: true },
  isModeling: { type: Boolean, default: false },
  modelingStep: { type: String, default: '' },
  modelingProgress: { type: Number, default: 0 },
  schemaChangeCount: { type: Number, default: 0 },
  workbenchMode: { type: Boolean, default: false },
  /** 本体画布的显示模式：semantic＝业务域星型关系图谱；process＝业务流程视图。 */
  viewMode: { type: String, default: 'semantic' },
  lifecycleLabel: { type: String, default: '草稿' },
  lifecycleHint: { type: String, default: '' },
  lifecycleTone: { type: String, default: 'changed' },
  canPublish: { type: Boolean, default: false },
  publishDisabledReason: { type: String, default: '' },
})

const hasModel = computed(() => Boolean(props.model?.id))
const needsModelReason = computed(() => hasModel.value ? '' : t('请先完成 AI 建模'))
const aiActionDisabled = computed(() => !props.canTriggerModeling)
const modelActionDisabled = computed(() => !props.canTriggerModeling || !hasModel.value)
const modelActionDisabledReason = computed(() => props.triggerModelingDisabledReason || needsModelReason.value)
const previewActionDisabled = computed(() => !hasModel.value)
const emit = defineEmits([
  'create-object', 'create-relation',
  'show-changes',
  'show-collaboration', 'show-permissions',
  'relationship-modeling', 'domain-modeling',
  'preview-data',
  'validate-questions',
  'trigger-modeling', 'ai-recognize-entities',
  'save-draft',
  'publish-version',
  'import-to-library',
  'cancel-modeling', 'show-modeling-progress',
  'update:view-mode',
  'open-lifecycle', 'open-modeling-report',
])

function emitModelingStep(step = {}) {
  if (step.disabled || !step.event) return
  emit(step.event)
}
</script>

<template>
  <div
    v-if="visible"
    class="onto-toolbar"
  >
    <WorkbenchCanvasHeader
      v-if="workbenchMode"
      class="tb-workbench-top"
      title=""
    >
      <template #meta>
        <!-- 「草稿 / 有未提交修改」状态不再在这里显示（用户 2026-09-25）：
             画布左下角那组状态里已经有同一个信息，顶部重复只是占地方。
             governanceStateLabel 等 props 保留（发布相关逻辑仍在用），这里只去掉这一颗状态按钮。 -->
      </template>
      <template #primary>
        <!-- 显示模式切换（用户 2026-11-25）：同一张本体换一种读法——
             关系图谱看业务域边界与核心对象，业务流程看对象之间的先后流转。 -->
        <div class="tb-view-tabs" role="group" :aria-label="$t('本体显示模式')">
          <button
            type="button"
            class="tb-view-tab"
            :class="{ active: viewMode !== 'process' }"
            :aria-pressed="viewMode !== 'process'"
            @click="emit('update:view-mode', 'semantic')"
          >{{ $t('关系图谱') }}</button>
          <button
            type="button"
            class="tb-view-tab"
            :class="{ active: viewMode === 'process' }"
            :aria-pressed="viewMode === 'process'"
            @click="emit('update:view-mode', 'process')"
          >{{ $t('业务流程') }}</button>
        </div>
      </template>
      <template #actions>
        <div class="tb-workbench-right">
          <slot name="workbench-right" />
          <div
            class="tb-utility-actions"
            role="group"
            :aria-label="$t('本体数据操作')"
          >
            <a-button class="tb-utility-action" size="small" :aria-label="$t('本体建模报告')" @click="emit('open-modeling-report')">
              <FileTextOutlined /><span class="tb-utility-action__label">{{ $t('本体建模报告') }}</span>
            </a-button>
            <a-tooltip :title="needsModelReason || $t('按源表查看映射后的本体对象数据')">
              <span class="tb-utility-action-wrap">
                <a-button
                  class="tb-utility-action"
                  :disabled="previewActionDisabled"
                  size="small"
                  :aria-label="$t('数据预览')"
                  @click="emit('preview-data')"
                >
                  <EyeOutlined />
                  <span class="tb-utility-action__label">{{ $t('预览') }}</span>
                </a-button>
              </span>
            </a-tooltip>
            <!-- 用户 2026-10-19：**导出入口整体移到项目列表每行**（与「导入本体迁移包」同处项目下拉），
                 这里不再挂导出下拉；本体模型面板只保留数据预览等操作。 -->
          </div>
          <div
            v-if="schemaChangeCount > 0"
            class="tb-change-tag"
            @click="emit('show-changes')"
          >
            <span class="tb-change-dot" />
            <span>{{ $t('有 \u007b0\u007d 个结构变更', [schemaChangeCount]) }}</span>
          </div>

          <div
            v-if="isModeling"
            class="tb-modeling"
            @click="emit('show-modeling-progress')"
          >
            <span class="tb-modeling-dot" />
            <span>{{ modelingStep }}</span>
            <span class="tb-modeling-pct">{{ modelingProgress }}%</span>
          </div>

          <a-tooltip
            v-if="isModeling"
            :title="$t('取消当前建模')"
          >
            <a-button
              class="tb-btn tb-btn-cancel"
              size="small"
              danger
              @click="emit('cancel-modeling')"
            > {{ $t('取消') }} </a-button>
          </a-tooltip>

        </div>
      </template>
    </WorkbenchCanvasHeader>

    <div
      v-else
      class="tb-top"
    >
      <div class="tb-left">
        <a-tooltip :title="$t('全流程自动化：从数据来源分析、实体识别、域划分、关系创建到原则校验，一键完成整个本体建模流程')">
          <a-button
            class="tb-btn tb-btn-modeling"
            :disabled="!canTriggerModeling"
            size="small"
            @click="emit('trigger-modeling')"
          >
            <svg
              width="14"
              height="14"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
              stroke-linejoin="round"
            ><path d="M12 2L2 7l10 5 10-5-10-5z" /><path d="M2 17l10 5 10-5" /><path d="M2 12l10 5 10-5" /></svg>
            <span>{{ $t('AI 建模') }}</span>
          </a-button>
        </a-tooltip>

        <span class="tb-separator">
          <span class="tb-sep-label">{{ $t('分步操作') }}</span>
        </span>

        <a-tooltip :title="$t('AI 识别业务实体（不建域、不建关系，仅创建实体+属性）')">
          <a-button
            class="tb-btn tb-btn-ai-entities"
            :disabled="aiActionDisabled"
            size="small"
            @click="emit('ai-recognize-entities')"
          >
            <svg
              width="14"
              height="14"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
              stroke-linejoin="round"
            ><circle
              cx="11"
              cy="11"
              r="8"
            /><line
              x1="21"
              y1="21"
              x2="16.65"
              y2="16.65"
            /></svg>
            <span>{{ $t('AI识别本体') }}</span>
          </a-button>
        </a-tooltip>

        <span class="tb-divider" />

        <a-tooltip :title="modelActionDisabledReason || $t('AI 业务域重组')">
          <a-button
            class="tb-btn tb-btn-ai"
            :disabled="modelActionDisabled"
            size="small"
            @click="emit('domain-modeling')"
          >
            <span>{{ $t('AI分域') }}</span>
          </a-button>
        </a-tooltip>

        <a-tooltip :title="modelActionDisabledReason || $t('AI 构建或调整本体关系')">
          <a-button
            class="tb-btn tb-btn-regen"
            :disabled="modelActionDisabled"
            size="small"
            @click="emit('relationship-modeling')"
          >
            <svg
              width="13"
              height="13"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
              stroke-linejoin="round"
            ><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2" /><circle
              cx="9"
              cy="7"
              r="4"
            /><path d="M23 21v-2a4 4 0 0 0-3-3.87" /><path d="M16 3.13a4 4 0 0 1 0 7.75" /></svg>
            <span>{{ $t('构建关系') }}</span>
          </a-button>
        </a-tooltip>

        <a-tooltip :title="modelActionDisabledReason || $t('验证当前本体模型是否能回答相关业务问题')">
          <a-button
            class="tb-btn tb-btn-validation"
            :disabled="modelActionDisabled"
            size="small"
            @click="emit('validate-questions')"
          >
            <svg
              width="13"
              height="13"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
              stroke-linejoin="round"
            ><path d="M9 11l3 3L22 4" /><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11" /></svg>
            <span>{{ $t('问题验证') }}</span>
          </a-button>
        </a-tooltip>

        <a-tooltip :title="needsModelReason || $t('按源表查看映射后的本体对象数据')">
          <a-button
            class="tb-btn"
            :disabled="previewActionDisabled"
            size="small"
            @click="emit('preview-data')"
          >
            <EyeOutlined />
            <span>{{ $t('数据预览') }}</span>
          </a-button>
        </a-tooltip>
        <!-- 用户 2026-10-19：导出入口已整体移到项目列表每行（与导入本体迁移包同处项目下拉），
             画布工具栏不再挂导出下拉。 -->

        <div
          v-if="isModeling"
          class="tb-modeling"
          @click="emit('show-modeling-progress')"
        >
          <span class="tb-modeling-dot" />
          <span>{{ modelingStep }}</span>
          <span class="tb-modeling-pct">{{ modelingProgress }}%</span>
        </div>

        <a-tooltip
          v-if="isModeling"
          :title="$t('取消当前建模')"
        >
          <a-button
            class="tb-btn tb-btn-cancel"
            size="small"
            danger
            @click="emit('cancel-modeling')"
          > {{ $t('取消') }} </a-button>
        </a-tooltip>
      </div>

      <div class="tb-right">
        <!-- Schema 变更提醒（文字标签，放在新建对象前） -->
        <div
          v-if="schemaChangeCount > 0"
          class="tb-change-tag"
          @click="emit('show-changes')"
        >
          <span class="tb-change-dot" />
          <span>{{ $t('有 \u007b0\u007d 个结构变更', [schemaChangeCount]) }}</span>
        </div>

        <a-tooltip :title="createObjectDisabledReason || $t('新建本体对象')">
          <a-button
            class="tb-btn icon-only"
            :disabled="!canCreateObject"
            size="small"
            @click="emit('create-object')"
          >
            <svg
              width="15"
              height="15"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
            ><rect
              x="3"
              y="3"
              width="18"
              height="18"
              rx="2"
            /><line
              x1="12"
              y1="8"
              x2="12"
              y2="16"
            /><line
              x1="8"
              y1="12"
              x2="16"
              y2="12"
            /></svg>
          </a-button>
        </a-tooltip>
        <a-tooltip :title="editStructureDisabledReason || $t('新建本体关系')">
          <a-button
            class="tb-btn icon-only"
            :disabled="!canEditStructure"
            size="small"
            @click="emit('create-relation')"
          >
            <svg
              width="15"
              height="15"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
            ><circle
              cx="5"
              cy="12"
              r="3"
            /><circle
              cx="19"
              cy="12"
              r="3"
            /><line
              x1="8"
              y1="12"
              x2="16"
              y2="12"
            /><polyline points="13 9 16 12 13 15" /></svg>
          </a-button>
        </a-tooltip>
        <span class="tb-divider" />
        <a-tooltip :title="$t('多人协作')">
          <a-button
            class="tb-btn icon-only"
            size="small"
            @click="emit('show-collaboration')"
          >
            <svg
              width="15"
              height="15"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
            ><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2" /><circle
              cx="9"
              cy="7"
              r="4"
            /><path d="M23 21v-2a4 4 0 0 0-3-3.87" /><path d="M16 3.13a4 4 0 0 1 0 7.75" /></svg>
          </a-button>
        </a-tooltip>
        <a-tooltip :title="$t('权限设置')">
          <a-button
            class="tb-btn icon-only"
            size="small"
            @click="emit('show-permissions')"
          >
            <svg
              width="15"
              height="15"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
            ><rect
              x="3"
              y="11"
              width="18"
              height="11"
              rx="2"
              ry="2"
            /><path d="M7 11V7a5 5 0 0 1 10 0v4" /></svg>
          </a-button>
        </a-tooltip>
        <span class="tb-divider" />
        <a-tooltip :title="$t('创建待提交版本')">
          <a-button
            class="tb-btn"
            :disabled="!hasModel"
            size="small"
            @click="emit('publish-version')"
          >
            <svg
              width="14"
              height="14"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
              stroke-linejoin="round"
            ><path d="M7 4h8a2 2 0 0 1 2 2v11" /><path d="M4 7h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V9a2 2 0 0 1 2-2Z" /><path d="M19 13V6" /><path d="M16 9l3-3 3 3" /></svg>
            <span>{{ $t('创建待提交版本') }}</span>
          </a-button>
        </a-tooltip>
        <span class="tb-divider" />
        <a-tooltip :title="$t('纳入公共模型库')">
          <a-button
            class="tb-btn icon-only"
            :disabled="!hasModel"
            size="small"
            @click="emit('import-to-library')"
          >
            <svg
              width="15"
              height="15"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
            ><path d="M4 7h16v13H4z" /><path d="M8 7V4h8v3" /><path d="M9 12h6" /><path d="M9 16h6" /></svg>
          </a-button>
        </a-tooltip>
      </div>
    </div>
  </div>
</template>

<style scoped>
.onto-toolbar {
  flex-shrink: 0;
}

.tb-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 12px;
  background: #f5f6f8;
  border-bottom: 1px solid #e2e8f0;
  gap: 8px;
  min-height: 36px;
}
.tb-left, .tb-right {
  display: flex;
  align-items: center;
  gap: 6px;
}

.tb-workbench-right {
  min-width: 0;
  display: flex;
  align-items: center;
}

.tb-workbench-right {
  justify-content: flex-end;
  gap: 6px;
}

.tb-utility-actions {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  min-height: 26px;
  margin-left: 2px;
  padding-left: 4px;
  border-left: 1px solid #e2e8f0;
}

.tb-utility-action-wrap {
  display: inline-flex;
}

/**
 * 预览 / 造样例 / 导出（用户九十二次反馈）：**竖排（图标在上、文字在下）改成横排（图标在左、文字在右）**。
 * 原因：竖排要 34px 高才放得下两行，把顶部那一条撑高 ⇒ 中间的「关系图谱 / 映射规则」TAB 看着偏下。
 * 横排只需 26px，且文字与图标同一基线，更紧凑、更像常规工具按钮。
 */
.tb-workbench-top :deep(.tb-utility-action.ant-btn) {
  width: auto;
  min-width: 0;
  height: 26px !important;
  display: inline-flex;
  flex-direction: row;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 0 8px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  box-shadow: none;
  color: #64748b;
  line-height: 1;
}

.tb-workbench-top :deep(.tb-utility-action.ant-btn:hover:not(:disabled)) {
  background: #f1f5ff;
  color: #4f46e5;
}

.tb-workbench-top :deep(.tb-utility-action.ant-btn:focus-visible) {
  outline: 2px solid #a5b4fc;
  outline-offset: 1px;
}

.tb-workbench-top :deep(.tb-utility-action.ant-btn:disabled) {
  background: transparent;
  color: #cbd5e1;
  opacity: 0.62;
}

.tb-workbench-top :deep(.tb-utility-action .anticon) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 14px;
  line-height: 1;
}

/* 取消 Ant 按钮默认的「图标与文字间距」（.ant-btn > .anticon + span 的
   margin-inline-start: 8px）：柱状（图标在上、文字在下）布局下该间距会把
   文字整体往右推，破坏水平居中。 */
.tb-workbench-top :deep(.tb-utility-action.ant-btn > .anticon + span) {
  margin-inline-start: 0;
}

.tb-utility-action__label {
  display: inline-block;
  width: auto;
  text-align: left;
  color: inherit;
  font-size: 11.5px;
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
}

@media (max-width: 1360px) {
  .tb-utility-actions {
    gap: 0;
    padding-left: 2px;
  }

  /* 窄屏回退成纯图标：横排下按钮本身已很矮，这里只收掉文字与左右内边距 */
  .tb-workbench-top :deep(.tb-utility-action.ant-btn) {
    width: 26px;
    min-width: 26px;
    height: 24px !important;
    gap: 0;
    padding: 0;
  }

  .tb-utility-action__label {
    display: none;
  }
}

.tb-modeling-menu {
  padding: 0 10px;
  border-color: #d8e0ee;
  background: #ffffff;
  color: #475569;
  font-weight: 600;
}

.tb-modeling-menu:hover {
  border-color: #c7d2fe;
  background: #f8faff;
  color: #4f46e5;
}

:global(.tb-modeling-dropdown-overlay .ant-dropdown-menu) {
  min-width: 284px;
  padding: 6px;
  border: 1px solid rgba(226, 232, 240, 0.92);
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.96);
  box-shadow: 0 14px 34px rgba(15, 23, 42, 0.12);
  backdrop-filter: blur(14px);
}

:global(.tb-modeling-dropdown-overlay .ant-dropdown-menu-item) {
  min-height: 42px;
  display: flex;
  align-items: center;
  padding: 6px 9px;
  border-radius: 9px;
  color: #1e293b;
  transition: background-color .14s ease, color .14s ease;
}

:global(.tb-modeling-dropdown-overlay .ant-dropdown-menu-title-content) {
  width: 100%;
  min-width: 0;
  display: grid;
  grid-template-columns: 28px minmax(0, 1fr);
  align-items: center;
  column-gap: 8px;
}

:global(.tb-modeling-dropdown-overlay .ant-dropdown-menu-item + .ant-dropdown-menu-item) {
  margin-top: 2px;
}

:global(.tb-modeling-dropdown-overlay .ant-dropdown-menu-item:hover) {
  background: linear-gradient(90deg, rgba(238, 242, 255, 0.78), rgba(248, 250, 252, 0.9));
}

:global(.tb-modeling-dropdown-overlay .ant-dropdown-menu-item-disabled) {
  opacity: 0.5;
}

.tb-modeling-steps {
  position: relative;
}

.tb-modeling-step-item {
  position: relative;
}

.tb-step-marker {
  position: relative;
  z-index: 1;
  width: 24px;
  height: 24px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 1px solid rgba(199, 210, 254, 0.9);
  border-radius: 999px;
  background: linear-gradient(180deg, #ffffff, #eef2ff);
  box-shadow: 0 5px 12px rgba(79, 70, 229, 0.08);
}

.tb-step-index {
  width: 22px;
  height: 22px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 999px;
  color: #4f46e5;
  font-size: 10px;
  font-weight: 800;
  line-height: 1;
}

.tb-step-copy {
  min-width: 0;
  display: grid;
  gap: 2px;
  text-align: left;
}

.tb-step-title {
  display: block;
  color: #111827;
  font-size: 13.5px;
  font-weight: 700;
  letter-spacing: 0;
  line-height: 17px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.tb-step-description {
  display: block;
  min-width: 0;
  color: #64748b;
  font-size: 11px;
  line-height: 14px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.tb-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  height: 28px;
  padding: 0 8px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
  color: #475569;
  cursor: pointer;
  transition: all .12s;
  white-space: nowrap;
}
.tb-btn:hover { border-color: #cbd5e1; color: #334155; background: #f8fafc; }
.tb-btn:disabled { opacity: 0.4; cursor: not-allowed; }

.tb-btn-modeling {
  background: linear-gradient(135deg, #4F46E5, #7C3AED);
  border-color: transparent;
  color: #fff;
  font-weight: 600;
  padding: 0 12px;
  box-shadow: 0 1px 4px rgba(79, 70, 229, 0.2);
}
.tb-btn-modeling:hover:not(:disabled) {
  background: linear-gradient(135deg, #6366F1, #8B5CF6);
  color: #fff;
  box-shadow: 0 2px 8px rgba(79, 70, 229, 0.4);
}
.tb-btn-modeling:disabled {
  opacity: 0.5;
  background: #e2e8f0;
  color: #94a3b8;
  box-shadow: none;
}
.tb-btn-regen { background: #ffffff; border-color: #dbe2ea; color: #334155; }
.tb-btn-regen:hover { background: #f8fafc; }
.tb-btn-validation { background: #ffffff; border-color: #dbe2ea; color: #334155; }
.tb-btn-validation:hover { background: #f8fafc; }

/* 纯图标按钮 */
.tb-btn.icon-only {
  width: 28px;
  min-width: 28px;
  padding: 0;
  justify-content: center;
  gap: 0;
}
.tb-btn.icon-only svg {
  flex-shrink: 0;
}
.tb-btn-ai { background: #ffffff; border-color: #dbe2ea; color: #334155; }
.tb-btn-ai:hover { background: #f8fafc; }
.tb-btn-cancel { height: 28px; }
.tb-divider {
  width: 1px; height: 20px; background: #e2e8f0; margin: 0 2px;
}

.tb-separator {
  display: flex;
  align-items: center;
  gap: 4px;
  margin: 0 4px;
}
.tb-sep-label {
  font-size: 10px;
  color: #94a3b8;
  font-weight: 500;
  white-space: nowrap;
}
.tb-separator::before,
.tb-separator::after {
  content: '';
  width: 1px;
  height: 16px;
  background: #e2e8f0;
}
.tb-separator::before { margin-right: 2px; }
.tb-separator::after { margin-left: 2px; }

.tb-btn-sm {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  font-size: 11px;
  height: 24px;
  padding: 0 6px;
  color: #94a3b8;
  transition: color .12s;
  white-space: nowrap;
}
.tb-btn-sm:hover { color: #4f46e5; }

.tb-modeling {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: #475569;
  cursor: pointer;
  padding: 2px 8px;
  border-radius: 4px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
}
.tb-modeling-dot {
  width: 6px; height: 6px; border-radius: 50%;
  background: #64748b; animation: pulse 1.2s infinite;
}
.tb-modeling-pct { font-weight: 500; }
@keyframes pulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.3; } }

/* 变更提醒文字标签 */
.tb-change-tag {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  height: 28px;
  padding: 0 10px;
  border-radius: 6px;
  background: #fef2f2;
  border: 1px solid #fecaca;
  color: #dc2626;
  cursor: pointer;
  white-space: nowrap;
  font-weight: 500;
  transition: all .15s;
}
.tb-change-tag:hover {
  background: #fee2e2;
  border-color: #fca5a5;
  color: #b91c1c;
}
.tb-change-dot {
  width: 6px; height: 6px; border-radius: 50%;
  background: #ef4444;
  animation: pulse 1.2s infinite;
  flex-shrink: 0;
}

.lifecycle-status-trigger {
  min-width: 0;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 9px;
  border: 1px solid #dbe2ea;
  border-radius: 6px;
  background: #f8fafc;
  color: #475569;
  cursor: pointer;
  font: inherit;
  font-size: 12px;
  line-height: 1;
}

.lifecycle-status-trigger:hover {
  border-color: #a5b4fc;
  background: #eef2ff;
  color: #3730a3;
}

.lifecycle-status-trigger__dot {
  width: 7px;
  height: 7px;
  flex: 0 0 auto;
  border-radius: 50%;
  background: #64748b;
}

.lifecycle-status-trigger--warn .lifecycle-status-trigger__dot { background: #d97706; }
.lifecycle-status-trigger--ready .lifecycle-status-trigger__dot { background: #059669; }
.lifecycle-status-trigger--published .lifecycle-status-trigger__dot { background: #2563eb; }
.lifecycle-status-trigger--changed .lifecycle-status-trigger__dot { background: #4f46e5; }

.lifecycle-publish-trigger {
  height: 28px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 0 9px;
  border: 1px solid #4f46e5;
  border-radius: 6px;
  background: #4f46e5;
  color: #fff;
  cursor: pointer;
  font: inherit;
  font-size: 12px;
  font-weight: 700;
  line-height: 1;
  white-space: nowrap;
}

.lifecycle-publish-trigger:hover:not(:disabled) {
  border-color: #4338ca;
  background: #4338ca;
}

.lifecycle-publish-trigger:disabled {
  border-color: #cbd5e1;
  background: #e2e8f0;
  color: #94a3b8;
  cursor: not-allowed;
}
</style>

<style scoped>
/* 显示模式切换（关系图谱 / 业务流程）：沿用资料库那套「灰底轨道 + 白色活动胶囊」 */
.tb-view-tabs {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  min-height: 30px;
  padding: 2px;
  border-radius: 8px;
  background: #f1f5f9;
}
.tb-view-tab {
  min-height: 26px;
  padding: 0 12px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #64748b;
  cursor: pointer;
  font-size: 12.5px;
  font-weight: 500;
  white-space: nowrap;
  transition: background .12s, color .12s;
}
.tb-view-tab:hover:not(.active) { background: rgba(255, 255, 255, .7); color: #4338ca; }
.tb-view-tab.active {
  background: #fff;
  color: #4f46e5;
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(15, 23, 42, .06);
}
</style>

<style scoped>
/* 2026-10-20（用户真机）：**中栏拉大 → 右栏图谱变窄时，顶栏右侧「预览」被挤出可视区**。
   根因：WorkbenchCanvasHeader 用的是三列 grid（identity 的 max-content + primary 最小 180 + actions 的 max-content），
   列宽总和超过容器时整个 grid 向右溢出；右侧 actions 恰好首当其冲被裁掉（顶栏父级 overflow:hidden）。
   口径：**动作区永远优先**——顶栏改成 flex：actions 不可压缩，primary 占剩余宽度且可横向滚动，
   identity 可收缩/在窄容器里隐藏；窄容器里预览退化为纯图标。禁止左侧竖条口径不变。 */
.onto-toolbar .tb-workbench-top {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 12px;
}
.tb-workbench-top :deep(.workbench-canvas-header__identity) {
  flex: 0 1 auto;
  min-width: 0;
  overflow: hidden;
}
.tb-workbench-top :deep(.workbench-canvas-header__primary) {
  flex: 1 1 auto;
  min-width: 0;
  justify-content: center;
  overflow-x: auto;
  scrollbar-width: none;
}
.tb-workbench-top :deep(.workbench-canvas-header__primary)::-webkit-scrollbar { display: none; }
.tb-workbench-top :deep(.workbench-canvas-header__actions) {
  flex: 0 0 auto;
  margin-left: auto;
}
@container (max-width: 480px) {
  .onto-toolbar .tb-workbench-top {
    gap: 6px;
    padding: 0 8px;
  }
  .tb-workbench-top :deep(.workbench-canvas-header__identity) { display: none; }
  .tb-workbench-top :deep(.workbench-canvas-header__primary) { justify-content: flex-start; }
  .tb-utility-actions {
    gap: 0;
    padding-left: 0;
  }
  .tb-workbench-top :deep(.tb-utility-action.ant-btn) {
    width: 28px;
    min-width: 28px;
    height: 26px !important;
    gap: 0;
    padding: 0;
  }
  .tb-utility-action__label { display: none; }
}
</style>
