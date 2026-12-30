<template>
  <!-- 隔离画布的平移和缩放手势，保留浮框的原生滚动。 -->
  <div class="ci" :class="{'ci-embedded':embedded}" :style="embedded ? {} : anchorStyle" @mousedown.stop @wheel.stop>
    <header v-if="!embedded" class="ci-head">
      <div class="ci-head-main">
        <div class="ci-title">
          <span class="ci-kind" :class="`is-${kind}`">{{ kind === 'field' ? '字段' : '属性' }}</span>
          <span class="ci-mono">{{ kind === 'field' ? (field?.name || '字段') : (attribute?.name || '属性') }}</span>
          <span class="ci-status" :style="{ background: statusMeta.soft, color: statusMeta.color }">{{ statusMeta.label }}</span>
        </div>
        <div class="ci-sub">
          <template v-if="kind === 'field'">
            {{ field?.alias || field?.comment || '无中文名' }} · {{ baseType(field?.type) || '未知类型' }}
          </template>
          <template v-else>
            {{ attribute?.alias || attribute?.name }} · {{ attributeTypeLabel }}
            <template v-if="attribute?.isIdentity || attribute?.isPrimaryKey"> · 身份</template>
            <template v-if="attribute?.nullable === false"> · 必填</template>
            <template v-if="sourceField"> · 来自 {{ sourceField.name }}</template>
          </template>
        </div>
      </div>
      <a-tooltip title="关闭" :trigger="['hover', 'focus']">
        <button type="button" class="ci-x" @click="emit('action', { type: 'close' })">×</button>
      </a-tooltip>
    </header>

    <!-- 内容区独立滚动：问题清单很长时（一屏 10+ 条）也不能把底部「保存/关闭」顶出视野 -->
    <div class="ci-body">
      <div v-if="issues.length" class="ci-issues">
        <div v-for="(issue, index) in issues" :key="index" class="ci-issue" :class="`is-${issue.level}`">
          <strong>{{ issue.level === 'warn' ? '使用提醒' : '需处理映射' }}</strong>
          <span>{{ issue.message }}</span>
          <span v-if="issue.action">{{ issue.action }}</span>
          <button v-if="issue.fix === 'type_cast'" type="button" class="ci-fix" @click="emit('action', { type: 'fix', issue })">改用类型转换</button>
        </div>
      </div>

    <!-- ───────── 点「源字段」：输入字段 → 处理节点 → 输出属性 ───────── -->
    <template v-if="kind === 'field'">
      <div class="ci-chain">
        <div class="ci-chain-row">
          <span class="ci-chain-label">输入字段</span>
          <span class="ci-chip is-source">{{ field?.name || '—' }}</span>
        </div>
        <div class="ci-chain-row">
          <span class="ci-chain-label">处理节点</span>
          <span v-if="hasSteps" class="ci-chip is-step">
            {{ rule.mode === 'compound' ? `${rule.params?.steps?.length || 0} 个处理步骤` : (literalModes.find(m => m.value === rule.mode)?.label || methodLabel(rule)) }}
            <a-tooltip title="移除处理节点（改回直接映射）" :trigger="['hover', 'focus']">
              <button type="button" class="ci-chip-x" @click="emit('action', { type: 'mode', mode: 'direct' })">×</button>
            </a-tooltip>
          </span>
          <span v-else-if="rule && rule.mode === 'field_ignore'" class="ci-chain-muted">已忽略，不参与建模</span>
          <span v-else-if="rule && rule.mode === 'identity'" class="ci-chain-muted">
            身份规则：{{ identitySourceText }}
          </span>
          <span v-else class="ci-chain-muted">{{ rule ? '直接写入，没有处理节点' : '还没有映射' }}</span>
          <a-popover
            v-model:open="modeMenu"
            trigger="click"
            placement="bottomLeft"
            :get-popup-container="popupContainer"
            overlay-class-name="ci-mode-pop"
          >
            <a-tooltip :title="rule?.mode === 'identity' ? '身份规则由对象身份决定，不能插处理节点；改身份用下面的「配置身份规则」' : '从浮层里选一种处理方式'" :trigger="['hover', 'focus']">
              <span class="canvas-tip-trigger">
                <button
                  type="button"
                  class="ci-insert"
                  :disabled="!rule || rule.mode === 'field_ignore' || rule.mode === 'identity'"
                >＋ 插入处理节点</button>
              </span>
            </a-tooltip>
            <template #content>
              <div class="ci-menu">
                <button v-for="mode in menuModes" :key="mode.value" type="button" class="ci-menu-item" @click="pickMode(mode.value)">
                  <span>
                    {{ mode.label }}
                    <em v-if="structureHint && mode.value === structureHint.mode" class="ci-menu-rec">推荐</em>
                  </span>
                  <em>{{ mode.hint }}</em>
                </button>
              </div>
            </template>
          </a-popover>
        </div>
        <div class="ci-chain-row">
          <span class="ci-chain-label">输出属性</span>
          <template v-if="rule && rule.targets.length">
            <span v-if="embedded" class="ci-chip is-target">{{ rule.targets[0]?.attributeName }}</span>
            <a-tooltip v-else
              v-for="target in rule.targets"
              :key="target.attrKey"
              title="点一下跳到这个属性（看它其它来源 / 改属性契约）"
            >
              <button
                type="button"
                class="ci-chip is-target is-clickable"
                @click="emit('action', { type: 'focus-target', attrKey: target.attrKey })"
              >{{ target.attributeAlias || target.attributeName }}</button>
            </a-tooltip>
            <a-tooltip v-if="!embedded" title="再接一个目标属性（拆分）：进入挑选态后点对象卡/右树里的属性；点底部「结束」回到编辑">
              <button type="button" class="ci-chip-add" @click="emit('action', { type: 'add-target' })">＋</button>
            </a-tooltip>
          </template>
          <span v-else class="ci-chain-muted">未选择</span>
        </div>
      </div>

      <!-- 这段文本还能再结构化：把"为什么"和建议的动作直接摆在处理节点下面。
           菜单展开时不重复出现（菜单里已有「推荐」），已经是建议方式时也不再打扰。 -->
      <div
        v-if="structureHint && !modeMenu && rule?.mode !== structureHint.mode"
        class="ci-hint"
        :class="`is-${structureHint.kind}`"
      >
        <div class="ci-hint-main">
          <span class="ci-hint-tag">{{ structureHint.label }}</span>
          <span class="ci-hint-text">{{ structureHint.reason }}</span>
        </div>
        <button
          v-if="rule && rule.mode !== 'field_ignore' && rule.mode !== structureHint.mode"
          type="button"
          class="ci-hint-btn"
          @click="pickMode(structureHint.mode)"
        >插一个「{{ modeLabelOf(structureHint.mode) }}」</button>
        <span v-else-if="!rule" class="ci-hint-note">先在上面选一个目标属性，再插处理节点</span>
      </div>

      <!-- 身份规则：库里没有"属性级主键"，身份由对象 identity_rule 决定；这里给真实状态 + 复用对象设置去改 -->
      <div v-if="rule && rule.mode === 'identity'" class="ci-identity">
        <div class="ci-identity-head">
          <span class="ci-identity-tag">身份规则</span>
          <span class="ci-identity-text">{{ identitySourceText }}</span>
        </div>
        <p class="ci-identity-note">
          身份规则决定对象记录的唯一标识（不是一条普通字段映射），在浮框里不能拆/合并/改目标。
          点「配置身份规则」复用对象设置弹框改主来源表、身份字段与生成方式。
        </p>
        <button type="button" class="ci-btn is-primary ci-identity-btn" @click="emit('action', { type: 'edit-identity' })">
          配置身份规则
        </button>
      </div>

      <!-- 尚未选择目标时可直接选属性，包括已有但未配完的规则。 -->
      <template v-if="!rule || (!rule.targets.length && rule.mode !== 'field_ignore' && rule.mode !== 'identity')">
        <label class="ci-label">映射到属性</label>
        <a-select
          class="ci-select"
          size="small"
          show-search
          :filter-option="filterOption"
          placeholder="选一个属性（可搜索）"
          :value="currentAttrKey || undefined"
          :options="attributeSelectOptions"
          :get-popup-container="popupContainer"
          @change="onTargetChange"
        />
      </template>

    </template>

    <!-- ───────── 点「本体属性」：来源字段 + 映射方式 + 属性约束 ───────── -->
    <template v-else>
      <WorkbenchEnumDictionaryView
        :dictionary="attribute?.constraintSpec?.enum_dictionary"
        :allowed-values="attribute?.constraintSpec?.enum"
        show-allowed-values
      />
      <div v-if="samples.length" class="ci-samples">
        <a-tooltip v-for="(sample, index) in samples.slice(0, 3)" :key="index" :title="sample" :trigger="['hover', 'focus']">
          <span class="ci-sample">
            {{ sample || 'NULL' }}
          </span>
        </a-tooltip>
      </div>

      <!-- 来源字段行可点：属性浮框贴在对象卡左侧时会盖住源表卡，点这里能直接打开来源字段的浮框 -->
      <a-tooltip v-if="sourceField" :title="`点一下打开来源字段「${sourceField.name}」的浮框（改映射方式/插处理节点）`" :trigger="['hover', 'focus']">
        <button
          type="button"
          class="ci-source-line is-clickable"
          @click="emit('action', { type: 'focus-field', fieldKey: rule?.sources?.[0]?.key || sourceField.key })"
        >
          <span class="ci-mono">{{ sourceField.name }}</span>
          <em>{{ baseType(sourceField.type) || '未知类型' }}</em>
          <em>空值 {{ nullRate }}%</em>
          <span v-if="extraSourceCount" class="ci-source-more">+{{ extraSourceCount }}</span>
        </button>
      </a-tooltip>

      <label class="ci-label">映射到属性</label>
      <a-tooltip :title="rule?.mode === 'identity' ? '身份规则由对象身份（source_columns + id_expression）决定，改身份请到对象编辑' : undefined" :trigger="['hover', 'focus']">
        <span class="ci-select-tip-trigger">
          <a-select
            class="ci-select"
            size="small"
            show-search
            allow-clear
            :filter-option="filterOption"
            placeholder="未映射（可搜索）"
            :value="currentAttrKey || undefined"
            :options="attributeSelectOptions"
            :get-popup-container="popupContainer"
            :disabled="rule?.mode === 'identity'"
            @change="(value) => onTargetChange(value || '')"
          />
        </span>
      </a-tooltip>

      <label class="ci-label">映射方式</label>
      <a-select
        class="ci-select"
        size="small"
        :value="rule?.mode || undefined"
        :disabled="rule?.mode === 'identity'"
        :options="modeSelectOptions"
        :get-popup-container="popupContainer"
        placeholder="未映射"
        @change="(value) => emit('action', { type: 'mode', mode: value })"
      >
        <template #option="{ label, hint, disabled }">
          <span class="ci-opt-label">{{ label }}</span>
          <em v-if="hint && !disabled" class="ci-opt-hint">{{ hint }}</em>
        </template>
      </a-select>
      <div v-if="rule && rule.mode === 'identity'" class="ci-identity">
        <div class="ci-identity-head">
          <span class="ci-identity-tag">身份规则</span>
          <span class="ci-identity-text">{{ identitySourceText }}</span>
        </div>
        <p class="ci-identity-note">
          库里没有属性级主键：身份由对象 identity_rule 的 source_columns + id_expression 决定，
          所以这里的「映射到属性 / 映射方式」是只读的。点下面按复用对象设置弹框改。
        </p>
        <button type="button" class="ci-btn is-primary ci-identity-btn" @click="emit('action', { type: 'edit-identity' })">
          配置身份规则
        </button>
      </div>
      <div v-else-if="modeNeedsAdvanced" class="ci-advice">
        这条映射用了「{{ methodLabel(rule) }}」，参数在这里配不全（要对照表、抽取契约或多步节点）。
        这类规则的完整编辑在「本体模型 → 映射规则」里；这里可以照常做规则检查。
      </div>

      <p class="ci-mode-hint">{{ modeHint }}</p>
      <p v-if="modeNote" class="ci-mode-note">{{ modeNote }}</p>

    </template>

    <div v-if="canOpenCompound" class="ci-enum">
      <div class="ci-enum-summary">
        <span class="ci-enum-head">{{ rule.mode === 'compound' ? `${rule.params?.steps?.length || 0} 个处理步骤` : rule.sources.length > 1 ? '同一行多字段顺序处理' : '同字段顺序处理' }}</span>
        <a-button size="small" :disabled="saving" @click="compoundOpen = true">{{ rule.mode === 'compound' ? '编辑多步处理' : '配置多步处理' }}</a-button>
      </div>
      <p v-if="rule.mode === 'compound'" class="ci-enum-note">{{ (rule.params?.steps || []).map(step => compoundStepLabel(step.type)).join(' → ') }}</p>
      <CanvasCompoundStepsEditor
        v-if="compoundOpen" :rule="rule" :target-type="attribute?.type || attribute?.data_type" :output-options="compoundOutputOptions" :lookup-tables="lookupTables"
        :preview="rule.mappingId && projectId && ontologyId ? previewCompound : null"
        @apply="applyCompound" @close="compoundOpen = false"
      />
    </div>

    <div v-if="enumEditorMode" class="ci-enum">
      <div class="ci-enum-summary">
        <span class="ci-enum-head">{{ enumEditorTitle }} · {{ mappingRows.length }} 项</span>
        <a-button size="small" :disabled="saving" @click="enumEditorOpen = true">{{ mappingRows.length ? '编辑对照表' : '添加对照' }}</a-button>
      </div>
      <p v-if="mappingRows.length" class="ci-enum-preview">
        <span v-for="row in mappingRows.slice(0, 3)" :key="row.from"><code>{{ row.from }}</code> → <code>{{ row.to }}</code></span>
      </p>
      <WorkbenchEnumPairsModal
        v-if="enumEditorOpen"
        :title="enumEditorTitle"
        :context="enumEditorContext"
        :rows="mappingRows"
        :samples="samples"
        require-rows :enum-settings="enumEditorMode === 'enum_map'"
        :output-kind="rule.params?.output_kind" :default-value="rule.params?.default"
        @apply="applyEnumEditor"
        @close="enumEditorOpen = false"
      />
    </div>
    <div v-if="!embedded && rule?.mode === 'lookup_map'" class="ci-enum">
      <div class="ci-enum-summary">
        <span class="ci-enum-head">{{ tableLookup ? '按表查找' : '使用项目中的查找表' }}</span>
        <a-button size="small" :disabled="saving || !canEditTableLookup" @click="tableLookupOpen = true">{{ tableLookup ? '编辑查找表' : '配置查找表' }}</a-button>
      </div>
      <p v-if="tableLookup" class="ci-enum-note">{{ tableLookupSummary }}</p>
      <p v-if="!canEditTableLookup" class="ci-enum-note">表级查表只支持一个来源字段和一个目标属性。</p>
      <a-button v-if="tableLookup" type="link" size="small" :disabled="saving" @click="enumEditorOpen = true">改用内联对照</a-button>
      <CanvasTableLookupEditor
        v-if="tableLookupOpen" :tables="lookupTables" :lookup="tableLookup" :context="enumEditorContext"
        @apply="applyTableLookup" @close="tableLookupOpen = false"
      />
      <WorkbenchEnumPairsModal
        v-if="tableLookup && enumEditorOpen" title="内联对照表" :context="enumEditorContext" :rows="[]" require-rows
        @apply="applyEnumEditor" @close="enumEditorOpen = false"
      />
    </div>
    <div v-else-if="embedded && tableLookup" class="ci-enum">
      <div class="ci-enum-head">已绑定查找表</div>
      <p class="ci-enum-note">{{ tableLookupSummary }}</p>
    </div>


    <!-- 文本结构化：现有实现是 semantic_extraction_profile（定义顶层契约），这里只编关键项，其余按默认补齐 -->
    <div v-if="rule && rule.mode === 'llm_structuring'" class="ci-llm">
      <div class="ci-enum-head">文本结构化（AI 抽取）</div>

      <p v-if="!llmSourceReady" class="ci-enum-warn">
        这个字段{{ textSource ? '还没有样本值' : '不是文本类型' }}。后端要求「真实文本样本」才肯编译这条规则
        （否则会以 llm_structuring_source_not_text 拒绝），先去「看样例」确认这个字段有内容。
      </p>

      <label class="ci-label">抽取指令 <em class="ci-req">必填</em></label>
      <a-textarea
        class="ci-textarea"
        size="small"
        :auto-size="{ minRows: 2, maxRows: 5 }"
        :value="llmParams.instruction"
        placeholder="例如：从售后描述里抽取客户要求退款的原因，只要原因本身，不要整句复述"
        @change="patchLlm({ instruction: $event.target.value })"
      />

      <label class="ci-label">取值依据 <em class="ci-hint-inline">与枚举候选二选一</em></label>
      <a-textarea
        class="ci-textarea"
        size="small"
        :auto-size="{ minRows: 2, maxRows: 4 }"
        :value="llmParams.guidance"
        placeholder="什么样的文本算抽到了：例如「出现退款/退货/赔」时取最近一次的时间；判断不了的留空"
        @change="patchLlm({ guidance: $event.target.value })"
      />

      <div class="ci-llm-row">
        <label class="ci-param is-inline">
          <span>字段类型</span>
          <a-select
            size="small"
            class="ci-llm-select"
            :value="llmParams.field_type"
            :options="llmTypeOptions"
            :get-popup-container="popupContainer"
            @change="changeExtractionType"
          />
        </label>
        <label class="ci-param is-inline">
          <span>必填</span>
          <a-switch
            size="small"
            :checked="llmParams.required"
            @change="(checked) => patchLlm({ required: checked })"
          />
        </label>
      </div>

      <template v-if="['array','object'].includes(llmParams.field_type)">
        <label class="ci-label">成员结构</label>
        <ExtractionShapeEditor :shape="llmParams.value_schema || defaultShape(llmParams.field_type)"
          @change="value_schema => patchLlm({value_schema})" />
      </template>
      <label class="ci-label">枚举候选 <em class="ci-hint-inline">可选，用顿号分隔</em></label>
      <a-input
        size="small"
        :value="llmParams.enum_values"
        placeholder="例如：退款、换货、维修"
        @change="patchLlm({ enum_values: $event.target.value })"
      />

      <details class="ci-llm-advanced">
        <summary>为什么选它（给评审留依据）</summary>
        <label class="ci-label">为什么适合结构化</label>
        <a-textarea
          class="ci-textarea"
          size="small"
          :auto-size="{ minRows: 2, maxRows: 4 }"
          :value="llmParams.eligibility_reason"
          placeholder="留空会自动写：源字段取值是成段文本，含可抽取的业务要素"
          @change="patchLlm({ eligibility_reason: $event.target.value })"
        />
        <label class="ci-label">为什么不选别的做法</label>
        <a-textarea
          class="ci-textarea"
          size="small"
          :auto-size="{ minRows: 2, maxRows: 4 }"
          :value="llmParams.rejected_alternatives"
          placeholder="留空会自动写：正则/模板抽取覆盖不了同义表达；枚举取值不封闭"
          @change="patchLlm({ rejected_alternatives: $event.target.value })"
        />
      </details>

      <p v-if="!embedded" class="ci-enum-note">
        保存后由后台编译成可执行规则：按行抽取，抽不到或不合枚举按行标记失败（不会静默写空）。
        样本证据取当前字段的典型值，自动带上。
      </p>
      <p class="ci-enum-note">
        一条契约只声明<b>当前这一个</b>目标属性；一段对话要抽订单号、诉求、情绪三个字段，就给三个属性各建一条映射。
      </p>
    </div>

    <!-- 参数：两种浮框都可能有 -->
    <div v-if="rule && paramFields.length" class="ci-params">
      <label v-for="param in paramFields" :key="param.key" class="ci-param">
        <span>{{ param.label }}</span>
        <a-textarea
          v-if="param.multiline"
          class="ci-textarea"
          size="small"
          :auto-size="{ minRows: 2, maxRows: 5 }"
          :value="param.value"
          :placeholder="param.placeholder"
          @change="emit('action', { type: 'param', key: param.key, value: $event.target.value })"
        />
        <a-switch
          v-else-if="param.control === 'switch'"
          size="small"
          :checked="param.value"
          @change="(checked) => emit('action', { type: 'param', key: param.key, value: checked })"
        />
        <a-input
          v-else
          size="small"
          :value="param.value"
          :placeholder="param.placeholder"
          @change="emit('action', { type: 'param', key: param.key, value: $event.target.value })"
        />
      </label>
    </div>

    <!-- AI 处理建议：复用现有 field_modeling_advice（后端异步生成，前端轮询） -->
    <div v-if="field && !embedded" class="ci-ai">
      <div class="ci-ai-head">
        <span class="ci-ai-title">AI 处理建议</span>
        <button
          v-if="!adviceLoading"
          type="button"
          class="ci-ai-run"
          @click="emit('action', { type: 'advice-generate', force: Boolean(adviceData) })"
        >{{ adviceData ? '重新生成' : '问问 AI' }}</button>
        <span v-else class="ci-ai-loading">生成中…</span>
      </div>
      <p v-if="adviceError" class="ci-ai-error">{{ adviceError }}</p>
      <template v-else-if="adviceData">
        <div class="ci-ai-rec">
          <b>{{ recommendationLabel }}</b>
          <span v-if="adviceSummary" class="ci-ai-summary">{{ adviceSummary }}</span>
        </div>
        <ul v-if="adviceReasons.length" class="ci-ai-list">
          <li v-for="(reason, index) in adviceReasons" :key="index">{{ reason }}</li>
        </ul>
        <p v-if="adviceRisks.length" class="ci-ai-risk">风险：{{ adviceRisks.join('；') }}</p>
        <button
          v-if="recommendation !== 'needs_review'"
          type="button"
          class="ci-ai-apply"
          @click="emit('action', { type: 'advice-apply' })"
        >按建议配置</button>
      </template>
      <p v-else class="ci-ai-idle">让 AI 看看这个字段的样本和历史映射，给一条处理建议（只作参考，采纳才改映射）。</p>
    </div>


    <!-- 规则检查（样例试跑）：直接在这里看结果，不用再跳规则画布 -->
    <div v-if="checkError" class="ci-check is-error">{{ checkError }}</div>
    <div v-else-if="checkResult" class="ci-check">
      <div class="ci-check-head">
        <span class="ci-check-status" :class="`is-${checkState}`">{{ checkStatusText }}</span>
        <em v-if="checkSummary">样例 {{ checkSummary.total_rows }} 行 · 通过 {{ checkSummary.passed_rows }} · 失败 {{ checkSummary.failed_rows }}<template v-if="checkSummary.skipped_rows"> · 跳过 {{ checkSummary.skipped_rows }}</template></em>
      </div>
      <p v-if="checkResult.run_id" class="ci-check-note">
        试跑 {{ checkResult.run_id }} · 规则版本 {{ checkResult.rule_version_id || checkResult.version?.id }}
        <span v-if="checkResult.historical"> · 历史记录</span>
      </p>
      <label v-if="checkResult.recent_runs?.length > 1" class="ci-check-note">
        选择试跑记录
        <select :value="checkResult.run_id" :disabled="checkRunning"
          @change="emit('action', { type: 'read-rule-check', runId: $event.target.value })">
          <option v-for="run in checkResult.recent_runs" :key="run.run_id" :value="run.run_id">
            {{ run.created_at?.replace('T', ' ').slice(0, 19) }} · 版本 {{ run.rule_version_id }}
          </option>
        </select>
      </label>
      <p v-if="trialTarget" class="ci-check-note">预览目标 <code>{{ trialTarget }}</code></p>
      <ul v-if="checkRows.length" class="ci-check-rows">
        <li v-for="row in checkRows" :key="row.row_index" :class="`is-${row.status}`">
          <span class="ci-check-io">{{ outcomeName(row) }} · {{ rowSource(row) }} → {{ rowTarget(row) }}</span>
          <span v-if="row.target_instance" class="ci-check-note ci-check-instance">{{ instanceLabel(row.target_instance) }}</span>
          <span v-if="trialEffect[row.expected_effect]" class="ci-check-note">{{ trialEffect[row.expected_effect] }}</span>
          <em v-if="row.message">{{ row.message }}</em>
          <details v-if="row.step_outputs?.length || Object.keys(row.source_snapshot || {}).length > 1">
            <summary>查看转换步骤</summary>
            <div v-for="(value, fieldName) in row.source_snapshot" :key="fieldName">
              {{ fieldName }} <code>{{ formatStepValue(value) }}</code>
            </div>
            <ol>
              <li v-for="step in row.step_outputs" :key="step.node_key">
                {{ step.title || step.node_key }} · {{ step.status === 'passed' ? '通过' : step.status === 'skipped' ? '跳过' : '失败' }}
                <code>{{ formatStepValue(step.value) }}</code>
                <span v-if="step.evidence && Object.keys(step.evidence).length">依据 {{ formatStepValue(step.evidence) }}</span>
                <span v-if="step.message">{{ step.message }}</span>
              </li>
            </ol>
          </details>
        </li>
      </ul>
      <p v-else class="ci-check-note">{{ checkEmptyNote }}</p>
      <button v-if="checkResult.run_id && (checkResult.sample_review?.replayable || checkResult.replayable)"
        class="ci-btn" type="button" :disabled="checkRunning"
        @click="emit('action', { type: 'compare-rule-check', runId: checkResult.run_id })">用原样本对比当前规则</button>
      <p v-if="checkResult.detail_policy === 'legacy_recorded_only'" class="ci-check-note">仅展示当时留存的样例。</p>
      <div v-if="checkResult.comparison" class="ci-check-note">
        版本 {{ checkResult.comparison.baseline_rule_version_id }} → {{ checkResult.comparison.current_rule_version_id }}
        · {{ checkResult.comparison.rows.length }} 条原样本中 {{ checkResult.comparison.changed }} 条结果有变
        <ul><li v-for="item in checkResult.comparison.rows" :key="item.row_index">
          样例 {{ item.row_index + 1 }} · {{ outcomeName(item.before) }} {{ rowTarget(item.before) }} →
          {{ outcomeName(item.after) }} {{ rowTarget(item.after) }}
        </li></ul>
      </div>
    </div>

    </div>

    <!-- 闭环：浮框里的改动只落在画布草稿上，这里明确"什么时候保存 / 怎么取消" -->
    <div v-if="!embedded" class="ci-draftbar" :class="{ 'is-dirty': draftDirty }">
      <span class="ci-draft-note">
        <template v-if="draftDirty">改动已记到画布草稿，点「保存」才写入本体</template>
        <template v-else>当前与本体一致</template>
        <em v-if="dirtyCount">（画布共 {{ dirtyCount }} 项未保存）</em>
      </span>
      <button v-if="ruleDirty" type="button" class="ci-btn" @click="emit('action', { type: 'revert-rule' })">撤销本条</button>
      <button type="button" class="ci-btn" @click="emit('action', { type: 'close' })">关闭</button>
      <button
        type="button"
        class="ci-btn is-primary"
        :disabled="!dirtyCount || saving"
        @click="emit('action', { type: 'save' })"
      >{{ saving ? '保存中…' : '保存' }}</button>
    </div>

    <footer v-if="embedded" class="ci-foot">
      <button class="ci-btn is-danger" @click="emit('action',{type:'unmap'})">断开连线</button>
      <button class="ci-btn is-primary" :disabled="saving" @click="emit('action',{type:'save'})">保存连线</button>
    </footer>
    <footer v-else class="ci-foot">
      <a-tooltip :title="canCheck ? '用样例把这条规则跑一遍，看是否都能转成功' : '这条映射还没保存，先保存再试跑'">
        <button
          type="button"
          class="ci-btn is-primary"
          :disabled="!canCheck || checkRunning"
          @click="emit('action', { type: 'run-rule-check' })"
        >{{ checkRunning ? '试跑中…' : '规则检查' }}</button>
      </a-tooltip>
      <button v-if="canCheck" type="button" class="ci-btn" :disabled="checkRunning"
        @click="emit('action', { type: 'read-rule-check' })">上次试跑</button>
      <a-tooltip title="打开底部数据样本，看这个字段的真实取值">
        <button type="button" class="ci-btn" @click="emit('action', { type: 'open-samples' })">看样例</button>
      </a-tooltip>
      <a-tooltip :title="independentCompoundOutput ? '只断开当前属性的映射' : kind === 'field' ? '删除这条映射（保存后生效，可重新映射）' : '断开这个来源（保存后生效，可重新映射）'">
        <button
          v-if="rule && rule.mode !== 'field_ignore'"
          type="button"
          class="ci-btn is-danger"
          @click="emit('action', { type: 'unmap' })"
        >{{ kind === 'field' ? '删除' : '断开' }}</button>
      </a-tooltip>
    </footer>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import ExtractionShapeEditor from './ExtractionShapeEditor.vue'
