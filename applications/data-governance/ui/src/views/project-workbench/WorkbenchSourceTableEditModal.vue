<template>
  <a-modal
    :open="open"
    :title="$t('编辑表信息')"
    :width="`min(${navTables.length ? 1360 : 1180}px, calc(100vw - 48px))`"
    :mask-closable="false"
    :confirm-loading="saving"
    :ok-text="$t('保存')"
    :cancel-text="$t('取消')"
    @update:open="$emit('update:open', $event)"
    @ok="save"
  >
    <div class="table-edit-body" :class="{ 'has-nav': navTables.length }">
      <!-- 左栏：本数据来源的表清单（用户 2026-10-14：「像编辑关系/对象框那样左侧一栏表的列表，
           很明显地看到每个表的主键状态，一个弹框里搞定全部表」）——
           与「编辑关系 / 编辑对象」的切换栏同一套交互；状态徽标直接用表目标里的 `primary_key`（同一份事实）。 -->
      <aside v-if="navTables.length" class="table-edit-nav">
        <a-input
          v-model:value="navSearch"
          class="table-edit-nav-search"
          size="small"
          allow-clear
          :placeholder="$t('搜索表')"
        />
        <div class="table-edit-nav-list">
          <button
            v-for="item in navFilteredTables"
            :key="item.key"
            type="button"
            class="table-edit-nav-item"
            :class="{ 'is-on': String(item.key) === String(selectedTableName) }"
            :title="[item.label, item.subtitle, item.hasPrimaryKey ? $t('已指定主键') : $t('还没定唯一标识')].filter(Boolean).join(' · ')"
            @click="handleNavTableClick(item)"
          >
            <span class="table-edit-nav-text">
              <span class="table-edit-nav-name">{{ item.label }}</span>
              <em v-if="item.subtitle" class="table-edit-nav-sub">{{ item.subtitle }}</em>
            </span>
            <em class="table-edit-nav-status" :class="item.hasPrimaryKey ? 'is-ok' : 'is-todo'">
              {{ item.hasPrimaryKey ? $t('主键') : $t('未定') }}
            </em>
          </button>
          <div v-if="!navFilteredTables.length" class="table-edit-nav-empty">{{ $t('没有匹配的表') }}</div>
        </div>
        <p class="table-edit-nav-foot">
          {{ $t('共 {0} 张表 · 已定主键 {1} 张', [navTables.length, navTables.filter(item => item.hasPrimaryKey).length]) }}
        </p>
      </aside>
      <div class="table-edit-main">
      <div class="table-edit-topbar">
      <div class="table-edit-switcher">
        <label class="table-edit-label">{{ $t('数据来源') }}</label>
        <a-select
          v-model:value="selectedDatasourceId"
          :options="datasourceOptions"
          :placeholder="$t('选择数据来源')"
          @change="onDatasourceChange"
        />
        <label class="table-edit-label">{{ $t('表') }}</label>
        <a-select
          v-model:value="selectedTableName"
          :options="tableOptions"
          :placeholder="$t('选择表')"
          show-search
          option-filter-prop="label"
          @change="onTableChange"
        />
      </div>

      <div class="table-edit-head">
        <strong>{{ currentTarget?.tableName || $t('表') }}</strong>
        <span v-if="currentTarget?.tableRef && currentTarget.tableRef !== currentTarget.tableName">{{ currentTarget.tableRef }}</span>
        <em>{{ currentTarget?.datasourceName || '' }}</em>
        <!-- 与数据来源树徽标同源（type-readiness 的表级 pending_review_count） -->
        <a-tag
          v-if="currentTablePendingReviewCount > 0"
          color="orange"
          class="table-edit-head-review-tag"
        > {{ $t('\u007b0\u007d 列类型待复核', [currentTablePendingReviewCount]) }} </a-tag>
        <!-- 身份结论同源（identity-readiness）：与"待复核"并排，用户不用切 Tab 就知道身份是否已定 -->
        <a-tag v-if="!isDdlDatasource()" :color="identityConclusionTone">{{ identityConclusionLabel }}</a-tag>
      </div>
      </div>

      <!-- 左右分栏：左栏=表级结论与低频设置（身份/主键、表中文注释），右栏=字段明细（主体） -->
      <div class="table-edit-columns">
      <aside class="table-edit-aside">
        <div class="table-edit-aside-title">{{ $t('表级设置与结论') }}</div>
      <div class="table-edit-section">
        <label
          class="table-edit-label"
          :title="$t('仅文件型数据来源可指定；主键决定每条记录的唯一标识，可留空（留空则发布时需要另行处理）')"
        > {{ $t('主键（记录唯一标识）') }} </label>
        <div class="table-edit-pk">
          <template v-if="primaryKeyFields.length">
            <a-tag
              v-for="fieldName in primaryKeyFields"
              :key="fieldName"
              closable
              class="table-edit-tag table-edit-tag--pk"
              @close="removePrimaryKey(fieldName)"
            > {{ fieldName }} </a-tag>
          </template>
          <span v-else class="table-edit-pk-value table-edit-pk-value--empty">{{ $t('未指定主键') }}</span>
        </div>
        <a-select
          v-if="!isDdlDatasource()"
          mode="multiple"
          size="small"
          :value="primaryKeyFields"
          :options="primaryKeyOptions"
          :placeholder="$t('选择字段作为主键（可多选）')"
          style="width: 100%"
          @change="onPrimaryKeySelectionChange"
        />
        <!-- 系统推荐：来自身份候选（全量数据唯一性分析），一键采用 -->
        <div v-if="identityCandidates.length" class="table-edit-pk-recommend">
          <span class="table-edit-pk-recommend-label">{{ $t('系统推荐') }}</span>
          <a-tag class="table-edit-tag table-edit-tag--rec">{{ recommendedCandidateText }}</a-tag>
          <a-button size="small" type="link" @click="adoptIdentityCandidate(null)">{{ $t('采用推荐') }}</a-button>
        </div>
        <span v-else-if="identityConclusion === 'unscanned'" class="table-edit-pk-hint">
          {{ $t('点「分析全量数据」后，系统会给出可作主键的推荐字段') }}
        </span>
      </div>

      <div class="table-edit-section">
        <label class="table-edit-label"> {{ $t('表中文注释') }}</label>
        <a-input
          v-model:value="tableCommentInput"
          :maxlength="500"
          show-count
          :placeholder="$t('例如：质量检查记录；留空表示不展示中文注释')"
        />
      </div>

      <!-- 身份就绪（主键候选，2026-10-11）：文件源没有主键会在发布时硬阻断，
           这里只给结论与依据，用户按需「采用候选」；关系型数据来源主键来自 DDL。 -->
      <div class="table-edit-section">
        <label
          class="table-edit-label"
          :title="$t('主键决定对象记录的唯一标识，缺失会在发布/同步时阻断；结论由系统按全量行数据给出')"
        > {{ $t('唯一标识') }} <small>{{ $t('系统按全部数据给出结论') }}</small> </label>
        <div class="table-edit-identity">
          <div class="table-edit-identity-line">
            <span class="table-edit-identity-label">{{ $t('结论') }}</span>
            <a-tag :color="identityConclusionTone"> {{ identityConclusionLabel }} </a-tag>
            <span v-if="identityEvidenceText" class="table-edit-identity-evidence" :class="{ 'is-thin': identityEvidenceThin }">
              {{ identityEvidenceText }}
              <!-- 用户 2026-10-14：证据弱必须**写在结论旁边**，不能埋在括注里（旁边就是"采用推荐"大按钮） -->
              <em v-if="identityEvidenceThin" class="table-edit-identity-evidence-thin">
                {{ $t('· 依据偏弱：只扫到 {0} 行，行数很少时「唯一」几乎必然成立', [identityEvidenceRows]) }}
              </em>
            </span>
          </div>
          <!-- 采用后的回执（用户 2026-10-14：采用完要能看出"生效了、改了什么、可回滚"） -->
          <div v-if="identityAdoptedReceipt" class="table-edit-identity-receipt">
            <strong>{{ $t('已采用：{0}', [identityAdoptedReceipt.columns.join('、')]) }}</strong>
            <em>{{ $t('已写入审计、可回滚；这张表的「身份未定 / 主键候选待采用」会随之消失。') }}</em>
          </div>
          <!-- 采样型来源（关系型/在线）：如实标注"依据是受控样本"，不提供自动定稿按钮 -->
          <div v-if="isSampledIdentity" class="table-edit-identity-sampled-note">
            {{ sampledIdentityNote }}
          </div>
          <div class="table-edit-type-tools">
            <a-button
              v-if="!isDdlDatasource() && !isSampledIdentity"
              size="small"
              :loading="identityScanning"
              :disabled="!canRepairByValueProfile"
              @click="loadIdentityReadiness({ scan: true })"
            > {{ $t('分析全量数据') }} </a-button>
            <a-button
              v-if="!isDdlDatasource() && !isSampledIdentity"
              size="small"
              type="primary"
              ghost
              :loading="applyingIdentity"
              :disabled="!identityCandidates.length"
              @click="adoptIdentityCandidate(null)"
            > {{ $t('采用推荐') }} </a-button>
            <span class="table-edit-type-tools-hint">{{ identityHint }}</span>
          </div>
          <div v-if="identityCandidates.length" class="table-edit-identity-candidates">
            <div
              v-for="(candidate, index) in identityCandidates"
              :key="`${index}-${candidate.columns?.join('-') || ''}`"
              class="table-edit-identity-candidate"
            >
              <strong>{{ (candidate.columns || []).join(' + ') }}</strong>
              <em>
                <template v-if="candidate.kind === 'sample_single'">
                  {{ $t('样本内非空且唯一 · 样本 \u007b0\u007d 行', [candidate.sampled_rows || 0]) }}
                </template>
                <template v-else>
                  {{ candidate.kind === 'single' ? $t('单字段唯一') : $t('组合唯一') }}
                  · {{ $t('非空 \u007b0\u007d / 去重 \u007b1\u007d', [candidate.non_null, candidate.distinct_count]) }}
                  <template v-if="candidate.family"> · {{ $t('类型：\u007b0\u007d', [candidate.family]) }}</template>
                </template>
              </em>
              <a-button
                v-if="candidate.kind !== 'sample_single'"
                size="small"
                type="link"
                :loading="applyingIdentity"
                @click="adoptIdentityCandidate(candidate)"
              > {{ $t('采用此候选') }} </a-button>
            </div>
          </div>
        </div>
      </div>

      </aside>

      <section class="table-edit-main">
      <div class="table-edit-section table-edit-section--main">
        <label class="table-edit-label"> {{ $t('字段中文注释与数据类型') }} <small>{{ $t('只修改平台侧的中文名、语义描述与类型画像，不影响原始文件的列结构') }}</small>
        </label>
        <!-- 批量「按值域重新确认」：不传 family = 按该列值域画像的推荐类型确认整张表 -->
        <div class="table-edit-type-tools">
          <a-button
            size="small"
            :loading="repairingTypes"
            :disabled="!canRepairByValueProfile || !fields.length"
            @click="confirmTypesByValueProfile"
          > {{ $t('按实际数据重新确认') }} </a-button>
          <a-checkbox
            v-if="reviewFieldCount > 0"
            v-model:checked="reviewOnly"
            class="table-edit-review-filter"
          > {{ $t('仅看需复核（{0}）', [reviewFieldCount]) }} </a-checkbox>
          <span class="table-edit-type-tools-hint">{{ typeRepairHint }}</span>
        </div>
        <div class="table-edit-fields">
          <!-- 列头：最左侧一列是「指定主键」的勾选框，这里必须写明该列是干什么的，
               否则用户只看到一个没有说明的方框。列宽与下面字段行共用同一套栅格。 -->
          <div class="table-edit-fields-head">
            <span class="table-edit-fields-head-cell">
              <strong>{{ $t('字段') }}</strong>
              <em>{{ $t('勾选＝指定主键（可多选）') }}</em>
            </span>
            <span>{{ $t('中文名') }}</span>
            <span>{{ $t('语义描述') }}</span>
            <span class="table-edit-fields-head-cell">
              <strong>{{ $t('数据类型') }}</strong>
              <em>{{ $t('按已导入数据的实际内容判断') }}</em>
            </span>
          </div>
          <div
            v-for="field in visibleFields"
            :key="field.name"
            class="table-edit-field"
            :class="{ 'is-pk': isPrimaryKey(field.name) }"
          >
            <span class="table-edit-field-name">
              <a-checkbox
                :checked="isPrimaryKey(field.name)"
                @change="event => togglePrimaryKey(field.name, event.target.checked)"
              />
              <span class="table-edit-field-name-copy">
                <strong>{{ field.name }}</strong>
                <em v-if="field.raw_alias && field.raw_alias !== field.name">{{ field.raw_alias }}</em>
                <em v-else-if="field.type">{{ field.type }}</em>
                <!-- 字段级取值契约：只对嵌套结构/已声明路径的字段出现；普通标量不打扰。 -->
                <button
                  v-if="fieldHasNestedValue(field)"
                  type="button"
                  class="table-edit-field-binding-link"
                  :title="$t('关系连接/对象身份解析时如何从嵌套值取键；不改原始值和展示映射')"
                  @click.stop="openBindingEditor(field)"
                >
                  {{ fieldBindingSummary(field) || $t('关联键取值') }}
                </button>
              </span>
            </span>
            <a-input
              v-model:value="edits[field.name].display_name"
              :maxlength="200"
              :placeholder="field.display_name || $t('中文名')"
            />
            <a-input
              v-model:value="edits[field.name].semantic_description"
              :maxlength="500"
              :placeholder="field.semantic_description || $t('语义描述（可选）')"
            />
            <div class="table-edit-field-type">
              <a-select
                v-model:value="edits[field.name].family"
                size="small"
                :options="TYPE_FAMILY_OPTIONS"
                :title="verdictText(field)"
              />
              <!-- 只在"系统建议的类型与当前选择**不同**"时才提示（2026-10-11 用户反问：
                   "数据类型已经是文本了，这不是相符的吗"——一致时不该再报冲突） -->
              <div v-if="fieldDisposition(field)" class="table-edit-field-disposition-row">
                <a-tag
                  class="table-edit-field-disposition"
                  :color="fieldDisposition(field).tone"
                  :title="fieldDisposition(field).note"
                > {{ fieldDisposition(field).label }} </a-tag>
                <!-- 出路复用既有能力：不参与下游=建模范围排除；展开建议=读样本出草稿 -->
                <a-button
                  type="link"
                  size="small"
                  :title="fieldDisposition(field).excludeHint"
                  @click="emitExcludeFromSync(field)"
                > {{ $t('不参与下游') }} </a-button>
                <a-button
                  v-if="fieldDisposition(field).kind === 'lossy'"
                  type="link"
                  size="small"
                  :title="$t('读该字段的样本值，给出 json_extract 展开草稿（只给建议，不写规则）')"
                  @click="openExpansionDraft(field)"
                > {{ $t('展开建议') }} </a-button>
              </div>
              <span
                v-if="recommendedDiffers(field)"
                class="table-edit-field-type-hint"
                :class="{ 'table-edit-field-type-hint--conflict': edits[field.name].evidenceStatus === 'conflict' }"
                :title="edits[field.name].evidenceHint"
              > {{ $t('实际数据是：\u007b0\u007d', [typeDisplayLabel(edits[field.name].recommended)]) }}
              </span>
              <span
                v-else-if="edits[field.name].recommended"
                class="table-edit-field-type-hint"
                :title="edits[field.name].evidenceHint"
              > {{ $t('实际数据一致') }}
              </span>
              <!-- 值域画像（2026-10-11）：关系型/在线源=受控采样画像，文件源=全量标签；
                   如实标注依据与样本规模，**不参与类型判据**（DDL 仍是权威） -->
              <span
                v-if="fieldValueProfile(field)"
                class="table-edit-field-value-profile"
                :title="$t('值域画像只用于判断数据形态与枚举，不改变字段类型（类型以来源声明为准）')"
              > {{ fieldValueProfile(field) }} </span>
            </div>
            <!-- 裁决结果与依据（只读一行小字）：与数据来源树徽标同源，都取 type-readiness；
                 关系型数据来源的类型来自 DDL（权威），这里只显示「来自 DDL，无需确认」 -->
            <div
              v-if="showVerdictLine(field)"
              class="table-edit-field-verdict"
              :class="{ 'is-review': showReviewMark(field) }"
            >
              <a-tag
                v-if="showReviewMark(field)"
                color="orange"
                class="table-edit-field-verdict-tag"
                :title="reviewReasonText(field)"
              > {{ $t('需复核') }} </a-tag>
              <span class="table-edit-field-verdict-text">
                <span v-if="verdictText(field)" class="table-edit-field-verdict-main">{{ verdictText(field) }}</span>
                <span v-if="showReviewMark(field)" class="table-edit-field-verdict-reason">{{ t('复核原因：') }} {{ reviewReasonText(field) }}</span>
                <span v-if="showAiHint(field)" class="table-edit-field-verdict-ai">{{ aiReasonText(field) }}</span>
              </span>
            </div>
          </div>
        </div>
      </div>

      </section>
      </div>

      <div class="table-edit-note"> {{ $t('修改只写入平台侧的表结构与字段元数据，不会改动您上传的原始文件；下次 AI 重新分析时将保留人工修订。数据类型修改会按已导入数据的实际内容重新校验，与数据不一致的修改会被拒绝并提示建议类型。') }} </div>
      </div>
    </div>

    <!-- 结构类字段的展开草稿（只读建议；落库走 Harness 写工具） -->
    <a-modal
      v-model:open="expansionOpen"
      :title="$t('展开建议（json_extract 草稿）')"
      width="min(760px, calc(100vw - 48px))"
      :footer="null"
      class="table-edit-expansion-modal"
    >
      <a-spin :spinning="expansionLoading">
        <template v-if="expansionDraft && expansionDraft.supported">
          <div class="table-edit-expansion-meta">
            <span>{{ $t('来源类型：\u007b0\u007d', [expansionDraft.source_type || '-']) }}</span>
            <span>{{ $t('样本 \u007b0\u007d 行（解析成功 \u007b1\u007d 行）', [expansionDraft.sample_rows, expansionDraft.parsed_rows]) }}</span>
          </div>
          <div v-if="expansionDraft.warnings?.length" class="table-edit-expansion-warnings">
            <div v-for="(warning, index) in expansionDraft.warnings" :key="index">{{ warning }}</div>
          </div>
          <a-table
            size="small"
            :data-source="expansionDraft.properties"
            :pagination="false"
            :scroll="{ y: 320 }"
            row-key="name"
          >
            <a-table-column key="name" :title="$t('建议属性名')" data-index="name" :width="150" />
            <a-table-column key="json_path" :title="$t('JSON 路径')" data-index="json_path" :width="170" />
            <a-table-column key="observed_type" :title="$t('观察类型')" data-index="observed_type" :width="90" />
            <a-table-column key="coverage" :title="$t('样本覆盖率')" :width="110">
              <template #default="{ record }">{{ Math.round(Number(record.coverage || 0) * 100) }}%</template>
            </a-table-column>
            <a-table-column key="sample_values" :title="$t('样例值')">
              <template #default="{ record }">{{ (record.sample_values || []).join(' | ') }}</template>
            </a-table-column>
          </a-table>
          <div class="table-edit-expansion-notes">
            <div v-for="(note, index) in expansionDraft.notes" :key="index">{{ note }}</div>
            <div>{{ expansionDraft.next_action }}</div>
          </div>
        </template>
        <a-empty v-else :description="expansionMessage || $t('该字段没有可用的展开建议')" />
      </a-spin>
    </a-modal>
  </a-modal>

    <a-modal
      v-model:open="bindingEditor.open"
      :title="$t('关联键取值')"
      :width="560"
      :footer="null"
      :mask-closable="true"
    >
      <div class="binding-editor">
        <p class="binding-editor-desc">
          {{ $t('关系连接 / 对象身份解析时，从这个字段的原始值里取哪个键。只影响关系与身份解析；不改原始值、展示和文本映射。') }}
        </p>
        <div class="binding-editor-field">
          <strong>{{ bindingEditor.field?.raw_alias || bindingEditor.field?.name }}</strong>
          <span v-if="bindingEditor.field?.raw_alias && bindingEditor.field?.raw_alias !== bindingEditor.field?.name">
            {{ bindingEditor.field?.name }}
          </span>
          <em>{{ bindingEditor.field?.type }}</em>
        </div>
        <a-radio-group v-model:value="bindingEditor.mode" class="binding-editor-mode">
          <a-radio value="auto">{{ $t('自动识别（推荐）') }}</a-radio>
          <a-radio value="path">{{ $t('指定取值路径') }}</a-radio>
        </a-radio-group>
        <div v-if="bindingEditor.mode === 'path'" class="binding-editor-path">
          <a-input
            v-model:value="bindingEditor.keyPath"
            :placeholder="$t('例如 [*].sid')"
            allow-clear
          />
          <div class="binding-editor-suggestions">
            <a-tag
              v-for="path in BINDING_KEY_SUGGESTIONS"
              :key="path"
              class="binding-editor-suggestion"
              @click="bindingEditor.keyPath = path"
            >{{ path }}</a-tag>
          </div>
        </div>
        <div class="binding-editor-preview">
          <div class="binding-editor-preview-head">
            <strong>{{ $t('样本预览') }}</strong>
            <span>{{ $t('左：原始值 · 右：解析结果') }}</span>
          </div>
          <div
            v-for="(row, index) in bindingPreviewRows(bindingEditor.field)"
            :key="index"
            class="binding-editor-preview-row"
          >
            <code>{{ row.raw }}</code>
            <span aria-hidden="true">→</span>
            <b :class="{ 'is-empty': !row.resolved.length }">
              {{ row.resolved.length ? row.resolved.join(' / ') : $t('该路径取不到值') }}
            </b>
          </div>
          <div v-if="bindingEditor.loadingSamples" class="binding-editor-empty">
            {{ $t('正在加载样本…') }}
          </div>
          <div v-else-if="!bindingPreviewRows(bindingEditor.field).length" class="binding-editor-empty">
            {{ $t('当前字段没有可用的样本值；保存后仍会在校验/同步时按该路径执行。') }}
          </div>
        </div>
        <p class="binding-editor-note">
          {{ $t('列级设置优先于关系规则里的旧值；重新校验关系或生成同步计划后生效。') }}
        </p>
        <div class="binding-editor-actions">
          <a-button :loading="bindingEditor.saving" @click="saveFieldBinding(true)">
            {{ $t('恢复自动识别') }}
          </a-button>
          <span class="binding-editor-actions-space" />
          <a-button @click="bindingEditor.open = false">{{ $t('取消') }}</a-button>
          <a-button
            type="primary"
            :loading="bindingEditor.saving"
            :disabled="bindingEditor.mode === 'path' && !bindingEditor.keyPath.trim()"
            @click="saveFieldBinding(false)"
          >{{ $t('保存') }}</a-button>
        </div>
      </div>
    </a-modal>
