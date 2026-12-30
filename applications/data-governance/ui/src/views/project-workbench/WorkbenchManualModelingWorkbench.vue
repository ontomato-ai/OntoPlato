<template>
  <a-modal
    :open="open"
    :title="workbenchTitle"
    :width="Math.min(1440, windowWidth - 96)"
    :mask-closable="false"
    :keyboard="false"
    centered
    wrap-class-name="manual-modeling-workbench-modal"
    @cancel="handleClose"
  >
    <!-- ========== 顶部：步骤导航 + 按数据来源铺本体 ========== -->
    <div class="mmw-top">
      <a-steps v-if="mode !== 'mapping'" :current="currentStep" size="small" class="mmw-steps" @change="goToStep">
        <a-step :title="$t('数据来源')" :description="$t('选源·方式')" />
        <a-step :title="$t('对象')" :description="$t('属性·身份')" />
        <a-step :title="$t('字段映射')" :description="$t('字段→属性')" />
        <a-step :title="$t('关系')" :description="$t('对象间关系')" />
        <a-step :title="$t('业务域')" :description="$t('分组·归域')" />
      </a-steps>
      <!-- 2026-10-15（用户拍板）：删掉这里的「建模决策清单」——逐表边界裁决在**手动建模画布**上已有
           就地实现（WorkbenchManualModelingCanvas 的「建模边界裁决（就地）」，与它写同一份草稿），
           两处都能做＝用户不知道去哪，所以这里不再重复实现；入口统一在画布，说明文字保留、跳转挪到页脚。
           与画布的分工：这里（prefill）＝按数据来源铺本体（表→对象、列→属性、外键→关系，一次写入）；
           字段映射入口（mapping）＝字段→属性的批量精修；对象/属性/关系/业务域与逐表边界裁决一律归画布。 -->
      <span class="mmw-top-canvas-hint">
        {{ mode === 'mapping' ? $t('这里只管字段→属性的批量精修；对象/关系/业务域与逐表边界裁决在画布里改') : $t('这里按数据来源铺本体；对象/关系/业务域与逐表边界裁决在画布里改') }}
      </span>
    </div>

    <!-- ========== 主体：三栏（左=清单，中=编辑，右=统计） ========== -->
    <div class="mmw-body" :class="{ 'mmw-body-no-left': currentStep !== 1 && currentStep !== 2 }">
      <!-- 左栏：按步骤切换的清单（只对象和字段映射步骤需要） -->
      <aside ref="mmwLeftRef" class="mmw-left" v-show="!threeCollapsed && (currentStep === 1 || currentStep === 2)">
        <!-- 对象清单（含搜索 + 新增/删除） -->
        <template v-if="currentStep === 1">
          <div class="mmw-left-head-row">
            <span class="mmw-left-head">{{ $t('对象（\u007b0\u007d/\u007b1\u007d）', [filteredEntities.length, entities.length]) }}</span>
            <a-button size="small" type="primary" @click="addBlankEntity"><PlusOutlined /> {{ $t('新增') }}</a-button>
          </div>
          <a-input v-model:value="objectSearch" size="small" :placeholder="$t('搜索对象')" allow-clear class="mmw-left-search" />
          <div class="mmw-left-list">
            <div
              v-for="e in filteredEntities"
              :key="e.candidate_key"
              class="mmw-left-item"
              :class="{ active: activeEntityKey === e.candidate_key }"
              @click="activeEntityKey = e.candidate_key"
            >
              <span class="mmw-left-label">{{ e.name_zh || e.class_name || $t('未命名') }}</span>
              <a-tag v-if="identityFieldsOf(e).length" color="blue" size="small" class="mmw-left-pk" :title="$t('已配置主键')">{{ $t('主键') }}</a-tag>
              <a-tag v-else color="warning" size="small" class="mmw-left-pk" :title="$t('尚未配置主键')">{{ $t('缺主键') }}</a-tag>
              <span class="mmw-left-meta">{{ e.attributes?.length || 0 }}</span>
              <a-button size="small" type="link" danger class="mmw-left-del" @click.stop="removeEntity(e)">{{ $t('删除') }}</a-button>
            </div>
            <div v-if="!filteredEntities.length" class="mmw-left-empty">{{ $t('没有匹配的对象') }}</div>
          </div>
        </template>

        <!-- 源字段清单（字段映射步骤，含搜索 + 进度 + 过滤） -->
        <template v-else-if="currentStep === 2">
          <div class="mmw-left-head-row">
            <span class="mmw-left-head">{{ $t('源字段（已选 \u007b0\u007d）', [fmSelectedFields.length]) }}</span>
          </div>
          <!-- 搜索一行、筛选一行：四个下拉各自有宽度，空值时必须能看到 placeholder -->
          <a-input v-model:value="fmFieldSearch" size="small" :placeholder="$t('搜索字段名')" allow-clear class="mmw-left-search" />
          <div class="mmw-left-filter-row">
            <a-select v-model:value="fmDatasourceFilter" size="small" :placeholder="$t('数据来源')" allow-clear :options="datasourceOptions" class="mmw-left-filter-select" />
            <a-select v-model:value="fmTableFilter" size="small" :placeholder="$t('源表')" allow-clear show-search :options="fmTableFilterOptions" class="mmw-left-filter-select" />
            <a-select v-model:value="fmFieldFilter" size="small" :placeholder="$t('处理状态')" class="mmw-left-filter-select">
              <a-select-option value="pending">{{ $t('待处理') }}</a-select-option>
              <a-select-option value="mapped">{{ $t('已处理') }}</a-select-option>
              <a-select-option value="all">{{ $t('全部') }}</a-select-option>
            </a-select>
            <a-select v-model:value="fmTypeFilter" size="small" :placeholder="$t('映射方式')" allow-clear :options="fmTypeFilterOptions" class="mmw-left-filter-select" />
          </div>
          <div class="mmw-fm-progress">
            <div class="mmw-fm-progress-bar"><div class="mmw-fm-progress-fill" :style="{ width: fmProgressPercent + '%' }"></div></div>
            <span>{{ $t('已处理 \u007b0\u007d/\u007b1\u007d', [fmHandledCount, fmTotalCount]) }}</span>
          </div>
          <div class="mmw-left-field-list">
            <div v-for="table in filteredFmTables" :key="table.key" class="mmw-left-field-group">
              <div
                class="mmw-left-field-table"
                :class="{ collapsed: !isFmTableExpanded(table.key) }"
                :title="$t('\u007b0\u007d（\u007b1\u007d）· 展开/收起', [table.tableAlias || table.tableName, table.tableName])"
                @click="toggleFmTable(table.key)"
              >
                <span class="mmw-caret">{{ isFmTableExpanded(table.key) ? '▾' : '▸' }}</span>
                <span class="mmw-left-field-table-name">{{ table.tableAlias || table.tableName }}</span>
                <span class="mmw-left-field-table-count">{{ $t('\u007b0\u007d 字段 · 待处理 \u007b1\u007d', [table.fields.length, fmTablePendingCount(table)]) }}</span>
              </div>
              <template v-if="isFmTableExpanded(table.key)">
                <div
                  v-for="field in table.fields"
                  :key="field.fieldName"
                  class="mmw-left-field"
                  :class="{ active: !!fmFieldSelections[fmFieldKey(table.tableName, field.fieldName)], handled: isFmFieldHandled(table, field) }"
                  :data-fm-field="fmFieldKey(table.tableName, field.fieldName)"
                  @click="toggleFmField(table, field)"
                >
                  <a-checkbox :checked="!!fmFieldSelections[fmFieldKey(table.tableName, field.fieldName)]" size="small" @click.stop="toggleFmField(table, field)" />
                  <div class="mmw-left-field-body">
                    <div class="mmw-left-field-top">
                      <span class="mmw-left-field-name">{{ field.fieldAlias || field.fieldName }}</span>
                      <span class="mmw-left-field-type">{{ field.fieldType || '-' }}</span>
                    </div>
                    <div v-if="isFmFieldHandled(table, field)" class="mmw-left-field-map">{{ fmFieldLabel(table, field) }}</div>
                    <div v-else class="mmw-left-field-map mmw-left-field-pending">{{ $t('未映射') }}</div>
                  </div>
                </div>
              </template>
            </div>
            <div v-if="!filteredFmTables.length" class="mmw-left-empty">{{ fmRemainingCount === 0 ? $t('所有字段已处理完毕 🎉') : $t('没有匹配的字段') }}</div>
          </div>
        </template>
      </aside>

      <!-- 中栏：当前步骤编辑区 -->
      <main class="mmw-main">
        <!-- Step 0：数据来源与方式 -->
        <section v-if="currentStep === 0" class="mmw-step-body">
          <div class="mmw-step-head">
            <strong>{{ $t('选数据来源，按 Schema 铺本体') }}</strong>
            <span>{{ $t('勾选来源后点「按数据来源铺本体」：表→对象、列→属性、外键→关系一次铺好，复核后写入。要手动改对象/关系请走「手动建模画布」。') }}</span>
          </div>

          <div v-if="entities.length" class="mmw-existing-note"> {{ $t('已加载当前本体模型：') }}<b>{{ entities.length }}</b> {{ $t('个对象（共') }} <b>{{ attrCount }}</b> {{ $t('个属性）。铺本体只在这些对象上**新增/补齐**，不重建已有对象。') }} </div>

          <div v-if="!datasourceOptions.length" class="mmw-empty">
            <div class="mmw-empty-title">{{ $t('还没有可用数据来源') }}</div>
            <div class="mmw-empty-desc">{{ $t('请先到「数据接入」完成数据来源的结构识别，再回来建模。') }}</div>
          </div>

          <div v-else class="mmw-source-grid">
            <div
              v-for="ds in datasourceOptions"
              :key="ds.value"
              class="mmw-source-card"
              :class="{ selected: selectedDatasourceIds.includes(ds.value) }"
              @click="toggleDatasource(ds.value)"
            >
              <a-checkbox :checked="selectedDatasourceIds.includes(ds.value)" />
              <div class="mmw-source-card-body">
                <strong>{{ ds.label }}</strong>
                <span>{{ $t('\u007b0\u007d 张表', [ds.tableCount]) }}</span>
              </div>
              <a-tag v-if="selectedDatasourceIds.includes(ds.value)" color="blue" size="small">{{ $t('已选') }}</a-tag>
            </div>
          </div>

          <div class="mmw-action-cards">
            <a-tooltip :title="selectedDatasourceIds.length ? '' : $t('请先在下方勾选至少一个数据来源')">
              <div class="mmw-action-card" :class="{ disabled: !selectedDatasourceIds.length }" @click="runQuickSetupIfReady">
                <ThunderboltOutlined class="mmw-action-icon" />
                <div class="mmw-action-body">
                  <strong>{{ $t('按数据来源铺本体') }}</strong>
                  <span>{{ $t('表→对象、列→属性、外键→关系一次铺好（零 AI、确定性），复核后一次写入') }}</span>
                </div>
                <ArrowRightOutlined class="mmw-action-arrow" />
              </div>
            </a-tooltip>
            <!-- 「基于已有本体继续」「手动逐个搭建」两张卡已删（2026-10-13）：它们通向"在工作台里逐个改对象/属性/关系"，
                 而这套在**手动建模画布 + 共享弹框**里更完整；两处都能改＝用户不知道去哪。
                 要手动改就点右上角「去手动建模画布 →」，或直接在前面的本体模型页/画布上改。 -->
          </div>
        </section>

        <!-- Step 1：对象与属性 -->
        <section v-else-if="currentStep === 1" class="mmw-step-body">
          <div class="mmw-step-head">
            <strong>{{ $t('对象与属性') }}</strong>
            <span>{{ $t('对象就是业务实体（如客户、订单）；属性是它的字段（如姓名、金额）。') }}</span>
          </div>

          <div class="mmw-entity-toolbar">
            <span v-if="activeEntity" class="mmw-toolbar-meta">{{ $t('正在编辑：\u007b0\u007d', [activeEntity.name_zh || activeEntity.class_name || $t('未命名')]) }}</span>
            <span v-else class="mmw-toolbar-meta">{{ $t('在左侧选择或新增一个对象开始编辑') }}</span>
          </div>

          <div v-if="activeEntity" class="mmw-entity-edit">
            <div class="mmw-form-grid mmw-entity-form">
              <label class="mmw-field">
                <span>{{ $t('中文名') }}</span>
                <a-input v-model:value="activeEntity.name_zh" :placeholder="$t('如：客户')" />
              </label>
              <label class="mmw-field">
                <span>{{ $t('英文技术名') }}</span>
                <a-input v-model:value="activeEntity.class_name" :placeholder="$t('如：Customer')" />
              </label>
              <label class="mmw-field mmw-field-full">
                <span>{{ $t('描述（可选）') }}</span>
                <a-input v-model:value="activeEntity.description" :placeholder="$t('一句话说明这个对象是什么')" />
              </label>
              <div class="mmw-field mmw-field-full">
                <span>{{ $t('身份规则（主键）') }}</span>
                <!-- 用户 2026-10-09：物化口径（与目标系统无关的对象级语义）→ identity_rule.row_policy -->
                <div class="mmw-field mmw-field-full">
                  <span>{{ $t('对象生成方式') }}</span>
                  <ObjectRowPolicyField
                    :model-value="(activeEntity.identity_rule || {}).row_policy || 'per_row'"
                    :evidence="entityRowPolicyEvidence(activeEntity)"
                    :validation-attempted="entityRowPolicyValidationAttempted(activeEntity)"
                    @update:model-value="setEntityRowPolicy(activeEntity, $event)"
                  />
                </div>                <div class="mmw-identity-box">
                  <span class="mmw-identity-summary">{{ identitySummary(activeEntity) }}</span>
                  <a-button size="small" :loading="entityIdentityValidating" :disabled="!identityFieldsOf(activeEntity).length" @click="validateEntityIdentityInline(activeEntity)">{{ $t('校验唯一率') }}</a-button>
                  <a-button size="small" @click="openIdentityEditor(activeEntity)">{{ $t('更多设置') }}</a-button>
                </div>
                <div v-if="identityValidationSummary(activeEntity)" class="mmw-identity-metrics">
                  <a-tag v-if="identityValidationSummary(activeEntity).uniqueRate !== null" :color="identityValidationSummary(activeEntity).uniqueRate >= 99.9 ? 'success' : identityValidationSummary(activeEntity).uniqueRate >= 50 ? 'warning' : 'error'"> {{ $t('唯一率 \u007b0\u007d%（\u007b1\u007d/\u007b2\u007d）', [identityValidationSummary(activeEntity).uniqueRate.toFixed(1), identityValidationSummary(activeEntity).distinct, identityValidationSummary(activeEntity).nonEmpty]) }} </a-tag>
                  <a-tag v-if="identityValidationSummary(activeEntity).emptyRate > 0" color="warning">{{ $t('空值率 \u007b0\u007d%', [identityValidationSummary(activeEntity).emptyRate.toFixed(1)]) }}</a-tag>
                  <span class="mmw-identity-scan">{{ $t('扫描 \u007b0\u007d 行', [identityValidationSummary(activeEntity).scanned]) }}</span>
                </div>
                <div v-if="activeEntity.identity_validation?.issues?.length" class="mmw-identity-issue">{{ activeEntity.identity_validation.issues[0]?.message }}</div>
              </div>
            </div>

            <div class="mmw-attr-block">
              <div class="mmw-attr-block-head">
                <strong>{{ $t('属性（\u007b0\u007d）', [activeEntity.attributes?.length || 0]) }}</strong>
                <a-input v-model:value="attrSearch" size="small" :placeholder="$t('搜索属性')" allow-clear class="mmw-attr-search" />
              </div>
              <div class="mmw-attr-table-head">
                <span>{{ $t('英文名') }}</span><span>{{ $t('中文名') }}</span><span>{{ $t('类型') }}</span><span class="mmw-attr-pk">{{ $t('主键') }}</span><span class="mmw-attr-op"></span>
              </div>
              <div v-for="(attr, ai) in filteredAttrs" :key="attr.candidate_key || ai" class="mmw-attr-row">
                <a-input v-model:value="attr.name_en" :placeholder="$t('如 order_id')" @change="markAttrEdited(attr)" />
                <a-input v-model:value="attr.name_zh" :placeholder="$t('如 订单编号')" @change="markAttrEdited(attr)" />
                <a-select v-model:value="attr.governance_type" :options="govTypeOptions" @change="markAttrEdited(attr)" />
                <a-checkbox :checked="identityFieldsOf(activeEntity).includes(attr.name_en)" class="mmw-attr-pk" :title="identityFieldsOf(activeEntity).includes(attr.name_en) ? $t('已设为主键（身份字段）') : $t('设为主键（身份字段）')" @change="(e) => toggleIdentityField(activeEntity, attr, e.target.checked)" />
                <a-button type="link" danger class="mmw-attr-op" @click="removeAttribute(activeEntity, attr)">{{ $t('删除') }}</a-button>
              </div>
              <div v-if="!filteredAttrs.length" class="mmw-attr-empty">{{ $t('暂无属性，点下方「新增属性」开始。') }}</div>
              <a-button class="mmw-attr-add" @click="addBlankAttribute(activeEntity)"><PlusOutlined /> {{ $t('新增属性') }}</a-button>
            </div>
          </div>

          <div v-else class="mmw-empty">
            <div class="mmw-empty-title">{{ $t('还没有对象') }}</div>
            <div class="mmw-empty-desc">{{ $t('点「新增对象」手动创建，或回到上一步选数据来源后点「按数据来源铺本体」自动生成。') }}</div>
            <a-button type="primary" @click="addBlankEntity"><PlusOutlined /> {{ $t('新增对象') }}</a-button>
          </div>
        </section>

        <!-- Step 2：字段映射 -->
        <section v-else-if="currentStep === 2" class="mmw-step-body">
          <div class="mmw-step-head">
            <strong>{{ $t('字段映射') }}</strong>
            <span>{{ $t('左栏勾选源字段 → 中栏选映射方式 → 保存；右栏是本体属性，已连接的有蓝色标记。') }}</span>
          </div>

          <div class="mmw-fm-guide">
            <span class="mmw-fm-guide-step">1</span><span>{{ $t('左侧勾选源字段（可多选/批量）') }}</span>
            <span class="mmw-fm-guide-step">2</span><span>{{ $t('选映射方式') }}</span>
            <span class="mmw-fm-guide-step">3</span><span>{{ $t('选目标（或新建）') }}</span>
            <span class="mmw-fm-guide-step">4</span><span>{{ $t('保存') }}</span>
          </div>

          <div v-if="fmTotalCount > 0 && fmRemainingCount === 0" class="mmw-fm-done"> {{ $t('所有 \u007b0\u007d 个字段都已处理（映射或忽略），可以点「下一步：关系」继续。', [fmTotalCount]) }} <div v-if="stagedFieldMappings.length" class="mmw-fm-pending-note">{{ $t('已暂存 \u007b0\u007d 条字段映射（含一键直映的 direct 映射），将在「确认并写入本体」时一起保存并自动编译。', [stagedFieldMappings.length]) }}</div>
          </div>
          <div v-else class="mmw-fm-progress">
            <div class="mmw-fm-progress-bar"><div class="mmw-fm-progress-fill" :style="{ width: fmProgressPercent + '%' }"></div></div>
            <span>{{ $t('已处理 \u007b0\u007d/\u007b1\u007d，还剩 \u007b2\u007d 个待处理', [fmHandledCount, fmTotalCount, fmRemainingCount]) }}</span>
          </div>

          <div v-if="fmRemainingCount > 0 && stagedFieldMappings.length" class="mmw-fm-hint-line"> {{ $t('按数据来源铺本体已自动生成 \u007b0\u007d 条 direct 映射（提交时保存）；左侧「待处理」只显示还没决定的字段，特殊字段（枚举/忽略/类型转换等）在这里调整。', [stagedFieldMappings.length]) }} </div>

          <div class="mmw-fm-config">
            <!-- 源字段：展示当前选中/编辑的源字段，可移除切换 -->
            <div class="mmw-fm-source">
              <div class="mmw-fm-source-head">
                <strong>{{ $t('源字段') }}</strong>
                <span v-if="fmSelectedFields.length">{{ $t('已选 \u007b0\u007d 个，可点 × 移除', [fmSelectedFields.length]) }}</span>
                <span v-else>{{ $t('尚未选择，请先在左侧勾选源字段') }}</span>
              </div>
              <div v-if="fmSelectedFields.length" class="mmw-fm-source-list">
                <a-tag
                  v-for="(item, i) in fmSelectedFields"
                  :key="i"
                  closable
                  color="blue"
                  @close="removeFmField(item)"
                >
                  {{ item.table.tableAlias || item.table.tableName }}.{{ item.field.fieldName }}
                </a-tag>
              </div>
            </div>

            <div class="mmw-fm-config-row">
              <label class="mmw-field">
                <span>{{ $t('映射方式') }}</span>
                <a-select v-model:value="fmMode">
                  <a-select-option value="direct">{{ $t('直连（原样映射）') }}</a-select-option>
                  <a-select-option value="type_cast">{{ $t('类型转换') }}</a-select-option>
                  <a-select-option value="date_format">{{ $t('规范日期') }}</a-select-option>
                  <a-select-option value="enum_map">{{ $t('枚举映射') }}</a-select-option>
                  <a-select-option value="null_normalize">{{ $t('空值规范化') }}</a-select-option>
                  <a-select-option value="merge">{{ $t('合并多字段') }}</a-select-option>
                  <a-select-option value="split">{{ $t('拆分字段') }}</a-select-option>
                  <a-select-option value="regex_extract">{{ $t('正则提取') }}</a-select-option>
                  <a-select-option value="json_extract">{{ $t('JSON 取值') }}</a-select-option>
                  <a-select-option value="lookup_map">{{ $t('查表映射') }}</a-select-option>
                  <a-select-option value="expression">{{ $t('表达式') }}</a-select-option>
                  <a-select-option value="coalesce">{{ $t('兜底取值') }}</a-select-option>
                  <a-select-option value="ignore">{{ $t('忽略（不建模）') }}</a-select-option>
                  <a-select-option value="llm_structuring">{{ $t('文本结构化（AI 抽取）') }}</a-select-option>
                </a-select>
              </label>
              <template v-if="fmNeedsTarget">
                <label class="mmw-field">
                  <span>{{ $t('目标对象') }}</span>
                  <a-select v-model:value="fmTargetClass" :options="fmObjectOptions" :placeholder="$t('选择或新建对象')" />
                </label>
                <label v-if="fmTargetClass && fmTargetClass !== '__new__'" class="mmw-field">
                  <span>{{ $t('目标属性') }}</span>
                  <a-select v-model:value="fmTargetAttr" :options="fmTargetAttrOptions" :placeholder="$t('选择或新建属性')" />
                </label>
              </template>
            </div>

            <!-- 新建对象：英文 + 中文 -->
            <div v-if="fmNeedsTarget && fmTargetClass === '__new__'" class="mmw-fm-params">
              <div class="mmw-fm-params-title">{{ $t('新建本体对象') }}</div>
              <div class="mmw-fm-config-row">
                <label class="mmw-field"><span>{{ $t('英文技术名') }}</span><a-input v-model:value="fmNewClassName" :placeholder="$t('如 Customer')" /></label>
                <label class="mmw-field"><span>{{ $t('中文名') }}</span><a-input v-model:value="fmNewClassNameZh" :placeholder="$t('如 客户')" /></label>
              </div>
            </div>
            <!-- 新建属性：英文 + 中文 + 类型 -->
            <div v-if="fmNeedsTarget && fmTargetClass && fmTargetClass !== '__new__' && fmTargetAttr === '__new__'" class="mmw-fm-params">
              <div class="mmw-fm-params-title">{{ $t('新建本体属性') }}</div>
              <div class="mmw-fm-config-row">
                <label class="mmw-field"><span>{{ $t('英文名') }}</span><a-input v-model:value="fmNewAttrName" :placeholder="$t('如 order_amount')" /></label>
                <label class="mmw-field"><span>{{ $t('中文名') }}</span><a-input v-model:value="fmNewAttrNameZh" :placeholder="$t('如 订单金额')" /></label>
                <label class="mmw-field"><span>{{ $t('类型') }}</span><a-select v-model:value="fmNewAttrType" :options="govTypeOptions" /></label>
              </div>
            </div>
            <div class="mmw-fm-mode-desc">{{ fmModeDescription }}</div>

            <!-- type_cast：源类型 → 目标类型 -->
            <div v-if="fmMode === 'type_cast'" class="mmw-llm-hint">{{ $t('类型转换：\u007b0\u007d → \u007b1\u007d（目标类型即目标属性的类型，新建属性时可在上方选择类型）。', [fmCastSourceTypeLabel, fmCastTargetTypeLabel]) }}</div>

            <!-- date_format：输入/输出日期格式 -->
            <div v-if="fmMode === 'date_format'" class="mmw-fm-params">
              <div class="mmw-fm-params-title">{{ $t('规范日期格式') }}</div>
              <div class="mmw-fm-config-row">
                <label class="mmw-field"><span>{{ $t('输入日期格式') }}</span><a-input v-model:value="fmInputFormat" :placeholder="$t('如 %Y/%m/%d，多个用逗号分隔')" /></label>
                <label class="mmw-field"><span>{{ $t('输出日期格式') }}</span><a-input v-model:value="fmOutputFormat" :placeholder="$t('如 %Y-%m-%d')" /></label>
              </div>
            </div>

            <!-- null_normalize：空值识别范围 -->
            <div v-if="fmMode === 'null_normalize'" class="mmw-fm-params">
              <div class="mmw-fm-params-title">{{ $t('空值识别范围（逗号分隔）') }}</div>
              <a-input v-model:value="fmEmptyValues" :placeholder="$t('如 null, NULL, N/A, -')" />
            </div>

            <!-- enum_map / lookup_map：映射表 + 未命中默认值 -->
            <div v-if="fmMode === 'enum_map' || fmMode === 'lookup_map'" class="mmw-fm-params">
              <div class="mmw-fm-params-title">{{ $t('\u007b0\u007d：源值 → 目标值', [fmMode === 'enum_map' ? $t('枚举映射') : $t('查表映射')]) }}</div>
              <div v-for="(row, index) in fmEnumMappings" :key="index" class="mmw-enum-row">
                <a-input v-model:value="row.sourceValue" :placeholder="$t('源值（如 A）')" />
                <ArrowRightOutlined />
                <a-input v-model:value="row.targetValue" :placeholder="$t('目标值（如 有效）')" />
                <a-button type="link" danger @click="fmEnumMappings.splice(index, 1)">{{ $t('删除') }}</a-button>
              </div>
              <a-button size="small" @click="fmEnumMappings.push({ sourceValue: '', targetValue: '' })">{{ $t('+ 添加映射值') }}</a-button>
              <label class="mmw-field"><span>{{ $t('未命中默认值（可留空保留原值）') }}</span><a-input v-model:value="fmDefault" :placeholder="$t('如 未知')" /></label>
            </div>

            <!-- expression：表达式 + 业务说明 -->
            <div v-if="fmMode === 'expression'" class="mmw-fm-params">
              <div class="mmw-fm-params-title">{{ $t('表达式：用') }} <code>{source}</code> {{ $t('表示源字段值，如') }} <code>upper({source})</code></div>
              <a-input v-model:value="fmExpression" :placeholder="$t('表达式，如 amount * rate')" />
              <label class="mmw-field"><span>{{ $t('表达式说明（业务语言）') }}</span><a-input v-model:value="fmDescription" :placeholder="$t('如：金额 = 单价 × 数量')" /></label>
            </div>

            <!-- regex_extract：正则 + 分组 + 未匹配默认值 -->
            <div v-if="fmMode === 'regex_extract'" class="mmw-fm-params">
              <div class="mmw-fm-params-title">{{ $t('正则提取') }}</div>
              <div class="mmw-fm-config-row">
                <label class="mmw-field"><span>{{ $t('正则表达式') }}</span><a-input v-model:value="fmPattern" :placeholder="$t('如 ([0-9]\u007b11\u007d)')" /></label>
                <label class="mmw-field"><span>{{ $t('提取分组') }}</span>
                  <a-select v-model:value="fmGroup">
                    <a-select-option :value="0">{{ $t('完整匹配') }}</a-select-option>
                    <a-select-option :value="1">{{ $t('第 1 个分组') }}</a-select-option>
                    <a-select-option :value="2">{{ $t('第 2 个分组') }}</a-select-option>
                    <a-select-option :value="3">{{ $t('第 3 个分组') }}</a-select-option>
                  </a-select>
                </label>
              </div>
              <label class="mmw-field"><span>{{ $t('未匹配默认值（可留空）') }}</span><a-input v-model:value="fmDefault" :placeholder="$t('如 未知')" /></label>
            </div>

            <!-- json_extract：JSON 路径 + 是否序列化 + 缺省值 -->
            <div v-if="fmMode === 'json_extract'" class="mmw-fm-params">
              <div class="mmw-fm-params-title">{{ $t('JSON 取值：从勾选的半结构化源字段里按键路径取值（路径语法与同步侧同一套算子）') }}</div>
              <div class="mmw-fm-config-row">
                <label class="mmw-field"><span>{{ $t('JSON 路径（必填）') }}</span><a-input v-model:value="fmJsonPath" :placeholder="$t('如 $.user.name 或 items[0].id')" /></label>
                <label class="mmw-field"><span>{{ $t('取值对象/数组时序列化为 JSON 文本') }}</span><a-switch v-model:checked="fmJsonAsJson" /></label>
              </div>
              <label class="mmw-field"><span>{{ $t('取不到时的缺省值（可留空）') }}</span><a-input v-model:value="fmDefault" :placeholder="$t('如 未知')" /></label>
            </div>

            <!-- merge/concat：多源字段 + 分隔符 -->
            <div v-if="fmMode === 'merge' || fmMode === 'concat'" class="mmw-fm-params">
              <div class="mmw-fm-params-title">{{ $t('合并多字段：在左侧勾选多个源字段（顺序 = 勾选先后），拼成一个目标属性') }}</div>
              <div class="mmw-fm-selected">{{ $t('已选字段：\u007b0\u007d', [fmSelectedFields.map(i => (i.table.tableAlias || i.table.tableName) + '.' + i.field.fieldName).join(' + ') || $t('（未选，请到左侧勾选）')]) }}</div>
              <label class="mmw-field"><span>{{ $t('拼接分隔符') }}</span><a-input v-model:value="fmSeparator" :placeholder="$t('如 -、空格、/')" /></label>
            </div>

            <!-- coalesce：优先级（左侧勾选顺序）+ 全部为空默认值 -->
            <div v-if="fmMode === 'coalesce'" class="mmw-fm-params">
              <div class="mmw-fm-params-title">{{ $t('兜底取值：按左侧勾选顺序取第一个非空字段') }}</div>
              <label class="mmw-field"><span>{{ $t('全部为空时的默认值（可留空）') }}</span><a-input v-model:value="fmDefault" :placeholder="$t('如 未知')" /></label>
            </div>

            <!-- split：分隔符 + 多目标属性 -->
            <div v-if="fmMode === 'split'" class="mmw-fm-params">
              <div class="mmw-fm-params-title">{{ $t('拆分字段：按分隔符拆成多个目标属性（第 1 个 = 索引 0，以此类推）') }}</div>
              <label class="mmw-field"><span>{{ $t('分隔符') }}</span><a-input v-model:value="fmSeparator" :placeholder="$t('如 , 或 /')" /></label>
              <div class="mmw-split-targets">
                <div v-for="(target, index) in fmSplitTargets" :key="index" class="mmw-split-target-row">
                  <span class="mmw-split-target-index">{{ $t('第 \u007b0\u007d 段', [index]) }}</span>
                  <a-select v-model:value="target.class_name" :options="fmObjectOptions" :placeholder="$t('对象')" style="flex:1" />
                  <a-select v-model:value="target.attribute_name" :options="[...(fmAttrOptionsFor(target.class_name === '__new__' ? '' : target.class_name)), { label: $t('＋ 新建属性'), value: '__new__' }]" :placeholder="$t('属性')" style="flex:1" />
                  <a-button type="link" danger @click="fmSplitTargets.splice(index, 1)">{{ $t('删除') }}</a-button>
                </div>
                <a-button size="small" @click="fmSplitTargets.push({ class_name: fmTargetClass.value !== '__new__' ? fmTargetClass.value : '', attribute_name: '__new__' })">{{ $t('+ 添加目标属性') }}</a-button>
              </div>
            </div>

            <!-- ignore：原因 -->
            <label v-if="fmMode === 'ignore'" class="mmw-field">
              <span>{{ $t('忽略原因') }}</span>
              <a-input v-model:value="fmIgnoreReason" :placeholder="$t('如：技术字段，不建模')" />
            </label>

            <!-- llm_structuring：语义层抽取契约（输出属性 + 抽取说明） -->
            <div v-if="fmMode === 'llm_structuring'" class="mmw-fm-params">
              <div class="mmw-fm-params-title">{{ $t('文本结构化抽取：定义要抽成哪些属性、怎么抽（输入字段 = 左侧勾选的源字段）') }}</div>
              <label class="mmw-field"><span>{{ $t('抽取说明（整体口径）') }}</span><a-input v-model:value="fmLlmInstruction" :placeholder="$t('如：从客户留言中抽取诉求与情绪')" /></label>
              <div class="mmw-llm-outputs">
                <div v-for="(out, index) in fmLlmOutputs" :key="index" class="mmw-llm-output-row">
                  <a-input v-model:value="out.name_en" :placeholder="$t('输出属性英文名')" style="flex:1" />
                  <a-input v-model:value="out.name_zh" :placeholder="$t('中文名')" style="width:110px" />
                  <a-input v-model:value="out.instruction" :placeholder="$t('这个属性怎么抽（依据）')" style="flex:2" />
                  <a-button type="link" danger @click="fmLlmOutputs.splice(index, 1)">{{ $t('删除') }}</a-button>
                </div>
                <a-button size="small" @click="fmLlmOutputs.push({ name_en: '', name_zh: '', instruction: '' })">{{ $t('+ 添加输出属性') }}</a-button>
              </div>
            </div>
          </div>

          <div class="mmw-fm-actions">
            <span class="mmw-fm-mode-hint">{{ fmIsEditing ? $t('正在编辑 1 个已映射字段') : fmSelectedFields.length ? $t('批量映射 \u007b0\u007d 个字段', [fmSelectedFields.length]) : $t('先在左侧勾选字段') }}</span>
            <a-button size="small" @click="selectAllFmFields">{{ $t('全选待处理') }}</a-button>
            <a-button size="small" @click="deselectAllFmFields">{{ $t('清空选择') }}</a-button>
            <a-button type="primary" :disabled="!canApplyFm" :loading="fmSaving" @click="saveFieldMappings">
              {{ fmIsEditing ? $t('保存修改') : $t('保存（\u007b0\u007d 字段）', [fmSelectedFields.length]) }}
            </a-button>
          </div>
        </section>

        <!-- Step 3：关系 -->
        <section v-else-if="currentStep === 3" class="mmw-step-body">
          <div class="mmw-step-head">
            <strong>{{ $t('关系') }}</strong>
            <span>{{ $t('对象之间是什么关系（如：订单「归属于」客户）；受控样本可用时可评估关联度。') }}</span>
          </div>

          <div class="mmw-rel-toolbar">
            <a-button type="primary" @click="openRelationEditor(null)"><PlusOutlined /> {{ $t('新增关系') }}</a-button>
            <a-button :loading="scoringRelationship" :disabled="!scoreableRelationships.length" @click="scoreAllRelationships">{{ $t('计算关联度（\u007b0\u007d）', [scoreableRelationships.length]) }}</a-button>
          </div>
          <p v-if="existingRelationshipCount" class="mmw-rel-note"> {{ $t('已加载当前本体的 \u007b0\u007d 条关系；没改过的不会重写，改过的随「确认并写入」一起更新。', [existingRelationshipCount]) }} </p>

          <div v-if="relationships.length" class="mmw-rel-list">
            <div v-for="(rel, ri) in relationships" :key="rel.candidate_key || ri" class="mmw-rel-row">
              <div class="mmw-rel-path">
                <div class="mmw-rel-endpoints">
                  <span class="mmw-rel-endpoint">
                    <b>{{ classLabel(rel.source_class || classOfTable(rel.source_table)) || rel.source_class || rel.source_table || '?' }}</b>
                    <em class="mmw-rel-en">{{ rel.source_class || rel.source_table || '' }}</em>
                  </span>
                  <span class="mmw-rel-predicate">
                    {{ rel.predicate_zh || $t('归属于') }}<em class="mmw-rel-en">{{ rel.predicate_en || '' }}</em>
                  </span>
                  <span class="mmw-rel-endpoint">
                    <b>{{ classLabel(rel.target_class || classOfTable(rel.target_table)) || rel.target_class || rel.target_table || '?' }}</b>
                    <em class="mmw-rel-en">{{ rel.target_class || rel.target_table || '' }}</em>
                  </span>
                </div>
              </div>
              <span class="mmw-rel-match">
                <a-tag v-if="rel.existing === true" :color="rel.edited === true ? 'warning' : 'default'">{{ rel.edited === true ? $t('已改动') : $t('已在本体') }}</a-tag>
                <a-tag v-if="rel.source_table && rel.target_table" :color="matchTagColor(rel)" :title="matchTitle(rel)">{{ matchLabel(rel) }}</a-tag>
                <a-tag v-else-if="rel.existing !== true">{{ $t('手填关系') }}</a-tag>
              </span>
              <a-space size="small">
                <a-button size="small" @click="openRelationEditor(rel)">{{ $t('编辑') }}</a-button>
                <a-button size="small" danger @click="removeRelationship(rel)">{{ $t('删除') }}</a-button>
              </a-space>
            </div>
          </div>
          <div v-else class="mmw-empty">
            <div class="mmw-empty-title">{{ $t('还没有关系') }}</div>
            <div class="mmw-empty-desc">{{ $t('点「新增关系」补充对象之间的业务关系，或先点「按数据来源铺本体」自动生成外键关系。') }}</div>
            <a-button type="primary" @click="openRelationEditor(null)"><PlusOutlined /> {{ $t('新增关系') }}</a-button>
          </div>
        </section>

        <!-- Step 4：业务域 -->
        <section v-else-if="currentStep === 4" class="mmw-step-body">
          <div class="mmw-step-head">
            <strong>{{ $t('业务域分组') }}</strong>
            <span>{{ $t('把对象归到不同业务域（不填则默认「默认域」）；按数据来源铺本体时会自动按表名聚类。') }}</span>
          </div>

          <div class="mmw-domain-block">
            <div class="mmw-domain-list">
              <div v-for="(domain, index) in domains" :key="index" class="mmw-domain-row">
                <a-input v-model:value="domain.name" :placeholder="$t('域名（如：客户域）')" class="mmw-domain-name" />
                <a-select
                  v-model:value="domain.entity_keys"
                  mode="tags"
                  :options="entityOptions"
                  :placeholder="$t('选择归属对象（可多选）')"
                  class="mmw-domain-select"
                  :dropdown-match-select-width="false"
                />
                <a-button type="link" danger @click="domains.splice(index,1)">{{ $t('删除') }}</a-button>
              </div>
              <a-button class="mmw-domain-add" @click="domains.push({ name: '', entity_keys: [] })">{{ $t('＋ 添加域') }}</a-button>
            </div>
          </div>
        </section>
      </main>

      <!-- 右栏：字段映射步骤=本体对象/属性（连线目标侧），其他步骤=统计摘要 -->
      <aside ref="mmwRightRef" class="mmw-right" v-show="!threeCollapsed">
        <template v-if="currentStep === 2">
          <div class="mmw-right-card mmw-right-onto">
            <div class="mmw-right-title">{{ $t('本体对象 / 属性（连线目标）') }}</div>
            <div class="mmw-onto-filters">
              <a-input v-model:value="fmOntoObjectFilter" size="small" :placeholder="$t('筛选对象')" allow-clear class="mmw-onto-search" />
              <a-input v-model:value="fmOntoAttrFilter" size="small" :placeholder="$t('筛选属性（英文/中文名）')" allow-clear class="mmw-onto-search" />
            </div>
            <div class="mmw-onto-list">
              <div v-for="entity in filteredFmEntities" :key="entity.candidate_key" class="mmw-onto-group">
                <div
                  class="mmw-onto-object"
                  :class="{ collapsed: !isFmObjectExpanded(entity.candidate_key) }"
                  :title="$t('\u007b0\u007d（\u007b1\u007d）· 展开/收起', [entity.name_zh || entity.class_name || $t('未命名'), entity.class_name])"
                  @click="toggleFmObject(entity.candidate_key)"
                >
                  <span class="mmw-caret">{{ isFmObjectExpanded(entity.candidate_key) ? '▾' : '▸' }}</span>
                  <span class="mmw-onto-object-name">{{ entity.name_zh || entity.class_name || $t('未命名') }}</span>
                  <em>{{ entity.class_name }}</em>
                  <span class="mmw-onto-object-count">{{ $t('\u007b0\u007d 属性', [(entity.attributes || []).length]) }}</span>
                </div>
                <template v-if="isFmObjectExpanded(entity.candidate_key)">
                  <div
                    v-for="(attr, attrIndex) in (entity.attributes || [])"
                    :key="attr.candidate_key || attr.name_en || attrIndex"
                    class="mmw-onto-attr"
                    :class="{ connected: fmSourcesForAttr(entity.class_name, fmAttributeKey(attr, attrIndex)).length > 0, active: fmTargetClass === entity.class_name && fmTargetAttr === fmAttributeKey(attr, attrIndex) }"
                    :data-fm-attr="entity.class_name + '::' + fmAttributeKey(attr, attrIndex)"
                    @click="focusFmAttr(entity.class_name, fmAttributeKey(attr, attrIndex))"
                  >
                    <span class="mmw-onto-attr-name">{{ attr.name_zh || attr.name_en || attr.attr_key }}<em>{{ fmAttributeKey(attr, attrIndex) }}</em></span>
                    <span class="mmw-onto-attr-type">{{ attr.governance_type || '-' }}</span>
                    <a-tag v-if="fmSourcesForAttr(entity.class_name, fmAttributeKey(attr, attrIndex)).length" color="blue" size="small">{{ $t('\u007b0\u007d 源', [fmSourcesForAttr(entity.class_name, fmAttributeKey(attr, attrIndex)).length]) }}</a-tag>
                    <a-tag v-else color="default" size="small">{{ $t('未映射') }}</a-tag>
                  </div>
                </template>
              </div>
              <div v-if="!filteredFmEntities.length" class="mmw-left-empty">{{ $t('没有匹配的对象') }}</div>
            </div>
          </div>
        </template>
        <template v-else>
          <div class="mmw-right-card">
            <div class="mmw-right-title">{{ $t('本次建模') }}</div>
            <div class="mmw-stat-row"><span>{{ $t('数据来源') }}</span><b>{{ selectedDatasourceIds.length }}</b></div>
            <div class="mmw-stat-row"><span>{{ $t('对象') }}</span><b>{{ entities.length }}</b></div>
            <div class="mmw-stat-row"><span>{{ $t('属性') }}</span><b>{{ attrCount }}</b></div>
            <div class="mmw-stat-row"><span>{{ $t('关系') }}</span><b>{{ relationships.length }}</b></div>
            <div class="mmw-stat-row"><span>{{ $t('字段映射') }}</span><b>{{ fmCount }}</b></div>
          </div>
          <div class="mmw-right-card mmw-right-tip">
            <div class="mmw-right-title">{{ $t('当前步骤') }}</div>
            <p>{{ stepTip }}</p>
          </div>
        </template>
      </aside>
    </div>

    <!-- ========== 底部操作 ========== -->
    <template #footer>
      <a-space>
        <!-- 2026-10-15：从横向提示语挪到这里（横向那行是步骤说明，塞链接打断阅读且两种 mode 语义不同）。 -->
        <a class="mmw-footer-canvas-link" @click="emit('open-canvas')">{{ $t('去手动建模画布 →') }}</a>
        <!-- mapping 入口（批量字段映射）没有"步骤"：它每一步保存都是立即生效的（见 fmDeferredSave），
             所以底部只留一个「关闭」，不要把「上一步/下一步/确认并写入本体」摆出来。 -->
        <a-button v-if="mode !== 'mapping'" @click="handleClose">{{ $t('取消') }}</a-button>
        <a-button v-if="mode !== 'mapping' && currentStep > 0" @click="currentStep--">{{ $t('上一步') }}</a-button>
        <a-button v-if="mode !== 'mapping' && currentStep < 4" type="primary" @click="currentStep++">{{ nextStepLabel }}</a-button>
        <a-button v-else-if="mode !== 'mapping'" type="primary" :loading="committing" @click="handleCommit">{{ $t('确认并写入本体') }}</a-button>
        <a-button v-if="mode === 'mapping'" type="primary" @click="handleClose">{{ $t('关闭') }}</a-button>
      </a-space>
    </template>
  </a-modal>

  <!-- 共享弹框 -->
  <ObjectModal v-if="identityEditorOpen" :open="identityEditorOpen" :is-editing="true" :form-data="identityEditorForm" :source-schema-tables="props.sourceSchemaTables || []" :can-edit="true" @cancel="identityEditorOpen=false" @ok="handleIdentitySaved" @validate-identity="handleIdentityEditorValidate" />
  <RelationModal v-if="relationEditorOpen" :open="relationEditorOpen" :is-editing="!!relationEditorKey" :persisted="!!persistedRelationKey" :project-id="props.projectId" :ontology-id="props.ontologyId" :form-data="relationEditorForm" :classes="relationClassOptions" :source-schema-tables="props.sourceSchemaTables || []" :relationship-key="persistedRelationKey" :draft-pending="relationships.some(row => row.candidate_key === relationEditorKey && row.edited === true)" @cancel="relationEditorOpen=false" @ok="handleRelationSaved" @open-modeling-scope="payload => { relationEditorOpen = false; emit('update:open', false); emit('open-modeling-scope', payload) }" />
