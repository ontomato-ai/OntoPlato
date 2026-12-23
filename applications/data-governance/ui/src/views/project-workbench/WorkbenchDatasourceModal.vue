<template>
  <a-modal
    :open="open"
    :ok-text="okText"
    :cancel-text="$t('取消')"
    :width="isApiDatasource ? 'min(1840px, calc(100vw - 40px))' : '920px'"
    :confirm-loading="loading"
    wrap-class-name="workbench-datasource-modal"
    @update:open="$emit('update:open', $event)"
    @ok="submit"
  >
    <template #title>
      <div class="datasource-modal-title">
        <strong>{{ modalTitle }}</strong>
        <span class="datasource-modal-subtitle">{{ isEditMode ? $t('调整连接参数后保存，已有结构识别结果不会被自动覆盖。') : $t('只填写带 * 的必填项即可，其他参数后续可以再补充。') }}</span>
      </div>
    </template>
    <a-form
      layout="vertical"
      class="datasource-modal-form"
    >
      <div
        v-if="showFileUploadEntry"
        class="datasource-modal-file-entry"
      >
        <span>{{ $t('需要接入 Excel / CSV / PDF 等文件？') }}</span>
        <a-button
          type="link"
          size="small"
          @click="$emit('open-file-upload')"
        > {{ $t('上传文件型数据来源 / 文档') }} </a-button>
        <!-- 逻辑数据集入口（目标 ⑤）：源库不给建视图权限、跨库 join、分片表 UNION、
             需要先 DISTINCT 再建对象——这些形态不必回源库改结构，直接在这里写一条只读 SELECT。 -->
        <a-divider type="vertical" />
        <span>{{ $t('不方便回源库建视图？') }}</span>
        <a-button
          type="link"
          size="small"
          @click="$emit('open-sql-dataset')"
        > {{ $t('新建只读 SQL 数据集') }} </a-button>
      </div>
      <div class="datasource-modal-required-hint">
        <span>*</span>
        <em>{{ $t('必填') }}</em>
      </div>
      <div
        ref="modalLayoutRef"
        class="datasource-modal-layout"
        :class="{ 'datasource-modal-layout--api': isApiDatasource }"
      >
        <section class="datasource-modal-section datasource-modal-section--side">
          <div class="datasource-modal-section-head">
            <strong>{{ $t('基础信息') }}</strong>
            <span>{{ $t('定义入口') }}</span>
          </div>
          <a-form-item :label="labelText($t('数据来源名称'), true)">
            <a-input
              v-model:value="form.name"
              :placeholder="$t('例如 source_main')"
            />
          </a-form-item>
          <a-form-item :label="labelText($t('数据来源类型'), true)">
            <a-select
              v-model:value="form.type"
              :disabled="isEditMode || connectorCatalogUnavailable"
              :options="availableDatasourceTypeOptions"
              :placeholder="connectorCatalogUnavailable ? $t('连接器目录未加载') : ''"
            />
            <!-- 目录没拿到时如实说明，不再退回前端硬编码的类型名单（那份名单会
                 多给出后端没有的类型、又漏掉插件提供的类型）。 -->
            <p
              v-if="connectorCatalogUnavailable"
              class="plugin-upload-identity-hint"
            >
              {{ $t('未能加载数据来源类型目录（后端连接器能力接口不可用）。请刷新页面重试；此时列出类型可能与后端实际支持的不一致。') }}
            </p>
          </a-form-item>
          <!-- 能力说明：接入前就如实告知该类型支持哪些变更监测（事实源=后端连接器能力块），
               避免用户接进来之后才发现「想做的监测类型根本做不到」。 -->
          <div
            v-if="selectedConnector"
            class="datasource-capability-panel"
          >
            <div class="datasource-capability-head">
              <strong>{{ $t('\u007b0\u007d 能力说明', [selectedConnector.label || selectedConnector.name]) }}</strong>
              <span>{{ $t('接入后可用于变更监测的范围') }}</span>
            </div>
            <ul class="datasource-capability-list">
              <li
                v-for="row in selectedMonitoringSummaryRows"
                :key="row.key"
                :class="`is-${row.tone}`"
              >
                <span class="datasource-capability-label">{{ row.label }}</span>
                <span class="datasource-capability-value">{{ row.value }}</span>
              </li>
            </ul>
          </div>
          <a-form-item :label="labelText($t('描述'))">
            <a-textarea
              v-model:value="form.description"
              :auto-size="{ minRows: 2, maxRows: 4 }"
              :placeholder="$t('说明这个数据来源的业务范围、来源系统或接入用途')"
            />
          </a-form-item>
          <a-form-item :label="labelText($t('备注'))">
            <a-textarea
              v-model:value="form.remark"
              :auto-size="{ minRows: 1, maxRows: 3 }"
              :placeholder="$t('可选，记录接入说明、账号权限或维护人')"
            />
          </a-form-item>
        </section>

        <template v-if="isApiDatasource">
          <section class="datasource-modal-section datasource-modal-section--main">
            <div class="datasource-modal-section-head">
              <strong>{{ $t('接口配置') }}</strong>
              <span>{{ selectedApiProvider?.label || apiConnector?.label || $t('API 接口') }}</span>
            </div>
            <div class="datasource-modal-grid datasource-modal-grid--connection">
              <a-form-item
                class="field-span-12"
                :label="labelText($t('接口提供方'), true)"
              >
                <a-select
                  v-model:value="form.providerKey"
                  :options="apiProviderOptions"
                  :loading="connectorsLoading"
                  :disabled="connectorsLoading || Boolean(connectorsError) || !apiConnector"
                  :not-found-content="apiProviderCatalogMessage"
                  :placeholder="$t('选择接口提供方')"
                />
                <div class="api-provider-actions">
                  <a-button type="primary" size="small" @click="$emit('start-ai-onboarding')"> {{ $t('AI 自动配置') }} </a-button>
                  <a-button type="link" size="small" @click="openApiProviderEditor()"> {{ $t('配置接口提供方') }} </a-button>
                  <a-button
                    v-if="selectedApiProvider"
                    type="link"
                    size="small"
                    @click="openApiProviderEditor(selectedApiProvider)"
                  > {{ $t('编辑当前配置') }} </a-button>
                </div>
                <div v-if="apiProviderCatalogUnavailable" class="api-provider-catalog-state">
                  <span>{{ apiProviderCatalogMessage }}</span>
                  <a-button
                    v-if="connectorsError"
                    type="link"
                    size="small"
                    @click="retryConnectorCatalog"
                  > {{ $t('重新加载') }} </a-button>
                </div>
              </a-form-item>
              <a-form-item
                v-for="field in apiConnectorFields"
                :key="`generic-${field.key}`"
                class="field-span-6"
                :label="labelText(field.label || field.key, field.required)"
              >
                <a-select
                  v-if="field.control === 'select' && field.key === 'protocol'"
                  v-model:value="form.protocol"
                  :options="field.options || []"
                />
                <a-select
                  v-else-if="field.control === 'select'"
                  v-model:value="form.genericConfig[field.key]"
                  :options="field.options || []"
                />
                <a-switch
                  v-else-if="field.control === 'boolean'"
                  v-model:checked="form.genericConfig[field.key]"
                />
                <a-input-number
                  v-else-if="field.control === 'number'"
                  v-model:value="form.genericConfig[field.key]"
                  style="width: 100%;"
                />
                <a-textarea
                  v-else-if="field.control === 'json'"
                  v-model:value="form.genericConfig[field.key]"
                  :auto-size="{ minRows: 2, maxRows: 6 }"
                  :placeholder="field.placeholder || field.default || ''"
                />
                <a-input
                  v-else
                  v-model:value="form.genericConfig[field.key]"
                  :placeholder="field.placeholder || field.default || ''"
                />
              </a-form-item>
              <a-form-item
                v-for="field in dynamicConnectorFields"
                :key="field.key"
                class="field-span-6"
                :label="labelText(field.label || field.key, field.required)"
              >
                <a-input-password
                  v-if="field.control === 'password'"
                  v-model:value="form.dynamicConfig[field.key]"
                  :placeholder="field.write_only && isEditMode ? $t('留空表示不修改') : field.placeholder"
                />
                <a-select
                  v-else-if="field.control === 'select'"
                  v-model:value="form.dynamicConfig[field.key]"
                  :options="field.options || []"
                />
                <a-switch
                  v-else-if="field.control === 'boolean'"
                  v-model:checked="form.dynamicConfig[field.key]"
                />
                <a-input-number
                  v-else-if="field.control === 'number'"
                  v-model:value="form.dynamicConfig[field.key]"
                  style="width: 100%;"
                />
                <a-textarea
                  v-else-if="field.control === 'json'"
                  v-model:value="form.dynamicConfig[field.key]"
                  :auto-size="{ minRows: 2, maxRows: 6 }"
                  :placeholder="field.write_only && isEditMode ? $t('留空表示不修改') : field.placeholder || field.default || ''"
                />
                <a-input
                  v-else
                  v-model:value="form.dynamicConfig[field.key]"
                  :placeholder="field.placeholder || field.default || ''"
                />
              </a-form-item>
            </div>
            <div class="api-source-actions">
              <a-button :loading="apiTesting" :disabled="apiTesting" @click="testAndDiscoverApiSource">
                {{ apiTesting ? $t('正在测试并发现资源…') : $t('测试并发现资源') }}
              </a-button>
              <a-tooltip v-if="isEditMode" :title="$t('配置该 API 数据来源的增量同步策略：资源绑定、增量能力认证、定时计划与发布目标（与项目级下游同步策略分层：本策略管源侧增量读取）')">
                <a-button @click="$emit('configure-policy', datasource)">{{ $t('API 增量同步策略') }}</a-button>
              </a-tooltip>
              <span class="api-source-actions__hint">{{ $t('发现后的资源在下方「接入资源」区查看、勾选') }}</span>
            </div>
            <a-alert
              v-if="apiStatusMessage"
              :type="apiStatusType"
              show-icon
              :message="apiStatusMessage"
            />
          </section>

          <section
            ref="apiResourcesSectionRef"
            class="datasource-modal-section datasource-modal-section--resources"
          >
            <div class="datasource-modal-section-head">
              <strong>{{ $t('接入资源') }}</strong>
              <span>{{ apiResourceSelectionSummary }}</span>
            </div>
            <div class="api-resource-toolbar">
              <a-input
                v-model:value="apiResourceSearch"
                allow-clear
                size="small"
                :placeholder="$t('搜索资源')"
              />
              <a-button size="small" type="link" :disabled="!apiResourceOptions.length" @click="selectAllApiResources">{{ $t('全选') }}</a-button>
              <a-button size="small" type="link" :disabled="!form.resourceIds.length" @click="clearApiResources">{{ $t('清空') }}</a-button>
            </div>
            <p class="api-resource-usage-hint">
              {{ $t('点资源行预览；勾选方框决定是否接入。') }}
            </p>
            <div class="api-resource-list">
              <button
                v-for="option in filteredApiResourceOptions"
                :key="option.value"
                type="button"
                class="api-resource-item"
                :class="{
                  'api-resource-item--selected': form.resourceIds.includes(option.value),
                  'api-resource-item--active': apiActiveResourceId === option.value,
                }"
                :aria-pressed="apiActiveResourceId === option.value"
                :title="$t('点击预览该资源：{0}', [option.label])"
                @click="previewApiResource(option.value)"
              >
                <span
                  class="api-resource-item__check"
                  role="checkbox"
                  :aria-checked="form.resourceIds.includes(option.value)"
                  :aria-label="$t('接入该资源')"
                  @click.stop="toggleApiResource(option.value)"
                >{{ form.resourceIds.includes(option.value) ? '✓' : '' }}</span>
                <span class="api-resource-item__body">
                  <strong>{{ option.label }}</strong>
                  <em>{{ option.value }}</em>
                </span>
                <span
                  v-if="apiActiveResourceId === option.value"
                  class="api-resource-item__preview-tag"
                >{{ $t('预览中') }}</span>
              </button>
              <p v-if="!apiResourceOptions.length" class="api-resource-empty"> {{ $t('点「测试并发现资源」后，这里会列出接口返回的资源。') }} </p>
              <p v-else-if="!filteredApiResourceOptions.length" class="api-resource-empty"> {{ $t('没有匹配的资源。') }} </p>
            </div>
            <p v-if="apiSavedUndiscoveredCount" class="api-resource-usage-hint api-resource-usage-hint--warn">
              {{ $t('另有 \u007b0\u007d 个已保存资源未出现在本次发现结果中（保存时会一并保留）。', [apiSavedUndiscoveredCount]) }}
            </p>
          </section>

          <section class="datasource-modal-section datasource-modal-section--preview">
            <div class="datasource-modal-section-head">
              <strong>
                {{ $t('资源预览') }}
                <em v-if="apiActiveResourceOption" class="api-resource-preview__active">{{ apiActiveResourceOption.label }}</em>
              </strong>
              <span>{{ $t('字段 \u007b0\u007d · 样本 \u007b1\u007d', [apiSchemaFields.length, apiPreviewRows.length]) }}<em v-if="apiResourceLoading"> {{ $t('正在读取...') }}</em></span>
            </div>
            <div v-if="apiPreviewTabs.length" class="api-preview-tabs">
              <button
                v-for="tab in apiPreviewTabs"
                :key="tab.value"
                type="button"
                class="api-preview-tab"
                :class="{ 'api-preview-tab--active': tab.value === apiActiveResourceId }"
                @click="previewApiResource(tab.value)"
              >{{ tab.label }}</button>
            </div>
            <a-spin v-if="apiResourceLoading" size="small" class="api-resource-preview__loading" />
            <a-alert
              v-else-if="apiPreviewError"
              type="error"
              show-icon
              class="api-resource-preview__error"
              :message="apiPreviewError"
            />
            <a-empty
              v-else-if="!apiActiveResourceId"
              :description="apiResourceOptions.length
                ? $t('在「接入资源」里点资源行或勾选资源，下面会展示它的字段与受控样本')
                : $t('先点「测试并发现资源」，再选择要接入的资源')"
            />
            <a-empty
              v-else-if="!apiSchemaFields.length && !apiPreviewRows.length"
              :description="$t('该资源暂未返回字段或受控样本')"
            />
            <a-table v-else
              size="small"
              :pagination="false"
              table-layout="fixed"
              :scroll="{ x: apiPreviewColumns.reduce((sum, column) => sum + column.width, 0), y: 240 }"
              :columns="apiPreviewColumns"
              :data-source="apiPreviewRows"
              row-key="__rowKey"
            />
          </section>
        </template>

        <template v-else-if="isRelationalDatasource">
          <section class="datasource-modal-section datasource-modal-section--main">
          <div class="datasource-modal-section-head">
            <strong>{{ $t('连接配置') }}</strong>
            <span>{{ $t('数据库连接') }}</span>
          </div>
          <div class="datasource-modal-grid datasource-modal-grid--connection">
          <a-form-item
            class="field-span-8"
            :label="labelText($t('主机'), true)"
          >
            <a-input
              v-model:value="form.host"
              placeholder="localhost"
            />
          </a-form-item>
          <a-form-item
            class="field-span-4 datasource-port-field"
            :label="labelText($t('端口'), true)"
          >
            <a-input
              v-model:value="form.port"
              :placeholder="defaultPortPlaceholder"
            />
          </a-form-item>
          <a-form-item
            v-if="!isDmDatasource"
            :class="showSchemaField ? 'field-span-6' : 'field-span-8'"
            :label="labelText($t('数据库'), requiresDatabaseField)"
          >
            <a-input
              v-model:value="form.database"
              :placeholder="normalizedType === 'oracle' ? $t('服务名或 SID，例如 orcl') : $t('数据库名 / 服务名')"
            />
          </a-form-item>
          <a-form-item
            v-if="!isDmDatasource && showCharsetField"
            :class="showSchemaField ? 'field-span-6' : 'field-span-4'"
            :label="labelText($t('字符集'))"
          >
            <a-input
              v-model:value="form.charset"
              :placeholder="charsetPlaceholder"
            />
          </a-form-item>
          <a-form-item
            class="field-span-6"
            :label="labelText($t('用户名'), true)"
          >
            <a-input
              v-model:value="form.username"
              :placeholder="$t('数据库账号')"
            />
          </a-form-item>
          <a-form-item
            class="field-span-6"
            :label="labelText($t('密码'), requiresPasswordField)"
          >
            <a-input-password
              v-model:value="form.password"
              :placeholder="$t('数据库密码')"
            />
          </a-form-item>
          <a-form-item
            class="field-span-6"
            v-if="showSchemaField"
            :label="labelText(isDmDatasource ? $t('模式名') : 'Schema')"
          >
            <a-input
              v-model:value="form.schema"
              :placeholder="$t('可选，例如 public')"
            />
          </a-form-item>
          <a-form-item
            v-if="isDmDatasource"
            class="field-span-12"
            :label="labelText($t('dm_svc.conf 路径'))"
          >
            <a-input
              v-model:value="form.dmsvc_path"
              :placeholder="$t('安全连接时填写后端容器内路径，例如 /etc/dm/dm_svc.conf')"
            />
          </a-form-item>
          <a-form-item
            class="field-span-6"
            :label="labelText($t('连接超时（秒）'))"
          >
            <a-input-number
              v-model:value="form.timeout"
              :min="1"
              :max="300"
              style="width: 100%;"
            />
          </a-form-item>
          <a-form-item
            v-for="field in connectorExtraFields"
            :key="`connector-extra-${field.key}`"
            class="field-span-6"
            :label="labelText(field.label || field.key, field.required)"
          >
            <a-input-password
              v-if="field.control === 'password'"
              v-model:value="form.dynamicConfig[field.key]"
              :placeholder="field.write_only && isEditMode ? $t('留空表示不修改') : field.placeholder || ''"
            />
            <a-select
              v-else-if="field.control === 'select'"
              v-model:value="form.dynamicConfig[field.key]"
              :options="field.options || []"
            />
            <a-switch
              v-else-if="field.control === 'boolean'"
              v-model:checked="form.dynamicConfig[field.key]"
            />
            <a-input-number
              v-else-if="field.control === 'number'"
              v-model:value="form.dynamicConfig[field.key]"
              style="width: 100%;"
            />
            <a-textarea
              v-else-if="field.control === 'json'"
              v-model:value="form.dynamicConfig[field.key]"
              :auto-size="{ minRows: 2, maxRows: 6 }"
              :placeholder="field.placeholder || ''"
            />
            <a-input
              v-else
              v-model:value="form.dynamicConfig[field.key]"
              :placeholder="field.placeholder || field.default || ''"
            />
          </a-form-item>
          </div>
          <div class="datasource-connection-actions">
            <a-button :loading="dbTesting" @click="testDatabaseConnection">{{ $t('测试连接') }}</a-button>
            <span class="datasource-connection-actions__hint">{{ $t('提交前先验证连通性，避免创建后才发现连不上') }}</span>
          </div>
          <a-alert
            v-if="dbStatusMessage"
            :type="dbStatusType"
            show-icon
            :message="dbStatusMessage"
            :description="dbStatusDetail || undefined"
          />
        </section>
      </template>

      <template v-else-if="isRedisDatasource">
        <section class="datasource-modal-section datasource-modal-section--main">
          <div class="datasource-modal-section-head">
            <strong>{{ $t('连接配置') }}</strong>
            <span>{{ $t('Redis 连接') }}</span>
          </div>
          <div class="datasource-modal-grid datasource-modal-grid--connection">
          <a-form-item
            class="field-span-8"
            :label="labelText($t('主机'), true)"
          >
            <a-input
              v-model:value="form.host"
              placeholder="localhost"
            />
          </a-form-item>
          <a-form-item
            class="field-span-4 datasource-port-field"
            :label="labelText($t('端口'), true)"
          >
            <a-input
              v-model:value="form.port"
              placeholder="6379"
            />
          </a-form-item>
          <a-form-item
            class="field-span-6"
            :label="labelText($t('密码'))"
          >
            <a-input-password
              v-model:value="form.password"
              :placeholder="$t('Redis 密码，可选')"
            />
          </a-form-item>
          <a-form-item
            class="field-span-6"
            :label="labelText('DB')"
          >
            <a-input-number
              v-model:value="form.redisDb"
              :min="0"
              :max="15"
              style="width: 100%;"
            />
          </a-form-item>
          </div>
        </section>
      </template>

      <template v-else-if="isMongoDatasource">
        <section class="datasource-modal-section datasource-modal-section--main">
          <div class="datasource-modal-section-head">
            <strong>{{ $t('连接配置') }}</strong>
            <span>{{ $t('MongoDB 连接') }}</span>
          </div>
          <div class="datasource-modal-grid datasource-modal-grid--connection">
          <a-form-item
            class="field-span-8"
            :label="labelText($t('主机'), true)"
          >
            <a-input
              v-model:value="form.host"
              placeholder="localhost"
            />
          </a-form-item>
          <a-form-item
            class="field-span-4 datasource-port-field"
            :label="labelText($t('端口'), true)"
          >
            <a-input
              v-model:value="form.port"
              placeholder="27017"
            />
          </a-form-item>
          <a-form-item
            class="field-span-7"
            :label="labelText($t('数据库'), true)"
          >
            <a-input
              v-model:value="form.database"
              :placeholder="$t('数据库名')"
            />
          </a-form-item>
          <a-form-item
            class="field-span-5"
            :label="labelText($t('用户名'))"
          >
            <a-input
              v-model:value="form.username"
              :placeholder="$t('可选')"
            />
          </a-form-item>
          <a-form-item
            class="field-span-12"
            :label="labelText($t('密码'))"
          >
            <a-input-password
              v-model:value="form.password"
              :placeholder="$t('可选')"
            />
          </a-form-item>
          </div>
        </section>
      </template>

      </div>
    </a-form>
  </a-modal>
  <WorkbenchApiProviderModal
    v-model:open="apiProviderModalOpen"
    :project-id="projectId"
    :definition="apiProviderEditing"
    @saved="handleApiProviderSaved"
  />
