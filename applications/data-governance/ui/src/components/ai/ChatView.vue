<template>
  <div
    class="chat-panel"
    :class="`surface-${surface}`"
  >
    <div class="chat-scroll-shell">      <div
        ref="scrollRef"
        class="chat-scroll"
        @wheel.passive="handleChatWheel"
        @scroll.passive="handleChatScroll"
      >
      <!-- 历史会话加载中（用户 2026-09-25）：切到历史会话时先显示"加载历史中"，
           不要闪出空白占位页；空白页只在开启/新对话这类"确实没有历史"的情况下出现。 -->
      <div
        v-if="historyLoading"
        class="chat-history-loading"
        role="status"
        aria-live="polite"
      >
        <span class="chat-history-loading-spinner" aria-hidden="true" />
        <span class="chat-history-loading-text">{{ $t('加载历史中…') }}</span>
      </div>

      <div
        v-else-if="!turns.length && !showPending"
        class="chat-empty"
        :class="{ 'workspace-empty': showWorkspaceEmptyState }"
      >
        <AiWorkspaceEmptyState
          v-if="showWorkspaceEmptyState"
          :variant="emptyVariant"
          :project-id="projectId"
          @select-prompt="applyEmptyPrompt"
          @modeling-action="$emit('modelingAction', $event)"
          @auto-send="$emit('autoSend', $event)"
        />
        <template v-else>
          <div class="empty-title">{{ emptyTitle }}</div>
          <div class="empty-hint">{{ emptyHint }}</div>
        </template>
      </div>

      <div
        v-if="hasEarlierHistory && !historyLoading"
        class="chat-load-earlier"
        role="status"
      >
        <button
          type="button"
          class="chat-load-earlier-btn"
          :disabled="loadingEarlier"
          @mousedown.prevent
          @click="requestLoadEarlier"
        >
          <LoadingOutlined v-if="loadingEarlier" />
          <ClockCircleOutlined v-else />
          <span>{{ loadingEarlier ? $t('正在加载更早的记录…') : $t('加载更早的记录') }}</span>
        </button>
        <span class="chat-load-earlier-hint">{{ $t('当前只加载了最近的记录，往上翻不会丢当前位置') }}</span>
      </div>

      <div
        v-for="turn in turns"
        :key="turn.id"
        class="chat-turn"
        :data-chat-turn-id="turn.id"
      >
        <ChatMessage
          v-for="item in userItems(turn)"
          :key="item.id"
          :message="toUserMessage(item)"
        />

        <div v-if="hasAssistantTurn(turn)" class="assistant-turn">
          <div class="assistant-body">
            <!-- 用户 2026-09-30：**去掉 AI 回复前的「AI」前缀**（对齐 deepseek-harness 的极简口径）。 -->
            <div
              v-if="assistantFlowItems(turn).length"
              class="assistant-bubble"
            >
              <div class="assistant-flow">

                <!-- 用户 2026-09-30（第二版）：**过程折叠行** ——
                     ① 只在这一轮**完全结束**后才出现（进行中不显示，用户看得到实时过程）；
                     ② 行内**只有「过程」两个字 + 一个 chevron**：不写"正在处理/已完成"，不用绿点黄点（都无意义）；
                     ③ 收起的是"最后一条回答之前的全部内容"（工具卡片 **和中间的叙事文字**），点开即展开。 -->
                <button
                  v-if="canCollapseProcess(turn) && collapsibleProcessItems(turn).length"
                  type="button"
                  class="assistant-process-toggle"
                  :class="{ 'is-expanded': isProcessExpanded(turn) }"
                  :aria-expanded="isProcessExpanded(turn)"
                  :title="isProcessExpanded(turn) ? $t('收起过程') : $t('查看过程')"
                  @click="toggleProcess(turn)"
                >
                  <span class="assistant-process-label">{{ $t('过程') }}</span>
                  <span class="assistant-process-meta">
                    {{ $t('{0} 步', [processStepCount(turn)]) }}
                    <template v-if="processDurationText(turn)"> · {{ processDurationText(turn) }}</template>
                  </span>
                  <span class="assistant-process-chevron" aria-hidden="true" />
                </button>

                <template
                  v-for="item in displayFlowItems(turn)"
                  :key="item.id"
                >
                  <section
                    v-if="item.flowKind === 'reasoning'"
                    class="assistant-reasoning"
                    :data-chat-message-id="item.id"
                    :class="{ 'is-running': item.status === 'running' }"
                  >
                    <button
                      class="reasoning-toggle"
                      :class="{ 'is-expanded': isReasoningExpanded(item) }"
                      type="button"
                      :aria-expanded="isReasoningExpanded(item)"
                      :aria-controls="`reasoning-content-${item.id}`"
                      :title="isReasoningExpanded(item) ? $t('收起思考过程') : $t('查看思考过程')"
                      @click="toggleReasoning(item)"
                    >
                      <span class="reasoning-status-dot" aria-hidden="true" />
                      <span>{{ item.status === 'running' ? $t('正在思考') : $t('已完成思考') }}</span>
                      <span class="reasoning-chevron" aria-hidden="true" />
                    </button>
                    <div
                      v-show="isReasoningExpanded(item)"
                      :id="`reasoning-content-${item.id}`"
                      class="reasoning-content markdown-body"
                      v-html="renderMarkdown(item.content || '')"
                    />
                  </section>

                  <div
                    v-else-if="item.flowKind === 'output'"
                    class="assistant-output markdown-body"
                    :data-chat-message-id="item.id"
                    :class="{ streaming: item.status === 'running' }"
                  >
                    <div v-html="renderMarkdown(item.content || item.summary || '')" />
                  </div>

                  <div
                    v-else-if="item.blockKind === 'user_response'"
                    class="assistant-user-response"
                    :data-chat-message-id="item.id"
                  >
                    <div class="assistant-user-response-head">
                      <span class="assistant-user-response-label">{{ $t('你') }}</span>
                      <span class="assistant-user-response-time">{{ formatTime(item.timestamp) }}</span>
                    </div>
                    <ul
                      v-if="userResponseRows(item).length"
                      class="assistant-user-response-qa"
                    >
                      <li
                        v-for="row in userResponseRows(item)"
                        :key="row.id"
                        class="assistant-user-response-qa-row"
                      >
                        <span class="qa-question">{{ row.label }}</span>
                        <span
                          class="qa-answer"
                          :class="{ 'is-skipped': row.skipped }"
                        >{{ row.value || $t('（未填写）') }}</span>
                      </li>
                    </ul>
                    <span v-else class="assistant-user-response-content">{{ item.content || item.summary || '' }}</span>
                  </div>

                  <HarnessAskCard
                    v-else-if="item.blockKind === 'interaction' && !isCredentialItem(item)"
                    :data-chat-message-id="item.id"
                    :item="item"
                    :active="!readOnly && isActiveInterrupt(item)"
                    :busy="isAskSubmissionBusy(item)"
                    :submit-error="askErrorForItem(item)"
                    :render-markdown="renderMarkdown"
                    :format-timestamp="formatTime"
                    @submit="emitResume(item, $event)"
                    @cancel="$emit('stop')"
                  />

                  <HarnessApiCredentialCard
                    v-else-if="item.blockKind === 'interaction' && isCredentialItem(item)"
                    :data-chat-message-id="item.id"
                    :item="item"
                    :project-id="projectId"
                    :active="!readOnly && isActiveInterrupt(item)"
                    :busy="isAskSubmissionBusy(item)"
                    :submit-error="askErrorForItem(item)"
                    @submit="emitCredentialResume(item, $event)"
                    @cancel="$emit('stop')"
                  />

                  <div
                    v-else-if="item.blockKind === 'context_compaction'"
                    class="context-compaction-marker"
                    :data-chat-message-id="item.id"
                  >
                    <details class="context-compaction-details">
                      <summary class="context-compaction-summary">
                        <span class="context-compaction-icon" aria-hidden="true">⟳</span>
                        <span class="context-compaction-label">{{ item.title || $t('上下文已压缩') }}</span>
                        <span class="context-compaction-detail">{{ item.summary }}</span>
                      </summary>
                      <p class="context-compaction-body"> {{ $t('为控制上下文长度，系统自动裁剪/转存了较早的历史内容；本轮指令与关键上下文均完整保留。') }} </p>
                    </details>
                  </div>

                  <!-- 用户 2026-09-30：**不再把 `context_snapshot_created` 单独显示成一块** ——
                       它是每轮装配上下文都会产生的**内部管线事件**（本义「上下文已组装」，见 runtimeEvents 的默认标题），
                       渲染进信息流等于每轮加一条噪音；而「加载 Skill」本来就有专属步骤卡片
                       （`.assistant-inline-step-card.kind-skill`），两者重复。
                       此前这里还套着 `context-compaction-*` 的样式类、兜底文案写成「已加载 Skill」，视觉与语义都不对。
                       真正需要告知用户的是**上下文被压缩**（上面的 context_compaction 分支）。 -->
                  <div
                    v-else
                    class="assistant-inline-step-card"
                    :data-chat-message-id="item.id"
                    :class="[`kind-${item.blockKind}`, `status-${item.status || 'completed'}`, { 'is-running': item.status === 'running', 'is-compact-internal-card': isCompactInternalTool(item) }]"
                  >
                    <div class="process-main">
                      <div class="process-content">
                        <div class="process-head">
                          <span class="process-title">{{ item.title }}</span>
                          <span
                            v-if="nativeToolTarget(item)"
                            class="process-target"
                            :title="nativeToolTarget(item)"
                          >{{ nativeToolTarget(item) }}</span>
                          <LoadingOutlined v-if="item.status === 'running'" class="process-running" spin aria-hidden="true" />
                          <span class="process-time">{{ formatTime(item.timestamp) }}</span>
                        </div>
                      </div>
                    </div>

                    <div v-if="item.files?.length" class="chip-list">
                      <button
                        v-for="file in item.files"
                        :key="file.attachment_id || file.file_id || file.download_url || file.file_name"
                        class="file-chip"
                        type="button"
                        :title="file.file_name || file.name"
                        @click="downloadFile(file)"
                      >
                        {{ file.file_name || file.name }}
                      </button>
                    </div>

                    <ol v-if="todoItems(item).length" class="todo-list">
                      <li v-for="todo in todoItems(item)" :key="todo.index || todo.text" class="todo-item">
                        <span class="todo-index">{{ todo.index }}</span>
                        <span class="todo-text">{{ todo.text }}</span>
                        <span class="todo-status" :class="`status-${todo.status}`">{{ todoStatusText(todo.status) }}</span>
                      </li>
                    </ol>

                    <div v-if="mermaidPreviewVisible(item)" class="mermaid-preview">
                      <div
                        v-if="mermaidSvg(item)"
                        class="mermaid-svg"
                        v-html="mermaidSvg(item)"
                      />
                      <template v-else>
                        <p
                          v-if="mermaidErrors[mermaidKey(item)]"
                          class="mermaid-error-hint"
                        > {{ $t('链路图渲染失败：\u007b0\u007d（下面保留原始定义，可复制给 AI 重新生成）', [mermaidErrors[mermaidKey(item)]]) }} </p>
                        <p
                          v-else
                          class="mermaid-error-hint"
                        > {{ $t('正在渲染链路图…') }} </p>
                        <pre class="mermaid-source">{{ mermaidDiagram(item) }}</pre>
                      </template>
                    </div>

                    <button
                      v-if="hasDetail(item) && !hideDetailToggle(item)"
                      class="debug-toggle"
                      :class="{ expanded: expanded.has(item.id) }"
                      type="button"
                      :aria-label="expanded.has(item.id) ? $t('收起详情') : $t('查看详情')"
                      :title="expanded.has(item.id) ? $t('收起详情') : $t('查看详情')"
                      @click="toggleExpand(item.id)"
                    >
                      <span class="debug-toggle-arrow" aria-hidden="true" />
                    </button>

                    <div v-if="hasDetail(item) && !hideDetailToggle(item) && expanded.has(item.id)" class="process-debug">
                      <div class="debug-content">
                        <div v-for="section in detailSections(item)" :key="section.label" class="detail-section">
                          <div class="detail-label">{{ section.label }}</div>
                          <pre v-if="section.code" class="detail-value detail-pre">{{ section.value }}</pre>
                          <div v-else class="detail-value">{{ section.value }}</div>
                        </div>
                      </div>
                    </div>
                  </div>
                </template>
                <span v-if="assistantFlowItems(turn).some((item) => item.flowKind === 'output' && item.status === 'running')" class="cursor" />
              </div>

              <div class="assistant-meta">
                <span class="assistant-time">{{ formatTime(assistantTurnTime(turn)) }}</span>
                <span
                  v-if="aiReplyDurationLabel(turn)"
                  class="assistant-duration"
                  :title="$t('从发送消息到本轮 AI 回复结束')"
                >
                  {{ aiReplyDurationLabel(turn) }}
                </span>
                <!-- 每轮结束后的排查入口（用户 2026-10-29）：纯图标、弱化，复制本轮请求 ID。 -->
                <button
                  v-if="!isTurnRunning(turn) && turnTraceId(turn)"
                  class="assistant-trace-copy"
                  type="button"
                  :title="$t('复制本轮请求 ID（执行链 trace，可查执行链/监测中心）')"
                  :aria-label="$t('复制本轮请求 ID')"
                  @click.stop="copyTurnTraceId(turn)"
                >
                  <CopyOutlined />
                </button>
              </div>
            </div>
            <ArtifactGroupCard
              v-if="artifactGroupsForTurn(turn).length && !isTurnRunning(turn)"
              :groups="artifactGroupsForTurn(turn)"
            />
            <div
              v-if="latestModelRequestItem(turn) && !isActiveModelRequest(latestModelRequestItem(turn))"
              class="model-request-footer"
              :class="`state-${modelRequestState(latestModelRequestItem(turn))}`"
              :role="modelRequestState(latestModelRequestItem(turn)) === 'failed' ? 'alert' : 'status'"
              :aria-live="modelRequestState(latestModelRequestItem(turn)) === 'failed' ? 'assertive' : 'polite'"
            >
              <span class="model-request-footer-icon" aria-hidden="true">
                <LoadingOutlined v-if="['waiting', 'streaming'].includes(modelRequestState(latestModelRequestItem(turn)))" spin />
                <SyncOutlined v-else-if="modelRequestState(latestModelRequestItem(turn)) === 'retrying'" spin />
                <CheckCircleOutlined v-else-if="modelRequestState(latestModelRequestItem(turn)) === 'recovered'" />
                <WarningOutlined v-else />
              </span>
              <span class="model-request-footer-label">{{ modelRequestFooterLabel(latestModelRequestItem(turn)) }}</span>
              <span
                v-if="modelRequestFooterSummary(latestModelRequestItem(turn))"
                class="model-request-footer-summary"
              >
                {{ modelRequestFooterSummary(latestModelRequestItem(turn)) }}
              </span>
              <span
                v-if="modelRequestState(latestModelRequestItem(turn)) === 'failed' && modelRequestProviderMessage(latestModelRequestItem(turn))"
                class="model-request-footer-provider"
                :title="modelRequestProviderMessage(latestModelRequestItem(turn))"
              >
                {{ modelRequestProviderMessage(latestModelRequestItem(turn)) }}
              </span>
              <span
                v-if="modelRequestState(latestModelRequestItem(turn)) === 'failed' && modelRequestActions(latestModelRequestItem(turn)).length"
                class="model-request-footer-actions"
              >
                <button
                  v-for="action in modelRequestActions(latestModelRequestItem(turn))"
                  :key="action.key"
                  class="model-request-footer-action"
                  type="button"
                  :disabled="isModelRequestActionDisabled(action)"
                  @click="emitModelRequestAction(action, latestModelRequestItem(turn))"
                >
                  <ReloadOutlined v-if="action.key === 'retry'" />
                  <DashboardOutlined v-else-if="action.key === 'diagnostics'" />
                  <ApartmentOutlined v-else />
                  <span>{{ modelRequestActionLabel(action) }}</span>
                </button>
              </span>
            </div>
          </div>
        </div>
      </div>

        <!-- 用户 2026-10-20（真机）：**同一屏不要出现两处"在跑"的进度** ——
             底部任务 pill 已经在显示「第 N/M 步 + 当前步骤名」时，这里不再重复一行
             「执行中 · 正在接收回复」；没有任务计划时才用这行兜底。模型阶段那半句保留（信息更细）。 -->
        <div v-if="showRunningHint || activeModelRequest" class="thinking-line">
          <template v-if="showRunningHint">
            <span class="thinking-dots"><i /><i /><i /></span>
            <span class="thinking-label">{{ pendingLabel }}</span>
          </template>
          <span v-if="activeModelRequest" class="model-request-inline" role="status" aria-live="polite">
            <span class="model-request-phase-separator" aria-hidden="true">·</span>
            <span>{{ modelRequestPhaseLabel(activeModelRequest) }}</span>
          </span>
        </div>
      </div>

      <!-- 回到底部（用户 2026-09-25）：用户往上滑离底部时，在对话流右下角
           （输入框上方）出现一个圆形按钮，样式对齐 deepseek-harness 的 toBottom。
           注意必须放在消息滚动层内部：放到 chat-panel 那一层会落到输入框上面。 -->
      <Transition name="chat-to-bottom">
        <button
          v-if="!shouldAutoFollowLatest"
          class="chat-to-bottom"
          type="button"
          :aria-label="$t('回到底部')"
          :title="$t('回到底部')"
          @click="returnToBottom"
        >
          <svg
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            stroke-width="1.4"
            aria-hidden="true"
          >
            <path d="M4 6.5L8 10.5L12 6.5" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        </button>
      </Transition>

      <!-- 用户消息快捷跳转（用户 2026-09-25）：紧贴第二栏右侧，**且垂直居中于会话流区**。
           必须放在消息滚动层的容器里：它的定位祖先是那一层，top:50% 才是"相对会话区居中"；
           放到更外层的对话面板上会按整块面板（含底部输入区）居中，实测比会话区中心低 93px。 -->
      <nav
        v-if="showTurnNavigation"
        class="chat-turn-navigation"
        :aria-label="$t('用户消息导航')"
      >
        <div class="chat-turn-navigation-track">
          <button
            v-for="(item, index) in userTurnNavigationItems"
            :key="item.id"
            class="chat-turn-navigation-item"
            :class="{ active: index === activeTurnNavigationIndex }"
            type="button"
            :aria-label="$t('跳转到第 \u007b0\u007d 条用户消息', [index + 1])"
            :aria-current="index === activeTurnNavigationIndex ? 'true' : undefined"
            @pointerenter="showNavigationPreview(item, index, $event)"
            @pointerleave="hideNavigationPreview"
            @focus="showNavigationPreview(item, index, $event)"
            @blur="hideNavigationPreview"
            @click="scrollToUserTurn(item, index)"
          >
            <span class="chat-turn-navigation-tick" aria-hidden="true" />
          </button>
        </div>
      </nav>
    </div>


    <Teleport to="body">
      <Transition name="chat-turn-navigation-preview">
        <div
          v-if="hoveredTurnNavigation"
          class="chat-turn-navigation-preview"
          role="tooltip"
          :style="navigationPreviewStyle"
        >
          <span class="chat-turn-navigation-preview-index">
            {{ hoveredTurnNavigation.index + 1 }} / {{ userTurnNavigationItems.length }}
          </span>
          <span class="chat-turn-navigation-preview-text">
            {{ hoveredTurnNavigation.item.preview }}
          </span>
        </div>
      </Transition>
    </Teleport>

    <div v-if="!readOnly || taskProgress.visible" class="chat-footer">
      <GoalBar
        v-if="conversationId"
        :conversation-id="conversationId"
        :runtime-status="taskProgress.status"
        @goal-changed="emit('goalChanged')"
      />
      <QueueDock
        v-if="conversationId"
        :conversation-id="conversationId"
        :running="sending"
        @steer="onSteer"
      />
      <div v-if="taskProgress.visible" class="runtime-pill-row">
        <div v-if="taskProgress.visible" class="task-progress-wrap" ref="taskProgressWrapRef">
          <button
            class="task-progress-pill"
            type="button"
            :aria-label="$t('查看 AI 执行计划')"
            @click="taskPopoverOpen = !taskPopoverOpen"
          >
            <span class="task-dot" :class="`status-${taskProgress.status}`" aria-hidden="true" />
            <span class="task-step">{{ taskProgress.progressText }}</span>
            <span class="task-title">{{ taskProgress.latestTitle }}</span>
          </button>
          <div v-if="taskPopoverOpen" class="task-popover" role="dialog" :aria-label="$t('AI 计划')">
            <div class="task-popover-title">{{ $t('AI 计划') }}</div>
            <div class="task-step-list">
              <div
                v-for="step in taskProgress.steps"
                :key="step.id"
                class="task-step-row"
              >
                <span class="task-step-dot" :class="`status-${step.status}`" aria-hidden="true" />
                <div class="task-step-body">
                  <strong>{{ step.title }}</strong>
                  <span>{{ step.statusText }}</span>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
      <template v-if="!readOnly">
        <AiQuickActions
          v-if="!turns.length && Number(projectId || 0) > 0"
          @select-action="applyEmptyPrompt"
        />
        <!-- 回答后的推荐下一步（用户 2026-09-25）：不再挂在气泡下面，改为输入框上方的动态胶囊。
             理由：下一步动作就发生在输入框这里，放在这里不用回滚历史去找；气泡区也保持干净。 -->
        <div
          v-if="!readOnly && !sending && footerSuggestedQuestions.length"
          class="composer-suggestions"
        >
          <button
            v-for="question in footerSuggestedQuestions"
            :key="question"
            class="next-question-chip"
            type="button"
            @click="sendSuggestedQuestion(question)"
          >
            {{ question }}
          </button>
        </div>
        <ChatComposer
          v-model="input"
          :loading="sending"
          :conversation-id="conversationId"
          :waiting-for-user-input="waitingForUserInput"
          :ask-card-active="hasActiveAskCard"
          :auto-prefilled="autoPrefilledDraft"
          :surface-active="surfaceActive"
          :can-send-without-text="hasQueuedUpload && !waitingForUserInput"
          :upload-items="uploadItems"
          :context-refs="contextRefs"
          :mention-resource-suggestions="mentionResourceSuggestions"
          :mention-resource-total="mentionResourceTotal"
          :mention-resource-page-size="mentionResourcePageSize"
          @send="onSend"
          @queue="onQueue"
          @stop="$emit('stop')"
          @upload-files="$emit('uploadFiles', $event)"
          @remove-upload="$emit('removeUpload', $event)"
          @search-mention-resources="$emit('searchMentionResources', $event)"
          @open-skill-catalog="$emit('openSkillCatalog')"
          @add-context-ref="$emit('addContextRef', $event)"
          @remove-context-ref="$emit('removeContextRef', $event)"
          @draft-prefilled="markDraftAsAutoPrefilled"
        />
      </template>
      <!-- 输入框下方的用量统计条（对齐 deepseek-harness 的 composer stats）：
           上下文占用 / 会话 Token 总量 / 首 token / 输出速度；整条可点，
           点开 AI 执行链弹框看明细。没有用量时不占位。 -->
      <AiUsageStats
        v-if="showUsageStats"
        :stats="usageStats"
        :running="Boolean(sending)"
        :interactive="executionChainEnabled"
        @open-execution-chain="emit('openExecutionChain')"
      />
    </div>
  </div>
