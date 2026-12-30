<template>
  <a-drawer
    :open="open"
    :title="datasourceId ? $t('数据来源变更监测策略') : $t('项目变更监测策略')"
    width="min(680px, 92vw)"
    @close="emit('update:open', false)"
  >
    <a-alert
      v-if="datasourceId"
      type="info"
      show-icon
      class="policy-scope-banner"
      :message="$t('正在编辑数据来源「\u007b0\u007d」的覆盖策略', [datasourceName || datasourceId])"
      :description="$t('未覆盖的字段自动跟随项目默认策略；只保存你主动覆盖的字段，之后项目策略调整时未覆盖字段会同步变化。')"
    />
    <a-alert
      v-else
      type="info"
      show-icon
      class="policy-scope-banner"
      :message="$t('正在编辑项目默认策略')"
      :description="$t('这里是所有数据来源的基线；单个数据来源可以在自己的策略中只覆盖与默认不同的部分。')"
    />
    <a-alert
      :message="$t('策略只控制监测和响应，不会直接修改本体或目标系统。')"
      type="info"
      show-icon
    />

    <a-tabs v-model:active-key="activeTab" class="source-change-policy-tabs">
      <a-tab-pane key="scope" :tab="$t('监测范围')">
        <div class="policy-tab-body">
          <p class="policy-tab-hint">{{ $t('决定系统') }}<strong>{{ $t('看哪些表、多久看一次') }}</strong>{{ $t('。表范围留空表示监测全部表。') }}</p>
          <a-form layout="vertical">
            <a-form-item :label="withTip($t('启用变更监测'), $t('关闭后系统不再发现新变更；已保存的策略与历史提案都会保留。'))">
              <OverrideRow
                :show-toggle="Boolean(datasourceId)"
                :overridden="isOverridden('enabled')"
                :follow-text="projectValueText('enabled')"
                @toggle="checked => toggleOverride('enabled', checked)"
              >
                <a-switch v-model:checked="form.enabled" :disabled="datasourceId && !isOverridden('enabled')" />
              </OverrideRow>
            </a-form-item>

            <h4 class="policy-section-title">{{ $t('探测方式') }}</h4>
            <div class="source-change-policy-grid">
              <a-form-item
                :label="withTip($t('监测模式'), $t('手工扫描：点击“立即扫描”时执行；定时扫描：按下方图形化计划自动执行。数据行的持续变化请到「数据变更监测」TAB 配置。'))"
              >
                <OverrideRow
                  :show-toggle="Boolean(datasourceId)"
                  :overridden="isOverridden('observation.mode')"
                  :follow-text="projectValueText('observation.mode')"
                  @toggle="checked => toggleOverride('observation.mode', checked)"
                >
                  <div class="mode-select-row">
                    <a-select
                      v-model:value="form.observation.mode"
                      :options="observationModeOptions"
                      :disabled="datasourceId && !isOverridden('observation.mode')"
                      style="width: 100%"
                    />
                    <a-tooltip
                      v-if="observationModeExplain"
                      placement="topRight"
                    >
                      <template #title>
                        <span class="mode-tip-title">{{ observationModeExplain.title }}</span>
                        <p class="mode-tip-text">{{ observationModeExplain.text }}</p>
                      </template>
                      <QuestionCircleOutlined class="mode-select-help-icon" />
                    </a-tooltip>
                  </div>
                </OverrideRow>
              </a-form-item>
              <a-form-item :label="withTip($t('每次最多提案数'), $t('单次扫描最多产生多少条变更提案，超出部分下轮继续，避免一次刷屏。'))">
                <OverrideRow
                  :show-toggle="Boolean(datasourceId)"
                  :overridden="isOverridden('observation.max_changes_per_run')"
                  :follow-text="projectValueText('observation.max_changes_per_run')"
                  @toggle="checked => toggleOverride('observation.max_changes_per_run', checked)"
                >
                  <a-input-number
                    v-model:value="form.observation.max_changes_per_run"
                    :min="1"
                    :max="10000"
                    :disabled="datasourceId && !isOverridden('observation.max_changes_per_run')"
                    style="width: 100%"
                  />
                </OverrideRow>
              </a-form-item>
              <a-form-item
                v-if="form.observation.mode === 'scheduled'"
                class="field-span-12"
                :label="withTip($t('定时计划'), $t('定时扫描的执行计划；与定时任务模块使用相同的图形化设置，也可以切换到高级 Cron。'))"
              >
                <OverrideRow
                  :show-toggle="Boolean(datasourceId)"
                  :overridden="isOverridden('observation.schedule')"
                  :follow-text="projectValueText('observation.schedule')"
                  @toggle="checked => toggleOverride('observation.schedule', checked)"
                >
                  <FriendlyScheduleEditor v-model="observationScheduleModel" />
                </OverrideRow>
              </a-form-item>
            </div>

            <h4 class="policy-section-title">{{ $t('表范围') }}</h4>
            <div class="source-change-policy-grid">
              <a-form-item
                class="field-span-12"
                :label="withTip($t('纳入表范围'), $t('只监测这些表；留空表示监测全部表。关系型数据来源可从下拉选择具体表，也可以直接输入 * 通配（如 crm_*）后回车添加。'))"
              >
                <OverrideRow
                  :show-toggle="Boolean(datasourceId)"
                  :overridden="isOverridden('observation.include_tables')"
                  :follow-text="projectValueText('observation.include_tables')"
                  @toggle="checked => toggleOverride('observation.include_tables', checked)"
                >
                  <a-select
                    v-model:value="form.observation.include_tables"
                    mode="tags"
                    show-search
                    allow-clear
                    :loading="schemaFieldsLoading"
                    :options="tableOptions"
                    :placeholder="$t('留空表示全部表；可选表或输入通配符')"
                    :disabled="datasourceId && !isOverridden('observation.include_tables')"
                    style="width: 100%"
                  />
                </OverrideRow>
              </a-form-item>
              <a-form-item
                class="field-span-12"
                :label="withTip($t('排除表范围'), $t('不监测这些表。关系型数据来源可从下拉选择具体表，也可以直接输入 * 通配（如 audit_*、tmp_*）后回车添加。'))"
              >
                <OverrideRow
                  :show-toggle="Boolean(datasourceId)"
                  :overridden="isOverridden('observation.exclude_tables')"
                  :follow-text="projectValueText('observation.exclude_tables')"
                  @toggle="checked => toggleOverride('observation.exclude_tables', checked)"
                >
                  <a-select
                    v-model:value="form.observation.exclude_tables"
                    mode="tags"
                    show-search
                    allow-clear
                    :loading="schemaFieldsLoading"
                    :options="tableOptions"
                    :placeholder="$t('例如：audit_*')"
                    :disabled="datasourceId && !isOverridden('observation.exclude_tables')"
                    style="width: 100%"
                  />
                </OverrideRow>
              </a-form-item>
            </div>

            <a-collapse class="policy-advanced-collapse" :bordered="false">
              <a-collapse-panel key="columns" :header="withTip($t('字段级范围（高级，JSON）'), $t('按字段控制监测范围；键为表名、值为字段数组，* 表示所有表。'))">
                <OverrideRow
                  :show-toggle="Boolean(datasourceId)"
                  :overridden="isOverridden('observation.columns')"
                  :follow-text="projectValueText('observation.columns')"
                  @toggle="checked => toggleOverride('observation.columns', checked)"
                >
                  <div class="source-change-policy-grid override-grid-inner">
                    <a-form-item class="field-span-12" :label="withTip($t('纳入字段范围 JSON'), $t('只监测列出的字段；键为表名、值为字段数组，* 表示所有表。'))">
                      <a-textarea
                        v-model:value="columnScopeText"
                        :rows="3"
                        :placeholder="$t('例如：\u007b\u0022crm_customer\u0022:[\u0022id\u0022,\u0022status\u0022]\u007d')"
                        :disabled="datasourceId && !isOverridden('observation.columns')"
                      />
                    </a-form-item>
                    <a-form-item class="field-span-12" :label="withTip($t('排除字段范围 JSON'), $t('只排除指定字段，同样使用 表名: 字段数组 的结构。'))">
                      <a-textarea
                        v-model:value="excludedColumnScopeText"
                        :rows="3"
                        :placeholder="$t('例如：\u007b\u0022*\u0022:[\u0022updated_at\u0022]\u007d')"
                        :disabled="datasourceId && !isOverridden('observation.columns')"
                      />
                    </a-form-item>
                  </div>
                </OverrideRow>
              </a-collapse-panel>
            </a-collapse>

            <h4 class="policy-section-title">{{ $t('通知') }}</h4>
            <div class="source-change-policy-grid">
              <a-form-item :label="withTip($t('新变更站内通知'), $t('检测到新的结构变更提案或数据变更批次时，向项目成员发送站内通知。'))">
                <OverrideRow
                  :show-toggle="Boolean(datasourceId)"
                  :overridden="isOverridden('notification.channels')"
                  :follow-text="projectValueText('notification.channels')"
                  @toggle="checked => toggleOverride('notification.channels', checked)"
                >
                  <a-switch v-model:checked="notifyInAppEnabled" :disabled="datasourceId && !isOverridden('notification.channels')" />
                </OverrideRow>
              </a-form-item>
              <a-form-item :label="withTip($t('仅高风险才通知'), $t('开启后只通知高风险/严重变更，普通新增字段等低风险变化不打扰。'))">
                <OverrideRow
                  :show-toggle="Boolean(datasourceId)"
                  :overridden="isOverridden('notification.only_high_risk')"
                  :follow-text="projectValueText('notification.only_high_risk')"
                  @toggle="checked => toggleOverride('notification.only_high_risk', checked)"
                >
                  <a-switch
                    v-model:checked="form.notification.only_high_risk"
                    :disabled="(datasourceId && !isOverridden('notification.only_high_risk')) || !notifyInAppEnabled"
                  />
                </OverrideRow>
              </a-form-item>
            </div>
          </a-form>
        </div>
      </a-tab-pane>

      <a-tab-pane key="schema" :tab="$t('结构变更响应')">
        <div class="policy-tab-body">
          <p class="policy-tab-hint">{{ $t('表结构（Schema / DDL）变化会先按') }}<strong>{{ $t('影响程度自动分级') }}</strong>{{ $t('，每一档都可以独立选择响应方式。') }}</p>
          <a-alert
            v-if="datasourceId && ddlDetectionHint"
            type="info"
            show-icon
            class="policy-concept-alert"
            :message="$t('结构变更（DDL）的探测方式')"
            :description="ddlDetectionHint"
          />
          <a-alert
            type="info"
            show-icon
            class="policy-concept-alert"
            :message="$t('本页管「表结构」的变化（加字段、删字段、改类型）')"
            :description="$t('和「数据变更监测」里的数据行增删改是两回事。加字段默认属于「非破坏性变更」：会生成待映射字段，不会自动写进正式本体；删字段、改主键、类型收窄属于「破坏性变更」，默认阻断并需要人工处理。')"
          />
          <a-form layout="vertical">
            <a-form-item :label="withTip($t('监测 Schema 变更'), $t('关闭后忽略所有结构变化，不再生成结构变更提案。'))">
              <OverrideRow
                :show-toggle="Boolean(datasourceId)"
                :overridden="isOverridden('schema.enabled')"
                :follow-text="projectValueText('schema.enabled')"
                @toggle="checked => toggleOverride('schema.enabled', checked)"
              >
                <a-switch v-model:checked="form.schema.enabled" :disabled="datasourceId && !isOverridden('schema.enabled')" />
              </OverrideRow>
            </a-form-item>
            <a-form-item :label="withTip($t('Schema 变更类型'), $t('勾选哪些结构变化会被识别为变更提案；未勾选的类型不会进入提案列表。'))">
              <OverrideRow
                :show-toggle="Boolean(datasourceId)"
                :overridden="isOverridden('schema.change_types')"
                :follow-text="projectValueText('schema.change_types')"
                @toggle="checked => toggleOverride('schema.change_types', checked)"
              >
                <a-select
                  v-model:value="form.schema.change_types"
                  mode="multiple"
                  :options="schemaChangeTypeOptions"
                  :disabled="datasourceId && !isOverridden('schema.change_types')"
                  style="width: 100%"
                />
              </OverrideRow>
            </a-form-item>

            <h4 class="policy-section-title">{{ $t('按影响分级响应') }}</h4>
            <a-alert
              class="policy-action-legend"
              type="info"
              show-icon
              :message="$t('响应方式说明')"
              :description="$t('待确认：生成提案等待人工处理；自动应用：直接更新本体与映射；阻断：停止并告警；忽略：不生成提案。')"
            />
            <div class="source-change-policy-grid">
              <a-form-item :label="withTip($t('非破坏性变更'), $t('新增表/字段、新增索引等不影响现有数据的变化。'))">
                <OverrideRow
                  :show-toggle="Boolean(datasourceId)"
                  :overridden="isOverridden('schema.non_breaking')"
                  :follow-text="projectValueText('schema.non_breaking')"
                  @toggle="checked => toggleOverride('schema.non_breaking', checked)"
                >
                  <a-select
                    v-model:value="form.schema.non_breaking"
                    :options="actionOptions"
                    :disabled="datasourceId && !isOverridden('schema.non_breaking')"
                    style="width: 100%"
                  />
                </OverrideRow>
              </a-form-item>
              <a-form-item :label="withTip($t('条件兼容变更'), $t('字段重命名、默认值变化等需要确认的变更。'))">
                <OverrideRow
                  :show-toggle="Boolean(datasourceId)"
                  :overridden="isOverridden('schema.conditional')"
                  :follow-text="projectValueText('schema.conditional')"
                  @toggle="checked => toggleOverride('schema.conditional', checked)"
                >
                  <a-select
                    v-model:value="form.schema.conditional"
                    :options="actionOptions"
                    :disabled="datasourceId && !isOverridden('schema.conditional')"
                    style="width: 100%"
                  />
                </OverrideRow>
              </a-form-item>
              <a-form-item :label="withTip($t('破坏性变更'), $t('删除表/字段、修改主键、字段类型变化等会影响既有数据的变化。'))">
                <OverrideRow
                  :show-toggle="Boolean(datasourceId)"
                  :overridden="isOverridden('schema.breaking')"
                  :follow-text="projectValueText('schema.breaking')"
                  @toggle="checked => toggleOverride('schema.breaking', checked)"
                >
                  <a-select
                    v-model:value="form.schema.breaking"
                    :options="actionOptions"
                    :disabled="datasourceId && !isOverridden('schema.breaking')"
                    style="width: 100%"
                  />
                </OverrideRow>
              </a-form-item>
              <a-form-item :label="withTip($t('未知变更'), $t('无法自动判定影响的变化，建议阻断并等待人工判断。'))">
                <OverrideRow
                  :show-toggle="Boolean(datasourceId)"
                  :overridden="isOverridden('schema.unknown')"
                  :follow-text="projectValueText('schema.unknown')"
                  @toggle="checked => toggleOverride('schema.unknown', checked)"
                >
                  <a-select
                    v-model:value="form.schema.unknown"
                    :options="actionOptions"
                    :disabled="datasourceId && !isOverridden('schema.unknown')"
                    style="width: 100%"
                  />
                </OverrideRow>
              </a-form-item>
            </div>
          </a-form>
        </div>
      </a-tab-pane>

      <a-tab-pane key="data" :tab="$t('数据变更监测')">
        <div class="policy-tab-body">
          <!-- 能力说明：本数据来源支持哪些变更监测（事实源=后端连接器能力块） -->
          <div
            v-if="datasourceId && capabilitySummaryRows.length"
            class="policy-capability-panel"
          >
            <div class="policy-capability-head">
              <strong>{{ $t('\u007b0\u007d 支持的变更监测', [connectorMeta?.label || connectorMeta?.name || datasourceType]) }}</strong>
              <span>{{ $t('按连接器能力，非本页可配置项') }}</span>
            </div>
            <ul class="policy-capability-list">
              <li
                v-for="row in capabilitySummaryRows"
                :key="row.key"
                :class="`is-${row.tone}`"
              >
                <span class="policy-capability-label">{{ row.label }}</span>
                <span class="policy-capability-value">{{ row.value }}</span>
              </li>
            </ul>
          </div>
          <template v-if="datasourceId && isApiDatasource">
            <a-alert
              type="info"
              show-icon
              :message="$t('API 数据来源的数据变更监测')"
              :description="$t('API 接口数据来源使用「定时增量同步策略」：系统按 Cron 计划读取增量窗口，能力认证通过后写入 Checkpoint，并生成发布批次同步到目标系统。请打开下方策略进行配置。')"
            />
            <div class="api-sync-policy-entry">
              <a-button type="primary" ghost block @click="emit('open-api-sync-policy')"> {{ $t('打开 API 增量同步策略') }} </a-button>
            </div>
          </template>
          <template v-else-if="datasourceId && !isRelationalDatasource">
            <a-alert
              type="info"
              show-icon
              :message="nonRelationalNotice.message"
              :description="nonRelationalNotice.description"
            />
          </template>
          <template v-else>
            <a-alert
              v-if="datasourceId && isRelationalDatasource"
              :type="capabilityReport.certified ? 'success' : 'warning'"
              show-icon
              :message="capabilityReport.certified ? (capabilityReport.native_cdc ? $t('原生 CDC 能力已认证') : $t('游标增量能力已认证')) : (nativeModeActive ? (nativeCdcSupported ? $t('原生 CDC 能力尚未认证') : $t('当前数据来源类型不支持原生 CDC')) : $t('游标增量能力尚未认证'))"
              :description="capabilityReport.certified_at
                ? $t('最近认证：') + capabilityReport.certified_at + (capabilityReport.native_cdc ? $t('（{0}）', [nativeCdcDescription]) : $t('（按水位字段轮询）'))
                : (nativeModeActive
                  ? (nativeCdcSupported
                    ? $t('配置监测表和稳定身份字段后执行能力认证，平台会探测数据库是否开启 binlog/逻辑复制。')
                    : $t('当前数据来源类型未实现原生 CDC，认证无法通过；请把「数据变更模式」改为「游标轮询」（按水位字段）。目前支持原生 CDC 的只有 \u007b0\u007d。', [nativeCdcConnectorsLabel(changeMonitoring)]))
                  : $t('配置监测表、水位字段和稳定身份字段后执行能力认证。'))"
            />
            <a-alert
              v-if="capabilityReport.certified && capabilityReport.native_cdc && replicaIdentityWarning"
              type="warning"
              show-icon
              :message="$t('部分监测表未设置 REPLICA IDENTITY FULL')"
              :description="$t('以下表将无法捕获 UPDATE 的前镜像与 DELETE 的非主键列：\u0027 + replicaIdentityWarning.tables.join(\u0027、\u0027) + \u0027。建议在源库执行 ALTER TABLE ... REPLICA IDENTITY FULL。')"
            />
            <p class="policy-tab-hint">{{ $t('监测数据行的') }}<strong>{{ $t('新增、修改与删除') }}</strong>{{ $t('，是增量同步和 CDC 发布的数据来源。') }}</p>
            <a-alert
              type="info"
              show-icon
              class="policy-concept-alert"
              :message="$t('本页管「数据行」的增删改（增量数据）')"
              :description="$t('和「结构变更响应」里的表结构变化（加字段、删字段、改类型）是两回事。这里用「水位字段」（如 updated_at）判断哪些行是新增或修改的，用「稳定身份字段」（如主键）跨批次识别同一行。要处理「加字段」请到「结构变更响应」TAB 配置。')"
            />
            <a-form layout="vertical">
              <h4 class="policy-section-title">{{ $t('监测方式') }}</h4>
              <div class="source-change-policy-grid">
                <a-form-item
                  :label="withTip($t('数据变更模式'), $t('不监测：完全关闭；游标轮询：按水位字段定期查询；CDC：订阅数据库变更日志（需认证）；轮询+CDC：轮询为主、CDC 兜底。'))"
                >
                  <OverrideRow
                    :show-toggle="Boolean(datasourceId)"
                    :overridden="isOverridden('data.mode')"
                    :follow-text="projectValueText('data.mode')"
                    @toggle="checked => toggleOverride('data.mode', checked)"
                  >
                    <div class="mode-select-row">
                      <a-select
                        v-model:value="form.data.mode"
                        :options="dataModeOptions"
                        :disabled="datasourceId && !isOverridden('data.mode')"
                        style="width: 100%"
                      />
                      <a-tooltip
                        v-if="dataModeExplain"
                        placement="topRight"
                      >
                        <template #title>
                          <span class="mode-tip-title">{{ dataModeExplain.title }}</span>
                          <p class="mode-tip-text">{{ dataModeExplain.text }}</p>
                        </template>
                        <QuestionCircleOutlined class="mode-select-help-icon" />
                      </a-tooltip>
                    </div>
                  </OverrideRow>
                </a-form-item>
                <a-form-item
                  class="field-span-12"
                  :label="withTip($t('监测表'), $t('先选择一张表，水位字段和稳定身份字段会按该表的字段列出，便于直接挑选。'))"
                >
                  <a-select
                    v-model:value="selectedTable"
                    show-search
                    allow-clear
                    :loading="schemaFieldsLoading"
                    :options="tableOptions"
                    :placeholder="$t('选择表后从该表字段中挑选')"
                    style="width: 100%"
                  />
                </a-form-item>
                <a-form-item
                  :label="withTip($t('水位字段'), $t('判断“哪些行是新的”的游标字段（如 updated_at），只用于轮询/CDC 模式。数据来源级策略可直接从字段列表中选择。'))"
                >
                  <OverrideRow
                    :show-toggle="Boolean(datasourceId)"
                    :overridden="isOverridden('data.watermark_field')"
                    :follow-text="projectValueText('data.watermark_field')"
                    @toggle="checked => toggleOverride('data.watermark_field', checked)"
                  >
                    <a-select
                      v-if="datasourceId && isRelationalDatasource"
                      v-model:value="form.data.watermark_field"
                      show-search
                      allow-clear
                      :loading="schemaFieldsLoading"
                      :options="monitorFieldOptions"
                      :placeholder="$t('选择时间字段，例如 updated_at')"
                      :disabled="datasourceId && !isOverridden('data.watermark_field')"
                      style="width: 100%"
                    />
                    <a-select
                      v-else
                      v-model:value="form.data.watermark_field"
                      mode="combobox"
                      show-search
                      allow-clear
                      :options="monitorFieldOptions"
                      :placeholder="$t('例如：updated_at')"
                      :disabled="datasourceId && !isOverridden('data.watermark_field')"
                      style="width: 100%"
                    />
                  </OverrideRow>
                </a-form-item>
                <a-form-item
                  class="field-span-12"
                  :label="withTip($t('稳定身份字段'), $t('跨批次识别同一行记录的字段组合（如主键），用于去重和增量对齐。数据来源级策略可直接从字段列表多选。'))"
                >
                  <OverrideRow
                    :show-toggle="Boolean(datasourceId)"
                    :overridden="isOverridden('data.stable_key_fields')"
                    :follow-text="projectValueText('data.stable_key_fields')"
                    @toggle="checked => toggleOverride('data.stable_key_fields', checked)"
                  >
                    <a-select
                      v-if="datasourceId && isRelationalDatasource"
                      v-model:value="form.data.stable_key_fields"
                      mode="multiple"
                      show-search
                      allow-clear
                      :loading="schemaFieldsLoading"
                      :options="monitorFieldOptions"
                      :placeholder="$t('选择主键/身份字段')"
                      :disabled="datasourceId && !isOverridden('data.stable_key_fields')"
                      style="width: 100%"
                    />
                    <a-select
                      v-else
                      v-model:value="form.data.stable_key_fields"
                      mode="tags"
                      :options="monitorFieldOptions"
                      :placeholder="$t('输入字段名后回车')"
                      :disabled="datasourceId && !isOverridden('data.stable_key_fields')"
                      style="width: 100%"
                    />
                  </OverrideRow>
                </a-form-item>
              </div>

              <h4 class="policy-section-title">{{ $t('轮询节奏') }}</h4>
              <div class="source-change-policy-grid">
                <a-form-item :label="withTip($t('轮询频率'), $t('多久查询一次新数据；与定时任务模块一致的友好设置。'))">
                  <OverrideRow
                    :show-toggle="Boolean(datasourceId)"
                    :overridden="isOverridden('data.poll_interval_seconds')"
                    :follow-text="projectValueText('data.poll_interval_seconds')"
                    @toggle="checked => toggleOverride('data.poll_interval_seconds', checked)"
                  >
                    <a-select
                      v-model:value="pollIntervalSeconds"
                      :options="frequencyOptionsWithCustom(form.data.poll_interval_seconds)"
                      :disabled="datasourceId && !isOverridden('data.poll_interval_seconds')"
                      style="width: 100%"
                    />
                  </OverrideRow>
                </a-form-item>
                <a-form-item :label="withTip($t('重叠窗口（秒）'), $t('每次查询往前多取的时间，避免边界时刻的数据被漏掉。'))">
                  <OverrideRow
                    :show-toggle="Boolean(datasourceId)"
                    :overridden="isOverridden('data.overlap_seconds')"
                    :follow-text="projectValueText('data.overlap_seconds')"
                    @toggle="checked => toggleOverride('data.overlap_seconds', checked)"
                  >
                    <a-input-number
                      v-model:value="form.data.overlap_seconds"
                      :min="0"
                      :max="86400"
                      :disabled="datasourceId && !isOverridden('data.overlap_seconds')"
                      style="width: 100%"
                    />
                  </OverrideRow>
                </a-form-item>
                <a-form-item :label="withTip($t('安全延迟（秒）'), $t('数据产生多久后才纳入监测，给事务提交和最终一致留出时间。'))">
                  <OverrideRow
                    :show-toggle="Boolean(datasourceId)"
                    :overridden="isOverridden('data.safety_delay_seconds')"
                    :follow-text="projectValueText('data.safety_delay_seconds')"
                    @toggle="checked => toggleOverride('data.safety_delay_seconds', checked)"
                  >
                    <a-input-number
                      v-model:value="form.data.safety_delay_seconds"
                      :min="0"
                      :max="86400"
                      :disabled="datasourceId && !isOverridden('data.safety_delay_seconds')"
                      style="width: 100%"
                    />
                  </OverrideRow>
                </a-form-item>
              </div>

              <h4 class="policy-section-title">{{ $t('确认方式') }}</h4>
              <div class="source-change-policy-grid">
                <a-form-item
                  class="field-span-12"
                  :label="withTip($t('自动应用数据变更批次'), $t('开启后，检测到的数据变更批次会自动批准（跳过人工确认），配合「下游同步策略」的“按计划”触发即可全自动同步；关闭则每个批次都需在变更中心人工确认后再同步。'))"
                >
                  <OverrideRow
                    :show-toggle="Boolean(datasourceId)"
                    :overridden="isOverridden('data.auto_approve')"
                    :follow-text="projectValueText('data.auto_approve')"
                    @toggle="checked => toggleOverride('data.auto_approve', checked)"
                  >
                    <a-switch
                      v-model:checked="form.data.auto_approve"
                      :disabled="datasourceId && !isOverridden('data.auto_approve')"
                    />
                  </OverrideRow>
                </a-form-item>
              </div>

              <h4 class="policy-section-title">{{ $t('删除保护') }}</h4>
              <a-alert
                v-if="datasourceId && isRelationalDatasource && !changeMonitoring.deleteEvents"
                type="warning"
                show-icon
                class="policy-concept-alert"
                :message="$t('当前数据来源不具备删除事件能力')"
                :description="$t('\u007b0\u007d 未实现原生 CDC，删除只能靠全量同步/对账发现（游标轮询认证固定 delete_events=false）；这里的删除策略只在数据来源能上报删除事件时生效，不会因为配置了「墓碑/软删除」就凭空捕获删除。', [connectorMeta?.label || datasourceType || $t('当前类型')])"
              />
              <div class="source-change-policy-grid">
                <a-form-item
                  :label="withTip($t('删除处理'), $t('阻断：不允许删除同步；待确认：生成提案人工决定；墓碑/软删除：只标记不物理删除；自动应用：直接应用；忽略：不监测删除。'))"
                >
                  <OverrideRow
                    :show-toggle="Boolean(datasourceId)"
                    :overridden="isOverridden('data.delete_mode')"
                    :follow-text="projectValueText('data.delete_mode')"
                    @toggle="checked => toggleOverride('data.delete_mode', checked)"
                  >
                    <a-select
                      v-model:value="form.data.delete_mode"
                      :options="deleteModeOptions"
                      :disabled="datasourceId && !isOverridden('data.delete_mode')"
                      style="width: 100%"
                    />
                  </OverrideRow>
                </a-form-item>
                <a-form-item :label="withTip($t('删除确认次数'), $t('连续多少轮观察到删除才认定，防止瞬时抖动误报。'))">
                  <OverrideRow
                    :show-toggle="Boolean(datasourceId)"
                    :overridden="isOverridden('data.delete_confirmations')"
                    :follow-text="projectValueText('data.delete_confirmations')"
                    @toggle="checked => toggleOverride('data.delete_confirmations', checked)"
                  >
                    <a-input-number
                      v-model:value="form.data.delete_confirmations"
                      :min="1"
                      :max="20"
                      :disabled="datasourceId && !isOverridden('data.delete_confirmations')"
                      style="width: 100%"
                    />
                  </OverrideRow>
                </a-form-item>
                <a-form-item :label="withTip($t('单次删除上限'), $t('单轮删除行数超过该值时阻断，防止误删风暴。'))">
                  <OverrideRow
                    :show-toggle="Boolean(datasourceId)"
                    :overridden="isOverridden('data.delete_max_count')"
                    :follow-text="projectValueText('data.delete_max_count')"
                    @toggle="checked => toggleOverride('data.delete_max_count', checked)"
                  >
                    <a-input-number
                      v-model:value="form.data.delete_max_count"
                      :min="0"
                      :max="1000000"
                      :disabled="datasourceId && !isOverridden('data.delete_max_count')"
                      style="width: 100%"
                    />
                  </OverrideRow>
                </a-form-item>
                <a-form-item :label="withTip($t('删除比例上限（%）'), $t('单轮删除行数占表行数的比例超过该值时阻断。'))">
                  <OverrideRow
                    :show-toggle="Boolean(datasourceId)"
                    :overridden="isOverridden('data.delete_max_ratio')"
                    :follow-text="projectValueText('data.delete_max_ratio')"
                    @toggle="checked => toggleOverride('data.delete_max_ratio', checked)"
                  >
                    <a-input-number
                      v-model:value="form.data.delete_max_ratio"
                      :min="0"
                      :max="100"
                      :disabled="datasourceId && !isOverridden('data.delete_max_ratio')"
                      style="width: 100%"
                    />
                  </OverrideRow>
                </a-form-item>
              </div>

              <h4 class="policy-section-title policy-section-title--with-tip"> {{ $t('身份盘点') }} <a-tooltip :title="$t('身份盘点：定期枚举源表的稳定身份（主键/身份字段）集合，用于增量对齐与删除对账；下面两个参数控制单次盘点的规模。')">
                  <QuestionCircleOutlined class="policy-section-help-icon" />
                </a-tooltip>
              </h4>
              <div class="source-change-policy-grid">
                <a-form-item :label="withTip($t('身份盘点页大小'), $t('盘点源表稳定身份时的分页大小；调大更快但占用更多内存。'))">
                  <OverrideRow
                    :show-toggle="Boolean(datasourceId)"
                    :overridden="isOverridden('data.inventory')"
                    :follow-text="projectValueText('data.inventory')"
                    @toggle="checked => toggleOverride('data.inventory', checked)"
                  >
                    <a-input-number
                      v-model:value="form.data.inventory_page_size"
                      :min="1"
                      :max="100000"
                      :disabled="datasourceId && !isOverridden('data.inventory')"
                      style="width: 100%"
                    />
                  </OverrideRow>
                </a-form-item>
                <a-form-item :label="withTip($t('身份盘点最大行数'), $t('单次盘点最多扫描多少行，超出部分分批进行。'))">
                  <OverrideRow
                    :show-toggle="Boolean(datasourceId)"
                    :overridden="isOverridden('data.inventory')"
                    :follow-text="projectValueText('data.inventory')"
                    @toggle="checked => toggleOverride('data.inventory', checked)"
                  >
                    <a-input-number
                      v-model:value="form.data.inventory_max_rows"
                      :min="1"
                      :max="10000000"
                      :disabled="datasourceId && !isOverridden('data.inventory')"
                      style="width: 100%"
                    />
                  </OverrideRow>
                </a-form-item>
              </div>
            </a-form>
          </template>
        </div>
      </a-tab-pane>

      <a-tab-pane v-if="!datasourceId" key="sync" :tab="$t('下游同步策略')">
        <div class="policy-tab-body">
          <p class="policy-tab-hint">{{ $t('变更确认后，如何把数据') }}<strong>{{ $t('发布到 M3、SmartQA 等目标系统') }}</strong>。</p>
          <a-alert
            class="sync-layering-hint"
            type="info"
            show-icon
            :message="$t('策略层级 · 正在编辑项目级默认同步策略')"
            :description="$t('这里是项目级默认同步策略（所有目标系统的基线）。每个目标系统都可以在“数据同步”模块单独配置覆盖策略：通常只需配置与项目默认不同的收紧项，其余字段自动跟随项目策略；目标级策略只能比项目策略更严格（例如阻断删除、降低并发），不能放宽。保存和发布时都会自动校验。')"
          />
          <a-alert
            type="info"
            show-icon
            class="policy-concept-alert"
            :message="$t('变更如何落到目标系统（M3 / SmartQA）')"
            :description="$t('行数据变化按「同步模式」发布：仅增量只发变化行；全量+增量首次全量、之后增量；仅全量每次全量重建。加字段等结构变化会在发布时由目标端自动补列（M3 执行 alter class add column），但已有行的新字段不会自动回填，只有之后写入的行才带新值。')"
          />
          <a-form layout="vertical">
            <h4 class="policy-section-title">{{ $t('触发与调度') }}</h4>
            <div class="source-change-policy-grid">
              <a-form-item :label="withTip($t('启用变更后的下游同步'), $t('关闭后监测照常，但不会自动生成发布批次。'))">
                <a-switch v-model:checked="syncForm.enabled" />
              </a-form-item>
              <a-form-item
                :label="withTip($t('同步触发方式'), $t('手工：由人发起发布；变更确认后：变更提案被确认时自动创建发布批次；按计划：按调度间隔自动生成。'))"
              >
                <a-select v-model:value="syncForm.trigger" :options="syncTriggerOptions" />
              </a-form-item>
              <a-form-item
                v-if="syncForm.trigger === 'scheduled'"
                :label="withTip($t('同步调度频率'), $t('触发方式为“按计划”时的生成频率；与定时任务模块一致的友好设置。'))"
              >
                <a-select
                  v-model:value="syncScheduleInterval"
                  :options="frequencyOptionsWithCustom(syncForm.schedule_interval_seconds)"
                />
              </a-form-item>
              <a-form-item
                v-if="syncForm.trigger === 'scheduled'"
                class="field-span-12"
                :label="withTip($t('排期执行'), $t('“按计划”触发时，展示下一次自动派发时间；可立即派发一次已批准的变更。'))"
              >
                <div class="sync-schedule-run-row">
                  <span class="sync-schedule-next">{{ $t('下次执行：\u007b0\u007d', [syncNextRunText]) }}</span>
                  <a-button
                    size="small"
                    :loading="syncRunning"
                    :disabled="!syncForm.enabled"
                    @click="runSyncNow"
                  >{{ $t('立即执行一次') }}</a-button>
                </div>
              </a-form-item>
              <a-form-item :label="withTip($t('每轮最多发布批次'), $t('单轮最多生成多少个发布批次，防止积压一次性倾倒。'))">
                <a-input-number v-model:value="syncForm.max_batches_per_run" :min="1" :max="1000" style="width: 100%" />
              </a-form-item>
            </div>

            <h4 class="policy-section-title">{{ $t('同步内容') }}</h4>
            <div class="source-change-policy-grid">
              <a-form-item
                :label="withTip($t('同步模式'), $t('决定每次发布哪些数据：仅增量只发变化行；全量+增量首次全量、之后增量；仅全量每次全量重建。'))"
              >
                <div class="mode-select-row">
                  <a-select v-model:value="syncForm.mode" :options="syncModeOptions" style="width: 100%" />
                  <a-tooltip v-if="syncModeExplain" placement="topRight">
                    <template #title>
                      <span class="mode-tip-title">{{ syncModeExplain.title }}</span>
                      <p class="mode-tip-text">{{ syncModeExplain.text }}</p>
                    </template>
                    <QuestionCircleOutlined class="mode-select-help-icon" />
                  </a-tooltip>
                </div>
              </a-form-item>
              <a-form-item class="field-span-12" :label="withTip($t('目标范围'), $t('只同步到这些目标系统；留空表示全部已启用目标。逗号分隔。'))">
                <a-input v-model:value="syncTargetKeysText" :placeholder="$t('留空表示全部已启用目标')" />
              </a-form-item>
              <a-form-item :label="withTip($t('批次大小'), $t('每个发布批次包含的最大行数。'))">
                <a-input-number v-model:value="syncForm.batch_size" :min="1" :max="100000" style="width: 100%" />
              </a-form-item>
              <a-form-item :label="withTip($t('最大并发目标数'), $t('同时写入的目标系统数量；调大更快但更吃连接。'))">
                <a-input-number v-model:value="syncForm.max_parallelism" :min="1" :max="32" style="width: 100%" />
              </a-form-item>
            </div>

            <h4 class="policy-section-title">{{ $t('写入与删除') }}</h4>
            <div class="source-change-policy-grid">
              <a-form-item :label="withTip($t('写入方式'), $t('追加：只插入新行；幂等更新：按稳定身份更新或插入；合并：按映射规则合并写。'))">
                <div class="mode-select-row">
                  <a-select v-model:value="syncForm.write_mode" :options="syncWriteModeOptions" style="width: 100%" />
                  <a-tooltip v-if="syncWriteModeExplain" placement="topRight">
                    <template #title>
                      <span class="mode-tip-title">{{ syncWriteModeExplain.title }}</span>
                      <p class="mode-tip-text">{{ syncWriteModeExplain.text }}</p>
                    </template>
                    <QuestionCircleOutlined class="mode-select-help-icon" />
                  </a-tooltip>
                </div>
              </a-form-item>
              <a-form-item :label="withTip($t('删除同步策略'), $t('阻断删除：目标不执行删除；软删除：目标标记为已删除；墓碑：写入删除标记记录。'))">
                <div class="mode-select-row">
                  <a-select v-model:value="syncForm.delete_mode" :options="syncDeleteModeOptions" style="width: 100%" />
                  <a-tooltip v-if="syncDeleteModeExplain" placement="topRight">
                    <template #title>
                      <span class="mode-tip-title">{{ syncDeleteModeExplain.title }}</span>
                      <p class="mode-tip-text">{{ syncDeleteModeExplain.text }}</p>
                    </template>
                    <QuestionCircleOutlined class="mode-select-help-icon" />
                  </a-tooltip>
                </div>
              </a-form-item>
              <a-form-item
                :label="withTip($t('DDL 策略'), $t('阻断：结构变化需人工处理；人工复核：生成 DDL 提案待确认；自动：目标支持时直接执行；仅生成：只产出 DDL 脚本。'))"
              >
                <div class="mode-select-row">
                  <a-select v-model:value="syncForm.ddl_mode" :options="syncDdlModeOptions" style="width: 100%" />
                  <a-tooltip v-if="syncDdlModeExplain" placement="topRight">
                    <template #title>
                      <span class="mode-tip-title">{{ syncDdlModeExplain.title }}</span>
                      <p class="mode-tip-text">{{ syncDdlModeExplain.text }}</p>
                    </template>
                    <QuestionCircleOutlined class="mode-select-help-icon" />
                  </a-tooltip>
                </div>
              </a-form-item>
            </div>

            <h4 class="policy-section-title">{{ $t('稳定性与失败处理') }}</h4>
            <div class="source-change-policy-grid">
              <a-form-item :label="withTip($t('失败重试次数'), $t('单批次失败后最多自动重试几次。'))">
                <a-input-number v-model:value="syncForm.retry.max_attempts" :min="1" :max="10" style="width: 100%" />
              </a-form-item>
              <a-form-item :label="withTip($t('重试退避（秒）'), $t('每次重试之间的等待时间，避免连续冲击目标系统。'))">
                <a-input-number v-model:value="syncForm.retry.backoff_seconds" :min="0" :max="3600" style="width: 100%" />
              </a-form-item>
              <a-form-item :label="withTip($t('来源过期处理'), $t('源表或数据来源被删除/重建后如何处理：阻断或人工复核。'))">
                <a-select v-model:value="syncForm.stale_source_behavior" :options="staleBehaviorOptions" />
              </a-form-item>
              <a-form-item :label="withTip($t('映射过期处理'), $t('映射目标失效时如何处理：阻断或人工复核。'))">
                <a-select v-model:value="syncForm.stale_mapping_behavior" :options="staleBehaviorOptions" />
              </a-form-item>
              <a-form-item :label="withTip($t('部分失败处理'), $t('暂停并复核：立即停止等待处理；按策略重试：按上方重试参数自动重试。'))">
                <a-select v-model:value="syncForm.partial_failure" :options="partialFailureOptions" />
              </a-form-item>
            </div>

            <a-form-item :label="withTip($t('要求发布校验'), $t('每次发布前强制通过校验门禁；建议保持开启。'))">
              <a-switch v-model:checked="syncForm.require_release_validation" />
            </a-form-item>

            <a-alert
              type="info"
              show-icon
              class="policy-concept-alert"
              :message="$t('ONN/M3 目标的增量支持范围（增删改不对称）')"
            >
              <template #description>
                <p class="m3-matrix-hint">{{ $t('ONN/M3 是图数据库：对象即类、关系即边。平台对其增删改的支持不对称，配置上方删除/DDL 策略前请先了解：') }}</p>
                <table class="m3-matrix-table">
                  <thead><tr><th>{{ $t('维度') }}</th><th>{{ $t('新增') }}</th><th>{{ $t('修改') }}</th><th>{{ $t('删除') }}</th></tr></thead>
                  <tbody>
                    <tr><td>{{ $t('对象（类结构）') }}</td><td class="ok">{{ $t('✅ 建类 / 加字段') }}</td><td class="warn">{{ $t('⚠️ 仅加字段；改类型需换命名空间') }}</td><td class="ok">{{ $t('✅ 删类 / 删字段（先清空类数据）') }}</td></tr>
                    <tr><td>{{ $t('对象数据（实例）') }}</td><td class="ok">{{ $t('✅ 写入') }}</td><td class="ok">{{ $t('✅ 按主键覆盖') }}</td><td class="ok">{{ $t('✅ 按主键删除') }}</td></tr>
                    <tr><td>{{ $t('关系（类型）') }}</td><td class="ok">{{ $t('✅ 建关系类型') }}</td><td class="no">{{ $t('❌ 不支持') }}</td><td class="ok">{{ $t('✅ 删关系类型（仅删定义）') }}</td></tr>
                    <tr><td>{{ $t('关系数据') }}</td><td class="ok">{{ $t('✅ 生成关系数据') }}</td><td class="no">{{ $t('❌ 不支持') }}</td><td class="warn">{{ $t('⚠️ 不能单独删关系数据，删两端的对象时一起消失') }}</td></tr>
                  </tbody>
                </table>
                <p class="m3-matrix-note">{{ $t('说明：① 数据来源「新增字段」发布时平台会自动') }} <code>alter class … add column</code> {{ $t('给已有类补列，无需删类重建；② 「修改字段类型 / 字段重命名 / 修改或删除关系」M3 不支持——修改字段类型会被结构发布预检阻断（需换命名空间），字段重命名不可靠（rename 后写入引用旧名报错）；③ 「删除字段」与「删除类」均支持（') }}<code>alter class drop column</code> {{ $t('/ 先清空数据再') }} <code>drop class</code>{{ $t('），属破坏性结构变更，请在结构发布预览中确认；④ 删关系类型用') }} <code>drop edge type</code> {{ $t('只移除类型定义，已生成的关系数据仍保留在两端的对象上，重建同名类型后原来的关系数据会重新可见；⑤ 关系数据 M3 没有单独的删除语句（只能删类型定义），删除两端的对象时关系数据会一起消失，无法「只删关系数据、不删对象」；⑥ 对象数据删除按主键执行（') }}<code>delete from … where id</code>{{ $t('），M3 无墓碑语义，删除同步策略可选「阻断删除」或「软删除（真删）」，「墓碑」会因目标能力不足被拒绝。') }}</p>
              </template>
            </a-alert>
          </a-form>
        </div>
      </a-tab-pane>
    </a-tabs>

    <a-alert v-if="error" type="error" show-icon :message="error" />
    <template #footer>
      <a-button v-if="!datasourceId" :loading="syncSaving" @click="saveSyncPolicy">{{ $t('保存下游同步策略') }}</a-button>
      <a-button
        v-if="datasourceId && isRelationalDatasource"
        :loading="capabilityLoading"
        :disabled="!form.observation.include_tables?.length || !form.data.stable_key_fields?.length || (!nativeModeActive && !form.data.watermark_field)"
        @click="certifyCapabilities"
      >{{ nativeModeActive ? $t('认证原生 CDC') : $t('认证增量能力') }}</a-button>
      <a-button :loading="loading" @click="save">{{ $t('保存策略（监测）') }}</a-button>
      <a-button type="primary" :loading="scanning" @click="scan">{{ $t('立即扫描') }}</a-button>
    </template>
  </a-drawer>
