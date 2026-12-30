<template>
  <a-modal
    :open="open"
    width="min(1240px, calc(100vw - 48px))"
    :footer="null"
    :destroy-on-close="false"
    wrap-class-name="workbench-quality-center-modal"
    @update:open="$emit('update:open', $event)"
  >
    <template #title>
      <div class="quality-center-title">
        <strong>{{ $t('数据质量中心') }}</strong>
        <span>{{ $t('项目级数据来源质量总览：评分、问题明细与处置') }}</span>
      </div>
    </template>

    <div class="quality-center-body">
      <aside
        class="quality-center-sources"
        :aria-label="$t('数据来源质量列表')"
      >
        <div class="quality-center-sources-head">
          <strong>{{ $t('数据来源（\u007b0\u007d）', [datasources.length]) }}</strong>
          <div class="quality-center-sources-head-actions">
            <a-tooltip :title="$t('对勾选的数据来源批量发起质量评估（后台执行）')">
              <a-button
                type="primary"
                size="small"
                :disabled="!selectedSourceIds.size || batchAssessing"
                :loading="batchAssessing"
                @click="$emit('batch-assess', selectedDatasourceList)"
              > {{ $t('批量评估\u007b0\u007d', [selectedSourceIds.size ? `（${selectedSourceIds.size}）` : '']) }}
              </a-button>
            </a-tooltip>
            <a-tooltip :title="$t('刷新质量摘要与问题计数')">
              <a-button
                type="text"
                size="small"
                :aria-label="$t('刷新质量中心')"
                @click="$emit('refresh')"
              >
                <ReloadOutlined />
              </a-button>
            </a-tooltip>
          </div>
        </div>
        <div class="quality-center-source-list">
          <div
            v-for="datasource in datasources"
            :key="datasource.key || datasource.id"
            class="quality-center-source-row"
            :class="{ 'is-active': String(datasource.id) === String(selectedId) }"
          >
            <a-checkbox
              class="quality-center-source-select"
              :checked="selectedSourceIds.has(String(datasource.id))"
              :aria-label="$t('勾选 \u007b0\u007d 参与批量评估', [datasource.name])"
              @change="event => toggleSourceSelect(datasource, event.target.checked)"
            />
            <button
              type="button"
              class="quality-center-source-main"
              @click="selectedId = String(datasource.id)"
            >
              <span class="quality-center-source-name">
                <DatabaseOutlined />
                <strong :title="datasource.name">{{ datasource.name }}</strong>
              </span>
              <span class="quality-center-source-badges">
                <span
                  v-if="datasource.hasReport && datasource.score !== null"
                  class="quality-center-source-score"
                  :class="`tone-${scoreTone(datasource.score)}`"
                >
                  {{ $t('\u007b0\u007d分', [datasource.score]) }} </span>
                <span v-else class="quality-center-source-score is-pending">{{ $t('待评估') }}</span>
                <span
                  v-if="datasource.openFindingCount > 0"
                  class="quality-center-source-issue"
                  :class="{ 'is-blocking': datasource.blockingFindingCount > 0 }"
                >
                  {{ $t('\u007b0\u007d 问题', [datasource.openFindingCount]) }} </span>
              </span>
              <span class="quality-center-source-meta">
                {{ $t('\u007b0\u007d · \u007b1\u007d 张表', [datasource.typeLabel, datasource.tableCount]) }}<template v-if="datasource.hasReport && datasource.completedAt"> · {{ formatTime(datasource.completedAt) }}</template>
              </span>
            </button>
          </div>
          <div v-if="!datasources.length" class="quality-center-source-empty"> {{ $t('还没有可评估的数据来源，请先在数据来源树中接入数据。') }} </div>
        </div>
      </aside>

      <main class="quality-center-detail">
        <div
          v-if="!selectedDatasource"
          class="quality-center-detail-empty"
        >
          <SafetyCertificateOutlined />
          <strong>{{ $t('选择左侧数据来源') }}</strong>
          <span>{{ $t('查看质量评分与六个维度的问题明细，并逐条定位、预览、标记或交给 AI 处理。') }}</span>
        </div>

        <template v-else>
          <div class="quality-center-detail-head">
            <div class="quality-center-detail-title">
              <strong>{{ selectedDatasource.name }}</strong>
              <a-tag :color="detailStatusTag.color">{{ detailStatusTag.label }}</a-tag>
            </div>
            <div class="quality-center-detail-actions">
              <template v-if="canPauseRun || canResumeRun || canCancelRun">
                <a-tooltip v-if="canPauseRun" :title="$t('暂停评估')">
                  <a-button type="text" shape="circle" :aria-label="$t('暂停评估')" @click="$emit('pause')">
                    <PauseCircleOutlined />
                  </a-button>
                </a-tooltip>
                <a-tooltip v-if="canResumeRun" :title="$t('继续评估')">
                  <a-button type="text" shape="circle" :aria-label="$t('继续评估')" @click="$emit('resume')">
                    <PlayCircleOutlined />
                  </a-button>
                </a-tooltip>
                <a-tooltip v-if="canCancelRun" :title="$t('取消评估')">
                  <a-button type="text" danger shape="circle" :aria-label="$t('取消评估')" @click="$emit('cancel')">
                    <StopOutlined />
                  </a-button>
                </a-tooltip>
                <a-tooltip :title="$t('刷新运行状态')">
                  <a-button type="text" shape="circle" :aria-label="$t('刷新运行状态')" @click="$emit('refresh-run')">
                    <ReloadOutlined />
                  </a-button>
                </a-tooltip>
              </template>
              <a-button
                v-if="canAiReview"
                size="small"
                type="primary"
                @click="$emit('ai-review')"
              >
                <AiSparkleIcon />
                {{ aiSummary.summary ? $t('重新生成 AI 解读') : $t('生成 AI 解读') }}
              </a-button>
              <a-button
                v-if="!canCancelRun && selectedDatasource.hasReport"
                size="small"
                @click="$emit('assess', selectedDatasource)"
              > {{ $t('重新评估') }} </a-button>
              <a-button
                v-else-if="!canCancelRun"
                type="primary"
                size="small"
                @click="$emit('assess', selectedDatasource)"
              >
                <SafetyCertificateOutlined /> {{ $t('开始评估') }} </a-button>
              <a-tooltip :title="$t('采样预算：每次评估每个表最多拉取的行数（样本画像与口径建议基于该样本）')">
                <a-select
                  size="small"
                  class="quality-center-sampling-select"
                  :value="samplingConfig.limit_per_table"
                  :options="samplingBudgetOptions"
                  :loading="samplingSaving"
                  @change="saveSamplingLimit"
                />
              </a-tooltip>
            </div>
          </div>

          <!-- 一句话结论：现在什么状态、下一步做什么 -->
          <section
            v-if="nextStepGuidance"
            class="quality-center-guidance"
            :class="`quality-center-guidance--${nextStepGuidance.level}`"
            :aria-label="$t('当前结论与下一步')"
          >
            <div class="quality-center-guidance-copy">
              <strong>{{ nextStepGuidance.title }}</strong>
              <span>{{ nextStepGuidance.detail }}</span>
            </div>
            <div v-if="nextStepGuidance.primary || nextStepGuidance.secondary" class="quality-center-guidance-actions">
              <a-button
                v-if="nextStepGuidance.secondary"
                size="small"
                @click="handleGuidanceAction(nextStepGuidance.secondary.action)"
              >
                {{ nextStepGuidance.secondary.label }}
              </a-button>
              <a-button
                v-if="nextStepGuidance.primary"
                type="primary"
                size="small"
                @click="handleGuidanceAction(nextStepGuidance.primary.action)"
              >
                {{ nextStepGuidance.primary.label }}
              </a-button>
            </div>
          </section>

          <!-- 右侧 TAB 分区：多维评估 / 身份键 / 准确性比对基准 / 执行明细 / 问题明细 / 业务口径，各自独立滚动 -->
          <a-tabs
            v-model:activeKey="detailTab"
            class="quality-center-detail-tabs"
          >
            <a-tab-pane key="overview" :tab="$t('多维评估')">
              <div class="quality-center-tab-body quality-center-tab-overview">

          <div class="quality-center-summary">
            <div
              v-if="centerReadiness.signals.length && selectedDatasource.hasReport"
              class="quality-center-readiness"
              :aria-label="$t('建模就绪度')"
            >
              <a-tag :color="centerReadiness.tone === 'ready' ? 'green' : centerReadiness.tone === 'danger' ? 'red' : 'orange'">
                {{ centerReadiness.label }}
              </a-tag>
              <span
                v-for="signal in centerReadiness.signals"
                :key="signal.text"
                :class="`tone-${signal.tone}`"
              >
                {{ signal.text }}
              </span>
            </div>
            <div class="quality-center-summary-facts">
              <div>
                <span>{{ $t('综合评分') }}</span>
                <strong>{{ scoreLabel }}</strong>
              </div>
              <div>
                <span>{{ $t('未处理问题') }}</span>
                <strong>{{ $t('\u007b0\u007d 项', [openFindingCount]) }}</strong>
              </div>
              <div>
                <span>{{ $t('阻断') }}</span>
                <strong>{{ $t('\u007b0\u007d 项', [blockingFindingCount]) }}</strong>
              </div>
              <div>
                <span>{{ $t('最近评估') }}</span>
                <strong>{{ selectedDatasource.completedAt ? formatTime(selectedDatasource.completedAt) : $t('尚未评估') }}</strong>
              </div>
            </div>
            <!-- 质量维度评估：六个维度一个不落（含已通过/待评估的维度），每个维度列出本维度检查项与本维度问题 -->
            <div
              v-if="qualityDimensionLevels.length"
              class="quality-center-levels"
              :aria-label="$t('质量维度评估')"
            >
              <article
                v-for="level in qualityDimensionLevels"
                :key="level.key"
                class="quality-center-level"
                :class="[
                  `is-${qualityDimensionStateTone(level.state)}`,
                  qualityDimensionScanTone(level.scanState) ? `is-scan-${qualityDimensionScanTone(level.scanState)}` : '',
                  { 'is-expanded': isLevelExpanded(level) },
                ]"
              >
                <button
                  type="button"
                  class="quality-center-level-head"
                  :aria-expanded="isLevelExpanded(level)"
                  @click="toggleLevel(level.key)"
                >
                  <span class="quality-center-level-order">{{ $t('维度 \u007b0\u007d', [level.order]) }}</span>
                  <span class="quality-center-level-name">
                    <strong>{{ level.label }}</strong>
                    <small>{{ level.description }}</small>
                  </span>
                  <!-- 扫描进行中：徽标显示本轮进度（扫描中/已扫描/待扫描）——逐个维度过就是进度 -->
                  <span
                    v-if="level.scanStateLabel"
                    class="quality-center-level-state is-scan"
                    :class="`is-${level.scanState}`"
                  >
                    {{ level.scanStateLabel }}
                  </span>
                  <span v-else class="quality-center-level-state">{{ level.stateLabel }}</span>
                  <span class="quality-center-level-score">{{ level.evaluated ? $t('\u007b0\u007d分', [level.score]) : $t('未评分') }}</span>
                  <span class="quality-center-level-counts">
                    <em v-if="level.checkStats.total">{{ $t('检查 \u007b0\u007d 项', [level.checkStats.total]) }}</em>
                    <em v-if="level.issueCount">{{ $t('问题 \u007b0\u007d', [level.issueCount]) }}</em>
                    <em v-if="level.openCount" class="is-open">{{ $t('待处理 \u007b0\u007d', [level.openCount]) }}</em>
                    <em v-if="level.blockingCount" class="is-blocking">{{ $t('阻断 \u007b0\u007d', [level.blockingCount]) }}</em>
                  </span>
                  <DownOutlined class="quality-center-level-chevron" />
                </button>
                <div v-if="isLevelExpanded(level)" class="quality-center-level-body">
                  <p v-if="level.gapReason" class="quality-center-level-gap">
                    <WarningOutlined /> {{ $t('本维度未扫描：\u007b0\u007d', [level.gapReason]) }} <a
                      v-if="level.key === 'accuracy'"
                      class="quality-center-gap-action"
                      @click="openReferenceBindingSetup"
                    >{{ $t('配置比对基准') }}</a>
                    <a
                      v-if="level.key === 'identifiability'"
                      class="quality-center-gap-action"
                      @click="jumpToIdentityTab"
                    >{{ $t('去配置身份键') }}</a>
                  </p>
                  <div class="quality-center-level-checks">
                    <div class="quality-center-level-checks-head">
                      <strong>{{ $t('本维度检查项') }}</strong>
                      <span> {{ $t('通过 \u007b0\u007d · 告警 \u007b1\u007d · 失败 \u007b2\u007d · 未检查 \u007b3\u007d', [level.checkStats.passed, level.checkStats.warn, level.checkStats.failed, level.checkStats.notChecked]) }}
                      </span>
                    </div>
                    <p
                      v-if="!level.checks.length"
                      class="quality-center-level-empty"
                    > {{ $t('本次没有返回这一维度的检查执行事实。') }} </p>
                    <div
                      v-for="(check, index) in level.checks"
                      :key="`${level.key}-${check.checkKey}-${index}`"
                      class="quality-center-check-coverage-row"
                    >
                      <div class="quality-center-check-coverage-name">
                        <strong>{{ coverageTitle(check) }}</strong>
                        <small>{{ coverageCheckIdentifier(check) }}</small>
                      </div>
                      <div class="quality-center-check-coverage-status">
                        <a-tag :color="coverageExecutionColor(check.executionState)">{{ coverageExecutionLabel(check.executionState) }}</a-tag>
                        <a-tag :color="coverageStatusColor(check.status)">{{ coverageStatusLabel(check.status) }}</a-tag>
                      </div>
                      <div class="quality-center-check-coverage-meta">
                        <span>{{ $t('范围 \u007b0\u007d', [displayScope(check.scanScope)]) }}</span>
                        <span>{{ coverageEvidenceLabel(check) }}</span>
                        <span>{{ coverageIssueLabel(check) }}</span>
                        <span v-if="check.affectedCount != null">{{ $t('受影响 \u007b0\u007d', [displayCount(check.affectedCount)]) }}</span>
                        <span v-if="coverageContextLabel(check)">{{ coverageContextLabel(check) }}</span>
                      </div>
                      <p v-if="check.reason"><b>{{ coverageReasonLabel(check.executionState) }}</b>{{ check.reason }}</p>
                    </div>
                  </div>
                  <div class="quality-center-level-foot">
                    <span> {{ $t('本维度问题 \u007b0\u007d 项', [level.issueCount]) }}<template v-if="level.openCount">{{ $t('（待处理 \u007b0\u007d）', [level.openCount]) }}</template>
                    </span>
                    <a-button
                      type="link"
                      size="small"
                      @click="jumpToDimensionFindings(level.key)"
                    > {{ $t('查看本维度问题') }} </a-button>
                  </div>
                </div>
              </article>
            </div>
            <p
              v-if="!selectedDatasource.hasReport"
              class="quality-center-summary-note"
            > {{ $t('该数据来源还没有质量评估结果，点击右上角「开始评估」运行质量扫描后，六个维度会显示各自扫了什么、哪几个已经通过。') }} </p>
          </div>

          <section
            v-if="accuracyReferencePrompt"
            class="quality-center-accuracy-prompt"
            :aria-label="$t('准确性比对基准')"
          >
            <div class="quality-center-accuracy-prompt-copy">
              <strong>{{ accuracyReferencePrompt.title }}</strong>
              <span>{{ accuracyReferencePrompt.text }}</span>
            </div>
            <div class="quality-center-accuracy-prompt-actions">
              <a-button
                v-if="referenceBindings.length"
                size="small"
                type="primary"
                @click="$emit('assess', selectedDatasource)"
              > {{ $t('重新评估') }} </a-button>
              <a-button size="small" @click="openReferenceBindingSetup">{{ $t('去配置比对基准') }}</a-button>
            </div>
          </section>

          <section
            v-if="selectedDatasource.hasReport"
            class="quality-center-ai-summary"
            :aria-label="$t('AI 解读摘要')"
          >
            <div class="quality-center-identity-head">
              <div>
                <strong>{{ $t('AI 解读摘要') }}</strong>
                <span v-if="canAiReview">{{ $t('AI 基于本次评估的事实生成，只作参考，不改变评分与阻断状态') }}</span>
                <span v-else>{{ $t('评估完成后可生成 AI 解读') }}</span>
              </div>
              <div class="quality-center-ai-summary-head-actions">
                <a-tag :color="aiSummaryStatusColor">{{ aiSummaryStatusLabel }}</a-tag>
                <a-button
                  v-if="canAiReview"
                  size="small"
                  :loading="false"
                  @click="$emit('ai-review')"
                >
                  <AiSparkleIcon />
                  {{ aiSummary.summary ? $t('重新生成') : $t('生成 AI 解读') }}
                </a-button>
              </div>
            </div>
            <p v-if="aiSummaryStatus === 'unverifiable'" class="quality-center-ai-summary-text is-unverifiable">
              <WarningOutlined /> {{ $t('历史解读不可核验：没有可关联的模型调用、Trace 和用量记录。请重新生成 AI 解读后再将其作为报告附录使用。') }} </p>
            <p v-else-if="aiSummary.summary" class="quality-center-ai-summary-text">{{ aiSummary.summary }}</p>
            <p v-else class="quality-center-ai-summary-text is-empty">
              {{ aiSummaryError || aiSummaryEmptyText }}
            </p>
            <div v-if="aiSummaryIsAuditable && aiSummary.priority_fixes?.length" class="quality-center-ai-summary-columns">
              <div>
                <b>{{ $t('AI 建议优先处理') }}</b>
                <ul><li v-for="item in aiSummary.priority_fixes" :key="item">{{ item }}</li></ul>
              </div>
              <div v-if="aiSummary.explanations?.length">
                <b>{{ $t('AI 补充说明') }}</b>
                <ul><li v-for="item in aiSummary.explanations" :key="item">{{ item }}</li></ul>
              </div>
            </div>
            <a-tooltip
              v-if="aiSummaryIsAuditable"
              :title="aiSummaryMetaTooltip"
            >
              <span class="quality-center-ai-summary-note">{{ $t('AI 生成 · 不改变评分与阻断状态') }}</span>
            </a-tooltip>
          </section>

          <section
            v-if="reportArtifacts.length"
            class="quality-center-reports"
            :aria-label="$t('质量评估报告')"
          >
            <div class="quality-center-identity-head">
              <div>
                <strong>{{ $t('质量评估报告') }}</strong>
                <span>{{ $t('本次运行产物') }}</span>
              </div>
            </div>
            <div class="quality-center-report-list">
              <div
                v-for="artifact in reportArtifacts"
                :key="artifact.artifact_id || artifact.file_name"
                class="quality-center-report-row"
              >
                <span class="quality-center-report-icon" :class="artifact.artifact_type === 'quality_report_xlsx' ? 'is-xlsx' : 'is-html'">
                  <FileExcelOutlined v-if="artifact.artifact_type === 'quality_report_xlsx'" />
                  <Html5Outlined v-else />
                </span>
                <div>
                  <strong>{{ artifact.title || artifact.file_name }}</strong>
                  <small>{{ artifact.file_name || artifact.mime_type }}</small>
                </div>
                <a-tooltip :title="$t('预览报告')">
                  <a-button type="text" shape="circle" :aria-label="$t('预览报告')" @click="previewReport(artifact)">
                    <EyeOutlined />
                  </a-button>
                </a-tooltip>
                <a-tooltip :title="$t('下载报告')">
                  <a-button type="text" shape="circle" :aria-label="$t('下载报告')" @click="downloadReport(artifact)">
                    <DownloadOutlined />
                  </a-button>
                </a-tooltip>
              </div>
            </div>
          </section>

              </div>
            </a-tab-pane>

            <a-tab-pane key="identity">
              <template #tab> {{ $t('身份键') }} <span v-if="identityTableRows.length" class="quality-center-tab-badge">{{ identityTableRows.length }}</span>
              </template>
              <div class="quality-center-tab-body quality-center-tab-identity">
                <section
                  class="quality-center-identity"
                  :aria-label="$t('身份键补全')"
                >
                  <div class="quality-center-identity-head">
                    <div>
                      <strong>{{ $t('身份键补全') }}</strong>
                      <span>{{ $t('为没有主键的表指定业务键（能唯一标识一条业务记录的字段，如订单号、证件号），重新评估后「可识别性」维度即可计分') }}</span>
                    </div>
                    <a-space :size="8">
                      <a-button
                        v-if="identityTableRows.length"
                        size="small"
                        @click="emitAiIdentify"
                      > {{ $t('AI 自动识别') }} </a-button>
                      <a-button
                        v-if="selectedDatasource.hasReport"
                        size="small"
                        type="primary"
                        @click="$emit('assess', selectedDatasource)"
                      > {{ $t('重新评估') }} </a-button>
                    </a-space>
                  </div>
                  <a-spin :spinning="identityLoading">
                    <div
                      v-if="identityTableRows.length"
                      class="quality-center-identity-list"
                    >
                      <div
                        v-for="row in identityTableRows"
                        :key="row.table"
                        class="quality-center-identity-row"
                      >
                        <span class="quality-center-identity-table" :title="row.evidenceGap">
                          {{ row.table }}
                          <small v-if="schemaTableLabelMap[row.table] && schemaTableLabelMap[row.table] !== row.table">{{ schemaTableLabelMap[row.table] }}</small>
                        </span>
                        <a-tag :color="identityStrategyColor(row.strategy)">{{ identityStrategyLabel(row.strategy) }}</a-tag>
                        <a-select
                          mode="multiple"
                          size="small"
                          class="quality-center-identity-fields"
                          :value="identityDraft[row.table] || []"
                          :options="identityFieldOptions(row.table)"
                          :placeholder="identityFieldOptions(row.table).length ? $t('选择业务键字段') : $t('无可用字段')"
                          @change="values => setIdentityDraft(row.table, values)"
                        />
                        <a-button
                          size="small"
                          type="primary"
                          :loading="identitySavingKey === row.table"
                          @click="saveIdentityKeys(row)"
                        > {{ $t('确认') }} </a-button>
                      </div>
                    </div>
                    <div
                      v-if="configuredIdentityRows.length"
                      class="quality-center-identity-list quality-center-identity-configured"
                    >
                      <p class="quality-center-identity-subhead"> {{ $t('已配置业务键（AI 自动应用或用户确认，均可修改）') }} </p>
                      <div
                        v-for="row in configuredIdentityRows"
                        :key="`configured-${row.table}`"
                        class="quality-center-identity-row"
                      >
                        <span class="quality-center-identity-table" :title="row.note">
                          {{ row.table }}
                          <small v-if="schemaTableLabelMap[row.table] && schemaTableLabelMap[row.table] !== row.table">{{ schemaTableLabelMap[row.table] }}</small>
                        </span>
                        <a-tag :color="row.confirmedBy ? 'green' : 'geekblue'">{{ row.confirmedBy ? $t('用户确认') : $t('AI 自动') }}</a-tag>
                        <a-select
                          mode="multiple"
                          size="small"
                          class="quality-center-identity-fields"
                          :value="identityDraft[row.table] || []"
                          :options="identityFieldOptions(row.table)"
                          :placeholder="identityFieldOptions(row.table).length ? $t('选择业务键字段') : $t('无可用字段')"
                          @change="values => setIdentityDraft(row.table, values)"
                        />
                        <a-button
                          size="small"
                          :loading="identitySavingKey === row.table"
                          @click="saveIdentityKeys(row)"
                        > {{ $t('保存') }} </a-button>
                      </div>
                    </div>
                    <p
                      v-if="identityConfiguredCount"
                      class="quality-center-identity-note"
                    > {{ $t('已配置 \u007b0\u007d 张表的业务键（含 AI 自动应用）；保存后需重新评估生效。', [identityConfiguredCount]) }} </p>
                    <p
                      v-if="!identityTableRows.length && !configuredIdentityRows.length"
                      class="quality-center-identity-note"
                    >
                      {{ selectedDatasource.hasReport
                        ? $t('所有表都已确认身份键（主键或业务键），可识别性维度已具备计分依据。')
                        : $t('该数据来源还没有评估结果：评估完成后，这里会列出没有主键、需要确认业务键的表。') }}
                    </p>
                  </a-spin>
                </section>
              </div>
            </a-tab-pane>

            <a-tab-pane key="reference">
              <template #tab> {{ $t('准确性比对基准') }} <span v-if="referenceBindings.length" class="quality-center-tab-badge">{{ referenceBindings.length }}</span>
              </template>
              <div class="quality-center-tab-body quality-center-tab-reference">
                <section
                  ref="referenceSectionRef"
                  class="quality-center-constraints"
                  :aria-label="$t('准确性比对基准')"
                >
                  <div class="quality-center-identity-head">
                    <div>
                      <strong> {{ $t('准确性比对基准') }} <a-tag v-if="!referenceBindings.length" color="default">{{ $t('可选') }}</a-tag>
                      </strong>
                      <span>{{ $t('给要检查的字段指定一份权威取值清单（例如行政区划表、产品编码表）。重新评估时逐行核对：取值不在清单内的记为「不准确」，计入准确性得分；只计分，不改数据。') }}</span>
                    </div>
                    <a-button
                      v-if="!referenceBindingFormVisible"
                      size="small"
                      @click="referenceBindingFormVisible = true"
                    > {{ $t('新增比对基准') }} </a-button>
                  </div>
                  <div
                    v-if="referenceBindings.length"
                    class="quality-center-constraint-list"
                  >
                    <div
                      v-for="binding in referenceBindings"
                      :key="`${binding.target_table}.${binding.target_field}.${binding.ref_datasource_id}`"
                      class="quality-center-reference-row"
                    >
                      <div class="quality-center-reference-row-main">
                        <span class="quality-center-constraint-target">
                          {{ binding.target_table }}.{{ binding.target_field }}
                          <small v-if="tableFieldChineseLabel(binding.target_table, binding.target_field)">{{ tableFieldChineseLabel(binding.target_table, binding.target_field) }}</small>
                        </span>
                        <a-tag color="blue">{{ $t('权威清单比对') }}</a-tag>
                        <span class="quality-center-constraint-preview"> {{ $t('对照 \u007b0\u007d / \u007b1\u007d', [referenceSourceName(binding.ref_datasource_id), referenceFieldDisplayLabel(binding)]) }}
                        </span>
                        <a-button size="small" danger @click="removeReferenceBinding(binding)">{{ $t('移除') }}</a-button>
                      </div>
                      <p class="quality-center-reference-row-explain"> {{ $t('评估时会逐行核对 \u007b0\u007d.\u007b1\u007d 的每个取值：值必须在「\u007b2\u007d」的 \u007b3\u007d 取值清单里，不在清单内记为「不准确」，影响准确性得分。', [binding.target_table, binding.target_field, referenceSourceName(binding.ref_datasource_id), referenceFieldDisplayLabel(binding)]) }} </p>
                    </div>
                  </div>
                  <p
                    v-else
                    class="quality-center-identity-note"
                  > {{ $t('还没有配置比对基准。配置后点击「开始评估 / 重新评估」，这些字段的准确性才会被逐行核对计分。') }} </p>
                  <div
                    v-if="referenceBindingFormVisible"
                    class="quality-center-reference-form"
                  >
                    <p class="quality-center-reference-form-lead"> {{ $t('把「要检查的字段」与「权威清单」配对：重新评估时，要检查字段的每个取值都会与清单取值字段的完整取值集合逐一核对，不在清单里的值记为「不准确」，计入准确性得分。') }} </p>
                    <div class="quality-center-reference-form-grid">
                      <label class="quality-center-reference-field">
                        <span>{{ $t('要检查的表') }} <em>{{ $t('本数据来源里的表') }}</em></span>
                        <a-select v-model:value="referenceForm.target_table" size="small" :placeholder="$t('选择表')" :options="targetTableOptions" />
                      </label>
                      <label class="quality-center-reference-field">
                        <span>{{ $t('要检查的字段') }} <em>{{ $t('表里的哪个字段') }}</em></span>
                        <a-select v-model:value="referenceForm.target_field" size="small" :placeholder="$t('选择字段')" :options="targetFieldOptions" :disabled="!referenceForm.target_table" />
                      </label>
                      <label class="quality-center-reference-field">
                        <span>{{ $t('权威清单文件') }} <em>{{ $t('同项目的文件型数据来源') }}</em></span>
                        <a-select v-model:value="referenceForm.ref_datasource_id" size="small" :placeholder="$t('选择清单文件')" :options="fileDatasourceOptions" @change="value => { referenceForm.ref_table = ''; referenceForm.ref_field = ''; loadReferenceSchema(value) }" />
                      </label>
                      <label class="quality-center-reference-field">
                        <span>{{ $t('清单所在表') }} <em>{{ $t('清单文件里的表 / Sheet') }}</em></span>
                        <a-select v-model:value="referenceForm.ref_table" size="small" :placeholder="$t('选择表')" :options="referenceTableOptions" :disabled="!referenceForm.ref_datasource_id" @change="() => { referenceForm.ref_field = '' }" />
                      </label>
                      <label class="quality-center-reference-field">
                        <span>{{ $t('清单取值字段') }} <em>{{ $t('标准答案在哪一列') }}</em></span>
                        <a-select v-model:value="referenceForm.ref_field" size="small" :placeholder="$t('选择字段')" :options="referenceFieldOptions" :disabled="!referenceForm.ref_table" />
                      </label>
                    </div>
                    <div class="quality-center-reference-form-actions">
                      <a-button size="small" @click="referenceBindingFormVisible = false">{{ $t('取消') }}</a-button>
                      <a-button size="small" type="primary" :loading="referenceBindingSaving" @click="addReferenceBinding">{{ $t('保存') }}</a-button>
                    </div>
                    <p class="quality-center-reference-form-tip"> {{ $t('例：要检查「订单表.province」，权威清单选《行政区划代码表》，清单取值字段选 code —— 保存后需重新评估才生效。') }} </p>
                  </div>
                </section>
              </div>
            </a-tab-pane>

            <a-tab-pane key="findings">
              <template #tab> {{ $t('问题明细') }} <span v-if="openFindingCount" class="quality-center-tab-badge is-warning">{{ openFindingCount }}</span>
              </template>
              <div class="quality-center-tab-body quality-center-tab-findings">

          <section
            class="quality-center-findings"
            :aria-label="$t('问题明细')"
          >
            <div class="quality-center-findings-head">
              <strong>{{ $t('问题明细') }}</strong>
              <span v-if="findingsLoading" class="quality-center-findings-state">{{ $t('加载中…') }}</span>
              <span v-else-if="findingsError" class="quality-center-findings-state is-error">{{ findingsError }}</span>
              <span v-else-if="!findings.length" class="quality-center-findings-state">{{ $t('没有已记录的质量问题') }}</span>
              <span v-else class="quality-center-findings-state">{{ $t('共 \u007b0\u007d 条', [findings.length]) }}</span>
              <a-button
                size="small"
                :disabled="!filteredFindings.length"
                @click="exportFindingsCsv"
              >
                <DownloadOutlined /> {{ $t('导出清单') }} </a-button>
              <a-button v-if="scopeCanEdit" size="small" @click="batchFindingOpen = true">
                {{ $t('批量处置') }}
              </a-button>
              <!-- 系统自动改动（类型/身份）：可查、可回滚（2026-10-11 补齐"一键回滚 UI"） -->
              <a-button
                v-if="typeChanges.length"
                size="small"
                @click="typeChangesOpen = true"
              >
                <HistoryOutlined /> {{ $t('自动改动 {0}', [typeChanges.length]) }} </a-button>
              <a-select
                v-model:value="statusFilter"
                size="small"
                class="quality-center-findings-filter"
                :options="statusFilterOptions"
              />
              <a-select
                v-model:value="findingDimensionFilter"
                size="small"
                allow-clear
                class="quality-center-findings-dimension"
                :placeholder="$t('全部维度')"
                :options="dimensionFilterOptions"
              />
              <a-input
                v-model:value="searchText"
                allow-clear
                size="small"
                class="quality-center-findings-search"
                :placeholder="$t('搜索表、字段或问题描述')"
              >
                <template #prefix><SearchOutlined /></template>
              </a-input>
            </div>

            <!-- 问题明细按同一套维度分组：没问题的维度也保留占位（本维度暂无问题） -->
            <div
              v-if="findingLevelGroups.length"
              class="quality-center-finding-levels"
            >
              <section
                v-for="level in findingLevelGroups"
                :key="level.key"
                class="quality-center-finding-level"
                :class="`is-${qualityDimensionStateTone(level.state)}`"
              >
                <header class="quality-center-finding-level-head">
                  <span
                    v-if="!level.isUnclassified"
                    class="quality-center-finding-level-order"
                  >{{ $t('维度 \u007b0\u007d', [level.order]) }}</span>
                  <span
                    v-else
                    class="quality-center-finding-level-order"
                  >{{ $t('非六维') }}</span>
                  <strong>{{ level.label }}</strong>
                  <span class="quality-center-finding-level-state">{{ level.stateLabel }}</span>
                  <small v-if="level.totalCount"> {{ $t('问题 \u007b0\u007d', [level.totalCount]) }}<template v-if="level.openCount">{{ $t('（待处理 \u007b0\u007d）', [level.openCount]) }}</template>
                  </small>
                  <small v-else>{{ $t('本维度暂无问题') }}</small>
                </header>
                <p
                  v-if="!level.groups.length"
                  class="quality-center-finding-level-empty"
                > {{ $t('本维度暂无问题：本次扫描没有命中这一维度的问题。') }} </p>
                <section
                  v-for="group in level.groups"
                  :key="`${level.key}-${group.tableName}`"
                  class="quality-center-finding-group"
                >
                <button
                  type="button"
                  class="quality-center-finding-group-head"
                  :aria-expanded="group.expanded"
                  @click="toggleGroup(group.tableName)"
                >
                  <span class="quality-center-finding-group-chevron">{{ group.expanded ? '▾' : '▸' }}</span>
                  <span class="quality-center-finding-group-name">
                    <ApartmentOutlined />
                    <strong>{{ $t('表 \u007b0\u007d', [group.tableName]) }}</strong>
                    <small>{{ $t('\u007b0\u007d 个问题', [group.items.length]) }}</small>
                  </span>
                  <span class="quality-center-finding-group-counts">
                    <em v-if="group.blockingCount" class="is-blocking">{{ $t('阻断 \u007b0\u007d', [group.blockingCount]) }}</em>
                    <em v-if="group.openCount" class="is-open">{{ $t('待处理 \u007b0\u007d', [group.openCount]) }}</em>
                  </span>
                  <span class="quality-center-finding-group-actions" @click.stop>
                    <a-button
                      type="link"
                      size="small"
                      @click="emitLocate(group)"
                    > {{ $t('定位') }} </a-button>
                  </span>
                </button>
                <div
                  v-if="group.expanded"
                  class="quality-center-finding-list"
                >
                  <article
                    v-for="finding in group.items"
                    :key="finding.findingId"
                    class="quality-center-finding-row"
                    :class="{ 'is-handled': !isActionableFinding(finding) }"
                    :data-finding-id="finding.findingId"
                  >
                    <div class="quality-center-finding-main">
                      <div class="quality-center-finding-head">
                        <span class="quality-center-finding-target">
                          <strong>{{ finding.target }}</strong>
                          <small v-if="tableFieldChineseLabel(finding.tableName, finding.fieldName)">{{ tableFieldChineseLabel(finding.tableName, finding.fieldName) }}</small>
                        </span>
                        <a-tag :color="severityColor(finding.severity)">{{ severityLabel(finding.severity) }}</a-tag>
                        <a-tag v-if="finding.blocking" color="red">{{ $t('阻断') }}</a-tag>
                        <a-tag v-if="finding.dimension">{{ dimensionLabel(finding.dimension) }}</a-tag>
                        <a-tag v-if="!isActionableFinding(finding)" :color="findingStatusColor(finding.status)">{{ findingStatusLabel(finding.status) }}</a-tag>
                      </div>
                      <p>{{ finding.description }}</p>
                      <div class="quality-center-finding-meta">
                        <span v-if="finding.affectedRowCount">{{ $t('影响行 \u007b0\u007d', [finding.affectedRowCount]) }}</span>
                        <span v-if="finding.rowNumber != null">{{ $t('定位行 \u007b0\u007d', [finding.rowNumber]) }}</span>
                        <span v-if="finding.sampleValue != null">{{ $t('示例值 \u007b0\u007d', [formatSampleValue(finding.sampleValue)]) }}</span>
                        <span v-if="finding.resolutionNote">{{ $t('处置说明 \u007b0\u007d', [finding.resolutionNote]) }}</span>
                      </div>
                      <div
                        v-if="finding.conflictExamples.length"
                        class="quality-center-finding-conflicts"
                      >
                        <div
                          v-for="(example, exampleIndex) in finding.conflictExamples.slice(0, 3)"
                          :key="exampleIndex"
                          class="quality-center-finding-conflict"
                        >
                          <span class="quality-center-finding-conflict-key">
                            {{ (example.identity_values || example.identityValues || []).join('、') }}
                          </span>
                          <template v-for="(conflict, conflictIndex) in (example.conflicts || [])" :key="conflictIndex">
                            <span class="quality-center-finding-conflict-field">
                              {{ fieldChineseLabel(finding.tableName, conflict.field) }}：
                            </span>
                            <span class="quality-center-finding-conflict-values">
                              {{ (conflict.values || []).map(v => formatSampleValue(v)).join(' | ') }}
                            </span>
                          </template>
                        </div>
                      </div>
                      <div
                        v-if="finding.recommendation"
                        class="quality-center-finding-recommendation"
                      >
                        <b>{{ $t('建议：') }}</b>{{ finding.recommendation }}
                      </div>
                      <div class="quality-center-finding-actions">
                        <a-button type="link" size="small" @click="emitLocate(finding)">{{ $t('定位') }}</a-button>
                        <a-tooltip
                          v-if="canApplyExplicitTransform(finding)"
                          :title="$t('按该列真实样本推断并验证一个明确的类型/日期转换（如 date_format），验证通过才写入')"
                        >
                          <a-button
                            type="link"
                            size="small"
                            :loading="transformingKey === String(finding.findingId || finding.target)"
                            @click="applyExplicitTransform(finding)"
                          >
                            {{ $t('加显式转换') }}
                          </a-button>
                        </a-tooltip>
                        <a-button type="link" size="small" @click="emitPreview(finding)">{{ $t('数据预览') }}</a-button>
                        <a-tooltip
                          v-if="canRepairColumnType(finding)"
                          :title="$t('按该列的值域画像修正源字段类型，并级联修正本体属性类型；若与值域不一致则整批不修改')"
                        >
                          <a-button
                            type="link"
                            size="small"
                            :loading="repairingTypeKey === String(finding.findingId || `${finding.tableName}.${finding.fieldName}`)"
                            @click="repairColumnType(finding)"
                          >
                            <ToolOutlined /> {{ $t('按源类型修正') }}
                          </a-button>
                        </a-tooltip>
                        <a-tooltip :title="finding.fieldName ? $t('将该字段标记为不参与本体建模') : $t('将该表标记为不参与本体建模')">
                          <a-button type="link" size="small" :disabled="!scopeCanEdit" @click="emitExclude(finding)">{{ $t('不参与建模') }}</a-button>
                        </a-tooltip>
                        <a-button type="link" size="small" @click="emitAiHandle([finding])">
                          <AiSparkleIcon /> {{ $t('AI 处理') }} </a-button>
                        <template v-if="isActionableFinding(finding)">
                          <a-button type="link" size="small" @click="emitMarkStatus([finding], 'acknowledged')">{{ $t('标记已处理') }}</a-button>
                          <a-button type="link" size="small" @click="emitMarkStatus([finding], 'ignored')">{{ $t('忽略') }}</a-button>
                        </template>
                        <a-button v-else type="link" size="small" @click="emitMarkStatus([finding], 'reopen')">{{ $t('重新打开') }}</a-button>
                      </div>
                    </div>
                  </article>
                </div>
              </section>
              </section>
            </div>
            <div
              v-else
              class="quality-center-findings-empty"
            >
              {{ findingsEmptyText }}
            </div>
          </section>

              </div>
            </a-tab-pane>
          </a-tabs>
        </template>
      </main>
    </div>

    <WorkbenchQualityFindingBatchModal
      v-if="open && batchFindingOpen && selectedDatasource && scopeCanEdit"
      :key="`${projectId}-${selectedDatasource.id}`"
      :project-id="projectId"
      :datasource="selectedDatasource"
      @close="batchFindingOpen = false"
      @applied="handleBatchFindingApplied"
    />

    <!-- 自动改动清单：类型/身份被系统自动改过什么，逐条可回滚 -->
    <a-modal
      v-model:open="typeChangesOpen"
      :title="$t('类型/身份自动改动（可回滚）')"
      :footer="null"
      width="720px"
    >
      <a-table
        size="small"
        :data-source="typeChanges"
        :pagination="false"
        row-key="audit_id"
        :columns="typeChangeColumns"
        :scroll="{ y: 320 }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'target'">
            <span>{{ record.table_name }}<template v-if="record.field_name">.{{ record.field_name }}</template></span>
          </template>
          <template v-else-if="column.key === 'change'">
            <span class="quality-center-type-change">{{ record.from || '—' }} → {{ record.to || '—' }}</span>
          </template>
          <template v-else-if="column.key === 'action'">
            <a-button
              type="link"
              size="small"
              :disabled="!record.rollbackable"
              @click="rollbackTypeChange(record)"
            >{{ $t('回滚') }}</a-button>
          </template>
        </template>
      </a-table>
      <p v-if="!typeChanges.length" class="quality-center-findings-state">{{ $t('还没有系统自动改动的记录') }}</p>
    </a-modal>
  </a-modal>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import {
  ApartmentOutlined,
  DatabaseOutlined,
  DownOutlined,
  DownloadOutlined,
  HistoryOutlined,
  EyeOutlined,
  FileExcelOutlined,
  Html5Outlined,
  PauseCircleOutlined,
  PlayCircleOutlined,
  ReloadOutlined,
  ToolOutlined,
  SafetyCertificateOutlined,
  SearchOutlined,
  StopOutlined,
  WarningOutlined,
} from '@ant-design/icons-vue'
import AiSparkleIcon from '@/components/icons/AiSparkleIcon.vue'
import WorkbenchQualityFindingBatchModal from './WorkbenchQualityFindingBatchModal.vue'