</template>

<script setup lang="ts">
import {
  ApartmentOutlined,
  CheckCircleOutlined,
  ClockCircleOutlined,
  CopyOutlined,
  DashboardOutlined,
  LoadingOutlined,
  ReloadOutlined,
  SyncOutlined,
  WarningOutlined,
} from '@ant-design/icons-vue'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import mermaid from 'mermaid'
import ChatMessage from './ChatMessage.vue'
import ChatComposer from './ChatComposer.vue'
import GoalBar from './GoalBar.vue'
import QueueDock from './QueueDock.vue'
import HarnessAskCard from './HarnessAskCard.vue'
import HarnessApiCredentialCard from './HarnessApiCredentialCard.vue'
import AiWorkspaceEmptyState from './AiWorkspaceEmptyState.vue'
import AiQuickActions from './AiQuickActions.vue'
import AiUsageStats from './AiUsageStats.vue'
import ArtifactGroupCard from './ArtifactGroupCard.vue'
import { formatAppTime, parseAppTimestamp } from '@/utils/time.js'
import { resolveAiReplyDuration } from '@/utils/aiReplyDuration.js'
import { copyText } from '@/utils/clipboard'
import {
  buildChatTurnNavigationItems,
  resolveActiveChatTurnIndex,
  resolveChatAutoFollow,
  resolveChatTurnScrollTop,
} from '@/utils/chatAutoScroll.js'
import { preserveEarlierHistoryAnchor } from '@/utils/chatScrollAnchor.js'
import { shouldRequestEarlierHistory } from '@/utils/chatEarlierHistory.js'
import { renderWorkbenchMarkdown } from '@/utils/workbenchMarkdown.js'
import { groupArtifactsForTurn as resolveArtifactGroups } from '@/utils/artifactGroups.js'
import { downloadProtectedFile } from '@/utils/protectedDownload'
import { normalizeAskStatus } from '@/utils/runtimeEvents.js'
// 工具参数 → 可读文本（用户 2026-10-27）：长命令会被平台截断成 {length, reason, preview} 信封，
// 旧代码 String(对象) 会渲染成 `[object Object]`；这里统一走安全格式化。
import { toolArgText, toolArgFullText } from '@/utils/toolArgText.js'
import { resolveAskAnswerRows } from '@/utils/askAnswer.js'
import { buildAiTaskProgressModel } from './aiTaskProgressModel.js'
import { buildAiMemoryStatusModel } from './aiMemoryStatusModel.js'
import {
  buildCredentialResumePayload,
  buildUserInputResumePayload,
  isWaitingForUserInput,
} from '@/stores/ai-workbench/runtimeLifecycle.js'
import { t } from '@/i18n'

mermaid.initialize({
  startOnLoad: false,
  // strict 会拒绝/剥离模型常写的 <br/> 等 HTML 标签，导致链路图整块渲染失败
  // （用户 2026-09-25 报 conv_2a051d6182f7 的链路图渲染不出来，大概率就是这类）；loose 允许它们。
  securityLevel: 'loose',
  theme: 'default',
  fontFamily: 'inherit',
  flowchart: { htmlLabels: true, useMaxWidth: true, curve: 'basis' },
})

const props = withDefaults(defineProps<{
  turns: any[]
  uploadItems?: any[]
  contextRefs?: any[]
  mentionResourceSuggestions?: any[]
  /** 服务端分页总数（@ 引用框）；未传时退回组件内客户端分页。 */
  mentionResourceTotal?: number
  /** 服务端分页每页条数（@ 引用框）。 */
  mentionResourcePageSize?: number
  agentState?: Record<string, any> | null
  sending?: boolean
  /**
   * 会话在**服务端**是否仍在跑（`runtime_status === 'running'`）—— 「最后一轮是否进行中」的权威信号。
   *
   * 用户 2026-10-16 真机：打开会话时最后一轮先是折叠的，闪一下后整轮展开且折叠入口消失，而倒数第二轮照旧折叠。
   * 原因就是判"在不在跑"用了**易失信号**（这一轮条目里有没有 `status === 'running'`）：补齐历史后
   * 会把早已结束的旧 running 条目带进最后一轮，于是被判成"还在跑" ⇒ 不折叠。
   */
  conversationRunning?: boolean
  loading?: boolean
  /** 正在拉取历史会话记录（此时显示"加载历史中"，不显示空白占位页）。 */
  historyLoading?: boolean
  /** 还有更早的历史没加载（长会话分页，2026-09-30）：显示顶部「加载更早」。 */
  hasEarlierHistory?: boolean
  /** 正在加载更早的历史（按钮转圈并禁用重复点击）。 */
  loadingEarlier?: boolean
  /** Opt-in only: a host that explicitly enables it requests older history near the top; disabled by default to avoid affecting other applications. */
  autoLoadEarlier?: boolean
  /** The previous older-history read failed; stop auto-triggering and keep the button for manual retry. */
  earlierHistoryError?: boolean
  projectId?: number | null
  prefill?: string
  emptyTitle?: string
  emptyHint?: string
  emptyVariant?: 'modeling' | 'sync' | null
  surface?: 'default' | 'side-panel'
  surfaceActive?: boolean
  readOnly?: boolean
  askError?: { requestId?: string; message?: string } | null
  askSubmittingId?: string
  conversationId?: string
  /** 会话用量投影（AI 对话框底部统计条），来自 store.workbenchUsageStats */
  usageStats?: Record<string, any> | null
  /** 宿主是否有 AI 执行链弹框：没有时统计条退化成纯读数 */
  executionChainEnabled?: boolean
  /** Hide the usage bar when the host has no usage projection and would only see a duplicate running placeholder. */
  showUsageStats?: boolean
}>(), {
  emptyTitle: t('格物 AI 助手'),
  emptyHint: t('描述你的数据需求，或上传文件作为当前会话上下文'),
  emptyVariant: null,
  surface: 'default',
  surfaceActive: true,
  readOnly: false,
  loading: false,
  conversationRunning: false,
  historyLoading: false,
  hasEarlierHistory: false,
  loadingEarlier: false,
  autoLoadEarlier: false,
  earlierHistoryError: false,
  usageStats: null,
  executionChainEnabled: true,
  showUsageStats: true,
})

const readOnly = computed(() => props.readOnly)

const emit = defineEmits<{
  (e: 'send', content: string): void
  (e: 'queue', content: string): void
  (e: 'steer', payload: { queueItemId: string; content: string; executionContext: Record<string, any> | null }): void
  (e: 'stop'): void
  (e: 'resume', payload: Record<string, any>): void
  (e: 'uploadFiles', files: File[]): void
  (e: 'removeUpload', id: string): void
  (e: 'searchMentionResources', payload: {
    query: string
    trigger: string
    page?: number
    page_size?: number
    resource_types?: string[]
  }): void
  (e: 'openSkillCatalog'): void
  (e: 'addContextRef', resource: any): void
  (e: 'removeContextRef', key: string): void
  (e: 'modelingAction', action: string): void
  (e: 'autoSend', action: Record<string, any>): void
  (e: 'modelRequestAction', payload: { action: Record<string, any>; item: any }): void
  (e: 'adviceActionSelected', action: Record<string, any>): void
  (e: 'composerDraftChange', value: string): void
  // 目标栏改了会话目标：后端会把这次变更记进对话流，外层需要重载会话把它显示出来
  (e: 'goalChanged'): void
  // 底部用量统计条被点击：外层打开 AI 执行链弹框
  (e: 'openExecutionChain'): void
  // 「加载更早」：长会话分页，外层去 store 里往前翻一页
  (e: 'loadEarlier'): void
}>()

const scrollRef = ref<HTMLElement | null>(null)
const shouldAutoFollowLatest = ref(true)
const activeTurnNavigationIndex = ref(0)
const hoveredTurnNavigation = ref<{ item: any; index: number } | null>(null)
const navigationPreviewStyle = ref<Record<string, string>>({})
let lastKnownScrollTop = 0
let turnNavigationSyncFrame: number | null = null
let programmaticTurnScroll: { target: number; follow: boolean } | null = null
let programmaticTurnScrollTimer: ReturnType<typeof setTimeout> | null = null
let programmaticScrollUntil = 0
let earlierAutoLoadArmed = false
let earlierRequestPending = false
let earlierAutoLoadGuardTimer: ReturnType<typeof setTimeout> | null = null
let earlierArmFirstFrame: number | null = null
let earlierArmSecondFrame: number | null = null
const input = ref('')
const hasAutoPrefillDraft = ref(false)
const expanded = ref(new Set<string>())
const expandedReasoning = ref(new Set<string>())
// 用户 2026-09-30：**过程区**（工具/步骤）的手动展开状态，按"轮 id"记 —— 与思考折叠同一套语义。
const expandedProcess = ref(new Set<string>())
const taskPopoverOpen = ref(false)
const memoryPopoverOpen = ref(false)
// 展开的记忆明细最多显示几条：其余只给"还有 N 条"提示，避免弹层被撑高溢出。
const memoryHintItemLimit = 5
const taskProgressWrapRef = ref<HTMLElement | null>(null)
const memoryStatusWrapRef = ref<HTMLElement | null>(null)
const renderedMermaid = ref<Record<string, string>>({})
const mermaidRenderFailed = ref(new Set<string>())
/** 渲染失败原因（key → 一行原因），用于界面上给提示，不再静默失败。 */
const mermaidErrors = ref<Record<string, string>>({})
const replyClock = ref(Date.now())
const uploadItems = computed(() => props.uploadItems || [])
const contextRefs = computed(() => props.contextRefs || [])
const mentionResourceSuggestions = computed(() => props.mentionResourceSuggestions || [])
const visibleUploadItems = computed(() => uploadItems.value.filter((item: any) => item.uploadStatus !== 'uploaded'))
const hasQueuedUpload = computed(() => uploadItems.value.some((item: any) => item.uploadStatus === 'queued'))
const hasPendingAskCards = computed(() => props.turns.some(turn => (
  assistantFlowItems(turn).some(item => item.blockKind === 'interaction' && isPendingAskItem(item))
)))
const hasActiveAskCards = computed(() => props.turns.some(turn => (
  assistantFlowItems(turn).some(item => item.blockKind === 'interaction' && isActiveInterrupt(item))
)))
const waitingForUserInput = computed(() => isWaitingForUserInput(
  props.agentState,
  props.agentState?.interrupt,
) || hasActiveAskCards.value || hasPendingAskCards.value)
const hasActiveAskCard = computed(() => {
  if (readOnly.value) return false
  return hasActiveAskCards.value
})
const showWorkspaceEmptyState = computed(() => !props.turns.length && Boolean(props.emptyVariant))
const hasActiveModelRequest = computed(() => props.turns.some((turn: any) => (
  Boolean(latestModelRequestItem(turn))
)))
const activeModelRequest = computed(() => {
  if (!props.sending) return null
  for (let index = props.turns.length - 1; index >= 0; index -= 1) {
    const item = latestModelRequestItem(props.turns[index])
    if (item && ['waiting', 'retrying', 'streaming', 'compacting'].includes(modelRequestState(item))) return item
  }
  return null
})
const activeReplyTurnId = computed(() => {
  if (!props.sending) return ''
  const latestTurn = props.turns[props.turns.length - 1]
  return hasAssistantTurn(latestTurn) ? String(latestTurn?.id || '') : ''
})
const showPending = computed(() => (
  props.sending
  || (props.loading && !props.turns.length)
))
const pendingLabel = computed(() => (
  props.loading && !props.turns.length ? t('正在加载会话...') : t('执行中')
))
const taskProgress = computed(() => buildAiTaskProgressModel(props.agentState || {}))
/**
 * 流内「执行中」是否还要显示：**底部任务 pill 已经在报「第 N/M 步」时就不再重复**
 * （用户 2026-10-20 真机：一屏上下两处进度，看着像两个状态）。
 * 「正在加载会话…」属于加载态、与任务进度无关，始终保留。
 */