</template>

<script setup>
import { computed, defineComponent, h, reactive, ref, watch } from 'vue'
import { Checkbox, message } from 'ant-design-vue'
import { QuestionCircleOutlined } from '@ant-design/icons-vue'
import api from '@/api'
import { isRelationalDatasourceType, normalizeDatasourceType } from './workbenchConfig.js'
import {
  changeMonitoringSummaryRows,
  dataModeOptionsFor,
  nativeCdcConnectorsLabel,
  nativeCdcMechanismLabel,
  nonRelationalMonitoringNotice,
  normalizeChangeMonitoring,
  schemaDriftDetectionHint,
  unsupportedDataModeOption,
} from '@/utils/changeMonitoringCapability.js'
import FriendlyScheduleEditor from '@/components/scheduling/FriendlyScheduleEditor.vue'
import {
  cronToScheduleModel,
  frequencyOptionsWithCustom,
  scheduleModelToCron,
  scheduleSummary,
} from '@/components/scheduling/scheduleCron.js'
import { t } from '@/i18n'

const OverrideRow = defineComponent({
  props: {
    showToggle: { type: Boolean, default: false },
    overridden: { type: Boolean, default: false },
    followText: { type: String, default: '' },
  },
  emits: ['toggle'],
  setup(props, { slots, emit }) {
    return () => h('div', { class: 'override-control-row' }, [
      props.showToggle
        ? h(Checkbox, {
            checked: props.overridden,
            class: 'override-toggle',
            onChange: event => emit('toggle', Boolean(event.target.checked)),
          }, () => t('覆盖'))
        : null,
      h('div', { class: 'override-control-main' }, [slots.default?.()]),
      props.showToggle && !props.overridden
        ? h('span', { class: 'override-follow-note' }, t('跟随项目（{0}）', [props.followText]))
        : null,
    ])
  },
})

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: Number, default: 0 },
  datasourceId: { type: Number, default: 0 },
  datasourceName: { type: String, default: '' },
  datasourceType: { type: String, default: '' },
  connectors: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:open', 'saved', 'scan', 'open-api-sync-policy'])