</template>

<script setup>
import { createRelationshipDefinition, cloneRelationshipDefinition, relationshipDefinitionPayload, isObjectRelationship } from '@/views/ontology-modeling/objectRelationshipDefinition.js'
import { relationshipSaveFeedback } from '@/views/ontology-modeling/relationshipValidation.js'
import { computed, h, nextTick, reactive, ref, watch } from 'vue'
import { message, Modal } from 'ant-design-vue'
import { ArrowRightOutlined, PlusOutlined, ThunderboltOutlined } from '@ant-design/icons-vue'
import ObjectModal from '@/views/ontology-modeling/components/ObjectModal.vue'
import RelationModal from '@/views/ontology-modeling/components/RelationModal.vue'
import { buildBatchFieldMappings, buildDirectMapping, buildFieldMappingDefinitions, fieldMappingModeDescriptions } from './batchFieldMappingBuilder.js'
import { buildFieldMappingInfoFromDefinitions, buildManualModelingDraft } from './manualModelingDraft.js'
import { ensureEntityCandidateKeys, resolveOntologyAttributeKey } from './workbenchMappingUtils.js'
import { buildIdentityExpression } from '../ontology-modeling/identityRuleExpression.js'
import {
  ONTOLOGY_ATTRIBUTE_DELETE_IMPACTS,
  ONTOLOGY_OBJECT_DELETE_IMPACTS,
  ONTOLOGY_RELATIONSHIP_DELETE_IMPACTS,
} from '@/utils/ontologyDeleteConfirm.js'
import api from '@/api'
import { t as i18nT } from '@/i18n'
import {
  readRowPolicyEvidence,
  recommendedRowPolicyPatch,
  resolveRowPolicyDecision,
} from '@/components/ontology/objectRowPolicyDecision.js'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: Number, default: 0 },
  ontologyId: { type: Number, default: 0 },
  sourceSchemaTables: { type: Array, default: () => [] },
  // 从外部入口（覆盖面板/属性保存桥接）直接跳到指定步骤：0=数据来源 1=对象 2=字段映射 3=关系
  initialStep: { type: Number, default: 0 },
  // 已落库的本体对象（用于直接跳到字段映射步骤时，目标对象/属性下拉有可选项）
  initialEntities: { type: Array, default: () => [] },
  // 外部入口预选的目标属性（保存属性后桥接字段映射）
  initialFieldMappingTarget: { type: Object, default: null },
  /**
   * 入口口径（2026-10-13 用户拍板"先 C 后 A"，本轮落地 A）：
   *  · `'prefill'`（默认）＝「按数据来源铺本体」：选数据来源 → 按 Schema 预填（表→对象、列→属性、外键→关系）
   *    → 复核 → 一次写入；
   *  · `'mapping'`        ＝「批量字段映射」：只看字段映射那一步（字段→属性的批量精修），
   *    从属性弹框 / 画布「补映射」深链进入，每步保存即时生效，没有步骤导航。
   * 两种入口都**不再提供"手动逐个搭建 / 基于已有本体继续"**：对象/属性/关系/业务域的手动编辑
   * 统一归**手动建模画布 + 既有共享弹框**（两处都能改＝用户不知道去哪）。
   */
  mode: { type: String, default: 'prefill' },
})
const emit = defineEmits(['update:open', 'committed', 'deleted', 'open-canvas', 'open-modeling-scope'])