import api from '@/api'
import WorkbenchEnumPairsModal from '../WorkbenchEnumPairsModal.vue'
import CanvasCompoundStepsEditor from './CanvasCompoundStepsEditor.vue'
import CanvasTableLookupEditor from './CanvasTableLookupEditor.vue'
import { findLookupTable, inlineLookupMapping, tableLookupOf } from './tableLookup.js'

import { canEditCompound, compoundStepLabel } from './compoundSteps.js'
import WorkbenchEnumDictionaryView from '../WorkbenchEnumDictionaryView.vue'
import { enumPairsFromMapping, serializeEnumMappings } from '../enumPairEditor.js'
import { literalModes } from './rowUnion.js'
import { STATUS_META, kindOfRule, methodLabel } from './canvasRules'
import {
  fieldMappingModeDescriptions,
  fieldMappingModeOptions,
} from '../batchFieldMappingBuilder'
import { mappingTypeDisplayLabel } from '../workbenchMappingUtils'

const props = defineProps({
  embedded: Boolean,
  embeddedCompound: Boolean,
  projectId: Number,
  ontologyId: Number,
  kind: { type: String, default: 'field' },
  field: { type: Object, default: null },
  sourceField: { type: Object, default: null },
  attribute: { type: Object, default: null },
  rule: { type: Object, default: null },
  currentAttrKey: { type: String, default: '' },
  issues: { type: Array, default: () => [] },
  samples: { type: Array, default: () => [] },
  nullRate: { type: Number, default: 0 },
  objectGroups: { type: Array, default: () => [] },
  compoundOutputOptions: { type: Array, default: () => [] },
  independentCompoundOutput: Boolean,
  lookupTables: { type: Array, default: () => [] },
  targetLabel: { type: String, default: '' },
  pendingTarget: { type: Boolean, default: false },
  pickMode: { type: String, default: '' },
  /** 从左栏「解析」进来：直接把处理节点菜单展开 */
  autoMode: { type: Boolean, default: false },
  /** 这段文本还能再结构化的提示（detectTextStructure 的结果） */
  structureHint: { type: Object, default: null },
  /** AI 处理建议状态：{ status, loading, data, error } */
  advice: { type: Object, default: () => ({ status: 'idle', loading: false, data: null, error: '' }) },
  canCheck: { type: Boolean, default: false },
  checkRunning: { type: Boolean, default: false },
  checkResult: { type: Object, default: null },
  checkError: { type: String, default: '' },
  anchor: { type: Object, default: () => ({ x: 0, y: 0 }) },
  /** 当前这条规则是否是未保存草稿（决定「撤销本条」是否出现） */
  ruleDirty: { type: Boolean, default: false },
  /** 浮框最大高度（px），由画布按可用高度算好传进来，避免底部按钮被裁 */
  maxHeight: { type: Number, default: 720 },
  /** 画布全局未保存条数（决定「保存」按钮可用性 + 文案） */
  dirtyCount: { type: Number, default: 0 },
  saving: { type: Boolean, default: false },
})
const emit = defineEmits(['action'])