const showRunningHint = computed(() => (
  showPending.value && !(taskProgress.value.visible && !(props.loading && !props.turns.length))
))
const memoryStatus = computed(() => buildAiMemoryStatusModel(props.agentState || {}))
const userTurnNavigationItems = computed(() => buildChatTurnNavigationItems(props.turns))
const showTurnNavigation = computed(() => !readOnly.value && userTurnNavigationItems.value.length > 0)
const chatScrollSignature = computed(() => {
  const recentTurns = props.turns.slice(-3).map((turn: any) => {
    const items = [
      ...sectionItems(turn, 'user'),
      ...sectionItems(turn, 'process'),
      ...sectionItems(turn, 'reasoning'),
      ...sectionItems(turn, 'output'),
      ...sectionItems(turn, 'review'),
    ]
    return [
      turn?.id || '',
      items.length,
      items.map((item: any) => [
        item?.id || '',
        item?.status || '',
        String(item?.content || item?.summary || '').length,
        item?.timestamp || '',
      ].join(':')).join('|'),
    ].join('#')
  })
  return [
    props.turns.length,
    recentTurns.join('||'),
    uploadItems.value.length,
    visibleUploadItems.value.length,
    props.sending ? 'sending' : 'idle',
  ].join('::')
})

/**
 * 对话只在本产品内进行：发送、知识提取、访谈都不再转交平台会话。
 * 平台入口统一放在平台自己的导航里，应用内不再二次跳转。
 */
function onSend() {
  const content = input.value.trim()
  const embed = typeof window === 'undefined' ? null : window.__DATAGOV_EMBED_CONTEXT__
  if (waitingForUserInput.value) {
    const payload = buildUserInputResumePayload(content, props.agentState?.interrupt)
    if (!payload) return
    emit('resume', payload)
  } else {
    if (!content && !hasQueuedUpload.value) return
    emit('send', content)
  }
  input.value = ''
  hasAutoPrefillDraft.value = false
}

function onQueue() {
  const content = input.value.trim()
  if (!content && !hasQueuedUpload.value) return
  emit('queue', content)
  input.value = ''
  hasAutoPrefillDraft.value = false
}

function onSteer(payload) {
  emit('steer', payload)
}

function sendSuggestedQuestion(question: string) {
  fillComposerDraft(question)
}

function applyEmptyPrompt(action: Record<string, any>) {
  fillComposerDraft(action?.prompt)
  emit('adviceActionSelected', action || {})
}

function fillComposerDraft(text: string) {
  const draftText = String(text || '').trim()
  if (!draftText) return
  hasAutoPrefillDraft.value = true
  input.value = draftText
  nextTick(() => {
    const el = scrollRef.value?.parentElement?.querySelector?.('.c-input') as HTMLElement | null
    el?.focus?.()
  })
}

const autoPrefilledDraft = computed(() => Boolean(hasAutoPrefillDraft.value && input.value.trim()))

function markDraftAsAutoPrefilled() {
  hasAutoPrefillDraft.value = true
}

function sectionItems(turn: any, kind: 'user' | 'process' | 'reasoning' | 'output' | 'review') {
  const section = Array.isArray(turn?.sections)
    ? turn.sections.find((entry: any) => entry?.kind === kind)
    : null
  return Array.isArray(section?.items) ? section.items : []
}

function userItems(turn: any) {
  return sectionItems(turn, 'user')
}

function processItems(turn: any) {
  return sectionItems(turn, 'process')
}

// 用户回答区块（user_response）：优先用持久化的结构化回答（answer + questions）
// 逐条展示「问题 → 答案」；无结构化数据时退回单行 content。
function userResponseRows(item: any) {
  const payload = item?.raw?.structured_payload
    || item?.structured_payload
    || {}
  return resolveAskAnswerRows(payload)
}

function artifactGroupsForTurn(turn: any) {
  return resolveArtifactGroups(turn)
}

function reasoningItems(turn: any) {
  return sectionItems(turn, 'reasoning')
}

function outputItems(turn: any) {
  return sectionItems(turn, 'output')
}

const latestSuggestionTurnId = computed(() => {
  // 只看**最后一条**回答：一旦出现新的用户/AI 消息，语境就变了，旧建议必须消失，
  // 等这一轮回答结束、后端重新生成建议后再显示（用户 2026-09-25）。
  const turns = props.turns || []
  const lastTurn = turns[turns.length - 1]
  if (!lastTurn) return ''
  return latestOutputItemWithSuggestions(lastTurn) ? (lastTurn?.id || '') : ''
})

function latestOutputItemWithSuggestions(turn: any) {
  const items = assistantFlowItems(turn)
    .filter((item: any) => item.flowKind === 'output' && suggestedNextQuestions(item).length)
  return items[items.length - 1] || null
}

/** 输入框上方的动态胶囊取数（用户 2026-09-25）：
 *  只在"最后一条回答刚生成完、且带着推荐下一步"时出现；任何新消息进来立刻消失。 */
const footerSuggestedQuestions = computed(() => {
  const turnId = latestSuggestionTurnId.value
  if (!turnId) return []
  const turn = (props.turns || []).find((item: any) => item?.id === turnId)
  return turn ? suggestedNextQuestions(latestOutputItemWithSuggestions(turn)) : []
})

function suggestedNextQuestions(item: any) {
  const raw = Array.isArray(item?.suggested_next_questions) ? item.suggested_next_questions : []
  return raw
    .map((entry: any) => {
      const candidate = typeof entry === 'string'
        ? entry
        : entry?.question || entry?.prompt || entry?.label || entry?.title || ''
      return typeof candidate === 'string' ? candidate.trim() : ''
    })
    .filter(Boolean)
    .slice(0, 4)
}

function hasAssistantTurn(turn: any) {
  return reasoningItems(turn).length > 0 || processItems(turn).length > 0 || outputItems(turn).length > 0
}

function assistantFlowItems(turn: any) {
  const items = [
    ...reasoningItems(turn)
      .filter((item: any) => item?.blockKind !== 'model_request')
      .map((item: any) => ({ ...item, flowKind: 'reasoning' })),
    ...outputItems(turn).map((item: any) => ({ ...item, flowKind: 'output' })),
    ...processItems(turn).map((processItem: any) => ({ ...processItem, flowKind: 'process' })),
  ].sort(compareFlowItems)

  // 用户 2026-09-30：`context_snapshot_created`（上下文已组装）是**每轮都会产生的内部管线事件**，
  // 不面向用户 —— 不再进入信息流。加载 Skill 已有专属步骤卡片（kind-skill），
  // 之前这里再单独显示一块既重复又每轮加噪音，且套错了 context-compaction 样式。
  // 真正需要告知用户的是**上下文被压缩**（context_compaction，仍保留）。
  return items.filter((item: any) => item?.blockKind !== 'context_snapshot')
}









/** 折叠块标题：轮数 + 会话总耗时（取首末轮全部流程项的时间戳之差）。 */


/** 折叠后显示的内容：会话最后一条回答（优先取 summary）的纯文本片段。 */






/** 折叠态只保留最终回答与思考过程；展开态与原来完全一致（不丢任何步骤卡渲染）。 */
/** 始终渲染该轮全部内容（用户 2026-09-25：去掉所有自动折叠）。 */
function askIdentityKeys(item: any) {
  const raw = item?.raw && typeof item.raw === 'object' ? item.raw : item || {}
  return [
    raw.ask_request_id,
    raw.request_id,
    raw.interrupt_id,
    raw.interruptId,
    raw.source_message_id,
    raw.sourceMessageId,
    item?.ask_request_id,
    item?.source_message_id,
  ].map((value: any) => String(value || '').trim()).filter(Boolean)
}

/** 全会话范围内"已经被回答过"的提问标识（user_response 的 structured_payload 带着它回答的是哪个提问）。 */
const answeredAskKeys = computed(() => {
  const keys = new Set<string>()
  for (const turn of (props.turns || [])) {
    for (const item of processItems(turn)) {
      if (item?.blockKind !== 'user_response') continue
      const payload = item?.raw?.structured_payload || item?.structured_payload || {}
      for (const value of [
        payload.ask_request_id,
        payload.request_id,
        payload.interrupt_id,
        payload.source_message_id,
      ]) {
        const key = String(value || '').trim()
        if (key) keys.add(key)
      }
    }
  }
  return keys
})

/**
 * 「这一轮的可见条目」——**每轮每次渲染只算一遍**，放进 Map 复用。
 *
 * 为什么必须缓存（用户 2026-10-16：不要省流量，要页面不卡）：模板里每个条目都会问一次
 * "这条要不要折叠"，判据要拿到整轮条目 ⇒ 不缓存就是**单轮 O(m²)**。实测 219 步的那一轮：
 * 展开卡 2691ms、折叠卡 2176ms。
 *
 * 边界（上一版做错的地方）：**只缓存"数据"，不缓存任何判断**——
 * `canCollapseProcess` / `isProcessItem` / `collapsibleProcessItems`（步数）/ `displayFlowItems`（渲染）
 * 仍是同一套函数、同一份事实源，所以"步数"与"内容"永远一致。
 */
const turnFlowItemsCache = computed<Map<string, any[]>>(() => {
  const map = new Map<string, any[]>()
  for (const turn of (props.turns || [])) {
    map.set(String((turn as any)?.id ?? ''), computeVisibleFlowItems(turn))
  }
  return map
})

function computeVisibleFlowItems(turn: any) {
  const items = assistantFlowItems(turn)
  // 已回复的 ASK 卡不再重复渲染（用户 2026-09-28）：用户的回答已经由 user_response 区块
  // 逐条展示「问题 → 回答」，ASK 卡再列一遍问题 + 徽章就是"拆开、占地翻倍、已回复重复"。
  // 判据：① 同轮内排在回答之前的提问（状态补丁可能滞后，不能依赖状态）；
  //      ② 跨轮——回答消息的 structured_payload 带着它回答的是哪个提问（ask_request_id /
  //         interrupt_id / source_message_id），命中就把那张卡藏起来；用户回复后又追问的
  //         提问不在集合里，会照常渲染。
  const turnAnswerIndex = items.findIndex((item: any) => item?.blockKind === 'user_response')
  const answered = answeredAskKeys.value
  return items.filter((item: any, index: number) => {
    if (item?.blockKind !== 'interaction' || isCredentialItem(item)) return true
    if (isActiveInterrupt(item)) return true
    if (askIdentityKeys(item).some((key: string) => answered.has(key))) return false
    return !(turnAnswerIndex >= 0 && index < turnAnswerIndex)
  })
}

function visibleFlowItems(turn: any) {
  return turnFlowItemsCache.value.get(String(turn?.id ?? '')) || []
}





function latestModelRequestItem(turn: any) {
  const items = reasoningItems(turn)
    .filter((item: any) => item?.blockKind === 'model_request')
    .sort(compareFlowItems)
  const latest = items[items.length - 1] || null
  if (!latest) return null
  const state = modelRequestState(latest)
  if (!['waiting', 'retrying', 'streaming', 'compacting', 'failed', 'recovered'].includes(state)) return null
  if (hasNewerAssistantExecution(turn, latest)) {
    return null
  }
  return latest
}

function hasNewerAssistantExecution(turn: any, modelRequest: any) {
  const requestSourceId = modelRequestExecutionSource(modelRequest)
  if (!requestSourceId) return false
  return assistantFlowItems(turn).some((item: any) => {
    const itemSourceId = modelRequestExecutionSource(item)
    return compareFlowItems(item, modelRequest) > 0
      && Boolean(itemSourceId)
      && itemSourceId !== requestSourceId
  })
}

function modelRequestState(item: any) {
  return String(item?.display?.state || item?.raw?.state || item?.status || 'waiting').trim().toLowerCase()
}

function isActiveModelRequest(item: any) {
  return Boolean(item && ['waiting', 'retrying', 'streaming', 'compacting'].includes(modelRequestState(item)))
}

function modelRequestPhaseLabel(item: any) {
  const labels: Record<string, string> = {
    waiting: t('等待模型响应'),
    streaming: t('正在接收回复'),
    retrying: t('模型重试中'),
    // provider 报上下文超长后平台自动压缩并重试同一轮（2026-09-29）：
    // 这段不能显示成"请求失败"，否则用户以为整轮白跑了。
    compacting: t('正在压缩上下文'),
  }
  return labels[modelRequestState(item)] || t('模型处理中')
}

function modelRequestFooterLabel(item: any) {
  const state = modelRequestState(item)
  const fallback: Record<string, string> = {
    waiting: t('等待响应'),
    streaming: t('生成中'),
    retrying: t('重试中'),
    compacting: t('压缩中'),
    recovered: t('已恢复'),
    failed: t('请求失败'),
  }
  return String(
    item?.display?.compact_label
    || item?.raw?.display?.compact_label
    || fallback[state]
    || t('模型状态'),
  ).trim()
}

function modelRequestFooterSummary(item: any) {
  const base = String(
    item?.display?.compact_summary
    || item?.raw?.display?.compact_summary
    || '',
  ).trim()
  // 上下文压缩提示：当本轮模型调用前发生了裁剪/转存/摘要式压缩，在"生成中"指示器里
  // 追加用户可见的压缩摘要（对齐 deepseek-harness 的 compaction 显示）。
  const compaction = item?.display?.context_compaction || item?.raw?.display?.context_compaction
  if (compaction) {
    const summarized = Number(compaction?.summarized_message_count || 0)
    const savedTokens = Number(compaction?.saved_estimated_tokens || 0)
    const pruned = Number(compaction?.pruned_tool_result_count || 0)
    const artifact = Number(compaction?.artifact_count || 0)
    const offloaded = Number(compaction?.offloaded_user_message_count || 0)
    const parts: string[] = []
    if (summarized > 0) {
      parts.push(savedTokens > 0
        ? t('已压缩 {0} 条历史记录（约省 {1} tokens）', [summarized, savedTokens])
        : t('已压缩 {0} 条历史记录', [summarized]))
    }
    if (pruned > 0) parts.push(t('已裁剪 {0} 个历史工具结果', [pruned]))
    if (artifact > 0) parts.push(t('已转存 {0} 个大结果', [artifact]))
    if (offloaded > 0) parts.push(t('已转存 {0} 条长消息', [offloaded]))
    if (parts.length > 0) {
      const notice = t('上下文已压缩：{0}', [parts.join('、')])
      return base ? `${base} · ${notice}` : notice
    }
  }
  return base
}

function modelRequestProviderMessage(item: any) {
  return String(
    item?.display?.provider_message
    || item?.raw?.display?.provider_message
    || '',
  ).trim()
}

function modelRequestActions(item: any) {
  const actions = item?.display?.actions || item?.raw?.display?.actions || []
  return Array.isArray(actions) ? actions.filter((action: any) => action?.key) : []
}

function modelRequestActionLabel(action: any) {
  const labels: Record<string, string> = {
    retry: t('重试'),
    diagnostics: t('诊断'),
    execution_detail: t('详情'),
  }
  return String(labels[action?.key] || action?.label || t('处理'))
}

function isModelRequestActionDisabled(action: any) {
  return action?.key === 'retry' && Boolean(props.sending)
}

function emitModelRequestAction(action: Record<string, any>, item: any) {
  if (isModelRequestActionDisabled(action)) return
  emit('modelRequestAction', { action, item })
}

function modelRequestExecutionSource(item: any) {
  return String(
    item?.raw?.source_message_id
    || item?.raw?.sourceMessageId
    || item?.source_message_id
    || item?.sourceMessageId
    || '',
  ).trim()
}

function toUserMessage(item: any) {
  return {
    id: item.id,
    role: 'user',
    content: item.content || item.summary || '',
    files: item.files || [],
    contextItems: item.contextItems || [],
    timestamp: item.timestamp || '',
  }
}

function renderMarkdown(content: string) {
  return renderWorkbenchMarkdown(content)
}

function isReasoningExpanded(item: any) {
  return item.status === 'running' || expandedReasoning.value.has(item.id)
}

/**
 * 用户 2026-09-30（**确定性门槛，不做文案猜测**）：
 * 只有平台**明确给出了这一轮的最终总结**（`done.final_summary` → 投影到 `turn.finalSummary`）时，才允许把过程收起。
 * 为空的情形（被用户中断、等待用户输入、没有总结）→ **整轮保持展开**。
 * 依据：`conv_9c76c88cdcdc` 的 done 事件是 `execution_status=ended, reason=user_stopped, final_summary=空`，
 * 而当时外面留下的是一句"我先建立会话目标，然后开问第1阶段"的过程性叙述 —— 那种就不该折叠。
 */
/**
 * 用户 2026-09-30（**粘性上锁**）：一旦判定"这一轮可折叠"，之后即使条目列表抖动
 * （最典型：点「加载更早的记录」后 `props.turns` 变化、`visibleFlowItems` 重新分组），
 * 也**不再翻转回"不折叠"** —— 否则已经收起的过程会突然全部展开（用户报的真实症状）。
 * 只在首次判定为可折叠时上锁；运行中 / 条目不足两条 / 末尾不是回答，仍按原判据不放行。
 */
const stickyCollapsibleTurnKeys = new Set<string>()