// ── 步骤 ──
/** 弹框标题按入口给（见 `mode` 的注释）：同一份组件、两条专用入口，各自说人话。 */
const workbenchTitle = computed(() => (props.mode === 'mapping' ? i18nT('批量字段映射') : i18nT('按数据来源铺本体')))
const currentStep = ref(props.mode === 'mapping' ? 2 : 0)
// 2026-10-15（用户拍板）：原「建模决策清单」弹框入口已从这里删除（与画布的就地裁决重复，画布是唯一裁决面）。
// 历史实现的独立弹框仍在 ./WorkbenchModelingDecisionsPanel.vue，但已不被任何入口挂载——不要再加回来。
const windowWidth = ref(window.innerWidth)
const threeCollapsed = computed(() => windowWidth.value < 1000)
window.addEventListener('resize', () => { windowWidth.value = window.innerWidth })
// 左右两栏滚动容器引用（点字段/属性时联动滚动到匹配项）
const mmwLeftRef = ref(null)
const mmwRightRef = ref(null)
// 左栏滚动到某源字段；右栏滚动到某本体属性（目标所在的分组会被先展开，否则元素还不在 DOM 里）
async function scrollLeftToField(tableName, fieldName) {
  expandFmTable(fmTableKeyOf(tableName))
  await nextTick()
  const el = mmwLeftRef.value?.querySelector(`[data-fm-field="${CSS.escape(fmFieldKey(tableName, fieldName))}"]`)
  el?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
}
async function scrollRightToAttr(className, attrName) {
  expandFmObject(className)
  await nextTick()
  const el = mmwRightRef.value?.querySelector(`[data-fm-attr="${CSS.escape(className + '::' + attrName)}"]`)
  el?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
}

const stepTips = [
  i18nT('勾选数据来源 → 点「按数据来源铺本体」：表→对象、列→属性、外键→关系一次铺好，然后逐步复核。'),
  i18nT('定义对象（业务实体）和它的属性；身份规则决定每个对象的唯一标识。'),
  i18nT('把源字段接到对象属性上；保存后规则自动编译。'),
  i18nT('补充对象之间的业务关系，可评估受控样本命中率。'),
  i18nT('把对象归到不同业务域，便于按域浏览。'),
]
const stepTip = computed(() => stepTips[currentStep.value] || '')
const nextStepLabel = computed(() => {
  const labels = [i18nT('下一步：对象'), i18nT('下一步：字段映射'), i18nT('下一步：关系'), i18nT('下一步：业务域'), '']
  return labels[currentStep.value] || i18nT('下一步')
})
function goToStep(step) {
  if (Number.isInteger(step) && step >= 0 && step <= 4) currentStep.value = step
}

// ── Step 0：数据来源选择 ──
const datasourceOptions = ref([])
const selectedDatasourceIds = ref([])
const datasourceLoading = ref(false)
const domains = ref([])
// 默认业务域默认全选所有对象（用户之后可手动调整）
function syncDefaultDomainEntityKeys() {
  const defaultDomain = domains.value.find(d => d.name === '默认域')
  if (defaultDomain) {
    defaultDomain.entity_keys = entities.value.map(e => e.class_name).filter(Boolean)
  }
}

async function loadDatasources() {
  datasourceLoading.value = true
  try {
    const resp = await api.dataAccess.listSources({ project_id: props.projectId })
    const rows = resp?.sources ?? resp?.items ?? resp?.list ?? (Array.isArray(resp) ? resp : [])
    datasourceOptions.value = (Array.isArray(rows) ? rows : [])
      .map(item => ({
        value: Number(item?.id ?? item?.datasource_id),
        label: String(item?.name || item?.datasource_name || `#${item?.id}`),
        tableCount: Number(item?.table_count ?? 0) || 0,
      })).filter(item => Number.isFinite(item.value) && item.value > 0)
  } finally { datasourceLoading.value = false }
}
function toggleDatasource(id) {
  const set = new Set(selectedDatasourceIds.value)
  if (set.has(id)) set.delete(id); else set.add(id)
  selectedDatasourceIds.value = [...set]
}
function runQuickSetupIfReady() {
  if (!selectedDatasourceIds.value.length) { message.info(i18nT('请先勾选至少一个数据来源')); return }
  runQuickSetup()
}