</template>

<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { message, Modal } from 'ant-design-vue'
import api from '@/api'
import { t } from '@/i18n'
import { getIdentityScanResult, markIdentityTableDeclared, setIdentityScanResult } from './workbenchIdentityReadinessState'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: '' },
  // { datasourceId, datasourceName, tableName, tableRef, tableComment, primary_key,
  //   columns: [{ name, display_name, semantic_description, comment, type, primary_key }] }
  target: { type: Object, default: null },
  // 文件型数据来源的表列表（用于弹框内切换数据来源/表）
  tables: { type: Array, default: () => [] },
})

const emit = defineEmits([
  'update:open',
  'saved',
  'switch-table',
  'refresh-requested',
  // 类型处置的两条出路（复用既有能力，弹框自己不做写操作）
  'exclude-from-sync',
])

const saving = ref(false)
const tableCommentInput = ref('')
const edits = reactive({})
const fields = ref([])

// 布局（2026-10-11 重排，用户要求"左右分栏、层级拆清楚"）：
//   顶行 = 选数据来源/表 + 当前表摘要（待复核 / 身份结论 tag）；
//   左栏 = **表级**内容（身份与主键结论、候选、表中文注释）——低频、量小；
//   右栏 = **字段级**内容（字段明细表 + 整表"按值域重新确认"）——高频、量大，占据主体。
// 这样"表的结论"和"字段的明细"不再上下堆叠，用户一眼能分清层级。
const reviewOnly = ref(false)