const activeTab = ref('scope')
const loading = ref(false)
const scanning = ref(false)
const error = ref('')
const revision = ref('')
const syncRevision = ref('')
const syncSaving = ref(false)
const syncRunning = ref(false)
const syncNextRunAt = ref('')
const capabilityLoading = ref(false)
const capabilityReport = ref({})
const schemaFieldsLoading = ref(false)
const schemaFieldOptions = ref([])
const tableOptions = ref([])
const tableColumnsMap = ref({})
const selectedTable = ref('')
const isRelationalDatasource = computed(() => (
  ['mysql', 'polardb', 'postgresql', 'oracle', 'sqlserver', 'dm'].includes(String(props.datasourceType || '').toLowerCase())
))
const isApiDatasource = computed(() => (
  ['http_api', 'api_source'].includes(String(props.datasourceType || '').toLowerCase())
))
// 变更监测能力：事实源是后端连接器能力块（父组件把连接器矩阵传进来），
// 不再按类型硬编码「谁支持原生 CDC / 谁能做删除检测」。
const connectorMeta = computed(() => (
  (props.connectors || []).find(item => (
    normalizeDatasourceType(item.type) === normalizeDatasourceType(props.datasourceType)
  )) || null
))
const changeMonitoring = computed(() => normalizeChangeMonitoring(connectorMeta.value?.change_monitoring))
const monitoringCategory = computed(() => String(connectorMeta.value?.category || '').toLowerCase())
const capabilitySummaryRows = computed(() => (
  connectorMeta.value
    ? changeMonitoringSummaryRows(connectorMeta.value.change_monitoring, { category: monitoringCategory.value })
    : []
))
// 结构变更（DDL）探测方式说明：按能力块说明本类型实际用什么机制发现结构变化。
const ddlDetectionHint = computed(() => schemaDriftDetectionHint(
  connectorMeta.value?.change_monitoring,
  { datasourceId: props.datasourceId },
))
// 原生 CDC 认证通过后，按能力块说明订阅的是哪种变更日志。
const nativeCdcDescription = computed(() => nativeCdcMechanismLabel(changeMonitoring.value.nativeCdcMechanism))
const nativeCdcSupported = computed(() => changeMonitoring.value.dataModes.includes('native_cdc'))
const nonRelationalNotice = computed(() => nonRelationalMonitoringNotice(
  connectorMeta.value?.change_monitoring,
  { category: monitoringCategory.value },
))
// 水位/稳定身份字段候选：选中监测表后按该表字段过滤；未选表时按全部表分组展示
const monitorFieldOptions = computed(() => {
  const table = String(selectedTable.value || '').trim()
  if (table && Array.isArray(tableColumnsMap.value[table])) {
    return tableColumnsMap.value[table]
  }
  return schemaFieldOptions.value
})