// ── 共享数据 ──
const entities = ref([])
const relationships = ref([])
const activeEntityKey = ref('')
const activeEntity = computed(() => entities.value.find(e => e.candidate_key === activeEntityKey.value) || entities.value[0] || null)
const entityOptions = computed(() => entities.value.map(e => ({ label: e.name_zh || e.class_name || i18nT('未命名'), value: e.class_name }) ))
const attrCount = computed(() => entities.value.reduce((s, e) => s + (e.attributes?.length || 0), 0))
const govTypeOptions = [{ value:'varchar', label:'varchar' },{ value:'int', label:'int' },{ value:'double', label:'double' },{ value:'boolean', label:'boolean' },{ value:'date', label:'date' },{ value:'datetime', label:'datetime' },{ value:'text', label:'text' }]

// ── Step 1：对象与属性编辑（含搜索） ──
const objectSearch = ref('')
const attrSearch = ref('')
const filteredEntities = computed(() => {
  const q = objectSearch.value.trim().toLowerCase()
  if (!q) return entities.value
  return entities.value.filter(e => (e.name_zh || '').toLowerCase().includes(q) || (e.class_name || '').toLowerCase().includes(q))
})
const filteredAttrs = computed(() => {
  const attrs = activeEntity.value?.attributes || []
  const q = attrSearch.value.trim().toLowerCase()
  if (!q) return attrs
  return attrs.filter(a => (a.name_en || '').toLowerCase().includes(q) || (a.name_zh || '').toLowerCase().includes(q))
})
/**
 * 用户 2026-10-09：物化口径（`identity_rule.row_policy`）—— 与目标系统无关的对象级语义，
 * 走共享控件 `ObjectRowPolicyField` 读写；平台侧提升为一等字段 object_row_policy 下发给四个目标。
 */
function setEntityRowPolicy(entity, value) {
  if (!entity) return
  if (!entity.identity_rule || typeof entity.identity_rule !== 'object') entity.identity_rule = {}
  // 用户手动改过 ⇒ 本次会话不再被数据判定覆盖（用户 2026-10-10）
  entity.__rowPolicyManualOverride = true
  entity.identity_rule.row_policy = value === 'distinct_by_identity' ? 'distinct_by_identity' : 'per_row'
}

/** 「对象生成方式」的样本依据（与弹框同一份纯函数判定规则）。 */
function entityRowPolicyEvidence(entity = {}) {
  const rule = entity?.identity_rule || {}
  return readRowPolicyEvidence(entity?.identity_validation || rule.sample_validation)
}

function entityRowPolicyValidationAttempted(entity = {}) {
  const rule = entity?.identity_rule || {}
  return Boolean(entity?.identity_validation || rule.sample_validation)
}

/**
 * 用样本依据把「对象生成方式」定下来（用户 2026-10-10）：
 * 判定规则在 `objectRowPolicyDecision.js`；用户手动改过则不覆盖。
 */
function applyRecommendedRowPolicy(entity) {
  if (!entity) return
  const rule = entity.identity_rule && typeof entity.identity_rule === 'object' ? entity.identity_rule : {}
  const decision = resolveRowPolicyDecision({
    evidence: entityRowPolicyEvidence(entity),
    validationAttempted: entityRowPolicyValidationAttempted(entity),
    current: rule.row_policy || 'per_row',
  })
  const patch = recommendedRowPolicyPatch(decision, { manualOverride: Boolean(entity.__rowPolicyManualOverride) })
  if (!patch) return
  if (String(rule.row_policy || 'per_row') === patch) return
  entity.identity_rule = { ...rule, row_policy: patch }
}
function identitySummary(entity) {
  const rule = entity?.identity_rule
  const fields = Array.isArray(rule?.source_key_fields) ? rule.source_key_fields.filter(Boolean) : []
  if (!fields.length) return i18nT('尚未配置主键（保存时需指定唯一标识字段）')
  const tag = fields.length > 1 ? i18nT('复合主键') : i18nT('单字段主键')
  return `${tag}：${fields.join('、')}`
}
function addBlankEntity() {
  const key = `ent_manual_${Date.now()}_${entities.value.length}`
  const entity = {
    candidate_key: key,
    table_name: '',
    class_name: '',
    name_en: '',
    name_zh: '',
    description: '',
    domain: domains.value[0]?.domain_key || domains.value[0]?.name || '',
    identity_rule: null,
    attributes: [],
  }
  entities.value.push(entity)
  activeEntityKey.value = key
}
// ── 删除：工作台里对**已落库**的对象/属性一律立即真删（DELETE 接口，不做"提交时按清单删"），
//    未落库的草稿项只从本次草稿移除。删除前必须二次确认，并把影响讲清楚（用户要求：
//    真删、不可撤销、属性全没、目标端也会删、同步过就要重新同步……）。
//    影响文案与确认框统一在 `@/utils/ontologyDeleteConfirm.js`（各处"删除关系/对象/属性"共用一份），
//    这里只补"该对象 N 个属性会一起删"这类带数量的前置条目。
const DELETE_IMPACT_COMMON_ENTITY = ONTOLOGY_OBJECT_DELETE_IMPACTS
const DELETE_IMPACT_COMMON_ATTRIBUTE = ONTOLOGY_ATTRIBUTE_DELETE_IMPACTS

function isPersistedEntity(entity = {}) {
  return Boolean(String(entity?.class_name || entity?.entity_key || '').trim())
}

function isPersistedAttribute(attr = {}) {
  return Boolean(String(attr?.attr_key || '').trim())
}

/** 构建二次确认内容：标题 + 明确的"真删"字样 + 影响清单（列表形式，逐条看得懂）。 */
function confirmRealDelete({ title, subject, impacts = [], okText = i18nT('确认真删'), onOk }) {
  Modal.confirm({
    title,
    width: 620,
    okText,
    okType: 'danger',
    cancelText: i18nT('取消'),
    content: h('div', { style: 'max-height: 360px; overflow: auto;' }, [
      h('p', { style: 'margin: 0 0 8px; font-weight: 600; color: #b91c1c;' }, i18nT('{0}将被永久删除，请确认你了解下面的影响：', [subject])),
      h('ul', { style: 'margin: 0; padding-left: 18px;' }, impacts.map(text => h('li', { style: 'margin: 3px 0; line-height: 18px;' }, text))),
    ]),
    async onOk() {
      await onOk()
    },
  })
}

/** 草稿项（尚未写入本体）：只清本次草稿，不调接口。 */
function confirmDraftRemove({ title, subject, onOk }) {
  Modal.confirm({
    title,
    okText: i18nT('移除'),
    okType: 'danger',
    cancelText: i18nT('取消'),
    content: h('div', {}, [
      h('p', { style: 'margin: 0 0 6px; font-weight: 600;' }, i18nT('从本次草稿移除{0}？', [subject])),
      h('p', { style: 'margin: 0; color: #64748b; line-height: 18px;' }, i18nT('它还没有写入本体，移除只影响这次草稿，不会改动已落库的本体。')),
    ]),
    async onOk() {
      await onOk()
    },
  })
}

function removeEntity(entity) {
  if (!entity) return
  const className = String(entity.class_name || entity.entity_key || '').trim()
  const label = entity.name_zh || className || i18nT('未命名对象')
  const attributeCount = (entity.attributes || []).length
  const dropLocally = () => {
    entities.value = entities.value.filter(item => item !== entity)
    // 端点已不存在的草稿关系一起清掉，避免留下悬挂关系
    relationships.value = relationships.value.filter(
      rel => rel.source_class !== className && rel.target_class !== className,
    )
    if (activeEntityKey.value === entity?.candidate_key) {
      activeEntityKey.value = entities.value[0]?.candidate_key || ''
    }
  }
  if (!isPersistedEntity(entity) || !props.ontologyId) {
    confirmDraftRemove({ title: i18nT('移除草稿对象'), subject: i18nT('对象「{0}」', [label]), onOk: dropLocally })
    return
  }
  confirmRealDelete({
    title: i18nT('删除本体对象「{0}」（真删）', [label]),
    subject: i18nT('对象「{0}」及其 {1} 个属性', [label, attributeCount]),
    impacts: [
      i18nT('该对象的 {0} 个属性会一起删除；这些属性上的字段映射与已编译的映射规则一并清理。', [attributeCount]),
      i18nT('以它为一端、或由它存放连接键的本体关系会被删除；它的身份规则（主键）也随之消失。'),
      ...DELETE_IMPACT_COMMON_ENTITY,
    ],
    onOk: async () => {
      try {
        const result = await api.ontology.deleteClass(props.projectId, props.ontologyId, className)
        if (Number(result?.deleted ?? 1) <= 0) {
          message.warning(i18nT('对象不存在或已被删除'))
        }
        dropLocally()
        emit('deleted', { kind: 'entity', className })
        message.success(i18nT('对象「{0}」已删除', [label]))
      } catch (error) {
        message.error(error?.response?.data?.detail || error?.message || i18nT('对象删除失败'))
        throw error
      }
    },
  })
}

function removeAttribute(entity, attr) {
  if (!Array.isArray(entity?.attributes)) return
  const attrKey = String(attr?.attr_key || '').trim()
  const label = attr?.name_zh || attr?.name_en || attrKey || i18nT('未命名属性')
  const dropLocally = () => {
    entity.attributes = entity.attributes.filter(item => item !== attr)
  }
  if (!isPersistedAttribute(attr) || !isPersistedEntity(entity) || !props.ontologyId) {
    confirmDraftRemove({ title: i18nT('移除草稿属性'), subject: i18nT('属性「{0}」', [label]), onOk: dropLocally })
    return
  }
  confirmRealDelete({
    title: i18nT('删除本体属性「{0}」（真删）', [label]),
    subject: i18nT('属性「{0}」', [label]),
    impacts: [
      i18nT('如果它是这个对象的身份（主键）字段，身份规则会缺字段；如果它是某个关系的 存放连接键的属性，关系会缺连接键的存放位置，治理待办会报出来。'),
      ...DELETE_IMPACT_COMMON_ATTRIBUTE,
    ],
    onOk: async () => {
      try {
        const result = await api.ontology.deleteAttribute(
          props.projectId,
          props.ontologyId,
          entity.class_name,
          attrKey,
        )
        if (Number(result?.deleted ?? 1) <= 0) {
          message.warning(i18nT('属性不存在或已被删除'))
        }
        dropLocally()
        emit('deleted', { kind: 'attribute', className: entity.class_name, attrKey })
        message.success(i18nT('属性「{0}」已删除', [label]))
      } catch (error) {
        message.error(error?.response?.data?.detail || error?.message || i18nT('属性删除失败'))
        throw error
      }
    },
  })
}
function addBlankAttribute(entity) {
  if (!entity?.candidate_key) return
  const attr = {
    candidate_key: `attr_manual_${Date.now()}_${(entity.attributes || []).length}`,
    name_en: '',
    name_zh: '',
    governance_type: 'varchar',
    is_identity: false,
    nullable: true,
    mapping_type: 'direct',
    edited: true,
  }
  if (!Array.isArray(entity.attributes)) entity.attributes = []
  entity.attributes.push(attr)
}
function markAttrEdited(attr) {
  if (attr && typeof attr === 'object') attr.edited = true
}

// ── 对象身份规则（主键 + 唯一率校验 + 复合主键） ──
const entityIdentityValidating = ref(false)
function ensureEntityIdentityRule(entity = {}) {
  if (entity.identity_rule && typeof entity.identity_rule === 'object' && !Array.isArray(entity.identity_rule)) return entity.identity_rule
  const rule = {
    datasource_id: null,
    primary_source_table: String(entity.table_name || ''),
    source_key_fields: [],
    strategy: 'single_table',
    id_expression: '',
  }
  entity.identity_rule = rule
  return rule
}
function identityFieldsOf(entity = {}) {
  const rule = entity?.identity_rule || {}
  return Array.isArray(rule.source_key_fields) ? rule.source_key_fields.filter(Boolean) : []
}
function syncIdentityFlags(entity = {}) {
  const fields = identityFieldsOf(entity)
  for (const attr of (entity.attributes || [])) {
    attr.is_identity = fields.includes(String(attr.name_en || '').trim())
  }
}
function rebuildEntityIdentityExpression(entity = {}) {
  const rule = entity.identity_rule
  if (!rule) return
  rule.id_expression = buildIdentityExpression(rule, { prefix: entity.class_name || entity.name_en || 'Object' })
  // 身份变了，上一次校验结论立即失效
  entity.identity_validation = null
  syncIdentityFlags(entity)
}
function toggleIdentityField(entity = {}, attr = {}, checked = false) {
  const name = String(attr?.name_en || '').trim()
  if (!name) { message.warning(i18nT('请先填写属性英文名，再把它设为主键')); return }
  const rule = ensureEntityIdentityRule(entity)
  const current = identityFieldsOf(entity)
  rule.source_key_fields = checked
    ? (current.includes(name) ? current : [...current, name])
    : current.filter(item => item !== name)
  rule.strategy = rule.source_key_fields.length > 1 ? 'composite_key' : 'single_table'
  if (!rule.primary_source_table) rule.primary_source_table = String(entity.table_name || '')
  rebuildEntityIdentityExpression(entity)
}
function identityValidationSummary(entity = {}) {
  const rule = entity?.identity_rule || {}
  const validation = entity?.identity_validation || rule.sample_validation || {}
  const metrics = validation.metrics || {}
  const scanned = Number(metrics.scanned_row_count ?? metrics.scannedRowCount ?? 0)
  const nonEmpty = Number(metrics.non_empty_identity_count ?? metrics.nonEmptyIdentityCount ?? 0)
  const distinct = Number(metrics.distinct_identity_count ?? metrics.distinctIdentityCount ?? 0)
  const empty = Number(metrics.empty_identity_count ?? metrics.emptyIdentityCount ?? 0)
  if (!scanned && !nonEmpty) return null
  return {
    scanned, nonEmpty, distinct, empty,
    uniqueRate: nonEmpty > 0 ? (distinct / nonEmpty) * 100 : null,
    emptyRate: scanned > 0 ? (empty / scanned) * 100 : 0,
  }
}
async function validateEntityIdentityInline(entity = {}) {
  if (!props.projectId) { message.warning(i18nT('缺少项目上下文，无法校验身份规则')); return }
  if (!identityFieldsOf(entity).length) { message.warning(i18nT('请先勾选主键（身份字段）后再校验')); return }
  entityIdentityValidating.value = true
  try {
    const result = await api.ontology.validateProjectIdentityRule(props.projectId, {
      identity_rule: { ...(entity.identity_rule || {}) },
      source_refs: Array.isArray(entity.source_refs) ? entity.source_refs : [],
    })
    const body = result?.data || result || {}
    entity.identity_validation = body
    if (body.identity_rule && typeof body.identity_rule === 'object') entity.identity_rule = { ...entity.identity_rule, ...body.identity_rule }
    syncIdentityFlags(entity)
    // 用户 2026-10-10：拿到样本数据后**平台自己把「对象生成方式」定下来**
    // （唯一率 100% → 逐行对象并锁定；出现重复身份 → 预选去重维对象，用户仍可改）。
    applyRecommendedRowPolicy(entity)
    if (body.passed) message.success(i18nT('身份规则样本校验通过'))
    else message.warning(body.issues?.[0]?.message || i18nT('身份规则样本校验未通过'))
  } catch (error) {
    entity.identity_validation = { status: 'unavailable', issues: [{ message: error?.response?.data?.detail || error?.message || i18nT('身份规则校验失败') }] }
    message.error(entity.identity_validation.issues[0].message)
  } finally { entityIdentityValidating.value = false }
}