const reviewFieldCount = computed(() => (
  fields.value.filter(field => showReviewMark(field) || showAiHint(field) || Boolean(columnVerdict(field)?.auto_aligned)).length
))

/** 「仅看需复核」：异常聚焦；正常态不改变默认视图。 */
const visibleFields = computed(() => (
  reviewOnly.value
    ? fields.value.filter(field => showReviewMark(field) || showAiHint(field) || Boolean(columnVerdict(field)?.auto_aligned))
    : fields.value
))

const currentTarget = ref(null)
const primaryKeyFields = ref([])
const initialPrimaryKey = ref([])
const selectedDatasourceId = ref(null)
const selectedTableName = ref(null)
// 类型就绪摘要（2026-10-11）：与数据来源树徽标读同一份 `type-readiness`
const readiness = ref(null)
const readinessColumns = ref({})
const currentTableReadiness = ref(null)
const repairingTypes = ref(false)
let readinessRequestId = 0
// 身份就绪（主键候选，2026-10-11）：scan=false 只拿声明，scan=true 才全量扫描算候选
const identityReadiness = ref(null)
const identitySummary = ref(null)
const identityLoading = ref(false)
const identityScanning = ref(false)
const applyingIdentity = ref(false)
let identityRequestId = 0

// 关系型数据来源：类型来自 DDL（权威），不挂待确认标记
const DDL_DATASOURCE_TYPES = ['mysql', 'polardb', 'postgresql', 'oracle', 'sqlserver', 'dm']
// 支持"按值域重新确认"的类型（与后端 LOCAL_STRUCTURED_SOURCE_TYPES 口径一致）
const VALUE_REPAIR_DATASOURCE_TYPES = ['excel', 'csv', 'json', 'parquet', 'tsv', 'sql', 'staging']

/**
 * 兼容两种返回形状：`utils/request` 的响应拦截器已把 `BaseResponse.data` 解开，
 * 正常拿到的是 payload；这里同时容忍未解开的标准整包（含 code/success），避免取空。
 */
function unwrapPayload(response) {
  if (!response || typeof response !== 'object') return {}
  const isEnvelope = Object.prototype.hasOwnProperty.call(response, 'code')
    || Object.prototype.hasOwnProperty.call(response, 'success')
  if (isEnvelope && response.data && typeof response.data === 'object') return response.data
  return response
}

// 术语口径（2026-10-11 用户：不要技术化）：
//   「值域画像」→「实际数据」；「声明」→「按来源声明」；状态词用白话，
//   类型名统一显示中文（varchar→文本），不把治理类型当用户词汇。
const DECISION_SOURCE_LABELS = {
  declared: t('按来源声明'),
  physical: t('按来源实际类型'),
  profile: t('按实际数据判断'),
  profile_over_declared: t('按实际数据判断（与声明不一致）'),
  profile_over_physical: t('按实际数据判断（与来源类型不一致）'),
  fallback: t('默认'),
}

const EVIDENCE_STATUS_LABELS = {
  confirmed: t('与数据一致'),
  conflict: t('与数据不一致'),
  insufficient: t('数据不足'),
}

const REVIEW_REASON_LABELS = {
  evidence_conflict: t('类型与数据不一致'),
  declared_conflicts_with_values: t('声明类型与数据不符'),
  adjudication_differs: t('系统建议的类型与当前不同'),
}

const AI_REASON_LABELS = {
  evidence_missing: t('缺少数据依据'),
  evidence_insufficient: t('数据不足'),
  needs_ai: t('需 AI 进一步判断'),
}

// 「类型处置」短标签（2026-10-11 P0）：让"有损 / 不支持 / 未识别"在字段行看得见，
// 完整原因放在标签 tooltip 里（来自后端 `type_disposition` 的 note，唯一口径）。
const DISPOSITION_RAW_LABELS = [
  [["json", "jsonb", "array", "list", "struct", "map", "object", "nested", "variant"], t('结构会降级')],
  [["timestamptz", "timestamp with time zone", "datetimeoffset"], t('时区会丢失')],
  [["decimal", "numeric", "money"], t('精度可能降低')],
  [["time", "timetz", "interval"], t('按文本保存')],
  [["bit", "bit varying", "varbit"], t('位串按文本')],
  [["xml", "geometry", "geography"], t('按文本保存')],
  [["unsigned"], t('可能溢出')],
]

// ── 结构类字段展开草稿（只读建议，不写规则）──────────────────────────────────
const expansionOpen = ref(false)
const expansionLoading = ref(false)
const expansionDraft = ref(null)
const expansionMessage = ref('')

async function openExpansionDraft(field = {}) {
  const datasourceId = Number(currentTarget.value?.datasourceId || 0)
  const projectId = Number(props.projectId)
  const tableName = String(currentTarget.value?.tableName || '')
  const fieldName = String(field?.name || '')
  if (!datasourceId || !projectId || !tableName || !fieldName) return
  expansionOpen.value = true
  expansionLoading.value = true
  expansionDraft.value = null
  expansionMessage.value = ''
  try {
    const response = await api.dataAccess.structuredExpansionAdvice(datasourceId, projectId, {
      table_name: tableName,
      field_name: fieldName,
    })
    const payload = response?.data || response || {}
    expansionDraft.value = payload
    expansionMessage.value = String(payload.message || '')
  } catch (error) {
    expansionMessage.value = t('展开建议获取失败：{0}', [error?.message || error])
  } finally {
    expansionLoading.value = false
  }
}

function emitExcludeFromSync(field = {}) {
  emit('exclude-from-sync', {
    datasourceId: Number(currentTarget.value?.datasourceId || 0),
    tableName: String(currentTarget.value?.tableName || ''),
    fieldName: String(field?.name || ''),
  })
}

/**
 * 字段的值域画像摘要（一行小字）：关系型/在线源是**受控采样画像**（写 `columns[].value_profile`），
 * 文件源是**全量标签**（`type_evidence.value_tags`）。如实标注依据与样本规模。
 */
function fieldValueProfile(field = {}) {
  const profile = columnVerdict(field)?.value_profile
  if (!profile) return ''
  const parts = [String(profile.basis || '') === 'controlled_sample' ? t('采样画像') : t('全量画像')]
  if (profile.null_rate !== undefined && profile.null_rate !== null) {
    parts.push(t('空率 {0}%', [Math.round(Number(profile.null_rate) * 100)]))
  }
  if (profile.distinct_ratio !== undefined && profile.distinct_ratio !== null) {
    parts.push(t('去重 {0}%', [Math.round(Number(profile.distinct_ratio) * 100)]))
  }
  if (profile.enum_suspected) {
    parts.push(t('疑似枚举 {0} 值', [(profile.enum_values || []).length]))
  }
  if (profile.range && (profile.range.min !== undefined || profile.range.max !== undefined)) {
    parts.push(t('范围 {0}~{1}', [profile.range.min, profile.range.max]))
  }
  if (profile.sampled_rows) {
    parts.push(t('样本 {0} 行', [profile.sampled_rows]))
  }
  return parts.join(' · ')
}

function dispositionShortLabel(disposition = {}) {
  if (disposition.disposition === 'excluded') return t('不参与同步')
  if (disposition.disposition === 'unknown') return t('类型未识别')
  const base = String(disposition.raw || '').split('(', 1)[0].trim().toLowerCase()
  for (const [keys, label] of DISPOSITION_RAW_LABELS) {
    if (keys.some(key => base === key || base.endsWith(` ${key}`))) return t(label)
  }
  return t('有损')
}

/** 字段的类型处置（只在"有损 / 不参与同步 / 未识别"时返回，用于字段行标记）。 */
function fieldDisposition(field = {}) {
  const disposition = columnVerdict(field)?.source_disposition
  const kind = String(disposition?.disposition || '').trim()
  if (!['lossy', 'excluded', 'unknown'].includes(kind)) return null
  return {
    kind,
    label: dispositionShortLabel(disposition),
    note: String(disposition?.note || '').trim(),
    tone: kind === 'excluded' ? 'red' : (kind === 'unknown' ? 'default' : 'orange'),
    excludeHint: kind === 'excluded'
      ? t('该字段不适合按文本同步：标记为不参与下游（不进建模范围，也就不会同步）')
      : t('如果这个字段确实不需要进入下游，标记为不参与下游'),
  }
}

// 治理类型 → 用户可读中文（弹框里不再直接暴露 varchar/text/double 这类内部词）
const TYPE_DISPLAY_LABELS = {
  varchar: t('文本'),
  text: t('长文本'),
  int: t('整数'),
  bigint: t('长整数'),
  double: t('小数'),
  decimal: t('精确小数'),
  date: t('日期'),
  timestamp: t('时间'),
  boolean: t('是/否'),
  numeric: t('数值'),
  string: t('文本'),
}