function withTip(text, tip) {
  return h('span', { class: 'policy-field-label' }, [
    h('span', text),
    h('a-tooltip', { title: tip, placement: 'top' }, {
      default: () => h(QuestionCircleOutlined, { class: 'policy-field-help-icon' }),
    }),
  ])
}

const OVERRIDE_PATH_GROUPS = {
  enabled: [['enabled']],
  'observation.mode': [['observation', 'mode']],
  'observation.schedule': [['observation', 'cron'], ['observation', 'interval_seconds'], ['observation', 'timezone']],
  'observation.max_changes_per_run': [['observation', 'max_changes_per_run']],
  'observation.include_tables': [['observation', 'include_tables']],
  'observation.exclude_tables': [['observation', 'exclude_tables']],
  'observation.columns': [['observation', 'include_columns'], ['observation', 'exclude_columns']],
  'schema.enabled': [['schema', 'enabled']],
  'schema.change_types': [['schema', 'change_types']],
  'schema.non_breaking': [['schema', 'non_breaking']],
  'schema.conditional': [['schema', 'conditional']],
  'schema.breaking': [['schema', 'breaking']],
  'schema.unknown': [['schema', 'unknown']],
  'data.mode': [['data', 'mode']],
  'data.watermark_field': [['data', 'watermark_field']],
  'data.stable_key_fields': [['data', 'stable_key_fields']],
  'data.poll_interval_seconds': [['data', 'poll_interval_seconds']],
  'data.overlap_seconds': [['data', 'overlap_seconds']],
  'data.safety_delay_seconds': [['data', 'safety_delay_seconds']],
  'data.delete_mode': [['data', 'delete_mode']],
  'data.auto_approve': [['data', 'auto_approve']],
  'data.delete_confirmations': [['data', 'delete_confirmations']],
  'data.delete_max_count': [['data', 'delete_max_count']],
  'data.delete_max_ratio': [['data', 'delete_max_ratio']],
  'data.inventory': [['data', 'inventory_page_size'], ['data', 'inventory_max_rows']],
  'notification.channels': [['notification', 'channels']],
  'notification.only_high_risk': [['notification', 'only_high_risk']],
}