// ── Step 2：字段映射（真实保存 + 后台自动编译） ──
const fmMode = ref('direct')
// 每种映射方式的一句话说明，帮新手理解该选哪个
const fmModeDescriptions = fieldMappingModeDescriptions
const fmModeDescription = computed(() => fmModeDescriptions[fmMode.value] || '')
// 目标对象/属性下拉：空值同样用 undefined 才能显示 placeholder（见下方筛选下拉说明）
const fmTargetClass = ref(undefined)
const fmTargetAttr = ref(undefined)
const fmEnumMappings = ref([])
const fmSeparator = ref('')
const fmIgnoreReason = ref('')
const fmExpression = ref('')
// 语义层类型专属参数（与 SemanticMapping 契约同口径）
const fmTargetType = ref('string')      // type_cast：目标类型
const fmInputFormat = ref('')           // date_format：输入日期格式
const fmOutputFormat = ref('')          // date_format：输出日期格式
const fmEmptyValues = ref('')           // null_normalize：空值识别范围（逗号分隔）
const fmPattern = ref('')               // regex_extract：正则表达式
const fmGroup = ref(1)                  // regex_extract：提取分组
const fmJsonPath = ref('')              // json_extract：JSON 路径（$.a.b / items[0].id）
const fmJsonAsJson = ref(false)         // json_extract：对象/数组是否序列化为 JSON 文本
const fmDefault = ref('')               // enum_map/lookup_map/regex_extract/coalesce：无命中缺省值
const fmDescription = ref('')           // expression：表达式业务说明
const fmSplitTargets = ref([])          // split：多个目标属性 [{class_name, attribute_name}]
// 目标对象/属性：支持「选择已有」或「新建」（sentinel __new__ 表示新建）
const fmNewClassName = ref('')           // 新建对象：英文技术名
const fmNewClassNameZh = ref('')         // 新建对象：中文名
const fmNewAttrName = ref('')            // 新建属性：英文名
const fmNewAttrNameZh = ref('')          // 新建属性：中文名
const fmNewAttrType = ref('varchar')     // 新建属性：类型
// llm_structuring 抽取契约（语义层简化版）
const fmLlmOutputs = ref([])             // 输出属性 [{name_en, name_zh, instruction}]
const fmLlmInstruction = ref('')         // 全局抽取说明
const fmFieldSearch = ref('')
// 最近一次保存的 llm_structuring 映射 id（保留用于保存后的提示与排查）
const fmSavedLlmmMappingId = ref('')
const fmSaving = ref(false)
const fmCount = ref(0)
// 选中的源字段（key = tableName::fieldName）→ { table, field }
const fmFieldSelections = ref({})
// 本次会话已处理的字段 key（映射或忽略），用于「已处理/待处理」进度与过滤
const fmHandledFieldKeys = ref(new Set())
// 字段列表过滤：pending=待处理 mapped=已处理 all=全部
const fmFieldFilter = ref('all')
// 按映射类型过滤（空 = 全部类型；undefined 才会显示 placeholder）
const fmTypeFilter = ref(undefined)
// 按数据来源过滤（空 = 全部数据来源）
// 下拉筛选的「空值」必须用 undefined，不能用 ''：AntD 把空字符串当成"已选中的空值"，
// 于是渲染一个空的 selection-item，placeholder 永远不显示（2026-09-18 用户反馈的根因）。
const fmDatasourceFilter = ref(undefined)
// 按源表过滤（空 = 全部表；表名/中文表名都可匹配）
const fmTableFilter = ref(undefined)
// 右栏本体对象过滤
const fmOntoObjectFilter = ref('')
// 右栏本体属性过滤（空 = 全部属性；英文名/中文名/稳定键都可匹配）
const fmOntoAttrFilter = ref('')
// 列表展开态：默认只展开第一个，避免「对象上千属性 / 几千字段」时一次性渲染整棵树把浏览器内存打爆
const fmExpandedTables = ref([])
const fmExpandedObjects = ref([])
// 每个字段的映射详情：key → {mappingType, targetClass, targetAttr}，供左侧列表展示
const fmFieldMappingInfo = ref({})
// 向导模式下暂存的字段映射定义（对象提交后一起保存，避免「属性还没落库就保存映射」被拒）
const stagedFieldMappings = ref([])
// 直接跳到字段映射步骤（initialStep=2）时对象已落库，保存立即生效；向导模式则提交时一起保存
const fmDeferredSave = computed(() => props.initialStep !== 2)
const fmAttrOptions = computed(() => {
  const cls = entities.value.find(e => e.class_name === fmTargetClass.value)
  return (cls?.attributes || []).map(a => ({ label: a.name_zh || a.name_en || a.attr_key, value: a.name_en || a.attr_key }))
})
// 目标对象选项：已有对象 + 「新建对象」
const fmObjectOptions = computed(() => [
  ...entities.value.map(e => ({ label: e.name_zh || e.class_name || i18nT('未命名'), value: e.class_name })),
  { label: i18nT('＋ 新建对象'), value: '__new__' },
])
// 目标属性选项：已有属性 + 「新建属性」
const fmTargetAttrOptions = computed(() => [
  ...(fmAttrOptions.value || []),
  { label: i18nT('＋ 新建属性'), value: '__new__' },
])
// 类型转换：源类型 → 目标类型（供提示展示）
const fmCastSourceTypeLabel = computed(() => {
  const types = [...new Set(fmSelectedFields.value.map(i => i.field?.fieldType).filter(Boolean))]
  return types.join(' / ') || i18nT('未知')
})
const fmCastTargetTypeLabel = computed(() => {
  if (fmTargetAttr.value === '__new__') return fmNewAttrType.value
  const cls = entities.value.find(e => e.class_name === fmTargetClass.value)
  const attr = (cls?.attributes || []).find((a, index) => fmAttributeKey(a, index) === fmTargetAttr.value)
  return attr?.governance_type || attr?.data_type || i18nT('未知')
})
// 反向映射：`class_name::attr` → 已映射到它的源字段列表
// 一个源字段可以同时喂多个目标（如同一列既是对象身份来源、又直接映射到别的属性），
// 所以按 info.targets 全量展开；会话内新写的 info 没有 targets，退回单目标。
const fmReverseMap = computed(() => {
  const map = {}
  for (const [key, info] of Object.entries(fmFieldMappingInfo.value)) {
    const targets = Array.isArray(info?.targets) && info.targets.length ? info.targets : [info]
    const idx = key.indexOf('::')
    for (const target of targets) {
      if (!target?.targetClass || !target?.targetAttr) continue
      const attrKey = `${target.targetClass}::${target.targetAttr}`
      if (!map[attrKey]) map[attrKey] = []
      map[attrKey].push({ tableName: key.slice(0, idx), fieldName: key.slice(idx + 2), mappingType: target.mappingType })
    }
  }
  return map
})
function fmAttributeKey(attr = {}, index = 0) {
  // 与对象树 / 详情浮框 / 映射规则树共用同一套稳定键取值（attr_key 优先）：
  // 反向映射表里的 targetAttr 来自映射定义（稳定键），这里若先取 name_en（驼峰）
  // 就会出现「明明已映射却显示未映射」。
  return resolveOntologyAttributeKey(attr, index)
}
function fmSourcesForAttr(className, attrName) {
  return fmReverseMap.value[`${className}::${attrName}`] || []
}

function focusFmAttr(className, attrName) {
  // 点击本体属性：预选目标 + 高亮其源字段 + 左栏滚动到第一个源字段
  fmTargetClass.value = className
  fmTargetAttr.value = attrName
  const sources = fmSourcesForAttr(className, attrName)
  if (sources.length) {
    const next = {}
    for (const s of sources) {
      const table = fmTables.value.find(t => t.tableName === s.tableName)
      if (table) next[fmFieldKey(s.tableName, s.fieldName)] = { table, field: table.fields.find(f => f.fieldName === s.fieldName) }
    }
    fmFieldSelections.value = next
    scrollLeftToField(sources[0].tableName, sources[0].fieldName)
  }
}
// 解析目标：若选了「新建」，则把新对象/属性落进 entities（随本体一起写入）
function resolveFmTarget() {
  let className = fmTargetClass.value
  if (fmTargetClass.value === '__new__') {
    className = fmNewClassName.value.trim()
    if (className && !entities.value.find(e => e.class_name === className)) {
      const entity = {
        candidate_key: `ent_mapped_${Date.now()}_${entities.value.length}`,
        table_name: '',
        class_name: className,
        name_en: className,
        name_zh: fmNewClassNameZh.value.trim(),
        description: '',
        domain: domains.value[0]?.name || '',
        identity_rule: null,
        attributes: [],
      }
      entities.value.push(entity)
      if (!activeEntityKey.value) activeEntityKey.value = entity.candidate_key
    }
  }
  let attrName = fmTargetAttr.value
  if (fmTargetAttr.value === '__new__') {
    attrName = fmNewAttrName.value.trim()
    const entity = entities.value.find(e => e.class_name === className)
    if (entity && attrName && !(entity.attributes || []).some(a => (a.name_en || a.attr_key) === attrName)) {
      if (!Array.isArray(entity.attributes)) entity.attributes = []
      entity.attributes.push({
        candidate_key: `attr_mapped_${Date.now()}_${(entity.attributes || []).length}`,
        name_en: attrName,
        name_zh: fmNewAttrNameZh.value.trim(),
        governance_type: fmNewAttrType.value,
        is_identity: false,
        nullable: true,
        mapping_type: 'direct',
        edited: true,
      })
    }
  }
  return { class_name: className, attribute_name: attrName }
}
function fmAttrOptionsFor(className) {
  const cls = entities.value.find(e => e.class_name === className)
  return (cls?.attributes || []).map(a => ({ label: a.name_zh || a.name_en || a.attr_key, value: a.name_en || a.attr_key }))
}
const fmSelectedFields = computed(() => Object.values(fmFieldSelections.value).filter(Boolean))
// 哪些方式需要选目标对象/属性：忽略、拆分、文本结构化都不需要
const fmNeedsTarget = computed(() => !['ignore', 'split', 'llm_structuring'].includes(fmMode.value))
const canApplyFm = computed(() => {
  if (!fmSelectedFields.value.length) return false
  if (fmMode.value === 'ignore') return true
  if (fmMode.value === 'split') return fmSplitTargets.value.length > 0
  if (fmMode.value === 'llm_structuring') return true
  // JSON 取值缺路径编译不出可执行规则（后端会拒绝），先在这里拦住
  if (fmMode.value === 'json_extract' && !String(fmJsonPath.value || '').trim()) return false
  return Boolean(fmTargetClass.value && fmTargetAttr.value)
})
// 是否在「编辑已有映射」（单选一个已处理字段），用于按钮文案与提示
const fmIsEditing = computed(() => {
  if (fmSelectedFields.value.length !== 1) return false
  const item = fmSelectedFields.value[0]
  return isFmFieldHandled(item.table, item.field)
})

// 所有源字段（表 → 字段）的扁平清单，供映射选择
// 来源对象种类（视图/SQL 数据集/文档数据集）与物理表口径不同，随表一起带下来给下拉与列表打标
function fmSourceObjectKindLabel(kind = '') {
  const key = String(kind || '').trim().toLowerCase()
  if (key === 'view') return i18nT('视图')
  if (key === 'materialized_view') return i18nT('物化视图')
  if (key === 'sql_dataset') return i18nT('SQL 数据集')
  if (key === 'document_dataset') return i18nT('文档数据集')
  if (key === 'foreign_table') return i18nT('外部表')
  return ''
}
const fmTables = computed(() => (props.sourceSchemaTables || []).map(table => ({
  key: table.tableName || table.key,
  tableName: table.tableName,
  tableAlias: table.tableAlias || table.tableName,
  sourceObjectKind: table.sourceObjectKind || table.source_object_kind || '',
  datasourceId: table.datasourceId,
  fields: (table.fields || []).map(field => ({
    fieldName: field.fieldName,
    fieldAlias: field.fieldAlias || field.fieldName,
    fieldType: field.fieldType,
    mappingCount: field.mappingCount || 0,
  })),
})))
function isFmFieldHandled(table, field) {
  const key = fmFieldKey(table.tableName, field.fieldName)
  return field.mappingCount > 0 || fmHandledFieldKeys.value.has(key)
}
const fmAllFieldEntries = computed(() => {
  const entries = []
  for (const table of fmTables.value) {
    for (const field of table.fields) entries.push({ table, field })
  }
  return entries
})
const fmTotalCount = computed(() => fmAllFieldEntries.value.length)
const fmHandledCount = computed(() => fmAllFieldEntries.value.filter(({ table, field }) => isFmFieldHandled(table, field)).length)
const fmRemainingCount = computed(() => fmTotalCount.value - fmHandledCount.value)
const fmProgressPercent = computed(() => fmTotalCount.value ? Math.round(fmHandledCount.value / fmTotalCount.value * 100) : 0)
// 源表过滤选项（数据来源下拉之外，再给一层「表」筛选，表多时不用翻）
const fmTableFilterOptions = computed(() => fmTables.value.map(table => {
  const base = table.tableAlias && table.tableAlias !== table.tableName
    ? `${table.tableAlias}（${table.tableName}）`
    : table.tableName
  const kindLabel = fmSourceObjectKindLabel(table.sourceObjectKind)
  return { value: table.key, label: kindLabel ? `${base} · ${kindLabel}` : base }
}))
const filteredFmTables = computed(() => {
  const q = fmFieldSearch.value.trim().toLowerCase()
  const dsFilter = fmDatasourceFilter.value
  const tableFilter = fmTableFilter.value
  return fmTables.value.map(t => ({
    ...t,
    fields: dsFilter && Number(dsFilter) !== Number(t.datasourceId) ? [] : t.fields.filter(f => {
      const handled = isFmFieldHandled(t, f)
      const matchSearch = !q || (f.fieldName || '').toLowerCase().includes(q) || (f.fieldAlias || '').toLowerCase().includes(q)
      const matchFilter = fmFieldFilter.value === 'all' || (fmFieldFilter.value === 'pending' ? !handled : handled)
      const matchType = !fmTypeFilter.value || (fmFieldMappingInfo.value[fmFieldKey(t.tableName, f.fieldName)]?.mappingType || '') === fmTypeFilter.value
      return matchSearch && matchFilter && matchType
    }),
  })).filter(t => t.fields.length && (!tableFilter || t.key === tableFilter))
})
// 右栏本体对象过滤：对象名 + 属性名两层；属性筛选生效时，没有命中属性的对象不再占位
const filteredFmEntities = computed(() => {
  const objectQuery = fmOntoObjectFilter.value.trim().toLowerCase()
  const attrQuery = fmOntoAttrFilter.value.trim().toLowerCase()
  return entities.value
    .filter(e => !objectQuery
      || (e.name_zh || '').toLowerCase().includes(objectQuery)
      || (e.class_name || '').toLowerCase().includes(objectQuery))
    .map(entity => {
      const attributes = entity.attributes || []
      if (!attrQuery) return entity
      return {
        ...entity,
        attributes: attributes.filter((attr, attrIndex) => (
          String(attr.name_en || attr.name || '').toLowerCase().includes(attrQuery)
          || String(attr.name_zh || attr.alias || '').toLowerCase().includes(attrQuery)
          || String(resolveOntologyAttributeKey(attr, attrIndex)).toLowerCase().includes(attrQuery)
        )),
      }
    })
    .filter(entity => !attrQuery || (entity.attributes || []).length)
})

// ── 左栏源表 / 右栏对象的展开收起（默认只展开第一个） ──
// 表格 key 由 fmTables 统一生成（tableName 优先，回退 table.key），这里按 tableName 反查，避免两处算法漂移
function fmTableKeyOf(tableName) {
  const match = fmTables.value.find(table => table.tableName === tableName)
  return match ? match.key : String(tableName || '')
}
function isFmTableExpanded(key) { return fmExpandedTables.value.includes(key) }
function toggleFmTable(key) {
  fmExpandedTables.value = isFmTableExpanded(key)
    ? fmExpandedTables.value.filter(item => item !== key)
    : [...fmExpandedTables.value, key]
}
function expandFmTable(key) {
  if (!key || isFmTableExpanded(key)) return
  fmExpandedTables.value = [...fmExpandedTables.value, key]
}
function isFmObjectExpanded(key) { return fmExpandedObjects.value.includes(key) }
function toggleFmObject(key) {
  if (!key) return
  fmExpandedObjects.value = isFmObjectExpanded(key)
    ? fmExpandedObjects.value.filter(item => item !== key)
    : [...fmExpandedObjects.value, key]
}
function expandFmObject(key) {
  if (!key || isFmObjectExpanded(key)) return
  fmExpandedObjects.value = [...fmExpandedObjects.value, key]
}
// 过滤后如果当前展开项都不在列表里（或一个都没展开），只展开第一个：
// 既保证「默认展开第一个」，也避免过滤后整列塌成标题看不到内容。
function ensureFirstFmTableExpanded() {
  const keys = filteredFmTables.value.map(table => table.key)
  if (!keys.length) { fmExpandedTables.value = []; return }
  if (fmExpandedTables.value.some(key => keys.includes(key))) return
  fmExpandedTables.value = [keys[0]]
}
function ensureFirstFmObjectExpanded() {
  const keys = filteredFmEntities.value.map(entity => entity.candidate_key).filter(Boolean)
  if (!keys.length) { fmExpandedObjects.value = []; return }
  if (fmExpandedObjects.value.some(key => keys.includes(key))) return
  fmExpandedObjects.value = [keys[0]]
}
watch(() => filteredFmTables.value.map(table => table.key).join('|'), ensureFirstFmTableExpanded, { immediate: true })
watch(() => filteredFmEntities.value.map(entity => entity.candidate_key).join('|'), ensureFirstFmObjectExpanded, { immediate: true })
// 源表标题上直接给「待处理/总数」，不用展开就知道哪张表还有活
function fmTablePendingCount(table) {
  return (table.fields || []).filter(field => !isFmFieldHandled(table, field)).length
}

function fmFieldKey(tableName, fieldName) { return `${tableName}::${fieldName}` }
// 按当前已出现的映射类型生成过滤选项
const fmTypeLabels = { direct:i18nT('直连'), type_cast:i18nT('类型转换'), date_format:i18nT('规范日期'), enum_map:i18nT('枚举'), null_normalize:i18nT('空值'), merge:i18nT('合并'), split:i18nT('拆分'), regex_extract:i18nT('正则'), lookup_map:i18nT('查表'), expression:'表达式', coalesce:i18nT('兜底'), ignore:i18nT('忽略'), identity:i18nT('身份规则'), llm_structuring:i18nT('AI抽取') }
const fmTypeFilterOptions = computed(() => {
  const types = [...new Set(Object.values(fmFieldMappingInfo.value).map(i => i?.mappingType).filter(Boolean))]
  return types.map(t => ({ value: t, label: fmTypeLabels[t] || t }))
})
// 字段当前映射的展示标签（如「direct → Customer.name」/「忽略」/「enum_map → Order.status」）
function fmFieldLabel(table, field) {
  const info = fmFieldMappingInfo.value[fmFieldKey(table.tableName, field.fieldName)]
  if (!info) return ''
  if (info.mappingType === 'ignore') return i18nT('忽略')
  if (info.mappingType === 'llm_structuring') return i18nT('AI 抽取')
  const target = info.targetAttr ? `${info.targetClass || ''}.${info.targetAttr}` : ''
  return target ? `${info.mappingType} → ${target}` : info.mappingType
}
function toggleFmField(table, field) {
  const key = fmFieldKey(table.tableName, field.fieldName)
  if (isFmFieldHandled(table, field)) {
    // 已处理的字段：单击进入编辑（单选 + 回填其已有映射配置）
    editFmField(table, field)
    return
  }
  // 待处理字段：多选，用于批量映射
  const next = { ...fmFieldSelections.value }
  if (next[key]) delete next[key]; else next[key] = { table, field }
  fmFieldSelections.value = next
}
function editFmField(table, field) {
  const key = fmFieldKey(table.tableName, field.fieldName)
  const info = fmFieldMappingInfo.value[key]
  // 身份规则生成的映射（对象 id ← 身份字段）：改了会变成第二条同目标映射，
  // 口径上属于「对象」步骤的身份规则，不在这里改。
  if (info?.mappingType === 'identity') {
    message.info(i18nT('该字段的映射来自对象身份规则：请到「对象」步骤调整身份规则'))
    fmFieldSelections.value = {}
    return
  }
  fmFieldSelections.value = { [key]: { table, field } }
  if (info) {
    fmMode.value = info.mappingType || 'direct'
    fmTargetClass.value = info.targetClass || undefined
    fmTargetAttr.value = info.targetAttr || undefined
    if (info.targetClass && info.targetAttr) scrollRightToAttr(info.targetClass, info.targetAttr)
    if (info.mappingType === 'enum_map' || info.mappingType === 'lookup_map') {
      // 枚举/查表映射的对照值从暂存定义里回填（若还在暂存里）
      const def = stagedFieldMappings.value.find(d => fmFieldKey(d?.source?.table_name || '', d?.source?.field_name || '') === key && d?.semantic_mapping?.mapping_type === info.mappingType)
      const mapping = def?.semantic_mapping?.enum_mappings || def?.semantic_mapping?.lookup?.mapping || {}
      fmEnumMappings.value = Object.entries(mapping).map(([sourceValue, targetValue]) => ({ sourceValue, targetValue }))
    }
  }
}
function selectAllFmFields() {
  const next = {}
  for (const table of fmTables.value) {
    for (const field of table.fields) {
      // 只选「待处理」字段：已映射/已忽略的不再重复选
      if (isFmFieldHandled(table, field)) continue
      next[fmFieldKey(table.tableName, field.fieldName)] = { table, field }
    }
  }
  fmFieldSelections.value = next
}
function deselectAllFmFields() { fmFieldSelections.value = {} }
function removeFmField(item) {
  if (!item) return
  const key = fmFieldKey(item.table.tableName, item.field.fieldName)
  const next = { ...fmFieldSelections.value }
  delete next[key]
  fmFieldSelections.value = next
}