function typeDisplayLabel(value) {
  const key = String(value || '').trim().toLowerCase()
  if (!key) return ''
  const base = key.replace(/\(\d+\)$/, '')
  return TYPE_DISPLAY_LABELS[base] || value
}

// 身份就绪结论文案（与后端 source_identity_readiness.build_identity_readiness 的 conclusion 对齐）
const IDENTITY_CONCLUSION_LABELS = {
  declared: t('已指定主键'),
  // 采样型来源（关系型/在线）：平台不落业务行，只能给"样本内唯一"的**提示级**结论
  sampled_source_hint: t('样本内唯一（提示）'),
  sampled_source: t('按来源声明'),
  candidate_single: t('有推荐字段（单字段唯一）'),
  candidate_composite: t('有推荐字段（组合唯一）'),
  no_stable_identity: t('找不到唯一标识'),
  empty_table: t('空表'),
  no_columns: t('没有可分析的列'),
  unscanned: t('未分析'),
}

const IDENTITY_CONCLUSION_TONES = {
  declared: 'green',
  sampled_source_hint: 'blue',
  sampled_source: 'default',
  candidate_single: 'blue',
  candidate_composite: 'blue',
  no_stable_identity: 'orange',
  empty_table: 'default',
  no_columns: 'default',
  unscanned: 'default',
}

const TYPE_FAMILY_OPTIONS = [
  { value: 'text', label: t('文本') },
  { value: 'identifier', label: t('数字标识') },
  { value: 'numeric', label: t('数值') },
  { value: 'date', label: t('日期') },
  { value: 'timestamp', label: t('时间戳') },
  { value: 'boolean', label: t('布尔') },
]

const datasourceOptions = computed(() => {
  const seen = new Map()
  for (const table of props.tables || []) {
    if (!table?.datasourceId) continue
    if (!seen.has(table.datasourceId)) {
      seen.set(table.datasourceId, {
        value: table.datasourceId,
        label: table.datasourceName || t('数据来源 {0}', [table.datasourceId]),
      })
    }
  }
  return Array.from(seen.values())
})

const tableOptions = computed(() => (props.tables || [])
  .filter(table => String(table?.datasourceId) === String(selectedDatasourceId.value))
  .map(table => ({
    value: table.tableName,
    label: table.tableRef && table.tableRef !== table.tableName
      ? `${table.tableRef}（${table.tableName}）`
      : table.tableName,
  })))

function familyFromColumn(column = {}) {
  const semantics = column.type_semantics
  if (semantics && typeof semantics === 'object' && semantics.family) return String(semantics.family)
  const rawType = String(column.type || column.data_type || '').toLowerCase()
  if (['int', 'bigint', 'integer', 'long'].includes(rawType)) return 'numeric'
  if (rawType === 'date') return 'date'
  if (['datetime', 'timestamp', 'time'].includes(rawType)) return 'timestamp'
  if (['bool', 'boolean'].includes(rawType)) return 'boolean'
  if (['number', 'double', 'float', 'decimal', 'numeric'].includes(rawType)) return 'numeric'
  return 'text'
}

function evidenceInfo(column = {}) {
  const evidence = column.type_evidence
  if (!evidence || typeof evidence !== 'object') return { status: '', recommended: '', samples: [] }
  return {
    status: String(evidence.status || ''),
    recommended: String(evidence.recommended_type || ''),
    samples: Array.isArray(evidence.sample_values) ? evidence.sample_values : [],
  }
}

function isPrimaryKey(fieldName) {
  return primaryKeyFields.value.includes(fieldName)
}

// ── 类型裁决结果展示（只读，2026-10-11）────────────────────────────────────
// 口径：类型由系统自动裁决，用户不裁决；界面只做「复核 / 想改才改」。
// `review_reasons` 非空 = 真冲突，需要人看（挂「需复核」标记）；
// `ai_reasons` 非空 = 归 AI 补判，只做弱提示，不打扰用户。
function isDdlDatasource() {
  const type = String(currentTarget.value?.datasourceType || '').trim().toLowerCase()
  return DDL_DATASOURCE_TYPES.includes(type)
}

const canRepairByValueProfile = computed(() => {
  const type = String(currentTarget.value?.datasourceType || '').trim().toLowerCase()
  return VALUE_REPAIR_DATASOURCE_TYPES.includes(type)
})

const typeRepairHint = computed(() => {
  if (!canRepairByValueProfile.value) {
    return t('关系型数据来源的类型来自 DDL（权威），无需按值域重新确认')
  }
  if (!fields.value.length) return t('本表没有可确认的字段')
  return t('按实际数据重新确认本表 {0} 列；任一列不一致则整批不修改', [fields.value.length])
})

const currentTablePendingReviewCount = computed(() => {
  const table = currentTableReadiness.value
  const byTable = Number(table?.pending_review_count || 0)
  if (Number.isFinite(byTable) && byTable > 0) return byTable
  return 0
})

function columnVerdict(field = {}) {
  const key = String(field?.name || '').trim().toLowerCase()
  return key ? (readinessColumns.value[key] || null) : null
}

function verdictText(field = {}) {
  if (isDdlDatasource()) return t('来自 DDL，无需确认')
  const verdict = columnVerdict(field)
  if (!verdict) {
    // 摘要不可用（接口失败降级）时退回字段自带的依据状态，至少不让用户看到空白
    const status = String(edits[field.name]?.evidenceStatus || '').trim()
    return status ? t('依据：{0}', [EVIDENCE_STATUS_LABELS[status] || status]) : ''
  }
  const parts = [
    t('类型来源：{0}', [DECISION_SOURCE_LABELS[verdict.decision_source] || verdict.decision_source || t('未知')]),
    t('依据：{0}', [EVIDENCE_STATUS_LABELS[verdict.evidence_status] || t('未标注')]),
  ]
  const adjudicated = String(verdict.adjudicated_type || '').trim()
  const currentType = String(edits[field.name]?.dataType || field.type || '').trim()
  if (adjudicated && adjudicated.toLowerCase() !== currentType.toLowerCase()) {
    parts.push(t('系统建议：{0}', [typeDisplayLabel(adjudicated)]))
  }
  const aligned = verdict.auto_aligned
  if (aligned && (aligned.from || aligned.to)) {
    const reason = String(aligned.reason || '').trim()
    parts.push(reason
      ? t('系统已自动对齐：{0} → {1}（{2}）', [aligned.from || '?', aligned.to || '?', reason])
      : t('系统已自动对齐：{0} → {1}', [aligned.from || '?', aligned.to || '?']))
  }
  return parts.join(' · ')
}

function reviewReasonText(field = {}) {
  const verdict = columnVerdict(field)
  const reasons = Array.isArray(verdict?.review_reasons) ? verdict.review_reasons : []
  if (!reasons.length) return ''
  return reasons.map(reason => REVIEW_REASON_LABELS[reason] || reason).join('、')
}

function aiReasonText(field = {}) {
  const verdict = columnVerdict(field)
  const reasons = Array.isArray(verdict?.ai_reasons) ? verdict.ai_reasons : []
  if (!reasons.length) return ''
  return t('依据不足，已交 AI 复核（{0}）', [reasons.map(reason => AI_REASON_LABELS[reason] || reason).join('、')])
}

/** 关系型数据来源的类型来自 DDL（权威）：不挂待确认/待复核标记。 */
function showReviewMark(field = {}) {
  return !isDdlDatasource() && Boolean(reviewReasonText(field))
}

function showAiHint(field = {}) {
  return !isDdlDatasource() && Boolean(aiReasonText(field))
}

function hasVerdictLine(field = {}) {
  return Boolean(verdictText(field) || showReviewMark(field) || showAiHint(field))
}

/**
 * 行内裁决行的**显示条件**（2026-10-11 布局降噪）：正常列（依据确认、无自动对齐）不再占一行，
 * 完整"定稿来源/依据"收进类型选择的 tooltip；只有"真需要看"的情况才展开：
 * 「需复核」「依据不足（已交 AI）」「系统已自动对齐过」，以及关系型源的 DDL 说明。
 */
function showVerdictLine(field = {}) {
  if (isDdlDatasource()) return true
  return showReviewMark(field) || showAiHint(field) || Boolean(columnVerdict(field)?.auto_aligned)
}

// 主键选择器（左栏直接改，2026-10-11 用户要求）：选项来自本表字段，
// 与右侧字段表的勾选框共用同一份 primaryKeyFields（两处入口、一份状态）。
const primaryKeyOptions = computed(() => (
  fields.value
    .filter(field => field?.name)
    .map(field => ({
      value: field.name,
      label: field.display_name ? `${field.name}（${field.display_name}）` : field.name,
    }))
))

const recommendedCandidateText = computed(() => {
  const candidate = identityCandidates.value[0]
  if (!candidate) return ''
  const columns = (candidate.columns || []).join(' + ')
  return candidate.kind === 'single'
    ? t('{0}（单字段唯一）', [columns])
    : t('{0}（组合唯一）', [columns])
})

function onPrimaryKeySelectionChange(values) {
  const next = Array.isArray(values) ? values.filter(Boolean) : []
  // 两处入口共用同一状态：这里直接整体替换，右侧字段表的勾选会同步
  const previous = [...primaryKeyFields.value]
  next.forEach(name => {
    if (!previous.includes(name)) togglePrimaryKey(name, true)
  })
  previous.forEach(name => {
    if (!next.includes(name)) togglePrimaryKey(name, false)
  })
}

function removePrimaryKey(fieldName) {
  togglePrimaryKey(fieldName, false)
}

// 治理类型 → 类型族（用于判断"系统建议"与"当前选择"是否真的不同）
const TYPE_FAMILY_OF = {
  varchar: 'text', text: 'text', string: 'text',
  int: 'numeric', bigint: 'numeric', double: 'numeric', decimal: 'numeric', numeric: 'numeric',
  date: 'temporal', timestamp: 'temporal',
  boolean: 'boolean',
}

function typeFamilyOf(value) {
  const key = String(value || '').trim().toLowerCase().replace(/\(\d+\)$/, '')
  return TYPE_FAMILY_OF[key] || key
}

/**
 * 系统建议的类型与"当前选择"是否不同（2026-10-11 用户现场反问的点）。
 * 按**类型族**比较：varchar 与 text、int 与 bigint 属同族，族相同就不再提示"不一致"，
 * 否则每行都会因为字面差异（varchar vs text）误报冲突。
 */
function recommendedDiffers(field = {}) {
  const verdict = columnVerdict(field)
  // 就绪摘要可用时以它为准（它已经把"类型与数据一致"的情况排除在待复核之外）
  if (verdict) {
    const reasons = Array.isArray(verdict.review_reasons) ? verdict.review_reasons : []
    if (!reasons.length) return false
  }
  const recommended = String(edits[field.name]?.recommended || '').trim()
  if (!recommended) return false
  const current = String(edits[field.name]?.family || field.type || '').trim()
  if (!current) return true
  return typeFamilyOf(recommended) !== typeFamilyOf(current)
}