import { Modal, message } from 'ant-design-vue'
import api from '@/api'
import { useArtifactPreviewStore } from '@/stores/artifact-preview.js'
import { useQualityRunStore } from '@/stores/qualityRun'
import {
  isExactQualityRunReport,
  qualityRunStageLabel,
} from '@/stores/qualityRunModel.js'
import { buildQualityRunCheckCoverage } from './qualityRunCheckCoverage.js'
import {
  coverageCheckIdentifier,
  coverageContextLabel,
  coverageEvidenceLabel,
  coverageExecutionColor,
  coverageExecutionLabel,
  coverageIssueLabel,
  coverageProblemContextLabel,
  coverageProblemTypeLabel,
  coverageReasonLabel,
  coverageStatusColor,
  coverageStatusLabel,
  coverageTitle,
  displayCount,
  displayScope,
} from './qualityRunPresentation.js'
import { downloadProtectedFile } from '@/utils/protectedDownload'
import { normalizeApiList } from './workbenchUtils'
import { resolveQualityFindingLocator } from './qualityFindingLocator.js'
import { buildQualityDimensionLevels, qualityDimensionScanTone, qualityDimensionStateTone } from './qualityDimensionLevels.js'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: '' },
  datasources: { type: Array, default: () => [] },
  // 打开时预选的数据来源（从树徽标/树行动作/画布入口带入）
  initialDatasourceId: { type: [Number, String], default: '' },
  // 处置标记保存后父级自增，触发当前数据来源问题明细重载
  findingsRevision: { type: Number, default: 0 },
  scopeCanEdit: { type: Boolean, default: true },
  // 批量评估提交中（父级控制）
  batchAssessing: { type: Boolean, default: false },
  // 当前本体 id：显式转换建议（第二条出路）需要它定位映射定义所属本体
  ontologyId: { type: [Number, String], default: 0 },
})