function markFmFieldsHandled() {
  const savedKeys = fmSelectedFields.value.map(item => fmFieldKey(item.table.tableName, item.field.fieldName))
  fmHandledFieldKeys.value = new Set([...fmHandledFieldKeys.value, ...savedKeys])
  // 记录每个字段的映射详情，供左侧列表展示与点击编辑
  const info = { ...fmFieldMappingInfo.value }
  for (const key of savedKeys) {
    info[key] = { mappingType: fmMode.value, targetClass: fmTargetClass.value, targetAttr: fmTargetAttr.value }
  }
  fmFieldMappingInfo.value = info
  fmFieldSelections.value = {}
  // 批次参数用后即清，避免下一批带旧值
  fmEnumMappings.value = []
  fmSeparator.value = ''
  fmExpression.value = ''
  fmDescription.value = ''
  fmInputFormat.value = ''
  fmOutputFormat.value = ''
  fmEmptyValues.value = ''
  fmPattern.value = ''
  fmGroup.value = 1
  fmJsonPath.value = ''
  fmJsonAsJson.value = false
  fmDefault.value = ''
  fmSplitTargets.value = []
  fmNewClassName.value = ''
  fmNewClassNameZh.value = ''
  fmNewAttrName.value = ''
  fmNewAttrNameZh.value = ''
  fmNewAttrType.value = 'varchar'
  fmLlmOutputs.value = []
  fmLlmInstruction.value = ''
}
function fmRemainingHint() {
  const remain = fmRemainingCount.value
  return remain > 0 ? i18nT('还剩 {0} 个字段待处理，继续在左侧勾选即可。', [remain]) : i18nT('所有字段已处理完毕，可点「下一步」进入关系。')
}

async function saveFieldMappings() {
  if (!canApplyFm.value || !props.projectId || !props.ontologyId) return
  const sources = fmSelectedFields.value.map(item => ({
    datasource_id: item.table.datasourceId,
    table_name: item.table.tableName,
    field_name: item.field.fieldName,
  }))
  // 组装逻辑统一走 batchFieldMappingBuilder.buildFieldMappingDefinitions
  // （属性新增/编辑弹框的字段映射复用同一函数，避免两处 mode → 参数映射分叉）。
  let definitions = []
  if (fmMode.value === 'ignore') {
    definitions = buildFieldMappingDefinitions({
      mode: 'ignore',
      sources,
      reason: fmIgnoreReason.value || '技术字段，不建模',
    })
  } else if (fmMode.value === 'split') {
    // 拆分：每个目标属性（含新建）对应一段；新建对象/属性先落进 entities
    resolveFmTarget()
    definitions = buildFieldMappingDefinitions({
      mode: 'split',
      source: sources[0],
      separator: fmSeparator.value,
      targets: fmSplitTargets.value.map(t => ({
        class_name: t.class_name === '__new__' ? (fmNewClassName.value.trim() || t.class_name) : t.class_name,
        attribute_name: t.attribute_name === '__new__' ? (fmNewAttrName.value.trim() || t.attribute_name) : t.attribute_name,
      })),
    })
  } else if (fmMode.value === 'merge' || fmMode.value === 'concat' || fmMode.value === 'coalesce') {
    definitions = buildFieldMappingDefinitions({
      mode: fmMode.value,
      sources,
      separator: fmSeparator.value,
      target: resolveFmTarget(),
    })
  } else if (fmMode.value === 'llm_structuring') {
    definitions = buildFieldMappingDefinitions({
      mode: 'llm_structuring',
      sources,
      llmExtractionProfile: {
        output_contract: {
          target_class: fmTargetClass.value !== '__new__' ? fmTargetClass.value : '',
          fields: fmLlmOutputs.value
            .filter(o => String(o?.name_en || '').trim())
            .map(o => ({
              attribute_name: String(o.name_en).trim(),
              extraction_instruction: String(o.instruction || '').trim(),
            })),
        },
        extraction_policy: { instruction: fmLlmInstruction.value.trim() },
      },
    })
  } else {
    const enumObject = {}
    for (const row of fmEnumMappings.value) {
      if (String(row.sourceValue ?? '').trim()) enumObject[String(row.sourceValue).trim()] = String(row.targetValue ?? '').trim()
    }
    definitions = buildFieldMappingDefinitions({
      mode: fmMode.value,
      sources,
      target: resolveFmTarget(),
      enumMappings: enumObject,
      lookup: { mapping: enumObject },
      expression: fmExpression.value,
      description: fmDescription.value,
      pattern: fmPattern.value,
      group: fmGroup.value,
      jsonPath: fmJsonPath.value,
      asJson: fmJsonAsJson.value,
      default: fmDefault.value,
      inputFormat: fmInputFormat.value,
      outputFormat: fmOutputFormat.value,
      emptyValues: fmEmptyValues.value,
    })
  }
  if (!definitions.length) return
  fmSaving.value = true
  try {
    if (fmDeferredSave.value) {
      // 向导模式：对象还没落库，先暂存，等「确认并写入」提交对象后一起保存
      // 若是在修改已有映射，先移除这些字段的旧暂存定义，避免重复
      const savedKeys = fmSelectedFields.value.map(item => fmFieldKey(item.table.tableName, item.field.fieldName))
      const kept = stagedFieldMappings.value.filter(def => {
        const src = def?.source || {}
        return !savedKeys.includes(fmFieldKey(src.table_name || '', src.field_name || ''))
      })
      stagedFieldMappings.value = [...kept, ...definitions]
      fmCount.value = definitions.length
      markFmFieldsHandled()
      message.success(i18nT('已暂存 {0} 条字段映射，写入本体时一起保存并自动编译。{1}', [definitions.length, fmRemainingHint()]))
    } else {
      // 直接字段映射入口：对象已落库，立即保存
      const resp = await api.ontology.saveMappingDefinitions(props.projectId, props.ontologyId, { mapping_definitions: definitions })
      fmCount.value = definitions.length
      markFmFieldsHandled()
      if (fmMode.value === 'llm_structuring') {
        const defs = resp?.mapping_definitions || []
        const llm = defs.find(d => d?.semantic_mapping?.mapping_type === 'llm_structuring')
        fmSavedLlmmMappingId.value = String(llm?.id || '')
        message.success(i18nT('已保存 {0} 条文本结构化映射，规则已自动编译。{1}', [definitions.length, fmRemainingHint()]))
      } else {
        fmSavedLlmmMappingId.value = ''
        message.success(i18nT('已保存 {0} 条字段映射，规则已自动编译。{1}', [definitions.length, fmRemainingHint()]))
      }
    }
  } catch (error) {
    message.error(error?.response?.data?.message || error?.message || i18nT('字段映射保存失败'))
  } finally { fmSaving.value = false }
}

// ── Step 3：关系 ──
const relationEditorOpen = ref(false)
const relationEditorKey = ref('')
const relationEditorForm = reactive({ from_class:'', to_class:'', edge_name:'', edge_alias:'', cardinality:'N:1', direction:'forward', semantic_strength:'medium', materialization_mode:'deferred', relationship_definition:createRelationshipDefinition(), relationship_mapping:{}, description:'', decision_reason:'', relationship_rule:{}, source_field_refs:[], source_fields:[], materialization_status:'pending', validation_evidence:null })
const relationClassOptions = computed(() => entities.value.map(item => ({
  class_name: item.class_name,
  class_alias: item.name_zh || item.class_name,
  identity_rule: item.identity_rule || {},
  attributes: item.attributes || item.properties || [],
  source_refs: Array.isArray(item.source_refs) ? item.source_refs : [],
})))
const scoringRelationship = ref(false)

function classOfTable(tableName) {
  const name = String(tableName || '').trim()
  if (!name) return ''
  const entity = entities.value.find(e => String(e.table_name || '').trim() === name)
  return entity?.class_name || ''
}
function classLabel(className) {
  const entity = entities.value.find(e => e.class_name === className)
  return entity?.name_zh || ''
}

function openRelationEditor(rel) {
  relationEditorKey.value = rel?.candidate_key || ''
  Object.assign(relationEditorForm, { from_class:'', to_class:'', edge_name:'', edge_alias:'', cardinality:'N:1', direction:'forward', semantic_strength:'medium', materialization_mode:'deferred', relationship_definition:createRelationshipDefinition(), relationship_mapping:{}, description:'', decision_reason:'', relationship_rule:{}, source_field_refs:[], source_fields:[], materialization_status:'pending', validation_evidence:null })
  if (rel) {
    const sourceClass = rel.source_class || classOfTable(rel.source_table) || ''
    const targetClass = rel.target_class || classOfTable(rel.target_table) || ''
    // 值映射：后端 cardinality (many_to_one等) → UI (N:1等)，direction (unidirectional等) → UI (forward等)
    const cardinalityMap = { many_to_one:'N:1', one_to_many:'1:N', one_to_one:'1:1', many_to_many:'N:N', 'n:1':'N:1', '1:n':'1:N' }
    const directionMap = { unidirectional:'forward', forward:'forward', reverse:'reverse', bidirectional:'bidirectional' }
    // 提案关系只有 source_table/source_field/target_table/target_field，没有 source_field_refs；
    // 据表.字段对重建关联字段，让编辑弹框回填而非空白
    let sourceFieldRefs = Array.isArray(rel.source_field_refs) ? [...rel.source_field_refs] : []
    let relationshipRule = rel.relationship_rule ? { ...rel.relationship_rule } : {}
    if (!sourceFieldRefs.length && rel.source_table && rel.source_field && rel.target_table && rel.target_field) {
      const dsId = selectedDatasourceIds.value[0] || rel.datasource_id || 0
      sourceFieldRefs = [
        { datasource_id: dsId, table_name: rel.source_table, field_name: rel.source_field, usage: 'relationship_join' },
        { datasource_id: dsId, table_name: rel.target_table, field_name: rel.target_field, usage: 'relationship_join' },
      ]
    }
    if (!relationshipRule.join_rows && !relationshipRule.joinRows && rel.source_table && rel.source_field && rel.target_table && rel.target_field) {
      relationshipRule = {
        ...relationshipRule,
        join_rows: [{ from_table: rel.source_table, from_field: rel.source_field, to_table: rel.target_table, to_field: rel.target_field }],
      }
    }
    Object.assign(relationEditorForm, {
      from_class: sourceClass, to_class: targetClass,
      // edge_name=英文谓词 edge_alias=中文谓词（之前中英文颠倒了）
      edge_name: rel.predicate_en || rel.edge_name || '', edge_alias: rel.predicate_zh || rel.edge_alias || '',
      cardinality: cardinalityMap[rel.cardinality] || rel.cardinality || 'N:1',
      direction: directionMap[rel.direction] || rel.direction || 'forward',
      semantic_strength: rel.semantic_strength || 'medium',
      materialization_mode: rel.materialization_mode || 'source_backed', description: rel.description || '', decision_reason: rel.reason || '',
      relationship_definition: cloneRelationshipDefinition(rel.relationship_definition),
      relationship_mapping: cloneRelationshipDefinition(rel.relationship_mapping || {}),
      relationship_compilation: rel.relationship_compilation ? cloneRelationshipDefinition(rel.relationship_compilation) : null,
      validation_result: null,
      relationship_rule: relationshipRule, source_field_refs: sourceFieldRefs,
    })
  }
  relationEditorOpen.value = true
}
function handleRelationSaved() {
  relationEditorOpen.value = false
  const existing = relationships.value.find(r => r.candidate_key === relationEditorKey.value)
  // 2026-10-10：关系说明在弹框里收敛成一个「关系描述」（description + decision_reason 同步写入）。
  // 这条链路后端只认 candidate.reason（见 services/direct_mapping_commit.py 的 decision_reason 取值），
  // 所以这里把说明落进 reason，否则用户填的描述会被丢掉。
  const relationNote = String(relationEditorForm.decision_reason || relationEditorForm.description || '').trim()
  // predicate_zh=中文 edge_alias, predicate_en=英文 edge_name（之前也颠倒了）
  const payload = { source_class: relationEditorForm.from_class, target_class: relationEditorForm.to_class, predicate_zh: relationEditorForm.edge_alias, predicate_en: relationEditorForm.edge_name, cardinality: relationEditorForm.cardinality, direction: relationEditorForm.direction, semantic_strength: relationEditorForm.semantic_strength, materialization_mode: relationEditorForm.materialization_mode, description: relationEditorForm.description || '', decision_reason: relationNote, reason: relationNote || existing?.reason || '', ...relationshipDefinitionPayload(relationEditorForm), source_field_refs: [...(relationEditorForm.source_field_refs || [])] }
  if (isObjectRelationship(relationEditorForm.relationship_definition)) delete payload.materialization_mode
  if (existing) {
    const sourceChanged = Boolean(payload.source_class && existing.source_class && existing.source_class !== payload.source_class)
    const targetChanged = Boolean(payload.target_class && existing.target_class && existing.target_class !== payload.target_class)
    if (sourceChanged || targetChanged) existing.expected_match = null
    Object.assign(existing, payload)
    existing.selected = true
    // 底稿里已在本体的关系：改过才随本次提交重写（没改的原样留在库里，不无谓覆盖）
    if (existing.existing === true) existing.edited = true
  } else {
    relationships.value.push({ candidate_key: `rel_manual_${Date.now()}_${relationships.value.length}`, inference_method:'manual', confidence:1.0, selected:true, evidence:[{ signal:'manual', detail:'用户在手动建模工作台关系表单中新增' }], ...payload })
  }
}
const persistedRelationKey = computed(() => {
  const row = relationships.value.find(item => item.candidate_key === relationEditorKey.value)
  return row?.existing === true ? String(row.relationship_key || '') : ''
})
// ── 预期关联度（受控样本命中率）：与关系编辑弹框「连接预期」同口径 ──
// 底稿带上来的「已在本体」关系（existing=true）：没改过的不随提交重写
const existingRelationshipCount = computed(() => relationships.value.filter(rel => rel?.existing === true).length)
const scoreableRelationships = computed(() => relationships.value.filter(rel => rel && rel.source_table && rel.target_table))
function matchLabel(rel) {
  const match = rel?.expected_match
  if (!match || match.available !== true) return i18nT('关联度未计算')
  const rate = Number(match.match_rate || 0)
  // 0 命中只提示、不再有阻断语义（2026-09-21）：受控样本内没交集不等于全量连不上
  if (!rate) return i18nT('命中率 0.0%（样本内未命中）')
  return i18nT('命中率 {0}%', [(rate * 100).toFixed(1)])
}
function matchTagColor(rel) {
  const match = rel?.expected_match
  if (!match || match.available !== true) return 'default'
  const rate = Number(match.match_rate || 0)
  if (rate >= 0.8) return 'success'
  // 命中率不再用红色 error（红色保留给真正的阻断项：端点身份、规则契约等）
  return 'warning'
}
function matchTitle(rel) {
  const match = rel?.expected_match
  if (!match) return ''
  if (match.available !== true) return match.reason === 'no_controlled_sample' ? i18nT('受控样本不可用，无法评估') : i18nT('未计算')
  return i18nT('基于 {0} 行受控样本：源值去重后命中 {1}/{2}', [match.sample_size || 0, match.matched_source_distinct_count, match.source_sample_distinct_count])
}
async function scoreAllRelationships() {
  const rows = scoreableRelationships.value
  if (!rows.length || !props.projectId) return
  scoringRelationship.value = true
  try {
    const datasourceId = selectedDatasourceIds.value[0] || rows[0]?.datasource_id || 0
    const response = await api.ontology.getDirectMappingExpectedMatch(props.projectId, datasourceId, rows.map(rel => ({ candidate_key: rel.candidate_key, source_table: rel.source_table, source_field: rel.source_field, target_table: rel.target_table, target_field: rel.target_field })))
    const data = response?.data || response || {}
    const scored = data.relationships || []
    const byKey = new Map(scored.map(item => [item.candidate_key, item.expected_match]))
    for (const rel of rows) { if (byKey.has(rel.candidate_key)) rel.expected_match = byKey.get(rel.candidate_key) }
    const missing = rows.filter(rel => rel.expected_match?.available !== true).length
    if (missing) message.info(i18nT('有 {0} 条关系的受控样本不可用，无法评估关联度', [missing]))
  } catch (error) {
    message.warning(error?.response?.data?.message || error?.message || i18nT('关联度计算失败'))
  } finally { scoringRelationship.value = false }
}
// 关系：打开时从本体底稿带出「已在本体」的关系（existing=true），本会话新增/一键直映的没有
// relationship_key；移除时按是否有库内键分别走「真删 + 二次确认」或「只清草稿」。
function removeRelationship(rel) {
  if (!rel) return
  const relationshipKey = String(rel.relationship_key || '').trim()
  const isPersisted = Boolean(relationshipKey) && !relationshipKey.startsWith('rel_manual_')
  const label = rel.edge_alias || rel.predicate_zh || `${rel.source_class || rel.source_table || '?'} → ${rel.target_class || rel.target_table || '?'}`
  const dropLocally = () => {
    relationships.value = relationships.value.filter(item => item !== rel)
  }
  if (!isPersisted || !props.ontologyId) {
    confirmDraftRemove({ title: i18nT('移除草稿关系'), subject: i18nT('关系「{0}」', [label]), onOk: dropLocally })
    return
  }
  confirmRealDelete({
    title: i18nT('删除本体关系「{0}」（真删）', [label]),
    subject: i18nT('关系「{0}」', [label]),
    impacts: ONTOLOGY_RELATIONSHIP_DELETE_IMPACTS,
    onOk: async () => {
      try {
        const result = await api.ontology.deleteRelation(props.projectId, props.ontologyId, relationshipKey)
        if (Number(result?.deleted ?? 1) <= 0) {
          message.warning(i18nT('关系不存在或已被删除'))
        }
        dropLocally()
        emit('deleted', { kind: 'relationship', relationshipKey })
        message.success(i18nT('关系「{0}」已删除', [label]))
      } catch (error) {
        message.error(error?.response?.data?.detail || error?.message || i18nT('关系删除失败'))
        throw error
      }
    },
  })
}