function canCollapseProcess(turn: any) {
  const key = String(turn?.id ?? '')
  // 用户 2026-10-14（真机复现的 BUG）：**运行中一律不折叠，优先级高于"粘性上锁"**。
  // 症状：这一轮 AI 先问用户问题（末尾是 output ⇒ 判为可折叠并入锁），用户回答后**同一轮继续跑**，
  // 上锁让本函数直接 return true、**跳过了 isTurnRunning 判断** ⇒ 过程块在"仍在接收回复"时就被收起，
  // 用户看不到正在进行的步骤（截图：底部还在「执行中 · 正在接收回复」，上面却已折叠成「过程 12 步」）。
  // 注意：粘性上锁要防的是"条目列表抖动导致已收起的过程突然全部展开"（那时该轮**没在跑**），
  // 因此把 running 判断放在最前面不会重新引入那个问题。
  if (isTurnRunning(turn)) return false
  const items = visibleFlowItems(turn)
  // 等待回答只是暂停。同轮恢复前保持过程展开，优先于历史折叠缓存。
  const waiting = isWaitingForUserInput(props.agentState, props.agentState?.interrupt)
  if (items.some(isPendingAskItem) || (waiting && isLastTurn(turn))) return false
  if (key && stickyCollapsibleTurnKeys.has(key)) return true
  if (items.length < 2) return false
  const collapsible = items[items.length - 1]?.flowKind === 'output'
  if (collapsible && key) stickyCollapsibleTurnKeys.add(key)
  return collapsible
}

/**
 * 用户 2026-09-30（终版）：**只保留"这一轮的最后一条回答（output）"，其余全部收起** ——
 * 工具卡片、工具之间的叙事文字、思考，一起进「过程」。
 * ⇒ 一轮正常结束后，外面只剩：那最后一句回答 + 一行「过程」。
 * **前置条件**：`canCollapseProcess(turn)` 为真；否则什么都不折（整轮展开）。
 */
function isProcessItem(turn: any, item: any, index: number) {
  if (!canCollapseProcess(turn)) return false
  const items = visibleFlowItems(turn) || []
  return index < items.length - 1
}

/**
 * 该轮是否仍在进行（用户 2026-09-30 修的 BUG：会话还没结束就跳出了「过程」折叠行）。
 *
 * 原实现只看"该轮条目里有没有 `status === 'running'`" —— 但**流式正文/叙事条目**并不带这个状态，
 * 所以一轮明明还在接收回复（底部「执行中 · 正在接收回复」还在转 🔵），这里却判成"已结束"，过程行提前冒出来。
 * 现在改成**优先用与底部指示器同一个权威信号** `activeReplyTurnId`（= `props.sending` 时指向最后那一轮），
 * 再兜底看条目状态；两者任一成立即视为"未结束"，过程行不显示、也不折叠。
 */
function isLastTurn(turn: any) {
  const turns = props.turns || []
  return String(turn?.id ?? '') === String(turns[turns.length - 1]?.id ?? '')
}

function isTurnRunning(turn: any) {
  // 只有**最后一轮**可能"还在跑"；其余轮次永远按已结束处理。
  if (!isLastTurn(turn)) return false
  // 权威信号：客户端正在发（sending）或**服务端说这个会话还在跑**（conversationRunning）。
  // 不再看"条目里有没有 running 状态"—— 补齐历史后旧 running 条目会把已结束的最后一轮误判成"在跑"，
  // 表现为打开会话时最后一轮闪一下后整轮展开、折叠入口消失（用户 2026-10-16 真机）。
  return Boolean(props.sending || props.conversationRunning)
}

/** 过程区是否展开：默认**收起**；只有用户手动展开过才展开（不再有"运行中恒展开"这一档）。 */
function isProcessExpanded(turn: any) {
  return expandedProcess.value.has(String(turn?.id ?? ''))
}