// ── 唯一标识（主键候选，2026-10-11）────────────────────────────────────────
// 口径：文件型数据来源经常没有主键，而"没有可执行身份规则"会在发布/同步时硬阻断，
// 所以要前置到接入阶段解决。类型与身份都由系统给结论，用户只做「复核 / 采用候选」。
// 全量扫描（scan=true）按已落库的全部行统计唯一性，整个数据来源一起扫，耗时；
// 因此弹框默认只拉 scan=false（声明主键），用户点「扫描全量」才真扫。
//
// 用户 2026-10-14（两件）：
//  ① **证据门槛**：`扫描依据 1 行` 这种致命弱点原来埋在括注里，旁边就是「采用推荐」大按钮 ⇒
//     行数 < 20 时结论旁直接标「依据偏弱」，并且采用前**必须过一道确认**（后端 `MIN_SAMPLE_ROWS_FOR_HINT`
//     就是这个口径：样本太小"非空且唯一"几乎必然成立，拿它拍板会误导）。
//  ② **采用后的回执**：采用成功后在卡片里留一行"已采用 X、已写审计可回滚、徽标会消失"，
//     让用户看得出这一下**生效了**（原来只有一条 3 秒就消失的 toast）。
const identityCandidates = computed(() => (
  Array.isArray(identityReadiness.value?.candidates) ? identityReadiness.value.candidates : []
))

/** 全量扫描扫到的行数（0 = 还没扫过，结论只能来自声明或采样）。 */
const identityEvidenceRows = computed(() => Number(identityReadiness.value?.evidence?.scanned_rows || 0))

/**
 * 证据偏弱：有候选、但扫到的行数 < 20。
 * ⚠️ 这不是"禁止采用"——小表（例如 4 行的计量点）本来就只有这么多行，采用是合理的；
 * 门槛的作用是**让用户意识到结论的说服力有限**，并在采用前明确点一次。
 */
const identityEvidenceThin = computed(() => (
  !isDdlDatasource()
  && identityCandidates.value.length > 0
  && identityEvidenceRows.value > 0
  && identityEvidenceRows.value < 20
))

/** 采用成功后的回执（见上面 ②）。 */
const identityAdoptedReceipt = ref(null)

const identityConclusionLabel = computed(() => {
  const conclusion = String(identityReadiness.value?.conclusion || '')
  if (isDdlDatasource()) return t('主键来自 DDL')
  return IDENTITY_CONCLUSION_LABELS[conclusion] || t('尚未扫描')
})

const identityConclusionTone = computed(() => {
  if (isDdlDatasource()) return 'green'
  const conclusion = String(identityReadiness.value?.conclusion || '')
  return IDENTITY_CONCLUSION_TONES[conclusion] || 'default'
})

const identityEvidenceText = computed(() => {
  if (isDdlDatasource()) return ''
  const evidence = identityReadiness.value?.evidence || {}
  const rows = Number(evidence.scanned_rows || 0)
  const columns = Number(evidence.scanned_columns || 0)
  if (rows > 0) return t('扫描依据：{0} 行 × {1} 列（非空且去重后唯一才算候选）', [rows, columns])
  const declared = Array.isArray(identityReadiness.value?.declared_primary_key)
    ? identityReadiness.value.declared_primary_key
    : []
  if (declared.length) return t('已指定主键：{0}', [declared.join('、')])
  return t('尚未分析：点「分析全量数据」按已导入的全部数据统计唯一性')
})

/** 采样型来源（关系型/在线）的结论：提示级，不参与自动定稿。 */
const isSampledIdentity = computed(() => (
  ['sampled_source', 'sampled_source_hint'].includes(String(identityReadiness.value?.conclusion || ''))
))

const sampledIdentityNote = computed(() => {
  const evidence = identityReadiness.value?.evidence || {}
  const note = String(evidence.note || '').trim()
  return note || t('平台对关系型/在线来源只做受控采样、不保存业务行，因此主键结论只能到"样本内唯一"这一级；发布前请用全量数据确认。')
})

const identityHint = computed(() => {
  if (isDdlDatasource()) return t('关系型数据来源的主键来自 DDL（权威），不需要在这里推断')
  // 身份扫描是整个数据来源一起扫，耗时与全部表的行数、列数相关
  return t('按已落库的全部数据统计唯一性（整个数据来源一起扫，宽表多时可能耗时数十秒）')
})

/** 拉身份就绪摘要：`scan=false` 轻量，`scan=true` 全量扫描（会写会话缓存给树徽标复用）。 */
async function loadIdentityReadiness({ scan = false } = {}) {
  const target = currentTarget.value
  const projectId = Number(props.projectId)
  const datasourceId = Number(target?.datasourceId)
  if (isDdlDatasource() || !datasourceId || !Number.isFinite(projectId) || !projectId) return
  const requestId = ++identityRequestId
  if (scan) identityScanning.value = true
  else identityLoading.value = true
  try {
    const response = await api.dataAccess.fetchSourceIdentityReadiness(datasourceId, projectId, { scan })
    if (requestId !== identityRequestId) return
    // 已经全量扫描过就以扫描结果为准：`scan=false` 只回传声明，会丢掉刚扫出来的候选，
    // 让「采用候选」按钮忽明忽暗（2026-10-11 真机踩到），这里统一"扫过就用扫过的"。
    const payload = unwrapPayload(scan ? response : (getIdentityScanResult(datasourceId) || response))
    identitySummary.value = payload?.summary || null
    const tableName = String(target.tableName || '').trim().toLowerCase()
    identityReadiness.value = (Array.isArray(payload?.tables) ? payload.tables : [])
      .find(item => String(item?.table_name || '').trim().toLowerCase() === tableName) || null
    // 全量扫描结果缓存到会话：数据来源树徽标（N 表身份未定 / 主键候选待采用）复用它
    if (scan) {
      setIdentityScanResult(datasourceId, payload)
      // 扫完立刻让壳重建资源树：徽标从「N 表身份未扫描」换成真实的候选/无身份数字
      emit('refresh-requested', { datasourceId, tableName: target.tableName })
    }
  } catch (error) {
    if (requestId !== identityRequestId) return
    identityReadiness.value = null
    console.warn('Failed to load source identity readiness:', error)
  } finally {
    if (requestId === identityRequestId) {
      identityScanning.value = false
      identityLoading.value = false
    }
  }
}

/** 采用候选键为主键声明（写审计，可回滚），并同步弹框内的主键勾选与树徽标。 */
async function adoptIdentityCandidate(candidate = null) {
  const target = currentTarget.value
  if (!target?.datasourceId || !target.tableName || !props.projectId) return
  // 证据弱（只扫到 n 行）时先让用户明确点一次：结论要用于"发布同步的唯一标识"，不能悄悄拍板
  if (identityEvidenceThin.value) {
    const confirmed = await new Promise(resolve => {
      Modal.confirm({
        title: t('这条主键结论的依据偏弱'),
        content: t('这张表只扫到 {0} 行数据 —— 行数很少时「唯一」几乎必然成立，说明不了真实业务里的唯一性。仍然把它设为该表主键吗？（也可以先补数据，再点「分析全量数据」）', [identityEvidenceRows.value]),
        okText: t('仍然采用'),
        okType: 'danger',
        cancelText: t('先不采用'),
        onOk: () => resolve(true),
        onCancel: () => resolve(false),
      })
    })
    if (!confirmed) return
  }
  const picked = Array.isArray(candidate?.columns) && candidate.columns.length
    ? candidate.columns.map(String)
    : identityCandidates.value[0]?.columns?.map(String) || []
  applyingIdentity.value = true
  try {
    const response = await api.dataAccess.applySourceIdentityCandidate(
      Number(target.datasourceId),
      picked.length
        ? { table_name: target.tableName, columns: picked }
        : { table_name: target.tableName },
      Number(props.projectId),
    )
    const data = unwrapPayload(response)
    const applied = Array.isArray(data?.primary_key) && data.primary_key.length
      ? data.primary_key.map(String)
      : picked
    if (!applied.length) {
      message.warning(t('没有可用候选键，未做任何修改'))
      return
    }
    primaryKeyFields.value = [...applied]
    initialPrimaryKey.value = [...applied]
    target.primary_key = [...applied]
    // 扫描缓存同步标成"已声明"，否则树徽标/弹框会继续把它算成"候选待采用"
    markIdentityTableDeclared(Number(target.datasourceId), target.tableName, applied)
    // 采用回执（见 `identityAdoptedReceipt` 注释）：留一行看得见的"生效了"
    identityAdoptedReceipt.value = { columns: [...applied], tableName: target.tableName, at: Date.now() }
    message.success(t('已把 {0} 设为「{1}」的主键', [applied.join('、'), target.tableName]))
    await loadIdentityReadiness({ scan: false })
    emit('refresh-requested', { datasourceId: Number(target.datasourceId), tableName: target.tableName })
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('采用候选主键失败'))
  } finally {
    applyingIdentity.value = false
  }
}

/** 拉取类型就绪摘要（与数据来源树徽标同源）；失败静默降级，不让弹框不可用。 */
async function loadTypeReadiness() {
  const target = currentTarget.value
  const projectId = Number(props.projectId)
  const datasourceId = Number(target?.datasourceId)
  if (!datasourceId || !Number.isFinite(projectId) || !projectId) return
  const requestId = ++readinessRequestId
  try {
    const response = await api.dataAccess.fetchSourceTypeReadiness(datasourceId, projectId, target.tableName)
    if (requestId !== readinessRequestId) return
    readiness.value = unwrapPayload(response)
    applyReadinessToCurrentTable()
  } catch (error) {
    if (requestId !== readinessRequestId) return
    readiness.value = null
    readinessColumns.value = {}
    currentTableReadiness.value = null
    console.warn('Failed to load source type readiness:', error)
  }
}

/** 把整份摘要里"当前表"的那一段铺进视图（徽标数字与逐列标记同源）。 */
function applyReadinessToCurrentTable() {  const tableName = String(currentTarget.value?.tableName || '').trim().toLowerCase()
  const tables = Array.isArray(readiness.value?.tables) ? readiness.value.tables : []
  const table = tables.find(item => String(item?.table_name || '').trim().toLowerCase() === tableName) || null
  currentTableReadiness.value = table
  const map = {}
  for (const column of (Array.isArray(table?.columns) ? table.columns : [])) {
    const key = String(column?.name || '').trim().toLowerCase()
    if (key) map[key] = column
  }
  readinessColumns.value = map
  // 裁决后的当前类型以摘要为准（批量确认后无需重开弹框即可看到新类型）
  for (const field of fields.value) {
    const verdict = map[String(field.name || '').trim().toLowerCase()]
    const currentType = String(verdict?.current_type || '').trim()
    if (currentType) field.type = currentType
  }
}