</template>

<script setup>
import { computed, h, nextTick, reactive, ref, watch } from 'vue'
import { apiPreviewColumnWidth } from './apiPreviewColumnWidth.js'
import { message } from 'ant-design-vue'
import api from '@/api'
import { normalizeConnectorSupportMatrix } from '@/utils/apiConnectorCatalog.js'
import {
  changeMonitoringSummaryRows,
  normalizeChangeMonitoring,
} from '@/utils/changeMonitoringCapability.js'
import WorkbenchApiProviderModal from './WorkbenchApiProviderModal.vue'
import {
  API_DATASOURCE_TYPE,
  isApiDatasourceType,
  isRelationalDatasourceType,
  normalizeDatasourceType,
  resolveApiProviderKey,
} from './workbenchConfig'
import { t } from '@/i18n'

const props = defineProps({
  open: {
    type: Boolean,
    default: false,
  },
  loading: {
    type: Boolean,
    default: false,
  },
  mode: {
    type: String,
    default: 'create',
  },
  datasource: {
    type: Object,
    default: null,
  },
  allowedTypes: {
    type: Array,
    default: () => [],
  },
  connectorCatalog: {
    type: Object,
    default: () => ({ connectors: [], api_providers: [] }),
  },
  connectors: {
    type: Array,
    default: () => [],
  },
  connectorsLoading: {
    type: Boolean,
    default: false,
  },
  connectorsError: {
    type: [String, Object],
    default: null,
  },
  projectId: {
    type: [Number, String],
    default: null,
  },
  preferredType: {
    type: String,
    default: '',
  },
  showFileUploadEntry: {
    type: Boolean,
    default: false,
  },
})