const overridePaths = ref(new Set())
const projectPolicyValue = ref({})

function getByPath(root, paths) {
  let current = root
  for (const part of paths) {
    if (!current || typeof current !== 'object') return undefined
    current = current[part]
  }
  return current
}

function setByPath(root, paths, value) {
  let current = root
  for (let index = 0; index < paths.length - 1; index += 1) {
    const part = paths[index]
    if (!current[part] || typeof current[part] !== 'object') current[part] = {}
    current = current[part]
  }
  current[paths[paths.length - 1]] = value
}

function isOverridden(pathKey) {
  return overridePaths.value.has(pathKey)
}

function toggleOverride(pathKey, checked) {
  if (checked) {
    overridePaths.value = new Set([...overridePaths.value, pathKey])
    return
  }
  overridePaths.value = new Set([...overridePaths.value].filter(item => item !== pathKey))
  for (const paths of OVERRIDE_PATH_GROUPS[pathKey] || []) {
    setByPath(form, paths, getByPath(projectPolicyValue.value, paths))
  }
}

function collectOverridePayload() {
  const payload = {}
  for (const pathKey of overridePaths.value) {
    for (const paths of OVERRIDE_PATH_GROUPS[pathKey] || []) {
      setByPath(payload, paths, getByPath(form, paths))
    }
  }
  return payload
}

const OBSERVATION_MODE_LABELS = { manual: t('手工扫描'), scheduled: t('定时扫描') }
const ACTION_LABELS = { review: t('待确认'), auto_apply: t('自动应用'), block: t('阻断'), ignore: t('忽略') }
const DATA_MODE_LABELS = { disabled: t('不监测数据'), polling: t('游标轮询'), cdc: 'CDC', hybrid: t('轮询 + CDC') }
const DELETE_MODE_LABELS = { block: t('阻断'), review: t('待确认'), tombstone: t('墓碑/软删除'), auto_apply: t('自动应用'), ignore: t('忽略') }