const emit = defineEmits([
  'update:open',
  'refresh',
  'assess',
  'pause',
  'resume',
  'cancel',
  'refresh-run',
  'ai-review',
  'locate',
  'preview',
  'exclude-modeling',
  'ai-handle',
  'ai-identify',
  'mark-status',
  'batch-assess',
])

const qualityRunStore = useQualityRunStore()
const artifactPreviewStore = useArtifactPreviewStore()

const DIMENSION_LABELS = {
  completeness: t('完整性'),
  accuracy: t('准确性'),
  consistency: t('一致性'),
  uniqueness: t('唯一性'),
  validity: t('有效性'),
  identifiability: t('可识别性'),
}

// 用户 2026-10-11（现场）：发布预检/映射契约写出来的质量问题**没有六维归属**（`dimension` 为空），
// 原来只按六维分组 ⇒ 它们被静默丢掉：卡片/页签角标把它们算进"46 条"，
// 列表里却六个维度全显示"本维度暂无问题"（"数据质量中心看不到，但发布质量里一堆"）。
// 这里给它们一个明确的额外分组，保证**计数与列表一致**、来源可辨。
const UNCLASSIFIED_DIMENSION_KEY = '__publish_preflight__'
const UNCLASSIFIED_DIMENSION_LABEL = t('发布预检与映射规则')

function findingDimensionKey(finding = {}) {
  const key = String(finding?.dimension || '').trim()
  return key || UNCLASSIFIED_DIMENSION_KEY
}

const selectedId = ref('')
const batchFindingOpen = ref(false)
const findings = ref([])
const findingsLoading = ref(false)
const findingsError = ref('')
const statusFilter = ref('open')
const searchText = ref('')
const collapsedGroups = ref(new Set())

const selectedDatasource = computed(() => (
  props.datasources.find(item => String(item.id) === String(selectedId.value)) || null
))

// ── 批量评估选择（P2）：勾选数据来源后一次提交多个后台评估任务 ─────────────
const selectedSourceIds = ref(new Set())
const selectedDatasourceList = computed(() => (
  props.datasources.filter(item => selectedSourceIds.value.has(String(item.id)))
))

function toggleSourceSelect(datasource = {}, checked = false) {
  const next = new Set(selectedSourceIds.value)
  if (checked) next.add(String(datasource.id))
  else next.delete(String(datasource.id))
  selectedSourceIds.value = next
}

const statusFilterOptions = [
  { value: 'open', label: t('待处理') },
  { value: 'handled', label: t('已处置（含自动解决）') },
  { value: 'all', label: t('全部状态') },
]

const dimensionFilterOptions = computed(() => {
  const options = Object.entries(DIMENSION_LABELS).map(([value, label]) => ({ value, label }))
  // 只有确实存在"无维度"的质量问题（发布预检/映射契约留下的）时才给出这个筛选项
  if (findings.value.some(finding => findingDimensionKey(finding) === UNCLASSIFIED_DIMENSION_KEY)) {
    options.push({ value: UNCLASSIFIED_DIMENSION_KEY, label: UNCLASSIFIED_DIMENSION_LABEL })
  }
  return options
})

function isActionableFinding(finding = {}) {
  return ['open', 'investigating'].includes(String(finding?.status || 'open'))
}

const openFindingCount = computed(() => findings.value.filter(isActionableFinding).length)
const blockingFindingCount = computed(() => findings.value.filter(item => isActionableFinding(item) && item.blocking).length)

// ── 右侧 TAB 分区：多维评估 / 身份键 / 准确性比对基准 / 执行明细 / 问题明细 / 业务口径 ──
const detailTab = ref('overview')

const scoreLabel = computed(() => {
  if (selectedDatasource.value?.hasReport && selectedDatasource.value?.score !== null) {
    return t('{0}分', [selectedDatasource.value.score])
  }
  const authoritative = Number(selectedDatasource.value?.authoritativeDimensionCount || 0)
  if (selectedDatasource.value?.hasReport && authoritative > 0) return t('待综合评估（{0}/6 维）', [authoritative])
  return t('待评估')
})

const dimensionRows = computed(() => {
  const dims = Array.isArray(selectedDatasource.value?.dimensions) ? selectedDatasource.value.dimensions : []
  return dims.map(item => {
    const evaluated = item.evaluated !== false && item.score != null
    return {
      key: item.key || '',
      label: DIMENSION_LABELS[item.key] || item.label || item.key || t('未知维度'),
      score: evaluated ? Number(item.score) : null,
      evaluated,
    }
  })
})