const emit = defineEmits([
  'update:open',
  'create',
  'update',
  'configure-policy',
  'reload-connectors',
  'start-ai-onboarding',
  'open-file-upload',
  'open-sql-dataset',
])

const form = reactive(createEmptyForm())
const isEditMode = computed(() => props.mode === 'edit')
const modalTitle = computed(() => (isEditMode.value ? t('编辑数据来源') : t('新增数据来源')))
const okText = computed(() => (isEditMode.value ? t('保存') : t('新增')))
const normalizedConnectorCatalog = computed(() => {
  const catalog = props.connectorCatalog && typeof props.connectorCatalog === 'object'
    ? props.connectorCatalog
    : {}
  const hasCatalogEntries = (Array.isArray(catalog.connectors) && catalog.connectors.length > 0)
    || (Array.isArray(catalog.api_providers) && catalog.api_providers.length > 0)
  return normalizeConnectorSupportMatrix(hasCatalogEntries
    ? catalog
    : { connectors: props.connectors || [] })
})
const normalizedConnectors = computed(() => normalizedConnectorCatalog.value.connectors || [])
const availableDatasourceTypeOptions = computed(() => {
  const seen = new Set()
  const allowed = new Set((props.allowedTypes || []).map(normalizeDatasourceType).filter(Boolean))
  const dynamic = normalizedConnectors.value
    .filter(item => !['file', 'document'].includes(String(item.category || '').toLowerCase()))
    .map((item) => {
      const type = normalizeDatasourceType(item.type)
      const category = String(item.category || '').toLowerCase()
      // 驱动尚未安装的数据库连接器在下拉框中保留可见但禁用，
      // 并标注“适配中”，避免用户选择后连接测试必然失败。
      const adapterPending = category !== 'api' && item.driver_status === 'unavailable'
      if (category === 'api') {
        // API provider identities are never datasource types.
        if (allowed.size && !allowed.has(API_DATASOURCE_TYPE)) return null
        if (seen.has(API_DATASOURCE_TYPE)) return null
        seen.add(API_DATASOURCE_TYPE)
        return { label: t('API 接口'), value: API_DATASOURCE_TYPE }
      }
      if (!type || seen.has(type)) return null
      if (allowed.size && !allowed.has(type)) return null
      seen.add(type)
      const baseLabel = type === API_DATASOURCE_TYPE ? t('API 接口') : item.label || item.name || item.type
      return {
        label: adapterPending ? t('{0} · 适配中', [baseLabel]) : baseLabel,
        value: type,
        disabled: adapterPending,
      }
    })
    .filter(Boolean)
    .sort((a, b) => Number(Boolean(a.disabled)) - Number(Boolean(b.disabled)))
  // 不要再退回前端硬编码的类型名单：那份名单和后端能力矩阵不是同一份事实源，
  // 拿不到矩阵时它会多给出后端没有的类型（选了必然连不上），又漏掉插件提供的
  // 类型（达梦、自定义连接器）。矩阵为空时如实显示"目录未加载"，让用户去刷新。
  return dynamic
})
const connectorCatalogUnavailable = computed(() => !normalizedConnectors.value.length)
const allowedDatasourceTypes = computed(() => new Set(
  availableDatasourceTypeOptions.value.map(option => normalizeDatasourceType(option.value)),
))
const normalizedType = computed(() => normalizeDatasourceType(form.type))
// 选中类型的连接器元数据 + 变更监测能力（事实源=后端 GET /data-access/connectors 的
// change_monitoring 块）；离线/无目录时 selectedConnector 为空，能力说明整块不渲染。
const selectedConnector = computed(() => (
  normalizedConnectors.value.find(item => normalizeDatasourceType(item.type) === normalizedType.value) || null
))
const selectedChangeMonitoring = computed(() => (
  normalizeChangeMonitoring(selectedConnector.value?.change_monitoring)
))
const selectedMonitoringSummaryRows = computed(() => (
  changeMonitoringSummaryRows(selectedConnector.value?.change_monitoring, {
    category: selectedConnector.value?.category,
  })
))
const apiConnector = computed(() => normalizedConnectors.value.find(item => (
  normalizeDatasourceType(item.type) === API_DATASOURCE_TYPE
  && String(item.category || '').toLowerCase() === 'api'
)))
const isApiDatasource = computed(() => isApiDatasourceType(normalizedType.value))
const userApiProviders = ref([])
const apiProviders = computed(() => {
  const candidates = [
    ...userApiProviders.value,
    ...(form.providerDefinitionSnapshot ? [form.providerDefinitionSnapshot] : []),
    ...(Array.isArray(normalizedConnectorCatalog.value.api_providers)
      ? normalizedConnectorCatalog.value.api_providers
      : []),
    ...(Array.isArray(apiConnector.value?.providers) ? apiConnector.value.providers : []),
  ]
  const seen = new Set()
  return candidates.filter((provider) => {
    const key = String(provider?.provider_key || '').trim().toLowerCase()
    if (!key || seen.has(key)) return false
    seen.add(key)
    return true
  })
})
const apiProviderOptions = computed(() => apiProviders.value.map(provider => ({
  label: provider.label || provider.name || provider.provider_key,
  value: provider.provider_key,
})))
const apiProviderCatalogUnavailable = computed(() => (
  props.connectorsLoading
  || Boolean(props.connectorsError)
  || !apiConnector.value
  || apiProviders.value.length === 0
))
const apiProviderCatalogMessage = computed(() => {
  if (props.connectorsLoading) return t('正在加载接口提供方')
  if (props.connectorsError) return t('连接器目录加载失败')
  if (!apiConnector.value) return t('连接器目录尚未加载')
  return t('暂无已配置接口提供方，请先配置')
})
const selectedApiProvider = computed(() => resolveApiProvider(form.providerKey))
const apiConnectorFields = computed(() => apiConnector.value?.form_schema?.fields || [])
const dynamicConnectorFields = computed(() => {
  if (!isApiDatasource.value) return connectorExtraFields.value
  const provider = selectedApiProvider.value
  return provider?.form_schema?.fields || []
})
const apiResources = ref([])
const apiSchemaFields = ref([])
const apiPreviewRows = ref([])
const apiResourceLoading = ref(false)
const apiTesting = ref(false)
const apiDiscovering = ref(false)
const apiStatusMessage = ref('')
const apiStatusType = ref('info')
const apiProviderModalOpen = ref(false)
const apiProviderEditing = ref(null)
const dbTesting = ref(false)
const dbStatusDetail = ref('')
const dbStatusMessage = ref('')
const dbStatusType = ref('info')
const apiResourceOptions = computed(() => apiResources.value.map(item => ({
  label: item.table_comment || item.name || item.table_name || item.resource_id || item.id,
  value: item.table_name || item.resource_id || item.id,
})))
const apiResourceSearch = ref('')
const filteredApiResourceOptions = computed(() => {
  const search = apiResourceSearch.value.trim().toLowerCase()
  if (!search) return apiResourceOptions.value
  return apiResourceOptions.value.filter(option => (
    String(option.label || '').toLowerCase().includes(search)
    || String(option.value || '').toLowerCase().includes(search)
  ))
})
/** 当前预览中的资源（与「是否接入」解耦：点行=预览，点方框=勾选接入）。 */
const apiActiveResourceId = ref('')
const apiPreviewError = ref('')
const apiResourcesSectionRef = ref(null)
const modalLayoutRef = ref(null)
let apiPreviewRequestSeq = 0
const apiActiveResourceOption = computed(() => (
  apiResourceOptions.value.find(option => option.value === apiActiveResourceId.value) || null
))
const apiDiscoveredResourceKeys = computed(() => new Set(apiResourceOptions.value.map(option => option.value)))
const apiSelectedDiscoveredCount = computed(() => (
  (Array.isArray(form.resourceIds) ? form.resourceIds : []).filter(value => apiDiscoveredResourceKeys.value.has(value)).length
))
const apiSavedUndiscoveredCount = computed(() => {
  if (!apiResourceOptions.value.length) return 0
  return (Array.isArray(form.resourceIds) ? form.resourceIds : [])
    .filter(value => !apiDiscoveredResourceKeys.value.has(value))
    .length
})
/** 下方预览 TAB：优先展示已勾选接入的资源；当前预览资源若未勾选也临时列一个，避免"看了却找不到"。 */
const apiPreviewTabs = computed(() => {
  const selected = apiResourceOptions.value.filter(option => form.resourceIds.includes(option.value))
  const active = apiActiveResourceOption.value
  if (active && !selected.some(option => option.value === active.value)) {
    return [active, ...selected]
  }
  return selected
})
const apiResourceSelectionSummary = computed(() => {
  if (!apiResourceOptions.value.length) {
    return form.resourceIds.length
      ? t('已选 {0} 个（待发现校验）', [form.resourceIds.length])
      : t('尚未发现资源')
  }
  return t('已选 {0}/{1}', [apiSelectedDiscoveredCount.value, apiResourceOptions.value.length])
})