function projectValueText(pathKey) {
  if (pathKey === 'observation.schedule') {
    const source = getByPath(projectPolicyValue.value, ['observation'])
    return scheduleSummary(cronToScheduleModel(
      source?.cron || null,
      source?.timezone || 'Asia/Shanghai',
      source?.interval_seconds || 3600,
    ))
  }
  if (pathKey === 'observation.columns') {
    const include = getByPath(projectPolicyValue.value, ['observation', 'include_columns'])
    const exclude = getByPath(projectPolicyValue.value, ['observation', 'exclude_columns'])
    const count = Object.keys(include || {}).length + Object.keys(exclude || {}).length
    return count ? t('已配置 {0} 组字段范围', [count]) : t('未配置')
  }
  if (pathKey === 'notification.channels') {
    const channels = getByPath(projectPolicyValue.value, ['notification', 'channels']) || []
    return channels.includes('in_app') ? t('已开启') : t('已关闭')
  }
  if (pathKey === 'data.inventory') {
    const page = getByPath(projectPolicyValue.value, ['data', 'inventory_page_size'])
    const rows = getByPath(projectPolicyValue.value, ['data', 'inventory_max_rows'])
    return t('{0} 行 / 页，最多 {1} 行', [page ?? '-', rows ?? '-'])
  }
  const paths = OVERRIDE_PATH_GROUPS[pathKey] || []
  const value = paths.length ? getByPath(projectPolicyValue.value, paths[0]) : undefined
  if (value === undefined || value === null || value === '') return t('未配置')
  const labelMaps = {
    'observation.mode': OBSERVATION_MODE_LABELS,
    'schema.non_breaking': ACTION_LABELS,
    'schema.conditional': ACTION_LABELS,
    'schema.breaking': ACTION_LABELS,
    'schema.unknown': ACTION_LABELS,
    'data.mode': DATA_MODE_LABELS,
    'data.delete_mode': DELETE_MODE_LABELS,
  }
  if (labelMaps[pathKey]) return labelMaps[pathKey][String(value)] || String(value)
  if (typeof value === 'boolean') return value ? t('是') : t('否')
  if (Array.isArray(value)) return value.length ? t('{0} 项', [value.length]) : t('未配置')
  return String(value)
}

const form = reactive({
  enabled: false,
  observation: { mode: 'manual', interval_seconds: 3600, cron: null, timezone: 'Asia/Shanghai', include_tables: [], exclude_tables: [], include_columns: {}, exclude_columns: {}, max_changes_per_run: 100 },
  schema: { enabled: true, non_breaking: 'review', conditional: 'review', breaking: 'block', unknown: 'block', change_types: ['table_added', 'table_removed', 'column_added', 'column_removed', 'column_type_changed', 'column_nullable_changed', 'column_default_changed', 'column_renamed', 'column_removed_from_key', 'table_renamed', 'pk_changed', 'fk_added', 'fk_removed', 'index_added', 'index_removed'] },
  data: { mode: 'disabled', watermark_field: null, delete_mode: 'block', auto_approve: false, stable_key_fields: [], poll_interval_seconds: 300, overlap_seconds: 300, safety_delay_seconds: 0, delete_confirmations: 2, delete_max_count: 1000, delete_max_ratio: 20, inventory_page_size: 1000, inventory_max_rows: 100000 },
  approval: { required_for: ['conditional', 'breaking'], approval_scope: 'single', allow_waiver: false },
  notification: { channels: ['in_app'], only_high_risk: false },
})
const notifyInAppEnabled = computed({
  get: () => (form.notification.channels || []).includes('in_app'),
  set: value => {
    form.notification.channels = value ? ['in_app'] : []
  },
})
const syncForm = reactive({
  enabled: false,
  trigger: 'manual',
  schedule_interval_seconds: 300,
  max_batches_per_run: 20,
  mode: 'incremental',
  target_keys: [],
  stale_source_behavior: 'block',
  stale_mapping_behavior: 'block',
  write_mode: 'upsert',
  delete_mode: 'block',
  ddl_mode: 'review',
  batch_size: 1000,
  max_parallelism: 1,
  retry: { max_attempts: 3, backoff_seconds: 10 },
  idempotency: 'source_key_and_revision',
  partial_failure: 'pause_and_review',
  require_release_validation: true,
})

const observationModeOptions = [
  { label: t('手工扫描'), value: 'manual' },
  { label: t('定时扫描'), value: 'scheduled' },
]
// 数据变更模式选项按能力块收敛：做不到的模式不出现；已保存但当前类型做不到的模式
// 仍显示（否则下拉会变空），但标注原因并禁用。
const dataModeOptions = computed(() => {
  const options = dataModeOptionsFor(connectorMeta.value?.change_monitoring)
  const current = String(form.data.mode || '').trim().toLowerCase()
  if (current && !options.some(item => item.value === current)) {
    const unsupported = unsupportedDataModeOption(current, connectorMeta.value?.change_monitoring)
    if (unsupported) options.push(unsupported)
  }
  return options
})
// 监测模式与数据变更模式的通俗解释：选择某项后常驻展示，用户不需要悬停才能理解术语
const observationModeExplainers = {
  manual: {
    title: t('手工扫描'),
    text: t('只有您点击「立即扫描」时，平台才会检查一次数据来源的结构变化。适合变化不频繁、希望由人工掌控检查时机的场景。'),
  },
  scheduled: {
    title: t('定时扫描'),
    text: t('平台按下方「定时计划」自动检查数据来源的结构变化，适合结构按规律变化的数据来源。'),
  },
}
const dataModeExplainers = {
  disabled: {
    title: t('不监测数据'),
    text: t('完全关闭数据变更监测：平台不会主动发现数据的增删改，只能通过手工扫描或重新导入发现变化。'),
  },
  polling: {
    title: t('游标轮询'),
    text: t('平台按「轮询频率」定期查询数据来源，用「水位字段」判断哪些行是新增或修改的，再把变化整理成数据变更批次。不依赖数据库特殊能力，适用面广，但存在轮询间隔的延迟。使用前需配置水位字段、稳定身份字段，并完成「认证增量能力」（游标增量能力认证）后才能启动。'),
    projectText: t('平台按「轮询频率」定期查询数据来源，用「水位字段」判断哪些行是新增或修改的，再把变化整理成数据变更批次。此处是项目默认策略；「认证增量能力」需在具体数据来源的数据来源级「数据变更监测」中执行。'),
  },
  cdc: {
    title: 'CDC',
    text: t('CDC（Change Data Capture，变更数据捕获）直接订阅数据库的变更日志（MySQL 的 binlog / PostgreSQL 的逻辑复制），数据一旦变化平台几乎立刻收到事件，实时性最高。它不是自动开启的：需先在源库开启 binlog（binlog_format=ROW、binlog_row_image=FULL）或逻辑复制（wal_level=logical），并授予连接账号 REPLICATION 权限；再选好监测表、稳定身份字段后点击「认证原生 CDC」，平台会实际连接源库探测这些前提是否满足，通过后才能启动增量监测。'),
    projectText: t('CDC（Change Data Capture，变更数据捕获）直接订阅数据库的变更日志，数据一旦变化平台几乎立刻收到事件，实时性最高。此处是项目默认策略；「认证原生 CDC」需在具体数据来源的数据来源级「数据变更监测」中执行，且源库需开启 binlog（ROW 格式）/逻辑复制并授予 REPLICATION 权限。'),
  },
  hybrid: {
    title: t('轮询 + CDC'),
    text: t('当前按原生 CDC 运行（订阅数据库变更日志），与「CDC」模式一致。同样不是自动开启：需先在源库开启 binlog/逻辑复制并授予 REPLICATION 权限，再选好监测表、稳定身份字段后点击「认证原生 CDC」完成认证后才能启动。'),
    projectText: t('当前按原生 CDC 运行（订阅数据库变更日志），与「CDC」模式一致。此处是项目默认策略；「认证原生 CDC」需在具体数据来源的数据来源级「数据变更监测」中执行，且源库需开启 binlog/逻辑复制并授予 REPLICATION 权限。'),
  },
}
const observationModeExplain = computed(() => observationModeExplainers[form.observation.mode] || null)
// 项目级策略没有「认证原生 CDC / 认证增量能力」按钮（认证必须连到具体数据来源去探测源库），
// 因此提示语按上下文区分：数据来源级说明「点击按钮认证 + 源库需开启 binlog/逻辑复制」，
// 项目级只说明「认证需到数据来源级执行」，不再引用不存在的底部按钮。
const dataModeExplain = computed(() => {
  const base = dataModeExplainers[form.data.mode] || null
  if (!base) return null
  if (!props.datasourceId) return { title: base.title, text: base.projectText || base.text }
  return base
})
// 数据变更模式 → 能力认证模式：cdc/hybrid 走原生 CDC（binlog/逻辑复制），polling 走游标轮询。
const certifyMode = computed(() => (
  ['cdc', 'hybrid'].includes(String(form.data.mode || '').toLowerCase()) ? 'native' : 'cursor'
))
const nativeModeActive = computed(() => ['cdc', 'hybrid'].includes(String(form.data.mode || '').toLowerCase()))
const replicaIdentityWarning = computed(() => (
  capabilityReport.value?.replica_identity_warning?.tables?.length
    ? capabilityReport.value.replica_identity_warning
    : null
))
const actionOptions = [
  { label: t('待确认'), value: 'review' },
  { label: t('自动应用'), value: 'auto_apply' },
  { label: t('阻断'), value: 'block' },
  { label: t('忽略'), value: 'ignore' },
]
const deleteModeOptions = [
  { label: t('阻断'), value: 'block' },
  { label: t('待确认'), value: 'review' },
  { label: t('墓碑/软删除'), value: 'tombstone' },
  { label: t('自动应用'), value: 'auto_apply' },
  { label: t('忽略'), value: 'ignore' },
]
const schemaChangeTypeOptions = [
  { label: t('新增表'), value: 'table_added' },
  { label: t('删除表'), value: 'table_removed' },
  { label: t('表重命名'), value: 'table_renamed' },
  { label: t('新增字段'), value: 'column_added' },
  { label: t('删除字段'), value: 'column_removed' },
  { label: t('字段重命名'), value: 'column_renamed' },
  { label: t('字段类型变化'), value: 'column_type_changed' },
  { label: t('字段可空性变化'), value: 'column_nullable_changed' },
  { label: t('字段默认值变化'), value: 'column_default_changed' },
  { label: t('主键变化'), value: 'pk_changed' },
  { label: t('外键新增'), value: 'fk_added' },
  { label: t('外键删除'), value: 'fk_removed' },
  { label: t('索引新增'), value: 'index_added' },
  { label: t('索引删除'), value: 'index_removed' },
]
const syncTriggerOptions = [
  { label: t('手工生成发布批次'), value: 'manual' },
  { label: t('变更确认后自动创建发布批次'), value: 'on_change_approved' },
  { label: t('按计划生成发布批次'), value: 'scheduled' },
]
const syncModeOptions = [
  { label: t('仅增量'), value: 'incremental' },
  { label: t('全量 + 增量'), value: 'full_incremental' },
  { label: t('仅全量'), value: 'full' },
]
const syncWriteModeOptions = [
  { label: t('追加'), value: 'append' },
  { label: t('幂等更新'), value: 'upsert' },
  { label: t('合并'), value: 'merge' },
]
const syncDeleteModeOptions = [
  { label: t('阻断删除'), value: 'block' },
  { label: t('软删除'), value: 'soft_delete' },
  { label: t('墓碑'), value: 'tombstone' },
]
const syncDdlModeOptions = [
  { label: t('阻断 DDL'), value: 'block' },
  { label: t('人工复核'), value: 'review' },
  { label: t('自动 DDL（需目标能力）'), value: 'auto' },
  { label: t('仅生成 DDL'), value: 'ddl_only' },
]
const staleBehaviorOptions = [
  { label: t('阻断'), value: 'block' },
  { label: t('人工复核'), value: 'review' },
]
const partialFailureOptions = [
  { label: t('暂停并复核'), value: 'pause_and_review' },
  { label: t('按策略重试'), value: 'retry' },
]