// ── 合并后的运行视图：进度 / 结论 / AI 解读 / 执行明细都在中心内展示 ──────
// 当前选中数据来源对应的运行（运行 store 是单运行视图，数据来源不一致时按最近运行加载）
const centerRun = computed(() => {
  const run = qualityRunStore.activeRun
  const source = selectedDatasource.value
  if (!run || !source?.id) return null
  return Number(run.datasourceId) === Number(source.id) ? run : null
})

async function syncCenterRun() {
  const source = selectedDatasource.value
  if (!source?.id || !props.projectId) return
  const current = qualityRunStore.activeRun
  if (current && Number(current.datasourceId) === Number(source.id)) return
  // 有运行正在进行时不要用历史运行覆盖它（否则轮询进度会中断）
  if (qualityRunStore.isRunning && current?.runId) return
  const runId = String(source.qualityRunId || '').trim()
  if (!runId) return
  try {
    const response = await api.quality.getRun(runId)
    const raw = response?.data || response || {}
    if (raw?.run_id || raw?.runId) qualityRunStore.adoptRun(raw)
  } catch {
    // 运行事实读取失败不打断中心其他内容
  }
}

const runStatus = computed(() => {
  if (centerRun.value) return String(centerRun.value.status || 'queued').toLowerCase()
  if (selectedDatasource.value?.hasReport) return 'completed'
  return 'idle'
})
const runStatusLabelMap = {
  idle: t('尚未评估'),
  queued: t('排队中'),
  running: t('扫描中'),
  paused: t('已暂停'),
  completed: t('已完成'),
  partial: t('部分完成'),
  failed: t('执行失败'),
  cancelled: t('已取消'),
}
const runStatusLabel = computed(() => runStatusLabelMap[runStatus.value] || t('待处理'))
const runStatusTagColor = computed(() => ({
  idle: 'default', queued: 'blue', running: 'processing', paused: 'orange', completed: 'green', partial: 'gold', failed: 'red', cancelled: 'default',
}[runStatus.value] || 'default'))

// 顶部只展示一个统一状态标签：有运行按运行状态，无运行但有报告按质量等级，都没有才是“未评估”
const detailStatusTag = computed(() => {
  if (centerRun.value || runStatus.value !== 'idle') {
    return { label: runStatusLabel.value, color: runStatusTagColor.value }
  }
  if (selectedDatasource.value?.hasReport) {
    return {
      label: selectedDatasource.value.levelLabel || t('已评估'),
      color: levelColor(selectedDatasource.value.level),
    }
  }
  return { label: t('未评估'), color: 'default' }
})
const canPauseRun = computed(() => ['queued', 'running'].includes(runStatus.value))
const canResumeRun = computed(() => runStatus.value === 'paused')
const canCancelRun = computed(() => ['queued', 'running', 'paused'].includes(runStatus.value))
const runProgressMessage = computed(() => {
  if (!centerRun.value) return ''
  if (runStatus.value === 'queued') return t('评估任务已提交，正在排队等待执行。')
  if (runStatus.value === 'running') {
    const stage = String(centerRun.value.summary?.progress_stage || '').trim()
    return stage ? t('正在扫描：{0}', [qualityRunStageLabel(runStatus.value, stage)]) : t('正在扫描数据并检查六个质量维度。')
  }
  if (runStatus.value === 'paused') return t('评估已暂停，可点击「继续评估」恢复。')
  if (runStatus.value === 'failed') return t('质量任务已终止。')
  if (runStatus.value === 'cancelled') return t('质量任务已取消。')
  if (runStatus.value === 'partial') return t('扫描执行完成，质量评估部分完成；可用事实和报告已保存。')
  return t('质量扫描已完成，报告已保存。')
})

const aiSummary = computed(() => {
  const value = centerRun.value?.summary?.model_summary || latestReport.value?.summary?.model_summary
  return value && typeof value === 'object' ? value : {}
})
const aiSummaryMeta = computed(() => {
  const value = centerRun.value?.summary?.model_summary_meta || aiSummary.value.model_meta
  return value && typeof value === 'object' ? value : {}
})
const aiSummaryMetaTooltip = computed(() => {
  const parts = [t('AI 生成，有模型调用记录可审计')]
  if (aiSummaryMeta.value.provider) parts.push(t('模型服务：{0}', [aiSummaryMeta.value.provider]))
  if (aiSummaryMeta.value.model) parts.push(t('模型：{0}', [aiSummaryMeta.value.model]))
  if (aiSummaryMeta.value.latency_ms != null) parts.push(t('耗时：{0} ms', [Number(aiSummaryMeta.value.latency_ms).toFixed(0)]))
  return parts.join(' · ')
})
const aiSummaryIsAuditable = computed(() => (
  aiSummaryMeta.value.observability === 'model_gateway_metadata'
  && ['root_trace_id', 'agent_run_id', 'usage_id'].every(key => String(aiSummaryMeta.value[key] || '').trim())
))
const aiSummaryStatus = computed(() => {
  const statusValue = String(centerRun.value?.summary?.model_summary_status || (aiSummary.value.summary ? 'completed' : 'pending')).toLowerCase()
  return statusValue === 'completed' && !aiSummaryIsAuditable.value ? 'unverifiable' : statusValue
})
const aiSummaryStatusLabel = computed(() => ({ queued: t('排队中'), running: t('生成中'), completed: t('已生成'), unverifiable: t('待重新生成'), failed: t('生成失败'), disabled: t('未启用'), pending: t('等待生成') }[aiSummaryStatus.value] || t('等待生成')))
const aiSummaryStatusColor = computed(() => ({ queued: 'blue', running: 'processing', completed: 'green', unverifiable: 'gold', failed: 'red', disabled: 'default', pending: 'default' }[aiSummaryStatus.value] || 'default'))
const aiSummaryError = computed(() => String(centerRun.value?.summary?.model_summary_error || latestReport.value?.summary?.model_summary_error || '').trim())
const aiSummaryEmptyText = computed(() => ({ queued: t('AI 解读已排队，稍后自动显示。'), running: t('AI 正在基于已保存质量事实生成解读。'), unverifiable: t('该历史摘要没有可核验的模型调用记录，请重新生成。'), failed: t('AI 解读生成失败，可点击右上角重新生成。'), disabled: t('本次运行未启用 AI 解读。'), pending: t('质量运行完成后将自动生成 AI 解读。') }[aiSummaryStatus.value] || t('暂未生成 AI 解读。')))
const canAiReview = computed(() => (
  ['completed', 'partial'].includes(runStatus.value)
  && Boolean(centerRun.value?.runId)
  && isExactQualityRunReport(centerRun.value.runId, latestReport.value)
))
const reportArtifacts = computed(() => Array.isArray(latestReport.value?.artifacts) ? latestReport.value.artifacts : [])

// 一句话结论 + 下一步动作（用户视角的“现在什么状态、接下来做什么”）
const nextStepGuidance = computed(() => {
  const source = selectedDatasource.value
  if (!source) return null
  if (findingsLoading.value) {
    return { level: 'idle', title: t('正在加载评估结果…'), detail: t('评分、问题明细与解读稍后自动刷新。') }
  }
  if (!centerRun.value && !source.hasReport) {
    return {
      level: 'idle',
      title: t('该数据来源还没有评估结果'),
      detail: t('点击「开始评估」运行质量扫描，完成后这里会显示六维评分、问题明细与下一步建议。'),
      primary: { label: t('开始评估'), action: 'assess' },
    }
  }
  if (runStatus.value === 'queued') {
    return { level: 'progress', title: t('评估排队中'), detail: t('任务已提交，正在等待后台执行，结果会自动刷新。') }
  }
  if (runStatus.value === 'running') {
    return {
      level: 'progress',
      title: t('评估进行中'),
      detail: runProgressMessage.value,
      secondary: { label: t('取消评估'), action: 'cancel' },
    }
  }
  if (runStatus.value === 'paused') {
    return { level: 'progress', title: t('评估已暂停'), detail: t('点击「继续评估」恢复扫描。'), primary: { label: t('继续评估'), action: 'resume' } }
  }
  if (runStatus.value === 'failed') {
    return { level: 'danger', title: t('评估执行失败'), detail: t('可重新发起评估；若持续失败请刷新后重试。'), primary: { label: t('重新评估'), action: 'assess' } }
  }
  const openCount = openFindingCount.value
  const gaps = dimensionGapRows.value
  if (openCount > 0) {
    return {
      level: 'warning',
      title: t('评估完成：{0} 个问题待处理', [openCount]),
      detail: t('问题已按表分组列出，可逐条定位、标记处理或交给 AI 处理。'),
      primary: { label: t('去处理问题'), action: 'findings' },
      secondary: { label: t('重新评估'), action: 'assess' },
    }
  }
  if (gaps.length) {
    const labels = gaps.map(item => item.label).join('、')
    return {
      level: 'info',
      title: t('评估完成，部分维度还没有打分'),
      detail: t('{0}缺少评分依据，补齐后重新评估即可得到完整六维评分。', [labels]),
      primary: { label: t('补评分依据'), action: 'basis' },
      secondary: { label: t('重新评估'), action: 'assess' },
    }
  }
  return {
    level: 'success',
    title: t('评估完成，未发现待处理问题'),
    detail: t('质量状态已通过，可以继续本体建模或发布流程。'),
    primary: { label: t('重新评估'), action: 'assess' },
  }
})

function handleGuidanceAction(action = '') {
  const source = selectedDatasource.value
  if (action === 'assess' && source) { emit('assess', source); return }
  if (action === 'findings') { detailTab.value = 'findings'; return }
  if (action === 'basis') {
    // 缺可识别性依据 → 去身份键 TAB；缺准确性依据 → 去配置比对基准
    const gaps = dimensionGapRows.value
    if (gaps.some(item => item.key === 'identifiability')) { jumpToIdentityTab(); return }
    openReferenceBindingSetup()
    return
  }
  if (action === 'cancel') { emit('cancel'); return }
  if (action === 'resume') { emit('resume'); return }
}

// 点击维度 → 跳到问题明细并按维度筛选
const findingDimensionFilter = ref('')
function jumpToDimensionFindings(dimensionKey = '') {
  findingDimensionFilter.value = String(dimensionKey || '')
  statusFilter.value = 'all'
  detailTab.value = 'findings'
}

const checkCoverageRows = computed(() => buildQualityRunCheckCoverage({
  run: centerRun.value || {},
  report: latestReport.value || {},
  findings: qualityRunStore.findings || [],
}))

// 本轮进度事件：维度卡片拿它显示"扫描中/已扫描/待扫描"——逐个维度过就是进度，
// 不再单独做进度条（2026-09-19 用户）。
const scanEvents = computed(() => (
  Array.isArray(centerRun.value?.summary?.progress_events)
    ? centerRun.value.summary.progress_events
    : []
))

async function previewReport(artifact) {
  if (!artifact?.preview_url && !artifact?.previewUrl && !artifact?.download_url && !artifact?.downloadUrl) {
    message.warning(t('本次运行的报告文件尚未准备好，请稍后刷新'))
    return
  }
  artifactPreviewStore.openArtifact(artifact)
}

async function downloadReport(artifact) {
  if (!artifact?.download_url && !artifact?.downloadUrl) {
    message.warning(t('本次运行的报告文件尚未准备好，请稍后刷新'))
    return
  }
  try {
    await downloadProtectedFile(artifact, artifact.file_name || artifact.title || t('质量评估报告'))
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('质量报告下载失败'))
  }
}

// ── 身份键补全（P0-b）：业务键确认回填可识别性依据 ──────────────────────
const latestReport = ref(null)
const identityConfigured = ref({})
const identityDraft = ref({})
const identitySavingKey = ref('')
const schemaTables = ref([])
const identityLoading = ref(false)

async function loadLatestReport() {
  const datasource = selectedDatasource.value
  if (!datasource?.id || !props.projectId) {
    latestReport.value = null
    return
  }
  try {
    const response = await api.quality.getLatestReport(props.projectId, datasource.id)
    latestReport.value = response?.data || response || {}
  } catch {
    latestReport.value = {}
  }
}

async function loadIdentityConfig() {
  const datasource = selectedDatasource.value
  if (!datasource?.id || !props.projectId) {
    identityConfigured.value = {}
    return
  }
  try {
    const response = await api.quality.getIdentityKeys(props.projectId, datasource.id)
    const data = response?.data || response || {}
    identityConfigured.value = data.configured && typeof data.configured === 'object' ? data.configured : {}
  } catch {
    identityConfigured.value = {}
  }
}

async function loadSchemaTables() {
  const datasource = selectedDatasource.value
  if (!datasource?.id || !props.projectId) {
    schemaTables.value = []
    return
  }
  try {
    const response = await api.dataAccess.fetchSchemas(datasource.id, props.projectId)
    schemaTables.value = normalizeApiList(response, 'tables')
  } catch {
    schemaTables.value = []
  }
}

function syncIdentityDrafts() {
  const draft = {}
  const confirmed = new Set()
  for (const [table, configured] of Object.entries(identityConfigured.value || {})) {
    if (configured && Array.isArray(configured.fields) && configured.fields.length) {
      confirmed.add(table)
      // 已配置的业务键同样进入草稿，用户可在「已配置业务键」区直接修改/清除
      draft[table] = [...configured.fields]
    }
  }
  confirmedIdentityTables.value = confirmed
  for (const row of identityTableRows.value) {
    if (draft[row.table] !== undefined) continue
    const configured = identityConfigured.value[row.table]
    if (configured && Array.isArray(configured.fields)) {
      draft[row.table] = [...configured.fields]
    } else if (row.strategy !== 'identity_missing' && Array.isArray(row.identityFields)) {
      draft[row.table] = [...row.identityFields]
    } else {
      draft[row.table] = []
    }
  }
  identityDraft.value = draft
}

// ── 采样预算（第二批）：数据来源级每表采样行数，影响样本画像与口径建议 ──
const samplingConfig = ref({ limit_per_table: 200 })
const samplingSaving = ref(false)
const samplingBudgetOptions = [50, 200, 500, 1000].map(value => ({ value, label: t('采样 {0}', [value]) }))

async function loadSamplingConfig() {
  const datasource = selectedDatasource.value
  if (!datasource?.id || !props.projectId) {
    samplingConfig.value = { limit_per_table: 200 }
    return
  }
  try {
    const response = await api.quality.getSamplingConfig(props.projectId, datasource.id)
    const data = response?.data || response || {}
    samplingConfig.value = { limit_per_table: Number(data.limit_per_table || 200) }
  } catch {
    samplingConfig.value = { limit_per_table: 200 }
  }
}

async function saveSamplingLimit(value = 200) {
  const datasource = selectedDatasource.value
  if (!datasource?.id || !props.projectId) return
  samplingSaving.value = true
  try {
    const response = await api.quality.updateSamplingConfig({
      project_id: props.projectId,
      datasource_id: datasource.id,
      limit_per_table: Number(value || 200),
    })
    const data = response?.data || response || {}
    samplingConfig.value = { limit_per_table: Number(data.limit_per_table || 200) }
    message.success(t('采样预算已保存为每表 {0} 行，下次评估生效', [samplingConfig.value.limit_per_table]))
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('采样预算保存失败'))
  } finally {
    samplingSaving.value = false
  }
}

// ── 准确性比对基准：把要检查的字段与权威取值清单（文件型数据来源字段）配对 ──
const referenceBindings = ref([])
const referenceBindingFormVisible = ref(false)
const referenceBindingSaving = ref(false)
const referenceSectionRef = ref(null)
const referenceForm = ref({ target_table: '', target_field: '', ref_datasource_id: null, ref_table: '', ref_field: '' })
const referenceSchemaTables = ref([])

const fileDatasourceOptions = computed(() => (
  props.datasources
    .filter(item => item.isFileKind && Number(item.id) !== Number(selectedId.value))
    .map(item => ({ value: Number(item.id), label: item.name || t('数据来源 {0}', [item.id]) }))
))

async function loadReferenceBindings() {
  const datasource = selectedDatasource.value
  if (!datasource?.id || !props.projectId) {
    referenceBindings.value = []
    return
  }
  try {
    const response = await api.quality.getReferenceBindings(props.projectId, datasource.id)
    const data = response?.data || response || {}
    referenceBindings.value = Array.isArray(data.bindings) ? data.bindings : []
  } catch {
    referenceBindings.value = []
  }
}