function toggleApiResource(value) {
  if (!value) return
  const next = Array.isArray(form.resourceIds) ? [...form.resourceIds] : []
  const index = next.indexOf(value)
  if (index >= 0) next.splice(index, 1)
  else next.push(value)
  form.resourceIds = next
  if (next.includes(value)) {
    previewApiResource(value)
    return
  }
  // 取消的正好是当前预览资源：优先预览仍然选中的资源，否则回落到第一个发现结果。
  if (apiActiveResourceId.value === value) {
    const fallback = next.find(id => apiDiscoveredResourceKeys.value.has(id))
      || apiResourceOptions.value[0]?.value
      || ''
    if (fallback) previewApiResource(fallback)
    else clearApiPreview()
  }
}
function selectAllApiResources() {
  form.resourceIds = apiResourceOptions.value.map(item => item.value)
  const active = apiActiveResourceId.value
  const target = active && apiDiscoveredResourceKeys.value.has(active)
    ? active
    : apiResourceOptions.value[0]?.value || ''
  if (target) previewApiResource(target)
}

function clearApiResources() {
  form.resourceIds = []
  apiResourceSearch.value = ''
  clearApiPreview()
}
function clearApiPreview() {
  apiPreviewRequestSeq += 1
  apiActiveResourceId.value = ''
  form.resourceId = ''
  apiResourceLoading.value = false
  apiPreviewError.value = ''
  apiSchemaFields.value = []
  apiPreviewRows.value = []
}
function previewApiResource(value) {
  const target = String(value || '').trim()
  if (!target) {
    clearApiPreview()
    return
  }
  // 已加载过同一资源就不重复请求（出错时允许点击重试）。
  if (target === apiActiveResourceId.value && !apiPreviewError.value
    && (apiSchemaFields.value.length || apiPreviewRows.value.length)) {
    return
  }
  void loadApiResourceDetail(target)
}
/** 预览单元格：API 字段常是对象/数组（人员、选项），直接渲染会显示 [object Object]。 */
function formatApiPreviewCell(value) {
  if (value === null || value === undefined || value === '') return '—'
  if (Array.isArray(value)) {
    if (!value.length) return '[]'
    return value
      .map(item => {
        if (!item || typeof item !== 'object') return String(item)
        // 明道等选项字段是 [{key, value}]，显示 value 才有意义（否则是一串 JSON）。
        return item.fullname || item.name || item.title || item.text || item.label
          || (typeof item.value === 'string' ? item.value : '')
          || JSON.stringify(item)
      })
      .join('、')
  }
  if (typeof value === 'object') {
    const label = value.fullname || value.name || value.title || value.text || value.label
      || (typeof value.value === 'string' ? value.value : '')
      || ''
    return label ? String(label) : JSON.stringify(value)
  }
  return String(value)
}
const apiPreviewColumns = computed(() => apiSchemaFields.value
  .filter(field => String(field?.name || field?.field_id || '').trim())
  .map(field => {
    const title = field.display_name || field.comment || field.name || field.field_id
    const key = field.name || field.field_id
    return {
      title,
      dataIndex: key,
      key,
      width: apiPreviewColumnWidth(title, apiPreviewRows.value.map(row => formatApiPreviewCell(row[key]))),
      customRender: ({ text }) => {
        const value = formatApiPreviewCell(text)
        // 以文本展示 HTML/JSON 等来源内容，最多三行；悬停仍可查看完整原文。
        return h('span', { class: 'api-preview-cell', title: value }, value)
      },
    }
  }))
const genericApiConfigKeys = new Set([
  'provider_definition_id',
  'provider_definition_snapshot',
  'request',
  'response',
  'pagination',
  'incremental',
  'timeout',
  'connect_timeout',
  'read_timeout',
  'verify_tls',
  'headers',
  'query',
  'body',
])
const isRedisDatasource = computed(() => normalizedType.value === 'redis')
const isMongoDatasource = computed(() => normalizedType.value === 'mongodb')
const connectorIsRelational = (type) => {
  const normalized = normalizeDatasourceType(type)
  const connector = normalizedConnectors.value.find(item => normalizeDatasourceType(item.type) === normalized)
  return connector?.database_like === true
    || String(connector?.category || '').toLowerCase() === 'database'
    || isRelationalDatasourceType(normalized)
}
const isRelationalDatasource = computed(() => connectorIsRelational(normalizedType.value))
const isDmDatasource = computed(() => normalizedType.value === 'dm')
const connectorFormFields = computed(() => (selectedConnector.value?.form_schema?.fields || []).map(field => ({
  ...field,
  control: field.control || field.component || 'input',
})))
const fieldDefinition = key => connectorFormFields.value.find(field => field.key === key)
const requiresDatabaseField = computed(() => fieldDefinition('database')?.required ?? !isDmDatasource.value)
const requiresPasswordField = computed(() => Boolean(fieldDefinition('password')?.required && !isEditMode.value))
const schemaDatasourceTypes = ['postgresql', 'sqlserver', 'oracle', 'dm']
const showSchemaField = computed(() => schemaDatasourceTypes.includes(normalizedType.value) || Boolean(fieldDefinition('schema')))
// 只有真正读取 charset 的连接器才展示该字段（MySQL 系）。Oracle / PostgreSQL /
// SQL Server 不使用它，原来的 utf8mb4 占位符会让用户误以为要按 MySQL 填。
const charsetDatasourceTypes = ['mysql', 'polardb']
const showCharsetField = computed(() => charsetDatasourceTypes.includes(normalizedType.value))
const charsetPlaceholder = computed(() => (showCharsetField.value ? 'utf8mb4' : ''))
const defaultPortPlaceholder = computed(() => String(defaultPortForType(form.type) || ''))
const standardDatabaseFieldKeys = new Set([
  'host', 'port', 'database', 'schema', 'username', 'user', 'password',
  'charset', 'encoding', 'timeout', 'connect_timeout', 'dmsvc_path',
])
const connectorExtraFields = computed(() => (
  isApiDatasource.value
    ? []
    : connectorFormFields.value.filter(field => field?.key && !standardDatabaseFieldKeys.has(field.key))
))

function labelText(text, required = false) {
  return h('span', {
    class: ['field-label', required ? 'field-label--required' : 'field-label--optional'],
  }, [
    required ? h('i', '*') : null,
    h('span', text),
    required ? null : h('em', t('可选')),
  ])
}

function normalizeApiDatasourceIdentity(type, config = {}) {
  const sourceType = String(type || '').trim().toLowerCase()
  const normalizedType = normalizeDatasourceType(sourceType)
  if (normalizedType !== API_DATASOURCE_TYPE) {
    return {
      type: normalizedType,
      providerKey: '',
      providerVersion: '',
      protocol: '',
      providerConfig: {},
      providerDefinitionId: null,
      providerDefinitionSnapshot: null,
    }
  }
  const providerConfig = config?.provider_config && typeof config.provider_config === 'object'
    ? config.provider_config
    : config
  return {
    type: API_DATASOURCE_TYPE,
    providerKey: resolveApiProviderKey(sourceType, config),
    providerVersion: String(config?.provider_version || '1.0.0'),
    protocol: String(config?.protocol || 'rest_json'),
    providerConfig,
    providerDefinitionId: config?.provider_definition_id || null,
    providerDefinitionSnapshot: config?.provider_definition_snapshot || null,
  }
}

function resolveApiProvider(providerKey) {
  const key = String(providerKey || '').trim().toLowerCase()
  return apiProviders.value.find(provider => String(provider?.provider_key || '').trim().toLowerCase() === key)
}

function retryConnectorCatalog() {
  emit('reload-connectors')
}

function openApiProviderEditor(definition = null) {
  apiProviderEditing.value = definition ? { ...definition } : null
  apiProviderModalOpen.value = true
}

function handleApiProviderSaved(definition = {}) {
  const saved = definition?.data && typeof definition.data === 'object'
    ? definition.data
    : definition
  const key = String(saved.provider_key || '').trim().toLowerCase()
  if (!key) return
  userApiProviders.value = [
    ...userApiProviders.value.filter(item => String(item.provider_key || '').trim().toLowerCase() !== key),
    saved,
  ]
  form.providerKey = key
  form.providerVersion = String(saved.provider_version || '1')
  form.providerDefinitionId = saved.id || saved.provider_definition_id || null
  form.providerDefinitionSnapshot = saved
  form.protocol = saved.protocol || 'rest_json'
  form.dynamicConfig = {}
  resetApiDiscovery()
  emit('reload-connectors')
}

function compactConfigValues(values = {}) {
  return Object.fromEntries(Object.entries(values || {}).filter(([, value]) => (
    value !== '' && value !== undefined && value !== null
  )))
}

function serializeDynamicFieldValue(field, value) {
  if (field?.control !== 'json' || value === undefined || value === null || typeof value === 'string') {
    return value
  }
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}

function resetApiDiscovery() {
  form.resourceId = ''
  form.resourceIds = []
  apiResources.value = []
  apiResourceSearch.value = ''
  apiStatusMessage.value = ''
  clearApiPreview()
}

watch(() => props.open, (open) => {
  if (!open) return
  if (isEditMode.value) {
    hydrateFormFromDatasource(props.datasource)
  } else {
    resetForm()
    const preferred = normalizeDatasourceType(props.preferredType)
    if (preferred && allowedDatasourceTypes.value.has(preferred)) {
      form.type = preferred
    } else if (!allowedDatasourceTypes.value.has(form.type)) {
      form.type = availableDatasourceTypeOptions.value[0]?.value || ''
    }
  }
  // 上次操作可能把弹框内部滚到了「接入资源」；重新打开先回到顶部（基础信息），避免一进来就是半截表单。
  nextTick(() => {
    if (modalLayoutRef.value) modalLayoutRef.value.scrollTop = 0
  })
})