/** 批量按值域画像重新确认本表全部列（不传 family = 用画像推荐类型）；整批不写就如实提示。 */async function confirmTypesByValueProfile() {
  const target = currentTarget.value
  if (!target?.datasourceId || !target.tableName || !props.projectId) return
  const repairs = fields.value
    .map(field => ({ table_name: target.tableName, field_name: field.name }))
    .filter(item => item.field_name)
  if (!repairs.length) {
    message.warning(t('本表没有可确认的字段'))
    return
  }
  repairingTypes.value = true
  try {
    const response = await api.dataAccess.updateFileTableColumnTypesBatch(
      Number(target.datasourceId),
      { repairs },
      Number(props.projectId),
    )
    const data = unwrapPayload(response)
    if (data.applied) {
      const updated = Array.isArray(data.updated_fields) ? data.updated_fields : []
      const cascaded = updated.reduce(
        (sum, item) => sum + Number(item?.cascade?.updated_attribute_count || 0),
        0,
      )
      message.success(cascaded > 0
        ? t('已按值域画像重新确认 {0} 列的类型，并已对齐 {1} 个本体属性，需要重新发布', [updated.length, cascaded])
        : t('已按值域画像重新确认 {0} 列的类型', [updated.length]))
    } else {
      const first = (Array.isArray(data.rejected_repairs) ? data.rejected_repairs[0] : null) || {}
      const reason = String(first?.reason || '').trim()
      const recommended = String(first?.type_evidence?.recommended_type || '').trim()
      const where = first?.field_name
        ? t('（首个不合格字段：{0}）', [first.field_name])
        : ''
      message.warning(reason
        ? t('整批未修改：{0}{1}', [reason, where])
        : t('整批未修改：有字段与值域画像推荐类型（{0}）不一致{1}', [recommended || t('未知'), where]))
    }
    // 刷新视图：弹框内依据/类型重取摘要，树上徽标交给壳重新拉资源
    await loadTypeReadiness()
    emit('refresh-requested', {
      datasourceId: Number(target.datasourceId),
      tableName: target.tableName,
    })
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('按值域重新确认失败'))
  } finally {
    repairingTypes.value = false
  }
}

function togglePrimaryKey(fieldName, checked) {
  if (checked) {
    if (!primaryKeyFields.value.includes(fieldName)) {
      primaryKeyFields.value = [...primaryKeyFields.value, fieldName]
    }
  } else {
    primaryKeyFields.value = primaryKeyFields.value.filter(name => name !== fieldName)
  }
}

// ── 字段级取值契约（关联键取值，2026-10-23）──────────────────────────────────
// 数据来源物化层设置：关系连接/对象身份解析时，如何从嵌套值（如明道「关联记录」
// `[{sid,name}]`）里取键。不改变原始值，也不影响展示/文本映射。
const bindingEditor = reactive({
  open: false,
  field: null,
  mode: 'auto',
  keyPath: '',
  saving: false,
  loadingSamples: false,
})
const BINDING_KEY_SUGGESTIONS = ['[*].sid', '[*].id', '[*].key', '[*].value', '$[0].name', '$.id']

function parseBindingSample(value) {
  if (typeof value !== 'string') return value
  const text = value.trim()
  if (!text || !['[', '{'].includes(text[0])) return value
  try { return JSON.parse(text) } catch { return value }
}

function bindingPathTokens(path) {
  const raw = String(path || '').trim().replace(/^\$/, '')
  const tokens = []
  const re = /\.?([^.\[\]]+)|\[(\d+|\*)\]/g
  let match
  while ((match = re.exec(raw))) {
    if (match[2] !== undefined) tokens.push(match[2] === '*' ? '*' : Number(match[2]))
    else if (match[1]) tokens.push(match[1])
  }
  return tokens
}

function resolveBindingSample(rawValue, mode, keyPath) {
  let value = parseBindingSample(rawValue)
  const keyPriority = ['sid', 'id', 'uuid', 'code', 'key', 'value', 'rowid', '_id']
  const pickFromObject = item => {
    if (!item || typeof item !== 'object' || Array.isArray(item)) return ''
    for (const key of keyPriority) {
      if (item[key] !== undefined && item[key] !== null && String(item[key]).trim()) return String(item[key]).trim()
    }
    return ''
  }
  if (mode === 'path') {
    let current = [value]
    for (const token of bindingPathTokens(keyPath)) {
      const next = []
      for (const item of current) {
        if (token === '*') {
          if (Array.isArray(item)) next.push(...item)
        } else if (typeof token === 'number') {
          if (Array.isArray(item) && item[token] !== undefined) next.push(item[token])
        } else if (item && typeof item === 'object' && item[token] !== undefined) {
          next.push(item[token])
        }
      }
      current = next
    }
    return current.map(item => String(item ?? '').trim()).filter(Boolean)
  }
  if (Array.isArray(value)) return value.map(pickFromObject).filter(Boolean)
  if (value && typeof value === 'object') {
    const picked = pickFromObject(value)
    return picked ? [picked] : []
  }
  return value === undefined || value === null || String(value).trim() === '' ? [] : [String(value).trim()]
}

function bindingPreviewRows(field) {
  return (field?.samples || []).slice(0, 5).map(raw => ({
    raw: typeof raw === 'string' ? raw : JSON.stringify(raw),
    resolved: resolveBindingSample(raw, bindingEditor.mode, bindingEditor.keyPath),
  }))
}

function fieldHasNestedValue(field) {
  if (field?.value_binding) return true
  return (field?.samples || []).some(raw => {
    const value = parseBindingSample(raw)
    return value && typeof value === 'object'
  })
}

function fieldBindingSummary(field) {
  const binding = field?.value_binding
  if (!binding) return ''
  const path = String(binding.key_path || binding.path || '').trim()
  return path ? t('关联键：{0}', [path]) : ''
}

function openBindingEditor(field) {
  bindingEditor.open = true
  bindingEditor.field = field
  bindingEditor.mode = field?.value_binding?.key_path ? 'path' : 'auto'
  bindingEditor.keyPath = String(field?.value_binding?.key_path || '')
  void loadBindingSamples(field)
}

async function loadBindingSamples(field) {
  if (!field || (field.samples && field.samples.length)) return
  const target = currentTarget.value
  if (!target?.datasourceId || !target?.tableName || !props.projectId) return
  bindingEditor.loadingSamples = true
  try {
    const response = await api.dataAccess.previewData(Number(target.datasourceId), {
      project_id: Number(props.projectId),
      table_name: String(target.tableName),
      table_ref: String(target.tableRef || target.tableName),
      limit: 30,
    })
    const data = unwrapPayload(response)
    const rows = Array.isArray(data?.rows) ? data.rows : []
    const keys = new Set([
      String(field.name || ''),
      String(field.raw_alias || ''),
      String(field.display_name || ''),
    ].filter(Boolean))
    field.samples = rows
      .map(row => {
        if (!row || typeof row !== 'object') return undefined
        for (const key of keys) {
          if (Object.prototype.hasOwnProperty.call(row, key)) return row[key]
        }
        return undefined
      })
      .filter(value => value !== undefined && value !== null && String(value).trim() !== '')
  } catch {
    // 预览失败不阻断保存；用户仍可按路径保存，校验/同步时以真实数据为准。
  } finally {
    bindingEditor.loadingSamples = false
  }
}

async function saveFieldBinding(clear = false) {
  const field = bindingEditor.field
  const target = currentTarget.value
  if (!field || !target) return
  const datasourceId = Number(target.datasourceId || 0)
  const tableName = String(target.tableRef || target.tableName || '')
  const projectId = Number(props.projectId || 0)
  if (!datasourceId || !tableName || !projectId) {
    message.error(t('缺少数据来源/表/项目信息，无法保存'))
    return
  }
  if (!clear && bindingEditor.mode === 'path' && !bindingEditor.keyPath.trim()) {
    message.warning(t('请填写取值路径，例如 [*].sid'))
    return
  }
  bindingEditor.saving = true
  try {
    const payload = clear
      ? { clear: true }
      : bindingEditor.mode === 'path'
        ? { key_path: bindingEditor.keyPath.trim() }
        : { clear: true }
    const response = await api.dataAccess.updateFieldValueBinding(datasourceId, tableName, field.name, payload, projectId)
    const data = response?.data && typeof response.data === 'object' ? response.data : response
    field.value_binding = data?.value_binding && typeof data.value_binding === 'object'
      ? { ...data.value_binding }
      : (clear || bindingEditor.mode === 'auto' ? null : { key_path: bindingEditor.keyPath.trim(), source: 'manual' })
    bindingEditor.open = false
    message.success(clear || bindingEditor.mode === 'auto'
      ? t('已恢复自动识别；重新校验关系或生成同步计划后生效')
      : t('已保存关联键取值；重新校验关系或生成同步计划后生效'))
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('保存关联键取值失败'))
  } finally {
    bindingEditor.saving = false
  }
}

function loadTarget(target) {
  if (!target) return
  currentTarget.value = target
  selectedDatasourceId.value = target.datasourceId
  selectedTableName.value = target.tableName
  tableCommentInput.value = target.tableComment || ''
  const pk = Array.isArray(target.primary_key) ? target.primary_key.map(String) : []
  primaryKeyFields.value = [...pk]
  initialPrimaryKey.value = [...pk]
  const columns = Array.isArray(target.columns) ? target.columns : []
  fields.value = columns
    .filter(column => column && !column.synthetic && (column.name || column.field_name))
    .map(column => ({
      name: String(column.name || column.field_name),
      type: column.type || column.data_type || '',
      display_name: column.display_name || column.comment || '',
      semantic_description: column.semantic_description || '',
      family: familyFromColumn(column),
      evidenceStatus: evidenceInfo(column).status,
      recommended: evidenceInfo(column).recommended,
      samples: evidenceInfo(column).samples,
      // 字段级取值契约（API 嵌套关联记录等）：后端识别时自动生成，用户可覆盖。
      // 这里必须透传，否则弹框看不到已检测结果，也没法在编辑后回显。
      value_binding: column.value_binding && typeof column.value_binding === 'object'
        ? { ...column.value_binding }
        : null,
      raw_alias: String(column?.metadata?.raw?.alias || column?.source_key || '').trim(),
    }))
  Object.keys(edits).forEach(key => delete edits[key])
  for (const field of fields.value) {
    const evidenceHint = field.samples && field.samples.length
      ? t('样例值：{0}', [field.samples.slice(0, 5).map(value => String(value)).join('、')])
      : ''
    edits[field.name] = {
      display_name: field.display_name || '',
      semantic_description: field.semantic_description || '',
      family: field.family,
      initialFamily: field.family,
      dataType: field.type || '',
      evidenceStatus: field.evidenceStatus,
      recommended: field.recommended,
      evidenceHint,
    }
  }
  // 换表/换数据来源：先清掉上一张表的裁决信息，再按新目标拉摘要
  readiness.value = null
  readinessColumns.value = {}
  currentTableReadiness.value = null
  void loadTypeReadiness()
  // 身份就绪：只拉声明（scan=false），要看候选得由用户点「扫描全量」
  identityReadiness.value = null
  identitySummary.value = null
  void loadIdentityReadiness({ scan: false })
  // 切换栏的脏基线：等这一轮装载（含自动预填）落定后再记，否则"打开即判脏"（踩过）
  navBaseline.value = ''
  nextTick(() => { navBaseline.value = navSnapshot() })
}