// 下游同步策略关键选项的常驻解释：选中后立即展示，无需悬停才能理解含义。
const syncModeExplainers = {
  incremental: {
    title: t('仅增量'),
    text: t('只发布发生变化的行，不做全量。适合已经完成过全量初始化、之后只追增量变化的场景；每次同步量小、速度快。'),
  },
  full_incremental: {
    title: t('全量 + 增量'),
    text: t('首次同步发布全量数据，之后只发布增量变化。适合首次把数据接入目标系统的场景，兼顾初始化与持续更新。'),
  },
  full: {
    title: t('仅全量'),
    text: t('每次都把源端数据全量重建到目标端。适合数据量不大、或需要保证目标端与源端逐行一致的场景；代价是每次同步的数据量都很大。'),
  },
}
const syncWriteModeExplainers = {
  append: { title: t('追加'), text: t('只向目标端插入新行，不更新已有行。适合只增不改的流水/日志类数据；对已存在的数据不会去重或覆盖。') },
  upsert: { title: t('幂等更新'), text: t('按稳定身份字段判断目标端是否已存在该行：存在则更新、不存在则插入。重复同步不会产生重复数据，是最常用的写入方式。') },
  merge: { title: t('合并'), text: t('按映射规则把源字段合并写入目标端（如多源字段合成一个目标字段）。需要提前配置好合并映射规则。') },
}
const syncDeleteModeExplainers = {
  block: { title: t('阻断删除'), text: t('目标端不执行任何删除操作。最安全，适合不允许删除、只允许保留历史的目标系统。') },
  soft_delete: { title: t('软删除'), text: t('把目标端记录标记为「已删除」，不物理移除数据。保留可追溯性，且可按需恢复。') },
  tombstone: { title: t('墓碑'), text: t('向目标端写入一条「删除标记」记录，由下游消费方据此清理数据。适合需要异步对账删除的场景。') },
}
const syncDdlModeExplainers = {
  block: { title: t('阻断 DDL'), text: t('遇到表结构变化时停止并等待人工处理，不自动改动目标端结构。最安全。') },
  review: { title: t('人工复核'), text: t('生成结构变更（DDL）提案，由人工确认后才执行。适合结构变化需要把关的场景。') },
  auto: { title: t('自动 DDL'), text: t('目标系统支持时直接执行结构变更，无需人工确认。需要目标系统具备自动建表/改表能力。') },
  ddl_only: { title: t('仅生成 DDL'), text: t('只产出 DDL 脚本，不真正执行。适合希望先审阅结构变更再自行执行的场景。') },
}
const syncModeExplain = computed(() => syncModeExplainers[syncForm.mode] || null)
const syncWriteModeExplain = computed(() => syncWriteModeExplainers[syncForm.write_mode] || null)
const syncDeleteModeExplain = computed(() => syncDeleteModeExplainers[syncForm.delete_mode] || null)
const syncDdlModeExplain = computed(() => syncDdlModeExplainers[syncForm.ddl_mode] || null)

const columnScopeText = computed({
  get: () => JSON.stringify(form.observation.include_columns || {}),
  set: value => {
    try {
      const parsed = JSON.parse(value || '{}')
      form.observation.include_columns = parsed && typeof parsed === 'object' ? parsed : {}
    } catch {
      error.value = t('字段范围 JSON 格式无效')
    }
  },
})
const excludedColumnScopeText = computed({
  get: () => JSON.stringify(form.observation.exclude_columns || {}),
  set: value => {
    try {
      const parsed = JSON.parse(value || '{}')
      form.observation.exclude_columns = parsed && typeof parsed === 'object' ? parsed : {}
    } catch {
      error.value = t('排除字段范围 JSON 格式无效')
    }
  },
})
const syncTargetKeysText = computed({
  get: () => (syncForm.target_keys || []).join(','),
  set: value => { syncForm.target_keys = String(value || '').split(',').map(item => item.trim()).filter(Boolean) },
})
const observationScheduleModel = computed({
  get: () => cronToScheduleModel(form.observation.cron || null, form.observation.timezone, form.observation.interval_seconds),
  set: model => {
    const cronExpr = scheduleModelToCron(model)
    form.observation.cron = model.kind === 'interval' ? null : cronExpr
    form.observation.interval_seconds = model.kind === 'interval' ? Number(model.intervalSeconds || 3600) : form.observation.interval_seconds
    form.observation.timezone = model.timezone || form.observation.timezone
  },
})
const pollIntervalSeconds = computed({
  get: () => Number(form.data.poll_interval_seconds || 300),
  set: value => { form.data.poll_interval_seconds = Math.max(Number(value) || 300, 1) },
})
const syncScheduleInterval = computed({
  get: () => Number(syncForm.schedule_interval_seconds || 300),
  set: value => { syncForm.schedule_interval_seconds = Math.max(Number(value) || 300, 1) },
})

const syncNextRunText = computed(() => {
  if (!syncNextRunAt.value) return t('首次启用后将按频率自动推算')
  const parsed = new Date(syncNextRunAt.value)
  if (Number.isNaN(parsed.getTime())) return t('未知')
  return parsed.toLocaleString('zh-CN', { hour12: false })
})

function adopt(policy = {}, nextRevision = '', projectLevel = null, override = null) {
  const next = JSON.parse(JSON.stringify(policy || {}))
  Object.assign(form, next)
  form.observation = { ...form.observation, ...(next.observation || {}) }
  form.schema = { ...form.schema, ...(next.schema || {}) }
  form.data = { ...form.data, ...(next.data || {}) }
  form.approval = { ...form.approval, ...(next.approval || {}) }
  form.notification = { channels: ['in_app'], only_high_risk: false, ...(next.notification || {}) }
  revision.value = nextRevision || ''
  if (projectLevel && typeof projectLevel === 'object') {
    projectPolicyValue.value = JSON.parse(JSON.stringify(projectLevel))
  } else {
    projectPolicyValue.value = JSON.parse(JSON.stringify(next))
  }
  overridePaths.value = new Set()
  if (override && typeof override === 'object') {
    for (const [pathKey, paths] of Object.entries(OVERRIDE_PATH_GROUPS)) {
      if (paths.some(path => getByPath(override, path) !== undefined)) {
        overridePaths.value.add(pathKey)
      }
    }
  }
}

function adoptSyncPolicy(policy = {}, nextRevision = '') {
  const next = JSON.parse(JSON.stringify(policy || {}))
  Object.assign(syncForm, next)
  syncForm.retry = { ...syncForm.retry, ...(next.retry || {}) }
  syncRevision.value = nextRevision || ''
}

function buildFieldOptions(tables) {
  const tableOpts = []
  const fieldGroups = []
  const columnsMap = {}
  for (const table of tables) {
    const tableName = String(table.table_name || table.tableName || '').trim()
    if (!tableName) continue
    tableOpts.push({ label: tableName, value: tableName })
    const columns = Array.isArray(table.columns) ? table.columns : []
    const columnOptions = []
    const seen = new Set()
    for (const column of columns) {
      const name = String(column?.name || column?.field_name || column?.fieldName || '').trim()
      if (!name || seen.has(name)) continue
      seen.add(name)
      columnOptions.push({ label: name, value: name })
    }
    columnsMap[tableName] = columnOptions
    if (columnOptions.length) {
      fieldGroups.push({ label: tableName, options: columnOptions })
    }
  }
  return { tableOpts, fieldGroups, columnsMap }
}

async function loadSchemaFieldOptions() {
  tableOptions.value = []
  schemaFieldOptions.value = []
  tableColumnsMap.value = {}
  selectedTable.value = ''
  if (!props.projectId) return
  // 数据来源级策略：读该数据来源的识别 Schema；项目级策略：聚合项目下所有关系型数据来源的表结构
  if (props.datasourceId && !isRelationalDatasource.value) return
  schemaFieldsLoading.value = true
  try {
    let allTables = []
    if (props.datasourceId) {
      const response = await api.dataAccess.fetchSchemas(props.datasourceId, props.projectId)
      const body = response?.data || response || {}
      allTables = Array.isArray(body.tables) ? body.tables : []
    } else {
      const sourcesResponse = await api.dataAccess.listSources({ project_id: props.projectId })
      const sourcesBody = sourcesResponse?.data || sourcesResponse || {}
      const sources = Array.isArray(sourcesBody.sources) ? sourcesBody.sources : []
      const relationalSources = sources.filter(item => isRelationalDatasourceType(
        item?.type || item?.source_type || item?.datasource_type || '',
      ))
      const seenTables = new Set()
      for (const source of relationalSources) {
        const sourceId = Number(source?.id)
        if (!sourceId) continue
        try {
          const response = await api.dataAccess.fetchSchemas(sourceId, props.projectId)
          const body = response?.data || response || {}
          const tables = Array.isArray(body.tables) ? body.tables : []
          for (const table of tables) {
            const tableName = String(table.table_name || table.tableName || '').trim()
            // 多个关系型数据来源可能同名表：同名表按首次出现合并字段，避免监测表下拉重复
            if (tableName && !seenTables.has(tableName)) {
              seenTables.add(tableName)
              allTables.push(table)
            } else if (tableName) {
              const existing = allTables.find(item => String(item.table_name || item.tableName || '').trim() === tableName)
              if (existing) {
                existing.columns = [...(existing.columns || []), ...(table.columns || [])]
              }
            }
          }
        } catch {
          // 单个数据来源结构读取失败不阻塞其它数据来源
        }
      }
    }
    const built = buildFieldOptions(allTables)
    tableOptions.value = built.tableOpts
    schemaFieldOptions.value = built.fieldGroups
    tableColumnsMap.value = built.columnsMap
  } catch {
    tableOptions.value = []
    schemaFieldOptions.value = []
    tableColumnsMap.value = {}
  } finally {
    schemaFieldsLoading.value = false
  }
}