watch(() => props.datasource, (datasource) => {
  if (props.open && isEditMode.value) hydrateFormFromDatasource(datasource)
})

watch(() => form.type, (type, previousType) => {
  const port = String(form.port || '').trim()
  // 端口默认值跟随类型：空端口、或还停在「上一类型的默认端口」时改成新类型的默认端口。
  // 历史问题：表单初值写死 3306，切到 SQL Server 后仍留 3306，点了必连不上 1433。
  const previousDefault = previousType ? String(defaultPortForType(previousType) || '') : ''
  if (!port || (previousDefault && port === previousDefault)) {
    form.port = String(defaultPortForType(type) || '')
  }
  if (!form.charset) form.charset = 'utf8mb4'
  dbStatusMessage.value = ''
  dbStatusType.value = 'info'
  if (isApiDatasourceType(type)) hydrateApiConnectorDefaults()
  hydrateDynamicDefaults()
})

watch(() => form.providerKey, (providerKey, previousProviderKey) => {
  if (!isApiDatasource.value || !providerKey) return
  const provider = resolveApiProvider(providerKey)
  if (previousProviderKey && previousProviderKey !== providerKey) {
    form.dynamicConfig = {}
    resetApiDiscovery()
  }
  if (provider?.provider_version) form.providerVersion = String(provider.provider_version)
  if (provider?.protocol) form.protocol = String(provider.protocol)
  syncApiProviderDefinition(provider)
  hydrateDynamicDefaults()
})

watch(apiConnectorFields, () => {
  if (isApiDatasource.value) hydrateApiConnectorDefaults()
})

watch(dynamicConnectorFields, () => {
  if (isApiDatasource.value) hydrateDynamicDefaults()
})

watch(apiProviders, () => {
  if (!isApiDatasource.value) return
  hydrateApiProviderDefaults()
})

function hydrateApiProviderDefaults() {
  if (!form.providerKey && apiProviders.value.length) {
    form.providerKey = apiProviders.value[0].provider_key
  }
  if (form.providerKey) {
    const provider = resolveApiProvider(form.providerKey)
    if (provider?.provider_version && !form.providerVersion) {
      form.providerVersion = String(provider.provider_version)
    }
    if (provider?.protocol && !form.protocol) form.protocol = String(provider.protocol)
    syncApiProviderDefinition(provider)
  }
}

function syncApiProviderDefinition(provider) {
  if (!provider || typeof provider !== 'object') return
  form.providerDefinitionId = provider.id || provider.provider_definition_id || null
  form.providerDefinitionSnapshot = provider
}

function hydrateApiConnectorDefaults() {
  for (const field of apiConnectorFields.value) {
    if (field.key === 'protocol') {
      if (!form.protocol && field.default !== undefined) form.protocol = field.default
      continue
    }
    if (form.genericConfig[field.key] === undefined && field.default !== undefined) {
      form.genericConfig[field.key] = field.default
    }
  }
}

function hydrateDynamicDefaults() {
  for (const field of dynamicConnectorFields.value) {
    if (form.dynamicConfig[field.key] === undefined && field.default !== undefined) {
      form.dynamicConfig[field.key] = field.default
    }
  }
}

function createEmptyForm() {
  return {
    sourceId: null,
    name: '',
    type: 'mysql',
    description: '',
    tags: [],
    domain_tags: [],
    host: '',
    port: '3306',
    database: '',
    schema: '',
    dmsvc_path: '',
    username: '',
    password: '',
    charset: 'utf8mb4',
    timeout: 30,
    redisDb: 0,
    remark: '',
    providerKey: '',
    providerVersion: '1.0.0',
    providerDefinitionId: null,
    providerDefinitionSnapshot: null,
    protocol: 'rest_json',
    genericConfig: {},
    dynamicConfig: {},
    resourceId: '',
    resourceIds: [],
    existingConfig: {},
  }
}

function resetForm() {
  Object.assign(form, createEmptyForm())
  dbStatusMessage.value = ''
  dbStatusType.value = 'info'
  apiResources.value = []
  apiResourceSearch.value = ''
  apiStatusMessage.value = ''
  clearApiPreview()
}

function hydrateFormFromDatasource(datasource = {}) {
  // 同一个弹框实例可能连续编辑不同数据来源：先清掉上一次的「发现结果/预览/状态」，
  // 否则会串成"新数据来源却显示旧资源预览"。
  apiResources.value = []
  apiResourceSearch.value = ''
  apiStatusMessage.value = ''
  clearApiPreview()
  const config = datasource?.config || {}
  const sourceType = datasource?.type || config.type || 'mysql'
  const identity = normalizeApiDatasourceIdentity(sourceType, config)
  const type = identity.type || 'mysql'
  const connector = normalizedConnectors.value.find(item => normalizeDatasourceType(item.type) === type)
  const providerConfig = identity.providerConfig || {}
  const genericConfig = {}
  if (isApiDatasourceType(type)) {
    Object.assign(genericConfig, config.generic_config || {})
    for (const key of genericApiConfigKeys) {
      if (config[key] !== undefined && config[key] !== null) genericConfig[key] = config[key]
    }
    for (const field of apiConnectorFields.value) {
      if (field.key === 'protocol') continue
      if (genericConfig[field.key] === undefined && config[field.key] !== undefined) {
        genericConfig[field.key] = config[field.key]
      }
    }
  }
  const apiProviderFields = isApiDatasourceType(type)
    ? (apiProviders.value.find(provider => provider.provider_key === identity.providerKey)?.form_schema?.fields || [])
    : []
  Object.assign(form, createEmptyForm(), {
    sourceId: datasource?.id || datasource?.datasourceId || null,
    name: datasource?.name || config.name || '',
    type,
    description: datasource?.description || config.description || '',
    tags: Array.isArray(datasource?.tags) ? [...datasource.tags] : Array.isArray(config.tags) ? [...config.tags] : [],
    domain_tags: Array.isArray(datasource?.domain_tags) ? [...datasource.domain_tags] : [],
    host: config.host || datasource?.host || '',
    port: String(config.port || datasource?.port || defaultPortForType(type) || ''),
        database: config.database || config.db_name || datasource?.database || '',
        schema: config.schema || datasource?.schema || '',
        dmsvc_path: config.dmsvc_path || '',
        username: config.username || config.user || datasource?.username || '',
    password: config.password || datasource?.password || '',
    charset: config.charset || config.encoding || 'utf8mb4',
    timeout: Number(config.connect_timeout || config.timeout || datasource?.timeout || 30),
    redisDb: Number(config.db || datasource?.redisDb || 0),
    remark: config.remark || datasource?.remark || '',
    existingConfig: { ...config },
    providerKey: identity.providerKey,
    providerVersion: identity.providerVersion || '1.0.0',
    providerDefinitionId: identity.providerDefinitionId,
    providerDefinitionSnapshot: identity.providerDefinitionSnapshot,
    protocol: identity.protocol || 'rest_json',
    genericConfig,
    dynamicConfig: isApiDatasourceType(type)
      ? Object.fromEntries(apiProviderFields.map(field => [
        field.key,
        field.write_only ? '' : serializeDynamicFieldValue(field, providerConfig[field.key] ?? field.default ?? ''),
      ]))
      : Object.fromEntries((connector?.form_schema?.fields || [])
        .map(field => ({ ...field, control: field.control || field.component || 'input' }))
        .filter(field => field?.key && !standardDatabaseFieldKeys.has(field.key))
        .map(field => [
        field.key,
        field.write_only ? '' : serializeDynamicFieldValue(field, config[field.key] ?? field.default ?? ''),
        ])),
    resourceId: config.resource_id || datasource?.resource_id || '',
    // 多选接入以 resource_ids 为准（旧数据只有 resource_id，一起兼容并去重）。
    resourceIds: Array.from(new Set([
      ...(Array.isArray(config.resource_ids) ? config.resource_ids : []),
      config.resource_id || datasource?.resource_id || '',
    ].filter(Boolean))),
  })
  if (isApiDatasourceType(type)) {
    for (const field of apiConnectorFields.value) {
      if (field.key === 'protocol') continue
      if (form.genericConfig[field.key] === undefined && field.default !== undefined) {
        form.genericConfig[field.key] = field.default
      }
    }
    hydrateApiProviderDefaults()
  }
  hydrateDynamicDefaults()
}

function defaultPortForType(type) {
  const connector = normalizedConnectors.value.find(item => normalizeDatasourceType(item.type) === normalizeDatasourceType(type))
  if (connector?.default_port) return Number(connector.default_port)
  const ports = {
    mysql: 3306,
    polardb: 3306,
    postgresql: 5432,
    sqlserver: 1433,
    dm: 5236,
    oracle: 1521,
    mongodb: 27017,
    redis: 6379,
  }
  return ports[String(type || '').toLowerCase()] || ''
}

function validateForm() {
  const name = String(form.name || '').trim()
  if (!name) {
    message.warning(t('请输入数据来源名称'))
    return false
  }
  if (props.allowedTypes.length && !allowedDatasourceTypes.value.has(normalizedType.value)) {
    message.warning(t('当前入口不支持该数据来源类型'))
    return false
  }
  if (isRelationalDatasource.value && (!form.host || !form.port || (requiresDatabaseField.value && !form.database) || !form.username)) {
    message.warning(t('请填写完整的数据库连接信息'))
    return false
  }
  if (isRelationalDatasource.value && requiresPasswordField.value && !String(form.password || '').trim()) {
    message.warning(t('请输入数据库密码'))
    return false
  }
  const missingConnectorField = !isApiDatasource.value && connectorExtraFields.value.find(field => (
    field.required
    && !(field.write_only && isEditMode.value)
    && (form.dynamicConfig[field.key] === '' || form.dynamicConfig[field.key] === undefined || form.dynamicConfig[field.key] === null)
  ))
  if (missingConnectorField) {
    message.warning(t('请填写{0}', [missingConnectorField.label || missingConnectorField.key]))
    return false
  }
  if (isMongoDatasource.value && (!form.host || !form.port || !form.database)) {
    message.warning(t('请填写 MongoDB 主机、端口和数据库'))
    return false
  }
  if (isRedisDatasource.value && (!form.host || !form.port)) {
    message.warning(t('请填写 Redis 主机和端口'))
    return false
  }
  if (isApiDatasource.value) {
    if (!form.providerKey) {
      message.warning(t('请选择接口提供方'))
      return false
    }
    if (!form.providerDefinitionId) {
      message.warning(t('请先配置并选择接口提供方'))
      return false
    }
    const missingGeneric = apiConnectorFields.value.find(field => (
      field.key !== 'protocol'
      && field.required
      && !form.genericConfig[field.key]
    ))
    if (missingGeneric) {
      message.warning(t('请填写{0}', [missingGeneric.label || missingGeneric.key]))
      return false
    }
    const missing = dynamicConnectorFields.value.find(field => (
      field.required && !field.write_only && !form.dynamicConfig[field.key]
    ) || (
      field.required && field.write_only && !isEditMode.value && !form.dynamicConfig[field.key]
    ))
    if (missing) {
      message.warning(t('请填写{0}', [missing.label || missing.key]))
      return false
    }
    if (!isEditMode.value && !form.resourceIds.length) {
      message.warning(t('请测试连接并选择要接入的资源'))
      return false
    }
  }
  return true
}