const modeMenu = ref(false)
const compoundOpen = ref(false)

const canOpenCompound = computed(() => (!props.embedded || props.embeddedCompound) && !props.pickMode && canEditCompound(props.rule))
watch(() => [props.rule?.id, canOpenCompound.value], () => { compoundOpen.value = false })

async function previewCompound(data) {
  const source_fields = props.rule.sources.map(({ datasourceId, tableName, fieldName }) => ({
    datasource_id: Number(datasourceId), table_name: tableName, field_name: fieldName,
  }))
  const result = await api.ontology.previewCompoundMapping(props.projectId, props.ontologyId, props.rule.mappingId, { ...data, source_fields })
  return result?.data || result
}

function applyCompound({ steps, outputs }) {
  compoundOpen.value = false
  emit('action', { type: 'compound-steps', steps, outputs })
}

/** 身份规则的一句话来源：哪些源字段合成了对象 ID */
const identitySourceText = computed(() => {
  const sources = (props.rule?.sources || []).map(source => source.fieldName).filter(Boolean)
  if (!sources.length) return '尚未配置身份字段'
  const target = props.rule?.targets?.[0]?.attributeAlias || props.rule?.targets?.[0]?.attributeName || '唯一标识'
  return `${sources.join(' + ')} → ${target}（由对象身份规则生成）`
})