async function loadReferenceSchema(datasourceId = 0) {
  if (!datasourceId || !props.projectId) {
    referenceSchemaTables.value = []
    return
  }
  try {
    const response = await api.dataAccess.fetchSchemas(datasourceId, props.projectId)
    referenceSchemaTables.value = normalizeApiList(response, 'tables')
  } catch {
    referenceSchemaTables.value = []
  }
}

// 中文名展示：选项里同时显示中文注释名与技术名，避免用户只看英文名
function optionLabelWithComment(name = '', comment = '') {
  const clean = String(comment || '').trim()
  return clean && clean !== name ? `${clean}（${name}）` : name
}

// 权威清单侧的表/字段中文名（参考数据来源 Schema 自带注释）
const referenceTableLabelMap = computed(() => {
  const map = {}
  for (const table of referenceSchemaTables.value) {
    const name = String(table.table_name || table.tableName || table.name || '')
    const label = String(table.comment || table.table_comment || table.name_zh || table.display_name || '').trim()
    if (name) map[name] = label
  }
  return map
})

const referenceFieldLabelMap = computed(() => {
  const map = {}
  for (const table of referenceSchemaTables.value) {
    const tableName = String(table.table_name || table.tableName || table.name || '')
    for (const column of (Array.isArray(table.columns) ? table.columns : [])) {
      const name = String(column.name || column.field_name || column.column_name || '').trim()
      const label = String(column.display_name || column.semantic_name || column.comment || '').trim()
      if (name && label) map[`${tableName}.${name}`] = label
    }
  }
  return map
})

function referenceFieldDisplayLabel(binding = {}) {
  const tableComment = referenceTableLabelMap.value[binding.ref_table] || ''
  const fieldComment = referenceFieldLabelMap.value[`${binding.ref_table}.${binding.ref_field}`] || ''
  const tableText = optionLabelWithComment(binding.ref_table, tableComment)
  const fieldText = optionLabelWithComment(binding.ref_field, fieldComment)
  return `${tableText}.${fieldText}`
}

const referenceTableOptions = computed(() => (
  referenceSchemaTables.value.map(table => {
    const name = String(table.table_name || table.tableName || table.name || '')
    return { value: name, label: optionLabelWithComment(name, referenceTableLabelMap.value[name]) }
  })
))

const referenceFieldOptions = computed(() => {
  const table = referenceSchemaTables.value.find(item => String(item.table_name || item.tableName || item.name || '') === referenceForm.value.ref_table)
  const columns = Array.isArray(table?.columns) ? table.columns : []
  return columns
    .map(column => {
      const name = String(column.name || column.field_name || column.column_name || '').trim()
      const comment = referenceFieldLabelMap.value[`${referenceForm.value.ref_table}.${name}`] || ''
      return { value: name, label: optionLabelWithComment(name, comment) }
    })
    .filter(item => item.value)
})

const targetTableOptions = computed(() => (
  schemaTables.value.map(table => {
    const name = String(table.table_name || table.tableName || table.name || '')
    return { value: name, label: optionLabelWithComment(name, schemaTableLabelMap.value[name]) }
  })
))

const targetFieldOptions = computed(() => {
  const table = schemaTables.value.find(item => String(item.table_name || item.tableName || item.name || '') === referenceForm.value.target_table)
  const columns = Array.isArray(table?.columns) ? table.columns : []
  return columns
    .map(column => {
      const name = String(column.name || column.field_name || column.column_name || '').trim()
      const comment = schemaFieldLabelMap.value[`${referenceForm.value.target_table}.${name}`] || ''
      return { value: name, label: optionLabelWithComment(name, comment) }
    })
    .filter(item => item.value)
})

async function saveReferenceBindings(detailMessage = '') {
  const datasource = selectedDatasource.value
  if (!datasource?.id || !props.projectId) return
  referenceBindingSaving.value = true
  try {
    const response = await api.quality.updateReferenceBindings({
      project_id: props.projectId,
      datasource_id: datasource.id,
      bindings: referenceBindings.value,
    })
    const data = response?.data || response || {}
    referenceBindings.value = Array.isArray(data.bindings) ? data.bindings : []
    message.success(
      detailMessage
      || t('已保存 {0} 个比对基准：重新评估后，这些字段将按权威清单逐行核对，并计入准确性得分。', [referenceBindings.value.length]),
    )
  } catch (error) {
    message.error(error?.response?.data?.detail?.message || error?.response?.data?.detail || error?.message || t('比对基准保存失败'))
  } finally {
    referenceBindingSaving.value = false
  }
}

function addReferenceBinding() {
  const form = referenceForm.value
  if (!form.target_table || !form.target_field || !form.ref_datasource_id || !form.ref_table || !form.ref_field) {
    message.warning(t('请完整选择要检查的表/字段与权威清单文件/表/字段'))
    return
  }
  const next = [
    ...referenceBindings.value.filter(item => (
      !(item.target_table === form.target_table && item.target_field === form.target_field)
    )),
    {
      target_table: form.target_table,
      target_field: form.target_field,
      ref_datasource_id: Number(form.ref_datasource_id),
      ref_table: form.ref_table,
      ref_field: form.ref_field,
    },
  ]
  referenceBindings.value = next
  referenceBindingFormVisible.value = false
  referenceForm.value = { target_table: '', target_field: '', ref_datasource_id: null, ref_table: '', ref_field: '' }
  const sourceName = referenceSourceName(Number(form.ref_datasource_id))
  void saveReferenceBindings(
    t('已保存比对基准：{0}.{1} 将对照「{2}」的 {3}.{4} 逐行核对，重新评估后计入准确性得分。', [
      form.target_table,
      form.target_field,
      sourceName,
      form.ref_table,
      form.ref_field,
    ]),
  )
}

function removeReferenceBinding(binding = {}) {
  referenceBindings.value = referenceBindings.value.filter(item => !(
    item.target_table === binding.target_table
    && item.target_field === binding.target_field
    && Number(item.ref_datasource_id) === Number(binding.ref_datasource_id)
  ))
  void saveReferenceBindings()
}

function referenceSourceName(refDatasourceId = 0) {
  const source = props.datasources.find(item => Number(item.id) === Number(refDatasourceId))
  return source?.name || t('数据来源 {0}', [refDatasourceId])
}

// 打开比对基准配置：切到「准确性比对基准」页签并展开新增表单
function openReferenceBindingSetup() {
  detailTab.value = 'reference'
  referenceBindingFormVisible.value = true
  nextTick(() => {
    referenceSectionRef.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  })
}

// 多维评估页入口：准确性还没有评判标准时提示配置比对基准
const accuracyReferencePrompt = computed(() => {
  if (!selectedDatasource.value?.hasReport) return null
  const accuracy = dimensionRows.value.find(item => item.key === 'accuracy')
  if (accuracy && accuracy.evaluated) return null
  if (referenceBindings.value.length) {
    return {
      title: t('准确性已配置 {0} 个比对基准，重新评估后计分', [referenceBindings.value.length]),
      text: t('已把要检查的字段与权威取值清单配对；点击「重新评估」，系统会逐行核对这些字段并计入准确性得分。'),
    }
  }
  return {
    title: t('准确性怎么评？给字段指定一份权威取值清单'),
    text: t('准确性需要“标准答案”才能核对。把字段与权威清单文件（如行政区划表、产品编码表）配对后，重新评估即可逐行比对计分。'),
  }
})

// 建模就绪度（中心侧）：基于最新报告的质量事实聚合信号
const centerReadiness = computed(() => {
  const reportData = latestReport.value?.report_data
  const profiles = reportData && typeof reportData === 'object' && reportData.profiles ? reportData.profiles : {}
  const identity = profiles.identifiability || {}
  const consistency = profiles.consistency || {}
  const domain = profiles.attribute_domain_consistency || {}
  const volume = profiles.volume_freshness || {}
  const signals = []
  const missingKeys = Number(identity.tables_without_stable_key || 0)
  const tableCount = Number(identity.table_count || 0)
  if (tableCount > 0 && missingKeys > 0) {
    signals.push({ tone: missingKeys === tableCount ? 'danger' : 'warning', text: t('{0}/{1} 张表缺少稳定身份键', [missingKeys, tableCount]) })
  }
  if (Number(consistency.orphan_rows || 0) > 0) signals.push({ tone: 'warning', text: t('{0} 行找不到对端的外键数据', [consistency.orphan_rows]) })
  if (Number(domain.conflict_group_count || 0) > 0) signals.push({ tone: 'warning', text: t('{0} 组多源口径冲突', [domain.conflict_group_count]) })
  if (volume.source_age_days != null) {
    if (volume.source_age_days > 90) signals.push({ tone: 'danger', text: t('数据陈旧：元数据 {0} 天未更新', [volume.source_age_days]) })
    else if (volume.source_age_days > 30) signals.push({ tone: 'warning', text: t('数据较旧：元数据 {0} 天未更新', [volume.source_age_days]) })
  }
  if (blockingFindingCount.value > 0) signals.push({ tone: 'danger', text: t('{0} 个阻断问题', [blockingFindingCount.value]) })
  const tone = signals.some(item => item.tone === 'danger') ? 'danger' : signals.length ? 'warning' : 'ready'
  return {
    tone,
    signals,
    label: tone === 'ready' ? t('建模就绪') : tone === 'danger' ? t('需先处理') : t('建议复核'),
  }
})

async function loadDatasourceExtras() {
  identityLoading.value = true
  try {
    await Promise.all([loadLatestReport(), loadIdentityConfig(), loadSchemaTables(), loadSamplingConfig(), loadReferenceBindings(), syncCenterRun()])
    syncIdentityDrafts()
  } finally {
    identityLoading.value = false
  }
}

const identifiabilityProfile = computed(() => {
  const reportData = latestReport.value?.report_data
  const profiles = reportData && typeof reportData === 'object' ? reportData.profiles : null
  return profiles && typeof profiles === 'object' && profiles.identifiability
    ? profiles.identifiability
    : null
})

// 已确认业务键的表不再出现在“身份键补全”列表（重新评估前按已确认状态隐藏）
const confirmedIdentityTables = ref(new Set())

const identityTableRows = computed(() => {
  const rows = Array.isArray(identifiabilityProfile.value?.table_profiles)
    ? identifiabilityProfile.value.table_profiles
    : []
  return rows.map(item => ({
    table: String(item.table || ''),
    strategy: String(item.strategy || 'identity_missing'),
    identityFields: Array.isArray(item.identity_fields) ? item.identity_fields.map(String) : [],
    needsAttention: Boolean(item.needs_attention),
    score: item.score ?? null,
    status: String(item.status || ''),
    evidenceGap: String(item.evidence_gap || ''),
  })).filter(item => item.table && !confirmedIdentityTables.value.has(item.table))
})

function jumpToIdentityTab() {
  detailTab.value = 'identity'
}

const identityConfiguredCount = computed(() => Object.keys(identityConfigured.value).length)

// 已配置业务键的表（含流水线 AI 自动应用的用户可修改项）：
// 与「待确认」列表分离展示，用户可在这里直接改选字段或清空
const configuredIdentityRows = computed(() => {
  const rows = []
  for (const [table, configured] of Object.entries(identityConfigured.value || {})) {
    if (!configured || !Array.isArray(configured.fields) || !configured.fields.length) continue
    rows.push({
      table,
      fields: configured.fields.map(String),
      note: String(configured.note || ''),
      confirmedBy: configured.confirmed_by ?? null,
    })
  }
  return rows.sort((a, b) => a.table.localeCompare(b.table))
})

const schemaColumnOptionsByTable = computed(() => {
  const map = {}
  for (const table of schemaTables.value) {
    const tableName = String(table.table_name || table.tableName || table.name || '')
    const columns = Array.isArray(table.columns) ? table.columns : []
    map[tableName] = columns
      .map(column => {
        const name = String(column.name || column.field_name || column.column_name || '').trim()
        if (!name) return null
        const type = String(column.type || column.data_type || '')
        return { value: name, label: type ? `${name}（${type}）` : name }
      })
      .filter(Boolean)
  }
  return map
})

// 中文名映射：界面显示英文表/字段标识时，在合适位置给出中文名
const schemaTableLabelMap = computed(() => {
  const map = {}
  for (const table of schemaTables.value) {
    const name = String(table.table_name || table.tableName || table.name || '')
    const label = String(table.comment || table.table_comment || table.name_zh || table.display_name || '').trim()
    if (name) map[name] = label
  }
  return map
})

const schemaFieldLabelMap = computed(() => {
  const map = {}
  for (const table of schemaTables.value) {
    const tableName = String(table.table_name || table.tableName || table.name || '')
    for (const column of (Array.isArray(table.columns) ? table.columns : [])) {
      const name = String(column.name || column.field_name || column.column_name || '').trim()
      const label = String(column.display_name || column.semantic_name || column.comment || '').trim()
      if (name && label) map[`${tableName}.${name}`] = label
    }
  }
  return map
})

function tableFieldChineseLabel(tableName = '', fieldName = '') {
  const parts = []
  const tableLabel = schemaTableLabelMap.value[tableName]
  if (tableLabel && tableLabel !== tableName) parts.push(tableLabel)
  const fieldLabel = schemaFieldLabelMap.value[`${tableName}.${fieldName}`]
  if (fieldLabel && fieldLabel !== fieldName) parts.push(fieldLabel)
  return parts.join(' · ')
}

// 单个字段的中文标签（冲突明细用，只回译字段名，不回译表名）
function fieldChineseLabel(tableName = '', fieldName = '') {
  const label = schemaFieldLabelMap.value[`${tableName}.${fieldName}`]
  return label && label !== fieldName ? label : fieldName
}

function identityFieldOptions(tableName = '') {
  return schemaColumnOptionsByTable.value[tableName] || []
}

function setIdentityDraft(tableName = '', values = []) {
  identityDraft.value = { ...identityDraft.value, [tableName]: [...values] }
}

async function saveIdentityKeys(row = {}) {
  const datasource = selectedDatasource.value
  if (!datasource?.id || !props.projectId || !row.table) return
  const fieldNames = (identityDraft.value[row.table] || []).filter(Boolean)
  identitySavingKey.value = row.table
  try {
    await api.quality.upsertIdentityKeys({
      project_id: props.projectId,
      datasource_id: datasource.id,
      table_name: row.table,
      field_names: fieldNames,
      note: fieldNames.length ? t('用户在数据质量中心确认的业务键') : '',
    })
    message.success(fieldNames.length ? t('已确认 {0} 的业务键，重新评估后生效', [row.table]) : t('已清除 {0} 的业务键确认', [row.table]))
    await loadIdentityConfig()
    // 确认后该表从补全列表消失；清除确认则重新出现
    syncIdentityDrafts()
  } catch (error) {
    message.error(error?.response?.data?.detail?.message || error?.response?.data?.detail || error?.message || t('业务键确认保存失败'))
  } finally {
    identitySavingKey.value = ''
  }
}

function identityStrategyLabel(strategy = '') {
  return ({
    identity_missing: t('未声明主键'),
    declared_primary_key: t('已声明主键'),
    verified_business_key: t('已验证业务键'),
    unstable_candidate_key: t('候选键不稳定'),
    user_confirmed_business_key: t('用户确认业务键'),
  }[strategy] || strategy || t('待确认'))
}

function identityStrategyColor(strategy = '') {
  return ({
    identity_missing: 'default',
    declared_primary_key: 'green',
    verified_business_key: 'blue',
    unstable_candidate_key: 'red',
    user_confirmed_business_key: 'green',
  }[strategy] || 'default')
}

// ── 维度就绪度（P2）：把“待补依据”从覆盖率叙事里拆出来，逐维说明原因 ──
const dimensionGapRows = computed(() => {
  const summary = latestReport.value?.summary
  const reportData = latestReport.value?.report_data
  const profiles = reportData && typeof reportData === 'object' && reportData.profiles ? reportData.profiles : {}
  const unassessed = Array.isArray(summary?.unassessed_dimensions) ? summary.unassessed_dimensions : []
  return unassessed
    .map(key => {
      const profile = profiles[key] && typeof profiles[key] === 'object' ? profiles[key] : {}
      const reason = String(profile.evidence_gap || '').trim()
        || t('该维度尚未取得可计分依据')
      return { key, label: DIMENSION_LABELS[key] || key, reason }
    })
    .filter(Boolean)
})