function apiControlPayload(extra = {}) {
  const providerConfig = compactConfigValues(form.dynamicConfig)
  const genericConfig = compactConfigValues({
    ...form.genericConfig,
    protocol: form.protocol,
  })
  return {
    project_id: Number(props.projectId),
    ...(isEditMode.value && form.sourceId ? { datasource_id: Number(form.sourceId) } : {}),
    connector_type: 'http_api',
    provider_key: form.providerKey,
    provider_version: form.providerVersion || '1.0.0',
    provider_definition_id: form.providerDefinitionId,
    provider_definition_snapshot: form.providerDefinitionSnapshot,
    config: {
      ...genericConfig,
      provider_key: form.providerKey,
      provider_version: form.providerVersion || '1.0.0',
      provider_definition_id: form.providerDefinitionId,
      provider_definition_snapshot: form.providerDefinitionSnapshot,
      protocol: form.protocol || 'rest_json',
      provider_config: providerConfig,
    },
    ...extra,
  }
}

function apiConnectionErrorMessage(error, fallback) {
  const status = Number(error?.response?.status || error?.status || 0)
  const detail = error?.response?.data?.detail || error?.response?.data?.message
  if (status === 401) return t('目标系统认证失败，请检查 API 用户的密钥或认证方式。')
  if (status === 403) return t('目标系统拒绝访问，请在目标系统为 API 用户分配读取该资源的角色权限。')
  if (status === 404) return t('目标接口或资源不存在，请检查 API 根地址和请求路径。')
  if (detail) return String(detail)
  const raw = String(error?.message || '').trim()
  return raw && !/not valid json/i.test(raw) ? raw : fallback
}

async function testAndDiscoverApiSource() {
  if (apiTesting.value) return
  apiTesting.value = true
  apiDiscovering.value = true
  apiStatusMessage.value = ''
  apiPreviewError.value = ''
  try {
    const tested = await api.dataAccess.testApiSource(apiControlPayload())
    const testData = tested?.data || tested || {}
    if (testData.connected === false || testData.status === 'failed') {
      throw new Error(testData.message || t('接口连接失败'))
    }
    const response = await api.dataAccess.discoverApiSourceResources(apiControlPayload())
    const data = response?.data || response || {}
    apiResources.value = Array.isArray(data.resources) ? data.resources : []
    apiStatusType.value = 'success'
    apiStatusMessage.value = t('连接成功，发现 {0} 个资源', [apiResources.value.length])
    // 发现完成后立即预览：优先当前已选（且仍在本次发现结果里）的资源，否则第一个资源；
    // 这样用户不用再猜"为什么下面是空的"。
    const discoveredKeys = new Set(apiResourceOptions.value.map(option => option.value))
    const selectedExisting = (Array.isArray(form.resourceIds) ? form.resourceIds : [])
      .find(value => discoveredKeys.has(value)) || ''
    const activeExisting = apiActiveResourceId.value && discoveredKeys.has(apiActiveResourceId.value)
      ? apiActiveResourceId.value
      : ''
    const target = selectedExisting || activeExisting || apiResourceOptions.value[0]?.value || ''
    // 重新发现后强制重读一次（即使还是同一个资源，字段/样本也可能已变化）。
    if (target) void loadApiResourceDetail(target)
    else clearApiPreview()
    await nextTick()
    apiResourcesSectionRef.value?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
  } catch (error) {
    // 失败不清掉上一次的发现结果/选中项：用户改一个参数重试时不该丢上下文。
    apiStatusType.value = 'error'
    apiStatusMessage.value = apiConnectionErrorMessage(error, t('接口连接失败，请检查配置后重试。'))
  } finally {
    apiTesting.value = false
    apiDiscovering.value = false
  }
}

async function loadApiResourceDetail(resourceId) {
  const target = String(resourceId || '').trim()
  const requestSeq = ++apiPreviewRequestSeq
  apiActiveResourceId.value = target
  form.resourceId = target
  apiPreviewError.value = ''
  if (!target) {
    apiResourceLoading.value = false
    apiSchemaFields.value = []
    apiPreviewRows.value = []
    return
  }
  apiResourceLoading.value = true
  apiSchemaFields.value = []
  apiPreviewRows.value = []
  try {
    // 结构与样本分开请求：任一侧失败仍展示另一侧（旧实现两者绑在一个 try 里，
    // 结构读取失败时连样本也一起丢，用户看到的就是"预览什么都没有"）。
    const [schemaResult, previewResult] = await Promise.allSettled([
      api.dataAccess.fetchApiSourceSchema(apiControlPayload({ resource_id: target })),
      api.dataAccess.previewApiSource(apiControlPayload({ resource_id: target, limit: 10 })),
    ])
    if (requestSeq !== apiPreviewRequestSeq) return
    const failures = []
    let columns = []
    if (schemaResult.status === 'fulfilled') {
      const schema = schemaResult.value?.data || schemaResult.value || {}
      columns = Array.isArray(schema.columns) ? schema.columns : (Array.isArray(schema.fields) ? schema.fields : [])
    } else {
      failures.push(apiConnectionErrorMessage(schemaResult.reason, t('资源结构读取失败')))
    }
    let rows = []
    if (previewResult.status === 'fulfilled') {
      const preview = previewResult.value?.data || previewResult.value || {}
      rows = Array.isArray(preview.rows) ? preview.rows : []
      if (!columns.length && Array.isArray(preview.columns)) {
        columns = preview.columns
          .map(name => String(name || '').trim())
          .filter(Boolean)
          .map(name => ({ name, display_name: name }))
      }
    } else {
      failures.push(apiConnectionErrorMessage(previewResult.reason, t('受控样本读取失败')))
    }
    if (!columns.length && rows.length) {
      columns = Object.keys(rows[0] || {})
        .filter(name => name !== '__rowKey')
        .map(name => ({ name, display_name: name }))
    }
    apiSchemaFields.value = columns
    apiPreviewRows.value = rows.map((row, index) => ({
      ...row,
      __rowKey: row?.id || row?._id || index,
    }))
    apiPreviewError.value = failures.length ? failures.join('；') : ''
  } finally {
    if (requestSeq === apiPreviewRequestSeq) apiResourceLoading.value = false
  }
}

function relationalTestPayload() {
  const built = buildDatasourceUpdatePayload(form)
  return {
    project_id: Number(props.projectId),
    connector_type: built.type,
    config: built.config || {},
  }
}

async function testDatabaseConnection() {
  if (!validateRelationalConnectionFields()) return
  dbTesting.value = true
  dbStatusMessage.value = ''
  dbStatusDetail.value = ''
  try {
    const tested = await api.dataAccess.testDatabaseConnection(relationalTestPayload())
    const data = tested?.data || tested || {}
    if (data.connected === true) {
      dbStatusType.value = 'success'
      dbStatusMessage.value = t('连接成功（耗时 {0}ms）', [data.elapsed_ms ?? '-'])
    } else {
      dbStatusType.value = 'error'
      dbStatusMessage.value = data.message || t('连接失败，请检查连接参数')
      dbStatusDetail.value = data.detail || ''
    }
  } catch (error) {
    dbStatusType.value = 'error'
    dbStatusMessage.value = apiConnectionErrorMessage(error, t('连接测试失败，请检查连接参数后重试。'))
  } finally {
    dbTesting.value = false
  }
}

function validateRelationalConnectionFields() {
  if (isRelationalDatasource.value && (!form.host || !form.port || (requiresDatabaseField.value && !form.database) || !form.username)) {
    message.warning(t('请先填写完整的主机、端口、数据库和用户名'))
    return false
  }
  if (isRelationalDatasource.value && requiresPasswordField.value && !String(form.password || '').trim()) {
    message.warning(t('请先填写数据库密码'))
    return false
  }
  const missingConnectorField = connectorExtraFields.value.find(field => (
    field.required
    && !(field.write_only && isEditMode.value)
    && (form.dynamicConfig[field.key] === '' || form.dynamicConfig[field.key] == null)
  ))
  if (missingConnectorField) {
    message.warning(t('请先填写{0}', [missingConnectorField.label || missingConnectorField.key]))
    return false
  }
  if (isRedisDatasource.value && (!form.host || !form.port)) {
    message.warning(t('请先填写 Redis 主机和端口'))
    return false
  }
  if (isMongoDatasource.value && (!form.host || !form.port || !form.database)) {
    message.warning(t('请先填写 MongoDB 主机、端口和数据库'))
    return false
  }
  return true
}