// ── 身份规则 ──
const identityEditorOpen = ref(false)
const identityEditorForm = reactive({ class_name:'', class_alias:'', identity_rule:{}, source_refs:[], identity_validation:null })
function openIdentityEditor(entity) {
  Object.assign(identityEditorForm, { class_name: entity?.class_name || '', class_alias: entity?.name_zh || '', identity_rule: entity?.identity_rule || {}, source_refs: [] })
  identityEditorOpen.value = true
}
function handleIdentitySaved() {
  identityEditorOpen.value = false
  if (activeEntity.value) activeEntity.value.identity_rule = identityEditorForm.identity_rule
}

/**
 * 「更多设置」弹框里的「校验身份样本」（用户 2026-10-10）：
 * 以前这个入口没有接 `validate-identity`，点了没反应；现在把结论写回弹框表单
 * （`identityEditorForm.identity_validation`），「对象生成方式」才能按数据自动定下来。
 */
async function handleIdentityEditorValidate(payload = {}) {
  if (!props.projectId) { message.warning(i18nT('缺少项目上下文，无法校验身份规则')); return }
  try {
    const result = await api.ontology.validateProjectIdentityRule(props.projectId, {
      identity_rule: { ...(payload.identity_rule || {}) },
      source_refs: Array.isArray(payload.source_refs) ? payload.source_refs : [],
    })
    const body = result?.data || result || {}
    identityEditorForm.identity_validation = body
    if (body.identity_rule && typeof body.identity_rule === 'object') {
      identityEditorForm.identity_rule = { ...identityEditorForm.identity_rule, ...body.identity_rule }
    }
    applyRecommendedRowPolicy(identityEditorForm)
    // 结论同时回写实体，避免"弹框里校验过、外面对象还是旧状态"
    if (activeEntity.value) {
      activeEntity.value.identity_validation = body
      activeEntity.value.identity_rule = { ...(activeEntity.value.identity_rule || {}), ...(identityEditorForm.identity_rule || {}) }
    }
    if (body.passed) message.success(i18nT('身份规则样本校验通过'))
    else message.warning(body.issues?.[0]?.message || i18nT('身份规则样本校验未通过'))
  } catch (error) {
    identityEditorForm.identity_validation = {
      status: 'unavailable',
      issues: [{ message: error?.response?.data?.detail || error?.message || i18nT('身份规则校验失败') }],
    }
    message.error(identityEditorForm.identity_validation.issues[0].message)
  }
}

// ── 快捷直映 ──
const quickSetupLoading = ref(false)
// 结构体检摘要（2026-11-01）：直映提案会带确定性结构风险（业务编码身份 / 疑似连接表 /
// 同一主体拆表等），这里按数据来源累加，一键直映完成后提示用户"先处置再写入"。
const structureRiskSummary = ref({ counts: {}, total: 0 })
function mergeStructureReview(review) {
  if (!review || typeof review !== 'object') return
  const current = structureRiskSummary.value
  const nextCounts = { ...current.counts }
  for (const [code, count] of Object.entries(review.signal_counts || {})) {
    nextCounts[code] = (nextCounts[code] || 0) + Number(count || 0)
  }
  structureRiskSummary.value = {
    counts: nextCounts,
    total: current.total + Number(review.risk_table_count || 0),
  }
}
function structureRiskLabel(code) {
  const labels = {
    A_BRIDGE_TABLE: i18nT('疑似连接表（多对多）'),
    A_CODE_TABLE: i18nT('疑似码表'),
    A_IDENTITY_BUSINESS_CODE: i18nT('业务编码当身份'),
    A_MULTI_SUBJECT_SPLIT: i18nT('疑似同一主体拆表'),
    A_NO_PRIMARY_KEY: i18nT('缺主键'),
    A_WIDE_TABLE: i18nT('宽表待拆'),
  }
  return labels[code] || code
}
const scopeHash = ref('')
async function runQuickSetup() {
  quickSetupLoading.value = true
  structureRiskSummary.value = { counts: {}, total: 0 }
  try {
    const directDefs = []
    const handledKeys = new Set(fmHandledFieldKeys.value)
    const infoMap = { ...fmFieldMappingInfo.value }
    for (const dsId of selectedDatasourceIds.value) {
      const resp = await api.ontology.getDirectMappingProposal(props.projectId, dsId, { ontologyId: props.ontologyId, includeExpectedMatch: false })
      const proposal = resp?.data?.data ?? resp?.data ?? resp
      if (proposal?.scope_hash) scopeHash.value = proposal.scope_hash
      // 结构体检结论随提案返回：累加后统一提示，不阻断一键直映。
      mergeStructureReview(proposal?.structure_review)
      if (proposal?.entities) {
        const existingKeys = new Set(entities.value.map(e => e.candidate_key))
        for (const entity of (proposal.entities || [])) {
          if (!existingKeys.has(entity.candidate_key)) { entities.value.push(entity); existingKeys.add(entity.candidate_key) }
        }
        for (const rel of (proposal.relationships || [])) {
          if (!relationships.value.some(r => r.candidate_key === rel.candidate_key)) relationships.value.push(rel)
        }
        for (const dom of (proposal.domains || [])) {
          if (!domains.value.some(d => d.name === dom.name)) domains.value.push({ name: dom.name, entity_keys: dom.entity_keys || [] })
        }
        // 一键直映：按「表列 → 对象属性」自动生成 direct 字段映射（提交时一起保存）
        for (const entity of (proposal.entities || [])) {
          const tableName = String(entity.table_name || '').trim()
          // 提案的 class_name 已经是 L0 技术键（canonical snake_case，与落库 entity_key
          // 同口径），直接用它做 target.class_name 即可匹配落库对象。
          const className = String(entity.class_name || entity.name_en || '').trim()
          if (!tableName || !className) continue
          const table = fmTables.value.find(t => t.tableName === tableName)
          if (!table) continue
          for (const field of table.fields) {
            const key = fmFieldKey(tableName, field.fieldName)
            if (handledKeys.has(key)) continue
            const attrName = (entity.attributes || []).find(a => (a.name_en || a.name) === field.fieldName)?.name_en || field.fieldName
            directDefs.push(buildDirectMapping({
              source: { datasource_id: dsId, table_name: tableName, field_name: field.fieldName },
              target: { class_name: className, attribute_name: attrName },
              mappingType: 'direct',
            }))
            infoMap[key] = { mappingType: 'direct', targetClass: className, targetAttr: attrName }
            handledKeys.add(key)
          }
        }
      }
    }
    stagedFieldMappings.value = [...stagedFieldMappings.value, ...directDefs]
    fmHandledFieldKeys.value = handledKeys
    fmFieldMappingInfo.value = infoMap
    // 同步主键勾选态：把提案里的 identity_rule.source_key_fields 落到属性 is_identity 上
    for (const entity of entities.value) syncIdentityFlags(entity)
    // 默认域全选所有对象
    syncDefaultDomainEntityKeys()
    if (!activeEntityKey.value && entities.value.length) activeEntityKey.value = entities.value[0].candidate_key
    currentStep.value = 1
    message.success(i18nT('已按数据来源铺本体：{0} 个对象、{1} 条关系；{2} 条 direct 字段映射已自动生成，随「确认并写入」一起保存。', [entities.value.length, relationships.value.length, directDefs.length]))
    // 结构体检提示：不阻断写入，但要让用户在"确认并写入"前看到风险并逐条处置。
    const risk = structureRiskSummary.value
    if (risk.total > 0) {
      const detail = Object.entries(risk.counts)
        .sort((a, b) => b[1] - a[1])
        .map(([code, count]) => `${structureRiskLabel(code)} ${count}`)
        .join('、')
      message.warning(
        i18nT('结构体检：{0} 张表有结构风险（{1}）。建议写入前逐条处置：业务编码身份改稳定键、连接表按多对多表达、同一主体合并统一主体。', [risk.total, detail]),
        10,
      )
    }
  } catch(e) { message.error(e?.message || i18nT('预填失败')) }
  finally { quickSetupLoading.value = false }
}

// ── 提交 ──
const committing = ref(false)
async function handleCommit() {
  committing.value = true
  try {
    const payload = {
      entities: entities.value,
      // 底稿里从当前本体带出来的关系：没改过的不提交（它们已经在库里，重写只会覆盖别处刚改的配置）；
      // 手动新增 / 一键直映候选 / 编辑过的照常提交。
      relationships: relationships.value.filter(rel => rel && (rel.existing !== true || rel.edited === true)),
      domains: domains.value.map(d => ({ name: d.name, domain_key: d.domain_key || d.name, name_zh: d.name_zh || d.name, entity_keys: d.entity_keys || [] })),
      scopeHash: scopeHash.value,
    }
    const saved = await api.ontology.commitDirectMapping(props.projectId, selectedDatasourceIds.value[0] || 0, payload)
    // 对象已落库，现在把向导期间暂存的字段映射（含一键直映自动生成的 direct 映射）一起保存并自动编译
    let mappingSaved = 0
    if (stagedFieldMappings.value.length) {
      const defs = stagedFieldMappings.value
      stagedFieldMappings.value = []
      try {
        await api.ontology.saveMappingDefinitions(props.projectId, props.ontologyId, { mapping_definitions: defs })
        mappingSaved = defs.length
      } catch (mappingError) {
        message.warning(i18nT('本体已写入，但字段映射保存失败：{0}。可到字段映射页重新保存。', [mappingError?.response?.data?.message || mappingError?.message || '']))
      }
    }
    message.success(mappingSaved ? i18nT('已写入本体，并保存 {0} 条字段映射（规则已自动编译）', [mappingSaved]) : i18nT('已写入本体'))
    const feedback = relationshipSaveFeedback(saved, i18nT)
    if (feedback) message.warning(feedback, 8)
    // 写入完成：结构风险已随对象边界决策理由留痕，本轮提示归零。
    structureRiskSummary.value = { counts: {}, total: 0 }
    emit('committed')
    handleClose()
  } catch(e) { if (e?.code === 'identity_edit_cancelled') return; message.error(e?.response?.data?.message || e?.message || i18nT('写入失败')) }
  finally { committing.value = false }
}

// ── 打开时的「本体优先底稿」+ 已有字段映射 ──
// 2026-09-20 修回归：2026-09-14 的 WorkbenchDirectMappingModal → 本组件的重构漏掉了这两步，
// 「基于已有本体继续」只拿到父级传的图谱类（entities），于是第 4 步关系恒为空、业务域只剩默认域、
// scope_hash 缺失、第 3 步右栏把所有已有映射显示成「未映射」。
// 底稿是后端唯一事实源（POST /v1/ontology/manual-modeling-draft，只读）：对象/属性/关系/业务域 + scope_hash。
async function fetchManualModelingDraft() {
  if (!props.projectId || !props.ontologyId) return null
  const response = await api.ontology.getManualModelingDraft(props.projectId, {
    ontologyId: props.ontologyId || 0,
    datasourceId: selectedDatasourceIds.value[0] || 0,
  })
  const body = response?.data ?? response
  const draft = body?.data ?? body
  return draft && typeof draft === 'object' && draft.success !== false ? draft : null
}

// 已有映射定义 → 「已连接 / N 源」索引：左栏「已处理」与右栏标记必须同源，
// 否则会出现「左边说所有字段都已处理、右边说全部未映射」的自相矛盾（真机 226/227 实测）。
async function seedFieldMappingInfoFromOntology() {
  if (!props.projectId || !props.ontologyId) return
  const response = await api.ontology.getMappingDefinitions(props.projectId, props.ontologyId)
  const body = response?.data ?? response
  const rows = Array.isArray(body)
    ? body
    : (body?.mapping_definitions || body?.definitions || body?.items || [])
  const { info, handledKeys } = buildFieldMappingInfoFromDefinitions(rows)
  // 本次会话里用户刚保存的映射优先，不被回读覆盖
  fmFieldMappingInfo.value = { ...info, ...fmFieldMappingInfo.value }
  fmHandledFieldKeys.value = new Set([...handledKeys, ...fmHandledFieldKeys.value])
}

// ── 生命周期 ──
watch(() => props.open, async (val) => {
  if (val) {
    loadDatasources()
    // mapping 入口恒落在字段映射步；prefill 入口按传入步骤（默认 0＝选数据来源）
    currentStep.value = props.mode === 'mapping' ? 2 : (props.initialStep || 0)
    // 打开先清空，再铺底稿：避免上一轮的映射索引/暂存污染这一轮
    relationships.value = []
    domains.value = []
    scopeHash.value = ''
    fmHandledFieldKeys.value = new Set()
    fmFieldMappingInfo.value = {}
    stagedFieldMappings.value = []
    let draftState = { entities: [], relationships: [], domains: [], scopeHash: '', fromDraft: false }
    try {
      const draft = await fetchManualModelingDraft()
      if (draft) {
        draftState = buildManualModelingDraft(draft, { fallbackEntities: props.initialEntities })
      }
    } catch (error) {
      // 底稿读不到不阻断手工搭建：回退到父级传入的图谱类（旧行为），但要让用户知道关系/映射没铺上
      message.warning(i18nT('读取本体底稿失败，已按当前本体对象继续：{0}', [error?.response?.data?.message || error?.message || '']))
    }
    // 「基于已有本体」时 class/attr 没有 candidate_key（那是候选阶段的临时键），
    // 不补键会让左侧对象列表所有行 key 重复、选中态永远落在第一个对象上（点谁都切不过去）。
    if (draftState.fromDraft) entities.value = ensureEntityCandidateKeys(draftState.entities)
    else entities.value = ensureEntityCandidateKeys(props.initialEntities)
    relationships.value = draftState.relationships
    // 业务域：底稿给真实域（含 domain_key）；没有底稿时保持旧的「默认域」兜底
    domains.value = draftState.domains.length
      ? draftState.domains
      : [{ name: '默认域', entity_keys: [] }]
    scopeHash.value = draftState.scopeHash
    // 字段映射：读已有映射定义铺「已连接」，失败不影响底稿（只是右栏没有标记）
    seedFieldMappingInfoFromOntology().catch(error => {
      console.warn(i18nT('读取已有字段映射失败：'), error)
    })
    // 给一个默认业务域，用户不用自己先建域；默认全选所有对象
    syncDefaultDomainEntityKeys()
    selectedDatasourceIds.value = []
    objectSearch.value = ''
    attrSearch.value = ''
    fmFieldSearch.value = ''
    fmFieldFilter.value = 'all'
    fmTypeFilter.value = undefined
    fmDatasourceFilter.value = undefined
    fmTableFilter.value = undefined
    fmOntoObjectFilter.value = ''
    fmOntoAttrFilter.value = ''
    fmExpandedTables.value = []
    fmExpandedObjects.value = []
    fmCount.value = 0
    fmFieldSelections.value = {}
    fmSavedLlmmMappingId.value = ''
    fmTargetClass.value = props.initialFieldMappingTarget?.class_name || undefined
    fmTargetAttr.value = props.initialFieldMappingTarget?.attribute_name || undefined
    if (entities.value.length) {
      for (const entity of entities.value) syncIdentityFlags(entity)
      activeEntityKey.value = entities.value[0].candidate_key
    } else {
      activeEntityKey.value = ''
    }
    // 展开态刚被清空，watch 不会因 key 字符串未变而重跑，这里显式恢复「默认展开第一个」
    nextTick(() => {
      ensureFirstFmTableExpanded()
      ensureFirstFmObjectExpanded()
    })
  }
})
function handleClose() { emit('update:open', false) }
</script>