function toggleProcess(turn: any) {
  const key = String(turn?.id ?? '')
  const next = new Set(expandedProcess.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  expandedProcess.value = next
}

/** 该轮**可折叠**的"过程"条目（决定是否显示折叠行）—— 刻意避开本文件已有的 `processItems`（那是"工具步骤"口径）。 */
function collapsibleProcessItems(turn: any) {
  const items = visibleFlowItems(turn) || []
  return items.filter((item: any, index: number) => isProcessItem(turn, item, index))
}

/** 折叠行上的"步数"：被收起的过程条目数（确定性，来自条目本身）。 */
function processStepCount(turn: any) {
  return collapsibleProcessItems(turn).length
}

/**
 * 折叠行上的"耗时"：**与轮尾那条耗时同源**（用户 2026-09-30 拍板："底部的耗时才是精准的"）。
 *
 * 历史：这里最初自己算"过程条目时间戳的首尾差"，与底部不一致
 * （真机例子：折叠行「4 秒」vs 轮尾「27 秒」—— 因为过程条目只覆盖了其中一段）。
 * 现在直接复用 `aiReplyDurationLabel(turn)`（= `resolveAiReplyDuration({startedAt, completedAt, running})`，
 * 语义为"从发出消息到本轮 AI 回复结束"），保证**数值与格式完全一致**。
 */
function processDurationText(turn: any) {
  return aiReplyDurationLabel(turn)
}

/**
 * 该轮**实际渲染**的条目：过程条目按折叠状态整批过滤（收起时不渲染）；最后一条回答及其后的条目永远渲染。
 */
function displayFlowItems(turn: any) {
  const items = visibleFlowItems(turn) || []
  const expanded = isProcessExpanded(turn)
  return items.filter((item: any, index: number) => (isProcessItem(turn, item, index) ? expanded : true))
}

function toggleReasoning(item: any) {
  if (item.status === 'running') return
  const next = new Set(expandedReasoning.value)
  if (next.has(item.id)) next.delete(item.id)
  else next.add(item.id)
  expandedReasoning.value = next
  nextTick(() => syncActiveTurnNavigation())
}

function assistantTurnTime(turn: any) {
  const candidates = assistantFlowItems(turn)
    .map((item: any) => item?.timestamp)
    .filter(Boolean)
  return candidates[candidates.length - 1] || turn?.createdAt || ''
}

function aiReplyDurationLabel(turn: any) {
  const startedAt = userItems(turn)
    .map((item: any) => item?.timestamp)
    .find(Boolean)
  return resolveAiReplyDuration({
    startedAt,
    completedAt: turn?.completedAt,
    now: replyClock.value,
    running: Boolean(turn?.id && turn.id === activeReplyTurnId.value),
  })?.label || ''
}

/**
 * 本轮用于排查的请求 ID（用户 2026-10-29 要求"每轮结束后可复制 ID"）。
 *
 * 口径（按优先级）：
 *  1. 后端 display 投影显式补的 `debug_trace_id`（执行链 `root_trace_id`，主 Agent 优先）；
 *  2. 兼容旧投影的 `item.trace.root_trace_id`；
 *  3. 兜底该轮用户消息 ID（后端日志里的 `source_message_id`）。
 * 复制内容保持纯 ID，不拼其他文案，方便直接贴到接口/日志里检索。
 */
function turnTraceId(turn: any) {
  const items = (Array.isArray(turn?.sections) ? turn.sections : [])
    .flatMap((section: any) => (Array.isArray(section?.items) ? section.items : []))
  const debugIds = items
    .map((item: any) => String(item?.debugTraceId || '').trim())
    .filter(Boolean)
  if (debugIds.length) {
    const primaryItem = items.find(
      (item: any) => String(item?.debugTraceId || '').trim()
        && String(item?.trace?.agent_role || '').toLowerCase() === 'primary',
    )
    return String(primaryItem?.debugTraceId || debugIds[0] || '').trim()
  }
  const traces = items
    .map((item: any) => item?.trace || {})
    .filter((trace: any) => String(trace?.root_trace_id || '').trim())
  const primary = traces.find(
    (trace: any) => String(trace?.agent_role || '').toLowerCase() === 'primary',
  )
  const traceId = String((primary || traces[0] || {})?.root_trace_id || '').trim()
  return traceId || String(turn?.sourceMessageId || '').trim()
}

async function copyTurnTraceId(turn: any) {
  const traceId = turnTraceId(turn)
  if (!traceId) return
  await copyText(traceId, t('请求 ID'))
}

function compareFlowItems(left: any, right: any) {
  const leftSeq = Number(left?.sequence ?? left?.raw?.sequence ?? left?.raw?.event_index)
  const rightSeq = Number(right?.sequence ?? right?.raw?.sequence ?? right?.raw?.event_index)
  if (Number.isFinite(leftSeq) && Number.isFinite(rightSeq) && leftSeq !== rightSeq) {
    return leftSeq - rightSeq
  }
  const leftTime = parseAppTimestamp(left?.timestamp, 0)
  const rightTime = parseAppTimestamp(right?.timestamp, 0)
  if (leftTime !== rightTime) return leftTime - rightTime
  return String(left?.id || '').localeCompare(String(right?.id || ''))
}

function isActiveInterrupt(item: any) {
  if (readOnly.value || !isPendingAskItem(item)) return false
  const active = props.agentState?.interrupt
  if (!active) return false
  const itemRaw = item?.raw && typeof item.raw === 'object' ? item.raw : item || {}
  const itemInterruptId = String(itemRaw.interrupt_id || itemRaw.interruptId || item.interrupt_id || item.interruptId || '').trim()
  const activeInterruptId = String(active.interrupt_id || active.interruptId || '').trim()
  if (itemInterruptId && activeInterruptId) return itemInterruptId === activeInterruptId
  const itemAskRequestId = String(itemRaw.ask_request_id || itemRaw.request_id || item.ask_request_id || item.request_id || '').trim()
  const activeAskRequestId = String(active.ask_request_id || active.request_id || '').trim()
  if (itemAskRequestId && activeAskRequestId) return itemAskRequestId === activeAskRequestId
  const itemSourceMessageId = String(itemRaw.source_message_id || itemRaw.sourceMessageId || item.source_message_id || item.sourceMessageId || '').trim()
  const activeSourceMessageId = String(active.source_message_id || active.sourceMessageId || '').trim()
  if (itemSourceMessageId || activeSourceMessageId) {
    return Boolean(itemSourceMessageId && activeSourceMessageId && itemSourceMessageId === activeSourceMessageId)
  }
  return false
}

function askErrorForItem(item: any) {
  const error = props.askError
  if (!error) return ''
  const message = String(error.message || '').trim()
  if (!message) return ''
  const requestId = String(error.requestId || '').trim()
  if (!requestId) return isActiveInterrupt(item) ? message : ''
  const raw = item?.raw && typeof item.raw === 'object' ? item.raw : item || {}
  const itemIds = [
    raw.ask_request_id,
    item.ask_request_id,
    raw.interrupt_id,
    item.interrupt_id,
    raw.source_message_id,
    raw.sourceMessageId,
    item.source_message_id,
    item.sourceMessageId,
    item.id,
  ].map(value => String(value || '').trim()).filter(Boolean)
  return itemIds.includes(requestId) ? message : ''
}

function isAskSubmissionBusy(item: any) {
  const submittingId = String(props.askSubmittingId || '').trim()
  if (!submittingId) return false
  const raw = item?.raw && typeof item.raw === 'object' ? item.raw : item || {}
  return [
    raw.ask_request_id,
    item.ask_request_id,
    raw.request_id,
    item.request_id,
    raw.interrupt_id,
    item.interrupt_id,
    raw.source_message_id,
    raw.sourceMessageId,
    item.source_message_id,
    item.sourceMessageId,
    item.id,
  ].map(value => String(value || '').trim()).filter(Boolean).includes(submittingId)
}

function askStatus(item: any) {
  return normalizeAskStatus(item?.raw?.ask_status || item?.ask_status || 'pending') || 'pending'
}

function isPendingAskItem(item: any) {
  if (!item || item.blockKind !== 'interaction') return false
  return !['resolved', 'cancelled', 'superseded', 'timed_out'].includes(askStatus(item))
}

function emitResume(item: any, value: any) {
  const rawFiles = (value && Array.isArray(value.files)) ? value.files : []
  const answerValue = rawFiles.length ? { answers: Array.isArray(value?.answers) ? value.answers : [] } : value
  const payload = buildUserInputResumePayload(answerValue, {
    ...(props.agentState?.interrupt || {}),
    ...(item?.raw || {}),
  })
  if (!payload) return
  if (rawFiles.length) payload.files = rawFiles
  emit('resume', payload)
}

function isCredentialItem(item: any) {
  const raw = item?.raw && typeof item.raw === 'object' ? item.raw : item || {}
  return raw.credential_required === true
    || raw.interaction_kind === 'credential_card'
    || raw.param_type === 'credential_card'
}

function emitCredentialResume(item: any, value: Record<string, any>) {
  const credentialRef = String(value?.credential_ref || '').trim()
  if (!credentialRef) return
  const payload = buildCredentialResumePayload(credentialRef, {
    ...(props.agentState?.interrupt || {}),
    ...(item?.raw || {}),
  })
  if (payload) emit('resume', payload)
}

function isCompactInternalTool(item: any) {
  return Boolean(item?.display?.compact || item?.display?.internal_builtin_tool || item?.raw?.display?.compact)
}

function isMemoryTool(item: any) {
  return Boolean(item?.display?.memory_tool || item?.raw?.display?.memory_tool)
}

function hideDetailToggle(item: any) {
  // 原生工具（read_file / execute / ls 等）与平台工具统一展示详情开关：
  // 用户可展开查看调用参数与工具结果，对齐 deepseek-harness 等通用 Agent 产品。
  return false
}

const NATIVE_BUILTIN_TOOL_KEYS = new Set(['ls', 'glob', 'grep', 'search_file', 'read_file', 'write_file', 'edit_file', 'execute', 'shell', 'bash', 'python'])
const NATIVE_PRESENTATION_KINDS = new Set(['file_read', 'file_write', 'code_execution'])
const SCRIPT_TOOL_KEYS = new Set(['execute', 'shell', 'bash', 'python'])
const NATIVE_RESULT_MAX_CHARS = 4000

function nativeToolKey(item: any) {
  const raw = item?.raw || {}
  const trace = raw.trace || {}
  return String(
    raw.display_tool_key || raw.tool_key || raw.tool_name
    || trace.display_tool_key || trace.tool_key || trace.tool_name || ''
  ).trim()
}

function isNativeToolItem(item: any) {
  if (item?.blockKind && item.blockKind !== 'tool') return false
  if (NATIVE_BUILTIN_TOOL_KEYS.has(nativeToolKey(item))) return true
  const presentationKind = String(
    item?.presentationKind
    || item?.raw?.display?.presentation_kind
    || item?.display?.presentation_kind
    || ''
  ).trim()
  return NATIVE_PRESENTATION_KINDS.has(presentationKind)
}

function nativeCommandLine(item: any) {
  const trace = item?.trace || {}
  const args = trace.args || item?.raw?.args || item?.raw?.input || {}
  const key = nativeToolKey(item)
  const text = (value: any) => String(value ?? '').trim()
  switch (key) {
    case 'read_file': {
      const path = text(args.file_path || args.path)
      return path ? `read_file ${path}` : 'read_file'
    }
    case 'ls': {
      const path = text(args.directory || args.path)
      return path ? `ls ${path}` : 'ls'
    }
    case 'glob': {
      const pattern = text(args.pattern || args.path)
      return pattern ? `glob ${pattern}` : 'glob'
    }
    case 'grep':
    case 'search_file': {
      const pattern = text(args.pattern || args.query)
      const path = text(args.path)
      return `grep ${pattern}${path ? ` ${path}` : ''}`.trim()
    }
    case 'execute':
    case 'shell':
    case 'bash':
    case 'python': {
      const command = text(args.command || args.script || args.cmd || args.code)
      return command || 'execute'
    }
    case 'write_file': {
      const path = text(args.file_path || args.path)
      return path ? `write_file ${path}` : 'write_file'
    }
    case 'edit_file': {
      const path = text(args.file_path || args.path)
      return path ? `edit_file ${path}` : 'edit_file'
    }
    default:
      return key || t('工具')
  }
}

function nativeFilePath(item: any) {
  // 文件类原生工具（read_file / write_file / edit_file）展开时展示目标文件路径，
  // 避免路径只藏在「调用参数」JSON 里，用户难以一眼看清读了哪个文件。
  const key = nativeToolKey(item)
  if (!['read_file', 'write_file', 'edit_file'].includes(key)) return ''
  const trace = item?.trace || {}
  const args = trace.args || item?.raw?.args || item?.raw?.input || {}
  const text = (value: any) => String(value ?? '').trim()
  return text(args.file_path || args.path)
}

/**
 * 收起态的目标标识（用户 2026-09-28）：
 * 收起行只渲染 `item.title`——写文件是「写入文件/更新文件」、读文件是「读取文件」，
 * 一轮里写三个不同分片文件时三张卡片长得一模一样，用户会以为"重复渲染了三张一样的卡片"
 * （实测 conv_a162672b5593：三个 write_file 分别写 shard-finance/shard-dict/shard-delivery
 * 三个不同文件，后端事件完全正常）。这里补一个一眼可辨的目标：
 * 文件类 → 文件名（带一层父目录）；grep → 模式（+ 文件）；命令类 → 命令首行。
 */
function nativeFileTargetFromSummary(item: any) {
  // 回放数据里 args 可能已被剥掉（大文本 offload），但完成事件的 display.summary /
  // result_payload.data.value 里带着「Updated file /artifacts/...」这样的目标路径；
  // read_file 的目标路径则在后端 infer_details 生成的 display.details（「文件」明细）里。
  const display = item?.display || item?.raw?.display || {}
  const result = item?.trace?.result_payload || item?.raw?.result_payload || item?.raw?.data || {}
  const summary_text = String(
    display.summary
    || item?.summary
    || item?.raw?.summary
    || result?.data?.value
    || result?.value
    || ''
  ).trim()
  const matched = /(?:Updated|Read|Wrote|Created|Read file)\s+file\s+(\S+)/i.exec(summary_text)
  if (matched) return matched[1]
  const details = Array.isArray(display.details) ? display.details : []
  for (const detail of details) {
    const label = String(detail?.label || '').trim().toLowerCase()
    const value = String(detail?.value ?? '').trim()
    if (!value) continue
    if (/(文件|路径|file|path)/.test(label) && /[\\/]/.test(value)) return value
  }
  return ''
}

function nativeFileTargetFromBlob(item: any) {
  // 兜底：投影会把原生工具键本地化成标题（「更新文件」），工具键在条目上已经不在了，
  // 路径可能藏在 args / input / display.details 的任意一层。这里在条目自身的 JSON 上
  // 做一次有界扫描（只在结构化取法都失败时才走到，代价可接受）。
  try {
    const blob = JSON.stringify(item?.raw || item || {})
    const matched = /"(?:file_path|path)"\s*:\s*"([^"]{2,200})"/.exec(blob)
      || /(?:Updated|Read|Wrote|Created)\s+file\s+([^\s"\\]{2,200})/i.exec(blob)
    return matched ? matched[1] : ''
  } catch {
    return ''
  }
}

function nativeToolTarget(item: any) {
  const key = nativeToolKey(item)
  const title = String(item?.title || item?.display?.title || item?.raw?.display?.title || '').trim()
  const presentation = String(
    item?.presentationKind
    || item?.display?.presentation_kind
    || item?.raw?.display?.presentation_kind
    || ''
  ).trim()
  const trace = item?.trace || {}
  const args = trace.args || item?.raw?.args || item?.raw?.input || {}
  // 安全裁剪：对象/数组/平台"大文本截断信封"都走 toolArgText，绝不产出 `[object Object]`
  const clip = (value: any, max = 48) => toolArgText(value, max)
  const isFileTool = ['read_file', 'write_file', 'edit_file'].includes(key)
    || ['file_read', 'file_write'].includes(presentation)
    || ['写入文件', '更新文件', '读取文件', '编辑文件'].includes(title)
  if (isFileTool) {
    const path = nativeFilePath(item) || nativeFileTargetFromSummary(item) || nativeFileTargetFromBlob(item)
    if (!path) return ''
    const parts = path.split('/').filter(Boolean)
    return parts.length > 1 ? `${parts[parts.length - 2]}/${parts[parts.length - 1]}` : path
  }
  if (key === 'grep' || key === 'search_file') {
    const pattern = clip(args.pattern || args.query, 32)
    const file = toolArgText(args.path, 120).split('/').filter(Boolean).slice(-1)[0] || ''
    return [pattern, file].filter(Boolean).join(' · ')
  }
  if (['execute', 'shell', 'bash', 'python'].includes(key)) {
    return clip(args.command || args.script || args.cmd || args.code, 60)
  }
  return ''
}

function isScriptTool(item: any) {
  return SCRIPT_TOOL_KEYS.has(nativeToolKey(item))
}

function nativeScriptContent(item: any) {
  if (!isScriptTool(item)) return ''
  const trace = item?.trace || {}
  const args = trace.args || item?.raw?.args || item?.raw?.input || {}
  // 长脚本会被平台截断成 {length, reason, preview} 信封；这里取**完整文本**（preview 全文），
  // 旧的 firstString 只认字符串、会把对象整段丢掉 ⇒ 长命令的脚本内容显示为空。
  return toolArgFullText([args.command, args.script, args.cmd, args.code].find((value) => value !== undefined && value !== null) ?? '')
}

function nativeResultContent(item: any) {
  const trace = item?.trace || {}
  const result = trace.result_payload || item?.raw?.result_payload || item?.raw?.data || {}
  const data = trace.data || result?.data || {}
  // read_file / ls / grep / write_file / edit_file 的结果在 result_payload.data.value
  const value = firstString(result?.data?.value, result?.value, data?.value, trace?.value)
  if (value) return value
  // read_file 的文件内容摘要在后端 infer_details 生成的 display.details
  // （「内容预览」/「文件」），对齐 deepseek-harness：展开显示文件路径 + 内容摘要。
  const display = trace.display || item?.display || item?.raw?.display || result?.display || {}
  const preview = detailText(display.details, ['内容预览', '内容'])
  if (preview) return preview
  // execute 的 stdout / stderr
  const codeExecution = trace.code_execution || result?.code_execution || data?.code_execution || {}
  const stdout = firstString(trace.stdout, data?.stdout, result?.stdout, codeExecution?.stdout)
  const stderr = firstString(trace.stderr, data?.stderr, result?.stderr, codeExecution?.stderr)
  if (stdout || stderr) {
    return [stdout, stderr ? `\n(stderr) ${stderr}` : ''].filter(Boolean).join('\n')
  }
  return ''
}

function detailText(details: any, labels: string[]) {
  if (!Array.isArray(details)) return ''
  for (const entry of details) {
    if (entry && typeof entry === 'object' && labels.includes(String(entry.label || '').trim())) {
      const text = String(entry.value ?? '').trim()
      if (text) return text
    }
  }
  return ''
}

function nativeTruncatedResult(item: any) {
  const content = nativeResultContent(item)
  if (!content) return ''
  if (content.length <= NATIVE_RESULT_MAX_CHARS) return content
  return t('{0}\n\n… 已截断（共 {1} 字符）', [content.slice(0, NATIVE_RESULT_MAX_CHARS), content.length])
}

function hasDetail(item: any) {
  // 轻量判断「是否有可展开详情」，只查来源字段是否存在，不序列化大 JSON。
  // 折叠态卡片在每次重渲染都会走 v-if="hasDetail(item)"；若这里调用
  // detailSections 会把整个 result_payload JSON.stringify（formatDetailValue），
  // 输入框每敲一个字触发全量工具卡片重渲染就卡顿。
  // 记忆工具（保存/读取记忆）是系统内部步骤，保持安静不展开详情。
  if (isMemoryTool(item)) return false
  const trace = item.trace || {}
  const result = trace.result_payload || item.raw?.result_payload || item.raw?.data || {}
  const data = trace.data || result?.data || {}
  const codeExecution = trace.code_execution || result?.code_execution || data?.code_execution || {}
  if (isScriptTool(item)) {
    if (nativeScriptContent(item)) return true
    if (firstString(trace.stdout, data?.stdout, result?.stdout, codeExecution?.stdout)) return true
    if (firstString(trace.stderr, data?.stderr, result?.stderr, codeExecution?.stderr)) return true
    if (firstValue(trace.exit_code, data?.exit_code, result?.exit_code) !== undefined) return true
    if (firstValue(trace.execution_time_ms, data?.execution_time_ms, result?.execution_time_ms) !== undefined) return true
    if (normalizeCreatedFiles(firstValue(trace.created_files, data?.created_files, result?.created_files, codeExecution?.files)).length) return true
    return Boolean(userSafeError(trace.error))
  }
  if (isNativeToolItem(item)) {
    if (nativeCommandLine(item) || nativeFilePath(item) || nativeResultContent(item)) return true
    return Boolean(userSafeError(trace.error))
  }
  if (trace.args && Object.keys(trace.args).length) return true
  const resultPayload = trace.result_payload || item.raw?.result_payload
  const innerValue = resultPayload?.data?.value
  if (typeof innerValue === 'string' && innerValue.trim()) return true
  if (resultPayload && typeof resultPayload === 'object' && Object.keys(resultPayload).length) return true
  return Boolean(userSafeError(trace.error))
}

function detailSections(item: any) {
  return [
    toolInputSection(item),
    toolOutputSection(item),
  ].filter(Boolean) as Array<{ label: string; value: string; code: boolean }>
}

// 归一化「输入 / 输出」：真实用户只关心工具收到了什么（输入）和产出了什么（输出），
// 摘要、状态、步骤、指标、调试信息等中间态不再作为展开详情展示。
function toolInputSection(item: any) {
  const trace = item.trace || {}
  const args = trace.args || item.raw?.args || item.raw?.input || {}
  let value = ''
  if (isScriptTool(item)) {
    // 命令执行：输入即脚本/命令本身
    value = nativeScriptContent(item)
  } else if (isNativeToolItem(item)) {
    // 文件读写/查找：输入即命令行（含路径/模式），比裸文件路径更完整
    value = nativeCommandLine(item)
    const filePath = nativeFilePath(item)
    if (filePath && !value.includes(filePath)) value = value ? `${value}\n${filePath}` : filePath
  } else if (args && Object.keys(args).length) {
    // 平台工具：输入即调用参数
    value = formatDetailValue(args)
  }
  if (!value) return null
  return { label: t('输入'), value, code: true }
}

function toolOutputSection(item: any) {
  const trace = item.trace || {}
  const result = trace.result_payload || item.raw?.result_payload || item.raw?.data || {}
  const data = trace.data || result?.data || {}
  const codeExecution = trace.code_execution || result?.code_execution || data?.code_execution || {}
  if (isScriptTool(item)) {
    // 命令执行：输出 = 标准输出 + 错误输出 + 退出码/耗时/生成文件
    const stdout = firstString(trace.stdout, data?.stdout, result?.stdout, codeExecution?.stdout)
    const stderr = firstString(trace.stderr, data?.stderr, result?.stderr, codeExecution?.stderr)
    const exitCode = firstValue(trace.exit_code, data?.exit_code, result?.exit_code)
    const executionTime = firstValue(trace.execution_time_ms, data?.execution_time_ms, result?.execution_time_ms)
    const createdFiles = normalizeCreatedFiles(firstValue(trace.created_files, data?.created_files, result?.created_files, codeExecution?.files))
    const lines = []
    if (stdout) lines.push(stdout)
    if (stderr) lines.push(`(stderr) ${stderr}`)
    if (exitCode !== undefined || executionTime !== undefined || createdFiles.length) {
      const meta = []
      if (exitCode !== undefined) meta.push(t('退出码：{0}', [exitCode]))
      if (executionTime !== undefined) meta.push(t('耗时：{0}ms', [executionTime]))
      if (createdFiles.length) meta.push(t('生成文件：{0}', [createdFiles.join('、')]))
      lines.push(meta.join(' · '))
    }
    const value = lines.filter(Boolean).join('\n')
    return value ? { label: t('输出'), value, code: true } : null
  }
  if (isNativeToolItem(item)) {
    // 文件读取/查找：输出即文件内容/查找结果
    const content = nativeResultContent(item)
    return content ? { label: t('输出'), value: nativeTruncatedResult(item), code: true } : null
  }
  // 平台工具：输出即结果 payload
  const resultPayload = trace.result_payload || item.raw?.result_payload
  const innerValue = resultPayload?.data?.value
  if (typeof innerValue === 'string' && innerValue.trim()) {
    return { label: t('输出'), value: innerValue, code: true }
  }
  if (resultPayload && Object.keys(resultPayload).length) {
    return { label: t('输出'), value: formatDetailValue(stripTechnicalDetails(resultPayload)), code: true }
  }
  // 失败时输出错误信息
  const errorText = userSafeError(trace.error)
  return errorText ? { label: t('输出'), value: errorText, code: false } : null
}

function userSafeError(value: any) {
  if (!value) return ''
  if (typeof value === 'string') return safeErrorText(value)
  if (value && typeof value === 'object') {
    return safeErrorText(value.message || value.detail || value.error || '')
  }
  return t('工具执行失败，详情可展开查看。')
}

function safeErrorText(value: any) {
  const text = String(value || '').trim()
  if (!text) return t('工具执行失败，详情可展开查看。')
  const lower = text.toLowerCase()
  if (lower.includes('validation error') || text.includes('Field required') || text.includes('Input should be')) {
    return t('工具参数格式不符合要求，请按工具说明传入结构化 JSON。')
  }
  if (lower.includes('sqlalchemy') || lower.includes('asyncpg') || lower.includes('integrityerror')) {
    return t('平台数据写入失败，请检查本次写入的数据是否完整、唯一且符合约束。')
  }
  return text.length > 180 || text.includes('\n') ? t('工具执行失败，详情可展开查看。') : text
}

function stripTechnicalDetails(value: any): any {
  if (Array.isArray(value)) return value.map(stripTechnicalDetails)
  if (value && typeof value === 'object') {
    const normalizedStatus = String(value.status || '').trim().toLowerCase()
    const successfulToolResult = value.success === true
      && ['completed', 'success', 'ok'].includes(normalizedStatus)
      && (value.version === 'v2' || 'tool_key' in value || 'data' in value)
    const result: Record<string, any> = {}
    Object.entries(value).forEach(([key, item]) => {
      if (['technical_message', 'traceback', 'stack', 'stack_trace'].includes(key)) return
      // 成功工具结果里的 error 与 metrics 是统一结果协议字段，不代表业务失败。
      // 中文提示会让人误以为工具执行失败；空 metrics / 空列表也没有展示价值。
      if (successfulToolResult && key === 'error') return
      if (['metrics', 'action_links', 'confirmation_items', 'artifacts', 'files'].includes(key)
        && (item == null || (Array.isArray(item) && item.length === 0)
          || (typeof item === 'object' && !Array.isArray(item) && Object.keys(item).length === 0))) {
        return
      }
      result[key] = key === 'error' ? userSafeError(item) : stripTechnicalDetails(item)
    })
    return result
  }
  return value
}

function todoItems(item: any) {
  const candidates = [
    item?.raw?.args?.todos,
    item?.raw?.args?.items,
    item?.raw?.args?.tasks,
    item?.trace?.args?.todos,
    item?.trace?.args?.items,
    item?.trace?.args?.tasks,
    item?.raw?.data?.todos,
    item?.raw?.data?.items,
    item?.raw?.result?.data?.todos,
    item?.raw?.result?.data?.items,
    item?.raw?.result_payload?.todos,
    item?.raw?.result_payload?.items,
    item?.raw?.result_payload?.data?.todos,
    item?.raw?.result_payload?.data?.items,
    item?.trace?.result_payload?.todos,
    item?.trace?.result_payload?.items,
    item?.trace?.result_payload?.data?.todos,
    item?.trace?.result_payload?.data?.items,
    item?.trace?.data?.todos,
    item?.trace?.data?.items,
  ]
  const rawItems = candidates.find((value) => Array.isArray(value))
  if (!Array.isArray(rawItems)) return []
  return rawItems
    .map((entry: any, index: number) => ({
      index: entry?.index || index + 1,
      text: String(entry?.text || entry?.title || entry?.step || '').trim(),
      status: String(entry?.status || 'pending').trim(),
    }))
    .filter((entry) => entry.text)
}

function firstString(...values: any[]) {
  for (const value of values) {
    if (typeof value === 'string' && value.trim()) return value.trim()
  }
  return ''
}

function firstValue(...values: any[]) {
  for (const value of values) {
    if (value !== undefined && value !== null && value !== '') return value
  }
  return undefined
}

function normalizeCreatedFiles(value: any) {
  if (!Array.isArray(value)) return []
  return value
    .map((entry: any) => {
      if (typeof entry === 'string') return entry
      return entry?.path || entry?.name || entry?.file_path || entry?.file_name || ''
    })
    .filter(Boolean)
}

// 展开详情是「用户点开才渲染」，但一旦渲染就是一次性全量 JSON.stringify + 一个超大 <pre>。
// 后端已做系统性裁剪（deepagents_event_adapter 的 _bound_tool_result_for_display），
// 这里再兜一道：历史存量事件、以及后端裁剪上限调大时都不会把浏览器拖死。
const DETAIL_VALUE_MAX_CHARS = 60_000

function formatDetailValue(value: any) {
  if (typeof value === 'string') return capDetailText(value)
  try {
    return capDetailText(JSON.stringify(value, null, 2))
  } catch {
    return capDetailText(String(value))
  }
}

function capDetailText(text: string) {
  const value = String(text ?? '')
  if (value.length <= DETAIL_VALUE_MAX_CHARS) return value
  return t('{0}\n\n… 内容过长已截断展示（共 {1} 字符；完整内容见工具审计记录）', [value.slice(0, DETAIL_VALUE_MAX_CHARS), value.length])
}

function todoStatusText(status: string) {
  const map: Record<string, string> = {
    pending: t('待处理'),
    in_progress: t('进行中'),
    running: t('进行中'),
    completed: t('已完成'),
    cancelled: t('已停止'),
    canceled: t('已停止'),
    blocked: t('受阻'),
    failed: t('已处理'),
  }
  return map[status] || status
}

function mermaidDiagram(item: any) {
  const artifacts = Array.isArray(item?.artifacts) ? item.artifacts : []
  const artifact = artifacts.find((entry: any) => String(entry?.artifact_type || '').toLowerCase() === 'mermaid' && entry?.content)
  const value = artifact?.content || item?.raw?.data?.content || item?.raw?.result?.data?.content || ''
  return normalizeMermaidSource(value)
}

function normalizeMermaidSource(value: any) {
  const text = String(value || '').trim()
  const fenced = text.match(/^```(?:mermaid)?\s*([\s\S]*?)```$/i)
  return (fenced ? fenced[1] : text).trim()
}

function mermaidKey(item: any) {
  return String(item?.id || item?.raw?.event_id || item?.raw?.tool_call_id || '')
}

function mermaidSvg(item: any) {
  const key = mermaidKey(item)
  return key ? renderedMermaid.value[key] || '' : ''
}

function mermaidPreviewVisible(item: any) {
  const key = mermaidKey(item)
  // 渲染失败时**仍然显示这一块**（模板会退化成源码 + 一行原因），
  // 否则失败=整块消失，用户只看到"图没了"却不知道发生了什么（用户 2026-09-25 报的现象）。
  return Boolean(mermaidDiagram(item) && key)
}

async function renderMermaidPreview(item: any) {
  const diagram = mermaidDiagram(item)
  const key = mermaidKey(item)
  if (!diagram || !key || mermaidRenderFailed.value.has(key) || Object.prototype.hasOwnProperty.call(renderedMermaid.value, key)) return
  cleanupMermaidRuntimeNodes(key)
  try {
    const parsed = await mermaid.parse(diagram, { suppressErrors: true })
    if (parsed === false) {
      markMermaidRenderFailed(key, t('Mermaid 语法校验未通过'))
      return
    }
    const { svg } = await mermaid.render(`workbench-mermaid-${safeDomId(key)}`, diagram)
    renderedMermaid.value = { ...renderedMermaid.value, [key]: svg }
  } catch (error: any) {
    // 不再静默吞掉：把原因留在 mermaidErrors 里，界面上给一行提示（排障与用户反馈都需要）。
    markMermaidRenderFailed(key, String(error?.message || error || t('渲染失败')).split('\n')[0].slice(0, 160))
  }
}

function markMermaidRenderFailed(key: string, reason = '') {
  cleanupMermaidRuntimeNodes(key)
  const next = new Set(mermaidRenderFailed.value)
  next.add(key)
  mermaidRenderFailed.value = next
  if (reason) {
    mermaidErrors.value = { ...mermaidErrors.value, [key]: reason }
  }
  const { [key]: _ignored, ...rest } = renderedMermaid.value
  renderedMermaid.value = rest
}

function cleanupMermaidRuntimeNodes(key: string) {
  if (typeof document === 'undefined') return
  const domId = `workbench-mermaid-${safeDomId(key)}`
  document.getElementById(domId)?.remove()
  document.getElementById(`d${domId}`)?.remove()
}

function safeDomId(value: string) {
  return value.replace(/[^a-zA-Z0-9_-]/g, '-').slice(0, 80) || 'diagram'
}

function refreshMermaidPreviews() {
  const items = props.turns.flatMap((turn: any) => assistantFlowItems(turn))
  items.forEach((item: any) => {
    if (mermaidDiagram(item)) renderMermaidPreview(item)
  })
}

function formatTime(ts: string | number | undefined | null) {
  if (!ts) return ''
  const value = parseAppTimestamp(ts, NaN)
  if (!Number.isFinite(value)) return ''
  return formatAppTime(value)
}

async function downloadFile(file: any) {
  await downloadProtectedFile(file)
}

function toggleExpand(id: string) {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
  nextTick(() => syncActiveTurnNavigation())
}

function turnElementForNavigation(turnId: string) {
  const el = scrollRef.value
  if (!el || !turnId) return null
  return Array.from(el.querySelectorAll<HTMLElement>('[data-chat-turn-id]'))
    .find((node) => node.dataset.chatTurnId === turnId) || null
}

function syncActiveTurnNavigation() {
  const el = scrollRef.value
  const navigationItems = userTurnNavigationItems.value
  if (!el || !navigationItems.length) {
    activeTurnNavigationIndex.value = 0
    return
  }

  const scrollRect = el.getBoundingClientRect()
  const positionedItems = navigationItems.map((item, index) => {
    const turnElement = turnElementForNavigation(item.id)
    if (!turnElement) return null
    return {
      index,
      top: turnElement.getBoundingClientRect().top - scrollRect.top + el.scrollTop,
    }
  }).filter((item): item is { index: number; top: number } => Boolean(item))
  if (!positionedItems.length) return

  const positionedIndex = resolveActiveChatTurnIndex({
    turnTops: positionedItems.map((item) => item.top),
    scrollTop: el.scrollTop,
    scrollHeight: el.scrollHeight,
    clientHeight: el.clientHeight,
  })
  activeTurnNavigationIndex.value = positionedItems[positionedIndex]?.index ?? 0
}

function scheduleActiveTurnNavigationSync() {
  if (turnNavigationSyncFrame !== null) return
  turnNavigationSyncFrame = window.requestAnimationFrame(() => {
    turnNavigationSyncFrame = null
    syncActiveTurnNavigation()
  })
}

function scrollToUserTurn(item: { id: string }, index: number) {
  const el = scrollRef.value
  const turnElement = turnElementForNavigation(item.id)
  if (!el || !turnElement) return

  shouldAutoFollowLatest.value = index === userTurnNavigationItems.value.length - 1
  activeTurnNavigationIndex.value = index
  hideNavigationPreview()
  lastKnownScrollTop = Math.max(0, el.scrollTop)
  const scrollRect = el.getBoundingClientRect()
  const turnTop = turnElement.getBoundingClientRect().top - scrollRect.top + el.scrollTop
  const top = resolveChatTurnScrollTop({
    turnTop,
    scrollHeight: el.scrollHeight,
    clientHeight: el.clientHeight,
  })
  clearProgrammaticTurnScroll()
  markProgrammaticScroll(1400)
  programmaticTurnScroll = {
    target: top,
    follow: shouldAutoFollowLatest.value,
  }
  programmaticTurnScrollTimer = setTimeout(() => clearProgrammaticTurnScroll(), 1200)
  const behavior = window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'
  el.scrollTo({ top, behavior })
}

function showNavigationPreview(item: any, index: number, event: Event) {
  const target = event.currentTarget as HTMLElement | null
  if (!target || typeof window === 'undefined') return
  const rect = target.getBoundingClientRect()
  const width = Math.min(250, Math.max(180, window.innerWidth - 72))
  const left = Math.max(12, Math.min(rect.left - width - 12, window.innerWidth - width - 12))
  const top = Math.max(12, Math.min(rect.top + rect.height / 2, window.innerHeight - 12))
  navigationPreviewStyle.value = {
    left: `${left}px`,
    top: `${top}px`,
    width: `${width}px`,
  }
  hoveredTurnNavigation.value = { item, index }
}

function hideNavigationPreview() {
  hoveredTurnNavigation.value = null
}

function clearProgrammaticTurnScroll() {
  programmaticTurnScroll = null
  if (programmaticTurnScrollTimer) clearTimeout(programmaticTurnScrollTimer)
  programmaticTurnScrollTimer = null
}

/** 回到底部（用户 2026-09-25）：强制滚到最新并重新打开自动跟随。
 *  与 scrollToLatestTurn 的区别：后者只在"已在跟随"时才滚。 */
/**
 * 「加载更早」（长会话分页，2026-09-30 用户要求）：
 * 翻页会把更早的记录插到列表顶部，如果不处理滚动，用户正在看的那句话会瞬间被顶走。
 * 做法：点击时记住当前 scrollHeight/scrollTop，外层加载完成后再把 scrollTop 往后推相同高度。
 */
type EarlierScrollAnchor = {
  scrollHeight: number
  scrollTop: number
  anchorId: string | null
  anchorTop: number | null
}

const pendingEarlierAnchor = ref<EarlierScrollAnchor | null>(null)

function visibleTurnAnchor(el: HTMLElement | null): { id: string; top: number } | null {
  if (!el) return null
  const container = el.getBoundingClientRect()
  const message = Array.from(el.querySelectorAll<HTMLElement>('[data-chat-message-id]')).find((node) => {
    const rect = node.getBoundingClientRect()
    return rect.top >= container.top - 1 && rect.bottom > container.top + 1 && rect.top < container.bottom - 1
  })
  const id = message?.dataset.chatMessageId
  if (!message || !id) return null
  return { id, top: message.getBoundingClientRect().top - container.top }
}

function clearEarlierAutoLoadFrames() {
  if (typeof window === 'undefined') return
  if (earlierArmFirstFrame !== null) window.cancelAnimationFrame(earlierArmFirstFrame)
  if (earlierArmSecondFrame !== null) window.cancelAnimationFrame(earlierArmSecondFrame)
  earlierArmFirstFrame = null
  earlierArmSecondFrame = null
}

function armEarlierAutoLoad() {
  if (!props.autoLoadEarlier || props.earlierHistoryError || props.loadingEarlier || props.historyLoading || props.loading) return
  clearEarlierAutoLoadFrames()
  earlierAutoLoadArmed = false
  if (typeof window === 'undefined') {
    earlierAutoLoadArmed = true
    return
  }
  // Two frames keep the initial programmatic bottom scroll out of the paging trigger.
  earlierArmFirstFrame = window.requestAnimationFrame(() => {
    earlierArmFirstFrame = null
    earlierArmSecondFrame = window.requestAnimationFrame(() => {
      earlierArmSecondFrame = null
      if (props.autoLoadEarlier && !props.earlierHistoryError && !props.loadingEarlier && !props.historyLoading && !props.loading)
        earlierAutoLoadArmed = true
    })
  })
}

function markProgrammaticScroll(ms = 900) {
  programmaticScrollUntil = Math.max(programmaticScrollUntil, Date.now() + ms)
}

function requestLoadEarlier() {
  if (props.loadingEarlier || props.historyLoading || earlierRequestPending) return
  const el = scrollRef.value
  const visible = visibleTurnAnchor(el)
  pendingEarlierAnchor.value = {
    scrollHeight: el?.scrollHeight || 0,
    scrollTop: el?.scrollTop || 0,
    anchorId: visible?.id ?? null,
    anchorTop: visible?.top ?? null,
  }
  // 翻历史时不要被"自动跟随最新"拉回底部
  shouldAutoFollowLatest.value = false
  markProgrammaticScroll()
  earlierRequestPending = true
  earlierAutoLoadArmed = false
  emit('loadEarlier')
  // Hosts that do not expose loadingEarlier still get a bounded duplicate-click guard.
  if (earlierAutoLoadGuardTimer) clearTimeout(earlierAutoLoadGuardTimer)
  earlierAutoLoadGuardTimer = setTimeout(() => {
    earlierAutoLoadGuardTimer = null
    if (!props.loadingEarlier) earlierRequestPending = false
  }, 800)
}

async function applyEarlierAnchor() {
  const anchor = pendingEarlierAnchor.value
  pendingEarlierAnchor.value = null
  if (!anchor) {
    earlierRequestPending = false
    if (!props.earlierHistoryError) armEarlierAutoLoad()
    return
  }
  await nextTick()
  const el = scrollRef.value
  if (!el) {
    earlierRequestPending = false
    if (!props.earlierHistoryError) armEarlierAutoLoad()
    return
  }
  markProgrammaticScroll(1000)
  const anchorConversation = props.conversationId
  // 用户 2026-09-29：修补"加载更早后乱滚动" ——
  // Older records often contain asynchronously rendered Markdown, code highlighting, or Mermaid. Use the same visible
  // turn ID and compensate only for actual viewport drift, avoiding double compensation with native scroll anchoring.
  let lastHeight = anchor.scrollHeight
  const deadline = Date.now() + 600
  const finish = () => {
    if (props.conversationId !== anchorConversation) return
    earlierRequestPending = false
    if (!props.earlierHistoryError) armEarlierAutoLoad()
  }
  const alignVisibleTurn = (node: HTMLElement) => {
    if (!anchor.anchorId || anchor.anchorTop === null) return false
    const target = Array.from(node.querySelectorAll<HTMLElement>('[data-chat-message-id]'))
      .find(item => item.dataset.chatMessageId === anchor.anchorId)
    if (!target) return false
    const currentTop = target.getBoundingClientRect().top - node.getBoundingClientRect().top
    const drift = currentTop - anchor.anchorTop
    if (Math.abs(drift) > 0.5) {
      markProgrammaticScroll(250)
      node.scrollTop = Math.max(0, node.scrollTop + drift)
      lastKnownScrollTop = Math.max(0, node.scrollTop)
    }
    return true
  }
  const step = () => {
    const node = scrollRef.value
    if (!node || props.conversationId !== anchorConversation) {
      finish()
      return
    }
    const aligned = alignVisibleTurn(node)
    if (!aligned && !anchor.anchorId) {
      const grown = node.scrollHeight - lastHeight
      if (grown > 0) {
        markProgrammaticScroll(250)
        node.scrollTop = preserveEarlierHistoryAnchor({
          previousScrollHeight: lastHeight,
          scrollHeight: node.scrollHeight,
          scrollTop: node.scrollTop,
        })
        lastKnownScrollTop = Math.max(0, node.scrollTop)
      }
    }
    lastHeight = node.scrollHeight
    if (Date.now() < deadline) globalThis.requestAnimationFrame(step)
    else finish()
  }
  globalThis.requestAnimationFrame(step)
}

// 外层加载更早的历史结束时再校正滚动位置（加载是异步的，emit 不带回调）。
watch(() => props.loadingEarlier, (now, before) => {
  if (now) {
    earlierRequestPending = true
    earlierAutoLoadArmed = false
  }
  if (before && !now) void applyEarlierAnchor()
})

watch(() => props.earlierHistoryError, (failed) => {
  if (failed) {
    earlierRequestPending = false
    earlierAutoLoadArmed = false
    pendingEarlierAnchor.value = null
    return
  }
  if (!props.loadingEarlier) armEarlierAutoLoad()
})

watch(() => props.hasEarlierHistory, (has) => {
  if (!has) {
    earlierRequestPending = false
    earlierAutoLoadArmed = false
    return
  }
  if (!props.loadingEarlier && !props.earlierHistoryError) armEarlierAutoLoad()
})

watch(() => props.conversationId, () => {
  earlierRequestPending = false
  earlierAutoLoadArmed = false
  pendingEarlierAnchor.value = null
  programmaticScrollUntil = Date.now() + 350
  if (!props.loadingEarlier && !props.earlierHistoryError) armEarlierAutoLoad()
})

watch(() => [props.historyLoading, props.loading], ([historyLoading, loading]) => {
  if (historyLoading || loading) {
    earlierAutoLoadArmed = false
    earlierRequestPending = false
    return
  }
  if (!props.loadingEarlier && !props.earlierHistoryError) armEarlierAutoLoad()
})

function returnToBottom() {  shouldAutoFollowLatest.value = true
  const el = scrollRef.value
  if (!el) return
  markProgrammaticScroll(600)
  clearProgrammaticTurnScroll()
  hideNavigationPreview()
  const behavior = window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'
  el.scrollTo({ top: el.scrollHeight, behavior })
  lastKnownScrollTop = Math.max(0, el.scrollHeight - el.clientHeight)
}

function scrollToLatestTurn() {  nextTick(() => {
    const el = scrollRef.value
    if (el && shouldAutoFollowLatest.value) {
      markProgrammaticScroll(400)
      el.scrollTop = el.scrollHeight
      lastKnownScrollTop = Math.max(0, el.scrollTop)
    }
    refreshMermaidPreviews()
    syncActiveTurnNavigation()
  })
}

function handleChatScroll(event: Event) {
  const el = event.currentTarget as HTMLElement | null
  if (!el) return
  shouldAutoFollowLatest.value = resolveChatAutoFollow({
    wasFollowing: shouldAutoFollowLatest.value,
    previousScrollTop: lastKnownScrollTop,
    scrollTop: el.scrollTop,
    scrollHeight: el.scrollHeight,
    clientHeight: el.clientHeight,
    programmatic: Boolean(programmaticTurnScroll),
    programmaticFollow: programmaticTurnScroll?.follow,
  })
  if (programmaticTurnScroll && Math.abs(el.scrollTop - programmaticTurnScroll.target) <= 2) {
    clearProgrammaticTurnScroll()
  }
  lastKnownScrollTop = Math.max(0, el.scrollTop)
  scheduleActiveTurnNavigationSync()
  if (shouldRequestEarlierHistory({
    enabled: props.autoLoadEarlier,
    armed: earlierAutoLoadArmed,
    hasEarlierHistory: props.hasEarlierHistory,
    pending: earlierRequestPending,
    loadingEarlier: props.loadingEarlier,
    historyLoading: props.historyLoading,
    loading: props.loading,
    failed: props.earlierHistoryError,
    positioning: Boolean(programmaticTurnScroll) || Date.now() < programmaticScrollUntil,
    scrollTop: el.scrollTop,
    clientHeight: el.clientHeight,
  })) requestLoadEarlier()
}

function handleChatWheel(event: WheelEvent) {
  const el = event.currentTarget as HTMLElement | null
  if (programmaticTurnScroll && event.deltaY !== 0) {
    clearProgrammaticTurnScroll()
    programmaticScrollUntil = 0
  }
  if (el && event.deltaY < 0 && el.scrollHeight > el.clientHeight) {
    shouldAutoFollowLatest.value = false
  }
}

watch(
  chatScrollSignature,
  () => scrollToLatestTurn(),
  { immediate: true, flush: 'post' },
)

watch(
  () => userTurnNavigationItems.value.map((item) => item.id).join('|'),
  () => nextTick(() => syncActiveTurnNavigation()),
  { immediate: true, flush: 'post' },
)

watch(
  () => props.prefill,
  (value) => {
    const text = String(value || '').trim()
    if (text) fillComposerDraft(text)
  },
  { immediate: true },
)

watch(input, (value) => {
  emit('composerDraftChange', String(value || ''))
  if (!String(value || '').trim()) hasAutoPrefillDraft.value = false
}, { immediate: true })

watch(taskProgress, (model) => {
  if (!model.visible) taskPopoverOpen.value = false
})

let replyClockTimer: ReturnType<typeof setInterval> | null = null
watch(() => props.sending, (sending) => {
  replyClock.value = Date.now()
  if (replyClockTimer) clearInterval(replyClockTimer)
  replyClockTimer = sending
    ? setInterval(() => { replyClock.value = Date.now() }, 1000)
    : null
}, { immediate: true })

// 胶囊浮框（AI 计划 / AI 记忆）打开后，点击浮框外部任意位置即关闭，
// 不再要求必须再次点击胶囊本身。用 pointerdown 监听，避免与胶囊的 click 切换冲突。
function handleDocumentPointerDown(event: PointerEvent) {
  if (!taskPopoverOpen.value && !memoryPopoverOpen.value) return
  const target = event.target as Node | null
  if (!target) return
  if (taskPopoverOpen.value && !taskProgressWrapRef.value?.contains(target)) {
    taskPopoverOpen.value = false
  }
  if (memoryPopoverOpen.value && !memoryStatusWrapRef.value?.contains(target)) {
    memoryPopoverOpen.value = false
  }
}

onBeforeUnmount(() => {
  if (replyClockTimer) clearInterval(replyClockTimer)
  if (turnNavigationSyncFrame !== null) window.cancelAnimationFrame(turnNavigationSyncFrame)
  clearProgrammaticTurnScroll()
  clearEarlierAutoLoadFrames()
  if (earlierAutoLoadGuardTimer) clearTimeout(earlierAutoLoadGuardTimer)
  window.removeEventListener('resize', scheduleActiveTurnNavigationSync)
  document.removeEventListener('pointerdown', handleDocumentPointerDown)
})

onMounted(() => {
  window.addEventListener('resize', scheduleActiveTurnNavigationSync)
  document.addEventListener('pointerdown', handleDocumentPointerDown)
  scrollToLatestTurn()
  armEarlierAutoLoad()
})
</script>

<style scoped>
.chat-panel { position: relative; flex: 1; min-width: 0; display: flex; flex-direction: column; height: 100%; overflow: hidden; background: #fff;
  /* 对话区左右留白（用户 2026-09-25）：信息流与底部输入框**共用同一个变量**，
     保证两者左右边界始终对齐，且不会再因为只改一边而错位或变窄。 */
  --chat-gutter: 16px; }
.chat-scroll-shell { position: relative; isolation: isolate; flex: 1; min-width: 0; min-height: 0; overflow: visible; }
.chat-scroll {
  box-sizing: border-box;
  width: 100%;
  height: 100%;
  position: relative;
  z-index: 0;
  overflow-y: auto;
  /* 左右留白走 --chat-gutter（与输入框同源）；上下保持 16px。 */
  padding: 16px var(--chat-gutter, 16px);
  scrollbar-width: thin;
  scrollbar-color: transparent transparent;
}
.chat-scroll::-webkit-scrollbar {
  width: 6px;
  height: 6px;
}
.chat-scroll::-webkit-scrollbar-track {
  background: transparent;
}
.chat-scroll::-webkit-scrollbar-thumb {
  background: transparent;
  border-radius: 999px;
  transition: background-color 160ms ease-out;
}
.chat-scroll:hover {
  scrollbar-color: rgba(148, 163, 184, 0.36) transparent;
}
.chat-scroll:hover::-webkit-scrollbar-thumb {
  background: rgba(148, 163, 184, 0.36);
}
/* 回到底部按钮（用户 2026-09-25）：对齐 DSH 的 toBottom——
   圆形、悬浮、出现在对话流右下角（输入框上方）；离底部时出现，点它强制回到底部。 */
.chat-to-bottom {
  position: absolute;
  /* 与内容列右缘对齐（DSH 的 toBottom 也是这个算法）；列窄于内容列时退化成 14px */
  right: max(14px, calc((100% - var(--shell-chat-content-width, 940px)) / 2 + 14px));
  bottom: 14px;
  z-index: 21;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  padding: 0;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #fff;
  color: #475569;
  box-shadow: 0 6px 16px rgba(15, 23, 42, 0.12);
  cursor: pointer;
}
.chat-to-bottom:hover { background: #f1f5f9; color: #1e293b; }
.chat-to-bottom svg { width: 16px; height: 16px; }
.chat-to-bottom-enter-active,
.chat-to-bottom-leave-active {
  transition: opacity 140ms ease-out, transform 160ms cubic-bezier(0.22, 1, 0.36, 1);
}
.chat-to-bottom-enter-from,
.chat-to-bottom-leave-to {
  opacity: 0;
  transform: translateY(4px);
}

/* 用户消息快捷跳转（用户 2026-09-25）：
   紧贴第二栏右侧（6px 合理间距）；样式简化——去掉虚线轨道与选中态的光晕/边框，
   只留极简短横刻度：默认浅灰、hover 变深、选中加宽并用强调色。 */
.chat-turn-navigation {
  position: absolute;
  top: 50%;
  /* 让开列右缘的滚动条（滚动条现在贴列右缘，见 ProjectLayout 的说明） */
  right: 14px;
  bottom: auto;
  z-index: 20;
  display: flex;
  flex-direction: column;
  align-items: center;
  width: 20px;
  transform: translateY(-50%);
  pointer-events: auto;
}
.chat-turn-navigation-track {
  position: relative;
  display: flex;
  flex: 0 0 auto;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 5px;
  width: 100%;
  min-height: 24px;
  max-height: min(260px, calc(100vh - 150px));
  overflow-y: auto;
  scrollbar-width: none;
}
.chat-turn-navigation-track::-webkit-scrollbar { display: none; }
.chat-turn-navigation-item {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 12px;
  padding: 0;
  border: 0;
  background: transparent;
  cursor: pointer;
}
.chat-turn-navigation-tick {
  display: block;
  width: 8px;
  height: 2px;
  border-radius: 999px;
  background: #cbd5e1;
  transition: width 160ms cubic-bezier(0.22, 1, 0.36, 1), background-color 140ms ease-out;
}
.chat-turn-navigation-item:hover .chat-turn-navigation-tick { background: #94a3b8; }
.chat-turn-navigation-item.active .chat-turn-navigation-tick {
  width: 16px;
  background: #4f46e5;
}
.chat-turn-navigation-item:focus-visible { outline: 0; }
.chat-turn-navigation-preview {
  position: fixed;
  z-index: 2000;
  display: grid;
  gap: 3px;
  padding: 8px 10px;
  border: 1px solid rgba(199, 210, 254, 0.86);
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.97);
  box-shadow: 0 12px 28px rgba(15, 23, 42, 0.14);
  color: #334155;
  transform: translateY(-50%) translateX(-4px);
  will-change: opacity, transform;
  text-align: left;
  pointer-events: none;
}
.chat-turn-navigation-preview-enter-active,
.chat-turn-navigation-preview-leave-active {
  transition: opacity 140ms ease-out, transform 180ms cubic-bezier(0.22, 1, 0.36, 1);
}
.chat-turn-navigation-preview-enter-from,
.chat-turn-navigation-preview-leave-to {
  opacity: 0;
  transform: translateY(-50%) translateX(2px);
}
.chat-turn-navigation-preview-index {
  color: #6366f1;
  font-size: 10px;
  font-weight: 700;
  line-height: 14px;
}
.chat-turn-navigation-preview-text {
  overflow: hidden;
  color: #475569;
  font-size: 12px;
  line-height: 18px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
@media (prefers-reduced-motion: reduce) {
  .chat-turn-navigation-tick,
  .chat-turn-navigation-preview-enter-active,
  .chat-turn-navigation-preview-leave-active {
    transition: none;
  }
}
/* 输入区上方不要分割线（用户 2026-09-25）：上面挂着附件/目标/计划这些区块时，
   内容本身已经把区域分开了，再加一条横线是多余装饰。 */
.chat-footer {
  flex-shrink: 0;
  min-width: 0;
  position: relative;
  /* 输入区的左右留白在这里单点定义（用户 2026-09-28）：输入卡的内缘要正好落在信息流列的边界上，
     所以留白由容器出、宽度上限由外壳算成「内容列宽 + 两侧留白」（见 ProjectLayout 的 .shell-center 规则）。
     侧栏形态的 30px 规则（下方 .surface-side-panel 段）优先级更高，会覆盖这里。 */
  padding-left: var(--chat-gutter, 16px);
  padding-right: var(--chat-gutter, 16px);
}
/* 历史会话加载中（用户 2026-09-25）：切历史会话时占位，避免闪空白占位页 */
.chat-history-loading {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  height: 100%;
  color: #94a3b8;
  font-size: 13px;
}
/* 「加载更早」：长会话分页入口（2026-09-30）。用居中按钮 + 淡色提示，不做任何左侧竖条装饰。 */
.chat-load-earlier {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 10px 0 14px;
}
.chat-load-earlier-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 14px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #fff;
  color: #475467;
  font-size: 12px;
  cursor: pointer;
  transition: background-color .15s ease, border-color .15s ease;
}
.chat-load-earlier-btn:hover:not(:disabled) { background: #f8fafc; border-color: #cbd5e1; }
.chat-load-earlier-btn:disabled { cursor: progress; color: #94a3b8; }
.chat-load-earlier-hint { color: #b0b8c4; font-size: 11px; }
.chat-history-loading-spinner {
  width: 14px;
  height: 14px;
  border: 2px solid #e2e8f0;
  border-top-color: #94a3b8;
  border-radius: 50%;
  animation: chat-history-loading-spin 720ms linear infinite;
}
@keyframes chat-history-loading-spin {
  to { transform: rotate(360deg); }
}
@media (prefers-reduced-motion: reduce) {
  .chat-history-loading-spinner { animation: none; }
}

.chat-empty { display: flex; flex-direction: column; align-items: center; justify-content: center; height: 100%; gap: 12px; color: #999; }
.chat-empty.workspace-empty {
  align-items: stretch;
  justify-content: flex-start;
  gap: 0;
  padding: 6px 2px 10px;
}
.empty-title { font-size: 16px; font-weight: 600; color: #555; }
.empty-hint { font-size: 13px; color: #999; }
.chat-empty.workspace-empty .empty-title,
.chat-empty.workspace-empty .empty-hint {
  display: none;
}
/* 屏外轮次跳过布局与绘制（长会话滚动更省 CPU；内容仍在 DOM 里，find/复制不受影响）。
   `contain-intrinsic-size` 给浏览器一个占位尺寸，避免滚动条跳动。 */
.chat-turn {
  display: flex;
  flex-direction: column;
  gap: 2px;
  content-visibility: auto;
  contain-intrinsic-size: auto 320px;
}


.assistant-turn { display: flex; padding: 12px 0 8px; }
.assistant-body { max-width: 92%; min-width: 0; display: flex; flex-direction: column; }
.assistant-role-label {
  margin: 0 0 5px 2px;
  font-size: 12px;
  line-height: 16px;
  color: #94a3b8;
  font-weight: 600;
}
/* AI 回复不再套气泡卡片（用户 2026-09-25）：内容直接铺在对话画布上，
   用"AI 标签 + 左侧对齐"和用户气泡区分，不再画一个白底圆角框。 */
.assistant-bubble {
  position: relative;
  padding: 0;
  line-height: 1.7;
  word-break: break-word;
  font-size: 14px;
  color: #1f2937;
}
.assistant-flow {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.model-request-footer {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 3px 6px;
  min-height: 22px;
  margin: 4px 2px 0;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}
.model-request-footer.state-retrying { color: #b45309; }
.model-request-footer.state-recovered { color: #15803d; }
.model-request-footer.state-failed { color: #b91c1c; }
.model-request-footer-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  width: 14px;
  font-size: 12px;
}
.model-request-footer-label {
  flex: 0 0 auto;
  font-weight: 600;
  white-space: nowrap;
}
.model-request-footer-summary {
  min-width: 0;
  color: #64748b;
  overflow-wrap: anywhere;
}
.model-request-footer.state-failed .model-request-footer-summary { color: #991b1b; }
.model-request-footer-provider {
  flex-basis: 100%;
  margin-top: 2px;
  padding: 5px 8px;
  border-radius: 6px;
  background: #fef2f2;
  color: #7f1d1d;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.model-request-footer-actions {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
}
.model-request-footer-action {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  min-height: 20px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--color-accent, #4f46e5);
  cursor: pointer;
  font: inherit;
  font-weight: 500;
}
.model-request-footer-action:hover:not(:disabled) {
  color: var(--color-accent-hover, #4338ca);
  text-decoration: underline;
}
.model-request-footer-action:focus-visible {
  border-radius: 2px;
  outline: 2px solid rgba(37, 99, 235, 0.24);
  outline-offset: 2px;
}
.model-request-footer-action:disabled {
  cursor: not-allowed;
  opacity: .48;
}
.context-compaction-marker {
  margin: 6px 2px 0;
}
.context-compaction-details {
  border-radius: 8px;
  background: #f1f5f9;
  padding: 6px 10px;
}
.context-compaction-summary {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  list-style: none;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
  user-select: none;
}
.context-compaction-summary::-webkit-details-marker { display: none; }
.context-compaction-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  width: 14px;
  font-size: 12px;
}
.context-compaction-label {
  flex: 0 0 auto;
  font-weight: 600;
  white-space: nowrap;
}
.context-compaction-detail {
  min-width: 0;
  color: #64748b;
  overflow-wrap: anywhere;
}
.context-compaction-body {
  margin: 6px 0 0;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}
.assistant-inline-step-card {
  position: relative;
  color: #1f2937;
  font-size: 13px;
  padding: 5px 28px 5px 8px;
  margin: 1px 0;
  border-radius: 6px;
  background: #f4f6f8;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.05);
}
.assistant-inline-step-card + .assistant-inline-step-card { margin-top: 1px; }
.assistant-inline-step-card.kind-skill .process-title {
  color: #134e4a;
}
.assistant-inline-step-card.kind-subagent .process-title {
  color: #1e3a8a;
}
.assistant-inline-step-card.is-compact-internal-card .process-title {
  color: #1e293b;
}
.process-main { display: flex; align-items: flex-start; gap: 0; }
.process-content { min-width: 0; flex: 1; }
.process-head { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.process-title { color: #0f172a; }
/* 收起态的目标标识（用户 2026-09-28）：同一轮多个文件读写/命令调用时一眼可辨，
   避免三张「写入文件」卡片看起来完全相同。 */
.process-target { min-width: 0; max-width: 46%; overflow: hidden; color: #64748b; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.process-running {
  flex: 0 0 auto;
  font-size: 12px;
  color: #0284c7;
}
.process-time { font-size: 12px; color: #64748b; }
.assistant-reasoning {
  min-width: 0;
  margin: 1px 0 5px;
  color: #64748b;
  font-size: 13px;
}
.reasoning-toggle {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  min-height: 28px;
  max-width: 100%;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #64748b;
  cursor: pointer;
  font: inherit;
  font-weight: 600;
  padding: 3px 5px 3px 1px;
  text-align: left;
}
.reasoning-toggle:hover {
  color: #334155;
  background: rgba(241, 245, 249, 0.72);
}
.reasoning-toggle:focus-visible {
  outline: 2px solid rgba(59, 130, 246, 0.32);
  outline-offset: 2px;
}
.reasoning-status-dot {
  flex: 0 0 auto;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #94a3b8;
}
.assistant-reasoning.is-running .reasoning-status-dot {
  background: var(--color-accent, #4f46e5);
  box-shadow: 0 0 0 4px rgba(59, 130, 246, 0.10);
  animation: reasoning-pulse 1.4s ease-in-out infinite;
}
.reasoning-chevron {
  flex: 0 0 auto;
  width: 7px;
  height: 7px;
  margin: -3px 2px 0 3px;
  border-right: 1.5px solid currentColor;
  border-bottom: 1.5px solid currentColor;
  transform: rotate(45deg);
  transition: transform .18s ease;
}
.reasoning-toggle.is-expanded .reasoning-chevron {
  margin-top: 3px;
  transform: rotate(225deg);
}
.reasoning-content {
  min-width: 0;
  margin: 3px 0 5px 4px;
  padding: 1px 0 1px 11px;
  color: #64748b;
  font-size: 13px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.assistant-reasoning.is-running .reasoning-content {
  color: #475569;
}
@keyframes reasoning-pulse {
  0%, 100% { opacity: .55; }
  50% { opacity: 1; }
}
.assistant-output { color: #333; }
.assistant-output + .assistant-output { margin-top: 8px; }
.assistant-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 6px;
  color: #94a3b8;
  font-size: 11px;
  line-height: 16px;
}
.assistant-duration::before {
  content: '·';
  margin-right: 4px;
  color: #cbd5e1;
}
/* 每轮结束后的排查入口（用户 2026-10-29）：纯图标、默认弱化，hover/聚焦才提亮。
   与时间/耗时同一行，不占额外高度；不使用左侧竖条（全局规范）。 */
.assistant-trace-copy {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font-size: 11px;
  line-height: 1;
  cursor: pointer;
  opacity: 0.5;
  transition: opacity 0.15s ease;
}
.assistant-trace-copy:hover,
.assistant-trace-copy:focus-visible {
  opacity: 1;
}
.assistant-trace-copy .anticon {
  font-size: 11px;
}
/* 回答后的推荐下一步（用户 2026-09-25）：改为输入框上方的动态胶囊。
   改位置的理由：下一步动作发生在输入框这里，就近给建议、不用回滚历史；
   气泡区保持干净。样式沿用系统色板（石板灰默认 / 靛蓝 hover）+ 前置引导箭头。 */
.composer-suggestions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 0 2px 8px;
}
/* 推荐下一步胶囊：与空对话状态下输入框上方的快捷胶囊（AiQuickActions 的 .ai-quick-action）
   完全一致——全圆角 999px、同样的描边/底色/字号/hover 上浮；**不带左侧图标**（用户 2026-09-25）。 */
.next-question-chip {
  display: inline-flex;
  align-items: center;
  max-width: 100%;
  padding: 4px 12px;
  border: 1px solid #e8ecf3;
  border-radius: 999px;
  background: #fff;
  color: #475569;
  cursor: pointer;
  font: inherit;
  font-size: 12px;
  line-height: 18px;
  text-align: left;
  overflow-wrap: anywhere;
  transition: border-color .15s ease, background .15s ease, color .15s ease, transform .15s ease;
}
.next-question-chip:hover {
  transform: translateY(-1px);
  border-color: rgba(99, 102, 241, .4);
  background: #f5f7ff;
  color: #4f46e5;
}
.chip-list { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.file-chip { border: 1px solid var(--color-accent-border, #c7d2fe); border-radius: 999px; padding: 3px 9px; font: inherit; font-size: 12px; background: #f0f9ff; color: #0369a1; cursor: pointer; }
.file-chip:hover { border-color: var(--color-accent-border, #c7d2fe); background: var(--color-accent-soft, #eef2ff); }
.todo-list { list-style: none; padding: 0; margin: 8px 0 0; display: flex; flex-direction: column; gap: 5px; }
.todo-item { display: grid; grid-template-columns: 22px minmax(0, 1fr) auto; gap: 7px; align-items: center; padding: 6px 8px; border-radius: 8px; background: rgba(255, 255, 255, 0.78); border: 1px solid var(--color-accent-soft-hover, #e0e7ff); }
.todo-index { width: 18px; height: 18px; border-radius: 50%; background: var(--color-accent-soft-hover, #e0e7ff); color: var(--color-accent-hover, #4338ca); display: inline-flex; align-items: center; justify-content: center; font-size: 11px; font-weight: 700; }
.todo-text { color: #374151; overflow-wrap: anywhere; }
.todo-status { font-size: 11px; color: #64748b; border: 1px solid #e2e8f0; border-radius: 999px; padding: 1px 6px; background: #f8fafc; white-space: nowrap; }
.todo-status.status-completed { color: #047857; border-color: #bbf7d0; background: #f0fdf4; }
.todo-status.status-in_progress, .todo-status.status-running { color: var(--color-accent-hover, #4338ca); border-color: #bfdbfe; background: var(--color-accent-soft, #eef2ff); }
.todo-status.status-blocked, .todo-status.status-failed { color: #64748b; border-color: #e2e8f0; background: #f8fafc; }
.mermaid-preview { margin-top: 8px; padding: 10px; border: 1px solid var(--color-accent-border, #c7d2fe); border-radius: 8px; background: rgba(255, 255, 255, 0.86); overflow-x: auto; }
.mermaid-svg :deep(svg) { max-width: 100%; height: auto; display: block; margin: 0 auto; }
.mermaid-source { margin: 0; white-space: pre; font-size: 12px; color: #555; }
.process-debug { margin-top: 8px; }
.debug-toggle {
  position: absolute;
  top: 5px;
  right: 8px;
  width: 22px;
  height: 22px;
  margin: 0;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: #94a3b8;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: color .16s ease, background-color .16s ease, box-shadow .16s ease;
}
.debug-toggle:hover {
  background: rgba(14, 165, 233, 0.1);
  color: #0284c7;
  box-shadow: 0 4px 12px rgba(14, 165, 233, 0.12);
}
.debug-toggle:focus-visible {
  outline: 2px solid rgba(14, 165, 233, 0.35);
  outline-offset: 2px;
}
.debug-toggle-arrow {
  width: 7px;
  height: 7px;
  border-right: 1.8px solid currentColor;
  border-bottom: 1.8px solid currentColor;
  transform: translateX(-1px) rotate(-45deg);
  transition: transform .18s ease;
}
.debug-toggle.expanded .debug-toggle-arrow {
  transform: translateY(-1px) rotate(45deg);
}
.debug-content { margin-top: 8px; padding-top: 8px; border-top: 1px solid #f0f2f5; display: flex; flex-direction: column; gap: 8px; }
.detail-section { display: flex; flex-direction: column; gap: 2px; }
.detail-label { font-size: 12px; color: #8c8c8c; }
.detail-value { font-size: 12px; color: #555; white-space: pre-wrap; word-break: break-word; }
.detail-pre { margin: 0; padding: 8px 10px; border-radius: 6px; background: #fafafa; border: 1px solid #f0f2f5; max-height: 220px; overflow: auto; font-family: 'SF Mono','Consolas','Monaco',monospace; white-space: pre-wrap; word-break: break-word; }
.thinking-line { display: flex; align-items: center; gap: 8px; padding: 8px 0; }
.thinking-dots { display: flex; gap: 4px; }
.thinking-dots i { display: block; width: 6px; height: 6px; border-radius: 50%; background: #4f46e5; animation: bounce 1.2s infinite; font-style: normal; }
.thinking-dots i:nth-child(1) { animation-delay: 0s; }
.thinking-dots i:nth-child(2) { animation-delay: 0.2s; }
.thinking-dots i:nth-child(3) { animation-delay: 0.4s; }
@keyframes bounce { 0%, 60%, 100% { transform: translateY(0); opacity: 0.4; } 30% { transform: translateY(-4px); opacity: 1; } }
.thinking-label { font-size: 13px; color: #999; }
.model-request-inline { display: inline-flex; align-items: center; gap: 6px; color: #64748b; font-size: 13px; }
.model-request-phase-separator { color: #cbd5e1; font-weight: 700; }

.runtime-pill-row {
  --task-pill-max-width: min(360px, 100%);
  position: relative;
  width: 100%;
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px;
  padding: 10px 14px 10px;
  background: #fff;
}
.task-progress-wrap {
  position: relative;
  min-width: 0;
  width: fit-content;
  /* 必须与胶囊共用同一个宽度上限：只给胶囊设 max-width 时，超长标题下 wrap
     仍按「未截断的 max-content」撑宽（实测 ~550px vs 胶囊 360px），于是被居中
     的是一个更宽的 wrap，而胶囊左对齐在其中，视觉上向左偏离中心（AI 计划
     浮框按 wrap 的 left:50% 定位，也会跟着偏）。 */
  max-width: var(--task-pill-max-width);
}
.task-progress-pill {
  display: grid;
  grid-template-columns: 10px auto minmax(0, 1fr);
  align-items: center;
  gap: 6px;
  width: fit-content;
  max-width: var(--task-pill-max-width);
  border: 1px solid rgba(79, 70, 229, 0.14);
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.96);
  box-shadow: 0 8px 18px rgba(15, 23, 42, 0.045);
  color: #475569;
  cursor: pointer;
  font: inherit;
  padding: 4px 10px;
  text-align: left;
}
.task-progress-pill:hover .task-title { color: #4f46e5; }
.task-dot, .task-step-dot {
  width: 8px;
  height: 8px;
  border-radius: 999px;
  background: #cbd5e1;
}
.task-dot.status-running,
.task-dot.status-pending,
.task-step-dot.status-running,
.task-step-dot.status-pending {
  background: #4f46e5;
  box-shadow: 0 0 0 4px rgba(79, 70, 229, 0.10);
}
.task-dot.status-completed,
.task-step-dot.status-completed { background: #10b981; }
/* 失败/取消终态仍保留胶囊行，失败用红色圆点提示任务停在哪一步 */
.task-dot.status-failed,
.task-step-dot.status-failed {
  background: #ef4444;
  box-shadow: 0 0 0 4px rgba(239, 68, 68, 0.10);
}
.task-dot.status-cancelled,
.task-step-dot.status-cancelled { background: #94a3b8; }
.task-step {
  color: #64748b;
  font-size: 12px;
  font-weight: 650;
  white-space: nowrap;
}
.task-title {
  min-width: 0;
  color: #334155;
  font-size: 12px;
  font-weight: 700;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.task-popover {
  position: absolute;
  bottom: calc(100% + 8px);
  left: 50%;
  z-index: 20;
  width: min(420px, calc(100vw - 48px));
  max-height: 220px;
  overflow: auto;
  transform: translateX(-50%);
  border: 1px solid rgba(79, 70, 229, 0.14);
  border-radius: 8px;
  background: #fff;
  box-shadow: 0 14px 36px rgba(15, 23, 42, 0.12);
  padding: 10px;
}
.task-popover-title {
  color: #64748b;
  font-size: 12px;
  font-weight: 700;
  line-height: 18px;
  margin-bottom: 8px;
}
.task-step-list {
  display: grid;
  gap: 7px;
  max-height: 172px;
  overflow: auto;
  padding-right: 2px;
}
.task-step-row {
  display: grid;
  grid-template-columns: 10px minmax(0, 1fr);
  align-items: start;
  gap: 8px;
}
.task-step-row .task-step-dot { margin-top: 6px; }
.task-step-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 10px;
  align-items: baseline;
}
.task-step-body strong {
  min-width: 0;
  color: #334155;
  font-size: 13px;
  font-weight: 700;
  overflow-wrap: anywhere;
}
.task-step-body span {
  color: #94a3b8;
  font-size: 12px;
  white-space: nowrap;
}

/* 本轮召回的记忆：回复气泡下方左下角的极淡小字，点击展开极简明细。
   用行内展开而不是绝对定位弹层：不会被滚动容器裁剪，也不会因内容变长溢出。 */
.assistant-memory-hint {
  margin: 2px 0 0 2px;
  max-width: min(560px, 100%);
}
.assistant-memory-trigger {
  border: 0;
  background: none;
  padding: 0;
  color: #b8c0ca;
  font: inherit;
  font-size: 11px;
  line-height: 16px;
  cursor: pointer;
  text-align: left;
}
.assistant-memory-trigger:hover { color: #7c8794; text-decoration: underline; }
.assistant-memory-detail {
  margin-top: 4px;
  max-height: 168px;
  overflow: auto;
  padding: 6px 8px;
  border: 1px solid #eef2f6;
  border-radius: 8px;
  background: #fcfdfe;
}
.assistant-memory-dimensions {
  margin: 0 0 4px;
  color: #9aa5b1;
  font-size: 11px;
  line-height: 15px;
}
.assistant-memory-items {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 2px;
}
.assistant-memory-item { min-width: 0; }
.assistant-memory-item-content {
  display: block;
  color: #8b95a1;
  font-size: 11px;
  line-height: 16px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.assistant-memory-empty,
.assistant-memory-more {
  margin: 2px 0 0;
  color: #b8c0ca;
  font-size: 11px;
  line-height: 15px;
}

.cursor {
  display: inline-block; width: 8px; height: 16px; background: #4f46e5;
  animation: blink 0.8s infinite; vertical-align: text-bottom; margin-left: 2px; border-radius: 1px;
}
.assistant-user-response {
  display: grid;
  gap: 6px;
  margin: 8px 0;
  padding: 8px 10px;
  border-radius: 6px;
  background: #f8fafc;
  color: #334155;
  font-size: 13px;
  line-height: 1.55;
}
.assistant-user-response-head {
  display: flex;
  align-items: center;
  gap: 8px;
}
.assistant-user-response-label {
  color: #64748b;
  font-weight: 600;
}
.assistant-user-response-content {
  min-width: 0;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.assistant-user-response-time {
  color: #94a3b8;
  font-size: 11px;
  white-space: nowrap;
}
.assistant-user-response-qa {
  display: grid;
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.assistant-user-response-qa-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 2px;
  padding: 6px 8px;
  border-radius: 6px;
  background: #fff;
  border: 1px solid rgba(226, 232, 240, 0.8);
}
.assistant-user-response-qa-row .qa-question {
  color: #64748b;
  font-size: 12px;
  overflow-wrap: anywhere;
}
.assistant-user-response-qa-row .qa-answer {
  color: #0f172a;
  font-weight: 550;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.assistant-user-response-qa-row .qa-answer.is-skipped {
  color: #94a3b8;
  font-weight: 500;
}
@keyframes blink { 50% { opacity: 0; } }

/* 侧栏形态的对话留白是 30px：把变量就地覆盖成 30px，让「信息流内边距 / 输入区内边距 /
   输入区宽度上限（外壳里算成 内容列宽 + --chat-gutter * 2）」三处共用同一份数值，
   不会再出现"只改了一边导致输入卡比信息流窄"的情况。 */
.chat-panel.surface-side-panel { --chat-gutter: 30px; }

.chat-panel.surface-side-panel .chat-scroll {
  padding: 14px var(--chat-gutter, 30px) 10px;
}

.chat-panel.surface-side-panel .chat-footer {
  /* 底部留白 28px → 12px（用户 2026-09-25：输入框离底部太远，要更贴底）。
     原来留 28px 是为了让输入卡的投影在裁剪盒内画得下；现在把卡片投影收小
     （ChatComposer 的 .composer：0 6px 18px → 0 4px 10px -2px），12px 就够。 */
  padding: 10px var(--chat-gutter, 30px) 12px;
  background:
    linear-gradient(180deg, rgba(255, 255, 255, 0.72), rgba(255, 255, 255, 0.96));
  backdrop-filter: blur(12px);
}

/* 侧栏底部已有 10px 上内边距，胶囊行不再叠加顶部间距，保证上下留白均衡、视觉居中 */
.chat-panel.surface-side-panel .runtime-pill-row {
  padding-top: 0;
}

/* 侧栏形态的输入卡片：与 ChatComposer 的卡片同形（上＝输入、下＝快捷按钮行＋发送）。
   历史写成 align-items:center + padding:8px 是给"按钮在左、输入在右"的横向布局用的，
   会在卡片改成纵向时把内容挤成中间一条（2026-09-25 修正）。 */
.chat-panel.surface-side-panel :deep(.composer) {
  width: min(100%, 100%);
  align-items: stretch;
  gap: 8px;
  margin: 0 auto;
  padding: 8px 0 4px;
  border: 1px solid rgba(214, 222, 235, 0.9);
  border-radius: 22px;
  background: #fff;
  /* 阴影控制在留白内（.chat-panel 是 overflow:hidden 的裁剪盒）：
     12px 偏移 + 28px 模糊会超出底部留白被切，改为 6px/18px。 */
  box-shadow: 0 6px 18px rgba(15, 23, 42, 0.06);
}

/* 只作用于方形图标按钮：chip（技能/引用资源）是自适应宽度的胶囊，不能被 36×36 框死
   （否则文字溢出按钮盒子、和相邻按钮视觉重叠）。
   用户 2026-10-08：底行的「添加（+）」不是发送类按钮，必须与技能/引用资源同为 28px 高，
   所以一并排除 `.c-add`，让它走 ChatComposer 自己的 28px 圆形样式。 */
.chat-panel.surface-side-panel :deep(.c-btn:not(.c-chip):not(.c-add)) {
  width: 36px;
  height: 36px;
  border-color: rgba(203, 213, 225, 0.88);
  /* 正圆（用户 2026-09-25：方形按钮统一纯圆），此前 11px 方角 */
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.92);
  color: #4f46e5;
}

.chat-panel.surface-side-panel :deep(.c-btn:not(.c-chip):not(.c-add):hover) {
  border-color: rgba(99, 102, 241, 0.42);
  background: #eef2ff;
}

.chat-panel.surface-side-panel :deep(.c-input) {
  min-height: calc(1.5em * 3 + 20px);
  max-height: 240px;
  border: 0;
  border-radius: 0;
  padding: 10px 4px;
  background: transparent;
  color: #1e293b;
  box-shadow: none;
}

.chat-panel.surface-side-panel :deep(.c-input:focus) {
  border-color: transparent;
  box-shadow: none;
}

.chat-panel.surface-side-panel :deep(.c-send) {
  border-color: transparent;
  background: linear-gradient(135deg, #a5b4fc, #818cf8);
  color: #fff;
  box-shadow: 0 10px 22px rgba(99, 102, 241, 0.2);
}

.chat-panel.surface-side-panel :deep(.c-send:hover:not(:disabled)) {
  background: linear-gradient(135deg, #818cf8, #6366f1);
}

.chat-panel.surface-side-panel :deep(.c-stop) {
  border-color: rgba(248, 113, 113, 0.28);
  background: rgba(254, 242, 242, 0.86);
  color: #dc2626;
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.7);
}

.chat-panel.surface-side-panel :deep(.c-stop:hover) {
  border-color: rgba(239, 68, 68, 0.42);
  background: #fff1f2;
  color: rgb(185, 28, 28);
}

</style>





<style scoped>
/* 用户 2026-09-30：AI 回复前的「AI」标签已从模板删除；这里兜一层隐藏，并把信息流字号对齐 DSH（13px/22px）。 */
.assistant-role-label { display: none !important; }
.assistant-body { font-size: 13px; line-height: 22px; }
</style>


<style scoped>
/* 用户 2026-09-30：**过程折叠摘要行**（对齐 DeepSeek Harness 的「已完成，用时 … ▾」）。
   样式沿用本文件「思考过程」那一套：浅底 + 1px 描边 + 圆角 + 行尾 chevron；**不使用左侧竖条**（遵守全局规范）。 */
.assistant-process-toggle {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  margin: 2px 0 6px;
  padding: 6px 10px;
  border: 1px solid #eef2f7;
  border-radius: 9px;
  background: #f8fafc;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
  text-align: left;
  cursor: pointer;
}
.assistant-process-toggle:hover { border-color: #cbd5e1; color: #475569; }
/* 第二版（用户 2026-09-30）：**删掉状态圆点与"用时/步数"元信息**（用户明确说都没有意义）；
   折叠行只剩「过程」二字 + 行尾 chevron。 */
.assistant-process-label { flex: 0 0 auto; font-weight: 500; }
.assistant-process-chevron {
  flex: 0 0 auto;
  width: 7px;
  height: 7px;
  border-right: 1.5px solid currentColor;
  border-bottom: 1.5px solid currentColor;
  transform: rotate(45deg);
  transition: transform .16s ease;
}
.assistant-process-toggle.is-expanded .assistant-process-chevron { transform: rotate(-135deg); }
</style>



<style scoped>
/* 用户 2026-09-30：折叠行补上"步数 · 耗时"（信息来自过程条目本身，确定性）；
   仍然**不写**"正在处理/已完成"，也**不用**绿点黄点（用户明确说那些没有意义）。 */
.assistant-process-meta { flex: 0 0 auto; color: #94a3b8; margin-left: 6px; }
.assistant-process-chevron { margin-left: auto; }
/* 对话流密度（2026-12-14）：标记、步骤卡、Markdown 段落各自带外边距，叠加后每两块之间
   会空出一整行。这里只收紧对话流内部，不改文档/帮助页的阅读间距。 */
.assistant-turn { padding: 6px 0 4px; }
.assistant-flow { gap: 4px; }
.assistant-flow .markdown-body :deep(p) { margin-bottom: 2px; }
.assistant-flow .assistant-output + .assistant-output { margin-top: 2px; }
.assistant-flow .assistant-inline-step-card { margin: 0; }
</style>