const draftDirty = computed(() => Boolean(props.ruleDirty || props.dirtyCount))

/**
 * 下拉必须挂到 body：浮框自身 overflow-y:auto，挂面板里会被裁掉。
 * 浮框在画布内、会随画布缩放平移，antd 用 fixed 定位算的是视口坐标，所以 body 是唯一稳妥的容器。
 */
function popupContainer() {
  return document.body
}

/** 属性下拉：按对象分组（antd 用 options 嵌套 options 表达分组，子节点方式在这里不稳） */
const attributeSelectOptions = computed(() => ([
  ...props.objectGroups.map(group => ({
    label: group.classAlias || group.className,
    options: group.attributes.map(item => ({
      value: item.key,
      label: `${item.alias || item.name} · ${item.name}${item.pending ? '（待新建）' : ''}`,
    })),
  })),
  {
    label: '其他',
    options: [
      { value: '__new', label: props.field ? `＋ 新建属性「${props.field.alias || props.field.comment || props.field.name}」` : '＋ 新建属性' },
      { value: '__ignore', label: '忽略该来源字段' },
    ],
  },
]))

/** 映射方式下拉：高级模式（浮框配不全）置灰放在最前，让人看得见但不能误选 */
const modeSelectOptions = computed(() => {
  const list = []
  if (props.rule?.mode === 'compound') {
    list.push({ value: 'compound', label: '多步处理', disabled: true })
  } else if (advancedModeLabel.value) {
    list.push({ value: props.rule?.mode, label: advancedModeLabel.value, disabled: true })
  }
  for (const mode of SELECTABLE_MODES) {
    list.push({ value: mode.value, label: mode.label, hint: mode.hint })
  }
  return list
})

/** 搜索时同时匹配中文名、技术名与说明 */
function filterOption(input, option) {
  const keyword = String(input || '').trim().toLowerCase()
  if (!keyword) return true
  return String(option?.label || '').toLowerCase().includes(keyword)
}

/**
 * 映射方式清单**直接复用现有实现**（batchFieldMappingBuilder 里的唯一清单与文案），
 * 不在这里另抄一套 label/说明。这里只挑出「浮框里能配全」的子集。
 * 2026-10-30：查表映射（内联字典）与文本结构化（抽取契约）也进了浮框，
 * 因为它们各自的参数都能在本页收齐——不必再赶去规则画布。
 */
const POPOVER_MODE_VALUES = [
  'direct', 'type_cast', 'date_format', 'enum_map', 'null_normalize',
  'regex_extract', 'json_extract', 'expression', 'lookup_map', 'llm_structuring',
  'split', 'merge', 'concat', 'coalesce',
]

const modeLabelOf = (value) => fieldMappingModeOptions.find(item => item.value === value)?.label || mappingTypeDisplayLabel(value)
const modeDescriptionOf = (value) => fieldMappingModeDescriptions[value] || ''

const SELECTABLE_MODES = POPOVER_MODE_VALUES.map(value => ({
  value,
  label: modeLabelOf(value),
  hint: modeDescriptionOf(value),
}))

/** 有结构化建议时把它提到菜单第一项，其余保持原顺序 */
const menuModes = computed(() => {
  if (props.embedded) return [...literalModes, ...SELECTABLE_MODES.filter(m => !['split','merge','concat','coalesce'].includes(m.value))]
  const recommended = props.structureHint?.mode
  if (!recommended) return SELECTABLE_MODES
  const hit = SELECTABLE_MODES.filter(mode => mode.value === recommended)
  if (!hit.length) return SELECTABLE_MODES
  return [...hit, ...SELECTABLE_MODES.filter(mode => mode.value !== recommended)]
})