<style scoped>
.mmw-top { display:flex; align-items:center; justify-content:space-between; gap:12px; margin-bottom:14px; padding:4px 2px 14px; border-bottom:1px solid #eef2f7; flex-shrink:0; }
.mmw-steps { flex:1; min-width:0; }
.mmw-top-decisions { flex:none; }
.mmw-top-canvas-hint { display:flex; align-items:center; gap:6px; flex:none; color:#94a3b8; font-size:11.5px; }
.mmw-top-canvas-hint a { color:#4338ca; }
.mmw-footer-canvas-link { color:#4338ca; font-size:12px; margin-right:10px; }
.mmw-footer-canvas-link:hover { text-decoration:underline; }
.mmw-body { display:grid; grid-template-columns:minmax(320px,420px) minmax(0,1fr) minmax(280px,360px); gap:14px; height:auto; flex:1; min-height:0; }
.mmw-body-no-left { grid-template-columns:minmax(0,1fr) minmax(220px,280px); }
.mmw-left, .mmw-main, .mmw-right { min-height:0; min-width:0; overflow:auto; }
/* 左右两栏只允许纵向滚动：栅格子项默认 min-width:auto，长字段名/长属性名会把整栏撑宽出现横向滚动条 */
.mmw-left, .mmw-right { overflow-x:hidden; }
@media (max-width:1000px) {
  .mmw-body { grid-template-columns:1fr; overflow:auto; }
  .mmw-left, .mmw-main, .mmw-right { overflow:visible; }
}
.mmw-left { border-right:1px solid #f1f5f9; padding-right:8px; display:grid; align-content:start; gap:6px; }
.mmw-left-head-row { display:flex; align-items:center; justify-content:space-between; padding:4px 8px; }
.mmw-left-head-row .mmw-left-head { padding:0; }
.mmw-left-head { padding:4px 8px; font-size:12px; font-weight:600; color:#64748b; }
.mmw-left-search { margin:0 8px; }
/* 筛选与搜索分两行：搜索独占一行，四个下拉固定两列（左栏只有 320~420px，四个挤一行必定换行成 3+1） */
.mmw-left-filter-row { display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:6px; margin:6px 8px 0; min-width:0; }
.mmw-left-filter-select { width:100%; min-width:0; }
.mmw-left-list { display:grid; gap:2px; }
.mmw-left-item { display:flex; align-items:center; gap:6px; padding:6px 8px; border-radius:6px; cursor:pointer; font-size:13px; }
.mmw-left-item:hover { background:#f8fafc; }
.mmw-left-item.active { background:#eff6ff; }
.mmw-left-label { flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.mmw-left-pk { flex-shrink:0; }
.mmw-left-meta { color:#94a3b8; font-size:11px; }
.mmw-left-del { opacity:0; }
.mmw-left-item:hover .mmw-left-del { opacity:1; }
.mmw-left-empty { padding:16px 8px; color:#94a3b8; font-size:12px; text-align:center; }
.mmw-left-field-list { display:grid; gap:6px; min-width:0; }
.mmw-left-field-group { display:grid; gap:2px; min-width:0; }
.mmw-left-field-table { display:flex; align-items:center; gap:6px; padding:3px 8px; border-radius:6px; font-size:12px; font-weight:600; color:#475569; cursor:pointer; min-width:0; }
.mmw-left-field-table:hover { background:#f1f5f9; }
.mmw-left-field-table.collapsed { color:#64748b; }
.mmw-left-field-table-name { flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.mmw-left-field-table-count { flex-shrink:0; color:#94a3b8; font-size:11px; font-weight:500; }
.mmw-caret { flex-shrink:0; width:10px; color:#94a3b8; font-size:10px; line-height:1; }
.mmw-left-field { display:flex; align-items:flex-start; gap:6px; padding:5px 8px; border-radius:6px; cursor:pointer; font-size:12px; min-width:0; }
.mmw-left-field:hover { background:#f8fafc; }
.mmw-left-field.active { background:#eff6ff; box-shadow: inset 0 0 0 1px #6366f1; }
.mmw-left-field.handled { background:#f0fdf4; }
.mmw-left-field-body { flex:1; min-width:0; display:grid; gap:1px; }
.mmw-left-field-top { display:flex; align-items:baseline; gap:6px; }
.mmw-left-field-name { flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; color:#1e293b; }
.mmw-left-field-type { color:#94a3b8; font-size:11px; flex-shrink:0; }
.mmw-left-field-map { font-size:11px; color:#2563eb; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.mmw-left-field-pending { color:#cbd5e1; }
.mmw-main { min-width:0; padding-right:4px; }
.mmw-step-body { display:grid; gap:12px; }
.mmw-step-head { display:flex; align-items:baseline; gap:8px; flex-wrap:wrap; }
.mmw-step-head strong { color:#1e293b; font-size:15px; }
.mmw-step-head span { color:#64748b; font-size:12px; }

/* 空状态 */
.mmw-existing-note { padding:10px 14px; border:1px solid #bae6fd; border-radius:8px; background:#f0f9ff; color:#0c4a6e; font-size:12px; }
.mmw-existing-note b { color:#0284c7; }
.mmw-empty { padding:32px 20px; border:1px dashed #e2e8f0; border-radius:10px; display:grid; justify-items:center; gap:6px; text-align:center; }
.mmw-empty-title { font-size:14px; font-weight:600; color:#475569; }
.mmw-empty-desc { font-size:12px; color:#94a3b8; max-width:420px; }

/* 数据来源卡片 + 动作卡片 */
.mmw-source-grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(200px,1fr)); gap:10px; }
.mmw-source-card { display:flex; align-items:center; gap:10px; padding:14px; border:1px solid #eef2f7; border-radius:10px; cursor:pointer; }
.mmw-source-card:hover { border-color:#c7d2fe; }
.mmw-source-card.selected { border-color:#6366f1; background:#f8faff; }
.mmw-source-card-body { flex:1; display:grid; gap:2px; }
.mmw-source-card-body strong { color:#1e293b; font-size:14px; }
.mmw-source-card-body span { color:#94a3b8; font-size:12px; }
.mmw-action-cards { display:grid; grid-template-columns:repeat(auto-fit, minmax(220px, 1fr)); gap:12px; }
@media (max-width:1200px) { .mmw-action-cards { grid-template-columns:1fr; } }
.mmw-action-card { display:flex; align-items:center; gap:12px; padding:16px; border:1px solid #eef2f7; border-radius:10px; cursor:pointer; }
.mmw-action-card:hover { border-color:#6366f1; background:#f8faff; }
.mmw-action-card.disabled { opacity:0.5; cursor:not-allowed; }
.mmw-action-icon { font-size:22px; color:#6366f1; }
.mmw-action-body { flex:1; display:grid; gap:2px; }
.mmw-action-body strong { color:#1e293b; font-size:14px; }
.mmw-action-body span { color:#64748b; font-size:12px; }
.mmw-action-arrow { color:#94a3b8; }
.mmw-domain-block { display:grid; gap:10px; padding:14px; border:1px solid #eef2f7; border-radius:10px; }
.mmw-domain-head { display:flex; align-items:baseline; gap:8px; }
.mmw-domain-head strong { color:#1e293b; font-size:13px; }
.mmw-domain-head span { color:#94a3b8; font-size:11px; }
.mmw-domain-list { display:grid; gap:8px; }
.mmw-domain-row { display:flex; align-items:center; gap:8px; }
.mmw-domain-name { flex:1; min-width:140px; max-width:240px; }
.mmw-domain-select { flex:1; min-width:200px; }
.mmw-domain-add { justify-self:start; height:34px; padding:0 16px; }

/* 对象与属性 */
.mmw-entity-toolbar { display:flex; align-items:center; gap:8px; }
.mmw-toolbar-meta { color:#94a3b8; font-size:12px; }
.mmw-entity-edit { display:grid; gap:14px; }
.mmw-form-grid { display:grid; grid-template-columns:1fr 1fr; gap:12px; }
@media (max-width:1200px) { .mmw-form-grid { grid-template-columns:1fr; } }
.mmw-field { display:grid; gap:4px; }
.mmw-field > span { font-size:12px; color:#64748b; }
.mmw-field-full { grid-column:1 / -1; }
.mmw-identity-box { display:flex; align-items:center; gap:10px; padding:8px 12px; border:1px solid #eef2f7; border-radius:8px; background:#f8fafc; }
.mmw-identity-summary { flex:1; font-size:12px; color:#475569; }
.mmw-identity-metrics { display:flex; align-items:center; gap:6px; margin-top:6px; }
.mmw-identity-scan { color:#94a3b8; font-size:11px; }
.mmw-identity-issue { margin-top:4px; color:#b45309; font-size:12px; }
.mmw-attr-block { display:grid; gap:8px; border:1px solid #eef2f7; border-radius:10px; padding:12px; }
.mmw-attr-block-head { display:flex; align-items:center; justify-content:space-between; gap:10px; }
.mmw-attr-block-head strong { font-size:13px; color:#1e293b; }
.mmw-attr-search { width:180px; }
.mmw-attr-table-head { display:grid; grid-template-columns:1fr 1fr 120px 52px 64px; gap:8px; padding:6px 0; font-size:12px; color:#94a3b8; border-bottom:1px solid #f1f5f9; }
.mmw-attr-row { display:grid; grid-template-columns:1fr 1fr 120px 52px 64px; gap:8px; align-items:center; padding:4px 0; }
.mmw-attr-pk { justify-self:center; }
.mmw-attr-op { justify-self:center; }
.mmw-attr-empty { padding:16px; color:#94a3b8; font-size:12px; text-align:center; }
.mmw-attr-add { justify-self:start; }

/* 字段映射 */
.mmw-fm-guide { display:flex; align-items:center; flex-wrap:wrap; gap:6px 10px; padding:10px 12px; border:1px solid #e0e7ff; border-radius:8px; background:#f5f7ff; font-size:12px; color:#475569; }
.mmw-fm-guide-step { display:inline-flex; align-items:center; justify-content:center; width:18px; height:18px; border-radius:50%; background:#6366f1; color:#fff; font-size:11px; font-weight:600; margin-right:2px; }
.mmw-fm-progress { display:grid; grid-template-columns:1fr auto; gap:10px; align-items:center; font-size:12px; color:#64748b; }
.mmw-fm-progress-bar { height:8px; border-radius:4px; background:#eef2f7; overflow:hidden; }
.mmw-fm-progress-fill { height:100%; border-radius:4px; background:#6366f1; transition:width .2s; }
.mmw-fm-done { padding:12px; border:1px solid #a7f3d0; border-radius:8px; background:#ecfdf5; color:#065f46; font-size:13px; font-weight:600; }
.mmw-fm-pending-note { margin-top:6px; font-weight:400; font-size:12px; color:#065f46; }
.mmw-fm-hint-line { padding:8px 12px; border:1px solid #e0e7ff; border-radius:8px; background:#f5f7ff; font-size:12px; color:#475569; }
.mmw-fm-mode-desc { font-size:12px; color:#64748b; padding:6px 10px; border-radius:6px; background:#f8fafc; }
.mmw-fm-config { display:grid; gap:12px; padding:14px; border:1px solid #eef2f7; border-radius:10px; background:#fafbfc; }
.mmw-fm-source { display:grid; gap:6px; padding:10px 12px; border:1px dashed #c7d2fe; border-radius:8px; background:#f5f7ff; }
.mmw-fm-source-head { display:flex; align-items:baseline; gap:8px; }
.mmw-fm-source-head strong { font-size:13px; color:#1e293b; }
.mmw-fm-source-head span { font-size:12px; color:#94a3b8; }
.mmw-fm-source-list { display:flex; flex-wrap:wrap; gap:6px; }
.mmw-fm-config-row { display:grid; grid-template-columns:repeat(auto-fit,minmax(180px,1fr)); gap:12px; }
.mmw-fm-params { display:grid; gap:8px; padding:10px 12px; border:1px dashed #e2e8f0; border-radius:8px; background:#fff; }
.mmw-fm-params-title { font-size:12px; color:#475569; }
.mmw-enum-row { display:flex; align-items:center; gap:8px; }
.mmw-enum-row .anticon { color:#94a3b8; }
.mmw-fm-actions { display:flex; align-items:center; gap:8px; padding-top:4px; }
.mmw-fm-mode-hint { font-size:12px; color:#64748b; margin-right:auto; }
.mmw-split-targets { display:grid; gap:8px; }
.mmw-split-target-row { display:flex; align-items:center; gap:8px; }
.mmw-split-target-index { flex-shrink:0; font-size:12px; color:#64748b; width:52px; }
.mmw-llm-outputs { display:grid; gap:8px; }
.mmw-llm-output-row { display:flex; align-items:center; gap:6px; }
.mmw-fm-selected { font-size:12px; color:#2563eb; padding:6px 10px; border-radius:6px; background:#eff6ff; }
.mmw-llm-hint { display:flex; align-items:center; justify-content:space-between; gap:10px; padding:10px 12px; border:1px solid #fde68a; border-radius:8px; background:#fffbeb; font-size:12px; color:#92400e; }

/* 关系 */
.mmw-rel-toolbar { display:flex; align-items:center; gap:8px; }
.mmw-rel-note { margin:8px 0 0; font-size:12px; color:#64748b; }
.mmw-rel-list { display:grid; gap:8px; }
.mmw-rel-row { display:flex; align-items:center; justify-content:space-between; gap:12px; padding:10px 12px; border:1px solid #eef2f7; border-radius:8px; font-size:13px; }
.mmw-rel-path { flex:1; min-width:0; }
.mmw-rel-endpoints { display:flex; align-items:center; gap:4px; flex-wrap:wrap; }
.mmw-rel-endpoint { display:grid; }
.mmw-rel-endpoint b { color:#1e293b; font-size:13px; }
.mmw-rel-endpoint .mmw-rel-en { color:#94a3b8; font-size:11px; font-style:normal; }
.mmw-rel-predicate { color:#6366f1; font-weight:600; display:grid; align-items:center; text-align:center; padding:0 4px; }
.mmw-rel-predicate .mmw-rel-en { color:#94a3b8; font-size:11px; font-weight:400; }
.mmw-rel-match { flex-shrink:0; }

/* 右栏统计 */
.mmw-right { display:grid; align-content:start; gap:10px; }
.mmw-right-card { padding:12px; border:1px solid #eef2f7; border-radius:10px; background:#f8fafc; font-size:12px; }
.mmw-right-title { font-size:12px; font-weight:600; color:#475569; margin-bottom:8px; }
.mmw-stat-row { display:flex; align-items:center; justify-content:space-between; padding:3px 0; color:#64748b; }
.mmw-stat-row b { color:#4f46e5; font-size:13px; }
.mmw-right-tip p { margin:0; color:#64748b; line-height:1.6; }
.mmw-right-onto { background:#fff; }
.mmw-onto-filters { display:grid; gap:6px; margin-bottom:8px; }
.mmw-onto-search { margin-bottom:0; }
.mmw-onto-list { display:grid; gap:8px; max-height:100%; overflow-y:auto; overflow-x:hidden; min-width:0; }
.mmw-onto-group { display:grid; gap:2px; min-width:0; }
.mmw-onto-object { display:flex; align-items:center; gap:6px; font-size:13px; font-weight:600; color:#1e293b; padding:4px 4px; border-radius:6px; cursor:pointer; min-width:0; }
.mmw-onto-object:hover { background:#f1f5f9; }
.mmw-onto-object.collapsed { color:#475569; }
.mmw-onto-object-name { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.mmw-onto-object em { font-style:normal; color:#94a3b8; font-size:11px; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; flex-shrink:1; }
.mmw-onto-object-count { margin-left:auto; flex-shrink:0; color:#94a3b8; font-size:11px; font-weight:500; }
.mmw-onto-attr { display:flex; align-items:center; gap:6px; padding:5px 8px; border-radius:6px; cursor:pointer; min-width:0; }
.mmw-onto-attr:hover { background:#f8fafc; }
.mmw-onto-attr.connected { background:#f0fdf4; }
.mmw-onto-attr.active { background:#eff6ff; box-shadow: inset 0 0 0 1px #6366f1; }
.mmw-onto-attr-name { flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; color:#1e293b; }
.mmw-onto-attr-name em { font-style:normal; color:#94a3b8; font-size:11px; margin-left:4px; }
.mmw-onto-attr-type { color:#94a3b8; font-size:11px; flex-shrink:0; }
</style>

<style>
/* 手动建模工作台：突破传统弹框，做成浮在网页上、四周留白、完全居中的工作台面板 */
.manual-modeling-workbench-modal .ant-modal {
  max-width: none;
  padding-bottom: 0;
}
.manual-modeling-workbench-modal .ant-modal-content {
  height: calc(100vh - 96px);
  display: flex;
  flex-direction: column;
  border-radius: 16px;
  border: 1px solid #dbe2ea;
  box-shadow: 0 24px 80px rgba(15, 23, 42, 0.28);
  padding: 20px 24px;
  overflow: hidden;
}
.manual-modeling-workbench-modal .ant-modal-header {
  background: transparent;
  border-bottom: none;
  padding: 0 0 4px;
  flex-shrink: 0;
}
.manual-modeling-workbench-modal .ant-modal-header .ant-modal-title {
  font-size: 17px;
  font-weight: 700;
  color: #1e293b;
  letter-spacing: 0.2px;
}
.manual-modeling-workbench-modal .ant-modal-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 12px 0 0;
}
.manual-modeling-workbench-modal .ant-modal-footer {
  flex-shrink: 0;
  border-top: 1px solid #eef2f7;
  margin-top: 14px;
  padding: 12px 0 0;
}
/* 步骤条：可点击 + 更强的设计感 */
.manual-modeling-workbench-modal .ant-steps-item {
  cursor: pointer;
}
.manual-modeling-workbench-modal .ant-steps-item:hover .ant-steps-item-title {
  color: #6366f1;
}
.manual-modeling-workbench-modal .ant-steps-item-title {
  font-weight: 600;
  transition: color .15s;
}
.manual-modeling-workbench-modal .ant-steps-item-process .ant-steps-item-icon {
  background: #6366f1;
  border-color: #6366f1;
  box-shadow: 0 2px 6px rgba(99, 102, 241, 0.4);
}
.manual-modeling-workbench-modal .ant-steps-item-finish .ant-steps-item-icon {
  border-color: #6366f1;
}
.manual-modeling-workbench-modal .ant-steps-item-finish .ant-steps-item-icon > .ant-steps-icon {
  color: #6366f1;
}
.manual-modeling-workbench-modal .ant-steps-item-finish .ant-steps-item-title::after {
  background-color: #c7d2fe;
}
</style>