// ── 质量维度评估（2026-09-19 用户要求）──────────────────────────────
// 六个维度全部呈现（含已通过/未扫描的维度）：每个维度列出本维度检查项（通过项也列）、
// 命中问题与还卡着几项，按固定次序排列，一眼看出卡在哪个维度。
// 维度定义（名称/说明/计划检查项）优先取后端 /quality/dimensions，取不到用同口径兜底清单。
const qualityDimensionDefinitions = ref([])

async function loadQualityDimensionDefinitions() {
  if (qualityDimensionDefinitions.value.length) return
  try {
    const response = await api.quality.getDimensions()
    const raw = response?.data || response || {}
    const rows = Array.isArray(raw) ? raw : (Array.isArray(raw?.dimensions) ? raw.dimensions : [])
    if (rows.length) qualityDimensionDefinitions.value = rows
  } catch {
    // 维度定义读不到不影响渲染：buildQualityDimensionLevels 会用同口径兜底清单
  }
}

const qualityDimensionLevels = computed(() => buildQualityDimensionLevels({
  definitions: qualityDimensionDefinitions.value,
  dimensions: selectedDatasource.value?.dimensions || [],
  checks: checkCoverageRows.value,
  // 计数用**全量**问题（不受状态/搜索筛选影响），下方的问题行才按筛选展示
  findings: findings.value,
  gaps: dimensionGapRows.value,
  // 扫描进行中：维度自己显示"扫描中/已扫描/待扫描"，这就是进度
  runStatus: runStatus.value,
  scanEvents: scanEvents.value,
}))

// 展开态：六个维度默认全展开（没问题的维度也要能看到本维度检查项），单个可收起
const collapsedLevelKeys = ref(new Set())

function isLevelExpanded(level = {}) {
  const key = String(level.key || '')
  if (!key) return false
  return !collapsedLevelKeys.value.has(key)
}