/** 从左栏「解析」进来：有规则才展开菜单（没规则时先选目标属性） */
watch(
  () => [props.autoMode, props.rule?.id],
  () => {
    modeMenu.value = Boolean(props.autoMode && props.rule && props.rule.mode !== 'field_ignore')
  },
  { immediate: true },
)

const anchorStyle = computed(() => ({
  left: `${props.anchor?.x || 0}px`,
  top: `${props.anchor?.y || 0}px`,
  '--ci-max-height': `${Number(props.maxHeight || 720)}px`,
}))

const statusMeta = computed(() => {
  if (!props.rule) return STATUS_META.un
  if (props.rule.mode === 'field_ignore') return STATUS_META.ig
  if (props.issues.some(item => item.level === 'error')) return STATUS_META.cf
  return STATUS_META.ok
})

/** 浮框里能完整配完的映射方式；其余（identity/lookup/llm/多步）要进高级编辑 */
// compute / reference_enrich 不在方式下拉里（是「＋派生」建出来的），但它们的参数就是
// 「表达式」一项，浮框能配全——所以算 inline，别再给用户"这里配不全"的误导提示。
const INLINE_MODES = new Set([...POPOVER_MODE_VALUES, 'compute', 'reference_enrich', 'compound'])
const modeNeedsAdvanced = computed(() => Boolean(props.rule)
  && props.rule.mode !== 'field_ignore'
  && !INLINE_MODES.has(String(props.rule.mode || '').toLowerCase()))
const advancedModeLabel = computed(() => {
  if (!props.rule || !modeNeedsAdvanced.value) return ''
  return `${methodLabel(props.rule)}（高级编辑）`
})

const hasSteps = computed(() => Boolean(props.rule) && kindOfRule(props.rule) !== 'direct')

/** 一句话说清"现在这个映射方式是在干什么" */
const modeHint = computed(() => {
  const rule = props.rule
  // 挑选中：先说清"还在确认"，别让人以为方式没变
  if (props.pickMode === 'split') return '拆分待确认：再点一个属性，凑够两个目标就会切成拆分'
  if (props.pickMode === 'merge') return '合并待确认：点左侧其它字段加入来源，至少两个'
  if (!rule) return '还没映射：先在下面选一个目标属性'
  if (rule.mode === 'field_ignore') return '已忽略这个来源字段，不参与建模'
  if (rule.mode === 'compound') return '按顺序执行处理步骤，再写入目标属性'
  const kind = kindOfRule(rule)
  const targetCount = (rule.targets || []).length
  const sourceCount = (rule.sources || []).length
  // 文案直接取现有实现的 fieldMappingModeDescriptions，不在这里另写一套解释
  const described = modeDescriptionOf(rule.mode)
  if (kind === 'split') return `${described || '把一个源字段按分隔符拆成多个目标属性'}（当前 ${targetCount} 个目标，至少 2 个）`
  if (kind === 'merge') return `${described || '把多个源字段合成一个目标属性'}（当前 ${sourceCount} 个来源）`
  if (kind === 'derive') return '派生：不来自字段，由表达式算出'
  return described || '直接把源字段值原样映射到目标属性'
})

/* ---- 规则检查结果 ---- */
const checkSummary = computed(() => props.checkResult?.summary || null)
const checkState = computed(() => {
  const status = String(checkSummary.value?.status || '')
  if (status === 'passed') return 'ok'
  if (status === 'failed' || status === 'insufficient') return 'cf'
  return 'un'
})
const checkStatusText = computed(() => {
  const summary = checkSummary.value || {}
  if (summary.status === 'passed') return summary.sample_insufficient ? '样本不足' : '通过'
  if (summary.status === 'insufficient') return '样本不足'
  if (summary.status === 'failed') return '有失败行'
  if (summary.reason === 'rule_version_not_found') return '还没有规则版本'
  return '未跑出结果'
})
const checkRows = computed(() => {
  return (props.checkResult?.sample_review?.examples || props.checkResult?.examples || props.checkResult?.result_rows || []).slice(0, 6)
})
const trialTarget = computed(() => {
  const result = props.checkResult?.sample_review || props.checkResult || {}
  return [result.output_entity, result.output_attribute].filter(Boolean).join('.')
})
const trialEffect = {
  attribute_value: '本样例为目标属性提供上面的值。',
  no_extracted_value: '本样例未抽取到目标属性值。',
  empty_value: '转换结果为空，本样例未提供属性值。',
  skipped: '规则跳过本样例。',
  rule_failed: '本样例执行失败，无法提供属性值。',
}
function instanceLabel(instance) {
  if (instance.status === 'candidate') return `候选实例 ${instance.candidate_key}`
  const reason = {
    target_binding_unavailable: '当前映射缺少有效的对象属性绑定',
    identity_contract_unavailable: '目标对象缺少完整的身份规则',
    different_source_binding: '样本来自其他数据来源或表',
    identity_input_missing: '样本缺少身份字段值',
    identity_input_invalid: '样本值无法生成有效标识',
    requires_composed_identity: '需要组合多个来源才能判定身份',
    restricted_identity: '标识受当前范围或敏感策略保护',
    not_recorded: '本次历史记录未保存标识',
  }
  return `候选实例未显示 · ${reason[instance.reason] || '依据不足'}`
}
function outcomeName(row) {
  return ({ success: '成功', passed: '成功', empty: '空值', failed: '失败', skipped: '跳过' })[row.category || row.status] || ''
}
const checkEmptyNote = computed(() => {
  const summary = checkSummary.value || {}
  if (summary.reason === 'rule_version_not_found') return '这条映射还没有可执行的规则版本：保存后系统会自动编译，稍等再点一次'
  if (summary.sample_insufficient) return '样例值都转换不了，先看看样本数据是否有值'
  return '没有返回逐行结果'
})

function rowSource(row = {}) {
  const snapshot = row.source_snapshot && typeof row.source_snapshot === 'object' ? row.source_snapshot : {}
  const entries = Object.entries(snapshot)
  return entries.slice(0, 2).map(([name, value]) => {
    const content = value == null ? 'NULL' : typeof value === 'object' ? formatStepValue(value) : String(value)
    return entries.length > 1 ? `${name}=${content}` : content
  }).join(' / ') || '(空)'
}

function formatStepValue(value) {
  if (value == null) return 'NULL'
  const text = JSON.stringify(value) ?? String(value)
  return text.length > 240 ? `${text.slice(0, 240)}…` : text
}

function rowTarget(row = {}) {
  const value = row.final_value
  if (value === null || value === undefined || String(value).trim() === '') return 'NULL'
  return typeof value === 'object' ? formatStepValue(value) : String(value)
}
const extraSourceCount = computed(() => Math.max((props.rule?.sources?.length || 0) - 1, 0))

const attributeTypeLabel = computed(() => {
  const raw = String(props.attribute?.type || props.attribute?.data_type || '').toLowerCase()
  if (!raw) return '未定类型'
  if (/^(int|bigint|smallint|tinyint|integer)/.test(raw)) return '整数'
  if (/^(decimal|double|float|numeric|number)/.test(raw)) return '小数'
  if (/^(varchar|string|text|char)/.test(raw)) return '字符串'
  if (/^(timestamp|datetime)/.test(raw)) return '日期时间'
  if (raw === 'date') return '日期'
  if (/^(bool|boolean)/.test(raw)) return '布尔'
  if (/^(json|jsonb|object)/.test(raw)) return 'JSON'
  return raw
})


const paramFields = computed(() => {
  const rule = props.rule
  if (!rule) return []
  const params = rule.params || {}
  const fields = []
  const literal = literalModes.find(m => m.value === rule.mode)
  if (props.embedded && literal) fields.push({ key:'value', label:literal.label, value:params.value ?? '', placeholder:literal.hint })
  if (rule.mode === 'date_format') {
    fields.push({ key: 'input_format', label: '输入日期格式', value: params.input_format || '', placeholder: '%Y-%m-%d 或 %Y/%m/%d' })
    fields.push({ key: 'output_format', label: '输出日期格式', value: params.output_format || '', placeholder: '%Y-%m-%d' })
  }
  if (rule.mode === 'regex_extract') {
    fields.push({ key: 'pattern', label: '正则表达式', value: params.pattern || '', placeholder: '例如：([0-9]{11})' })
    fields.push({ key: 'group', label: '提取分组', value: params.group ?? '', placeholder: '例如 1' })
  }
  if (rule.mode === 'json_extract') {
    fields.push({ key: 'json_path', label: 'JSON 路径', value: params.json_path || '', placeholder: '例如：$.user.name 或 items[0].id' })
    fields.push({ key: 'as_json', label: '取到对象/数组时存成 JSON 文本', value: Boolean(params.as_json), control: 'switch' })
  }
  if (rule.mode === 'expression' || rule.mode === 'compute' || rule.mode === 'reference_enrich') {
    fields.push({ key: 'expression', label: '表达式', value: params.expression || '', placeholder: '例如：upper({source})', multiline: true })
  }
  if (rule.mode === 'null_normalize') {
    fields.push({ key: 'empty_values', label: '视为空值的标记', value: params.empty_values || '', placeholder: '例如：NULL,None,-' })
  }
  if (rule.mode === 'merge' || rule.mode === 'concat' || rule.mode === 'split') {
    fields.push({
      key: 'separator',
      label: rule.mode === 'split' ? '拆分分隔符' : '拼接分隔符',
      value: params.separator || '',
      placeholder: rule.mode === 'split' ? '例如：,' : '例如：- 或空格',
    })
  }
  if (['regex_extract', 'json_extract', 'lookup_map'].includes(rule.mode)) {
    fields.push({ key: 'default', label: '取不到时的默认值', value: params.default == null ? '' : String(params.default), placeholder: '留空表示不设默认值' })
  }
  return fields
})