function onDatasourceChange() {
  const first = (props.tables || []).find(table => String(table?.datasourceId) === String(selectedDatasourceId.value))
  if (!first) return
  selectedTableName.value = first.tableName
  loadTarget(first)
}

function onTableChange() {
  const table = (props.tables || []).find(
    item => String(item?.datasourceId) === String(selectedDatasourceId.value) && item.tableName === selectedTableName.value,
  )
  if (!table) return
  loadTarget(table)
}

// ── 左栏：本数据来源的表清单（用户 2026-10-14）─────────────────────────────────
// 与「编辑关系 / 编辑对象」的切换栏同构：搜一条、点一条、改完接着下一条；
// 状态徽标用表目标里的 `primary_key`（与弹框内主键区、数据来源树徽标同一份事实，不另算）。
const navSearch = ref('')
const navTables = computed(() => (props.tables || [])
  .filter(table => String(table?.datasourceId) === String(selectedDatasourceId.value))
  .map(table => ({
    key: String(table.tableName || ''),
    label: table.tableRef && table.tableRef !== table.tableName
      ? `${table.tableRef}（${table.tableName}）`
      : String(table.tableName || ''),
    subtitle: String(table.tableComment || ''),
    hasPrimaryKey: Array.isArray(table.primary_key) && table.primary_key.length > 0,
  }))
  .filter(item => item.key))
const navFilteredTables = computed(() => {
  const keyword = navSearch.value.trim().toLowerCase()
  if (!keyword) return navTables.value
  return navTables.value.filter(item => (
    `${item.label} ${item.subtitle} ${item.key}`.toLowerCase().includes(keyword)
  ))
})
/** 切表前先看有没有未保存的改动（与关系/对象切换栏同一口径：不静默丢改动）。
 *  ⚠️ 不能用"`edits` 有没有 key"判脏：`loadTarget` 会给**每个字段**建一条编辑态（推荐类型/展示名等），
 *  所以 key 数恒 > 0 ⇒ 一打开就"脏"、每次切表都弹确认、还切不动（这是本轮真机踩到的：
 *  左栏点第二条表没反应，弹的是"这张表的改动还没保存"）。改成**载入后快照基线**，
 *  与关系/属性弹框的 `ready` 口径一致（自动预填不算用户改动）。 */
const navBaseline = ref('')
function navSnapshot() {
  return JSON.stringify({
    comment: String(tableCommentInput.value || ''),
    pk: [...(primaryKeyFields.value || [])].map(String).sort(),
    fields: (fields.value || []).map(field => ({
      name: String(field.name || ''),
      type: String(edits[field.name]?.dataType ?? field.type ?? ''),
      display: String(edits[field.name]?.display_name ?? field.display_name ?? ''),
      semantic: String(edits[field.name]?.semantic_description ?? field.semantic_description ?? ''),
      family: String(edits[field.name]?.family ?? field.family ?? ''),
    })),
  })
}
const navDirty = computed(() => Boolean(navBaseline.value) && navSnapshot() !== navBaseline.value)
async function handleNavTableClick(item = {}) {
  const tableName = String(item.key || '')
  if (!tableName || tableName === String(selectedTableName.value || '')) return
  if (navDirty.value) {
    const ok = await new Promise(resolve => Modal.confirm({
      title: t('这张表的改动还没保存'),
      content: t('切走会丢掉它们，继续切吗？'),
      okText: t('丢掉并切走'),
      okType: 'danger',
      cancelText: t('留在这里继续编辑'),
      onOk: () => resolve(true),
      onCancel: () => resolve(false),
    }))
    if (!ok) return
  }
  const table = (props.tables || []).find(
    entry => String(entry?.datasourceId) === String(selectedDatasourceId.value) && entry.tableName === tableName,
  )
  if (!table) return
  selectedTableName.value = tableName
  loadTarget(table)
}

watch(() => [props.open, props.target], () => {
  if (!props.open) return
  const target = props.target || (props.tables || [])[0] || null
  loadTarget(target)
})