function buildDatasourceUpdatePayload(currentForm = form) {
  const type = normalizeDatasourceType(currentForm.type || 'mysql')
  const baseConfig = {
    ...(currentForm.existingConfig || {}),
    name: currentForm.name,
    description: currentForm.description || '',
    remark: currentForm.remark || '',
  }

  if (connectorIsRelational(type)) {
    Object.assign(baseConfig, {
      host: currentForm.host,
      port: Number(currentForm.port || defaultPortForType(type) || 0),
      database: currentForm.database,
          schema: (schemaDatasourceTypes.includes(type) || Boolean(fieldDefinition('schema'))) ? currentForm.schema || '' : '',
          dmsvc_path: type === 'dm' ? currentForm.dmsvc_path || '' : '',
          username: currentForm.username,
      user: currentForm.username,
      password: currentForm.password,
      charset: currentForm.charset || 'utf8mb4',
      connect_timeout: Number(currentForm.timeout || 30),
      timeout: Number(currentForm.timeout || 30),
    })
    // SQL Server 不再写 config.driver：连接器已改用 pymssql（自带 FreeTDS），
    // 不存在需要用户指定的 ODBC 驱动名（旧字段会误导用户以为要装 msodbcsql18）。
    // feature/v3-2-0：实施自定义数据来源插件在 form_schema.fields 里声明的附加字段随包提交。
    Object.assign(baseConfig, compactConfigValues(currentForm.dynamicConfig || {}))
  } else if (type === 'mongodb') {
    Object.assign(baseConfig, {
      host: currentForm.host,
      port: Number(currentForm.port || 27017),
      database: currentForm.database,
      username: currentForm.username || '',
      user: currentForm.username || '',
      password: currentForm.password || '',
      timeout: Number(currentForm.timeout || 30),
    })
  } else if (type === 'redis') {
    Object.assign(baseConfig, {
      host: currentForm.host,
      port: Number(currentForm.port || 6379),
      password: currentForm.password || '',
      db: Number(currentForm.redisDb || 0),
      timeout: Number(currentForm.timeout || 30),
    })
  } else if (isApiDatasourceType(type)) {
    const existingApiConfig = currentForm.existingConfig || {}
    const existingProviderKey = resolveApiProviderKey(type, existingApiConfig)
    const providerChanged = Boolean(
      isEditMode.value
      && existingProviderKey
      && currentForm.providerKey
      && currentForm.providerKey !== existingProviderKey,
    )
    const apiRootKeys = new Set([
      ...genericApiConfigKeys,
      'name',
      'description',
      'remark',
      'secret_ref',
      'has_secret',
      'resource_id',
      'provider_key',
      'provider_version',
      'protocol',
      'provider_config',
    ])
    const providerFields = new Set(dynamicConnectorFields.value.map(field => field.key))
    const legacyProviderConfig = !providerChanged
      && existingApiConfig.provider_config
      && typeof existingApiConfig.provider_config === 'object'
      ? {}
      : providerChanged
        ? {}
        : Object.fromEntries(Object.entries(existingApiConfig).filter(([key]) => !apiRootKeys.has(key)))
    const changedProviderConfig = Object.fromEntries(Object.entries(currentForm.dynamicConfig || {}).filter(([, value]) => value !== ''))
    const providerConfig = compactConfigValues({
      ...legacyProviderConfig,
      ...(providerChanged ? {} : (existingApiConfig.provider_config || {})),
      ...changedProviderConfig,
    })
    for (const key of Object.keys(baseConfig)) {
      if (!apiRootKeys.has(key)) delete baseConfig[key]
    }
    for (const key of providerFields) delete baseConfig[key]
    if (providerChanged) {
      delete baseConfig.secret_ref
      delete baseConfig.has_secret
    }
    // 预览可能没点过（resourceId 为空），保存时用第一个勾选资源兜底，避免 resource_id 与 resource_ids 不一致。
    const primaryResourceId = currentForm.resourceId
      || (Array.isArray(currentForm.resourceIds) ? currentForm.resourceIds[0] : '')
      || ''
    Object.assign(baseConfig, compactConfigValues({
      provider_key: currentForm.providerKey,
      provider_version: currentForm.providerVersion || '1.0.0',
      provider_definition_id: currentForm.providerDefinitionId,
      provider_definition_snapshot: currentForm.providerDefinitionSnapshot,
      protocol: currentForm.protocol || 'rest_json',
      ...currentForm.genericConfig,
      provider_config: Object.fromEntries(Object.entries(providerConfig).filter(([, value]) => (
        value !== '' && value !== undefined && value !== null
      ))),
      ...(primaryResourceId ? { resource_id: primaryResourceId } : {}),
      ...(Array.isArray(currentForm.resourceIds) && currentForm.resourceIds.length
        ? { resource_ids: currentForm.resourceIds }
        : {}),
    }))
  }

  return {
    name: String(currentForm.name || '').trim(),
    type,
    description: currentForm.description || '',
    tags: Array.isArray(currentForm.tags) ? [...currentForm.tags] : [],
    domain_tags: Array.isArray(currentForm.domain_tags) ? [...currentForm.domain_tags] : [],
    config: baseConfig,
  }
}

function submit() {
  if (!validateForm()) return
  const name = String(form.name || '').trim()
  const payload = {
    ...form,
    name,
    resourceName: apiResourceOptions.value.find(item => item.value === form.resourceId)?.label,
    // 多选接入时每个资源有自己的名字：按 ID 传一份，避免所有绑定都写成数据来源名（真机：全是「会议」）。
    resourceNames: Object.fromEntries(
      apiResourceOptions.value.map(item => [item.value, item.label]),
    ),
    datasourcePayload: buildDatasourceUpdatePayload(form),
  }
  if (isEditMode.value) {
    emit('update', {
      ...payload,
      updatePayload: buildDatasourceUpdatePayload(form),
    })
  } else {
    emit('create', payload)
  }
}
</script>

<style scoped>
.datasource-modal-form {
  padding-top: 2px;
}

.datasource-modal-file-entry {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin: 0 0 12px;
  padding: 9px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
  color: #64748b;
  font-size: 12px;
}

.datasource-modal-required-hint {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 24px;
  margin: 0 0 10px;
  padding: 0 9px;
  border: 1px solid rgba(199, 210, 254, 0.72);
  border-radius: 999px;
  background: rgba(238, 242, 255, 0.72);
  color: #64748b;
  font-size: 12px;
  line-height: 1;
}

.datasource-modal-required-hint span {
  color: #ef4444;
  font-weight: 800;
}

.datasource-modal-required-hint em {
  font-style: normal;
  font-weight: 650;
}

.datasource-modal-layout {
  display: grid;
  grid-template-columns: minmax(260px, 330px) minmax(0, 1fr);
  gap: 16px;
  max-height: min(64vh, 620px);
  overflow-y: auto;
  padding-right: 2px;
}

/* API 数据来源：上排三栏（基础信息 / 接口配置 / 选择资源），下排整行放「资源预览」。
   用户口径：选择表放在表单右侧，下面放各个表（已选资源的预览 TAB）。 */
.datasource-modal-layout--api {
  /* 右侧「接入资源」选择表再放宽：360 → 420-500，资源名/ID 不再频繁截断；中间表单仍保留可用的两列宽度。 */
  grid-template-columns: minmax(220px, 280px) minmax(0, 1fr) minmax(440px, 560px);
  grid-template-rows: auto auto;
  /* 上排三卡约 574 + 预览 280 + gap 16 ≈ 870：上限给到 900，避免预览表格底部被裁掉只看到表头。 */
  max-height: min(78vh, 900px);
}

.datasource-modal-layout--api .datasource-modal-section--side {
  grid-column: 1;
  grid-row: 1;
  align-self: stretch;
  display: flex;
  flex-direction: column;
}

.datasource-modal-layout--api .datasource-modal-section--side .datasource-capability-panel {
  margin-bottom: auto;
}

.datasource-modal-layout--api .datasource-modal-section--main {
  grid-column: 2;
  grid-row: 1;
  /* 三张卡片拉到同一高度：避免中间「接口配置」卡片下方露出空白条。 */
  align-self: stretch;
}

.datasource-modal-layout--api .datasource-modal-section--resources {
  grid-column: 3;
  grid-row: 1;
  align-self: stretch;
  display: flex;
  flex-direction: column;
  margin-top: 0;
}

.datasource-modal-layout--api .datasource-modal-section--resources .api-resource-list {
  min-height: 0;
  /* 资源数量不能决定首排高度；长列表只在自身滚动，不把下方预览推走。 */
  flex: 0 0 auto;
  height: 320px;
  max-height: 320px;
  align-content: start;
  grid-auto-rows: max-content;
}

.datasource-modal-layout--api .datasource-modal-section--preview {
  grid-column: 1 / -1;
  grid-row: 2;
  margin-top: 0;
}

.datasource-modal-section {
  min-width: 0;
  padding: 14px 16px 8px;
  border: 1px solid rgba(226, 232, 240, 0.92);
  border-radius: 12px;
  background:
    linear-gradient(180deg, rgba(255, 255, 255, 0.92), rgba(248, 250, 255, 0.82));
  box-shadow: 0 14px 34px rgba(15, 23, 42, 0.055);
  backdrop-filter: blur(12px);
}

.datasource-modal-section--side {
  align-self: start;
  background:
    radial-gradient(circle at 0 0, rgba(99, 102, 241, 0.10), transparent 34%),
    linear-gradient(180deg, rgba(255, 255, 255, 0.9), rgba(248, 250, 252, 0.82));
}

.datasource-modal-section--main {
  align-self: start;
}

.datasource-modal-section-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
}

.datasource-modal-section-head strong {
  color: #0f172a;
  font-size: 14px;
  font-weight: 700;
  line-height: 20px;
}

.datasource-modal-section-head span {
  color: #94a3b8;
  font-size: 12px;
  font-weight: 650;
  white-space: nowrap;
}

.datasource-modal-grid {
  display: grid;
  grid-template-columns: repeat(12, minmax(0, 1fr));
  column-gap: 12px;
  row-gap: 4px;
}

.datasource-modal-grid--connection {
  grid-template-columns: repeat(12, minmax(0, 1fr));
  column-gap: 10px;
  row-gap: 2px;
}

.datasource-modal-grid :deep(.ant-form-item) {
  min-width: 0;
  margin-bottom: 10px;
}

.datasource-modal-grid--connection :deep(.ant-form-item) {
  margin-bottom: 8px;
}

.api-provider-catalog-state {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 4px;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.api-provider-actions {
  display: flex;
  gap: 4px;
  margin-top: 3px;
}

.api-source-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 4px;
}

.api-source-actions__hint {
  color: #94a3b8;
  font-size: 12px;
  line-height: 18px;
}

.datasource-connection-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 4px;
}

.datasource-connection-actions__hint {
  color: #94a3b8;
  font-size: 12px;
  line-height: 18px;
}

.datasource-modal-section--resources {
  align-self: start;
}

.datasource-modal-section--preview {
  display: flex;
  flex-direction: column;
  min-height: 280px;
}

.api-preview-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 0 0 10px;
}

.api-preview-tab {
  max-width: 220px;
  overflow: hidden;
  padding: 3px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #fff;
  color: #475569;
  font-size: 12px;
  line-height: 18px;
  text-overflow: ellipsis;
  white-space: nowrap;
  cursor: pointer;
}

.api-preview-tab:hover {
  border-color: #c7d2fe;
  background: #f8faff;
}

.api-preview-tab--active {
  border-color: #818cf8;
  background: #eef2ff;
  color: #4338ca;
  font-weight: 600;
}

.api-resource-usage-hint {
  margin: 0 0 8px;
  color: #94a3b8;
  font-size: 12px;
  line-height: 17px;
}

.api-resource-usage-hint--warn {
  margin: 8px 0 0;
  color: #b45309;
}

.api-resource-toolbar {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-bottom: 6px;
}

.api-resource-toolbar :deep(.ant-input-affix-wrapper) {
  flex: 1 1 auto;
  min-width: 0;
}

.api-resource-list {
  min-width: 0;
  max-height: 210px;
  overflow-y: auto;
  display: grid;
  gap: 4px;
  padding-right: 2px;
}