/** 需要额外一句口径说明的方式（目标类型这类参数画布自动取，不让人手填） */
const modeNote = computed(() => {
  const rule = props.rule
  if (!rule) return ''
  if (rule.mode === 'type_cast') return `目标类型取目标属性的类型（${attributeTypeLabel.value}），不需要手填`
  if (rule.mode === 'split') return '按分隔符拆开后，第 1 段写第 1 个目标、第 2 段写第 2 个…'
  if (['merge', 'concat'].includes(rule.mode)) return '按来源顺序拼接，用上面的分隔符连接'
  if (rule.mode === 'lookup_map') return '按源字段值查找，未命中时使用下面的默认值，未设置时返回空值'
  if (rule.mode === 'llm_structuring') return '按行把文本交给模型抽取，输出契约里只声明当前这一个目标属性'
  return ''
})

const enumEditorOpen = ref(false)
const tableLookupOpen = ref(false)
const canEditTableLookup = computed(() => props.rule?.sources?.length === 1 && props.rule?.targets?.length === 1)
const tableLookup = computed(() => props.rule?.mode === 'lookup_map' ? tableLookupOf(props.rule.params?.lookup) : null)
const tableLookupSummary = computed(() => {
  const lookup = tableLookup.value
  if (!lookup) return ''
  const table = findLookupTable(lookup, props.lookupTables)
  const source = table?.datasourceName || (lookup.datasource_id ? `数据来源 ${lookup.datasource_id}` : '未指定数据来源')
  const name = lookup.table_ref || [lookup.schema_name, lookup.table].filter(Boolean).join('.') || '未指定表'
  return `${source} / ${name} · ${lookup.match_field || '未指定匹配字段'} → ${lookup.return_field || '未指定返回字段'}`
})
watch([() => props.rule?.id, () => props.rule?.mode, tableLookup], () => {
  tableLookupOpen.value = false
  enumEditorOpen.value = false
})

function applyTableLookup(lookup) {
  if (props.saving || !canEditTableLookup.value || props.rule?.mode !== 'lookup_map') return
  const previous = tableLookup.value
  // 保留历史描述的扩展参数，换表时仅替换来源绑定。
  const extras = Object.fromEntries(Object.entries(previous || {}).filter(([key]) => ![
    'datasource_id', 'table', 'schema_name', 'table_ref', 'match_field', 'return_field', 'lookup', 'lookup_map', 'mapping',
  ].includes(key)))
  emit('action', { type: 'param', key: 'lookup', value: { ...extras, ...lookup } })
  tableLookupOpen.value = false
}
const enumEditorMode = computed(() => {
  const mode = props.rule?.mode
  return mode === 'enum_map' || (mode === 'lookup_map' && !tableLookup.value) ? mode : ''
})
const enumEditorTitle = computed(() => enumEditorMode.value === 'lookup_map' ? '内联对照表' : '枚举映射表')
const enumEditorContext = computed(() => {
  const source = props.field?.name || props.sourceField?.name || props.rule?.sources?.[0]?.fieldName
  const target = props.rule?.targets?.[0]?.attributeName
  return [source, target].filter(Boolean).join(' → ')
})
const mappingRows = computed(() => enumPairsFromMapping(enumEditorMode.value === 'lookup_map'
  ? inlineLookupMapping(props.rule?.params?.lookup)
  : props.rule?.params?.enum_mappings))

watch([() => props.rule?.id, enumEditorMode, enumEditorContext, mappingRows], () => {
  enumEditorOpen.value = false
})

function applyEnumEditor({ rows, outputKind, defaultValue }) {
  const mode = props.rule?.mode
  if (props.saving || !['enum_map', 'lookup_map'].includes(mode)) return
  const mapping = serializeEnumMappings(rows)
  if (mode === 'lookup_map') {
    if (tableLookup.value && !rows.length) return
    const current = tableLookup.value ? {} : props.rule.params?.lookup
    emit('action', { type: 'param', key: 'lookup', value: { ...current, mapping } })
  } else {
    emit('action', { type: 'param', key: 'enum_mappings', value: mapping })
    emit('action', { type: 'param', key: 'output_kind', value: outputKind })
    emit('action', { type: 'param', key: 'default', value: defaultValue })
  }
  enumEditorOpen.value = false
}

/* ------------------------------------------------------------------ */
/* 文本结构化：抽取契约里可手编的几项（其余按默认补齐）               */
/* ------------------------------------------------------------------ */

const llmTypeOptions = [
  { value: 'array', label: '数组' },
  { value: 'object', label: '对象' },
  { value: 'string', label: '文本' },
  { value: 'number', label: '数值' },
  { value: 'date', label: '日期' },
  { value: 'boolean', label: '布尔' },
]

const llmParams = computed(() => {
  const llm = props.rule?.params?.llm || {}
  // 类型默认跟目标属性对齐（属性是 text 就别默认成 string，免得契约和执行器对不上）
  const attributeType = String(props.attribute?.type || props.attribute?.data_type || '').toLowerCase()
  const fallbackType = /int|decimal|number|float|double/.test(attributeType)
    ? 'number'
    : /date|time/.test(attributeType)
      ? 'date'
      : /bool/.test(attributeType)
        ? 'boolean'
        : ['array','object'].includes(attributeType) ? attributeType : 'string'
  return {
    ...llm,
    instruction: String(llm.instruction || ''),
    guidance: String(llm.guidance || ''),
    field_type: String(llm.field_type || fallbackType),
    required: llm.required !== false,
    enum_values: String(llm.enum_values || ''),
    eligibility_reason: String(llm.eligibility_reason || ''),
    rejected_alternatives: String(llm.rejected_alternatives || ''),
  }
})

function defaultShape(type) {
  return type === 'array' ? { type, items: { type: 'string' } }
    : type === 'object' ? { type, properties: {} } : undefined
}
function changeExtractionType(type) {
  patchLlm({ field_type: type, value_schema: defaultShape(type) })
}
function patchLlm(patch = {}) {
  emit('action', { type: 'param', key: 'llm', value: { ...llmParams.value, ...patch } })
}

/** 后端只接受 varchar/text 且带真实样本的源字段做文本结构化 */
const textSource = computed(() => /(char|text|string|clob)/i.test(String(props.field?.type || '')))
const llmSourceReady = computed(() => textSource.value && (props.samples || []).filter(Boolean).length > 0)

/* ------------------------------------------------------------------ */
/* AI 处理建议                                                         */
/* ------------------------------------------------------------------ */

const RECOMMENDATION_LABEL = {
  keep_direct: '保持直连',
  transform: '加一个转换',
  split: '拆分到多个属性',
  merge: '与其他字段合并',
  discard: '不参与建模',
  llm_structuring: '文本结构化（AI 抽取）',
  needs_review: '需要人工确认',
}

const adviceData = computed(() => props.advice?.data?.advice || null)
const adviceLoading = computed(() => Boolean(props.advice?.loading))
const adviceError = computed(() => props.advice?.error || '')
const recommendation = computed(() => String(adviceData.value?.recommendation || 'needs_review'))
const recommendationLabel = computed(() => RECOMMENDATION_LABEL[recommendation.value] || '需要人工确认')
const adviceSummary = computed(() => String(adviceData.value?.summary || '').trim())
const adviceReasons = computed(() => (adviceData.value?.reasons || []).filter(Boolean).slice(0, 4))
const adviceRisks = computed(() => (adviceData.value?.risks || []).filter(Boolean).slice(0, 3))

function lookupText(value) {
  if (!value || typeof value !== 'object') return ''
  try {
    return JSON.stringify(value)
  } catch (error) {
    return ''
  }
}

function baseType(value) {
  return String(value || '').toLowerCase().replace(/\(.*?\)/g, '').replace(/\s+unsigned$/, '').trim()
}

function pickMode(mode) {
  modeMenu.value = false
  emit('action', { type: 'mode', mode })
}

function onTargetChange(value) {
  if (value === '__new') emit('action', { type: 'map-new' })
  else if (value === '__ignore') emit('action', { type: 'ignore' })
  else emit('action', { type: 'map', attrKey: value })
}
</script>