async function save() {
  const target = currentTarget.value
  if (!target?.datasourceId || !target.tableName || !props.projectId) return
  saving.value = true
  // 本次保存触发的类型修正级联到本体属性的条数（合并进成功提示）
  let cascadedAttributeCount = 0
  try {
    const projectId = Number(props.projectId)
    const datasourceId = Number(target.datasourceId)
    const tableName = target.tableName
    if ((tableCommentInput.value || '') !== (target.tableComment || '')) {
      await api.dataAccess.updateFileTableComment(
        datasourceId,
        tableName,
        { table_comment: tableCommentInput.value },
        projectId,
      )
    }
    // 主键变化时整体保存主键列表
    const nextPk = primaryKeyFields.value
    const pkChanged = nextPk.length !== initialPrimaryKey.value.length
      || nextPk.some(name => !initialPrimaryKey.value.includes(name))
    if (pkChanged) {
      await api.dataAccess.updateFileTablePrimaryKey(
        datasourceId,
        tableName,
        { primary_key_fields: nextPk },
        projectId,
      )
      initialPrimaryKey.value = [...nextPk]
      target.primary_key = [...nextPk]
    }
    for (const field of fields.value) {
      const edit = edits[field.name]
      if (!edit) continue
      const nextDisplay = edit.display_name || ''
      const nextDescription = edit.semantic_description || ''
      if (nextDisplay !== (field.display_name || '') || nextDescription !== (field.semantic_description || '')) {
        await api.dataAccess.updateFileTableColumn(
          datasourceId,
          tableName,
          field.name,
          { display_name: nextDisplay, semantic_description: nextDescription },
          projectId,
        )
      }
      if (String(edit.family || '') !== String(edit.initialFamily || '')) {
        const typeResponse = await api.dataAccess.updateFileTableColumnType(
          datasourceId,
          tableName,
          field.name,
          {
            family: edit.family,
            reason: `人工按字段值域画像修正类型（原类型 ${field.type || '未知'}）`,
            evidence: edit.recommended
              ? [`值域画像推荐 ${edit.recommended}`]
              : ['字段值域画像'],
          },
          projectId,
        )
        // 级联到本体属性的条数（2026-10-11）：合并进成功提示，不另开弹窗
        cascadedAttributeCount += Number(unwrapPayload(typeResponse)?.cascade?.updated_attribute_count || 0)
        field.type = edit.family
        field.recommended = edit.recommended || ''
      }
    }
    message.success(cascadedAttributeCount > 0
      ? t('表信息已保存，已对齐 {0} 个本体属性，需要重新发布', [cascadedAttributeCount])
      : t('表信息已保存'))
    emit('saved', { datasourceId, tableName })
    emit('update:open', false)
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('注释保存失败'))
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.table-edit-body {
  display: grid;
  gap: 10px;
}

/* ── 左栏：本数据来源的表清单（用户 2026-10-14）与「编辑关系/对象」的切换栏同一套数值 ─────────── */
.table-edit-body.has-nav { display: flex; align-items: flex-start; gap: 16px; }
.table-edit-main { flex: 1 1 auto; min-width: 0; display: grid; gap: 10px; }
.table-edit-nav {
  flex: 0 0 220px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 62vh;
  padding-right: 12px;
  border-right: 1px solid #eef2f7;
}
.table-edit-nav-search { width: 100%; }
.table-edit-nav-list { flex: 1 1 auto; overflow-y: auto; display: flex; flex-direction: column; gap: 4px; }
.table-edit-nav-item {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  padding: 6px 8px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: #334155;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}
.table-edit-nav-item:hover { background: #eef2ff; color: #4338ca; }
.table-edit-nav-item.is-on { background: #4f46e5; border-color: #4f46e5; color: #fff; }
.table-edit-nav-text { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; gap: 0; }
.table-edit-nav-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.table-edit-nav-sub { color: #94a3b8; font-size: 10.5px; font-style: normal; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.table-edit-nav-item.is-on .table-edit-nav-sub { color: rgba(255, 255, 255, .8); }
.table-edit-nav-status {
  flex: none;
  padding: 0 5px;
  border-radius: 999px;
  font-size: 9.5px;
  font-style: normal;
  line-height: 14px;
  background: #f1f5f9;
  color: #94a3b8;
}
.table-edit-nav-status.is-ok { background: #dcfce7; color: #166534; }
.table-edit-nav-status.is-todo { background: #fef3c7; color: #92400e; }
.table-edit-nav-item.is-on .table-edit-nav-status { background: rgba(255, 255, 255, .92); color: #4338ca; }
.table-edit-nav-empty { padding: 8px 2px; color: #94a3b8; font-size: 11.5px; }
.table-edit-nav-foot { margin: 0; color: #94a3b8; font-size: 11px; line-height: 1.5; }
@media (max-width: 900px) {
  .table-edit-body.has-nav { flex-direction: column; }
  .table-edit-nav { flex: 1 1 auto; width: 100%; max-height: 28vh; padding-right: 0; border-right: 0; border-bottom: 1px solid #eef2f7; padding-bottom: 8px; }
}

/* 顶部固定区：切换数据来源/表 + 当前表摘要（含待复核与身份结论 tag） */
.table-edit-topbar {
  display: grid;
  gap: 8px;
}

/* 左右分栏：左=表级结论（定宽），右=字段明细（自适应剩余宽度） */
.table-edit-columns {
  display: grid;
  grid-template-columns: 320px minmax(0, 1fr);
  gap: 14px;
  align-items: start;
}

.table-edit-aside {
  display: block;
  /* 面板内的按钮 + 说明：窄栏里必须让说明独占一行，否则会被压成竖条（2026-10-11 实测） */
  max-height: min(62vh, 560px);
  overflow: auto;
  padding: 12px 14px 14px;
  border: 1px solid #eef2f7;
  border-radius: 10px;
  background: #f8fafc;
}

.table-edit-aside-title,
.table-edit-main-title {
  font-size: 12px;
  font-weight: 600;
  color: #64748b;
  letter-spacing: .02em;
}

.table-edit-main {
  display: grid;
  gap: 10px;
  min-width: 0;
  max-height: min(62vh, 560px);
  overflow: auto;
  padding-right: 4px;
}

/* 窄屏（面板本身就很窄时）回退单栏，避免两栏互相挤压 */
@media (max-width: 1040px) {
  .table-edit-columns {
    grid-template-columns: minmax(0, 1fr);
  }
  .table-edit-aside,
  .table-edit-main {
    max-height: none;
    overflow: visible;
  }
}

.table-edit-switcher {
  display: grid;
  grid-template-columns: auto minmax(160px, 1fr) auto minmax(200px, 1.2fr);
  gap: 8px;
  align-items: center;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #f8fafc;
}

.table-edit-head {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #f8fafc;
}

.table-edit-head strong { color: #0f172a; font-size: 13px; }
.table-edit-head span { color: #475569; font-size: 12px; }
.table-edit-head em { color: #94a3b8; font-size: 11px; font-style: normal; }

/* 表级待复核计数：与数据来源树徽标同源（type-readiness 的 pending_review_count） */
.table-edit-head-review-tag {
  margin-inline-start: auto;
  font-size: 11px;
}

/* 批量「按值域重新确认」工具条：按钮 + 一句说明，不用左侧竖条装饰 */
.table-edit-type-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}

.table-edit-type-tools-hint {
  color: #64748b;
  font-size: 11px;
  line-height: 16px;
}

/* 身份就绪（主键候选）：结论 + 依据 + 候选清单，全部用背景色/标签表达，
   不使用左侧竖条装饰。 */
.table-edit-identity {
  display: grid;
  gap: 8px;
  padding: 8px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
}

.table-edit-identity-line {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 8px;
}

.table-edit-identity-label {
  color: #334155;
  font-size: 12px;
  font-weight: 600;
}

.table-edit-identity-evidence {
  color: #64748b;
  font-size: 11px;
  line-height: 16px;
}

/* 依据偏弱（只扫到很少的行）：结论旁的这句话要显眼，不能埋进括注（用户 2026-10-14） */
.table-edit-identity-evidence.is-thin { color: #b45309; }
.table-edit-identity-evidence-thin { font-style: normal; font-weight: 600; }

/* 采用后的回执：浅绿卡片（不用左侧竖条——用户设计口径），一行说清"改了什么、可回滚" */
.table-edit-identity-receipt {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin-top: 6px;
  padding: 8px 10px;
  border: 1px solid #bbf7d0;
  border-radius: 8px;
  background: #f6fef9;
  color: #166534;
  font-size: 11.5px;
  line-height: 1.55;
}
.table-edit-identity-receipt strong { font-weight: 600; }
.table-edit-identity-receipt em { color: #15803d; font-style: normal; }

.table-edit-identity-candidates {
  display: grid;
  gap: 4px;
}

.table-edit-identity-candidate {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 8px;
  padding: 4px 8px;
  border-radius: 6px;
  background: #f8fafc;
}

.table-edit-identity-candidate strong {
  color: #1e293b;
  font-size: 12px;
}

.table-edit-identity-candidate em {
  color: #64748b;
  font-size: 11px;
  font-style: normal;
}

/* 2026-10-15 用户："嵌套的卡片布局太多了，精简一点" —— 原来每一段都是一张独立卡片
   （左栏 3 张 + 右栏 1 张，外面还套着弹框与分栏容器）。改成：**面板只在外层有一张**，
   面板内部各段用一条细线分隔，不再各自成卡。 */
.table-edit-section {
  display: grid;
  gap: 8px;
  padding: 0;
  border: 0;
  border-radius: 0;
  background: transparent;
}
.table-edit-section + .table-edit-section {
  margin-top: 14px;
  padding-top: 14px;
  border-top: 1px solid #eef2f7;
}

/* 右栏主体（字段明细）：整个弹框里**唯一保留的卡片**（主体内容值得一张卡），细线用平台色。 */
.table-edit-section--main {
  padding: 12px 14px;
  border: 1px solid #eef2f7;
  border-radius: 10px;
  background: #fff;
}

/* 左栏（320px 定宽）里的工具行：按钮一行、提示整行，避免"竖条"式换行 */
.table-edit-aside .table-edit-type-tools {
  display: grid;
  grid-template-columns: auto auto;
  justify-content: start;
  gap: 6px 8px;
  align-items: center;
}

.table-edit-aside .table-edit-type-tools-hint {
  grid-column: 1 / -1;
  line-height: 1.5;
}

.table-edit-aside .table-edit-identity-line {
  display: grid;
  grid-template-columns: auto auto;
  justify-content: start;
  gap: 4px 8px;
  align-items: center;
}

.table-edit-aside .table-edit-identity-evidence {
  grid-column: 1 / -1;
}

.table-edit-label {
  color: #334155;
  font-size: 12px;
  font-weight: 600;
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.table-edit-label small {
  color: #94a3b8;
  font-size: 11px;
  font-weight: 400;
}

/* 左栏主键卡片：当前主键 chips 可换行；选择器与推荐行整宽 */
.table-edit-identity-sampled-note {
  font-size: 12px;
  line-height: 1.6;
  color: #64748b;
  background: #f8fafc;
  border-radius: 6px;
  padding: 6px 8px;
}

.table-edit-expansion-meta {
  display: flex;
  gap: 16px;
  font-size: 12px;
  color: #64748b;
  margin-bottom: 8px;
}

.table-edit-expansion-warnings {
  font-size: 12px;
  color: #b45309;
  background: #fffbeb;
  border-radius: 6px;
  padding: 6px 8px;
  margin-bottom: 8px;
}

.table-edit-expansion-notes {
  font-size: 12px;
  color: #64748b;
  line-height: 1.7;
  margin-top: 8px;
}

.table-edit-field-value-profile {
  font-size: 11px;
  color: #94a3b8;
}

.table-edit-field-disposition-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 2px 4px;
  margin-top: 2px;
}

.table-edit-field-disposition {
  font-size: 11px;
}

.table-edit-pk-recommend {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.table-edit-pk-recommend-label {
  color: #64748b;
  font-size: 12px;
}

.table-edit-pk-hint {
  color: #94a3b8;
  font-size: 12px;
  line-height: 1.5;
}

/* 标签颜色统一到平台色（原来是 antd 默认的蓝/绿，与系统主色不一致） */
.table-edit-tag { border-radius: 6px; }
.table-edit-tag--pk { background: #eef2ff; border-color: #c7d2fe; color: #4338ca; }
.table-edit-tag--rec { background: #f1f5f9; border-color: #e2e8f0; color: #475569; }
.table-edit-pk {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.table-edit-pk-value {
  color: #1e293b;
  font-size: 12px;
}

.table-edit-pk-value--empty {
  color: #94a3b8;
}

.table-edit-fields {
  display: grid;
  gap: 6px;
  max-height: 44vh;
  overflow-y: auto;
  padding: 2px;
}

.table-edit-field {
  display: grid;
  grid-template-columns: minmax(150px, 26%) minmax(0, 1fr) minmax(0, 1.3fr) minmax(150px, 24%);
  gap: 8px;
  align-items: center;
  padding: 6px 8px;
  border: 1px solid #f1f5f9;
  border-radius: 8px;
  background: #fff;
}

/* 列头与字段行共用同一套列宽；列表可滚动时列头吸顶，保证「指定主键」这一列始终有说明 */
.table-edit-fields-head {
  position: sticky;
  top: 0;
  z-index: 2;
  background: #fff;
  grid-column: 1 / -1;
  display: grid;
  grid-template-columns: minmax(150px, 26%) minmax(0, 1fr) minmax(0, 1.3fr) minmax(150px, 24%);
  gap: 8px;
  align-items: start;
  position: sticky;
  top: 0;
  z-index: 1;
  padding: 4px 8px 6px;
  background: #fff;
  color: #64748b;
  font-size: 11px;
  border-bottom: 1px solid #f1f5f9;
}

.table-edit-fields-head-cell {
  display: grid;
  gap: 1px;
}

.table-edit-fields-head-cell strong {
  color: #475569;
  font-size: 11px;
  font-weight: 600;
}

.table-edit-fields-head-cell em {
  color: #94a3b8;
  font-size: 10px;
  font-style: normal;
  line-height: 14px;
}

.table-edit-field.is-pk {
  border-color: #bfdbfe;
  background: #f0f7ff;
}

.table-edit-field-type {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.table-edit-field-type-hint {
  color: #64748b;
  font-size: 10px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.table-edit-field-type-hint--conflict {
  color: #b45309;
  font-weight: 600;
}

/* 裁决结果与依据（只读一行小字，横跨整行）：需复核用背景色 + 标签表达，
   不使用左侧竖条装饰。 */
.table-edit-field-verdict {
  grid-column: 1 / -1;
  display: flex;
  align-items: baseline;
  gap: 6px;
  min-width: 0;
  padding: 3px 6px;
  border-radius: 6px;
  background: #f8fafc;
  color: #64748b;
  font-size: 10px;
  line-height: 15px;
}

.table-edit-field-verdict.is-review {
  background: #fff7ed;
  color: #9a3412;
}

.table-edit-field-verdict-tag {
  flex-shrink: 0;
  margin-inline-end: 0;
  font-size: 10px;
  line-height: 16px;
}

.table-edit-field-verdict-text {
  min-width: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
}

.table-edit-field-verdict-main {
  color: inherit;
}

.table-edit-field-verdict-reason {
  color: #b45309;
}

/* AI 补判是弱提示，不做待办、不做阻断 */
.table-edit-field-verdict-ai {
  color: #94a3b8;
}

.table-edit-field-name {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
}

.table-edit-field-name-copy {
  min-width: 0;
  display: grid;
  gap: 1px;
}

.table-edit-field-name strong {
  color: #1e293b;
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.table-edit-field-name em {
  color: #94a3b8;
  font-size: 10px;
  font-style: normal;
}

.table-edit-note {
  padding: 10px 12px;
  border: 1px solid #e0e7ff;
  border-radius: 10px;
  background: #f5f7ff;
  color: #475569;
  font-size: 12px;
  line-height: 18px;
}

/* 字段级取值契约入口：普通标量不出现，嵌套结构/已声明路径才显示。 */
.table-edit-field-binding-link {
  justify-self: start;
  margin-top: 2px;
  padding: 0;
  border: 0;
  background: transparent;
  color: #4338ca;
  font-size: 10px;
  line-height: 14px;
  cursor: pointer;
}

.table-edit-field-binding-link:hover {
  text-decoration: underline;
}

/* 关联键取值弹框 */
.binding-editor {
  display: grid;
  gap: 12px;
}

.binding-editor-desc {
  margin: 0;
  color: #475569;
  font-size: 12px;
  line-height: 18px;
}

.binding-editor-field {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #f8fafc;
  color: #334155;
  font-size: 12px;
}

.binding-editor-field span {
  color: #64748b;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
}

.binding-editor-field em {
  color: #94a3b8;
  font-style: normal;
}

.binding-editor-path {
  display: grid;
  gap: 6px;
}

.binding-editor-suggestions {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.binding-editor-suggestion {
  margin: 0;
  cursor: pointer;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}

.binding-editor-preview {
  display: grid;
  gap: 6px;
  padding: 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.binding-editor-preview-head {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  color: #475569;
  font-size: 12px;
}

.binding-editor-preview-head span {
  color: #94a3b8;
  font-size: 11px;
}

.binding-editor-preview-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: start;
  gap: 8px;
  color: #334155;
  font-size: 11px;
}

.binding-editor-preview-row code {
  overflow: hidden;
  color: #64748b;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.binding-editor-preview-row b {
  color: #047857;
  font-weight: 600;
  overflow-wrap: anywhere;
}

.binding-editor-preview-row b.is-empty {
  color: #b91c1c;
}

.binding-editor-empty {
  color: #94a3b8;
  font-size: 11px;
}

.binding-editor-note {
  margin: 0;
  color: #94a3b8;
  font-size: 11px;
  line-height: 17px;
}

.binding-editor-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.binding-editor-actions-space {
  flex: 1;
}
</style>
