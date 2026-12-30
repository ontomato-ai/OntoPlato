<template>
  <div class="right-context-body">
    <div
      v-if="!hideTabs && inspectorTabs.length > 1"
      class="inspector-tabs"
    >
      <button
        v-for="tab in inspectorTabs"
        :key="tab.key"
        type="button"
        class="inspector-tab-button"
        :class="{ active: activeTab === tab.key }"
        @click="$emit('update:active-tab', tab.key)"
      >
        <span class="inspector-tab-label">
          {{ tab.label }}
          <span
            v-if="getTabBadge(tab.key)"
            class="tab-badge"
          >
            {{ getTabBadge(tab.key) }}
          </span>
        </span>
        <i class="inspector-tab-indicator" />
      </button>
    </div>
    <div
      ref="inspectorScrollBodyRef"
      class="inspector-scroll-body"
    >
      <div
        v-for="section in safeSections"
        :key="section.title"
        class="inspector-section"
        :class="[`inspector-section-${section.type}`, `drawer-section-${section.type}`, section.className ? `inspector-section-${section.className}` : '']"
      >
        <div class="inspector-section-head">
          <strong>{{ section.title }}</strong>
          <div
            v-if="section.actions?.length"
            class="inspector-section-actions"
            :class="{ 'inspector-section-actions--icon': isIconActionSection(section) }"
          >
            <template
              v-for="action in section.actions"
              :key="action.label"
            >
            <a-tooltip
              v-if="isIconActionSection(section)"
              :title="resolveInspectorActionTooltip(action)"
            >
              <a-button
                class="inspector-action-btn inspector-action-btn--labeled"
                size="small"
                :type="action.type || 'default'"
                :danger="action.danger"
                :aria-label="resolveInspectorActionTooltip(action)"
                @click="$emit('section-action', action)"
              >
                <PlusOutlined
                  v-if="action.key === 'create_datasource' || action.key === 'create_knowledge_asset'"
                  key="action-create"
                />
                <PartitionOutlined
                  v-else-if="action.key === 'recognize_schema'"
                  key="action-recognize-schema"
                />
                <EditOutlined
                  v-else-if="action.key === 'edit_datasource' || action.key === 'edit_knowledge_asset'"
                  key="action-edit"
                />
                <DeleteOutlined
                  v-else-if="action.key === 'delete_datasource' || action.key === 'delete_knowledge_asset'"
                  key="action-delete"
                />
                <SafetyCertificateOutlined
                  v-else-if="action.key === 'assess_quality'"
                  key="action-assess-quality"
                />
                <FileTextOutlined
                  v-else-if="action.key === 'download_source_file'"
                  key="action-download-source-file"
                />
                <SafetyCertificateOutlined
                  v-else-if="action.key === 'model_with_knowledge_asset'"
                  key="action-model-with-knowledge-asset"
                />
                <ToolOutlined
                  v-else-if="action.key === 'resolve_knowledge_conflict'"
                  key="action-resolve-knowledge-conflict"
                />
                <StopOutlined
                  v-else-if="action.key === 'mark_knowledge_asset_status' && action.statusValue === 'deprecated'"
                  key="action-knowledge-deprecate"
                />
                <UndoOutlined
                  v-else-if="action.key === 'mark_knowledge_asset_status'"
                  key="action-knowledge-restore"
                />
                <ApiOutlined
                  v-else-if="action.key === 'test_connection'"
                  key="action-test-connection"
                />
                <ReloadOutlined
                  v-else
                  key="action-fallback"
                />
                <span class="inspector-action-short-label">{{ resolveActionShortLabel(action) }}</span>
              </a-button>
            </a-tooltip>
            <a-button
              v-else
              :class="['inspector-action-btn', resolveInspectorActionClass(action)]"
              size="small"
              :type="action.type || 'default'"
              :danger="action.danger"
              @click="$emit('section-action', action)"
            >
              {{ action.label }}
            </a-button>
            </template>
          </div>
          <a-button
            v-else-if="section.type === 'attribute-list' && (section.createAction || section.rowActions?.length)"
            size="small"
            type="default"
            @click="$emit('row-action', section, section.createAction || section.rowActions[0], { __bulk: true })"
          >
            {{ section.createAction?.label || $t('新增属性') }}
          </a-button>
        </div>

      <OntologyBuildReportCard
        v-if="section.type === 'ontology-build-report'"
        :section="section"
        @section-action="$emit('section-action', $event)"
      />

      <div
        v-else-if="section.type === 'info'"
        class="inspector-info-list"
      >
        <div
          v-for="item in section.items"
          :key="item.label"
          class="inspector-info-item"
          :class="[
            { 'inspector-info-item--wide': item.wide },
            item.className ? `inspector-info-item--${item.className}` : '',
          ]"
        >
          <span>{{ item.label }}</span>
          <div
            v-if="Array.isArray(item.chips) && item.chips.length"
            class="inspector-info-chips"
          >
            <span
              v-for="chip in visibleInfoChips(item)"
              :key="chip"
              class="inspector-info-chip"
            >
              {{ chip }}
            </span>
            <button
              v-if="item.chips.length > infoChipLimit"
              type="button"
              class="inspector-info-chip inspector-info-chip--toggle"
              @click="toggleInfoChips(item)"
            >
              {{ infoChipsExpanded(item) ? $t('收起') : $t('+\u007b0\u007d 更多', [item.chips.length - infoChipLimit]) }}
            </button>
          </div>
          <strong v-else>{{ item.value }}</strong>
        </div>
      </div>

      <div
        v-else-if="section.type === 'relation-summary'"
        class="relation-summary-card"
      >
        <!-- 2026-10-10（用户）：这一块就是「编辑关系弹框内容的结构化呈现」——
             两端对象+关系名、关系描述、关联字段/基数/语义强度、关系数据来源、样本试连结论。
             来源表清单、长句规则说明、技术标识、逐条连接条件与键样本都不再展示（冗余）。 -->
        <div class="relation-flow-line">
          <strong>{{ section.source }}</strong>
          <span>{{ section.predicate }}</span>
          <strong>{{ section.target }}</strong>
        </div>
        <div v-if="section.junction" class="relation-junction">
          <div class="relation-junction-path">
            <span>{{ section.source }}</span><span aria-hidden="true">→</span>
            <strong>{{ $t('关联表') }}：{{ section.junction.schema_name ? `${section.junction.schema_name}.` : '' }}{{ section.junction.table_name }}</strong>
            <span aria-hidden="true">→</span><span>{{ section.target }}</span>
          </div>
          <div v-for="(side, index) in [section.junction.source_conditions, section.junction.target_conditions]" :key="index" class="relation-junction-conditions">
            <strong>{{ index === 0 ? section.source : section.target }}</strong>
            <span v-for="(condition, row) in side || []" :key="row">{{ condition.relationship_field }} = {{ condition.object_attribute }}</span>
          </div>
        </div>
        <p
          v-if="section.description"
          class="relation-description"
        >
          {{ section.description }}
        </p>
        <div
          v-if="section.joinCondition || section.cardinality || section.semanticStrength"
          class="relation-facts"
        >
          <div
            v-if="section.joinCondition"
            class="relation-fact"
          >
            <span>{{ $t('关联字段') }}</span>
            <strong>{{ section.joinCondition }}</strong>
          </div>
          <div
            v-if="section.cardinality"
            class="relation-fact"
          >
            <span>{{ $t('基数') }}</span>
            <strong>{{ section.cardinality }}</strong>
          </div>
          <div
            v-if="section.semanticStrength"
            class="relation-fact"
          >
            <span>{{ $t('语义强度') }}</span>
            <strong>{{ section.semanticStrength }}</strong>
          </div>
        </div>
        <div
          v-if="section.materialization"
          class="relation-materialization"
        >
          <div class="relation-materialization-head">
            <span class="relation-materialization-label">{{ $t('关系数据来源') }}</span>
            <a-tag :color="section.materialization.statusColor">{{ section.materialization.statusLabel }}</a-tag>
          </div>
          <div class="relation-materialization-body">
            <span>{{ section.materialization.modeLabel }}</span>
            <!-- 2026-10-10：驱动侧由系统推导、用户不参与，只回显"数据从哪张表产生"。 -->
            <span v-if="section.materialization.hasDriver"> {{ $t('· 关系数据由\u007b0\u007d产生', [section.materialization.driverTable]) }}
            </span>
          </div>
        </div>
        <div
          v-if="section.materialization?.isSourceBacked"
          class="relation-join-expectations"
        >
          <div class="relation-join-expectations-head">
            <span class="relation-materialization-label">{{ $t('样本试连') }}</span>
          </div>
          <p
            v-if="section.relationFetchHint"
            class="relation-join-fetch-hint"
          >
            {{ section.relationFetchHint }}
          </p>
          <p
            v-else-if="!section.joinExpectations?.length"
            class="relation-join-fetch-hint"
          >
            {{ $t('还没有试连结果：在关系编辑里点「检查连接字段」用受控样本连一次。') }}
          </p>
          <div
            v-for="(item, idx) in section.joinExpectations"
            :key="idx"
            class="relation-join-expectation-item"
          >
            <a-tag :color="item.matchRateColor">{{ item.matchRateLabel }}</a-tag>
            <span
              v-if="!item.hasJoinKeys"
              class="relation-join-fetch-hint"
            > {{ $t('已扫描样本，但该关系字段在样本中没有可用值；这不是扫描了 0 行。') }} </span>
            <span
              v-else-if="!Number(item.matchedRowCount || 0)"
              class="relation-join-fetch-hint"
            > {{ $t('样本里一行都没连上（不代表正式数据也连不上，可以扩大采样或全量核对后再复核）') }} </span>
          </div>
        </div>
      </div>

      <!-- 导入结果体检（2026-10-15）：把「来源 ↔ 归一化 ↔ 落库」三方摆在一起。
           三方差不为零 = 真的不一致，直接标红并给差值与原因；缺依据时明说"无法判断"而不是当作没问题。 -->
      <div
        v-else-if="section.type === 'import-health'"
        class="inspector-import-health"
      >
        <template v-if="section.health">
          <div
            class="inspector-import-health-head"
            :class="section.health.rows_consistent === false ? 'is-risk' : section.health.rows_consistent === true ? 'is-ok' : 'is-unknown'"
          >
            <strong>
              {{ section.health.rows_consistent === false
                ? $t('行数不一致')
                : section.health.rows_consistent === true
                  ? $t('行数一致')
                  : $t('缺少来源依据') }}
            </strong>
            <span v-if="section.health.rows_consistent === false">
              {{ $t('差 \u007b0\u007d 行', [section.health.row_delta]) }}
            </span>
          </div>
          <div class="inspector-import-health-grid">
            <span>
              <em>{{ $t('来源行数') }}</em>
              <strong>{{ section.health.source_rows ?? $t('未记录') }}</strong>
              <i class="inspector-import-health-basis">
                {{ $t('依据：\u007b0\u007d', [importHealthBasisLabel(section.health.source_rows_basis)]) }}
              </i>
            </span>
            <span>
              <em>{{ $t('归一化行数') }}</em>
              <strong>{{ section.health.normalized_rows ?? $t('未记录') }}</strong>
            </span>
            <span>
              <em>{{ $t('实际落库行数') }}</em>
              <strong>{{ section.health.persisted_rows }}</strong>
            </span>
            <span>
              <em>{{ $t('被排除行数') }}</em>
              <strong>{{ section.health.excluded_rows }}</strong>
            </span>
          </div>
          <ul
            v-if="section.health.issues?.length"
            class="inspector-import-health-issues"
            :class="{ 'is-risk': section.health.rows_consistent === false }"
          >
            <li
              v-for="issue in section.health.issues"
              :key="issue.code"
            > {{ issue.message }} </li>
          </ul>
          <p
            v-else
            class="inspector-note"
          > {{ $t('来源、归一化与落库三方一致，且表/字段中文名与业务键齐备。') }} </p>
        </template>
        <p
          v-else
          class="inspector-note"
        > {{ $t('该数据来源没有导入体检信息（关系型/在线源只存结构与受控采样，不做全量行对账）。') }} </p>
      </div>

      <div
        v-else-if="section.type === 'stats'"
        class="inspector-stat-strip"
      >
        <div
          v-for="item in section.items"
          :key="item.label"
          class="inspector-stat-item"
          :class="{ 'inspector-stat-item--wide': item.wide }"
        >
          <strong>{{ item.value }}</strong>
          <span>{{ item.label }}</span>
        </div>
      </div>

      <div
        v-else-if="section.type === 'quality-report'"
        class="quality-report-card"
      >
        <div class="quality-report-overview">
          <div class="quality-score-card">
            <span>{{ $t('质量评分') }}</span>
            <strong>{{ section.hasReport && section.score !== null ? $t('\u007b0\u007d分', [section.score]) : $t('待评估') }}</strong>
            <em>{{ section.levelLabel }}</em>
          </div>
          <div class="quality-radar-chart">
            <svg
              viewBox="0 0 180 180"
              role="img"
              :aria-label="$t('数据来源六维质量雷达图')"
            >
              <g class="quality-radar-grid">
                <polygon
                  v-for="level in [20, 40, 60, 80, 100]"
                  :key="level"
                  :points="qualityRadarPolygon(section.dimensions, level)"
                />
                <line
                  v-for="point in qualityRadarAxisPoints(section.dimensions)"
                  :key="`${point.label}-axis`"
                  x1="90"
                  y1="90"
                  :x2="point.x"
                  :y2="point.y"
                />
              </g>
              <polygon
                class="quality-radar-area"
                :points="qualityRadarPolygon(section.dimensions)"
              />
              <circle
                v-for="point in qualityRadarValuePoints(section.dimensions)"
                :key="`${point.label}-point`"
                :cx="point.x"
                :cy="point.y"
                r="3"
              />
              <text
                v-for="point in qualityRadarLabelPoints(section.dimensions)"
                :key="`${point.label}-label`"
                :x="point.x"
                :y="point.y"
                text-anchor="middle"
              >
                {{ point.label }}
              </text>
            </svg>
          </div>
        </div>
        <div
          v-if="section.dimensions?.length"
          class="quality-dimension-list"
        >
          <div
            v-for="dimension in section.dimensions"
            :key="dimension.key || dimension.label"
            class="quality-dimension-row"
          >
            <span>{{ dimension.label }}</span>
            <i><b :style="{ width: dimension.evaluated === false ? '0%' : `${normalizeQualityScore(dimension.score)}%` }" /></i>
            <strong>{{ dimension.evaluated === false ? $t('待评估') : $t('\u007b0\u007d分', [normalizeQualityScore(dimension.score)]) }}</strong>
          </div>
        </div>
        <div class="quality-report-facts">
          <a-tooltip :title="$t('本次质量评估的最终结论：是否已通过、是否存在阻断问题')">
            <span>{{ $t('质量状态 \u007b0\u007d', [qualityStatusLabel(section.qualityStatus)]) }}</span>
          </a-tooltip>
          <a-tooltip :title="$t('扫描范围：全量扫描的结论可计分；抽样或代理依据不计入综合分')">
            <span>{{ $t('扫描范围 \u007b0\u007d', [qualityCoverageLabel(section.scanCoverage)]) }}</span>
          </a-tooltip>
          <a-tooltip :title="$t('本次运行定位到的全部问题数，点击跳到问题明细')">
            <span
              class="quality-report-fact-link"
              role="button"
              tabindex="0"
              @click="$emit('update:active-tab', 'issues')"
              @keydown.enter="$emit('update:active-tab', 'issues')"
            > {{ $t('问题 \u007b0\u007d 项', [section.issueCount || 0]) }} </span>
          </a-tooltip>
          <a-tooltip :title="$t('会阻断后续治理流程（本体完成、发布检查）的问题数')">
            <span>{{ $t('阻塞 \u007b0\u007d 项', [section.blockingCount || 0]) }}</span>
          </a-tooltip>
          <a-tooltip :title="$t('报告最近一次生成的时间')">
            <span>{{ $t('更新时间 \u007b0\u007d', [formatQualityTime(section.completedAt)]) }}</span>
          </a-tooltip>
        </div>
        <div
          v-if="section.artifacts?.length"
          class="quality-report-files"
          role="list"
          :aria-label="$t('质量评估报告文件')"
        >
          <div class="quality-report-files-head">
            <strong>{{ $t('报告文件') }}</strong>
            <span>{{ $t('\u007b0\u007d 份', [section.artifacts.length]) }}</span>
          </div>
          <div
            v-for="artifact in section.artifacts"
            :key="artifact.artifact_id || artifact.file_name || artifact.title"
            class="quality-report-file"
            role="listitem"
          >
            <span
              class="quality-report-file-icon"
              :class="`quality-report-file-icon--${qualityArtifactKind(artifact)}`"
              aria-hidden="true"
            >
              <FileExcelOutlined v-if="artifact.artifact_type === 'quality_report_xlsx' || qualityArtifactKind(artifact) === 'excel'" />
              <Html5Outlined v-else-if="artifact.artifact_type === 'quality_report_html' || qualityArtifactKind(artifact) === 'html'" />
              <FileTextOutlined v-else />
            </span>
            <div class="quality-report-file-info">
              <a-tooltip :title="artifact.file_name || artifact.title" placement="top">
                <strong>{{ artifact.title }}</strong>
              </a-tooltip>
              <span>{{ qualityArtifactFormat(artifact) }}<template v-if="artifact.file_name"> · {{ artifact.file_name }}</template></span>
            </div>
            <div class="quality-report-file-actions">
              <a-tooltip v-if="artifact.preview_url || artifact.download_url" :title="$t('预览报告')">
                <a-button
                  type="text"
                  size="small"
                  :aria-label="$t('预览报告')"
                  @click="previewQualityArtifact(artifact)"
                >
                  <EyeOutlined />
                </a-button>
              </a-tooltip>
              <a-tooltip v-if="artifact.download_url" :title="$t('下载报告')">
                <a-button
                  type="text"
                  size="small"
                  :aria-label="$t('下载报告')"
                  @click="downloadQualityArtifact(artifact)"
                >
                  <DownloadOutlined />
                </a-button>
              </a-tooltip>
            </div>
          </div>
        </div>
        <p
          v-if="!section.hasReport"
          class="inspector-note"
        >
          {{ section.message }}
        </p>
      </div>

      <WorkbenchAttributeList
        v-else-if="section.type === 'attribute-list'"
        :rows="section.rows"
        @row-action="(action, row) => $emit('row-action', section, action, row)"
        @source-field-click="payload => $emit('source-field-click', section, payload)"
      />

      <div
        v-else-if="section.type === 'governance-todos'"
        class="governance-todos-card"
      >
        <div class="governance-todos-list">
          <div
            v-for="row in section.rows"
            :key="row.todoKey || row.title"
            class="governance-todos-row"
          >
            <span
              class="governance-todos-tag"
              :class="{ 'is-blocking': row.blocking }"
            >
              {{ row.blocking ? $t('阻断') : $t('提示') }}
            </span>
            <div class="governance-todos-body">
              <strong>{{ row.title }}</strong>
              <p v-if="row.detail">{{ row.detail }}</p>
              <p v-if="row.suggestion" class="governance-todos-suggestion">
                {{ row.suggestion }}
              </p>
            </div>
          </div>
        </div>
      </div>

      <WorkbenchOntologyCapabilities
        v-else-if="section.type === 'capability-list'"
        :rows="section.rows"
        :project-id="section.projectId"
        :ontology-id="section.ontologyId"
        :object-name="section.objectName"
        :editable="section.editable"
        @changed="payload => $emit('capability-changed', payload)"
      />

      <WorkbenchSourceFieldList
        v-else-if="section.type === 'source-field-list'"
        :rows="section.rows"
      />

      <WorkbenchFieldModelingAdvice
        v-else-if="section.type === 'field-modeling-advice'"
        :mode="section.mode"
        :state="section.state"
        :locator="section.locator"
        @action="action => $emit('section-action', action)"
      />

      <WorkbenchSourceQualitySummary
        v-else-if="section.type === 'source-quality-summary'"
        :rows="section.rows"
      />

      <div
        v-else-if="section.type === 'source-quality-list'"
        class="source-quality-list"
        :class="`source-quality-list--${section.tone || 'issue'}`"
      >
        <div
          v-for="(row, index) in section.rows"
          :key="row.key || row.name || index"
          class="source-quality-list-row"
        >
          <div class="source-quality-list-index">
            {{ index + 1 }}
          </div>
          <div class="source-quality-list-main">
            <div class="source-quality-list-head">
              <strong>{{ row.name || (section.tone === 'recommendation' ? $t('建议') : $t('问题')) }}</strong>
              <span>{{ row.type || (section.tone === 'recommendation' ? $t('质量改进') : $t('质量问题')) }}</span>
              <em>{{ row.status || '-' }}</em>
            </div>
            <p v-if="row.alias && row.alias !== '-'">
              {{ row.alias }}
            </p>
            <p v-else-if="row.description && row.description !== '-'">
              {{ row.description }}
            </p>
            <div
              v-if="row.target || row.scopeText"
              class="source-quality-list-meta"
            >
              <span v-if="row.target">{{ row.target }}</span>
              <span v-if="row.scopeText">{{ row.scopeText }}</span>
            </div>
            <div
              v-if="row.affectedCount || row.affectedRowCount || row.sampleValues?.length"
              class="source-quality-list-impact"
            >
              <span v-if="row.affectedCount">{{ $t('影响身份数：\u007b0\u007d', [row.affectedCount]) }}</span>
              <span v-if="row.affectedRowCount">{{ $t('影响行数：\u007b0\u007d', [row.affectedRowCount]) }}</span>
              <span v-if="row.sampleValues?.length">{{ $t('样例值：\u007b0\u007d', [row.sampleValues.join('、')]) }}</span>
            </div>
            <div
              v-if="row.resolutionOptions?.length"
              class="source-quality-list-options"
            >
              <strong>{{ $t('可选处理方式') }}</strong>
              <span
                v-for="(option, optionIndex) in row.resolutionOptions"
                :key="option.action || option.label || optionIndex"
              >
                {{ option.label }}<template v-if="option.description">：{{ option.description }}</template>
              </span>
            </div>
            <div class="source-quality-list-actions">
              <a-button type="link" size="small" @click="$emit('row-action', section, { key: 'quality-locate' }, row)">{{ $t('定位') }}</a-button>
              <a-button type="link" size="small" @click="$emit('row-action', section, { key: 'quality-preview' }, row)">{{ $t('数据预览') }}</a-button>
              <a-button type="link" size="small" @click="$emit('row-action', section, { key: 'quality-exclude' }, row)">{{ $t('不参与建模') }}</a-button>
              <a-button type="link" size="small" @click="$emit('row-action', section, { key: 'quality-ai' }, row)">{{ $t('AI 处理') }}</a-button>
              <template v-if="row.findingId">
                <a-button type="link" size="small" @click="$emit('row-action', section, { key: 'quality-mark', status: 'acknowledged' }, row)">{{ $t('标记已处理') }}</a-button>
                <a-button type="link" size="small" @click="$emit('row-action', section, { key: 'quality-mark', status: 'ignored' }, row)">{{ $t('忽略') }}</a-button>
              </template>
            </div>
          </div>
        </div>
        <p
          v-if="!section.rows?.length"
          class="inspector-note"
        >
          {{ section.emptyText || $t('暂无内容') }}
        </p>
      </div>

      <WorkbenchKnowledgeFlowDiagram
        v-else-if="section.type === 'knowledge-flow-diagram'"
        :nodes="section.nodes"
        :edges="section.edges"
        :participants="section.participants"
      />

      <WorkbenchKnowledgeRelationDiagram
        v-else-if="section.type === 'knowledge-relation-diagram'"
        :subject="section.subject"
        :subject-id="section.subjectId"
        :predicate="section.predicate"
        :target="section.target"
        :target-id="section.targetId"
        :relation-type="section.relationType"
        :summary="section.summary"
      />

      <WorkbenchMappingFlow
        v-else-if="section.type === 'mapping-flow'"
        :rows="section.rows"
        :object-name="section.objectName"
        @delete-mapping="row => $emit('row-action', section, { key: 'delete-mapping', label: $t('删除映射') }, row)"
      />

      <WorkbenchEvidenceCards
        v-else-if="section.type === 'evidence-card-list'"
        :rows="section.rows"
      />

      <div
        v-else-if="section.type === 'knowledge-reference-card-list'"
        class="knowledge-reference-card-list"
      >
        <article
          v-for="row in section.rows"
          :key="row.id || row.target"
          class="knowledge-reference-card"
          :class="[`knowledge-reference-card--${resolveKnowledgeReferenceTone(row)}`, { 'knowledge-reference-card--compact': row.compact }]"
        >
          <header
            v-if="row.type || row.status"
            :class="{ 'knowledge-reference-card-header--status-only': !row.type }"
          >
            <span v-if="row.type">{{ row.type }}</span>
            <em>{{ row.status }}</em>
          </header>
          <strong class="knowledge-reference-card-target">{{ row.title || row.target }}</strong>
          <div class="knowledge-reference-card-meta">
            <span>{{ row.meta || row.role }}</span>
            <span v-if="!row.meta && row.confidence && row.confidence !== '-'">{{ row.confidence }}</span>
          </div>
          <p class="knowledge-reference-card-reason">
            {{ row.reason }}
          </p>
          <button
            v-if="row.action"
            type="button"
            class="knowledge-reference-card-action"
            @click="$emit('section-action', row.action)"
          >
            {{ row.action.label || $t('打开本体目标') }}
          </button>
        </article>
        <p
          v-if="!section.rows?.length"
          class="inspector-note"
        > {{ $t('当前知识尚未被本体引用。AI 建模或页面编辑形成引用后，会在这里显示对应的对象、属性、关系或规则。') }} </p>
      </div>

      <ul
        v-else-if="section.type === 'knowledge-reference-list'"
        class="inspector-plain-list"
      >
        <li
          v-for="row in section.rows"
          :key="row.id || row.name"
        >
          <div class="inspector-plain-list-head">
            <strong>{{ row.name }}</strong>
            <span v-if="row.meta">{{ row.meta }}</span>
          </div>
          <p v-if="row.description">{{ row.description }}</p>
        </li>
      </ul>

      <div
        v-else-if="section.type === 'business-question-overview'"
        class="business-question-overview"
      >
        <p class="business-question-text">
          {{ section.question }}
        </p>
        <div class="business-question-state-row">
          <span
            class="business-question-state"
            :class="`tone-${section.tone || 'neutral'}`"
          >
            {{ section.supportStatus }}
          </span>
          <span
            v-if="section.priorityLabel"
            class="business-question-priority"
          >
            {{ section.priorityLabel }}
          </span>
        </div>
      </div>

      <div
        v-else-if="section.type === 'business-question-assessment'"
        class="business-question-assessment"
        :class="`tone-${section.tone || 'neutral'}`"
      >
        <div class="business-question-assessment-head">
          <strong>{{ section.headline }}</strong>
          <span>{{ section.supportStatus }}</span>
        </div>
        <p class="business-question-assessment-summary">
          {{ section.summaryText }}
        </p>
      </div>

      <BusinessQuestionEvidenceChain
        v-else-if="section.type === 'business-question-evidence-chain'"
        :key="(section.nodes || []).map(node => node.id).join('|') || 'empty'"
        :nodes="section.nodes"
        :edges="section.edges"
        :summary="section.summary"
        :empty-text="section.emptyText"
      />

      <div
        v-else-if="section.type === 'business-question-meta'"
        class="business-question-meta-grid"
      >
        <div
          v-for="item in section.metadata || []"
          :key="item.label"
          class="business-question-meta-item"
          :class="{ 'business-question-meta-item--wide': item.wide }"
        >
          <span>{{ item.label }}</span>
          <strong>{{ item.value }}</strong>
        </div>
      </div>

      <div
        v-else-if="section.type === 'knowledge-question-support'"
        class="knowledge-question-support"
      >
        <div class="knowledge-question-status">
          <span>{{ $t('当前支持情况') }}</span>
          <div>
            <em v-if="section.priorityLabel">{{ section.priorityLabel }}</em>
            <strong>{{ section.supportStatus }}</strong>
          </div>
        </div>
        <p>{{ section.question }}</p>
        <div
          v-if="!section.hideMeta"
          class="knowledge-question-meta"
        >
          <span>{{ $t('目标：\u007b0\u007d', [section.goal]) }}</span>
          <span>{{ $t('输出：\u007b0\u007d', [section.expectedAnswer]) }}</span>
          <span>{{ $t('所需语义 \u007b0\u007d 项', [section.requirementRows?.length || 0]) }}</span>
          <span>{{ $t('缺口 \u007b0\u007d 项', [section.gapRows?.length || 0]) }}</span>
        </div>
      </div>

      <WorkbenchSectionTable
        v-else-if="section.type === 'table'"
        variant="inspector"
        :rows="section.rows"
        :columns="section.columns"
        :row-actions="section.rowActions"
        @row-action="(action, row) => $emit('row-action', section, action, row)"
      />

      <WorkbenchInspectorHistory
        v-else-if="section.type === 'history'"
        :rows="section.rows"
      />

      <p
        v-else-if="section.text"
        class="inspector-note"
      >
        {{ section.text }}
      </p>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { nextTick, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import {
  ApiOutlined,
  DownloadOutlined,
  DeleteOutlined,
  EditOutlined,
  EyeOutlined,
  FileExcelOutlined,
  FileTextOutlined,
  Html5Outlined,
  PartitionOutlined,
  PlusOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
  StopOutlined,
  ToolOutlined,
  UndoOutlined,
} from '@ant-design/icons-vue'
import { useArtifactPreviewStore } from '@/stores/artifact-preview.js'
import { downloadProtectedFile } from '@/utils/protectedDownload'
import {
  resolveArtifactFormatLabel,
  resolveArtifactPreviewKind,
} from '@/utils/artifactPreview.js'
import WorkbenchAttributeList from './WorkbenchAttributeList.vue'
import BusinessQuestionEvidenceChain from './BusinessQuestionEvidenceChain.vue'
import WorkbenchOntologyCapabilities from './WorkbenchOntologyCapabilities.vue'
import WorkbenchEvidenceCards from './WorkbenchEvidenceCards.vue'
import WorkbenchInspectorHistory from './WorkbenchInspectorHistory.vue'
import WorkbenchKnowledgeFlowDiagram from './WorkbenchKnowledgeFlowDiagram.vue'
import WorkbenchKnowledgeRelationDiagram from './WorkbenchKnowledgeRelationDiagram.vue'
import WorkbenchMappingFlow from './WorkbenchMappingFlow.vue'
import WorkbenchSectionTable from './WorkbenchSectionTable.vue'
import WorkbenchSourceFieldList from './WorkbenchSourceFieldList.vue'
import WorkbenchFieldModelingAdvice from './WorkbenchFieldModelingAdvice.vue'
import WorkbenchSourceQualitySummary from './WorkbenchSourceQualitySummary.vue'
import OntologyBuildReportCard from './OntologyBuildReportCard.vue'
import { resolveActionShortLabel } from './datasourceActionRegistry'
import { t } from '@/i18n'

const props = defineProps({
  inspectorTabs: {
    type: Array,
    default: () => [],
  },
  activeTab: {
    type: String,
    required: true,
  },
  selectedNode: {
    type: Object,
    default: () => ({}),
  },
  hideTabs: { type: Boolean, default: false },
  sections: {
    type: Array,
    default: () => [],
  },
  getTabBadge: {
    type: Function,
    required: true,
  },
  resolveActionTooltip: {
    type: Function,
    required: true,
  },
})

defineEmits([
  'update:active-tab',
  'section-action',
  'row-action',
  'source-field-click',
  'capability-changed',
])

const safeSections = computed(() => props.sections.filter(section => section && typeof section === 'object' && section.title))
const artifactPreviewStore = useArtifactPreviewStore()
const inspectorScrollBodyRef = ref(null)
const selectedNodeIdentity = computed(() => (
  props.selectedNode?.key
  || props.selectedNode?.questionId
  || props.selectedNode?.payload?.question_id
  || props.selectedNode?.id
  || props.selectedNode?.title
  || ''
))

// 详情信息里的 chip 列表（如"检测到的 Sheet"）：默认只显示前若干个，其余折叠
const infoChipLimit = 8
const expandedInfoChips = ref(new Set())

function infoChipsExpanded(item = {}) {
  return expandedInfoChips.value.has(String(item?.label || ''))
}

function visibleInfoChips(item = {}) {
  const chips = Array.isArray(item?.chips) ? item.chips : []
  return infoChipsExpanded(item) ? chips : chips.slice(0, infoChipLimit)
}

function toggleInfoChips(item = {}) {
  const key = String(item?.label || '')
  const next = new Set(expandedInfoChips.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  expandedInfoChips.value = next
}

watch(selectedNodeIdentity, async () => {
  expandedInfoChips.value = new Set()
  await nextTick()
  if (inspectorScrollBodyRef.value) inspectorScrollBodyRef.value.scrollTop = 0
}, { immediate: true })

function isIconActionSection(section = {}) {
  if (section.variant === 'icon') return true
  if (section.title === '知识资产操作') {
    return (section.actions || []).every(action => [
      'create_knowledge_asset',
      'edit_knowledge_asset',
      'delete_knowledge_asset',
    ].includes(action.key))
  }
  return section.title === '数据来源操作'
}

function resolveInspectorActionTooltip(action = {}) {
  const knowledgeTips = {
    create_knowledge_asset: action.label || t('新增知识资产'),
    edit_knowledge_asset: t('编辑知识资产'),
    delete_knowledge_asset: t('删除知识资产'),
    // 状态是决定：「已采纳」由平台按本体落点判定，人工只能标记废弃或恢复候选
    mark_knowledge_asset_status: action.label || t('调整知识状态'),
    model_with_knowledge_asset: t('让 AI 基于此资产建模'),
    resolve_knowledge_conflict: t('处理冲突'),
  }
  return knowledgeTips[action.key] || props.resolveActionTooltip(action)
}

function resolveInspectorActionClass(action = {}) {
  return action.variant === 'validation' ? 'inspector-action-btn--validation' : ''
}

function resolveKnowledgeReferenceTone(row = {}) {
  const status = String(row.status || '').toLowerCase()
  if (status.includes('冲突') || status.includes('conflict')) return 'danger'
  if (status.includes('仅源结构') || status.includes('schema')) return 'source'
  if (status.includes('已引用')) return 'success'
  return 'neutral'
}

// 导入体检：来源行数是从哪儿取的——依据不同可信度不同，必须让用户看见（2026-10-15）。
function importHealthBasisLabel(basis = '') {
  const key = String(basis || '').trim()
  if (!key || key === 'unknown') return t('无来源依据')
  if (key.startsWith('normalization_verification')) return t('归一化校验')
  if (key.startsWith('import_report')) return t('导入报告')
  if (key.startsWith('admission_scan')) return t('准入扫描')
  return key
}

function normalizeQualityScore(value) {
  const numeric = Number(value)
  if (!Number.isFinite(numeric)) return 0
  return Math.max(0, Math.min(100, Math.round(numeric)))
}

function qualityRadarDimensions(dimensions = []) {
  const rows = Array.isArray(dimensions) && dimensions.length
    ? dimensions
    : [
        { key: 'completeness', label: t('完整性'), score: 0 },
        { key: 'uniqueness', label: t('唯一性'), score: 0 },
        { key: 'validity', label: t('有效性'), score: 0 },
        { key: 'consistency', label: t('一致性'), score: 0 },
        { key: 'accuracy', label: t('准确性'), score: 0 },
        { key: 'identifiability', label: t('可识别性'), score: 0 },
      ]
  return rows.slice(0, 6)
}

function qualityRadarPoint(index, total, score = 100, radius = 66) {
  const angle = (-90 + (360 / Math.max(total, 1)) * index) * Math.PI / 180
  const distance = radius * (normalizeQualityScore(score) / 100)
  return {
    x: Number((90 + Math.cos(angle) * distance).toFixed(2)),
    y: Number((90 + Math.sin(angle) * distance).toFixed(2)),
  }
}

function qualityRadarPolygon(dimensions = [], fixedScore = null) {
  const rows = qualityRadarDimensions(dimensions)
  return rows.map((dimension, index) => {
    const point = qualityRadarPoint(index, rows.length, fixedScore ?? dimension.score)
    return `${point.x},${point.y}`
  }).join(' ')
}

function qualityRadarValuePoints(dimensions = []) {
  const rows = qualityRadarDimensions(dimensions)
  return rows.map((dimension, index) => ({
    ...qualityRadarPoint(index, rows.length, dimension.score),
    label: dimension.label,
  }))
}

function qualityRadarAxisPoints(dimensions = []) {
  const rows = qualityRadarDimensions(dimensions)
  return rows.map((dimension, index) => ({
    ...qualityRadarPoint(index, rows.length, 100),
    label: dimension.label,
  }))
}

function qualityRadarLabelPoints(dimensions = []) {
  const rows = qualityRadarDimensions(dimensions)
  return rows.map((dimension, index) => ({
    ...qualityRadarPoint(index, rows.length, 100, 78),
    label: dimension.label,
  }))
}

function formatQualityTime(value) {
  if (!value) return '-'
  return String(value).replace('T', ' ').slice(0, 16)
}

function qualityStatusLabel(value) {
  const labels = {
    assessed: t('已评估'),
    partial: t('部分完成'),
    needs_review: t('待复核'),
    blocked: t('已阻断'),
    stale: t('已过期'),
    failed: t('执行失败'),
    unassessed: t('未评估'),
  }
  return labels[String(value || '').toLowerCase()] || t('待确认')
}

function qualityCoverageLabel(value) {
  if (typeof value === 'string') return value
  const coverage = value && typeof value === 'object' ? value : {}
  const scanScope = coverage.scan_scope || coverage.scanScope || ''
  const scanned = coverage.scanned_tables ?? coverage.scannedTables
  const registered = coverage.registered_tables ?? coverage.registeredTables
  if (scanned !== undefined && registered !== undefined) return t('{0}/{1} 张表', [scanned, registered])
  const labels = { full: t('全量'), sample: t('抽样'), partial: t('部分'), unknown: t('未知') }
  return labels[String(scanScope).toLowerCase()] || t('未知')
}

function qualityArtifactKind(artifact = {}) {
  return resolveArtifactPreviewKind(artifact)
}

function qualityArtifactFormat(artifact = {}) {
  return resolveArtifactFormatLabel(artifact)
}

function previewQualityArtifact(artifact = {}) {
  artifactPreviewStore.openArtifact(artifact)
}

async function downloadQualityArtifact(artifact = {}) {
  try {
    await downloadProtectedFile(artifact, artifact.file_name || artifact.title || t('质量评估报告'))
  } catch (error) {
    message.error(error?.message || t('质量评估报告下载失败'))
  }
}
</script>

<style scoped>
.right-context-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 10px 12px 0;
  overflow: hidden;
  background: linear-gradient(180deg, #fbfdff 0%, #f8fafc 100%);
}

.inspector-scroll-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-bottom: 12px;
  overflow: auto;
}

.inspector-tabs {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 3px;
  border: 1px solid #e5e7eb;
  border-radius: 10px;
  background: #fff;
  box-shadow: 0 1px 2px rgba(15, 23, 42, .04);
}

.inspector-tabs button {
  position: relative;
  flex: 1;
  min-width: 0;
  height: 28px;
  display: block;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: #64748b;
  cursor: pointer;
  font-size: 12px;
  font-weight: 600;
  line-height: 28px;
  text-align: center;
  transition: background .16s ease, color .16s ease, box-shadow .16s ease;
}

.inspector-tabs button.active,
.inspector-tabs button:hover {
  background: #eef2ff;
  color: #4f46e5;
  box-shadow: none;
}

.inspector-tab-indicator {
  position: absolute;
  left: 50%;
  bottom: 3px;
  width: 14px;
  height: 2px;
  border-radius: 999px;
  background: transparent;
  transform: translateX(-50%);
  transition: width .16s ease, background .16s ease;
}

.inspector-tabs button.active .inspector-tab-indicator {
  width: 18px;
  background: #4f46e5;
}

/* 徽标挂在「变更」「问题」等文字本身的右上方，而不是整个按钮的右上角 */
.inspector-tab-label {
  position: relative;
  display: inline-block;
  line-height: inherit;
}

.tab-badge {
  position: absolute;
  top: -6px;
  left: 100%;
  margin-left: 2px;
  min-width: 16px;
  height: 16px;
  padding: 0 5px;
  border-radius: 999px;
  background: #fee2e2;
  color: #b91c1c;
  font-size: 10px;
  font-weight: 700;
  line-height: 16px;
  text-align: center;
  white-space: nowrap;
}

.inspector-section {
  flex: 0 0 auto;
  padding: 10px 10px 12px;
  border: 1px solid #e5e7eb;
  border-radius: 10px;
  background: #fff;
  box-shadow: 0 1px 2px rgba(15, 23, 42, .04);
}

.inspector-section-relation-group-table {
  flex: 1 1 auto;
  min-height: 360px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.inspector-section-relation-group-table :deep(.inspector-table-wrap) {
  flex: 1 1 auto;
  min-height: 0;
  margin-top: 8px;
}

.inspector-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.inspector-section-head strong {
  min-width: 0;
  color: #0f172a;
  font-size: 13px;
  font-weight: 700;
  line-height: 20px;
}

.inspector-section-actions {
  display: flex;
  flex: none;
  align-items: center;
  gap: 6px;
}

.inspector-section-actions--icon {
  gap: 6px;
}

/* 图标动作按钮：竖排「图标 + 2-4 字短标签」，功能名直接可见，无需悬停 */
.inspector-section-actions--icon .inspector-action-btn.ant-btn-sm {
  flex: 0 0 auto;
  width: auto;
  min-width: 46px;
  height: 42px;
  min-height: 42px;
  padding: 4px 6px;
  border-radius: 7px;
  flex-direction: column;
  gap: 2px;
  line-height: 1;
}

.inspector-action-short-label {
  max-width: 52px;
  overflow: hidden;
  color: inherit;
  font-size: 11px;
  font-weight: 400;
  line-height: 14px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.inspector-action-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.inspector-action-btn.ant-btn-sm {
  width: 30px;
  height: 30px;
  padding: 0;
}

.inspector-section-actions:not(.inspector-section-actions--icon) .inspector-action-btn.ant-btn-sm {
  width: auto;
  min-width: 0;
  max-width: 160px;
  height: 28px;
  padding: 0 10px;
  white-space: nowrap;
  line-height: 14px;
}

.inspector-action-btn :deep(.anticon) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 14px;
  line-height: 1;
}

.inspector-section-actions--icon .inspector-action-btn :deep(.anticon svg) {
  width: 14px;
  height: 14px;
}

.inspector-section-knowledge-question-support .inspector-section-actions {
  align-self: flex-start;
}

.inspector-section-knowledge-question-support .inspector-section-head {
  margin-bottom: 8px;
}

.inspector-action-btn--validation.ant-btn-sm {
  width: auto;
  min-width: 72px;
  height: 26px;
  padding: 0 10px;
  border-radius: 7px;
  font-size: 12px;
  font-weight: 600;
  box-shadow: none;
}

.inspector-info-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 10px;
  margin-top: 6px;
}

.inspector-info-item {
  min-width: 0;
  display: grid;
  grid-template-columns: 72px minmax(0, 1fr);
  gap: 6px;
  align-items: baseline;
  min-height: 22px;
}

.inspector-info-item--wide {
  grid-column: 1 / -1;
  grid-template-columns: 72px minmax(0, 1fr);
  align-items: start;
}

.inspector-info-item span {
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.inspector-info-item strong {
  min-width: 0;
  overflow: visible;
  color: #0f172a;
  font-size: 12px;
  font-weight: 600;
  line-height: 18px;
  overflow-wrap: anywhere;
  word-break: break-word;
  white-space: normal;
}

.inspector-info-item--wide strong {
  overflow: visible;
  white-space: normal;
  overflow-wrap: anywhere;
}

.inspector-info-chips {
  min-width: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  padding-top: 1px;
}

.inspector-info-chip {
  max-width: 100%;
  padding: 1px 8px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 11px;
  line-height: 17px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.inspector-info-chip--toggle {
  border: 1px dashed #cbd5e1;
  background: transparent;
  color: #4f46e5;
  cursor: pointer;
  font-weight: 600;
}

.inspector-info-chip--toggle:hover {
  background: #eef2ff;
}

.inspector-section-analytics-semantic-detail .inspector-info-list {
  grid-template-columns: 1fr;
  gap: 10px;
}

.inspector-section-analytics-semantic-detail .inspector-info-item {
  grid-template-columns: 64px minmax(0, 1fr);
  gap: 10px;
  padding: 8px 0;
  border-bottom: 1px solid #eef2f7;
}

.inspector-section-analytics-semantic-detail .inspector-info-item:last-child {
  border-bottom: 0;
}

.inspector-section-analytics-semantic-detail .inspector-info-item span {
  color: #64748b;
  font-size: 12px;
  line-height: 22px;
}

.inspector-section-analytics-semantic-detail .inspector-info-item strong {
  color: #111827;
  font-size: 13px;
  font-weight: 500;
  line-height: 22px;
}

.inspector-section-analytics-semantic-detail .inspector-info-item--analytics-semantic-name {
  align-items: start;
}

.inspector-section-analytics-semantic-detail .inspector-info-item--analytics-semantic-name strong {
  font-size: 16px;
  font-weight: 700;
  line-height: 24px;
}

.inspector-section-analytics-semantic-detail .inspector-info-item--analytics-semantic-main-text strong {
  font-size: 14px;
  line-height: 24px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.inspector-section-analytics-semantic-relation-note {
  border-color: #e0e7ff;
  background: #fbfcff;
}

.inspector-section-analytics-semantic-relations :deep(.inspector-table-wrap) {
  max-height: 220px;
  border-radius: 8px;
}

.inspector-section-analytics-semantic-relations :deep(td) {
  color: #334155;
  font-size: 12px;
  line-height: 1.6;
  white-space: normal;
  vertical-align: top;
}

.inspector-section-analytics-semantic-relations :deep(td:nth-child(1)) {
  color: #4f46e5;
  font-weight: 700;
  white-space: nowrap;
}

.relation-summary-card {
  display: grid;
  gap: 10px;
  margin-top: 8px;
}

.relation-junction { margin: 10px 0; padding: 10px; background: #f5f7fa; border-radius: 6px; overflow-wrap: anywhere; }
.relation-junction-path { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.relation-junction-path strong { border: 1px solid #cbd5e1; padding: 3px 6px; border-radius: 3px; }
.relation-junction-conditions { display: flex; flex-wrap: wrap; gap: 5px 12px; margin-top: 6px; font-size: 12px; }
.relation-flow-line {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  gap: 8px;
  align-items: center;
  padding: 9px 10px;
  border: 1px solid #e0e7ff;
  border-radius: 8px;
  background: #f8fbff;
}

.relation-flow-line strong {
  min-width: 0;
  overflow: hidden;
  color: #0f172a;
  font-size: 13px;
  font-weight: 700;
  line-height: 18px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.relation-flow-line strong:last-child {
  text-align: right;
}

.relation-flow-line span {
  max-width: 92px;
  padding: 2px 8px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 12px;
  font-weight: 700;
  line-height: 18px;
  white-space: nowrap;
}

.relation-description {
  margin: 0;
  color: #334155;
  font-size: 12px;
  line-height: 1.65;
}

/* ── 关系事实（关联字段 / 基数 / 语义强度）：标签在上、值在下的小卡片，与编辑弹框字段一一对应 ── */
.relation-facts {
  display: grid;
  gap: 8px;
}

.relation-fact {
  display: grid;
  gap: 2px;
  padding: 6px 8px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #f8fafc;
}

.relation-fact span {
  color: #94a3b8;
  font-size: 11px;
  line-height: 16px;
}

.relation-fact strong {
  min-width: 0;
  color: #334155;
  font-size: 12px;
  font-weight: 600;
  line-height: 18px;
  overflow-wrap: anywhere;
}

.relation-materialization,
.relation-join-expectations {
  display: grid;
  gap: 6px;
  padding: 8px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}

.relation-materialization-head,
.relation-join-expectations-head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.relation-materialization-label {
  color: #475569;
  font-size: 12px;
  font-weight: 700;
}

.relation-materialization-body {
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
  overflow-wrap: anywhere;
}

.relation-join-expectation-item {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  padding-top: 6px;
  border-top: 1px dashed #e2e8f0;
}

/* 样本试连的结论行（"能产出多少条" / 0 命中口径），与编辑弹框同一句话 */
.relation-join-fetch-hint {
  margin: 0;
  color: #475569;
  font-size: 12px;
  line-height: 18px;
  overflow-wrap: anywhere;
}

.inspector-section-business-question-overview,
.inspector-section-business-question-assessment,
.inspector-section-business-question-evidence-chain {
  border-radius: 6px;
  box-shadow: none;
}

.inspector-section-business-question-overview .inspector-section-head,
.inspector-section-business-question-assessment .inspector-section-head,
.inspector-section-business-question-evidence-chain .inspector-section-head {
  margin-bottom: 8px;
}

.business-question-overview {
  display: grid;
  gap: 12px;
}

.business-question-text {
  margin: 0;
  color: #0f172a;
  font-size: 15px;
  font-weight: 650;
  line-height: 1.7;
  overflow-wrap: anywhere;
}

.business-question-state-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.business-question-state,
.business-question-priority {
  min-height: 22px;
  display: inline-flex;
  align-items: center;
  padding: 1px 7px;
  border: 1px solid #dbe2ea;
  border-radius: 5px;
  background: #f8fafc;
  color: #475569;
  font-size: 11px;
  font-weight: 700;
  line-height: 18px;
}

.business-question-state.tone-success {
  border-color: #bbf7d0;
  background: #f0fdf4;
  color: #15803d;
}

.business-question-state.tone-warning {
  border-color: #fde68a;
  background: #fffbeb;
  color: #a16207;
}

.business-question-state.tone-danger {
  border-color: #fecaca;
  background: #fef2f2;
  color: #b91c1c;
}

.business-question-priority {
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4338ca;
}

.business-question-meta-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 14px;
  padding-top: 10px;
  border-top: 1px solid #e2e8f0;
}

.business-question-meta-item {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.business-question-meta-item--wide {
  grid-column: 1 / -1;
}

.business-question-meta-item span {
  color: #64748b;
  font-size: 11px;
  line-height: 17px;
}

.business-question-meta-item strong {
  min-width: 0;
  color: #1e293b;
  font-size: 12px;
  font-weight: 600;
  line-height: 19px;
  overflow-wrap: anywhere;
}

.business-question-assessment {
  display: grid;
  gap: 11px;
  padding: 10px;
  border-radius: 6px;
  background: #f8fafc;
}

.business-question-assessment-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.business-question-assessment-head strong {
  min-width: 0;
  color: #0f172a;
  font-size: 14px;
  line-height: 22px;
  overflow-wrap: anywhere;
}

.business-question-assessment-head span {
  flex: 0 0 auto;
  color: #475569;
  font-size: 11px;
  font-weight: 700;
  line-height: 20px;
}

.business-question-assessment-summary {
  margin: 0;
  color: #334155;
  font-size: 13px;
  line-height: 1.75;
  white-space: pre-line;
}

/* 2026-10-10：关系详情的长句规则说明（.relation-rule-summary）与技术标识行（.relation-technical）已移除，
   样式随之删除；要找回历史口径看 git 或 docs/lessons/decisions.md 同日条目。 */

.knowledge-reference-card-list {
  display: grid;
  gap: 8px;
}

/* 本体详情浮框里的「知识资产」：简单列表（名称 + 依据角色 + 说明），不用卡片、不用左竖条 */
.inspector-plain-list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.inspector-plain-list li {
  padding: 7px 0;
  border-bottom: 1px solid #eef2f7;
}

.inspector-plain-list li:last-child {
  border-bottom: 0;
}

.inspector-plain-list-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.inspector-plain-list-head strong {
  color: #1f2937;
  font-size: 13px;
  font-weight: 600;
  overflow-wrap: anywhere;
}

.inspector-plain-list-head span {
  flex: 0 0 auto;
  color: #94a3b8;
  font-size: 11px;
}

.inspector-plain-list p {
  margin: 3px 0 0;
  color: #6b7280;
  font-size: 12px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.knowledge-question-support {
  display: grid;
  gap: 7px;
  padding: 10px;
  border: 1px solid #dbeafe;
  border-radius: 8px;
  background: #f8fbff;
}

.knowledge-question-meta span,
.knowledge-question-status span {
  color: #64748b;
  font-size: 12px;
  font-style: normal;
  line-height: 18px;
}

.knowledge-question-status {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.knowledge-question-status div {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.knowledge-question-status em {
  min-width: 0;
  padding: 1px 6px;
  border: 1px solid #c7d2fe;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 11px;
  font-style: normal;
  font-weight: 700;
  line-height: 16px;
}

.knowledge-question-status strong {
  color: #4f46e5;
  font-size: 14px;
}

.knowledge-question-support p {
  margin: 0;
  color: #0f172a;
  font-size: 13px;
  font-weight: 700;
  line-height: 1.55;
}

.knowledge-question-meta {
  display: grid;
  gap: 5px;
}

.knowledge-reference-card {
  display: grid;
  gap: 7px;
  padding: 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.knowledge-reference-card--compact {
  gap: 6px;
  padding: 9px 10px;
}

.knowledge-reference-card header,
.knowledge-reference-card-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.knowledge-reference-card-header--status-only {
  justify-content: flex-end;
}

.knowledge-reference-card header span,
.knowledge-reference-card-meta span {
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.knowledge-reference-card header em {
  padding: 2px 7px;
  border-radius: 999px;
  background: #ecfdf5;
  color: #047857;
  font-size: 11px;
  font-style: normal;
  font-weight: 700;
  white-space: nowrap;
}

.knowledge-reference-card--warning {
  border-color: #fde68a;
  background: #fffdf5;
}

.knowledge-reference-card--warning header em {
  background: #fef3c7;
  color: #b45309;
}

.knowledge-reference-card--danger {
  border-color: #fecaca;
  background: #fff7f7;
}

.knowledge-reference-card--danger header em {
  background: #fee2e2;
  color: #b91c1c;
}

.knowledge-reference-card--muted {
  background: #f8fafc;
}

.knowledge-reference-card--muted header em {
  background: #e2e8f0;
  color: #475569;
}

.knowledge-reference-card--source {
  border-color: #bfdbfe;
  background: #f8fbff;
}

.knowledge-reference-card--source header em {
  background: #dbeafe;
  color: #1d4ed8;
}

.knowledge-reference-card-target {
  color: #0f172a;
  font-size: 13px;
  line-height: 19px;
  overflow-wrap: anywhere;
}

.knowledge-reference-card-reason {
  margin: 0;
  color: #475569;
  font-size: 12px;
  line-height: 1.65;
}

.knowledge-reference-card-action {
  width: fit-content;
  height: 26px;
  padding: 0 9px;
  border: 1px solid #dbeafe;
  border-radius: 7px;
  background: #eff6ff;
  color: #1d4ed8;
  cursor: pointer;
  font-size: 12px;
  font-weight: 700;
}

.knowledge-reference-card-action:hover {
  border-color: #bfdbfe;
  background: #dbeafe;
}

.inspector-stat-strip {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
  margin-top: 6px;
}

/* 导入结果体检：用背景色 + 圆角卡片表达状态（不用左侧竖条） */
.inspector-import-health-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  padding: 6px 10px;
  border-radius: 8px;
  background: #f1f5f9;
}
.inspector-import-health-head strong { font-size: 13px; color: #334155; }
.inspector-import-health-head span { font-size: 12px; color: #64748b; }
.inspector-import-health-head.is-ok { background: #ecfdf5; }
.inspector-import-health-head.is-ok strong { color: #047857; }
.inspector-import-health-head.is-risk { background: #fef2f2; }
.inspector-import-health-head.is-risk strong { color: #b91c1c; }
.inspector-import-health-head.is-unknown { background: #fffbeb; }
.inspector-import-health-head.is-unknown strong { color: #b45309; }

.inspector-import-health-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 18px;
  margin-top: 8px;
}
.inspector-import-health-grid span {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  font-size: 12px;
  line-height: 18px;
}
.inspector-import-health-grid em { color: #64748b; font-style: normal; }
.inspector-import-health-grid strong { color: #1e293b; }
.inspector-import-health-basis { color: #94a3b8; font-size: 11px; font-style: normal; }

.inspector-import-health-issues {
  margin: 8px 0 0;
  padding-left: 18px;
  color: #b45309;
  font-size: 12px;
  line-height: 18px;
}
/* 行数不一致时，问题清单也按"风险"配色（以前只有标题变红，列表还是琥珀色） */
.inspector-import-health-issues.is-risk { color: #b91c1c; }

.inspector-stat-item {
  min-width: 0;
  padding: 6px 8px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
}

.inspector-stat-item--wide {
  grid-column: 1 / -1;
}

.inspector-stat-item strong {
  display: block;
  overflow: visible;
  color: #0f172a;
  font-size: 14px;
  font-weight: 700;
  line-height: 18px;
  overflow-wrap: anywhere;
  word-break: break-word;
  white-space: normal;
}

.inspector-stat-item span {
  display: block;
  margin-top: 2px;
  overflow: hidden;
  color: #64748b;
  font-size: 11px;
  line-height: 16px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.quality-report-card {
  display: grid;
  gap: 10px;
  margin-top: 8px;
}

.quality-report-overview {
  display: grid;
  grid-template-columns: 112px minmax(0, 1fr);
  gap: 10px;
  align-items: center;
}

.quality-score-card {
  min-width: 0;
  display: grid;
  gap: 3px;
  padding: 10px;
  border: 1px solid #e0e7ff;
  border-radius: 8px;
  background: #f8faff;
}

.quality-score-card span,
.quality-score-card em,
.quality-report-facts span {
  color: #64748b;
  font-size: 12px;
  font-style: normal;
  line-height: 16px;
}

.quality-score-card strong {
  color: #4f46e5;
  font-size: 22px;
  line-height: 27px;
}

.quality-radar-chart {
  min-width: 0;
  display: grid;
  place-items: center;
  padding: 4px;
  border-radius: 8px;
  background: linear-gradient(180deg, #ffffff 0%, #f8fafc 100%);
}

.quality-radar-chart svg {
  width: min(180px, 100%);
  height: 154px;
}

.quality-radar-grid polygon,
.quality-radar-grid line {
  fill: none;
  stroke: #e2e8f0;
  stroke-width: 1;
}

.quality-radar-area {
  fill: rgba(79, 70, 229, .18);
  stroke: #4f46e5;
  stroke-width: 2;
}

.quality-radar-chart circle {
  fill: #4f46e5;
  stroke: #fff;
  stroke-width: 1.5;
}

.quality-radar-chart text {
  fill: #64748b;
  font-size: 10px;
  font-weight: 600;
}

.quality-dimension-list {
  display: grid;
  gap: 6px;
}

.quality-dimension-row {
  display: grid;
  grid-template-columns: 48px minmax(0, 1fr) 40px;
  gap: 8px;
  align-items: center;
}

.quality-dimension-row span,
.quality-dimension-row strong {
  color: #475569;
  font-size: 12px;
  line-height: 16px;
}

.quality-dimension-row strong {
  text-align: right;
}

.quality-dimension-row i {
  height: 6px;
  overflow: hidden;
  border-radius: 999px;
  background: #e2e8f0;
}

.quality-dimension-row b {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, #6366f1, #22c55e);
}

.quality-report-facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
}

.quality-report-facts span {
  min-width: 0;
  padding: 7px 8px;
  overflow: visible;
  border-radius: 7px;
  background: #f8fafc;
  overflow-wrap: anywhere;
  word-break: break-word;
  white-space: normal;
}

.quality-report-facts > :last-child > span {
  grid-column: 1 / -1;
}

.quality-report-fact-link {
  color: #1d4ed8;
  cursor: pointer;
}

.quality-report-fact-link:hover {
  background: #eef2ff !important;
}

.quality-report-files {
  display: grid;
  gap: 6px;
  padding-top: 2px;
}

.quality-report-files-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  color: #475569;
  font-size: 12px;
  line-height: 18px;
}

.quality-report-files-head span {
  color: #94a3b8;
  font-size: 11px;
}

.quality-report-file {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 8px;
  border: 1px solid #e2e8f0;
  border-radius: 7px;
  background: #fff;
}

.quality-report-file:hover {
  border-color: #c7d2fe;
  background: #f8faff;
}

.quality-report-file-icon {
  width: 26px;
  height: 26px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  border-radius: 6px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 14px;
}

.quality-report-file-icon--excel {
  background: #ecfdf3;
  color: #15803d;
}

.quality-report-file-icon--html {
  background: #eff6ff;
  color: #2563eb;
}

.quality-report-file-info {
  min-width: 0;
  flex: 1;
  display: grid;
  gap: 1px;
}

.quality-report-file-info strong,
.quality-report-file-info span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.quality-report-file-info strong {
  color: #334155;
  font-size: 12px;
  font-weight: 600;
  line-height: 17px;
}

.quality-report-file-info span {
  color: #94a3b8;
  font-size: 11px;
  line-height: 15px;
}

.quality-report-file-actions {
  display: inline-flex;
  align-items: center;
  gap: 1px;
  flex: 0 0 auto;
}

.quality-report-file-actions :deep(.ant-btn) {
  width: 26px;
  height: 26px;
  padding: 0;
  color: #64748b;
}

.quality-report-file-actions :deep(.ant-btn:hover) {
  color: #4f46e5;
  background: #eef2ff;
}

.inspector-note {
  margin: 6px 0 0;
  padding: 7px 8px;
  border: 1px solid #dbeafe;
  border-radius: 6px;
  background: #eff6ff;
  color: #334155;
  font-size: 12px;
  line-height: 1.5;
}

/* 本体治理待办问题卡：详情浮框内闭环展示当前资源未处理项 */
.governance-todos-card {
  padding: 9px 10px;
  border: 1px solid #fde68a;
  border-radius: 8px;
  background: #fffbeb;
}

.governance-todos-list {
  display: grid;
  gap: 8px;
}

.governance-todos-row {
  display: grid;
  grid-template-columns: 38px minmax(0, 1fr);
  gap: 8px;
  align-items: start;
}

.governance-todos-tag {
  justify-self: start;
  padding: 1px 7px;
  border-radius: 999px;
  background: #fef3c7;
  color: #b45309;
  font-size: 11px;
  font-weight: 600;
  line-height: 18px;
}

.governance-todos-tag.is-blocking {
  background: #fee2e2;
  color: #b91c1c;
}

.governance-todos-body {
  min-width: 0;
}

.governance-todos-body strong {
  color: #1e293b;
  font-size: 12px;
  line-height: 1.5;
}

.governance-todos-body p {
  margin: 3px 0 0;
  color: #64748b;
  font-size: 12px;
  line-height: 1.6;
}

.governance-todos-body .governance-todos-suggestion {
  color: #92400e;
}

.inspector-section-important-note .inspector-note {
  padding: 10px 11px;
  border-color: #c7d2fe;
  border-radius: 8px;
  background: #f5f7ff;
  color: #1e293b;
  font-size: 13px;
  font-weight: 500;
  line-height: 1.75;
  white-space: pre-line;
}

.inspector-section-important-note .inspector-section-head strong {
  font-size: 14px;
}

.inspector-table-wrap {
  max-height: 260px;
  margin-top: 6px;
  overflow: auto;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
}

.source-quality-list {
  display: grid;
  gap: 0;
  margin-top: 4px;
  border-top: 1px solid #eef2f7;
}

.source-quality-list-row {
  min-width: 0;
  display: grid;
  grid-template-columns: 22px minmax(0, 1fr);
  gap: 8px;
  padding: 9px 0;
  border-bottom: 1px solid #eef2f7;
}

.source-quality-list-index {
  width: 20px;
  height: 20px;
  display: inline-grid;
  place-items: center;
  border-radius: 999px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 11px;
  font-weight: 700;
  line-height: 20px;
}

.source-quality-list--issue .source-quality-list-index {
  background: #fff7ed;
  color: #c2410c;
}

.source-quality-list--recommendation .source-quality-list-index {
  background: #eef2ff;
  color: #4f46e5;
}

.source-quality-list--recommendation .source-quality-list-row {
  align-items: start;
}

.source-quality-list-main {
  min-width: 0;
  display: grid;
  gap: 4px;
}

.source-quality-list-head {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
}

.source-quality-list-head strong {
  min-width: 0;
  overflow: hidden;
  color: #0f172a;
  font-size: 13px;
  font-weight: 650;
  line-height: 18px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-quality-list--recommendation .source-quality-list-head {
  align-items: flex-start;
  flex-wrap: wrap;
}

.source-quality-list--recommendation .source-quality-list-head strong {
  flex: 1 1 100%;
  overflow: visible;
  color: #334155;
  font-weight: 400;
  line-height: 19px;
  text-overflow: clip;
  white-space: normal;
  overflow-wrap: anywhere;
}

.source-quality-list-head span,
.source-quality-list-head em {
  flex: 0 0 auto;
  max-width: 96px;
  overflow: hidden;
  padding: 1px 6px;
  border-radius: 999px;
  background: #f8fafc;
  color: #64748b;
  font-size: 11px;
  font-style: normal;
  line-height: 16px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-quality-list-head em {
  background: #fff7ed;
  color: #c2410c;
}

.source-quality-list--recommendation .source-quality-list-head em {
  background: #eef2ff;
  color: #4f46e5;
}

.source-quality-list-main p {
  margin: 0;
  color: #475569;
  font-size: 12px;
  line-height: 18px;
  word-break: break-word;
  overflow-wrap: anywhere;
}

.source-quality-list-meta {
  min-width: 0;
  display: grid;
  gap: 3px;
  margin-top: 1px;
}

.source-quality-list-meta span {
  min-width: 0;
  color: #64748b;
  font-size: 11px;
  line-height: 17px;
  overflow-wrap: anywhere;
}

.source-quality-list-impact,
.source-quality-list-options {
  min-width: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  margin-top: 2px;
  color: #475569;
  font-size: 11px;
  line-height: 17px;
}

.source-quality-list-impact span {
  padding: 1px 6px;
  border-radius: 4px;
  background: #f8fafc;
}

.source-quality-list-options {
  display: grid;
  gap: 2px;
  padding: 6px 8px;
  border-radius: 6px;
  background: #fffbeb;
}

.source-quality-list-options strong {
  color: #92400e;
  font-weight: 650;
}

.source-quality-list-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 12px;
  margin-top: 4px;
}

.source-quality-list-actions :deep(.ant-btn) {
  padding: 0;
  height: auto;
  font-size: 11px;
}
</style>