<style scoped>
.ci {
  position: absolute;
  z-index: 36;
  width: 318px;
  /* 高度上限由命中逻辑按画布高度算好后用 --ci-max-height 传入；兜底 720px。
     以前整块 overflow-y:auto → 问题清单长时草稿条/按钮被滚出视野（"显示不全"）。 */
  max-height: var(--ci-max-height, 720px);
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 11px 12px 10px;
  border: 1px solid var(--color-border);
  border-radius: 10px;
  background: #fff;
  box-shadow: 0 14px 30px -14px rgba(15, 23, 42, 0.32);
}
.ci-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding-right: 2px;
}
.ci-draftbar, .ci-foot { flex: none; }
.ci-head { display: flex; align-items: flex-start; gap: 8px; flex: none; }
.ci-head-main { min-width: 0; flex: 1 1 auto; }
.ci-title { display: flex; align-items: center; gap: 5px; min-width: 0; }
.ci-kind { flex: none; padding: 0 4px; border-radius: 3px; font-size: 11px; line-height: 14px; background: #f1f5f9; color: #64748b; }
.ci-kind.is-attr { background: #e0edff; color: #1d4ed8; }
.ci-mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 13px; font-weight: 600; color: #0f172a; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ci-status { flex: none; margin-left: 2px; padding: 1px 6px; border-radius: 5px; font-size: 12px; line-height: 15px; }
.ci-sub { margin-top: 2px; color: #94a3b8; font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ci-x { flex: none; margin-left: auto; width: 22px; height: 22px; border: 0; border-radius: 5px; background: transparent; color: #94a3b8; font-size: 15px; line-height: 1; cursor: pointer; }
.ci-x:hover { background: #f1f5f9; color: #334155; }

/* 链路：输入字段 → 处理节点 → 输出属性 */
.ci-chain { margin-top: 10px; display: grid; gap: 7px; padding: 9px 10px; border-radius: 8px; background: #f8fafc; border: 1px solid #eef2f7; }
/* 行高要比 chip 高：chip 是 19~21px，min-height 20 时缩放后会被下一块压住 */
.ci-chain-row { display: flex; align-items: center; gap: 6px; min-height: 24px; flex-wrap: wrap; }
.ci-chain-label { flex: none; width: 52px; color: #94a3b8; font-size: 12px; }
.ci-chain-muted { color: #cbd5e1; font-size: 12px; }
.ci-insert {
  margin-left: auto; height: 22px; padding: 0 7px; border: 1px dashed #c7d2fe; border-radius: 5px;
  background: #fff; color: #4f46e5; font-size: 12px; cursor: pointer; white-space: nowrap;
}
.ci-insert:hover { background: #eef2ff; }
.ci-insert:disabled { opacity: 0.45; cursor: not-allowed; }

.ci-chip { display: inline-flex; align-items: center; gap: 2px; padding: 2px 6px; border-radius: 4px; font-size: 12px; line-height: 15px; }
.ci-chip.is-source { background: #eff6ff; color: #0369a1; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.ci-chip.is-step { background: #f0f9ff; color: #0284c7; }
.ci-chip.is-target { background: #ecfdf5; color: #047857; }

.ci-menu {
  margin-top: 6px; border: 1px solid var(--color-border); border-radius: 8px; overflow: hidden;
  box-shadow: 0 8px 18px -12px rgba(15, 23, 42, 0.35); background: #fff;
  max-height: 208px; overflow-y: auto;
}
.ci-menu-item {
  width: 100%; display: flex; align-items: baseline; gap: 8px; padding: 6px 9px;
  border: 0; border-bottom: 1px solid #f8fafc; background: #fff; text-align: left; cursor: pointer;
}
.ci-menu-item:last-child { border-bottom: 0; }
.ci-menu-item:hover { background: #f5f7ff; }
.ci-menu-item span { color: #334155; font-size: 13px; }
.ci-menu-item em { color: #cbd5e1; font-size: 12px; font-style: normal; }
.ci-menu-rec {
  margin-left: 4px; padding: 0 4px; border-radius: 3px;
  background: #eef2ff; color: #4338ca !important; font-size: 11px !important; font-style: normal;
}

/* 文本结构化建议条：一句话说清"为什么"，右边一个可直接点的动作 */
.ci-hint {
  margin-top: 8px; padding: 7px 8px; border-radius: 8px;
  background: #f5f3ff; border: 1px solid #ede9fe;
}
.ci-hint-main { display: flex; align-items: flex-start; gap: 6px; }
.ci-hint-tag {
  flex: none; padding: 0 5px; border-radius: 3px; background: #ede9fe; color: #6d28d9;
  font-size: 11px; line-height: 15px;
}
.ci-hint-text { flex: 1 1 auto; min-width: 0; color: #6d28d9; font-size: 12px; line-height: 1.5; }
.ci-hint-btn {
  margin-top: 6px; width: 100%; height: 24px; border: 1px solid #c4b5fd; border-radius: 5px;
  background: #fff; color: #6d28d9; font-size: 12px; cursor: pointer;
}
.ci-hint-btn:hover { background: #ede9fe; }
.ci-hint-note { display: block; margin-top: 5px; color: #a78bfa; font-size: 12px; }

/* 属性类型与约束 */
.ci-constraint { margin-top: 12px; padding: 7px 8px; border: 1px solid #eef2f7; border-radius: 8px; }
.ci-constraint-head { display: flex; align-items: baseline; gap: 6px; color: #94a3b8; font-size: 12px; }
.ci-live { margin-left: auto; color: #cbd5e1; font-size: 11px; font-style: normal; }
.ci-constraint-body { display: flex; align-items: center; gap: 6px; margin-top: 5px; flex-wrap: wrap; }
.ci-type { padding: 1px 6px; border-radius: 4px; font-size: 12px; background: #f1f5f9; color: #475569; }
.ci-type.is-number { background: #eef2ff; color: #4338ca; }
.ci-type.is-time { background: #f0f9ff; color: #0369a1; }
.ci-type.is-bool { background: #ecfdf5; color: #047857; }
.ci-type.is-json { background: #fdf4ff; color: #a21caf; }
.ci-flag { padding: 0 5px; border-radius: 3px; border: 1px solid #e2e8f0; color: #64748b; font-size: 11px; line-height: 15px; }
.ci-flag.is-pk { border-color: #fde68a; background: #fffbeb; color: #b45309; }
.ci-flag.is-muted { color: #cbd5e1; }
.ci-flag.is-pending { border-color: #f0abfc; background: #fdf4ff; color: #a21caf; }
.ci-type.is-action, .ci-flag.is-action { cursor: pointer; font-family: inherit; }
.ci-type.is-action:hover { box-shadow: 0 0 0 1px #a5b4fc inset; }
.ci-flag.is-action:hover { border-color: #a5b4fc; color: #4338ca; background: #f5f7ff; }
.ci-flag.is-action.is-pk:hover { border-color: #f59e0b; color: #b45309; background: #fffbeb; }

/* 属性浮框：样例与来源 */
.ci-samples { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 8px; }
.ci-sample { max-width: 220px; padding: 1px 6px; border-radius: 4px; background: #f1f5f9; color: #475569; font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ci-source-line.is-clickable { width: 100%; text-align: left; border: 0; background: #f8fafc; cursor: pointer; }
.ci-source-line.is-clickable:hover { background: #eef2ff; }
.ci-source-line { display: flex; align-items: center; gap: 6px; margin-top: 6px; color: #94a3b8; font-size: 12px; }
.ci-source-line em { font-style: normal; }
.ci-source-more { padding: 0 4px; border-radius: 3px; background: #f1f5f9; color: #64748b; }

.ci-mode-hint { margin: 6px 0 0; color: #94a3b8; font-size: 12px; line-height: 1.5; }
.ci-mode-note { margin: 3px 0 0; color: #a5b4fc; font-size: 12px; line-height: 1.5; }
.ci-enum { margin-top: 9px; padding: 7px 8px; border: 1px solid #eef2f7; border-radius: 8px; }
.ci-enum-head { color: #64748b; font-size: 12px; }
.ci-enum-summary { display: flex; align-items: center; justify-content: space-between; gap: 7px; }
.ci-enum-preview { display: grid; gap: 3px; color: #475569; margin: 6px 0 0; overflow-wrap: anywhere; }
.ci-enum-preview code { white-space: pre-wrap; }
.ci-enum-note { margin: 6px 0 0; color: #cbd5e1; font-size: 11px; line-height: 1.5; }
.ci-enum-warn { margin: 6px 0 0; padding: 5px 6px; border-radius: 5px; background: #fffbeb; color: #b45309; font-size: 11px; line-height: 1.5; }

/* 文本结构化：一个紧凑表单，关键两项（指令/依据）放前面，理由折叠起来 */
.ci-llm { margin-top: 9px; padding: 7px 8px; border: 1px solid #eef2f7; border-radius: 8px; }
.ci-llm .ci-label { margin-top: 6px; }
.ci-llm-row { display: flex; align-items: center; gap: 10px; margin-top: 6px; }
.ci-param.is-inline { display: flex; align-items: center; gap: 5px; }
.ci-param.is-inline > span { flex: none; color: #94a3b8; font-size: 12px; }
.ci-llm-select { width: 88px; }
.ci-req { margin-left: 3px; color: #e11d48; font-size: 11px; font-style: normal; }
.ci-hint-inline { margin-left: 3px; color: #cbd5e1; font-size: 11px; font-style: normal; }
.ci-llm-advanced { margin-top: 8px; }
.ci-llm-advanced summary { color: #94a3b8; font-size: 12px; cursor: pointer; }
.ci-llm-advanced .ci-label { margin-top: 5px; }

/* AI 处理建议：默认只占一行，生成后展开推荐/理由/风险 + 一个采纳按钮 */
.ci-ai { margin-top: 9px; padding: 7px 8px; border: 1px solid #e0e7ff; border-radius: 8px; background: #f8faff; }
.ci-ai-head { display: flex; align-items: center; gap: 6px; }
.ci-ai-title { color: #4338ca; font-size: 12px; font-weight: 600; }
.ci-ai-run {
  margin-left: auto; height: 20px; padding: 0 7px; border: 1px solid #c7d2fe; border-radius: 5px;
  background: #fff; color: #4f46e5; font-size: 12px; cursor: pointer;
}
.ci-ai-run:hover { background: #eef2ff; }
.ci-ai-loading { margin-left: auto; color: #818cf8; font-size: 12px; }
.ci-ai-idle { margin: 5px 0 0; color: #94a3b8; font-size: 11px; line-height: 1.5; }
.ci-ai-error { margin: 5px 0 0; color: #e11d48; font-size: 12px; }
.ci-ai-rec { display: flex; align-items: baseline; gap: 6px; margin-top: 5px; }
.ci-ai-rec b { flex: none; padding: 0 5px; border-radius: 3px; background: #e0e7ff; color: #3730a3; font-size: 11px; line-height: 15px; }
.ci-ai-summary { color: #475569; font-size: 12px; line-height: 1.5; }
.ci-ai-list { margin: 5px 0 0; padding-left: 14px; color: #64748b; font-size: 11px; line-height: 1.5; }
.ci-ai-risk { margin: 4px 0 0; color: #b45309; font-size: 11px; line-height: 1.5; }
.ci-ai-apply {
  margin-top: 6px; width: 100%; height: 23px; border: 0; border-radius: 5px;
  background: #4f46e5; color: #fff; font-size: 12px; cursor: pointer;
}
.ci-ai-apply:hover { background: #4338ca; }
.ci-btn {
  height: 26px; padding: 0 10px; border: 1px solid var(--color-border); border-radius: 6px;
  background: #fff; color: #475569; font-size: 12px; cursor: pointer;
}
.ci-btn:hover:not(:disabled) { border-color: #a5b4fc; background: #f5f7ff; color: #4338ca; }
.ci-btn.is-primary { border-color: #c7d2fe; background: #eef2ff; color: #4338ca; font-weight: 500; }
.ci-btn.is-primary:hover:not(:disabled) { background: #e0e7ff; }
.ci-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.ci-btn.is-danger { margin-left: auto; border-color: transparent; background: transparent; color: #e11d48; }
.ci-btn.is-danger:hover { background: #fff1f2; border-color: #fecdd3; color: #be123c; }

.ci-label { display: block; margin: 9px 0 4px; color: #94a3b8; font-size: 12px; }
/* antd 组件接进浮框：宽度铺满、字号与浮框一致 */
.ci-select { width: 100%; }
.ci-select-tip-trigger { display: block; min-width: 0; }
.ci-select :deep(.ant-select-selector) { border-radius: 6px; font-size: 13px; }
.ci-select :deep(.ant-select-selection-item) { line-height: 22px; }
.ci-help { max-width: 260px; }
.ci-help b { display: block; margin-bottom: 4px; color: #0f172a; font-size: 12px; }
.ci-help p { margin: 0 0 4px; color: #64748b; font-size: 12px; line-height: 1.6; }
.ci-help p:last-child { margin-bottom: 0; }
.ci-help em { color: #4f46e5; font-style: normal; }
.ci-help code { display: inline-block; max-width: 100%; padding: 0 4px; border-radius: 3px; background: #f1f5f9; color: #334155; font-size: 12px; word-break: break-all; }
.ci-opt-label { font-size: 13px; }
.ci-opt-hint { margin-left: 8px; color: #cbd5e1; font-size: 12px; font-style: normal; }
.ci-opt-code { margin-left: 6px; color: #cbd5e1; font-size: 12px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.ci-input {
  width: 100%; height: 28px; padding: 0 7px;
  border: 1px solid var(--color-border); border-radius: 6px; background: #fff;
  color: #334155; font-size: 13px; outline: none;
}
.ci-input:focus { border-color: #818cf8; box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.12); }
.ci-textarea { height: auto; padding: 5px 7px; line-height: 1.5; resize: vertical; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.ci-params { display: grid; gap: 7px; margin-top: 8px; }
.ci-param { display: grid; gap: 3px; }
.ci-param > span { color: #64748b; font-size: 12px; }

.ci-segmented { display: flex; gap: 2px; margin-top: 8px; padding: 2px; border-radius: 7px; background: #f1f5f9; }
.ci-segmented button.is-active { background: #fff; color: #4f46e5; font-weight: 600; box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06); }

.ci-chip-x { width: 13px; height: 13px; border: 0; border-radius: 3px; background: transparent; color: inherit; opacity: 0.55; cursor: pointer; line-height: 1; padding: 0; }
.ci-chip-x:hover { opacity: 1; background: rgba(15, 23, 42, 0.08); }
.ci-chip-add { height: 19px; padding: 0 5px; border: 1px dashed #c7d2fe; border-radius: 4px; background: #fff; color: #4f46e5; font-size: 12px; cursor: pointer; }
.ci-advice { margin-top: 6px; padding: 6px 7px; border: 1px solid #fde68a; border-radius: 6px; background: #fffbeb; color: #b45309; font-size: 12px; line-height: 1.5; }
.ci-node-actions { display: grid; grid-template-columns: 1.3fr 1fr 1fr; gap: 5px; margin-top: 7px; }
.ci-mini:hover { border-color: #a5b4fc; color: #4f46e5; background: #f5f7ff; }

.ci-chip.is-clickable { cursor: pointer; border: 1px solid #c7d2fe; }
.ci-chip.is-clickable:hover { background: #eef2ff; color: #4338ca; }
.ci-menu { width: 288px; max-height: 320px; overflow-y: auto; }
.ci-identity { margin-top: 8px; padding: 7px 8px; border-radius: 7px; background: #eef2ff; }
.ci-identity-head { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; }
.ci-identity-tag { flex: none; padding: 0 4px; border-radius: 3px; background: #4338ca; color: #fff; font-size: 11px; line-height: 14px; }
.ci-identity-text { min-width: 0; color: #1e293b; font-size: 12px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; word-break: break-all; }
.ci-identity-note { margin: 5px 0 0; color: #475569; font-size: 12px; line-height: 1.5; }
.ci-identity-btn { margin-top: 6px; width: 100%; }
.ci-draftbar {
  display: flex; align-items: center; gap: 5px; margin-top: 9px; padding: 6px 7px;
  border-radius: 7px; background: #f8fafc; border: 1px solid #e2e8f0;
}
.ci-draftbar.is-dirty { background: #fffbeb; border-color: #fde68a; }
.ci-draft-note { flex: 1 1 auto; min-width: 0; color: #64748b; font-size: 12px; line-height: 1.4; }
.ci-draftbar.is-dirty .ci-draft-note { color: #b45309; }
.ci-draft-note em { font-style: normal; color: #94a3b8; }
.ci-draftbar .ci-btn { flex: none; }

.ci-issues { display: grid; gap: 6px; margin-bottom: 9px; }
.ci-issue { display: grid; justify-items: start; gap: 4px; padding: 8px; border-radius: 7px; border: 1px solid #fecdd3; background: #fef2f2; font-size: 12px; line-height: 1.5; color: #9f1239; overflow-wrap: anywhere; }
.ci-issue.is-warn { color: #92400e; background: #fffbeb; border-color: #fde68a; }
.ci-fix { flex: none; height: 19px; padding: 0 5px; border: 1px solid currentColor; border-radius: 4px; background: #fff; color: inherit; font-size: 12px; cursor: pointer; }

.ci-check { margin-top: 9px; padding: 7px 8px; border: 1px solid #eef2f7; border-radius: 8px; background: #f8fafc; }
.ci-check.is-error { border-color: #fecdd3; background: #fef2f2; color: #be123c; font-size: 12px; line-height: 1.5; }
.ci-check-head { display: flex; align-items: center; gap: 6px; }
.ci-check-status { padding: 0 5px; border-radius: 3px; font-size: 11px; line-height: 15px; }
.ci-check-status.is-ok { background: #ecfdf5; color: #047857; }
.ci-check-status.is-cf { background: #fef2f2; color: #be123c; }
.ci-check-status.is-un { background: #fffbeb; color: #b45309; }
.ci-check-head em { color: #94a3b8; font-size: 12px; font-style: normal; }
.ci-check-rows { margin: 5px 0 0; padding: 0; list-style: none; display: grid; gap: 3px; }
.ci-check-rows li { display: grid; gap: 1px; padding: 3px 5px; border-radius: 4px; background: #f0fdf4; }
.ci-check-rows li.is-failed { background: #fff1f2; }
.ci-check-rows li.is-skipped { background: #fffbeb; }
.ci-check-io { color: #475569; font-size: 12px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ci-check-rows li em { color: #be123c; font-size: 11px; font-style: normal; line-height: 1.4; }
.ci-check-note { margin: 5px 0 0; color: #94a3b8; font-size: 12px; line-height: 1.5; }
.ci-check-instance { overflow-wrap: anywhere; }
.ci-foot { display: flex; align-items: center; gap: 6px; margin-top: 10px; padding-top: 9px; border-top: 1px solid #f1f5f9; }
.ci-link { border: 0; background: transparent; color: #64748b; font-size: 12px; cursor: pointer; padding: 0; }
.ci-link:hover { color: #4f46e5; }
.ci-link.is-primary { color: #4f46e5; font-weight: 500; }
.ci-link.is-danger { margin-left: auto; color: #e11d48; }
.ci.ci-embedded{position:static;width:100%;max-height:65vh;box-shadow:none;border:0}
</style>