function toggleLevel(levelKey = '') {
  const key = String(levelKey || '')
  if (!key) return
  const next = new Set(collapsedLevelKeys.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  collapsedLevelKeys.value = next
}

// 问题明细：先按维度分组，再沿用原来的"按表分组"；没有问题的维度也保留占位
const findingLevelGroups = computed(() => {
  const rows = filteredFindings.value
  const levels = qualityDimensionLevels.value.map(level => {
    const dimensionFindings = rows.filter(item => findingDimensionKey(item) === level.key)
    return {
      key: level.key,
      order: level.order,
      label: level.label,
      state: level.state,
      stateLabel: level.stateLabel,
      blockingCount: level.blockingCount,
      openCount: level.openCount,
      totalCount: level.issueCount,
      groups: buildFindingGroups(dimensionFindings),
    }
  })
  // 六维之外的质量问题（发布预检/映射契约）单独成组：之前被维度过滤静默丢掉，
  // 导致"角标有数、列表为空"。只有真有这类问题时才追加。
  const unclassified = rows.filter(item => findingDimensionKey(item) === UNCLASSIFIED_DIMENSION_KEY)
  if (unclassified.length) {
    const openCount = unclassified.filter(isActionableFinding).length
    const blockingCount = unclassified.filter(item => isActionableFinding(item) && item.blocking).length
    levels.push({
      key: UNCLASSIFIED_DIMENSION_KEY,
      order: levels.length + 1,
      label: UNCLASSIFIED_DIMENSION_LABEL,
      state: blockingCount ? 'blocking' : (openCount ? 'issues' : 'handled'),
      stateLabel: blockingCount ? t('存在阻断问题') : (openCount ? t('有待处理问题') : t('已处置')),
      blockingCount,
      openCount,
      totalCount: unclassified.length,
      groups: buildFindingGroups(unclassified),
      // 这一组不是六维评估的产物，模板按 order 显示「维度 N」不合适 → 标记出来
      isUnclassified: true,
    })
  }
  return levels
})

// 按表分组的实现（原来直接内联在 filteredFindingGroups 里，现在维度内的分组复用它）
function buildFindingGroups(rows = []) {
  const map = new Map()
  for (const finding of rows) {
    const key = finding.tableName || '未指明表'
    if (!map.has(key)) map.set(key, [])
    map.get(key).push(finding)
  }
  const entries = [...map.entries()]
  return entries.map(([tableName, items]) => {
    const blockingCount = items.filter(item => item.blocking).length
    const openCount = items.filter(isActionableFinding).length
    return {
      tableName,
      items,
      blockingCount,
      openCount,
      expanded: !collapsedGroups.value.has(tableName) && (blockingCount > 0 || openCount > 0 || entries.length <= 3),
    }
  })
}

// ── 问题明细：按数据来源拉取治理侧最新事实（含用户处置状态） ──────────────

function normalizeFinding(item = {}) {
  const sourceRef = item.source_ref && typeof item.source_ref === 'object' ? item.source_ref : {}
  const sampleRows = (item.sample_rows || sourceRef.sample_rows || [])
    .map(value => Number(value))
    .filter(value => Number.isInteger(value) && value >= 0)
  const rowIndexValue = item.row_index ?? item.rowIndex ?? sampleRows[0]
  const rowIndex = Number(rowIndexValue)
  return {
    findingId: String(item.finding_id || '').trim(),
    datasourceId: Number(item.datasource_id || 0),
    tableName: String(item.table_name || '').trim(),
    fieldName: String(item.field_name || '').trim(),
    target: [item.table_name, item.field_name].filter(Boolean).join('.'),
    severity: String(item.severity || 'medium'),
    blocking: Boolean(item.blocking),
    status: String(item.status || 'open'),
    dimension: String(item.dimension || sourceRef.dimension || ''),
    description: String(item.description || ''),
    recommendation: String(item.recommendation || ''),
    rowNumber: item.row_number ?? null,
    rowIndex: Number.isInteger(rowIndex) && rowIndex >= 0 ? rowIndex : null,
    sampleRows,
    sampleValues: Array.isArray(item.sample_values || sourceRef.sample_values)
      ? (item.sample_values || sourceRef.sample_values)
      : [],
    sampleValue: item.sample_value ?? null,
    affectedRowCount: Number(item.affected_row_count || sourceRef.affected_row_count || 0),
    qualityRunId: String(item.quality_run_id || sourceRef.quality_run_id || '').trim(),
    resolutionNote: String(sourceRef.resolution_note || '').trim(),
    dependentFields: Array.isArray(item.dependent_fields || sourceRef.dependent_fields)
      ? (item.dependent_fields || sourceRef.dependent_fields).filter(Boolean)
      : [],
    conflictExamples: Array.isArray(item.conflict_examples || sourceRef.conflict_examples)
      ? (item.conflict_examples || sourceRef.conflict_examples)
      : [],
    // 后端随问题下发的可执行出路（如 revise_target_type / add_explicit_transform），
    // 以及问题码：用来决定这条问题能提供哪个"一键修正"动作（2026-10-11）。
    issueKind: String(item.issue_kind || sourceRef.issue_kind || sourceRef.issue_code || '').trim(),
    // 显式转换建议要用映射定义 id 与他所属本体（发布预检留痕里有；缺失时按钮不出现）
    mappingDefinitionId: String(
      item.mapping_definition_id || sourceRef.mapping_definition_id || '',
    ).trim(),
    mappingOntologyId: Number(sourceRef.ontology_id || item.ontology_id || 0) || 0,
    resolutionOptions: Array.isArray(item.resolution_options || item.resolutionOptions)
      ? (item.resolution_options || item.resolutionOptions)
      : [],
  }
}

async function loadFindings() {
  // 自动改动清单是**项目级**事实：放在入口，避免"没有选中数据来源/没有问题明细就早返回"时入口不出现
  void loadTypeChanges()
  const datasource = selectedDatasource.value
  if (!datasource?.id || !props.projectId) {
    findings.value = []
    return
  }
  findingsLoading.value = true
  findingsError.value = ''
  try {
    const response = await api.quality.listFindings({
      project_id: props.projectId,
      datasource_id: datasource.id,
      limit: 200,
    })
    const data = response?.data || response || {}
    findings.value = (Array.isArray(data.items) ? data.items : []).map(normalizeFinding)
  } catch (error) {
    findingsError.value = error?.response?.data?.detail?.message
      || error?.response?.data?.detail
      || error?.message
      || t('质量问题明细加载失败')
    findings.value = []
  } finally {
    findingsLoading.value = false
  }
}

function handleBatchFindingApplied({ count, status }) {
  batchFindingOpen.value = false
  message.success(status === 'ignored'
    ? t('已批量忽略 {0} 条问题', [count])
    : t('已批量标记 {0} 条问题为已处理', [count]))
  void loadFindings()
  emit('refresh')
}

watch([selectedId, () => props.projectId, () => props.scopeCanEdit], () => {
  batchFindingOpen.value = false
})

watch(() => props.open, (nextOpen) => {
  batchFindingOpen.value = false
  if (!nextOpen) return
  const initial = String(props.initialDatasourceId || '').trim()
  const hasInitial = initial && props.datasources.some(item => String(item.id) === initial)
  selectedId.value = hasInitial ? initial : String(props.datasources[0]?.id || '')
  detailTab.value = 'overview'
  statusFilter.value = 'open'
  findingDimensionFilter.value = ''
  searchText.value = ''
  collapsedGroups.value = new Set()
  collapsedLevelKeys.value = new Set()
  void loadQualityDimensionDefinitions()
})

// 数据来源列表异步到达时补选默认项
watch(() => props.datasources, (nextList) => {
  if (!nextList.length || !props.open) return
  const current = String(selectedId.value || '')
  if (nextList.some(item => String(item.id) === current)) return
  const initial = String(props.initialDatasourceId || '').trim()
  const fallback = nextList.find(item => String(item.id) === initial) || nextList[0]
  selectedId.value = String(fallback?.id || '')
})

watch(selectedId, () => {
  statusFilter.value = 'open'
  searchText.value = ''
  collapsedGroups.value = new Set()
  findingDimensionFilter.value = ''
  void loadFindings()
  void loadDatasourceExtras()
})
watch(() => props.findingsRevision, () => {
  void loadFindings()
  void loadDatasourceExtras()
})

// ── 筛选与分组 ─────────────────────────────────────────────────────────

const filteredFindings = computed(() => {
  const search = searchText.value.trim().toLowerCase()
  return findings.value.filter(finding => {
    if (statusFilter.value === 'open' && !isActionableFinding(finding)) return false
    if (statusFilter.value === 'handled' && isActionableFinding(finding)) return false
    if (findingDimensionFilter.value && findingDimensionKey(finding) !== findingDimensionFilter.value) return false
    if (search) {
      const haystack = [finding.target, finding.tableName, finding.fieldName, finding.description, finding.recommendation]
        .join(' ')
        .toLowerCase()
      if (!haystack.includes(search)) return false
    }
    return true
  })
})

const filteredFindingGroups = computed(() => buildFindingGroups(filteredFindings.value))

const findingsEmptyText = computed(() => {
  if (findingsLoading.value) return t('问题明细加载中…')
  if (findingsError.value) return findingsError.value
  if (!selectedDatasource.value?.hasReport) return t('该数据来源还没有质量评估结果，可以先发起评估。')
  if (!findings.value.length) return t('该数据来源没有已记录的质量问题。')
  if (!filteredFindings.value.length) return t('没有符合当前筛选条件的问题，试试放宽筛选条件。')
  return ''
})

function toggleGroup(tableName = '') {
  const next = new Set(collapsedGroups.value)
  if (next.has(tableName)) next.delete(tableName)
  else next.add(tableName)
  collapsedGroups.value = next
}

// ── 逐条行动：向父级发出事件，由工作台复用同一套处置闭环 ───────────────

function emitLocate(target = {}) {
  const locator = resolveQualityFindingLocator({
    ...target,
    datasourceId: target.datasourceId || selectedDatasource.value?.id,
  })
  emit('locate', {
    ...locator,
  })
}

function emitPreview(finding = {}) {
  const locator = resolveQualityFindingLocator({
    ...finding,
    datasourceId: finding.datasourceId || selectedDatasource.value?.id,
  })
  emit('preview', {
    ...locator,
  })
}

function emitExclude(finding = {}) {
  emit('exclude-modeling', {
    datasourceId: finding.datasourceId || selectedDatasource.value?.id,
    tableName: finding.tableName || '',
    fieldName: finding.fieldName || '',
  })
}

function emitAiHandle(targetFindings = []) {
  const list = targetFindings.filter(Boolean)
  if (!list.length) return
  emit('ai-handle', list)
}

function emitAiIdentify() {
  const datasource = selectedDatasource.value
  if (!datasource?.id) return
  const tables = identityTableRows.value.map(row => row.table).filter(Boolean)
  emit('ai-identify', {
    datasourceId: datasource.id,
    datasourceName: datasource.name || '',
    tables,
  })
}

function emitMarkStatus(targetFindings = [], status = 'acknowledged') {
  const list = targetFindings.filter(Boolean)
  if (!list.length) return
  emit('mark-status', { findings: list, status })
}

// ── 问题清单导出（P2）：当前筛选结果导出为带 BOM 的 CSV，Excel 可直接打开 ──
function exportFindingsCsv() {
  const rows = filteredFindings.value
  if (!rows.length) {
    message.warning(t('当前没有可导出的问题'))
    return
  }
  const datasourceName = selectedDatasource.value?.name || t('数据来源')
  const header = [t('数据来源'), t('表'), t('字段'), t('维度'), t('级别'), t('阻断'), t('状态'), t('影响行数'), t('定位行'), t('示例值'), t('问题描述'), t('处理建议'), t('处置说明')]
  const lines = rows.map(finding => [
    datasourceName,
    finding.tableName,
    finding.fieldName,
    dimensionLabel(finding.dimension),
    severityLabel(finding.severity),
    finding.blocking ? t('是') : t('否'),
    findingStatusLabel(finding.status),
    finding.affectedRowCount || '',
    finding.rowNumber ?? '',
    formatSampleValue(finding.sampleValue),
    finding.description,
    finding.recommendation,
    finding.resolutionNote,
  ])
  const escapeCell = (value) => {
    const text = String(value ?? '')
    return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text
  }
  const csv = `\ufeff${[header, ...lines].map(line => line.map(escapeCell).join(',')).join('\r\n')}`
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  const stamp = new Date().toISOString().slice(0, 10)
  link.download = t('质量问题清单-{0}-{1}.csv', [datasourceName, stamp])
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(url)
  message.success(t('已导出 {0} 条问题清单', [rows.length]))
}

// ── 「按源字段类型修正」：把发布预检报出来的类型冲突一键修对（2026-10-11） ──────────
// 用户现场：发布预检把"直接映射把 timestamp 静默写进 varchar"逐列报出来，一次几十条，
// 界面上只能逐列去「编辑表信息」改。这里复用既有链路（值域画像确认 → 列类型修正 →
// 级联 OntologyAttribute.data_type）：批量接口 family 缺省 = 按该列值域画像的推荐类型。
const TYPE_REPAIR_ISSUE_KINDS = new Set([
  'direct_mapping_type_mismatch',
  'mapping_type_does_not_resolve_type_mismatch',
  'source_type_evidence_conflict',
])

function canRepairColumnType(finding = {}) {
  if (!finding.datasourceId || !finding.tableName || !finding.fieldName) return false
  const options = Array.isArray(finding.resolutionOptions) ? finding.resolutionOptions : []
  if (options.some(option => String(option?.action || '').trim() === 'revise_target_type')) return true
  return TYPE_REPAIR_ISSUE_KINDS.has(String(finding.issueKind || '').trim())
}

const repairingTypeKey = ref('')

async function repairColumnType(finding = {}) {
  const datasourceId = Number(finding.datasourceId || selectedDatasource.value?.id || 0)
  if (!datasourceId || !finding.tableName || !finding.fieldName) {
    message.warning(t('缺少源表或源字段定位，无法修正类型'))
    return
  }
  repairingTypeKey.value = String(finding.findingId || `${finding.tableName}.${finding.fieldName}`)
  try {
    const response = await api.dataAccess.updateFileTableColumnTypesBatch(
      datasourceId,
      {
        repairs: [{
          table_name: finding.tableName,
          field_name: finding.fieldName,
          reason: t('按字段值域画像修正类型（数据质量中心）'),
        }],
      },
      props.projectId,
    )
    // 拦截器已把标准响应解包成 data 本身；这里沿用本文件既有写法 `response?.data || response`
    // （2026-10-11 修：此前只取 `.data` ⇒ applied 恒为 undefined，成功也被当成"未修改"）
    const data = response?.data || response || {}
    if (data.applied) {
      const cascaded = (data.updated_fields || []).reduce(
        (sum, item) => sum + Number(item?.cascade?.updated_attribute_count || 0),
        0,
      )
      message.success(t('已按源字段类型修正该列，并级联 {0} 个本体属性；如需生效请重新发布本体。', [cascaded]))
    } else {
      const first = (data.rejected_repairs || [])[0] || {}
      const reason = String(first?.reason || '').trim()
      const recommended = String(first?.type_evidence?.recommended_type || '').trim()
      // 有明确 reason（如"推荐类型无法换算成语义族"）就说 reason，别把画像里的
      // `recommended_type`（冲突态下可能是当前声明值）当成建议误导用户。
      message.warning(
        reason
          ? t('该列与值域画像不一致，未做任何修改：{0}', [reason])
          : (recommended
            ? t('该列与值域画像不一致，未做任何修改（值域推荐类型：{0}）', [recommended])
            : t('该列与值域画像不一致，未做任何修改')),
      )
    }
    await loadFindings()
    await loadTypeChanges()
    emit('refresh')
  } catch (error) {
    message.error(
      error?.response?.data?.detail?.message
      || error?.response?.data?.detail
      || error?.message
      || t('按源字段类型修正失败'),
    )
  } finally {
    repairingTypeKey.value = ''
  }
}

// ── 系统自动改动清单 + 回滚（类型/身份） ────────────────────────────────
// 用户口径（2026-10-11）：系统可以自动改，但必须"可审计、可回滚"，不能偷偷改。
const typeChangesOpen = ref(false)
const typeChanges = ref([])

const typeChangeColumns = computed(() => ([
  { title: t('时间'), dataIndex: 'at', key: 'at', width: 150 },
  { title: t('对象'), key: 'target', width: 220 },
  { title: t('改动'), key: 'change', width: 150 },
  { title: t('原因'), dataIndex: 'reason', key: 'reason' },
  { title: t('操作'), key: 'action', width: 70 },
]))

async function loadTypeChanges() {
  // 按**项目**取（不绑定当前选中的数据来源）：自动改动是项目级事实，绑数据来源会让入口时有时无。
  if (!props.projectId) {
    typeChanges.value = []
    return
  }
  try {
    const response = await api.dataAccess.listTypeChanges(props.projectId, { limit: 50 })
    const payload = response?.data || response || {}
    typeChanges.value = Array.isArray(payload.items) ? payload.items : []
  } catch {
    typeChanges.value = []
  }
}

async function rollbackTypeChange(record = {}) {
  try {
    await api.dataAccess.rollbackTypeChange(record.audit_id, props.projectId)
    message.success(t('已回滚该次改动；若涉及列类型，已同步级联本体属性'))
    await loadTypeChanges()
    await loadFindings()
    emit('refresh')
  } catch (error) {
    message.error(
      error?.response?.data?.detail?.message || error?.response?.data?.detail || error?.message || t('回滚失败'),
    )
  }
}

// ── 「加显式转换」（类型冲突的第二条出路） ──────────────────────────────
// 后端按**该列真实样本**逐个候选格式试，选覆盖全部非空样本的那个；验证通过才写入映射定义。
const transformingKey = ref('')

// 「加显式转换」的可见条件：有映射/本体定位，且属于**需要显式转换**的家族
// （纯转换类问题 `source_representation_requires_transform` 正是 ② 的用武之地，
//  它不属于"改属性类型就能解决"的 ① 家族，所以这里不能直接复用 ① 的条件）。
const TRANSFORM_ISSUE_KINDS = new Set([
  'source_representation_requires_transform',
  'type_cast_required',
  'date_format_required',
])

function canApplyExplicitTransform(finding = {}) {
  if (!finding.mappingDefinitionId) return false
  if (!(finding.mappingOntologyId || props.ontologyId)) return false
  const options = Array.isArray(finding.resolutionOptions) ? finding.resolutionOptions : []
  if (options.some(option => String(option?.action || '').trim() === 'add_explicit_transform')) return true
  if (TRANSFORM_ISSUE_KINDS.has(String(finding.issueKind || '').trim())) return true
  return canRepairColumnType(finding)
}

async function applyExplicitTransform(finding = {}) {
  const ontologyId = Number(finding.mappingOntologyId || props.ontologyId || 0)
  if (!ontologyId || !finding.mappingDefinitionId) {
    message.warning(t('缺少映射或本体定位，无法给出转换建议'))
    return
  }
  transformingKey.value = String(finding.findingId || finding.target || '')
  try {
    const adviceResponse = await api.ontology.mappingTransformAdvice(
      props.projectId,
      ontologyId,
      { mapping_definition_id: finding.mappingDefinitionId, apply: false },
    )
    // 同上：拦截器已解包；此前只取 `.data` ⇒ transform 恒为空，点击恒报"没有可自动推断的显式转换"
    const advice = adviceResponse?.data || adviceResponse || {}
    if (!advice.transform) {
      message.warning(advice.message || t('没有可自动推断的显式转换'))
      return
    }
    Modal.confirm({
      title: t('按样本验证通过，写入显式转换？'),
      content: t('{0}（覆盖 {1} 个样本，样例：{2}）', [
        advice.transform === 'date_format'
          ? t('日期转换：{0}', [advice.input_format])
          : t('类型转换：type_cast'),
        advice.sample_count,
        (advice.samples || []).slice(0, 3).join('、'),
      ]),
      okText: t('写入并重新编译'),
      cancelText: t('取消'),
      onOk: async () => {
        const appliedResponse = await api.ontology.mappingTransformAdvice(
          props.projectId,
          ontologyId,
          { mapping_definition_id: finding.mappingDefinitionId, apply: true },
        )
        const applied = appliedResponse?.data || appliedResponse || {}
        message.success(applied?.message || t('已写入显式转换'))
        await loadFindings()
        emit('refresh')
      },
    })
  } catch (error) {
    message.error(
      error?.response?.data?.detail?.message
      || error?.response?.data?.detail
      || error?.message
      || t('显式转换建议失败'),
    )
  } finally {
    transformingKey.value = ''
  }
}

// ── 展示辅助 ───────────────────────────────────────────────────────────

const SEVERITY_LABELS = { critical: t('严重'), high: t('高'), medium: t('中'), low: t('低') }
function severityLabel(value = '') {
  return SEVERITY_LABELS[value] || t('中')
}
function severityColor(value = '') {
  return ({ critical: 'red', high: 'volcano', medium: 'orange', low: 'blue' }[value] || 'default')
}
function dimensionLabel(key = '') {
  return DIMENSION_LABELS[key] || key
}
function findingStatusLabel(value = '') {
  return ({ acknowledged: t('已处理'), ignored: t('已忽略'), resolved: t('已解决'), investigating: t('调查中'), open: t('待处理') }[value] || t('待处理'))
}
function findingStatusColor(value = '') {
  return ({ acknowledged: 'blue', ignored: 'default', resolved: 'green', investigating: 'orange' }[value] || 'default')
}
function scoreTone(score = 0) {
  if (score >= 85) return 'good'
  if (score >= 70) return 'mid'
  return 'danger'
}
function levelColor(level = '') {
  return ({ excellent: 'green', good: 'green', medium: 'gold', warn: 'gold', poor: 'red', bad: 'red', unknown: 'default' }[level] || 'default')
}
function formatTime(value = '') {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  return date.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}
function formatSampleValue(value) {
  if (value == null) return ''
  if (typeof value === 'object') {
    try {
      return JSON.stringify(value)
    } catch {
      return String(value)
    }
  }
  const text = String(value)
  return text.length > 60 ? `${text.slice(0, 60)}…` : text
}
</script>

<style scoped>
.quality-center-title {
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.quality-center-title strong {
  color: #0f172a;
  font-size: 16px;
}

.quality-center-title span {
  color: #64748b;
  font-size: 12px;
  font-weight: 400;
}

.quality-center-body {
  display: grid;
  grid-template-columns: 300px minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
  min-height: 560px;
  max-height: calc(88vh - 120px);
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  overflow: hidden;
  background: #fff;
}

/* ── 左侧数据来源列表 ─────────────────────────────────────────────────── */
.quality-center-sources {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  border-right: 1px solid #e2e8f0;
  background: #f8fafc;
}

.quality-center-sources-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 12px;
  border-bottom: 1px solid #e2e8f0;
  background: #fff;
}

.quality-center-sources-head strong {
  color: #0f172a;
  font-size: 13px;
}

.quality-center-sources-head-actions {
  display: flex;
  align-items: center;
  gap: 4px;
}

.quality-center-source-list {
  min-height: 0;
  display: grid;
  align-content: start;
  gap: 6px;
  padding: 8px;
  overflow: auto;
}

.quality-center-source-row {
  display: grid;
  grid-template-columns: 18px minmax(0, 1fr);
  align-items: center;
  gap: 4px;
  padding: 7px 8px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
}

.quality-center-source-row:hover {
  border-color: #c7d2fe;
}

.quality-center-source-row.is-active {
  border-color: #818cf8;
  background: #eef2ff;
  box-shadow: 0 0 0 1px #818cf8 inset;
}

.quality-center-source-select {
  margin: 0;
}

.quality-center-source-main {
  min-width: 0;
  display: grid;
  gap: 4px;
  padding: 0;
  border: 0;
  background: transparent;
  cursor: pointer;
  font: inherit;
  text-align: left;
}

.quality-center-source-name {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  color: #334155;
}

.quality-center-source-name strong {
  min-width: 0;
  overflow: hidden;
  color: #0f172a;
  font-size: 13px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.quality-center-source-badges {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
}

.quality-center-source-score {
  height: 18px;
  display: inline-flex;
  align-items: center;
  padding: 0 7px;
  border: 1px solid #bbf7d0;
  border-radius: 999px;
  background: #f0fdf4;
  color: #15803d;
  font-size: 11px;
  font-weight: 600;
  line-height: 16px;
}

.quality-center-source-score.tone-mid {
  border-color: #fde68a;
  background: #fffbeb;
  color: #b45309;
}

.quality-center-source-score.tone-danger {
  border-color: #fecaca;
  background: #fef2f2;
  color: #b91c1c;
}

.quality-center-source-score.is-pending {
  border-color: #e2e8f0;
  background: #f8fafc;
  color: #94a3b8;
}

.quality-center-source-issue {
  height: 18px;
  display: inline-flex;
  align-items: center;
  padding: 0 7px;
  border: 1px solid #fed7aa;
  border-radius: 999px;
  background: #fff7ed;
  color: #c2410c;
  font-size: 11px;
  font-weight: 600;
  line-height: 16px;
}

.quality-center-source-issue.is-blocking {
  border-color: #fecaca;
  background: #fef2f2;
  color: #b91c1c;
}

.quality-center-source-meta {
  overflow: hidden;
  color: #64748b;
  font-size: 11px;
  line-height: 16px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.quality-center-source-empty {
  padding: 24px 12px;
  color: #94a3b8;
  font-size: 12px;
  line-height: 19px;
  text-align: center;
}

/* ── 右侧明细 ───────────────────────────────────────────────────────── */
.quality-center-detail {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #fff;
}

.quality-center-detail-empty {
  display: grid;
  flex: 1;
  place-items: center;
  align-content: center;
  gap: 6px;
  padding: 32px;
  color: #94a3b8;
  text-align: center;
}

.quality-center-detail-empty > .anticon {
  font-size: 30px;
  color: #cbd5e1;
}

.quality-center-detail-empty strong {
  color: #475569;
  font-size: 13px;
}

.quality-center-detail-empty span {
  max-width: 380px;
  font-size: 12px;
  line-height: 19px;
}

.quality-center-detail-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 14px;
  border-bottom: 1px solid #eef2f7;
}

.quality-center-detail-title {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
}

.quality-center-detail-title strong {
  overflow: hidden;
  color: #0f172a;
  font-size: 14px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.quality-center-detail-actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
}

.quality-center-sampling-select {
  width: 108px;
}

/* ── 右侧 TAB 分区：多维评估 / 问题明细 / 业务口径 ──────────────────── */
.quality-center-detail-tabs {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.quality-center-detail-tabs :deep(.ant-tabs-nav) {
  flex: 0 0 auto;
  margin: 0;
  padding: 0 14px;
  background: #fff;
}

.quality-center-detail-tabs :deep(.ant-tabs-content-holder) {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.quality-center-detail-tabs :deep(.ant-tabs-content) {
  height: 100%;
}

.quality-center-detail-tabs :deep(.ant-tabs-tabpane) {
  height: 100%;
  overflow-y: auto;
  overflow-x: hidden;
}

/* 激活分区固定块级布局，避免 flex 横向溢出 */
.quality-center-detail-tabs :deep(.ant-tabs-tabpane-active) {
  display: block;
}

.quality-center-tab-body {
  min-height: 0;
}

/* 各 TAB 独立滚动，取消分区内层二次滚动 */
.quality-center-tab-findings .quality-center-finding-groups {
  max-height: none;
  min-height: 120px;
  overflow: visible;
  padding-bottom: 24px;
}

.quality-center-summary {
  display: grid;
  gap: 10px;
  padding: 12px 14px;
  border-bottom: 1px solid #eef2f7;
  background: #f8fafc;
}

.quality-center-summary-facts {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}

.quality-center-summary-facts > div {
  display: grid;
  gap: 2px;
  padding: 8px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
}

.quality-center-summary-facts span {
  color: #64748b;
  font-size: 11px;
  line-height: 16px;
}

.quality-center-summary-facts strong {
  overflow: hidden;
  color: #0f172a;
  font-size: 13px;
  line-height: 20px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.quality-center-dimensions {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px 14px;
}

/* ── 质量维度评估（2026-09-19 用户要求：六个维度一个不落、按次序逐个看） ───── */
.quality-center-levels {
  display: grid;
  gap: 8px;
  margin-top: 10px;
}

.quality-center-level {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  overflow: hidden;
}

.quality-center-level.is-warning {
  border-color: #fcd34d;
}

.quality-center-level.is-danger {
  border-color: #fca5a5;
}

.quality-center-level-head {
  width: 100%;
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto auto auto auto;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border: 0;
  background: #f8fafc;
  cursor: pointer;
  text-align: left;
  font: inherit;
}

.quality-center-level-head:hover {
  background: #f1f5f9;
}

.quality-center-level-order {
  padding: 1px 7px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 11px;
  font-weight: 700;
  white-space: nowrap;
}

.quality-center-level-name {
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.quality-center-level-name strong {
  flex: 0 0 auto;
  color: #1e293b;
  font-size: 13px;
  font-weight: 700;
}

.quality-center-level-name small {
  min-width: 0;
  overflow: hidden;
  color: #94a3b8;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.quality-center-level-state {
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
  background: #f1f5f9;
  color: #475569;
}

/* 扫描进行中：徽标改成进度语义（扫描中/已扫描/待扫描），这就是逐个维度推进的进度 */
.quality-center-level-state.is-scan.is-scanning {
  background: #eff6ff;
  color: #1d4ed8;
}

.quality-center-level-state.is-scan.is-scanned {
  background: #ecfdf5;
  color: #047857;
}

.quality-center-level-state.is-scan.is-queued {
  background: #f1f5f9;
  color: #94a3b8;
}

/* 正在扫描的那个维度亮起来（底色 + 边框，仍不做左侧竖条） */
.quality-center-level.is-scan-scanning {
  border-color: #93c5fd;
  background: #f8fbff;
}

.quality-center-level.is-scan-scanned {
  border-color: #bbf7d0;
}

.quality-center-level.is-scan-queued {
  opacity: .82;
}

.quality-center-level.is-success .quality-center-level-state {
  background: #ecfdf5;
  color: #047857;
}

.quality-center-level.is-warning .quality-center-level-state {
  background: #fffbeb;
  color: #b45309;
}

.quality-center-level.is-danger .quality-center-level-state {
  background: #fef2f2;
  color: #b91c1c;
}

.quality-center-level.is-info .quality-center-level-state {
  background: #eff6ff;
  color: #1d4ed8;
}

.quality-center-level-score {
  color: #334155;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}

.quality-center-level-counts {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  white-space: nowrap;
}

.quality-center-level-counts em {
  font-style: normal;
  color: #64748b;
}

.quality-center-level-counts em.is-open {
  color: #b45309;
}

.quality-center-level-counts em.is-blocking {
  color: #b91c1c;
  font-weight: 600;
}

.quality-center-level-chevron {
  color: #94a3b8;
  font-size: 11px;
  transition: transform .16s ease;
}

.quality-center-level.is-expanded .quality-center-level-chevron {
  transform: rotate(180deg);
}

.quality-center-level-body {
  display: grid;
  gap: 8px;
  padding: 8px 10px 10px;
}

.quality-center-level-gap {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  padding: 6px 8px;
  border-radius: 6px;
  background: #fffbeb;
  color: #b45309;
  font-size: 12px;
}

.quality-center-level-checks {
  display: grid;
  gap: 6px;
}

.quality-center-level-checks-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.quality-center-level-checks-head strong {
  color: #1e293b;
  font-size: 12px;
  font-weight: 700;
}

.quality-center-level-checks-head span {
  color: #64748b;
  font-size: 11px;
}

.quality-center-level-empty {
  margin: 0;
  color: #94a3b8;
  font-size: 12px;
}

.quality-center-level-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: #64748b;
  font-size: 12px;
}

/* 问题明细：按同一套维度分组，无问题的维度也留一行说明 */
.quality-center-finding-levels {
  display: grid;
  gap: 10px;
}

.quality-center-finding-level {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  overflow: hidden;
  background: #fff;
}

.quality-center-finding-level-head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 10px;
  background: #f8fafc;
  font-size: 12px;
}

.quality-center-finding-level-order {
  padding: 1px 7px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 11px;
  font-weight: 700;
}

.quality-center-finding-level-head strong {
  color: #1e293b;
  font-size: 13px;
  font-weight: 700;
}

.quality-center-finding-level-state {
  padding: 1px 7px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 11px;
  font-weight: 600;
}

.quality-center-finding-level.is-success .quality-center-finding-level-state {
  background: #ecfdf5;
  color: #047857;
}

.quality-center-finding-level.is-warning .quality-center-finding-level-state {
  background: #fffbeb;
  color: #b45309;
}

.quality-center-finding-level.is-danger .quality-center-finding-level-state {
  background: #fef2f2;
  color: #b91c1c;
}

.quality-center-finding-level-head small {
  margin-left: auto;
  color: #64748b;
}

.quality-center-finding-level-empty {
  margin: 0;
  padding: 10px;
  color: #94a3b8;
  font-size: 12px;
}

.quality-center-dimension-row {
  width: 100%;
  display: grid;
  grid-template-columns: 56px minmax(0, 1fr) 44px;
  align-items: center;
  gap: 8px;
  padding: 3px 6px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  cursor: pointer;
  text-align: left;
  font: inherit;
}

.quality-center-dimension-row:hover {
  background: #f1f5f9;
}

.quality-center-dimension-row span {
  color: #475569;
  font-size: 11px;
  line-height: 16px;
}

.quality-center-dimension-row i {
  height: 6px;
  overflow: hidden;
  border-radius: 999px;
  background: #e2e8f0;
}

.quality-center-dimension-row b {
  height: 100%;
  display: block;
  border-radius: 999px;
  background: #4f46e5;
}

.quality-center-dimension-row strong {
  color: #334155;
  font-size: 11px;
  font-weight: 600;
  line-height: 16px;
  text-align: right;
}

.quality-center-summary-note {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 19px;
}

/* 待补依据维度：逐维说明原因，替代“覆盖率百分比”叙事 */
.quality-center-dimension-gaps {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 10px;
  padding: 7px 10px;
  border: 1px solid #fde68a;
  border-radius: 6px;
  background: #fffbeb;
}

.quality-center-dimension-gaps strong {
  color: #92400e;
  font-size: 11px;
  line-height: 17px;
}

.quality-center-dimension-gaps span {
  color: #a16207;
  font-size: 11px;
  line-height: 17px;
}

/* ── 身份键补全 ─────────────────────────────────────────────────────── */
.quality-center-identity {
  flex: 0 0 auto;
  padding: 10px 14px;
  border-bottom: 1px solid #eef2f7;
  background: #f8fafc;
}

.quality-center-identity-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
}

.quality-center-identity-head > div {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.quality-center-identity-head strong {
  color: #0f172a;
  font-size: 13px;
}

.quality-center-identity-head span {
  color: #64748b;
  font-size: 11px;
  line-height: 17px;
}

.quality-center-identity-list {
  display: grid;
  gap: 6px;
}

.quality-center-identity-configured {
  margin-top: 10px;
}

.quality-center-identity-subhead {
  margin: 0;
  color: #64748b;
  font-size: 11px;
  line-height: 17px;
}

.quality-center-identity-row {
  display: grid;
  grid-template-columns: minmax(120px, auto) auto minmax(180px, 1fr) auto;
  align-items: center;
  gap: 8px;
  padding: 7px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
}

.quality-center-identity-table {
  overflow: hidden;
  color: #0f172a;
  font-size: 12px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.quality-center-identity-fields {
  min-width: 0;
}

.quality-center-identity-note {
  margin: 8px 0 0;
  color: #64748b;
  font-size: 11px;
  line-height: 17px;
}

/* ── 业务口径沉淀（约束建议） ───────────────────────────────────────── */
.quality-center-constraints {
  flex: 0 0 auto;
  padding: 10px 14px;
  border-bottom: 1px solid #eef2f7;
  background: #fff;
}

.quality-center-constraint-list {
  display: grid;
  gap: 6px;
}

.quality-center-constraint-target {
  overflow: hidden;
  color: #0f172a;
  font-size: 12px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 英文标识下方的中文名 */
.quality-center-constraint-target small,
.quality-center-identity-table small,
.quality-center-finding-target small {
  display: block;
  overflow: hidden;
  color: #64748b;
  font-size: 11px;
  font-weight: 400;
  line-height: 16px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.quality-center-finding-target {
  min-width: 0;
  display: grid;
  gap: 1px;
}

.quality-center-constraint-preview {
  min-width: 0;
  overflow: hidden;
  color: #475569;
  font-size: 11px;
  line-height: 17px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ── 建模就绪度信号条 ───────────────────────────────────────────────── */
.quality-center-readiness {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 8px;
  padding: 7px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #f8fafc;
}

.quality-center-readiness span {
  padding: 2px 9px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #fff;
  color: #475569;
  font-size: 11px;
  line-height: 17px;
}

.quality-center-readiness span.tone-warning {
  border-color: #fde68a;
  background: #fffbeb;
  color: #92400e;
}

.quality-center-readiness span.tone-danger {
  border-color: #fecaca;
  background: #fef2f2;
  color: #b91c1c;
}

/* ── 准确性比对基准：入口卡片、绑定行与表单 ─────────────────────────── */
.quality-center-accuracy-prompt {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
  margin: 10px 14px;
  padding: 10px 12px;
  border: 1px solid #bfdbfe;
  border-radius: 8px;
  background: #eff6ff;
}

.quality-center-accuracy-prompt-copy {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.quality-center-accuracy-prompt-copy strong {
  color: #1e3a5f;
  font-size: 12px;
}

.quality-center-accuracy-prompt-copy span {
  color: #334155;
  font-size: 11px;
  line-height: 17px;
}

.quality-center-accuracy-prompt-actions {
  display: flex;
  gap: 8px;
}

.quality-center-gap-action {
  margin-left: 4px;
  color: #1d4ed8;
  cursor: pointer;
}

.quality-center-reference-row {
  padding: 8px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #f8fafc;
}

.quality-center-reference-row-main {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.quality-center-reference-row-explain {
  margin: 6px 0 0;
  color: #64748b;
  font-size: 11px;
  line-height: 17px;
}

.quality-center-reference-form {
  display: grid;
  gap: 10px;
  padding: 10px 12px;
  border: 1px dashed #c7d2fe;
  border-radius: 6px;
  background: #f8faff;
}

.quality-center-reference-form-lead {
  margin: 0;
  color: #334155;
  font-size: 11px;
  line-height: 18px;
}

.quality-center-reference-form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 12px;
}

.quality-center-reference-field {
  min-width: 0;
  display: grid;
  gap: 4px;
}

.quality-center-reference-field > span {
  color: #334155;
  font-size: 11px;
  font-weight: 600;
  line-height: 16px;
}

.quality-center-reference-field > span em {
  margin-left: 6px;
  color: #94a3b8;
  font-size: 10px;
  font-style: normal;
  font-weight: 400;
}

.quality-center-reference-field :deep(.ant-select) {
  width: 100%;
}

.quality-center-reference-form-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.quality-center-reference-form-tip {
  margin: 0;
  color: #64748b;
  font-size: 11px;
  line-height: 17px;
}

/* TAB 标题上的统一计数徽标 */
.quality-center-tab-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 16px;
  height: 16px;
  margin-left: 6px;
  padding: 0 5px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 10px;
  font-weight: 600;
  line-height: 16px;
  vertical-align: middle;
}

.quality-center-tab-badge.is-warning {
  background: #fff7ed;
  color: #c2410c;
}

/* ── 问题明细 ───────────────────────────────────────────────────────── */
.quality-center-findings {
  min-height: 260px;
  display: flex;
  flex-direction: column;
  flex: 0 0 auto;
}

.quality-center-findings-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  border-bottom: 1px solid #eef2f7;
}

.quality-center-findings-head strong {
  color: #0f172a;
  font-size: 13px;
}

.quality-center-findings-state {
  color: #64748b;
  font-size: 11px;
}

.quality-center-findings-state.is-error {
  color: #b91c1c;
}

.quality-center-findings-filter {
  width: 132px;
  margin-left: auto;
}

.quality-center-findings-search {
  width: 220px;
}

.quality-center-finding-groups {
  min-height: 120px;
  max-height: 44vh;
  flex: 0 0 auto;
  overflow: auto;
  padding: 10px 14px 16px;
}

.quality-center-finding-group {
  margin-bottom: 8px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  overflow: hidden;
  background: #fff;
}

.quality-center-finding-group-head {
  width: 100%;
  display: grid;
  grid-template-columns: 14px minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 8px;
  padding: 9px 12px;
  border: 0;
  background: #f8fafc;
  cursor: pointer;
  font: inherit;
  text-align: left;
}

.quality-center-finding-group-chevron {
  color: #64748b;
  font-size: 11px;
}

.quality-center-finding-group-name {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
}

.quality-center-finding-group-name strong {
  overflow: hidden;
  color: #0f172a;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.quality-center-finding-group-name small {
  color: #94a3b8;
  font-size: 11px;
}

.quality-center-finding-group-counts {
  display: flex;
  gap: 6px;
}

.quality-center-finding-group-counts em {
  height: 18px;
  display: inline-flex;
  align-items: center;
  padding: 0 7px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 11px;
  font-style: normal;
  line-height: 16px;
}

.quality-center-finding-group-counts em.is-blocking {
  background: #fef2f2;
  color: #b91c1c;
}

.quality-center-finding-group-counts em.is-open {
  background: #fff7ed;
  color: #c2410c;
}

.quality-center-finding-group-actions {
  display: flex;
}

.quality-center-finding-list {
  border-top: 1px solid #eef2f7;
}

.quality-center-finding-row {
  padding: 10px 12px;
  border-bottom: 1px solid #f1f5f9;
}

.quality-center-finding-row:last-child {
  border-bottom: 0;
}

.quality-center-finding-row.is-handled {
  background: #fafafa;
}

.quality-center-finding-row.is-handled .quality-center-finding-main {
  opacity: 0.72;
}

.quality-center-finding-main {
  display: grid;
  gap: 5px;
}

.quality-center-finding-head {
  min-width: 0;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.quality-center-finding-head strong {
  min-width: 0;
  overflow: hidden;
  color: #0f172a;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.quality-center-finding-main p {
  margin: 0;
  color: #475569;
  font-size: 12px;
  line-height: 19px;
}

.quality-center-finding-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  color: #64748b;
  font-size: 11px;
  line-height: 17px;
}

.quality-center-finding-conflicts {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 6px 8px;
  margin-top: 4px;
  border-radius: 6px;
  background: #f8fafc;
  border: 1px solid #eef2f7;
}

.quality-center-finding-conflict {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 8px;
  font-size: 11px;
  line-height: 18px;
  color: #334155;
}

.quality-center-finding-conflict-key {
  font-weight: 600;
  color: #0f172a;
}

.quality-center-finding-conflict-field {
  color: #64748b;
}

.quality-center-finding-conflict-values {
  color: #b45309;
  word-break: break-all;
}

.quality-center-finding-recommendation {
  color: #92400e;
  font-size: 11px;
  line-height: 18px;
}

.quality-center-finding-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 12px;
}

.quality-center-finding-actions :deep(.ant-btn) {
  padding: 0;
  height: auto;
  font-size: 11px;
}

.quality-center-findings-empty {
  flex: 1;
  display: grid;
  min-height: 160px;
  place-items: center;
  padding: 20px;
  color: #64748b;
  font-size: 12px;
  text-align: center;
}

/* ── 合并后的质量中心：结论条 / 雷达 / AI 解读 / 报告 / 执行明细 ───────── */
.quality-center-guidance {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
  margin-bottom: 10px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}

.quality-center-guidance--progress { border-color: #2563eb; background: #eff6ff; }
.quality-center-guidance--danger { border-color: #fecaca; background: #fef2f2; }
.quality-center-guidance--warning { border-color: #fde68a; background: #fffbeb; }
.quality-center-guidance--success { border-color: #bbf7d0; background: #f0fdf4; }

.quality-center-guidance-copy {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.quality-center-guidance-copy strong {
  color: #0f172a;
  font-size: 13px;
}

.quality-center-guidance-copy span {
  color: #475569;
  font-size: 11px;
  line-height: 17px;
}

.quality-center-guidance-actions {
  display: flex;
  gap: 8px;
}

.quality-center-ai-summary,
.quality-center-reports,
.quality-center-check-coverage {
  flex: 0 0 auto;
  padding: 10px 14px;
  border-bottom: 1px solid #eef2f7;
  background: #fff;
}

.quality-center-ai-summary-head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.quality-center-ai-summary-text {
  margin: 6px 0 0;
  padding: 9px 11px;
  border-radius: 6px;
  background: #f8fafc;
  color: #334155;
  font-size: 12px;
  line-height: 20px;
  white-space: pre-wrap;
}

.quality-center-ai-summary-text.is-empty {
  color: #64748b;
}

.quality-center-ai-summary-text.is-unverifiable {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  background: #fffbeb;
  color: #92400e;
}

.quality-center-ai-summary-columns {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
  margin-top: 10px;
  color: #475569;
  font-size: 11px;
  line-height: 19px;
}

.quality-center-ai-summary-columns ul {
  margin: 4px 0 0;
  padding-left: 16px;
}

.quality-center-ai-summary-note {
  display: inline-block;
  margin-top: 8px;
  color: #94a3b8;
  font-size: 10px;
  line-height: 16px;
  cursor: help;
}

.quality-center-report-list {
  display: grid;
  gap: 6px;
}

.quality-center-report-row {
  display: grid;
  grid-template-columns: 28px minmax(0, 1fr) 30px 30px;
  align-items: center;
  gap: 8px;
  padding: 7px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #f8fafc;
}

.quality-center-report-row strong {
  color: #334155;
  font-size: 12px;
}

.quality-center-report-row small {
  display: block;
  color: #94a3b8;
  font-size: 10px;
}

.quality-center-report-icon {
  display: grid;
  place-items: center;
  color: #16a34a;
  font-size: 15px;
}

.quality-center-report-icon.is-html {
  color: #2563eb;
}

.quality-center-check-coverage-row {
  display: grid;
  grid-template-columns: minmax(180px, 1fr) auto minmax(240px, 1.4fr);
  align-items: start;
  gap: 8px 12px;
  padding: 8px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #f8fafc;
}

.quality-center-check-coverage-name strong {
  display: block;
  color: #334155;
  font-size: 12px;
}

.quality-center-check-coverage-name small {
  display: block;
  color: #94a3b8;
  font-size: 10px;
  line-height: 15px;
}

.quality-center-check-coverage-status {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.quality-center-check-coverage-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  color: #64748b;
  font-size: 11px;
  line-height: 17px;
}

.quality-center-check-coverage-row > p {
  grid-column: 1 / -1;
  margin: 0;
  color: #475569;
  font-size: 11px;
  line-height: 18px;
}

.quality-center-findings-dimension {
  width: 116px;
}
</style>