.api-resource-item {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border: 1px solid #e8edf3;
  border-radius: 7px;
  background: #fff;
  cursor: pointer;
  text-align: left;
  transition: border-color .14s ease, background .14s ease;
}

.api-resource-item:hover {
  border-color: #c7d2fe;
  background: #f8faff;
}

.api-resource-item--selected {
  border-color: #a5b4fc;
  background: #eef2ff;
}

/* 当前预览行与"是否接入"分开高亮：点行=预览，点方框=勾选 */
.api-resource-item--active {
  border-color: #6366f1;
  background: #e0e7ff;
  box-shadow: inset 0 0 0 1px rgba(99, 102, 241, 0.35);
}

.api-resource-item__preview-tag {
  flex: 0 0 auto;
  margin-left: auto;
  padding: 0 6px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 10.5px;
  line-height: 17px;
  white-space: nowrap;
}

.api-resource-item__check {
  flex: 0 0 auto;
  width: 16px;
  height: 16px;
  display: inline-grid;
  place-items: center;
  border: 1px solid #cbd5e1;
  border-radius: 4px;
  background: #fff;
  color: #fff;
  font-size: 11px;
  font-weight: 700;
  line-height: 1;
}

.api-resource-item--selected .api-resource-item__check {
  border-color: #4f46e5;
  background: #4f46e5;
}

.api-resource-item__body {
  min-width: 0;
  display: grid;
  gap: 1px;
}

.api-resource-item__body strong {
  min-width: 0;
  overflow: hidden;
  color: #0f172a;
  font-size: 12px;
  font-weight: 600;
  line-height: 17px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.api-resource-item__body em {
  min-width: 0;
  overflow: hidden;
  color: #94a3b8;
  font-size: 11px;
  font-style: normal;
  line-height: 15px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.api-resource-empty {
  margin: 0;
  padding: 14px 10px;
  border: 1px dashed #cbd5e1;
  border-radius: 8px;
  color: #94a3b8;
  font-size: 12px;
  line-height: 18px;
  text-align: center;
}

.datasource-modal-section-head .api-resource-preview__active {
  margin-left: 6px;
  color: #4f46e5;
  font-style: normal;
  font-weight: 500;
}

.api-resource-preview__loading {
  align-self: center;
  margin: 28px 0;
}

.api-resource-preview__error {
  margin: 4px 0 0;
}

.datasource-modal-section--preview :deep(.ant-table-wrapper) {
  min-width: 0;
}

.datasource-modal-section--preview :deep(.ant-table) {
  background: #fff;
  border-radius: 8px;
}

.datasource-modal-section--preview :deep(.ant-table-thead > tr > th) {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.datasource-modal-section--preview :deep(.api-preview-cell) {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
  max-height: 60px;
  line-height: 20px;
  overflow: hidden;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.datasource-writeback-help {
  margin-left: 8px;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

/* 能力说明：圆角卡片 + 背景色区分（不用左侧竖条装饰） */
.datasource-capability-panel {
  margin: 2px 0 10px;
  padding: 10px 12px;
  border-radius: 10px;
  background: #f6f8fc;
}

.datasource-capability-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}

.datasource-capability-head strong {
  color: #263248;
  font-size: 12px;
}

.datasource-capability-head span {
  color: #8b96aa;
  font-size: 11px;
}

.datasource-capability-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 4px;
}

.datasource-capability-list li {
  display: grid;
  grid-template-columns: 92px 1fr;
  gap: 8px;
  font-size: 12px;
  line-height: 18px;
}

.datasource-capability-label {
  color: #64748b;
}

.datasource-capability-value {
  color: #263248;
}

.datasource-capability-list li.is-ok .datasource-capability-value {
  color: #1f7a4d;
}

.datasource-capability-list li.is-warn .datasource-capability-value {
  color: #ad6812;
}

.datasource-capability-list li.is-muted .datasource-capability-value {
  color: #7a8599;
}

.datasource-modal-form :deep(.ant-form-item) {
  margin-bottom: 10px;
}

.datasource-modal-form :deep(.ant-form-item-label) {
  padding-bottom: 3px;
}

.datasource-modal-form :deep(.ant-form-item-label > label) {
  height: 20px;
  color: #1f2937;
  font-size: 13px;
  font-weight: 650;
}

.datasource-modal-form :deep(.ant-form-item-label > label::after) {
  display: none;
}

.field-label {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
}

.field-label i {
  color: #ef4444;
  font-style: normal;
  font-weight: 800;
  line-height: 1;
}

.field-label em {
  height: 17px;
  display: inline-flex;
  align-items: center;
  padding: 0 5px;
  border-radius: 999px;
  background: rgba(148, 163, 184, 0.10);
  color: #94a3b8;
  font-size: 10px;
  font-style: normal;
  font-weight: 650;
}

.datasource-modal-form :deep(.ant-input),
.datasource-modal-form :deep(.ant-input-affix-wrapper),
.datasource-modal-form :deep(.ant-input-number),
.datasource-modal-form :deep(.ant-select-selector) {
  min-height: 36px;
  border-color: rgba(203, 213, 225, 0.94);
  border-radius: 9px;
  background: rgba(255, 255, 255, 0.92);
  box-shadow: 0 1px 0 rgba(15, 23, 42, 0.02);
  transition: border-color .16s ease, box-shadow .16s ease, background-color .16s ease;
}

.datasource-modal-form :deep(.ant-input:hover),
.datasource-modal-form :deep(.ant-input-affix-wrapper:hover),
.datasource-modal-form :deep(.ant-input-number:hover),
.datasource-modal-form :deep(.ant-select-selector:hover) {
  border-color: rgba(129, 140, 248, 0.72);
}

.datasource-modal-form :deep(.ant-input:focus),
.datasource-modal-form :deep(.ant-input-focused),
.datasource-modal-form :deep(.ant-input-affix-wrapper-focused),
.datasource-modal-form :deep(.ant-input-number-focused),
.datasource-modal-form :deep(.ant-select-focused .ant-select-selector) {
  border-color: #818cf8;
  box-shadow: 0 0 0 3px rgba(129, 140, 248, 0.14);
  background: #fff;
}

.datasource-modal-form :deep(.ant-input-affix-wrapper .ant-input) {
  min-height: 0;
  border: 0;
  border-radius: 0;
  background: transparent;
  box-shadow: none;
}

.field-span-3 {
  grid-column: span 3;
}

.field-span-4 {
  grid-column: span 4;
}

.field-span-5 {
  grid-column: span 5;
}

.field-span-6 {
  grid-column: span 6;
}

.field-span-7 {
  grid-column: span 7;
}

.field-span-8 {
  grid-column: span 8;
}

.field-span-9 {
  grid-column: span 9;
}

.field-span-12 {
  grid-column: 1 / -1;
}

@media (max-width: 760px) {
  .datasource-modal-layout {
    grid-template-columns: 1fr;
    max-height: none;
    overflow: visible;
  }

  .datasource-modal-grid {
    grid-template-columns: 1fr;
  }

  .datasource-modal-grid--connection {
    grid-template-columns: 1fr;
  }

  .field-span-3,
  .field-span-4,
  .field-span-5,
  .field-span-6,
  .field-span-7,
  .field-span-8,
  .field-span-9,
  .field-span-12 {
    grid-column: 1 / -1;
  }

  .api-source-actions {
    grid-template-columns: 1fr;
  }

  .datasource-modal-layout--api .datasource-modal-section--side,
  .datasource-modal-layout--api .datasource-modal-section--main,
  .datasource-modal-layout--api .datasource-modal-section--resources,
  .datasource-modal-layout--api .datasource-modal-section--preview {
    grid-column: 1;
    grid-row: auto;
  }
}

/* 矮屏（≤1000px 高）：限制内容区高度，保证弹框上下都在视口内，内部滚动查看资源/预览。 */
@media (max-height: 1000px) and (min-width: 1181px) {
  .datasource-modal-layout--api {
    max-height: min(56vh, 540px);
  }
}

/* 中等宽度：上排退化为两栏（基础信息 + 接口配置），资源清单和预览各占整行 */
@media (max-width: 1180px) {
  .datasource-modal-layout--api {
    grid-template-columns: minmax(220px, 280px) minmax(0, 1fr);
  }

  .datasource-modal-layout--api .datasource-modal-section--side {
    grid-column: 1;
    grid-row: 1;
  }

  .datasource-modal-layout--api .datasource-modal-section--main {
    grid-column: 2;
    grid-row: 1;
  }

  .datasource-modal-layout--api .datasource-modal-section--resources {
    grid-column: 1 / -1;
    grid-row: 2;
  }

  .datasource-modal-layout--api .datasource-modal-section--preview {
    grid-column: 1 / -1;
    grid-row: 3;
  }
}
</style>

<style>
.workbench-datasource-modal .ant-modal-content {
  overflow: hidden;
  border: 1px solid rgba(226, 232, 240, 0.82);
  border-radius: 14px;
  background:
    radial-gradient(circle at 8% 0, rgba(99, 102, 241, 0.10), transparent 28%),
    radial-gradient(circle at 100% 18%, rgba(20, 184, 166, 0.08), transparent 24%),
    rgba(255, 255, 255, 0.96);
  box-shadow: 0 24px 72px rgba(15, 23, 42, 0.18);
}

.workbench-datasource-modal .ant-modal-header {
  margin-bottom: 8px;
  padding-bottom: 0;
  background: transparent;
}

.workbench-datasource-modal .ant-modal-title {
  color: #0f172a;
}

.datasource-modal-title {
  display: grid;
  gap: 5px;
}

.datasource-modal-title strong {
  color: #0f172a;
  font-size: 18px;
  font-weight: 760;
  line-height: 24px;
}

.datasource-modal-subtitle {
  color: #64748b;
  font-size: 12px;
  font-weight: 500;
  line-height: 18px;
}

.workbench-datasource-modal .ant-modal-body {
  padding-top: 0;
}

@media (max-width: 760px) {
  .workbench-datasource-modal .ant-modal-body {
    max-height: calc(100vh - 280px);
    overflow-x: hidden;
    overflow-y: auto;
  }
}

.workbench-datasource-modal .ant-modal-footer {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid rgba(226, 232, 240, 0.76);
}

.workbench-datasource-modal .ant-modal-footer .ant-btn {
  height: 34px;
  min-width: 70px;
  border-radius: 9px;
}

.workbench-datasource-modal .ant-modal-footer .ant-btn-primary {
  background: linear-gradient(135deg, #4f46e5, #7c3aed);
  border-color: transparent;
  box-shadow: 0 10px 22px rgba(79, 70, 229, 0.18);
}

</style>