async function load() {
  if (!props.open || !props.projectId) return
  loading.value = true
  error.value = ''
  try {
    const [response, syncResponse] = await Promise.all([
      props.datasourceId
        ? api.dataAccess.getDataSourceChangePolicy(props.projectId, props.datasourceId)
        : api.projects.getSourceChangePolicy(props.projectId),
      props.datasourceId ? Promise.resolve(null) : api.projects.getSyncExecutionPolicy(props.projectId),
    ])
    const body = response?.data || response || {}
    adopt(body.policy || body.sourceChange || body, body.policy_revision || body.revision, body.project_policy, body.override)
    capabilityReport.value = body.capability_report || {}
    if (syncResponse) {
      const syncBody = syncResponse?.data || syncResponse || {}
      adoptSyncPolicy(syncBody.policy || syncBody.syncExecution || syncBody, syncBody.policy_revision || syncBody.revision)
      syncNextRunAt.value = syncBody.next_run_at || ''
    }
    await loadSchemaFieldOptions()
  } catch (err) {
    error.value = err?.response?.data?.detail || err?.message || t('变更策略加载失败')
  } finally {
    loading.value = false
  }
}

async function certifyCapabilities() {
  if (!props.datasourceId) return
  capabilityLoading.value = true
  error.value = ''
  try {
    const response = await api.dataAccess.certifyDataSourceCdcCapabilities(
      props.projectId,
      props.datasourceId,
      {
        tables: [...(form.observation.include_tables || [])],
        watermark_field: form.data.watermark_field,
        stable_key_fields: [...(form.data.stable_key_fields || [])],
        mode: certifyMode.value,
      },
    )
    const body = response?.data || response || {}
    capabilityReport.value = body.capability_report || {}
    message.success(capabilityReport.value?.certified
      ? (nativeModeActive.value ? t('原生 CDC 能力认证通过') : t('游标增量能力认证通过'))
      : t('能力探测已完成，请查看认证结果'))
  } catch (err) {
    error.value = err?.response?.data?.detail || err?.message || t('增量能力认证失败')
  } finally {
    capabilityLoading.value = false
  }
}

async function save() {
  loading.value = true
  error.value = ''
  try {
    const payload = props.datasourceId
      ? collectOverridePayload()
      : JSON.parse(JSON.stringify(form))
    const response = props.datasourceId
      ? await api.dataAccess.saveDataSourceChangePolicy(props.projectId, props.datasourceId, {
          sourceChange: payload,
          expected_revision: revision.value,
        })
      : await api.projects.saveSourceChangePolicy(props.projectId, {
          sourceChange: JSON.parse(JSON.stringify(form)),
          expected_revision: revision.value,
        })
    const body = response?.data || response || {}
    adopt(body.policy || body.sourceChange || body, body.policy_revision || body.revision, projectPolicyValue.value, body.override ?? payload)
    message.success(
      props.datasourceId
        ? (overridePaths.value.size ? t('已保存 {0} 项数据来源覆盖策略', [overridePaths.value.size]) : t('数据来源策略已保存（全部跟随项目默认）'))
        : t('变更监测策略已保存'),
    )
    emit('saved', body)
  } catch (err) {
    error.value = err?.response?.data?.detail || err?.message || t('变更策略保存失败')
  } finally {
    loading.value = false
  }
}

async function saveSyncPolicy() {
  if (props.datasourceId) return
  syncSaving.value = true
  error.value = ''
  try {
    const response = await api.projects.saveSyncExecutionPolicy(props.projectId, {
      policy: JSON.parse(JSON.stringify(syncForm)),
      expected_revision: syncRevision.value,
    })
    const body = response?.data || response || {}
    adoptSyncPolicy(body.policy || body.syncExecution || body, body.policy_revision || body.revision)
    syncNextRunAt.value = body.next_run_at || ''
    message.success(t('下游同步策略已保存'))
    emit('saved', body)
  } catch (err) {
    error.value = err?.response?.data?.detail || err?.message || t('下游同步策略保存失败')
  } finally {
    syncSaving.value = false
  }
}

async function runSyncNow() {
  if (!props.projectId) return
  syncRunning.value = true
  error.value = ''
  try {
    const response = await api.projects.runSyncNow(props.projectId)
    const body = response?.data || response || {}
    const created = Number(body?.created ?? 0)
    message.success(
      created > 0
        ? t('已派发 {0} 条变更同步，发布批次正在生成', [created])
        : (body?.message || t('当前没有待同步的变更')),
    )
    syncNextRunAt.value = body?.next_run_at || syncNextRunAt.value
  } catch (err) {
    error.value = err?.response?.data?.detail || err?.message || t('立即执行失败')
    message.error(error.value)
  } finally {
    syncRunning.value = false
  }
}

async function scan() {
  scanning.value = true
  error.value = ''
  try {
    const response = await api.dataAccess.scanSchemaDrift(props.projectId, props.datasourceId || null, { force: true, trigger: 'manual' })
    const body = response?.data || response || {}
    const newCount = Number(body.new_change_count ?? 0)
    message.success(newCount > 0 ? t('结构变更扫描完成，新增 {0} 条变更提案', [newCount]) : t('结构变更扫描完成，没有发现新的变更'))
    emit('scan', body)
  } catch (err) {
    error.value = err?.response?.data?.detail || err?.message || t('结构变更扫描失败')
  } finally {
    scanning.value = false
  }
}

watch(() => [props.open, props.projectId, props.datasourceId], load, { immediate: true })
</script>

<style scoped>
.source-change-policy-tabs { margin-top: 10px; }
.policy-tab-body { padding: 4px 2px 0; }
.api-sync-policy-entry { margin-top: 12px; }
.sync-layering-hint { margin: 0 0 10px; }
.policy-scope-banner { margin-bottom: 8px; }
.policy-concept-alert { margin: 0 0 10px; border-radius: 8px; }
.policy-concept-alert :deep(.ant-alert-description) { font-size: 12px; line-height: 1.6; }
/* 能力说明：圆角卡片 + 背景色区分（不用左侧竖条装饰） */
.policy-capability-panel { margin: 0 0 10px; padding: 10px 12px; border-radius: 10px; background: #f6f8fc; }
.policy-capability-head { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; margin-bottom: 6px; }
.policy-capability-head strong { color: #263248; font-size: 12px; }
.policy-capability-head span { color: #8b96aa; font-size: 11px; }
.policy-capability-list { margin: 0; padding: 0; list-style: none; display: grid; gap: 4px; }
.policy-capability-list li { display: grid; grid-template-columns: 96px 1fr; gap: 8px; font-size: 12px; line-height: 18px; }
.policy-capability-label { color: #64748b; }
.policy-capability-value { color: #263248; }
.policy-capability-list li.is-ok .policy-capability-value { color: #1f7a4d; }
.policy-capability-list li.is-warn .policy-capability-value { color: #ad6812; }
.policy-capability-list li.is-muted .policy-capability-value { color: #7a8599; }
.m3-matrix-hint { margin: 0 0 8px; color: #475569; font-size: 12px; line-height: 1.6; }
.m3-matrix-note { margin: 8px 0 0; color: #64748b; font-size: 12px; line-height: 1.7; }
.m3-matrix-note code { padding: 0 4px; border-radius: 4px; background: #eef2ff; color: #4338ca; }
.m3-matrix-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.m3-matrix-table th,
.m3-matrix-table td { padding: 6px 8px; border: 1px solid #e2e8f0; text-align: left; vertical-align: top; line-height: 1.5; }
.m3-matrix-table th { background: #f8fafc; color: #334155; font-weight: 600; }
.m3-matrix-table td.ok { color: #15803d; }
.m3-matrix-table td.warn { color: #b45309; }
.m3-matrix-table td.no { color: #94a3b8; }
.policy-section-title {
  display: flex;
  align-items: center;
  gap: 5px;
  margin: 14px 0 8px;
  color: #334155;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: 0.02em;
}
.policy-section-title--with-tip { cursor: default; }
.policy-section-help-icon { color: #94a3b8; font-size: 12px; }
.policy-field-label { display: inline-flex; align-items: center; gap: 4px; }
.policy-field-help-icon { color: #94a3b8; font-size: 12px; cursor: help; }
.policy-tab-hint {
  margin: 0 0 6px;
  padding: 8px 10px;
  border-radius: 6px;
  background: #f0f6ff;
  color: #475569;
  font-size: 12px;
  line-height: 1.7;
}
.policy-tab-hint strong { color: #1d4ed8; font-weight: 600; }
/* 监测/数据变更模式：选项右侧的说明图标（hover 显示当前模式的通俗解释） */
.mode-select-row {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
}

.mode-select-row .ant-select {
  flex: 1 1 auto;
  min-width: 0;
}

.mode-select-help-icon {
  flex: 0 0 auto;
  color: #94a3b8;
  font-size: 13px;
  cursor: help;
}

.mode-select-help-icon:hover {
  color: #4f46e5;
}

.mode-tip-title {
  display: block;
  font-size: 12px;
  font-weight: 650;
}

.mode-tip-text {
  max-width: 300px;
  margin: 4px 0 0;
  font-weight: 400;
  line-height: 18px;
  white-space: normal;
}
.policy-action-legend { margin: 0 0 10px; }
.policy-advanced-collapse { margin-top: 6px; background: #f8fafc; }
.source-change-policy-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 12px; }
/* 跨整行的表单字段（定时计划、稳定身份字段、长文本范围输入等） */
.field-span-12 { grid-column: 1 / -1; }
.override-grid-inner { grid-column: 1 / -1; }

/* 下游同步「排期执行」行：下次执行时间 + 立即执行按钮 */
.sync-schedule-run-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
}
.sync-schedule-next { color: #475569; font-size: 12px; }

/* 弹框内表单控件统一占满所在单元格：AntD 的 select/input-number 默认按内容自适应，
   在双列网格中会显得过窄、参差不齐 */
.source-change-policy-tabs :deep(.ant-form-item-control) { min-width: 0; }
.source-change-policy-tabs :deep(.ant-form-item-control-input),
.source-change-policy-tabs :deep(.ant-form-item-control-input-content) { min-width: 0; width: 100%; }
.source-change-policy-tabs :deep(.ant-select),
.source-change-policy-tabs :deep(.ant-input-number),
.source-change-policy-tabs :deep(.ant-input),
.source-change-policy-tabs :deep(.ant-textarea) { width: 100%; }
/* 监测模式行：select 与说明图标共用一行，保持 flex 自适应 */
.source-change-policy-tabs :deep(.mode-select-row .ant-select) { flex: 1 1 auto; width: auto; }

@media (max-width: 620px) { .source-change-policy-grid { grid-template-columns: 1fr; } }
</style>

<style>
/* OverrideRow 由 defineComponent 的 render 函数渲染，元素不带本组件 scopeId，
   这里用非 scoped 样式修复其内部行布局：主控件占满剩余宽度（表单控件不再收缩过窄）。 */
.source-change-policy-tabs .override-control-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 32px;
  width: 100%;
}
.source-change-policy-tabs .override-control-row .override-toggle { flex: 0 0 auto; white-space: nowrap; }
.source-change-policy-tabs .override-control-main { flex: 1 1 auto; min-width: 0; width: 0; }
.source-change-policy-tabs .override-follow-note {
  flex: 0 1 auto;
  color: #94a3b8;
  font-size: 12px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
</style>
