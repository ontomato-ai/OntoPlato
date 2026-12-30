<template>
  <aside
    class="resource-shell"
    :class="{ 'resource-shell--resource-hidden': !resourcePaneVisible }"
  >
    <!-- 资源栏头部的「刷新」与「收起/展开资源列表」按钮已删除（用户 2026-09-25）：
         刷新改到右栏顶部标签的右键菜单里；资源树不再需要收起开关。
         原来的 activity-bar 模块导航条也已删除，这里只保留当前模块的资源树。 -->
    <section
      v-if="resourcePaneVisible"
      class="resource-pane"
    >
      <!-- 数据来源的项目级入口（变更策略 / 建模范围 / 质量评估）已上提到「模块功能顶栏」
           （用户 2026-09-25：左树顶部那行撤掉，避免同一个动作在顶栏与树顶两处重复露出）。 -->
      <header
        v-if="paneHeadVisible && activeRailTab !== 'objects'"
        class="pane-head"
        :class="{ 'pane-head--knowledge': activeRailTab === 'knowledge' }"
        :data-onboarding="activeRailTab === 'knowledge' ? 'knowledge-pane-actions' : null"
        :data-ai-guide="activeRailTab === 'knowledge' ? 'knowledge-pane-actions' : null"
      >
        <div
          v-if="!railTabsWithoutPaneTitle.has(activeRailTab)"
          class="pane-title-block"
        >
          <strong>{{ activeRailLabel }}</strong>
        </div>
        <div class="pane-actions pane-input-actions">
          <template
            v-if="activeRailTab === 'objects'"
          >
          </template>
          <!-- 模块入口动作（上传/新增/一键建模…）不再放在资源树顶部：
               用户 2026-09-25 —— 创建类动作上提到右栏标签栏右侧的 + 下拉，
               项目级配置（变更策略/建模范围）挂到左栏「数据来源」菜单行，
               树里只留"看 / 筛 / 选"。数据来源模块的入口因此整块不在这里渲染。 -->
          <template
            v-for="action in activePrimaryActions"
            :key="action.key"
          >
            <template v-if="!(activeRailTab === 'objects' && ['ai-identify-ontology', 'ai-build-ontology'].includes(action.key))">
              <a-tooltip :title="action.tooltip">
                <button
                  class="pane-action-text"
                  :class="[action.className, { 'icon-only': action.iconOnly }]"
                  type="button"
                  :aria-label="action.ariaLabel || action.label"
                  @click="handlePrimaryAction(action)"
                >
                  <component :is="primaryActionIcon(action.iconKey)" />
                  <span v-if="!action.iconOnly" class="pane-action-label">{{ action.label }}</span>
                </button>
              </a-tooltip>
            </template>
          </template>

          <template v-if="activeRailTab === 'knowledge'">
            <a-tooltip :title="$t('让 AI 从知识资产、数据来源和当前本体中补充业务问题')">
              <button
                class="pane-action-text"
                type="button"
                :aria-label="$t('一键提取业务问题')"
                @click="emit('question-action', 'extract')"
              >
                <ThunderboltOutlined />
                <span class="pane-action-label">{{ $t('提取问题') }}</span>
              </button>
            </a-tooltip>
            <!-- 业务问题归到知识资产（用户 2026-09-25）：导入 / 手动新增跟着搬过来，
                 否则原「问答验证」模块退场后这两个入口会丢。 -->
            <a-dropdown
              trigger="click"
              placement="bottomRight"
            >
              <a-tooltip :title="$t('新增业务问题')">
                <button
                  type="button"
                  :aria-label="$t('新增业务问题')"
                >
                  <PlusOutlined />
                </button>
              </a-tooltip>
              <template #overlay>
                <a-menu>
                  <a-menu-item
                    key="import"
                    @click="emit('question-action', 'import')"
                  > {{ $t('导入问题') }} </a-menu-item>
                  <a-menu-item
                    key="create"
                    @click="emit('question-action', 'create')"
                  > {{ $t('手动新增') }} </a-menu-item>
                </a-menu>
              </template>
            </a-dropdown>
            <a-tooltip :title="$t('查看行业素材包')">
              <button
                class="pane-action-text pane-industry-entry"
                type="button"
                :aria-label="$t('行业素材')"
                @click="emit('knowledge-action', 'open-industry-packs')"
              >
                <BookOutlined />
                <span class="pane-action-label">{{ $t('行业素材') }}</span>
              </button>
            </a-tooltip>
          </template>
          <template v-else-if="activeRailTab === 'data'">
            <!-- 数据来源的创建/配置入口已上提（右栏标签栏 + / 左栏数据来源行 ⋯），树顶不再重复 -->
          </template>
          <template v-else-if="activeRailTab === 'questions'">
            <a-dropdown
              trigger="click"
              placement="bottomRight"
            >
              <a-tooltip :title="$t('新增业务问题')">
                <button
                  type="button"
                  :aria-label="$t('新增业务问题')"
                >
                  <PlusOutlined />
                </button>
              </a-tooltip>
              <template #overlay>
                <a-menu>
                  <a-menu-item
                    key="import"
                    @click="emit('question-action', 'import')"
                  > {{ $t('导入问题') }} </a-menu-item>
                  <a-menu-item
                    key="create"
                    @click="emit('question-action', 'create')"
                  > {{ $t('手动新增') }} </a-menu-item>
                </a-menu>
              </template>
            </a-dropdown>
          </template>
          <template v-else-if="activeRailTab === 'analyticsSemantics'">
            <a-tooltip :title="$t('新增问数语义')">
              <button
                type="button"
                :aria-label="$t('新增问数语义')"
                @click="emit('analytics-semantic-action', 'create')"
              >
                <PlusOutlined />
              </button>
            </a-tooltip>
          </template>
          <a-tooltip
            v-else-if="!activePrimaryActions.length"
            :title="$t('新增')"
          >
            <button
              type="button"
              @click="emit('tree-action', 'create')"
            >
              <PlusOutlined />
            </button>
          </a-tooltip>
        </div>
      </header>

      <div v-if="batchSelectMode" class="tree-toolbar batch-toolbar">
        <a-button size="small" @click="batchSelectAll">{{ $t('全选') }}</a-button>
        <a-button size="small" @click="batchInvertSelection">{{ $t('反选') }}</a-button>
        <!-- 本体锁定支持批量（用户 2026-10-01）：勾选多个域/对象/属性/关系后一次加锁或解锁。
             被上级锁定的项在解锁时会被后端挑出来放进 blocked（先解上级），前端不越级解锁。 -->
        <template v-if="activeRailTab === 'objects'">
          <a-button size="small" @click="batchLockOntology">{{ $t('锁定选中') }}</a-button>
          <a-button size="small" @click="batchUnlockOntology">{{ $t('解锁选中') }}</a-button>
        </template>
        <a-button size="small" type="primary" danger @click="confirmBatchDelete">{{ $t('确认删除') }}</a-button>
        <a-button size="small" @click="exitBatchSelectMode">{{ $t('取消') }}</a-button>
      </div>
      <div
        v-else
        class="tree-toolbar"
        :class="{
          'tree-toolbar--knowledge': activeRailTab === 'knowledge',
          'tree-toolbar--data': activeRailTab === 'data',
          'tree-toolbar--ontology': activeRailTab === 'objects',
        }"
      >
        <GovernanceResourceSearch
          v-model:value="treeSearchKeyword"
          :placeholder="activeRailTab === 'data' ? $t('搜索数据来源、表或字段') : $t('搜索资源')"
        />
        <template v-if="activeRailTab === 'data'">
          <div class="source-tree-filters">
            <a-checkbox v-model:checked="onlyModelingIncluded" class="source-tree-filter">{{ $t('仅看参与建模') }}</a-checkbox>
            <a-checkbox v-model:checked="onlyStructureChanges" class="source-tree-filter">{{ $t('仅看变更') }}</a-checkbox>
          </div>
        </template>
        <a-select
          v-if="activeRailTab === 'knowledge'"
          v-model:value="knowledgeReferenceFilter"
          class="knowledge-tree-filter"
          size="small"
          :options="knowledgeReferenceOptions"
        />
        <!-- 数据来源的批量删除已移到树列底部固定操作区（用户 2026-09-25：跟"选中/删除"的操作逻辑放在一起）；
             其它模块（本体模型）仍保留 ⋯ 菜单，因为那里还有"删除全部关系/属性/业务域"等多项。 -->
        
      </div>

      <div
        v-if="activeRailTab === 'data' && attributeSourceFieldCount"
        class="source-focus-bar"
      >
        <div class="source-focus-main">
          <span class="source-focus-count">{{ $t('来源 \u007b0\u007d/\u007b1\u007d', [activeAttributeSourceIndex + 1, attributeSourceFieldCount]) }}</span>
          <strong>{{ activeAttributeSourceField.tableName }}.{{ activeAttributeSourceField.fieldName }}</strong>
          <span class="source-focus-type">{{ activeAttributeSourceField.mappingLabel || $t('字段映射') }}</span>
        </div>
        <div class="source-focus-actions">
          <a-tooltip :title="$t('上一个来源字段')">
            <button
              type="button"
              :aria-label="$t('上一个来源字段')"
              @click="emit('source-focus-prev')"
            >
              <LeftOutlined />
            </button>
          </a-tooltip>
          <a-tooltip :title="$t('下一个来源字段')">
            <button
              type="button"
              :aria-label="$t('下一个来源字段')"
              @click="emit('source-focus-next')"
            >
              <RightOutlined />
            </button>
          </a-tooltip>
        </div>
      </div>

      <div
        ref="resourceTreeHostRef"
        class="resource-tree"
        :class="`resource-tree--${activeRailTab}`"
      >
        <div
          v-if="resourceLoading"
          class="tree-empty"
        > {{ $t('正在加载项目资源...') }} </div>
        <div
          v-else-if="!visibleTreeData.length"
          class="tree-empty tree-empty-guide"
        >
          <strong>{{ sourceTreeEmptyFilterMessage || activeTreeEmptyGuide.title }}</strong>
          <p v-if="!sourceTreeEmptyFilterMessage">{{ activeTreeEmptyGuide.description }}</p>
          <p v-else-if="onlyModelingIncluded">{{ $t('取消「仅看参与建模」可查看范围外的资源。') }}</p>
          <div
            v-if="activeTreeEmptyGuide.actions.length && !sourceTreeEmptyFilterMessage"
            class="tree-empty-actions"
          >
            <button
              v-for="action in activeTreeEmptyGuide.actions"
              :key="action.key"
              type="button"
              @click="handleEmptyGuideAction(action.action)"
            >
              <UploadOutlined v-if="action.icon === 'upload'" />
              <ThunderboltOutlined v-else-if="action.icon === 'thunderbolt'" />
              <PlusOutlined v-else />
              {{ action.label }}
            </button>
          </div>
        </div>
        <div
          v-else-if="activeRailTab === 'data'"
          class="datasource-group-list"
        >
          <section
            v-for="datasource in visibleTreeData"
            :key="getTreeNodeKey(datasource)"
            class="datasource-group"
            :class="{
              'is-expanded': isDataNodeExpanded(datasource),
              'is-selected': containsSelectedDataNode(datasource),
              'is-selected-directly': isSelectedDataNode(datasource),
            }"
          >
            <div
              class="datasource-group-header"
              :data-node-key="getTreeNodeKey(datasource)"
              data-node-type="datasource"
              :class="{ 'is-structure-focused': sourceChangeFocus?.key === getTreeNodeKey(datasource) }"
            >
              <template v-if="datasource.structurePlaceholder">
                <button v-if="datasource.children.length" type="button" class="datasource-expand-button" :aria-expanded="isDataNodeExpanded(datasource)" :aria-label="$t('展开或收起数据来源')" @click="event => toggleDataNode(datasource, event)"><RightOutlined /></button>
                <span class="datasource-group-identity source-structure-placeholder">{{ datasource.alias || datasource.title }}</span>
                <div class="datasource-group-actions"><SourceStructureMarkers :marker="datasource.structureChange" @open="emit('open-structure-changes', $event)" /></div>
              </template>
              <template v-else>
              <label
                v-if="batchSelectMode"
                class="batch-checkbox"
                @click.stop
              >
                <input
                  type="checkbox"
                  :checked="batchCheckedKeys.includes(String(getTreeNodeKey(datasource)))"
                  @change="toggleBatchCheck(getTreeNodeKey(datasource))"
                />
              </label>
              <button
                type="button"
                class="datasource-expand-button"
                :class="{ expanded: isDataNodeExpanded(datasource) }"
                :aria-label="isDataNodeExpanded(datasource) ? $t('收起数据来源 \u007b0\u007d', [getTreeNodeTitle(datasource)]) : $t('展开数据来源 \u007b0\u007d', [getTreeNodeTitle(datasource)])"
                :aria-expanded="isDataNodeExpanded(datasource)"
                @click="event => toggleDataNode(datasource, event)"
              >
                <RightOutlined class="datasource-chevron" />
              </button>
              <button
                type="button"
                class="datasource-group-identity"
                :title="getDataNodeIdentityTooltip(datasource)"
                @click="event => emit('tree-title-click', datasource, event)"
              >
                <strong class="datasource-group-name">{{ getTreeNodeTitle(datasource) }}</strong>
              </button>
              <div class="datasource-group-actions">
                <SourceStructureMarkers :marker="datasource.structureChange" @open="emit('open-structure-changes', $event)" />
                <a-dropdown
                  trigger="click"
                  placement="bottomRight"
                >
                  <a-tooltip :title="$t('更多数据来源操作')">
                    <button
                      type="button"
                      class="datasource-more-button"
                      data-tree-row-action="true"
                      :aria-label="$t('\u007b0\u007d 更多操作', [getTreeNodeTitle(datasource)])"
                      @click.stop
                    >
                      <EllipsisOutlined />
                    </button>
                  </a-tooltip>
                  <template #overlay>
                    <a-menu class="datasource-action-menu">
                      <template
                        v-for="action in datasource.detail?.actions || []"
                        :key="action.key"
                      >
                        <a-menu-divider v-if="action.groupStart" />
                        <a-menu-item
                          :disabled="action.disabled"
                          :title="datasourceActionTooltip(action)"
                          :class="{
                            'datasource-action-menu-item--danger': action.danger,
                          }"
                          @click="handleDatasourceMenuAction(action, datasource)"
                        >
                          <span>{{ action.label }}</span>
                        </a-menu-item>
                      </template>
                    </a-menu>
                  </template>
                </a-dropdown>
              </div>
              <!-- 第二行：类型、质量摘要、表数、建模范围与变更徽标。 -->
              <div class="datasource-group-subline">
                <span class="datasource-group-subline-meta">{{ getDatasourceGroupMeta(datasource) }}</span>
                <span class="datasource-group-subline-badges">
                  <SourceTreeStatusIcon
                    kind="scope"
                    :scope="datasource.modelingScope"
                    :readonly="!modelingScopeCanEdit"
                    data-tree-row-action="true"
                    @activate="event => emit('modeling-scope-action', datasource, event)"
                  />
                  <a-tooltip
                    v-if="shouldShowTreeChangeBadge(datasource) && dataBatchTreeChangeSummary(datasource).activeTotal"
                    placement="right"
                    :title="getTreeChangeBadgeTitle(dataBatchTreeChangeSummary(datasource))"
                  >
                    <span
                      class="tree-change-badge"
                      :class="{ risk: dataBatchTreeChangeSummary(datasource).high }"
                      :aria-label="$t('资源存在待处理变更')"
                    >
                      {{ getTreeChangeBadgeLabel(dataBatchTreeChangeSummary(datasource)) }}
                    </span>
                  </a-tooltip>
                  <a-tooltip
                    v-if="excludedSourceCount(datasource) > 0"
                    placement="right"
                    :title="$t('已标记为不需要的表/Sheet：点击查看并恢复')"
                  >
                    <button
                      type="button"
                      class="tree-change-badge tree-excluded-badge"
                      :aria-label="$t('已移除的表')"
                      @click.stop="event => emit('open-excluded-tables', datasource, event)"
                    > {{ $t('已移除 \u007b0\u007d 表', [excludedSourceCount(datasource)]) }} </button>
                  </a-tooltip>
                  <!-- 类型待复核 / 身份就绪徽标（2026-10-11）：已移到名字下面独立一行
                       （`.datasource-group-readiness-badges`），不再挤在标题行。 -->
                </span>
              </div>
              <!-- 就绪徽标独立成行（用户 2026-10-11 截图反馈）：最多 2 条，其余折叠成 +N -->
              <div
                v-if="getTreeReadinessBadges(datasource).length"
                class="datasource-group-readiness-badges"
              >
                <a-tooltip
                  v-for="readinessBadge in getTreeReadinessBadges(datasource).slice(0, 2)"
                  :key="readinessBadge.key"
                  placement="right"
                  :title="readinessBadge.tooltip"
                >
                  <button
                    type="button"
                    class="tree-readiness-badge"
                    :class="[`tree-readiness-badge--${readinessBadge.kind}`, readinessBadge.kind === 'type-review' ? 'tree-type-review-badge' : `tree-identity-badge tree-identity-badge--${readinessBadge.kind}`]"
                    data-tree-row-action="true"
                    :aria-label="readinessBadge.label"
                    @click.stop="event => emit(readinessBadge.action, datasource, event)"
                  >
                    {{ readinessBadge.label }}
                  </button>
                </a-tooltip>
                <a-tooltip
                  v-if="getTreeReadinessOverflowBadges(datasource).length"
                  placement="right"
                  :title="readinessOverflowTooltip(datasource)"
                >
                  <span class="tree-readiness-badge tree-readiness-badge--more">
                    +{{ getTreeReadinessOverflowBadges(datasource).length }}
                  </span>
                </a-tooltip>
              </div>
              </template>
            </div>

            <div
              v-if="isDataNodeExpanded(datasource)"
              class="datasource-table-list"
            >
              <div
                v-if="!datasource.children?.length"
                class="datasource-table-empty"
              > {{ $t('暂无已识别的表') }} </div>
              <article
                v-for="table in datasource.children || []"
                v-else
                :key="getTreeNodeKey(table)"
                class="datasource-table-group"
                :class="{
                  'is-expanded': isDataNodeExpanded(table),
                  'is-selected': containsSelectedDataNode(table),
                }"
              >
                <div
                  class="datasource-table-row"
                  :class="{
                    'is-selected-directly': isSelectedDataNode(table),
                    'is-multi-selected': isSourceTableMultiSelected(table),
                    'is-structure-focused': sourceChangeFocus?.key === getTreeNodeKey(table),
                  }"
                  :data-node-key="getTreeNodeKey(table)"
                  data-node-type="table"
                  @contextmenu="event => !table.structurePlaceholder && openTableContextMenu(event, table)"
                >
                  <template v-if="table.structurePlaceholder">
                    <span class="source-structure-placeholder">{{ table.alias || table.title }}</span>
                    <SourceStructureMarkers :marker="table.structureChange" @open="emit('open-structure-changes', $event)" />
                  </template>
                  <template v-else>
                  <button
                    v-if="table.children?.length"
                    type="button"
                    class="datasource-table-expand-button"
                    :class="{ expanded: isDataNodeExpanded(table) }"
                    :aria-label="isDataNodeExpanded(table) ? $t('收起表 \u007b0\u007d', [getTreeNodeTitle(table)]) : $t('展开表 \u007b0\u007d', [getTreeNodeTitle(table)])"
                    :aria-expanded="isDataNodeExpanded(table)"
                    @click="event => toggleDataNode(table, event)"
                  >
                    <RightOutlined class="datasource-chevron" />
                  </button>
                  <span
                    v-else
                    class="datasource-table-expand-spacer"
                  />
                  <button
                    type="button"
                    class="datasource-table-identity"
                    :title="getDataNodeIdentityTooltip(table)"
                    @click="event => emit('tree-title-click', table, event)"
                  >
                    <strong>{{ getTreeNodeTitle(table) }}</strong>
                    <span class="datasource-table-subline">
                      <a-tooltip
                        v-if="getTreeNodeSubtitle(table)"
                        placement="right"
                        :title="getTreeNodeSubtitle(table)"
                      >
                        <span class="datasource-table-alias">
                          {{ compactTreeSubtitle(getTreeNodeSubtitle(table)) }}
                        </span>
                      </a-tooltip>
                      <span
                        v-else
                        class="datasource-table-alias is-empty"
                      >
                        -
                      </span>
                      <!-- 每表数据量（2026-11-06）：精确 / 估算 / 接口回报 / 未知分开表达；
                           空表显示为中性徽标，不是错误也不是阻断。 -->
                      <a-tooltip
                        v-if="table.rowCountLabel"
                        placement="right"
                        :title="table.rowCountTooltip || table.rowCountLabel"
                      >
                        <span
                          class="datasource-table-rowcount"
                          :class="`is-${table.rowCountState || table.rowCountKind || 'unknown'}`"
                        >
                          {{ table.rowCountLabel }}
                        </span>
                      </a-tooltip>
                    </span>
                  </button>
                   <SourceStructureMarkers :marker="table.structureChange" @open="emit('open-structure-changes', $event)" />
                  <SourceTreeStatusIcon
                    kind="scope"
                    :scope="table.modelingScope"
                    :readonly="!modelingScopeCanEdit"
                    data-tree-row-action="true"
                    @activate="event => emit('modeling-scope-action', table, event)"
                  />
                  <a-tooltip
                    v-if="shouldShowTreeChangeBadge(table) && dataBatchTreeChangeSummary(table).activeTotal"
                    placement="right"
                    :title="getTreeChangeBadgeTitle(dataBatchTreeChangeSummary(table))"
                  >
                    <span
                      class="tree-change-badge"
                      :class="{ risk: dataBatchTreeChangeSummary(table).high }"
                      :aria-label="$t('资源存在待处理变更')"
                    >
                      {{ getTreeChangeBadgeLabel(dataBatchTreeChangeSummary(table)) }}
                    </span>
                  </a-tooltip>
                  <!-- 类型待复核 / 身份就绪徽标（2026-10-11）：已移到表名的第二行
                       （`.datasource-table-readiness-badges`），不再挤在表名行。 -->
                  <a-tooltip :title="$t('预览数据')">
                    <button
                      type="button"
                      class="datasource-table-preview"
                      data-tree-row-action="true"
                      :aria-label="$t('预览数据')"
                      @click.stop="event => emit('open-table-data-preview', table, event)"
                    >
                      <EyeOutlined />
                    </button>
                  </a-tooltip>
                  </template>
                </div>

                <!-- 就绪徽标独立成行（用户 2026-10-11 截图反馈）：跟在表名行下面，可换行、最多 2 条 + `+N` -->
                <div
                  v-if="!table.structurePlaceholder && getTreeReadinessBadges(table).length"
                  class="datasource-table-readiness-badges"
                >
                  <a-tooltip
                    v-for="readinessBadge in getTreeReadinessBadges(table).slice(0, 2)"
                    :key="readinessBadge.key"
                    placement="right"
                    :title="readinessBadge.tooltip"
                  >
                    <button
                      type="button"
                      class="tree-readiness-badge"
                      :class="[`tree-readiness-badge--${readinessBadge.kind}`, readinessBadge.kind === 'type-review' ? 'tree-type-review-badge' : `tree-identity-badge tree-identity-badge--${readinessBadge.kind}`]"
                      data-tree-row-action="true"
                      :aria-label="readinessBadge.label"
                      @click.stop="event => emit(readinessBadge.action, table, event)"
                    >
                      {{ readinessBadge.label }}
                    </button>
                  </a-tooltip>
                  <a-tooltip
                    v-if="getTreeReadinessOverflowBadges(table).length"
                    placement="right"
                    :title="readinessOverflowTooltip(table)"
                  >
                    <span class="tree-readiness-badge tree-readiness-badge--more">
                      +{{ getTreeReadinessOverflowBadges(table).length }}
                    </span>
                  </a-tooltip>
                </div>

                <div
                  v-if="!table.structurePlaceholder && isDataNodeExpanded(table)"
                  class="datasource-field-list"
                >
                  <div
                    v-for="field in visibleTableFields(table)"
                    :key="getTreeNodeKey(field)"
                    class="datasource-field-row"
                    :class="{
                      'is-selected': isSelectedDataNode(field),
                      'is-source-related': isAttributeSourceField(field),
                      'is-source-active': isActiveAttributeSourceField(field),
                      'is-structure-focused': sourceChangeFocus?.key === getTreeNodeKey(field),
                    }"
                    :draggable="!field.structurePlaceholder"
                    :data-node-key="getTreeNodeKey(field)"
                    data-node-type="field"
                    @dragstart="event => !field.structurePlaceholder && emit('tree-node-drag-start', field, event)"
                  >
                    <template v-if="field.structurePlaceholder">
                      <span class="source-structure-placeholder">{{ field.alias || field.title }}</span>
                      <SourceStructureMarkers :marker="field.structureChange" @open="emit('open-structure-changes', $event)" />
                    </template>
                    <template v-else>
                    <span class="datasource-field-icon">
                      <FileTextOutlined />
                    </span>
                    <button
                      type="button"
                      class="datasource-field-identity"
                      :title="getDataNodeIdentityTooltip(field)"
                      @click="event => emit('tree-title-click', field, event)"
                    >
                      <strong>{{ getTreeNodeTitle(field) }}</strong>
                      <span
                        v-if="isFieldPrimaryKey(field)"
                        class="datasource-field-pk"
                        :title="$t('主键字段')"
                      >PK</span>
                      <a-tooltip
                        v-if="getTreeNodeSubtitle(field)"
                        placement="right"
                        :title="getTreeNodeSubtitle(field)"
                      >
                        <span>{{ compactTreeSubtitle(getTreeNodeSubtitle(field)) }}</span>
                      </a-tooltip>
                    </button>
                    <SourceStructureMarkers :marker="field.structureChange" @open="emit('open-structure-changes', $event)" />
                    <SourceTreeStatusIcon
                      kind="scope"
                      :scope="field.modelingScope"
                      :readonly="!modelingScopeCanEdit"
                      data-tree-row-action="true"
                      @activate="event => emit('modeling-scope-action', field, event)"
                    />
                    <SourceTreeStatusIcon
                      kind="mapping"
                      :status="isTreeFieldIgnored(field) ? 'ignored' : isTreeFieldMapped(field) ? 'mapped' : ''"
                      :focused="isAttributeSourceField(field)"
                      :title="getTreeFieldSourceTooltip(field)"
                      @activate="event => emit('tree-mapping-chip-click', field, event)"
                    />
                    <span
                      v-if="isActiveAttributeSourceField(field)"
                      class="tree-source-current-chip"
                    > {{ $t('当前') }} </span>
                    </template>
                  </div>
                  <button
                    v-if="fieldOverflowRemaining(table) > 0"
                    type="button"
                    class="datasource-field-overflow-toggle"
                    @click="toggleFieldOverflow(table)"
                  >
                    {{ isFieldOverflowExpanded(table) ? $t('收起多余字段') : $t('展开剩余 \u007b0\u007d 个字段', [fieldOverflowRemaining(table)]) }}
                  </button>
                </div>
              </article>
            </div>
          </section>
          <!-- 多选表 → 一键映射为本体对象（用户 2026-09-29）：Ctrl/⌘ 点击表名累积多选，
               跨数据来源也可以；右键任意一张已选表即对整批操作。 -->
          <div
            v-if="selectedSourceTableKeys.length"
            class="source-table-selection-bar"
            role="status"
          >
            <span class="source-table-selection-count">{{ $t('已选 \u007b0\u007d 张表', [selectedSourceTableKeys.length]) }}</span>
            <span class="source-table-selection-hint">{{ $t('Ctrl/⌘ 点击可继续加选，右键可整批操作') }}</span>
            <button
              type="button"
              class="source-table-selection-map"
              :disabled="!sourceTableMapEnabled"
              :title="sourceTableMapEnabled ? '' : $t('当前账号没有管理数据来源的权限')"
              @click="emit('map-selected-source-tables')"
            > {{ $t('映射为本体对象') }} </button>
            <button
              type="button"
              class="source-table-selection-clear"
              @click="emit('clear-source-table-selection')"
            > {{ $t('清空') }} </button>
          </div>
        </div>
        <!-- 知识资产：顶级分类做成和数据来源同语言的卡片区块——伸缩箭头在卡片内，
             素材行在同一张卡片里展开，不再有 a-tree 外面那一列伸缩/缩进图标
             （2026-09-19 用户要求：父子关系与伸缩样式都和数据来源保持一致）。 -->
        <div
          v-else-if="activeRailTab === 'knowledge'"
          class="knowledge-group-list"
        >
          <section
            v-for="group in visibleTreeData"
            :key="getTreeNodeKey(group)"
            class="knowledge-group"
            :class="{
              'is-expanded': isDataNodeExpanded(group),
              'is-selected': containsSelectedDataNode(group),
              'is-selected-directly': isSelectedDataNode(group),
            }"
          >
            <div
              class="knowledge-group-header"
              :data-node-key="getTreeNodeKey(group)"
              data-node-type="knowledge-group"
            >
              <button
                type="button"
                class="knowledge-group-expand"
                :class="{ expanded: isDataNodeExpanded(group) }"
                :aria-label="isDataNodeExpanded(group) ? $t('收起\u007b0\u007d', [getTreeNodeTitle(group)]) : $t('展开\u007b0\u007d', [getTreeNodeTitle(group)])"
                :aria-expanded="isDataNodeExpanded(group)"
                @click="event => toggleDataNode(group, event)"
              >
                <RightOutlined class="knowledge-group-chevron" />
              </button>
              <button
                type="button"
                class="knowledge-group-identity"
                :title="getDataNodeIdentityTooltip(group)"
                @click="event => emit('tree-title-click', group, event)"
              >
                <span class="knowledge-group-icon">
                  <ApartmentOutlined v-if="knowledgeIconKey(group) === 'object'" />
                  <TagsOutlined v-else-if="knowledgeIconKey(group) === 'knowledge'" />
                  <BulbOutlined v-else-if="knowledgeIconKey(group) === 'rule'" />
                  <BranchesOutlined v-else-if="knowledgeIconKey(group) === 'relation'" />
                  <PartitionOutlined v-else-if="knowledgeIconKey(group) === 'flow'" />
                  <BookOutlined v-else />
                </span>
                <strong class="knowledge-group-name">{{ getTreeNodeTitle(group) }}</strong>
              </button>
              <div class="knowledge-group-actions">
                <a-tooltip
                  v-if="isKnowledgeEditableGroup(group)"
                  :title="$t('新增\u007b0\u007d', [getTreeNodeTitle(group)])"
                >
                  <button
                    type="button"
                    data-tree-row-action="true"
                    :aria-label="$t('新增知识')"
                    @click.stop="event => emit('knowledge-row-action', 'create_knowledge_asset', group, event)"
                  >
                    <PlusOutlined />
                  </button>
                </a-tooltip>
              </div>
              <!-- 第二行：分类说明 + 素材条数（对齐数据来源区块的 subline） -->
              <div class="knowledge-group-subline">
                <span class="knowledge-group-desc">{{ group.subtitle }}</span>
                <span
                  class="knowledge-group-count"
                  :class="{ 'has-items': knowledgeGroupCount(group) > 0 }"
                >
                  {{ getTreeNodeMetaText(group) }}
                </span>
              </div>
            </div>

            <div
              v-if="isDataNodeExpanded(group)"
              class="knowledge-asset-list"
            >
              <p
                v-if="!(group.children || []).length"
                class="knowledge-asset-empty"
              > {{ $t('暂无\u007b0\u007d', [getTreeNodeTitle(group)]) }}
              </p>
              <article
                v-for="asset in group.children || []"
                :key="getTreeNodeKey(asset)"
                class="knowledge-asset-row"
                :class="{ 'is-selected-directly': isSelectedDataNode(asset) }"
                :data-node-key="getTreeNodeKey(asset)"
                data-node-type="knowledge-asset"
              >
                <label
                  v-if="batchSelectMode"
                  class="batch-checkbox"
                  @click.stop
                >
                  <input
                    type="checkbox"
                    :checked="batchCheckedKeys.includes(String(getTreeNodeKey(asset)))"
                    @change="toggleBatchCheck(getTreeNodeKey(asset))"
                  />
                </label>
                <span class="knowledge-asset-icon">
                  <ApartmentOutlined v-if="knowledgeIconKey(asset) === 'object'" />
                  <TagsOutlined v-else-if="knowledgeIconKey(asset) === 'knowledge'" />
                  <BulbOutlined v-else-if="knowledgeIconKey(asset) === 'rule'" />
                  <BranchesOutlined v-else-if="knowledgeIconKey(asset) === 'relation'" />
                  <PartitionOutlined v-else-if="knowledgeIconKey(asset) === 'flow'" />
                  <BookOutlined v-else />
                </span>
                <button
                  type="button"
                  class="knowledge-asset-identity"
                  :title="asset.title"
                  @click="event => emit('tree-title-click', asset, event)"
                >
                  <strong class="knowledge-asset-name">{{ asset.title }}</strong>
                  <span
                    v-if="asset.summary"
                    class="knowledge-asset-summary"
                  >
                    {{ compactTreeSubtitle(asset.summary) }}
                  </span>
                </button>
                <a-tooltip
                  placement="right"
                  :title="getKnowledgeStatusTooltip(asset)"
                >
                  <span
                    :class="knowledgeStatusChipClass(asset)"
                    :aria-label="$t('知识状态：\u007b0\u007d', [asset.knowledgeStatusLabel || $t('候选')])"
                  >
                    {{ asset.knowledgeStatusLabel || $t('候选') }}
                  </span>
                </a-tooltip>
                <span
                  v-if="isKnowledgeEditableAsset(asset)"
                  class="knowledge-asset-actions"
                >
                  <a-tooltip :title="$t('编辑知识')">
                    <button
                      type="button"
                      data-tree-row-action="true"
                      :aria-label="$t('编辑知识')"
                      @click.stop="event => emit('knowledge-row-action', 'edit_knowledge_asset', asset, event)"
                    >
                      <EditOutlined />
                    </button>
                  </a-tooltip>
                  <a-tooltip :title="$t('删除知识')">
                    <button
                      type="button"
                      data-tree-row-action="true"
                      :aria-label="$t('删除知识')"
                      @click.stop="event => emit('knowledge-row-action', 'delete_knowledge_asset', asset, event)"
                    >
                      <DeleteOutlined />
                    </button>
                  </a-tooltip>
                </span>
              </article>
            </div>
          </section>
        </div>
        <!-- 用户 2026-09-29：本体对象树改成「每域一张卡片」——每个域一棵小树、外面包卡片。
             这样域行/对象行/属性行的现有标记与全部交互（展开/选中/逐行操作/批量/映射标签）都不用动，
             只是把「一棵大树」拆成「每域一棵小树 + 卡片外壳」，视觉与数据来源树一致。 -->
        <OntologyModelTree
          v-else
          :domains="visibleTreeData"
          :expanded-keys="activeExpandedKeys"
          :selected-keys="selectedKeysForTree"
          :checkable="batchSelectMode"
          :checked-keys="batchCheckedKeys"
          @check="handleTreeCheck"
          @expand="({ domain, keys }) => handleDomainTreeExpand(domain, keys)"
          @select="keys => emit('tree-select', keys)"
        >
          <template #row="node">
            <span
              class="tree-node-title"
              :class="[
                `tree-node-title--${getTreeNodeType(node)}`,
                {
                  'tree-node-title--draggable': getTreeNodeType(node) === 'field',
                  'tree-node-title--rule-navigation': isRuleNavigationNode(node),
                  'tree-node-title--source-related': isAttributeSourceField(node),
                  'tree-node-title--source-active': isActiveAttributeSourceField(node),
                },
              ]"
              :draggable="(node.nodeType || node.dataRef?.nodeType) === 'field'"
              :data-node-key="(node.key || node.dataRef?.key)"
              :data-node-type="(node.nodeType || node.dataRef?.nodeType)"
              @click.capture="event => emit('tree-title-click', node, event)"
              @dragstart="event => emit('tree-node-drag-start', node, event)"
            >
              <span
                v-if="shouldShowTreeDomainColor(node)"
                class="tree-domain-color-mark"
                :style="{ '--tree-domain-color': getTreeNodeDomainColor(node) }"
              />
              <span
                v-if="shouldShowTreeNodeIcon(node)"
                class="tree-node-icon"
                :class="`tree-node-icon--${getTreeNodeType(node)}`"
              >
                <DatabaseOutlined
                  v-if="getTreeNodeIconKey(node) === 'datasource'"
                  key="tree-datasource"
                />
                <ApartmentOutlined
                  v-else-if="getTreeNodeIconKey(node) === 'table'"
                  key="tree-table"
                />
                <FileTextOutlined
                  v-else-if="getTreeNodeIconKey(node) === 'field'"
                  key="tree-field"
                />
                <BranchesOutlined
                  v-else-if="getTreeNodeIconKey(node) === 'relation'"
                  key="tree-relation"
                />
                <ApartmentOutlined
                  v-else-if="getTreeNodeIconKey(node) === 'object'"
                  key="tree-object"
                />
                <BulbOutlined
                  v-else-if="getTreeNodeIconKey(node) === 'rule'"
                  key="tree-rule"
                />
                <PartitionOutlined
                  v-else-if="getTreeNodeIconKey(node) === 'flow'"
                  key="tree-flow"
                />
                <ProfileOutlined
                  v-else-if="getTreeNodeIconKey(node) === 'question'"
                  key="tree-question"
                />
                <TagsOutlined
                  v-else-if="getTreeNodeIconKey(node) === 'semantic'"
                  key="tree-semantic"
                />
                <BookOutlined
                  v-else
                  key="tree-default"
                />
              </span>
              <span
                class="tree-node-label"
                :class="{ 'tree-node-label--object': isTreeNodeObject(node) }"
              >
                <span class="tree-main">
                  <span
                    v-if="getTreeNodeTypeBadgeLabel(node)"
                    class="tree-node-type-badge"
                    :class="`tree-node-type-badge--${getTreeNodeTypeBadgeKey(node)}`"
                    :title="getTreeNodeTypeBadgeTitle(node)"
                    :aria-label="getTreeNodeTypeBadgeTitle(node)"
                  >
                    {{ getTreeNodeTypeBadgeLabel(node) }}
                  </span>
                  <span
                    class="tree-node-name"
                    :title="getTreeNodeTitle(node)"
                  >
                    {{ getTreeNodeTitle(node) }}
                  </span>
                  <!-- 用户 2026-09-29：域行太单薄 —— 在域名称下面单独起一行，统计该域的对象总数与属性总数。 -->
                  <span
                    v-if="getTreeNodeType(node) === 'ontology-domain'"
                    class="tree-node-domain-stats"
                    :title="treeDomainStatsText(node)"
                  >
                    {{ treeDomainStatsText(node) }}
                  </span>
                  <!-- 用户 2026-09-25：对象行分两行 —— 中文名在上（上面那行），英文名（class_name）在下。 -->
                  <span
                    v-if="isTreeNodeObject(node) && treeObjectEnglishName(node)"
                    class="tree-node-en"
                    :title="treeObjectEnglishName(node)"
                  >
                    {{ treeObjectEnglishName(node) }}
                  </span>
                  <em
                    v-if="shouldShowTreeNodeMetaText(node)"
                    :class="{ 'tree-node-meta--knowledge-asset': getTreeNodeType(node) === 'knowledge-asset' }"
                  >
                    {{ getTreeNodeMetaText(node) }}
                  </em>
                </span>
                <a-tooltip
                  v-if="getTreeNodeSubtitle(node)"
                  placement="right"
                  :title="getTreeNodeSubtitle(node)"
                >
                  <span class="tree-node-subtitle tree-field-alias">
                    {{ compactTreeSubtitle(getTreeNodeSubtitle(node)) }}
                  </span>
                </a-tooltip>
              </span>
              <span
                v-if="getTreeNodeType(node) === 'business-question'"
                class="tree-question-priority"
                :class="`tree-question-priority--${getBusinessQuestionPriority(node)}`"
              >
                {{ getBusinessQuestionPriorityLabel(node) }}
              </span>
              <span
                v-if="getTreeNodeType(node) === 'business-question'"
                class="tree-row-actions tree-row-actions--question"
              >
                <a-tooltip :title="$t('编辑业务问题')">
                  <button
                    type="button"
                    data-tree-row-action="true"
                    :aria-label="$t('编辑业务问题')"
                    @click.stop="event => emit('question-action', 'edit', node, event)"
                  >
                    <EditOutlined />
                  </button>
                </a-tooltip>
                <a-tooltip :title="$t('删除业务问题')">
                  <button
                    type="button"
                    data-tree-row-action="true"
                    :aria-label="$t('删除业务问题')"
                    @click.stop="event => emit('question-action', 'delete', node, event)"
                  >
                    <DeleteOutlined />
                  </button>
                </a-tooltip>
              </span>
              <a-tooltip
                v-if="getTreeNodeType(node) === 'field'"
                placement="right"
                :title="getTreeFieldSourceTooltip(node)"
              >
                <button
                  type="button"
                  class="tree-mapping-chip"
                  :class="{
                    mapped: isTreeFieldMapped(node),
                    ignored: isTreeFieldIgnored(node),
                    focused: isAttributeSourceField(node),
                  }"
                  :aria-label="getTreeFieldSourceTooltip(node)"
                  @click.stop="event => emit('tree-mapping-chip-click', node, event)"
                >
                  <span class="tree-mapping-dot" />
                </button>
              </a-tooltip>
              <span
                v-if="isActiveAttributeSourceField(node)"
                class="tree-source-current-chip"
              > {{ $t('当前') }} </span>
              <a-tooltip
                v-if="shouldShowTreeChangeBadge(node) && getTreeChangeSummary(node).activeTotal"
                placement="right"
                :title="getTreeChangeBadgeTitle(getTreeChangeSummary(node))"
              >
                <span
                  class="tree-change-badge"
                  :class="{ risk: getTreeChangeSummary(node).high }"
                  :aria-label="$t('资源存在待处理变更')"
                >
                  {{ getTreeChangeBadgeLabel(getTreeChangeSummary(node)) }}
                </span>
              </a-tooltip>
              <!-- 本体锁定标记（用户 2026-10-01）：自身锁 = 实心徽标，随上级锁 = 浅色徽标。
                   口径：docs/architecture/2026-10-01-本体锁定与写门禁口径.md。 -->
              <span
                v-if="isOntologyActionNode(node) && isOntologyNodeLocked(node)"
                class="tree-lock-chip"
                :class="`tree-lock-chip--${ontologyNodeLockState(node).state?.scope || 'self'}`"
                :title="ontologyNodeLockTitle(node)"
                :aria-label="ontologyNodeLockTitle(node)"
              >
                <LockOutlined />
                <span class="tree-lock-chip__text">{{ ontologyNodeLockState(node).state?.scope === 'self' ? $t('已锁定') : $t('随上级锁') }}</span>
              </span>
              <!-- 知识资产 rail 的「已引」徽标与数量徽标已随卡片式区块一起搬到
                   .knowledge-group-* / .knowledge-asset-* 模板里，这里不再重复渲染。 -->
              <!-- 数据来源节点的行内快捷操作已移除：数据来源节点只出现在「数据来源」rail 的扁平列表里，
                   那些操作在行尾「更多」菜单中（走 datasourceActionRegistry 的下划线 key），
                   而这里的 a-tree 模板永远不会渲染数据来源节点（映射树/知识树都不产出该类型），
                   原先这段 emit 的连字符 key 与 handleDrawerAction 的下划线 key 也对不上。 -->
              <span
                v-if="getTreeNodeType(node) === 'table'"
                class="tree-row-actions tree-row-actions--table"
              >
                <a-tooltip :title="$t('预览数据')">
                  <button
                    type="button"
                    data-tree-row-action="true"
                    :aria-label="$t('预览数据')"
                    @click.stop="event => emit('open-table-data-preview', node, event)"
                  >
                    <EyeOutlined />
                  </button>
                </a-tooltip>
              </span>
              <span
                v-else-if="isAnalyticsSemanticGroup(node) || isAnalyticsSemanticAsset(node)"
                class="tree-row-actions tree-row-actions--semantic"
              >
                <a-tooltip
                  v-if="isAnalyticsSemanticGroup(node)"
                  :title="$t('新增\u007b0\u007d', [getTreeNodeTitle(node)])"
                >
                  <button
                    type="button"
                    data-tree-row-action="true"
                    :aria-label="$t('新增问数语义')"
                    @click.stop="event => emit('analytics-semantic-action', 'create', node, event)"
                  >
                    <PlusOutlined />
                  </button>
                </a-tooltip>
                <a-tooltip
                  v-if="isAnalyticsSemanticAsset(node)"
                  :title="$t('编辑问数语义')"
                >
                  <button
                    type="button"
                    data-tree-row-action="true"
                    :aria-label="$t('编辑问数语义')"
                    @click.stop="event => emit('analytics-semantic-action', 'edit', node, event)"
                  >
                    <EditOutlined />
                  </button>
                </a-tooltip>
                <a-tooltip
                  v-if="isAnalyticsSemanticAsset(node)"
                  :title="$t('删除问数语义')"
                >
                  <button
                    type="button"
                    data-tree-row-action="true"
                    :aria-label="$t('删除问数语义')"
                    @click.stop="event => emit('analytics-semantic-action', 'delete', node, event)"
                  >
                    <DeleteOutlined />
                  </button>
                </a-tooltip>
              </span>
              <span
                v-else-if="isOntologyActionNode(node)"
                class="tree-row-actions tree-row-actions--ontology"
              >
                <a-tooltip
                  v-if="getTreeNodeType(node) === 'ontology-domain'"
                  :title="$t('新建本体对象')"
                >
                  <button
                    type="button"
                    data-tree-row-action="true"
                    :aria-label="$t('新建本体对象')"
                    @click.stop="event => emit('ontology-tree-row-action', 'create', node, event)"
                  >
                    <PlusOutlined />
                  </button>
                </a-tooltip>
                <a-tooltip
                  v-if="isManagedOntologyDomain(node)"
                  :title="$t('新增子域')"
                >
                  <button
                    type="button"
                    data-tree-row-action="true"
                    :aria-label="$t('新增子域')"
                    @click.stop="event => emit('ontology-tree-row-action', 'create-domain', node, event)"
                  >
                    <FolderAddOutlined />
                  </button>
                </a-tooltip>
                <a-tooltip
                  v-else-if="getTreeNodeType(node) === 'ontology-relation-group'"
                  :title="$t('新建本体关系')"
                >
                  <button
                    type="button"
                    data-tree-row-action="true"
                    :aria-label="$t('新建本体关系')"
                    @click.stop="event => emit('ontology-tree-row-action', 'create', node, event)"
                  >
                    <PlusOutlined />
                  </button>
                </a-tooltip>
                <a-tooltip
                  v-if="getTreeNodeType(node) === 'ontology-object'"
                  :title="$t('新增属性')"
                >
                  <button
                    type="button"
                    data-tree-row-action="true"
                    :aria-label="$t('新增属性')"
                    @click.stop="event => emit('ontology-tree-row-action', 'create-attribute', node, event)"
                  >
                    <PlusOutlined />
                  </button>
                </a-tooltip>
                <a-tooltip
                  v-if="getTreeNodeType(node) === 'ontology-object' || getTreeNodeType(node) === 'ontology-relation' || getTreeNodeType(node) === 'ontology-attribute'"
                  :title="$t('查看详情')"
                >
                  <button
                    type="button"
                    data-tree-row-action="true"
                    :aria-label="$t('查看详情')"
                    @click.stop="event => emit('ontology-tree-row-action', 'view', node, event)"
                  >
                    <FileTextOutlined />
                  </button>
                </a-tooltip>
                <!-- 用户 2026-11-25：属性行的「打开映射规则」图标已删除，
                     映射规则的查看与编辑统一走手动建模画布。 -->
                <a-tooltip
                  v-if="isManagedOntologyDomain(node) || getTreeNodeType(node) === 'ontology-object' || getTreeNodeType(node) === 'ontology-relation' || getTreeNodeType(node) === 'ontology-attribute'"
                  :title="$t('编辑')"
                >
                  <button
                    type="button"
                    data-tree-row-action="true"
                    :aria-label="$t('编辑')"
                    @click.stop="event => emit('ontology-tree-row-action', getTreeNodeType(node) === 'ontology-domain' ? 'edit-domain' : (getTreeNodeType(node) === 'ontology-attribute' ? 'edit-attribute' : 'edit'), node, event)"
                  >
                    <EditOutlined />
                  </button>
                </a-tooltip>
                <a-tooltip
                  v-if="isManagedOntologyDomain(node) || getTreeNodeType(node) === 'ontology-object' || getTreeNodeType(node) === 'ontology-relation' || getTreeNodeType(node) === 'ontology-attribute'"
                  :title="ontologyNodeLockTitle(node)"
                >
                  <button
                    type="button"
                    data-tree-row-action="true"
                    :data-lock-action="ontologyNodeLockState(node).locked ? 'unlock' : 'lock'"
                    :aria-label="ontologyNodeLockTitle(node)"
                    @click.stop="event => handleOntologyLockToggle(node, event)"
                  >
                    <LockOutlined v-if="!ontologyNodeLockState(node).locked" />
                    <UnlockOutlined v-else />
                  </button>
                </a-tooltip>
                <a-tooltip
                  v-if="isManagedOntologyDomain(node) || getTreeNodeType(node) === 'ontology-object' || getTreeNodeType(node) === 'ontology-relation' || getTreeNodeType(node) === 'ontology-attribute'"
                  :title="$t('删除')"
                >
                  <button
                    type="button"
                    data-tree-row-action="true"
                    :aria-label="$t('删除')"
                    @click.stop="event => emit('ontology-tree-row-action', getTreeNodeType(node) === 'ontology-domain' ? 'delete-domain' : (getTreeNodeType(node) === 'ontology-attribute' ? 'delete-attribute' : 'delete'), node, event)"
                  >
                    <DeleteOutlined />
                  </button>
                </a-tooltip>
              </span>
            </span>
          </template>
        </OntologyModelTree>
      </div>
          <!-- 本体模型底部固定操作区（用户 2026-09-25：按数据来源页的模式来）：
           一键建模＝主体（实心主按钮，左半），发布＝次级（右半），中间一条竖分割线。
           「一键建模」原本在本体树顶部的 pane-head 里，现下移到这里，避免两处重复；
           顶部只保留「更多建模方式」下拉（识别本体/直接映射等其它入口仍在其中）。 -->
      <div
        v-if="activeRailTab === 'objects'"
        class="tree-action-bar"
        role="toolbar"
        data-onboarding="ontology-action-bar"
        data-ai-guide="ontology-action-bar"
        :aria-label="$t('本体模型操作')"
      >
        <!-- 用户 2026-09-25：鼠标挪到「一键建模」上时浮出**其它建模方式**（AI 直映建模 / 无数据建模 / 手动建模），
             可在浮框里直接选择；按钮本身点下去仍是"一键建模"（主路径不变）。
             这三项是从本体树顶部「更多建模方式」整批搬来的，一项没丢。 -->
        <a-dropdown
          :trigger="['hover']"
          placement="topLeft"
          overlay-class-name="ontology-modeling-dropdown-overlay"
        >
          <button
            type="button"
            class="tree-action-bar-btn is-primary"
            :aria-label="$t('一键建模')"
            :title="$t('AI 建模：让 AI 基于数据来源、知识和业务问题完整生成或更新本体模型（悬停可选择其它建模方式）')"
            @click.stop="handleOneClickModeling"
          >
            <ThunderboltOutlined />
            <span>{{ $t('AI 建模') }}</span>
            <!-- 用户 2026-09-25：加一个三角形，提示"鼠标挪上来还有别的建模方式"。 -->
            <DownOutlined class="tree-action-bar-caret" />
          </button>
          <template #overlay>
            <a-menu class="ontology-modeling-menu">
              <a-menu-item @click="handleQuickModeling">
                <span class="ontology-modeling-step-index">⇄</span>
                <span class="ontology-modeling-step-copy">
                  <strong>{{ $t('AI 直映建模') }}</strong>
                  <small>{{ $t('AI 对话式，1:1 直映') }}</small>
                </span>
              </a-menu-item>
              <a-menu-item @click="handleNoDataModeling">
                <span class="ontology-modeling-step-index">+</span>
                <span class="ontology-modeling-step-copy">
                  <strong>{{ $t('无数据建模') }}</strong>
                  <small>{{ $t('无源数据，快速建出可验证本体') }}</small>
                </span>
              </a-menu-item>
              <a-menu-item @click="handleManualModeling">
                <span class="ontology-modeling-step-index">✎</span>
                <span class="ontology-modeling-step-copy">
                  <strong>{{ $t('手动建模') }}</strong>
                  <small>{{ $t('确定性工作台 · 空白或按 Schema 预填') }}</small>
                </span>
              </a-menu-item>
            </a-menu>
          </template>
        </a-dropdown>
        <button
          type="button"
          class="tree-action-bar-btn"
          :aria-label="$t('发布本体版本')"
          :title="$t('提交当前草稿并进入发布流程')"
          @click.stop="emit('module-action', 'publish-version')"
        >
          <CloudUploadOutlined />
          <span>{{ $t('发布') }}</span>

        </button>
        <!-- 用户 2026-10-10 二次调整：**这里曾经补过一颗「版本」按钮，现按要求去掉** ——
             「发布检查」与「版本与发布」已合并成同一个宿主弹框的两个顶级 TAB，
             看版本从「发布」进去切 TAB 即可，树底部不再并列第二颗。 -->
      </div>
      <!-- 项目级操作在数据来源树底部直接打开。建模范围沿用现有权限判定。 -->
      <div
        v-if="activeRailTab === 'data'"
        class="tree-config-bar"
        role="group"
        data-onboarding="data-config-bar"
        data-ai-guide="data-config-bar"
        :aria-label="$t('数据来源项目级配置')"
      >
        <button
          type="button"
          class="tree-config-bar__btn"
          :title="$t('配置当前项目的数据来源结构与数据变更监测策略')"
          @click.stop="emit('module-action', 'configure-project-change-policy')"
        >
          <SettingOutlined aria-hidden="true" />
          <span>{{ $t('变更策略') }}</span>
        </button>
        <button type="button" class="tree-config-bar__btn" @click.stop="emit('module-action', 'source-change-records')">
          <ClockCircleOutlined aria-hidden="true" />
          <span>{{ $t('变更记录') }}</span>
        </button>
        <button
          v-if="modelingScopeCanEdit"
          type="button"
          class="tree-config-bar__btn"
          :title="$t('管理本体的建模范围')"
          @click.stop="emit('module-action', 'modeling-scope')"
        >
          <ApartmentOutlined aria-hidden="true" />
          <span>{{ $t('建模范围') }}</span>
        </button>
        <button
          v-if="DATA_QUALITY_ASSESSMENT_ENABLED"
          type="button"
          class="tree-config-bar__btn"
          :title="$t('打开数据质量评估')"
          @click.stop="emit('module-action', 'quality-assessment')"
        >
          <SafetyCertificateOutlined aria-hidden="true" />
          <span>{{ $t('质量评估') }}</span>
        </button>
      </div>
      <!-- 批量操作通栏（用户 2026-09-25）：从顶部 pane-head 下移到这里——就放在底部操作区**上方**，
           做成一整条不显眼的通栏（细、灰字、无边框、悬停才出浅底），比顶部的按钮更安静，
           也不再和搜索/标题挤在同一行。数据来源模块不显示它（那边的批量删除在数据来源行 ⋯ 菜单里）。 -->
      <div
        v-if="activeRailTab !== 'data'"
        class="batch-action-bar"
      >
        <a-dropdown
          trigger="click"
          placement="topRight"
        >
          <button
            type="button"
            class="batch-action-bar__btn"
            :aria-label="$t('批量操作')"
          >
            <span>{{ $t('批量操作') }}</span>
            <DownOutlined class="batch-action-bar__caret" />
          </button>
          <template #overlay>
            <a-menu class="batch-action-menu" @click="handleBatchMenuAction">
              <a-menu-item key="batch-delete">
                <span>{{ $t('批量删除\u007b0\u007d', [activeRailTab === 'objects' ? $t('对象') : '']) }}</span>
              </a-menu-item>
              <template v-if="activeRailTab === 'objects'">
                <a-menu-item key="ontology-lock-manage">
                  <span>{{ $t('本体锁定管理\u007b0\u007d', [ontologyLockRows.length ? `（${ontologyLockRows.length}）` : '']) }}</span>
                </a-menu-item>
                <a-menu-item
                  v-if="canEditOntology"
                  key="batch-validate-relations"
                  :disabled="batchValidatingRelations"
                >
                  <span>{{ $t('批量校验关系实例') }}</span>
                </a-menu-item>
                <a-menu-item key="batch-delete-all-relationships">
                  <span>{{ $t('删除全部关系') }}</span>
                </a-menu-item>
                <a-menu-item key="batch-delete-all-attributes">
                  <span>{{ $t('删除全部属性') }}</span>
                </a-menu-item>
                <a-menu-item key="batch-delete-all-domains">
                  <span>{{ $t('删除全部业务域') }}</span>
                </a-menu-item>
                <a-menu-item key="batch-delete-all-mapping-rules">
                  <span>{{ $t('删除全部映射规则') }}</span>
                </a-menu-item>
                <a-menu-divider />
                <a-menu-item key="delete-ontology-model" class="batch-delete-model-item">
                  <span>{{ $t('一键删除本体模型') }}</span>
                </a-menu-item>
              </template>
            </a-menu>
          </template>
        </a-dropdown>
      </div>
      <!-- 树列底部固定操作区（用户 2026-09-25）：作用域是「这棵树」的动作——
           往树里加东西（新建连接型数据来源 / 上传文件）与基于勾选的批量删除。
           项目级动作（变更策略 / 建模范围 / 质量评估）留在画布上方的模块功能顶栏。
           本区域随树列一起隐藏（它就在资源树列组件内，空态/其它模块整列不渲染时自然消失）。 -->
      <div
        v-if="activeRailTab === 'data'"
        class="tree-action-bar"
        role="toolbar"
        data-onboarding="data-tree-actions"
        data-ai-guide="data-tree-actions"
        :aria-label="$t('数据来源树操作')"
      >
        <button
          type="button"
          class="tree-action-bar-btn is-primary"
          :aria-label="$t('新建连接型数据来源')"
          :title="$t('新建连接型数据来源')"
          @click.stop="emit('module-action', 'create-datasource')"
        >
          <PlusOutlined />
          <span>{{ $t('新建数据来源') }}</span>
        </button>
        <button
          type="button"
          class="tree-action-bar-btn"
          :aria-label="$t('上传文件')"
          :title="$t('上传文件型数据来源/文档')"
          @click.stop="emit('module-action', 'upload-file-datasource')"
        >
          <UploadOutlined />
          <span>{{ $t('上传文件') }}</span>
        </button>
      </div>
</section>
  </aside>

  <!-- 表行右键菜单（用户 2026-09-29：表行不再放行尾 ⋯，改为右键；
       保留 ⋯ 的数据来源行不受影响）。菜单挂到 body 上，避免被树的滚动容器裁掉。 -->
  <Teleport to="body">
    <div
      v-if="tableContextMenu.open"
      class="source-table-context-backdrop"
      @click="closeTableContextMenu"
      @contextmenu.prevent="closeTableContextMenu"
    />
    <div
      v-if="tableContextMenu.open"
      class="source-table-context-menu"
      :style="tableContextMenuStyle"
      role="menu"
      :aria-label="$t('\u007b0\u007d 表操作', [tableContextMenu.title])"
    >
      <button
        type="button"
        class="source-table-context-item"
        role="menuitem"
        :disabled="!sourceTableMapEnabled"
        :title="sourceTableMapEnabled ? '' : $t('当前账号没有管理数据来源的权限')"
        @click="runTableContextAction('map-to-ontology')"
      > {{ $t('映射为本体对象\u007b0\u007d', [tableContextMenu.multiCount > 1 ? $t('（\u007b0\u007d 张表）', [tableContextMenu.multiCount]) : '']) }}
      </button>
      <button
        type="button"
        class="source-table-context-item"
        role="menuitem"
        @click="runTableContextAction('preview-data')"
      > {{ $t('预览数据') }} </button>
      <button
        v-if="tableContextMenu.multiCount <= 1"
        type="button"
        class="source-table-context-item"
        role="menuitem"
        @click="runTableContextAction('row-scope')"
      > {{ $t('设置数据行过滤…') }} </button>
      <template v-if="tableContextMenu.canEditTable">
        <div class="source-table-context-divider" />
        <button
          type="button"
          class="source-table-context-item"
          role="menuitem"
          @click="runTableContextAction('edit-table')"
        > {{ $t('编辑表信息') }} </button>
      </template>
      <template v-if="tableContextMenu.isFileTable">
        <button
          type="button"
          class="source-table-context-item is-danger"
          role="menuitem"
          @click="runTableContextAction('remove-table')"
        > {{ $t('标记为不需要（移除）') }} </button>
      </template>
    </div>
  </Teleport>
</template>

<script setup>
import GovernanceResourceSearch from './components/GovernanceResourceSearch.vue'
import SourceTreeStatusIcon from './components/SourceTreeStatusIcon.vue'
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import SourceStructureMarkers from './components/SourceStructureMarkers.vue'
import { isDataBatchChange, isPendingChange } from './changePresentation.js'
import { message } from 'ant-design-vue'
import OntologyModelTree from './components/OntologyModelTree.vue'
import {
  ApartmentOutlined,
  BookOutlined,
  BranchesOutlined,
  ClockCircleOutlined,
  DatabaseOutlined,
  DeleteOutlined,
  DownOutlined,
  EditOutlined,
  EllipsisOutlined,
  ExclamationCircleOutlined,
  EyeOutlined,
  FileTextOutlined,
  FolderAddOutlined,
  BulbOutlined,
  KeyOutlined,
  LeftOutlined,
  LockOutlined,
  PartitionOutlined,
  ProfileOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  PlusOutlined,
  RightOutlined,
  SafetyCertificateOutlined,
  SettingOutlined,
  SyncOutlined,
  ThunderboltOutlined,
  TagsOutlined,
  UnlockOutlined,
  UploadOutlined,
} from '@ant-design/icons-vue'
import { getWorkbenchPrimaryActions } from './workbenchConfig'
import {
  buildOntologyLockRows,
  collectOntologyLockTargetsByKeys,
  ontologyInheritedLockHint,
  resolveOntologyLockAction,
} from './workbenchOntologyLocks.js'
import { datasourceActionTooltip } from './datasourceActionRegistry'
import {
  resolveMappingPresentation,
} from './workbenchMappingUtils'
import {
  excludedModelingScopeLast,
  filterIncludedModelingTree,
} from './modelingScopeState.js'
import { t } from '@/i18n'
import { DATA_QUALITY_ASSESSMENT_ENABLED } from '@/utils/dataQualityAssessment.js'

/** 壳提供的动作（用户 2026-09-25）：从数据来源树顶部打开质量评估面板。 */
const openProjectQualityCenter = inject('openProjectQualityCenter', null)
/** 数据来源项目级动作（项目变更策略 / 管理建模范围）：壳 provide，见 ProjectLayout。 */
const dataSourceTreeActions = inject('dataSourceTreeActions', null)

const props = defineProps({
  resourceTabs: { type: Array, default: () => [] },
  // 用户 2026-09-25：本体类集合（对象行第二行要显示英文类名，而树节点本身不带英文名）。
  ontologyClasses: { type: Array, default: () => [] },
  resourceNavigationGroups: { type: Array, default: () => [] },
  activeRailTab: { type: String, default: 'data' },
  navigationCompact: { type: Boolean, default: false },
  resourcePaneVisible: { type: Boolean, default: true },
  hideToggle: { type: Boolean, default: false },
  resourceLoading: { type: Boolean, default: false },
  refreshing: { type: Boolean, default: false },
  activeTreeData: { type: Array, default: () => [] },
  activeExpandedKeys: { type: Array, default: () => [] },
  selectedKeysForTree: { type: Array, default: () => [] },
  // 表行多选（Ctrl/⌘ 点击）选中的表节点 key：只用于高亮与「已选 N 张表」操作条
  selectedSourceTableKeys: { type: Array, default: () => [] },
  // 「映射为本体对象」与既有「手动建模」同一门禁（datasource.manage），
  // 否则会出现「⋯ 里的手动建模禁用、右键却能点」的口径不一致
  sourceTableMapEnabled: { type: Boolean, default: true },
  getRailTabBadge: { type: Function, required: true },
  renderRailIconKey: { type: Function, required: true },
  getTreeNodeType: { type: Function, required: true },
  getTreeNodeDomainColor: { type: Function, required: true },
  getTreeNodeIconKey: { type: Function, required: true },
  getTreeNodeTitle: { type: Function, required: true },
  getTreeNodeMetaText: { type: Function, required: true },
  getTreeNodeSubtitle: { type: Function, required: true },
  compactTreeSubtitle: { type: Function, required: true },
  getTreeMappingChipTooltip: { type: Function, required: true },
  isTreeFieldMapped: { type: Function, required: true },
  isTreeFieldIgnored: { type: Function, default: () => false },
  sourceChangeNodes: { type: Array, default: null },
  sourceChangeFocus: { type: Object, default: null },
  shouldShowTreeChangeBadge: { type: Function, required: true },
  getTreeChangeSummary: { type: Function, required: true },
  getTreeChangeBadgeTitle: { type: Function, required: true },
  getTreeChangeBadgeLabel: { type: Function, required: true },
  // 类型待复核徽标（2026-10-11）：计数/文案/提示都来自 type-readiness 摘要，只有 > 0 才显示
  getTreeTypeReviewCount: { type: Function, required: true },
  getTreeTypeReviewBadgeLabel: { type: Function, required: true },
  getTreeTypeReviewBadgeTooltip: { type: Function, required: true },
  // 身份就绪徽标（主键候选，2026-10-11）：返回徽标数组（可能为空），关系型数据来源恒为空
  getTreeIdentityBadges: { type: Function, required: true },
  // 就绪徽标统一清单 + 折叠项（2026-10-11：徽标独立成行，最多 2 条，其余 +N）
  getTreeReadinessBadges: { type: Function, required: true },
  getTreeReadinessOverflowBadges: { type: Function, required: true },
  isOntologyActionNode: { type: Function, required: true },
  // 本体锁定清单（`GET /v1/ontology/{id}/locks` 的 locks 数组）。
  // 口径：docs/architecture/2026-10-01-本体锁定与写门禁口径.md —— 树行只负责"看 + 提请求"，
  // 真正的写门禁在后端；继承锁（随域/随对象）在前端只做展示与"请先解上级"的解释。
  ontologyLocks: { type: Array, default: () => [] },
  attributeSourceFocus: { type: Object, default: null },
  modelingScopeCanEdit: { type: Boolean, default: true },
  // 「生成映射规则」按钮的门禁与状态（由父级用 workbenchMappingUtils 计算好传入）
  canEditOntology: { type: Boolean, default: true },
  batchValidatingRelations: { type: Boolean, default: false },
})

const railIconComponents = {
  database: DatabaseOutlined,
  book: BookOutlined,
  object: ApartmentOutlined,
  relation: BranchesOutlined,
  rule: PartitionOutlined,
  question: ProfileOutlined,
  semantic: TagsOutlined,
  sync: SyncOutlined,
}

const emit = defineEmits([
  'switch-rail-tab',
  'toggle-resource-pane',
  'toggle-navigation-compact',
  'refresh',
  'module-action',
  'tree-action',
  'tree-expand',
  'tree-select',
  'tree-title-click',
  'open-structure-changes',
  'tree-node-drag-start',
  'tree-mapping-chip-click',
  'modeling-scope-action',
  'manage-modeling-scope',
  'datasource-row-action',
  'table-row-action',
  // 表行右键「映射为本体对象」：单表或已多选的整批（用户 2026-09-29）
  'quick-map-source-tables',
  'map-selected-source-tables',
  'clear-source-table-selection',
  'open-excluded-tables',
  'knowledge-action',
  'knowledge-row-action',
  'analytics-semantic-action',
  'question-action',
  'upload-file-datasource',
  'workbench-primary-action',
  'open-table-data-preview',
  // 树徽标「N 列类型待复核」点击：交给项目工作台打开该表的「编辑表信息」弹框
  'type-review-click',
  // 树徽标「N 表身份未定 / 主键候选待采用 / 身份未扫描」点击：同样落到「编辑表信息 → 身份就绪」
  'identity-review-click',
  // 数据来源行的「全部采纳（N）」：一次采用该数据来源全部"全量扫描证明唯一且非空"的主键候选（用户 2026-10-14）
  'identity-bulk-adopt',
  'ontology-tree-row-action',
  // 本体锁定：批量加锁/解锁（带勾选的树节点 key）与打开锁定清单
  'ontology-lock-batch',
  'ontology-lock-manage',
  'source-focus-prev',
  'source-focus-next',
  'batch-delete',
  'batch-delete-all',
  'batch-validate-relations',
  'delete-ontology-model',
])

const railTabsWithoutPaneTitle = new Set(['objects', 'data', 'questions'])
const activeRailLabel = computed(() => (
  props.activeRailTab === 'objects' ? t('本体模型') : props.resourceTabs.find(item => item.key === props.activeRailTab)?.label || ''
))
const navigationItems = computed(() => props.resourceNavigationGroups.flatMap(group => group.items || []))
const activeNavigationItem = computed(() => (
  navigationItems.value.find(item => (item.tabKeys || []).includes(props.activeRailTab)) || null
))
// 数据来源模块的入口动作已上提（右栏标签栏的 + / 左栏数据来源行的 ⋯），树顶不再渲染它们。
const activePrimaryActions = computed(() => (
  props.activeRailTab === 'data' ? [] : getWorkbenchPrimaryActions(props.activeRailTab)
))
/** 头部整行是否渲染：数据来源模块既没有标题（railTabsWithoutPaneTitle）也没有自己的入口动作了，
 *  整行省掉，把高度让给资源树（用户 2026-09-25）。 */
const paneHeadVisible = computed(() => (
  !railTabsWithoutPaneTitle.has(props.activeRailTab) || props.activeRailTab !== 'data'
))

function primaryActionIcon(iconKey = '') {
  if (iconKey === 'upload') return UploadOutlined
  if (iconKey === 'folder-add') return FolderAddOutlined
  return ThunderboltOutlined
}

function handlePrimaryAction(action = {}) {
  if (!action.eventName) return
  emit('workbench-primary-action', action)
}

function handleOneClickModeling() {
  emit('tree-action', 'ai-build-ontology')
}

function handleQuickModeling() {
  emit('tree-action', 'ai-direct-mapping-modeling')
}

// 下拉里的「AI 直映建模」走 AI 对话链路（Agent 按表/Sheet 即对象直接建模并写入）；
// 确定性的「按数据来源预填」在「手动建模」工作台里，是工作台内的一个动作，不在这里。
function handleNoDataModeling() {
  emit('tree-action', 'ai-no-data-modeling')
}

function handleManualModeling() {
  emit('tree-action', 'manual-modeling')
}

// ── 批量操作（批量删除）──────────────────────────────────────────
const batchSelectMode = ref(false)
const batchCheckedKeys = ref([])

function handleBatchMenuAction({ key }) {
  if (key === 'batch-delete') {
    batchSelectMode.value = true
    batchCheckedKeys.value = []
  } else if (key === 'ontology-lock-manage') {
    emit('ontology-lock-manage')
  } else if (key === 'batch-validate-relations') {
    emit('batch-validate-relations')
  } else if (key === 'batch-delete-all-relationships') {
    emit('batch-delete-all', { tab: 'objects', kind: 'relationships' })
  } else if (key === 'batch-delete-all-attributes') {
    emit('batch-delete-all', { tab: 'objects', kind: 'attributes' })
  } else if (key === 'batch-delete-all-domains') {
    emit('batch-delete-all', { tab: 'objects', kind: 'domains' })
  } else if (key === 'batch-delete-all-mapping-rules') {
    emit('batch-delete-all', { tab: 'objects', kind: 'mapping_rules' })
  } else if (key === 'delete-ontology-model') {
    emit('delete-ontology-model')
  }
}

function exitBatchSelectMode() {
  batchSelectMode.value = false
  batchCheckedKeys.value = []
}

// 收集当前树里可批量删除的节点 key：
// - 知识资产树是「分类 → 素材」两层，可删目标是分类下的素材节点（对象/关系/术语/规则/流程），
//   分类节点本身没有可删对象；
// - 其他 TAB 的顶层节点即删除目标。
function batchSelectableKeys() {
  if (props.activeRailTab === 'knowledge') {
    const keys = []
    for (const group of visibleTreeData.value || []) {
      for (const child of group?.children || []) {
        const key = String(getTreeNodeKey(child) || '')
        if (key) keys.push(key)
      }
    }
    return keys
  }
  return visibleTreeData.value
    .filter(node => !node.structurePlaceholder)
    .map(node => String(getTreeNodeKey(node) || ''))
    .filter(Boolean)
}

function batchSelectAll() {
  batchCheckedKeys.value = [...batchSelectableKeys()]
}

function batchInvertSelection() {
  const selectable = new Set(batchSelectableKeys())
  const current = new Set(batchCheckedKeys.value.map(String))
  const next = []
  for (const key of selectable) {
    if (!current.has(key)) next.push(key)
  }
  batchCheckedKeys.value = next
}

function confirmBatchDelete() {
  const selectable = new Set(batchSelectableKeys())
  const keys = batchCheckedKeys.value
    .map(String)
    .filter(key => selectable.has(key))
  if (!keys.length) {
    message.warning(t('请先勾选要删除的对象'))
    return
  }
  emit('batch-delete', { tab: props.activeRailTab, keys })
  exitBatchSelectMode()
}

function handleTreeCheck(checkedKeys) {
  if (Array.isArray(checkedKeys)) {
    batchCheckedKeys.value = checkedKeys.map(String)
  } else if (checkedKeys && Array.isArray(checkedKeys.checked)) {
    batchCheckedKeys.value = checkedKeys.checked.map(String)
  }
}

function toggleBatchCheck(key) {
  const str = String(key || '')
  if (!str) return
  if (batchCheckedKeys.value.includes(str)) {
    batchCheckedKeys.value = batchCheckedKeys.value.filter(k => k !== str)
  } else {
    batchCheckedKeys.value = [...batchCheckedKeys.value, str]
  }
}

// ── 本体锁定（业务域 / 对象 / 属性 / 关系）──────────────────────────
// 口径：docs/architecture/2026-10-01-本体锁定与写门禁口径.md。
// 树行只做两件事：显示"是否被锁（含随上级锁）"、把加/解锁请求抛给父级；
// 真正拦写入的是后端门禁，AI 与 UI 同一条约束。
function ontologyNodeLockState(node = {}) {
  return resolveOntologyLockAction(node?.dataRef || node, props.ontologyLocks)
}

function isOntologyNodeLocked(node = {}) {
  return ontologyNodeLockState(node).locked
}

function ontologyNodeLockTitle(node = {}) {
  const state = ontologyNodeLockState(node)
  if (!state.locked) return t('锁定（锁定后 AI 不可修改，只能新增指向它的关系）')
  if (state.inherited) return ontologyInheritedLockHint(state.state)
  const reason = String(state.state?.lock?.reason || '').trim()
  return reason ? t('已锁定：{0}（点击解锁）', [reason]) : t('已锁定（点击解锁）')
}

function handleOntologyLockToggle(node, event) {
  const state = ontologyNodeLockState(node)
  // 随上级锁定的行不给"解锁"入口：后端也会拒绝（先解上级），前端提前把话说清楚。
  if (state.locked && state.inherited) {
    event?.stopPropagation?.()
    message.info(ontologyInheritedLockHint(state.state))
    return
  }
  emit('ontology-tree-row-action', state.locked ? 'unlock' : 'lock', node, event)
}

/** 锁定清单（含中文名与所属域路径），供「本体锁定管理」弹框展示。 */
const ontologyLockRows = computed(() => buildOntologyLockRows(props.ontologyLocks, props.activeTreeData))

function batchOntologyLockTargets() {
  return collectOntologyLockTargetsByKeys(props.activeTreeData, batchCheckedKeys.value)
}

function batchLockOntology() {
  const targets = batchOntologyLockTargets()
  if (!targets.length) {
    message.warning(t('请先勾选要锁定的业务域 / 对象 / 属性 / 关系'))
    return
  }
  emit('ontology-lock-batch', { action: 'lock', targets })
}

function batchUnlockOntology() {
  const targets = batchOntologyLockTargets()
  if (!targets.length) {
    message.warning(t('请先勾选要解锁的本体内容'))
    return
  }
  emit('ontology-lock-batch', { action: 'unlock', targets })
}

/** 对象行第二行显示的英文名（用户 2026-09-25）：平台的英文类名规范名是 nickname，
 *  历史/不同构造器里还可能是 class_name / className / payload 里的同名键，这里统一兜底取值。 */
/** 对象节点判定（用户 2026-09-25）：本体对象节点的类型是 'ontology-object'（真机 DOM 确认），历史数据可能为 'object'。 */
function isTreeNodeObject(node = {}) {
  // 注意：getTreeNodeType 是**父组件传入的 prop**，script 里必须走 props.（模板里可直接用），否则 ReferenceError（本轮事故根因）。
  const type = typeof props.getTreeNodeType === 'function' ? props.getTreeNodeType(node) : ''
  return type === 'ontology-object' || type === 'object'
}

/**
 * 用户 2026-09-29：域行第二行 —— 统计该域下的「对象数 · 属性数」。
 * 直接从 ant-tree 节点的子级算（口径 = 树里能看到的内容），不依赖后端字段：
 * 域节点的 children 就是该域的对象节点，对象节点的 children 就是它的属性节点。
 */
/**
 * 用户 2026-09-29：对象树拆成「每域一棵 a-tree」后，展开事件只带**本域**的键，
 * 直接上抛会冲掉其它域的展开状态 —— 这里先剔除本域旧键、再并入本次的键后上抛。
 */
function collectTreeKeys(node, acc = []) {
  if (!node) return acc
  acc.push(String(node.key))
  for (const child of node.children || []) collectTreeKeys(child, acc)
  return acc
}

function handleDomainTreeExpand(domain, keys = []) {
  const own = new Set(collectTreeKeys(domain))
  const others = (props.activeExpandedKeys || []).map(String).filter(key => !own.has(key))
  emit('tree-expand', [...others, ...keys.map(String)])
}
function treeDomainStatsText(node = {}) {
  const children = Array.isArray(node?.children) ? node.children : []
  const isObject = (child) => ['ontology-object', 'object'].includes(String(props.getTreeNodeType?.(child) || ''))
  const objects = children.filter(isObject)
  if (!objects.length) return t('暂无对象')
  const attributes = objects.reduce((total, object) => (
    total + Number(object?.attributeCount ?? (Array.isArray(object?.children) ? object.children.length : 0))
  ), 0)
  return t('{0} 个对象 · {1} 个属性', [objects.length, attributes])
}
function treeObjectEnglishName(node = {}) {
  const payload = node.payload || {}
  const direct = String(
    node.nickname
    || node.class_name
    || node.className
    || payload.nickname
    || payload.class_name
    || payload.className
    || '',
  ).trim()
  if (direct) return direct
  // 真机确认：树节点本身不带英文类名（data-node-key 是 slug），因此按中文名/别名到本体类集合里反查。
  const zh = String((typeof props.getTreeNodeTitle === 'function' ? props.getTreeNodeTitle(node) : '') || '').trim()
  if (!zh) return ''
  const list = props.ontologyClasses || []
  const hit = list.find((cls) => {
    const en = String(cls.class_name || cls.className || cls.nickname || '').trim()
    if (!en) return false
    const alias = String(cls.class_alias || cls.name_zh || cls.alias || cls.display_name || '').trim()
    return alias === zh || en === zh
  })
  return hit ? String(hit.class_name || hit.className || hit.nickname || '').trim() : ''
}
/**
 * 底部「发布」按钮右上角的发布检查角标（用户 2026-09-25）：与左栏「发布检查」胶囊徽标
 * **同一事实源、同一表达式**（governanceTodoSummary.blockingCount / stats.can_publish）——
 * 不绕壳层桥，避免两处口径漂移；阻断数 >0 显示红底数字（>99 显示 99+），否则可发布时显示「可发布」。
 */


function handleDatasourceMenuAction(action = {}, datasource = {}) {
  if (action.disabled) return
  // 用户 2026-09-25：批量删除就放在「删除数据来源」下方，点击效果与原来的批量删除一致
  // —— 进入批量选择模式、清空已勾选，具体删除仍由批量条的「确认删除」发起。
  if (action.key === 'batch_delete_datasource') {
    batchSelectMode.value = true
    batchCheckedKeys.value = []
    return
  }
  emit('datasource-row-action', action.key, datasource, action)
}

// ── 文件型数据来源表维护：编辑表信息 / 标记为不需要（不移除原始文件） ──
const FILE_TABLE_EDIT_TYPES = new Set(['excel', 'csv', 'json', 'parquet', 'tsv'])

function isFileTableNode(node = {}) {
  const type = String(node.datasourceType || node.rawSource?.type || '').toLowerCase()
  return FILE_TABLE_EDIT_TYPES.has(type)
}

// API 接口数据来源也允许打开「编辑表信息」：字段级关联键取值（value_binding）
// 属于数据来源物化层，API 的嵌套关联记录同样需要在这里查看/覆盖。
const API_TABLE_EDIT_TYPES = new Set(['http_api'])

function canEditTableNode(node = {}) {
  const type = String(node.datasourceType || node.rawSource?.type || '').toLowerCase()
  return isFileTableNode(node) || API_TABLE_EDIT_TYPES.has(type)
}

// ── 表行右键菜单（用户 2026-09-29）─────────────────────────────
// 表行不再放行尾 ⋯：右键弹出这套菜单，动作与原来一致（编辑表信息 / 标记为不需要），
// 并新增「映射为本体对象」（含多选整批）。
const tableContextMenu = ref({
  open: false,
  x: 0,
  y: 0,
  node: null,
  title: '',
  isFileTable: false,
  canEditTable: false,
  multiCount: 1,
})

const tableContextMenuStyle = computed(() => {
  const margin = 8
  const width = 224
  const height = tableContextMenu.value.isFileTable
    ? 176
    : (tableContextMenu.value.canEditTable ? 140 : 104)
  const maxX = Math.max(margin, window.innerWidth - width - margin)
  const maxY = Math.max(margin, window.innerHeight - height - margin)
  return {
    left: `${Math.min(Math.max(margin, tableContextMenu.value.x), maxX)}px`,
    top: `${Math.min(Math.max(margin, tableContextMenu.value.y), maxY)}px`,
  }
})

function isSourceTableMultiSelected(node = {}) {
  const key = String(getTreeNodeKey(node) || '')
  return Boolean(key && (props.selectedSourceTableKeys || []).map(String).includes(key))
}

function openTableContextMenu(event, node = {}) {
  event?.preventDefault?.()
  event?.stopPropagation?.()
  const key = String(getTreeNodeKey(node) || '')
  if (!key) return
  tableContextMenu.value = {
    open: true,
    x: Number(event?.clientX || 0),
    y: Number(event?.clientY || 0),
    node,
    title: String(props.getTreeNodeTitle(node) || ''),
    isFileTable: isFileTableNode(node),
    canEditTable: canEditTableNode(node),
    // 右键命中已选中的表 → 对整批操作；命中未选中的表 → 只对这张表操作
    multiCount: isSourceTableMultiSelected(node) ? (props.selectedSourceTableKeys || []).length : 1,
  }
}

function closeTableContextMenu() {
  if (!tableContextMenu.value.open) return
  tableContextMenu.value = { ...tableContextMenu.value, open: false, node: null }
}

function runTableContextAction(action = '') {
  const node = tableContextMenu.value.node
  closeTableContextMenu()
  if (!node) return
  if (action === 'map-to-ontology') {
    emit('quick-map-source-tables', node)
    return
  }
  if (action === 'preview-data') {
    emit('open-table-data-preview', node)
    return
  }
  if (action === 'row-scope') {
    emit('table-row-action', action, node)
    return
  }
  if (action === 'edit-table' || action === 'remove-table') {
    emit('table-row-action', action, node)
  }
}

function handleGlobalTableContextDismiss(event) {
  if (event?.type === 'keydown') {
    if (event.key !== 'Escape') return
    closeTableContextMenu()
    return
  }
  // 菜单内部的点击交给菜单项自己处理：这里是**捕获阶段**的全局监听，
  // 若在这里先把菜单关掉（v-if 移除 DOM），菜单项的 click 就再也收不到了。
  if (event?.target?.closest?.('.source-table-context-menu')) return
  closeTableContextMenu()
}

function recognizeSchemaTooltip(node = {}) {
  if (isFileTableNode(node)) {
    return t('重新解析文件，识别表头与字段结构；可在向导中纠正表头行与数据起始行')
  }
  return t('识别或刷新数据来源的表结构与字段')
}

function excludedSourceCount(node = {}) {
  const config = node?.rawSource?.config || {}
  const names = Array.isArray(config.schema_recognition_excluded_source_names)
    ? config.schema_recognition_excluded_source_names
    : []
  return names.filter(item => String(item || '').trim()).length
}

/** `+N` 折叠徽标的 tooltip：把被折叠的徽标逐条列全（点击仍在被显示的那两条上）。 */
function readinessOverflowTooltip(node = {}) {
  const hidden = props.getTreeReadinessOverflowBadges(node) || []
  if (!hidden.length) return ''
  const lines = hidden.map(badge => badge.tooltip ? `${badge.label}：${badge.tooltip}` : badge.label)
  return t('{0}\n{1}', [t('还有 {0} 项就绪提示：', [hidden.length]), lines.join('\n')])
}

function railIconComponent(item = {}) {
  return railIconComponents[props.renderRailIconKey(item)] || BookOutlined
}

function isNavigationItemActive(item = {}) {
  return (item.tabKeys || []).includes(props.activeRailTab)
}

function navigationGuideKey(itemKey = '') {
  return {
    data: 'workbench-data-access',
    ontologyModel: 'workbench-ontology',
    mapping: 'workbench-mapping',
    sync: 'workbench-sync',
  }[String(itemKey || '')]
}

// 新手引导浮框的目标锚点：与 onboardingSteps.js 里的 target 选择器保持一致。
function onboardingKey(itemKey = '') {
  return {
    knowledge: 'rail-knowledge',
    data: 'rail-data',
    ontologyModel: 'rail-ontology',
    questions: 'rail-questions',
    analyticsSemantics: 'rail-analytics',
    sync: 'rail-sync',
  }[String(itemKey || '')]
}

function activateNavigationItem(item = {}) {
  if (item.targetModule) {
    emit('switch-rail-tab', item.defaultTab)
    return
  }
  const tabKey = isNavigationItemActive(item) ? props.activeRailTab : item.defaultTab
  if (tabKey) emit('switch-rail-tab', tabKey)
}

function navigationItemBadge(item = {}) {
  const badgeTab = item.badgeTab
    || ((item.tabKeys || []).length === 1 ? item.defaultTab : '')
  return badgeTab ? props.getRailTabBadge(badgeTab) : ''
}
const treeEmptyGuides = {
  data: {
    title: t('还没有数据来源'),
    description: t('上传文件型数据来源，或新增连接型数据来源后，表、字段和源结构会显示在这里。'),
    actions: [
      { key: 'upload-file', label: t('上传文件型数据来源'), icon: 'upload', action: 'upload-file-datasource' },
      { key: 'create', label: t('新增连接型数据来源'), icon: 'plus', action: 'create-datasource' },
    ],
  },
  knowledge: {
    title: t('还没有知识资产'),
    description: t('上传文档提取知识，或基于数据来源沉淀对象、关系、术语、规则和业务流程。'),
    actions: [
      { key: 'upload-document', label: t('上传文档提取知识'), icon: 'upload', action: 'upload-knowledge-document' },
      { key: 'create-extraction', label: t('提取知识'), icon: 'plus', action: 'create-knowledge-extraction' },
    ],
  },
  objects: {
    title: t('还没有本体对象'),
    description: t('让 AI 一键生成或更新本体模型（对象、属性、关系、业务域），也可以手动新建对象进行补充。'),
    actions: [
      { key: 'ai-build-ontology', label: t('AI 建模'), icon: 'thunderbolt', action: 'ai-build-ontology' },
    ],
  },
  questions: {
    title: t('还没有业务问题'),
    description: t('业务问题是本体建模的验收锚点。AI 会从对话、文档和建模目标中沉淀问题，并用于验证模型是否可回答。'),
    actions: [
      { key: 'import-question', label: t('导入问题'), icon: 'upload', action: 'import-question' },
      { key: 'create-question', label: t('手动新增'), icon: 'plus', action: 'create-question' },
    ],
  },
  analyticsSemantics: {
    title: t('还没有问数语义'),
    description: t('这里维护面向问数理解的术语和查询规则，可由 AI 生成，也可以手动补充。'),
    actions: [
      { key: 'create-analytics-semantic', label: t('新增语义'), icon: 'plus', action: 'create-analytics-semantic' },
    ],
  },
}
const activeTreeEmptyGuide = computed(() => treeEmptyGuides[props.activeRailTab] || {
  title: t('还没有{0}', [activeRailLabel.value || t('资源')]),
  description: t('完成接入、知识提取或 AI 建模后，相关资源会显示在这里。'),
  actions: [],
})
const treeSearchKeyword = ref('')
const knowledgeReferenceFilter = ref('all')
const knowledgeReferenceOptions = [
  { label: t('全部素材'), value: 'all' },
  { label: t('已引用'), value: 'referenced' },
  { label: t('未引用'), value: 'unreferenced' },
]
const attributeSourceFields = computed(() => props.attributeSourceFocus?.fields || [])
const attributeSourceFieldCount = computed(() => attributeSourceFields.value.length)
const activeAttributeSourceIndex = computed(() => {
  const index = Number(props.attributeSourceFocus?.activeIndex || 0)
  if (!attributeSourceFieldCount.value) return 0
  return Math.max(0, Math.min(index, attributeSourceFieldCount.value - 1))
})
const activeAttributeSourceField = computed(() => attributeSourceFields.value[activeAttributeSourceIndex.value] || {})
const editableKnowledgeAssetTypes = new Set(['object', 'term', 'rule', 'relation', 'flow'])

function normalizeTreeSearchText(value = '') {
  return String(value || '').trim().toLowerCase()
}

function collectTreeSearchText(node = {}) {
  const data = resolveTreeNodeData(node)
  return [
    data.title,
    data.alias,
    data.subtitle,
    data.kind,
    data.summary,
    data.referenceStatus,
    data.payload?.name,
    data.payload?.display_name,
    data.payload?.displayName,
    data.payload?.definition,
    data.payload?.question_text,
    data.payload?.question,
    data.payload?.description,
  ].filter(Boolean).join(' ').toLowerCase()
}

function matchTreeSearch(node = {}, keyword = '') {
  if (!keyword) return true
  return collectTreeSearchText(node).includes(keyword)
}

function matchKnowledgeReference(node = {}) {
  if (props.activeRailTab !== 'knowledge') return true
  if (knowledgeReferenceFilter.value === 'all') return true
  const data = resolveTreeNodeData(node)
  if (props.getTreeNodeType(data) !== 'knowledge-asset') return true
  const referenced = Boolean(data.knowledgeReferenced || data.payload?.knowledgeReferenced)
  return knowledgeReferenceFilter.value === 'referenced' ? referenced : !referenced
}

function filterTreeNodes(nodes = [], keyword = '') {
  return (nodes || []).map(node => {
    const children = filterTreeNodes(node.children || [], keyword)
    const selfMatched = matchTreeSearch(node, keyword) && matchKnowledgeReference(node)
    if (!selfMatched && !children.length) return null
    return { ...node, children }
  }).filter(Boolean)
}

function shouldShowTreeNodeMetaText(node = {}) {
  return props.getTreeNodeType(node) !== 'business-question' && Boolean(props.getTreeNodeMetaText(node))
}

function getBusinessQuestionPriority(node = {}) {
  const data = resolveTreeNodeData(node)
  const raw = String(data.priority || data.payload?.priority || data.dataRef?.priority || '').trim().toLowerCase()
  const aliases = {
    '核心': 'core',
    '高': 'high',
    '中': 'medium',
    '低': 'low',
    important: 'high',
    normal: 'medium',
  }
  return aliases[raw] || (['core', 'high', 'medium', 'low'].includes(raw) ? raw : 'medium')
}

function getBusinessQuestionPriorityLabel(node = {}) {
  return {
    core: t('核心'),
    high: t('高'),
    medium: t('中'),
    low: t('低'),
  }[getBusinessQuestionPriority(node)] || t('中')
}

function filterKnowledgeTree(nodes = []) {
  return filterTreeNodes(nodes, normalizeTreeSearchText(treeSearchKeyword.value))
}

/** 本体对象树的关键词过滤：只保留命中节点与其祖先链（映射类型筛选已随规则画布删除）。 */
function filterMappingTree(nodes = [], keyword = '') {
  return (nodes || []).map(node => {
    const children = filterMappingTree(node.children || [], keyword)
    const selfMatched = matchTreeSearch(node, keyword)
    if (!selfMatched && !children.length) return null
    return { ...node, children }
  }).filter(Boolean)
}

const onlyStructureChanges = ref(false)
const onlyModelingIncluded = ref(true)
const sourceTreeNodes = computed(() => props.sourceChangeNodes ?? props.activeTreeData)
const modelingFilteredSourceNodes = computed(() => filterIncludedModelingTree(sourceTreeNodes.value))
const sourceTreeEmptyFilterMessage = computed(() => {
  if (props.activeRailTab !== 'data') return ''
  if (onlyStructureChanges.value) return t('没有匹配的待处理结构变更')
  if (onlyModelingIncluded.value && sourceTreeNodes.value.length) return t('没有匹配的建模范围内资源')
  return ''
})

function dataBatchTreeChangeSummary(node) {
  const changes = props.getTreeChangeSummary(node).changes.filter(change => isDataBatchChange(change) && isPendingChange(change))
  return { activeTotal: changes.length, data: changes.length, high: changes.filter(change => change.severity === 'high').length }
}

function filterStructureNodes(nodes) {
  return nodes.filter(node => node.structureChange).map(node => ({
    ...node,
    children: filterStructureNodes(node.children || []),
  }))
}

watch(() => props.sourceChangeFocus, async focus => {
  if (!focus) return
  treeSearchKeyword.value = ''
  onlyStructureChanges.value = false
  if (onlyModelingIncluded.value && !modelingFilteredSourceNodes.value.some(node => collectTreeKeys(node).includes(String(focus.key)))) {
    onlyModelingIncluded.value = false
  }
  await nextTick()
  const row = resourceTreeHostRef.value?.querySelector(`[data-node-key="${CSS.escape(focus.key)}"]`)
  row?.scrollIntoView({ block: 'nearest' })
}, { flush: 'post' })

const visibleTreeData = computed(() => {
  if (props.activeRailTab === 'data') {
    const nodes = onlyModelingIncluded.value ? modelingFilteredSourceNodes.value : sourceTreeNodes.value
    return filterKnowledgeTree(onlyStructureChanges.value ? filterStructureNodes(nodes) : nodes).map(source => ({
      ...source,
      children: excludedModelingScopeLast(source.children || []).map(table => ({
        ...table,
        children: excludedModelingScopeLast(table.children || []),
      })),
    }))
  }
  const raw = props.activeTreeData || []
  const filtered = props.activeRailTab === 'objects'
    ? filterMappingTree(raw, normalizeTreeSearchText(treeSearchKeyword.value))
    : filterKnowledgeTree(raw)

  return filtered
})
const expandedTreeKeySet = computed(() => new Set(
  (props.activeExpandedKeys || []).map(key => String(key)),
))
const selectedTreeKey = computed(() => String(props.selectedKeysForTree?.[0] || ''))

const dataTreeSearchActive = computed(() => onlyStructureChanges.value || Boolean(normalizeTreeSearchText(treeSearchKeyword.value)))

// ── 大数据量树渲染优化 ──────────────────────────────────────────────
// ant-tree 虚拟滚动：仅渲染可视行，避免数千属性/字段节点同时进入 DOM
const resourceTreeHostRef = ref(null)
const treeHostHeight = ref(560)
// 用户 2026-09-29 修复「本体左树空白」：真机 DOM 证据 —— virtual=true 时 ant-tree 的
// `.ant-tree-list` 高度算成 0（listHeight=0、.ant-tree-list-holder 高 0），于是 23 个节点
// （1 个域 + 22 个对象）全部渲染成 `<!---->` 空占位，title 槽 0 个 → 左树看起来完全空白；
// 数据来源树因为 virtual=false 一直正常。对象树规模有限（域+对象+属性），与数据来源树一致改用非虚拟渲染。
const treeVirtualEnabled = computed(() => (
  props.activeRailTab !== 'data' && props.activeRailTab !== 'objects'
))
let treeHostResizeObserver = null
onMounted(() => {
  // 右键菜单的全局收起：点别处 / 按 Esc / 滚动 / 改窗口大小
  window.addEventListener('click', handleGlobalTableContextDismiss, true)
  window.addEventListener('keydown', handleGlobalTableContextDismiss)
  window.addEventListener('resize', handleGlobalTableContextDismiss)
  window.addEventListener('scroll', handleGlobalTableContextDismiss, true)
  if (typeof ResizeObserver === 'undefined' || !resourceTreeHostRef.value) return
  treeHostResizeObserver = new ResizeObserver(entries => {
    const entry = entries[0]
    if (entry?.contentRect?.height) {
      treeHostHeight.value = Math.max(140, Math.floor(entry.contentRect.height))
    }
  })
  treeHostResizeObserver.observe(resourceTreeHostRef.value)
})
onBeforeUnmount(() => {
  window.removeEventListener('click', handleGlobalTableContextDismiss, true)
  window.removeEventListener('keydown', handleGlobalTableContextDismiss)
  window.removeEventListener('resize', handleGlobalTableContextDismiss)
  window.removeEventListener('scroll', handleGlobalTableContextDismiss, true)
  treeHostResizeObserver?.disconnect()
  treeHostResizeObserver = null
})

// 数据来源树字段列表分批渲染：单表字段特别多时先渲染前 200 条，
// 其余通过「展开剩余 N 个字段」按需渲染，防止展开一张大表直接拖垮页面
const FIELD_RENDER_BATCH = 200
const fieldOverflowExpandedKeys = ref(new Set())
function fieldOverflowRemaining(table = {}) {
  const children = table.children || []
  return children.slice(FIELD_RENDER_BATCH).filter(node => !node.structureChange).length
}
function isFieldOverflowExpanded(table = {}) {
  return fieldOverflowExpandedKeys.value.has(String(getTreeNodeKey(table) || ''))
}
function toggleFieldOverflow(table = {}) {
  const key = String(getTreeNodeKey(table) || '')
  const next = new Set(fieldOverflowExpandedKeys.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  fieldOverflowExpandedKeys.value = next
}
function visibleTableFields(table = {}) {
  const children = Array.isArray(table.children) ? table.children : []
  if (children.length <= FIELD_RENDER_BATCH || isFieldOverflowExpanded(table)) return children
  return [...children.slice(0, FIELD_RENDER_BATCH), ...children.slice(FIELD_RENDER_BATCH).filter(node => node.structureChange)]
}

function getTreeNodeKey(node = {}) {
  return node.key || node.dataRef?.key || ''
}

function isDataNodeExpanded(node = {}) {
  const key = String(getTreeNodeKey(node) || '')
  return Boolean(key && (dataTreeSearchActive.value || expandedTreeKeySet.value.has(key)))
}

function isSelectedDataNode(node = {}) {
  return Boolean(selectedTreeKey.value && String(getTreeNodeKey(node) || '') === selectedTreeKey.value)
}

function containsSelectedDataNode(node = {}) {
  if (isSelectedDataNode(node)) return true
  return (node.children || []).some(child => containsSelectedDataNode(child))
}

function toggleDataNode(node = {}, event) {
  event?.stopPropagation?.()
  const key = getTreeNodeKey(node)
  if (!key) return
  const nextKeys = new Set(props.activeExpandedKeys || [])
  if (nextKeys.has(key)) nextKeys.delete(key)
  else nextKeys.add(key)
  emit('tree-expand', Array.from(nextKeys))
}

function getDatasourceGroupMeta(node = {}) {
  const typeLabel = String(props.getTreeNodeSubtitle(node) || '').trim()
  const summary = String(props.getTreeNodeMetaText(node) || '')
    .replace(/^数据来源\s*·\s*/, '')
    .trim()
  return [typeLabel, summary].filter(Boolean).join(' · ')
}

function getDataNodeIdentityTooltip(node = {}) {
  const title = String(props.getTreeNodeTitle(node) || '').trim()
  const detail = props.getTreeNodeType(node) === 'datasource'
    ? getDatasourceGroupMeta(node)
    : [String(props.getTreeNodeSubtitle(node) || '').trim(), String(node?.rowCountLabel || '').trim()]
      .filter(Boolean)
      .join(' · ')
  return [title, detail].filter(Boolean).join(' · ')
}

function isFieldPrimaryKey(node = {}) {
  return Boolean(node?.raw?.primary_key || node?.raw?.is_primary_key)
}

function getAttributeSourceField(node = {}) {
  const nodeKey = getTreeNodeKey(node)
  if (!nodeKey) return null
  return attributeSourceFields.value.find(field => field.key === nodeKey) || null
}

function isAttributeSourceField(node = {}) {
  return Boolean(getAttributeSourceField(node))
}

function isActiveAttributeSourceField(node = {}) {
  return Boolean(getTreeNodeKey(node) && getTreeNodeKey(node) === activeAttributeSourceField.value?.key)
}

function isRuleNavigationNode(node = {}) {
  const data = node?.key ? node : node?.dataRef || node || {}
  return Boolean(data.ruleNavigation || data.dataRef?.ruleNavigation)
}

function resolveTreeNodeData(node = {}) {
  return node?.key ? node : node?.dataRef || node || {}
}

const treeNodeTypeBadgeLabels = {
  'ontology-domain': t('域'),
  'ontology-object': t('对象'),
  'ontology-attribute': t('属性'),
  field: '字段',
}

const treeNodeTypeBadgeTitles = {
  'ontology-domain': t('业务域：组织一组相关本体对象'),
  'ontology-object': t('本体对象：承载业务实体及其属性'),
  'ontology-attribute': t('本体属性：对象的字段语义与映射规则'),
  field: '源字段：数据来源中的字段',
}

function getTreeNodeTypeBadgeKey(node = {}) {
  const nodeType = props.getTreeNodeType(node)
  return treeNodeTypeBadgeLabels[nodeType] ? nodeType : ''
}

function getTreeNodeTypeBadgeLabel(node = {}) {
  return treeNodeTypeBadgeLabels[getTreeNodeTypeBadgeKey(node)] || ''
}

function getTreeNodeTypeBadgeTitle(node = {}) {
  return treeNodeTypeBadgeTitles[getTreeNodeTypeBadgeKey(node)] || ''
}

function isManagedOntologyDomain(node = {}) {
  const data = resolveTreeNodeData(node)
  return props.getTreeNodeType(node) === 'ontology-domain' && !data.payload?.synthetic_domain
}

function shouldShowRuleStatusIcon(node = {}) {
  const data = resolveTreeNodeData(node)
  return props.getTreeNodeType(node) === 'ontology-attribute'
    && isRuleNavigationNode(node)
    && Boolean(data.ruleStatus || data.summary || data.ruleStatusShort)
}

function getRuleStatusIconType(node = {}) {
  const data = resolveTreeNodeData(node)
  return resolveRuleMappingPresentation(data).iconType
}

function getRuleStatusTooltip(node = {}) {
  const data = resolveTreeNodeData(node)
  const presentation = resolveRuleMappingPresentation(data)
  if (presentation.statusKey === 'direct') return t('直接映射：来源字段直接写入该本体属性。')
  if (presentation.statusKey === 'identity') return t('身份规则：该属性参与生成对象唯一标识。')
  if (presentation.statusKey === 'incomplete') return t('配置不完整：规则还缺少必要来源字段或处理参数。')
  if (presentation.statusKey === 'missing') return t('已配置{0}的字段对应关系，但还没有生成供同步执行的规则。在手动建模画布补齐转换步骤后会重新编译；直接映射表示原值复制。', [presentation.mappingTypeLabel])
  if (presentation.statusKey === 'ignored') return t('已忽略：来源字段被明确标记为忽略，不进入可执行映射规则。')
  if (presentation.statusKey === 'empty') return t('未配置：该属性还没有来源字段或映射规则。')
  return t('{0}：点击可查看或编辑规则。', [presentation.statusLabel])
}

function resolveRuleMappingPresentation(data = {}) {
  return data.mappingPresentation
    || data.mapping?.mappingPresentation
    || resolveMappingPresentation(
      data.mapping || data.payload?.mapping || null,
      data.payload || data,
    )
}

function shouldShowTreeDomainColor(node = {}) {
  const nodeType = props.getTreeNodeType(node)
  return nodeType !== 'ontology-object'
    && !isRuleNavigationNode(node)
    && Boolean(props.getTreeNodeDomainColor(node))
}

function shouldShowTreeNodeIcon(node = {}) {
  return ![
    'business-question',
    'analytics-semantic-asset',
    'ontology-domain',
    'ontology-object',
    'ontology-attribute',
  ].includes(props.getTreeNodeType(node))
}

function getTreeFieldSourceTooltip(node = {}) {
  const sourceField = getAttributeSourceField(node)
  if (!sourceField) return props.getTreeMappingChipTooltip(node)
  const fieldText = `${sourceField.tableName || ''}.${sourceField.fieldName || ''}`
  const relationText = sourceField.mappingLabel || t('字段映射')
  return t('当前本体属性来源：{0}；关系：{1}', [fieldText, relationText])
}

function resolveKnowledgeAssetType(node = {}) {
  const data = node?.key ? node : node?.dataRef || node || {}
  return data.knowledgeAssetType || data.payload?.assetType || data.dataRef?.knowledgeAssetType || data.dataRef?.payload?.assetType || ''
}

function isKnowledgeEditableGroup(node = {}) {
  return props.getTreeNodeType(node) === 'knowledge-group' && editableKnowledgeAssetTypes.has(resolveKnowledgeAssetType(node))
}

// 分类下的素材条数：区块头部的数量徽标用它决定是否强调（有内容才上底色）
function knowledgeGroupCount(node = {}) {
  const data = resolveTreeNodeData(node)
  const explicit = Number(data.memberCount ?? data.dataRef?.memberCount)
  if (Number.isFinite(explicit) && explicit > 0) return explicit
  const children = data.children || data.dataRef?.children || []
  return Array.isArray(children) ? children.length : 0
}

// 知识分类/素材用同一套图标键：分类节点本身没有 a-tree 的图标推断（会落到通用书本图标），
// 这里按分类的 assetType 显式映射，保持"对象/关系/术语/规则/流程"各用自己的图标。
function knowledgeIconKey(node = {}) {
  const data = resolveTreeNodeData(node)
  const assetType = String(data.knowledgeAssetType || data.payload?.assetType || data.assetType || '').trim()
  const byAssetType = {
    object: 'object',
    term: 'knowledge',
    rule: 'rule',
    relation: 'relation',
    flow: 'flow',
  }
  if (byAssetType[assetType]) return byAssetType[assetType]
  return props.getTreeNodeIconKey(data)
}

function isKnowledgeEditableAsset(node = {}) {
  return props.getTreeNodeType(node) === 'knowledge-asset' && editableKnowledgeAssetTypes.has(resolveKnowledgeAssetType(node))
}

function isAnalyticsSemanticGroup(node = {}) {
  return props.getTreeNodeType(node) === 'analytics-semantic-group'
}

function isAnalyticsSemanticAsset(node = {}) {
  return props.getTreeNodeType(node) === 'analytics-semantic-asset'
}

function handleEmptyGuideAction(action) {
  if (action === 'upload-file-datasource') emit('upload-file-datasource')
  else if (action === 'create-datasource') emit('tree-action', 'create')
  else if (action === 'upload-knowledge-document') emit('knowledge-action', 'upload-document')
  else if (action === 'create-knowledge-extraction') emit('knowledge-action', 'create-extraction')
  else if (action === 'ai-build-ontology') emit('tree-action', 'ai-build-ontology')
  else if (action === 'create-ontology-item') emit('tree-action', 'create')
  else if (action === 'import-question') emit('question-action', 'import')
  else if (action === 'create-question') emit('question-action', 'create')
  else if (action === 'create-analytics-semantic') emit('analytics-semantic-action', 'create')
}

/**
 * 状态徽标文案：对外只有一个口径「已废弃 > 已采纳 > 候选」。
 * 「已采纳」不是人工标记，而是本体真的引用了它；tooltip 里把落点一并说清，避免用户以为要手动升级。
 */
function getKnowledgeStatusTooltip(node = {}) {
  const data = node?.key ? node : node?.dataRef || node || {}
  const status = data.knowledgeStatus || data.dataRef?.knowledgeStatus || {}
  const label = data.knowledgeStatusLabel || data.dataRef?.knowledgeStatusLabel || status.effectiveLabel || t('候选')
  const targets = Array.isArray(status.targets) ? status.targets : []
  if (label === '已废弃') return t('已废弃：人工标记不再采用，依据仍保留，可随时恢复为候选。')
  if (targets.length) {
    const detail = targets
      .slice(0, 4)
      .map(target => t('{0}「{1}」', [target.targetTypeLabel || t('本体目标'), target.targetKey]))
      .join('、')
    return t('已采纳：本体已引用它作为依据（{0}{1}）。', [detail, targets.length > 4 ? t(' 等 {0} 处', [targets.length]) : ''])
  }
  return t('候选：已沉淀但还没有被本体引用；建模引用它之后会自动变为「已采纳」。')
}

function knowledgeStatusChipClass(node = {}) {
  const data = node?.key ? node : node?.dataRef || node || {}
  const status = data.knowledgeStatus || data.dataRef?.knowledgeStatus || {}
  return `tree-knowledge-chip status status-${status.effectiveStatus || 'candidate'}`
}
</script>

<style scoped>
/* 数据来源树顶部的入口行（用户 2026-09-25）：项目变更策略 / 建模范围 / 质量评估，
   一排低调胶囊 + 一条 hairline，尽量不占视觉。 */
.pane-top-entry {
  flex: 0 0 auto;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-start;
  gap: 6px;
  padding: 6px 8px;
  border-bottom: 1px solid #eef0f2;
}
.pane-top-entry-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 24px;
  padding: 0 9px;
  border: 1px solid #e8ecf3;
  border-radius: 999px;
  background: #fff;
  color: #475569;
  font-size: 12px;
  cursor: pointer;
  transition: background-color .14s ease, border-color .14s ease, color .14s ease;
}
.pane-top-entry-btn:hover { background: #eef2ff; border-color: #c7d2fe; color: #4338ca; }

.resource-shell {
  position: relative;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  /* 模块导航条（activity-bar）已删除：只剩资源树一栏，不再需要两列网格。 */
  overflow: visible;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-top: 0;
  border-radius: 0;
  transition: grid-template-columns .18s ease, opacity .16s ease;
}

/* .resource-shell--navigation-compact / --resource-hidden 的网格列宽已随导航条删除失效；
   左栏顶层宽度由三栏壳的 .shell-left 控制，这里只需在资源树隐藏时不留空白。 */
.resource-shell--resource-hidden {
  display: none;
}

/* 模块导航条删除后：刷新 / 收起资源列表这两个浮动按钮不再"贴着导航条右侧"（left:44px），
   改为贴资源树右下角；.activity-toggle（精简分步导航）随之停用。 */
.activity-pane-toggle,
.activity-refresh {
  left: auto;
  right: 8px;
}




/* 列头等高行：与画布头、资源 pane-head 共用 --workbench-title-row-height，
   保证三栏标题行基线对齐。步骤条退役后这里不再放文字，只留等高占位。 */















.activity-pane-toggle {
  position: absolute;
  left: 44px;
  bottom: 52px;
  z-index: 31;
  width: 32px;
  height: 32px;
  border: 1px solid #dbe3ef;
  border-radius: 8px;
  background: #ffffff;
  color: #64748b;
  box-shadow: 0 8px 18px rgba(15, 23, 42, 0.08);
}

.activity-pane-toggle:hover {
  border-color: #c7d2fe;
  background: #f8faff;
  color: #4f46e5;
}

.activity-refresh {
  position: absolute;
  left: 44px;
  bottom: 92px;
  z-index: 31;
  width: 32px;
  height: 32px;
  border: 1px solid #dbe3ef;
  border-radius: 8px;
  background: #ffffff;
  color: #64748b;
  box-shadow: 0 8px 18px rgba(15, 23, 42, 0.08);
}

.activity-refresh:hover:not(:disabled) {
  border-color: #c7d2fe;
  background: #f8faff;
  color: #4f46e5;
}

.activity-refresh:disabled {
  cursor: wait;
  opacity: 0.72;
}

.resource-shell--navigation-compact .activity-toggle,
.resource-shell--navigation-compact .activity-pane-toggle,
.resource-shell--navigation-compact .activity-refresh {
  left: 11px;
}






.panel-icon-btn {
  width: 28px;
  height: 28px;
  display: inline-grid;
  place-items: center;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
  color: #64748b;
  cursor: pointer;
  transition: all .14s ease;
}

.panel-icon-btn:hover {
  color: #4F46E5;
  background: #EEF2FF;
  border-color: #C7D2FE;
}

.resource-pane {
  min-width: 0;
  min-height: 0;
  /* 导航条删除后资源树是侧栏唯一内容：必须撑满高度，否则下方留一大片空白（真机测量过 497/1024）。 */
  flex: 1 1 auto;
  container-type: inline-size;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.pane-head {
  box-sizing: border-box;
  flex: 0 0 var(--workbench-title-row-height, 56px);
  height: var(--workbench-title-row-height, 56px);
  min-height: var(--workbench-title-row-height, 56px);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 0 12px;
  border-bottom: 1px solid #e2e8f0;
  cursor: pointer;
}

.pane-head--knowledge {
  min-height: var(--workbench-title-row-height, 56px);
  gap: 8px;
  padding: 0 10px;
}

.pane-head > .pane-title-block {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.pane-head > .pane-title-block strong {
  overflow: hidden;
  color: #0f172a;
  font-size: 14px;
  line-height: 20px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pane-title-block {
  min-width: 0;
}

.pane-head--knowledge > .pane-title-block {
  flex: 1 1 auto;
}

.pane-actions {
  display: flex;
  align-items: center;
  gap: 4px;
}

.pane-input-actions {
  gap: 6px;
}

@container (max-width: 220px) {
  .pane-head {
    flex-direction: column;
    align-items: stretch;
    gap: 6px;
  }

  .pane-actions {
    width: 100%;
    justify-content: flex-start;
  }
}

.pane-actions button {
  width: 28px;
  height: 28px;
  display: grid;
  place-items: center;
  border: none;
  border-radius: 5px;
  background: transparent;
  color: #64748b;
  cursor: pointer;
}

.pane-actions button:hover {
  color: #4F46E5;
  background: #EEF2FF;
}

.pane-actions .pane-action-text {
  width: auto;
  min-width: 78px;
  padding: 0 9px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  border: 1px solid #dbe3ef;
  border-radius: 999px;
  background: #fff;
  color: #4f46e5;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}

.pane-actions .pane-action-text.icon-only {
  width: 28px;
  min-width: 28px;
  padding: 0;
  gap: 0;
}

.pane-actions .pane-domain-create-action {
  width: 28px;
  min-width: 28px;
  padding: 0;
}

.pane-actions .pane-domain-create-action .pane-action-label {
  display: none;
}

.pane-actions .pane-input-primary-action {
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4338ca;
  box-shadow: 0 6px 14px rgba(79, 70, 229, 0.12);
}

.pane-actions .pane-knowledge-upload-action {
  min-width: 60px;
  height: 28px;
  padding: 0 10px;
}

.pane-actions .pane-more-action {
  width: 28px;
  height: 28px;
  border: 1px solid #e2e8f0;
  background: #fff;
}

.pane-actions .pane-input-secondary-action {
  border-color: #dbe3ef;
  background: #fff;
  color: #475569;
}

.pane-actions .pane-input-secondary-action em {
  min-width: 16px;
  height: 16px;
  display: inline-grid;
  place-items: center;
  padding: 0 4px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 10px;
  font-style: normal;
  font-weight: 700;
}

.pane-actions .pane-input-primary-action:hover {
  border-color: #818cf8;
  background: #e0e7ff;
  color: #312e81;
}

.pane-actions .pane-action-text:hover {
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4338ca;
}

/* 行业素材入口：弱化展示（透明底 + 灰字），不抢「上传」主操作的视觉焦点 */
.pane-actions .pane-action-text.pane-industry-entry {
  min-width: 0;
  padding: 0 8px;
  border-color: transparent;
  background: transparent;
  color: #94a3b8;
  font-weight: 500;
}

.pane-actions .pane-action-text.pane-industry-entry:hover {
  border-color: #e2e8f0;
  background: #f8fafc;
  color: #64748b;
}

.pane-actions .pane-modeling-menu {
  min-width: 68px;
  padding: 0 7px;
  gap: 4px;
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4338ca;
}

.pane-actions .pane-modeling-menu:hover {
  border-color: #818cf8;
  background: #e0e7ff;
  color: #312e81;
}

.pane-actions .pane-modeling-menu .pane-action-label {
  flex: 1 1 auto;
}

.pane-actions .pane-modeling-split {
  display: inline-flex;
  align-items: stretch;
  border-radius: 999px;
  box-shadow: 0 6px 14px rgba(79, 70, 229, 0.12);
}

.pane-actions .pane-modeling-split .pane-modeling-menu {
  border-top-right-radius: 0;
  border-bottom-right-radius: 0;
  border-right: 0;
  box-shadow: none;
}

.pane-actions .pane-modeling-caret {
  width: 22px;
  min-width: 22px;
  padding: 0;
  border-top-left-radius: 0;
  border-bottom-left-radius: 0;
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4338ca;
  box-shadow: none;
}

.pane-actions .pane-modeling-caret:hover {
  border-color: #818cf8;
  background: #e0e7ff;
  color: #312e81;
}

/* 「生成映射规则」是确定性入口（不是 AI 那条链路），走中性白底胶囊，和紫色 AI 组
   在视觉上分开。外层 span 包住按钮，是为了按钮 :disabled 时 tooltip 仍能触发。 */
.pane-actions .pane-mapping-generate-wrap {
  display: inline-flex;
  align-items: center;
}

.pane-actions .pane-mapping-generate-action {
  min-width: 84px;
  padding: 0 8px;
  gap: 4px;
  border-color: #cbd5e1;
}

.pane-actions .pane-mapping-generate-action--warning {
  border-color: #f0b429;
  background: #fffbeb;
  color: #b45309;
}

.pane-actions .pane-mapping-generate-action--warning:hover {
  border-color: #e6a800;
  background: #fef3c7;
  color: #92400e;
}

.pane-actions .pane-mapping-generate-action:disabled {
  opacity: 0.45;
  cursor: not-allowed;
  color: #94a3b8;
  background: #f1f5f9;
  border-color: #e2e8f0;
}

:global(.ontology-modeling-dropdown-overlay .ant-dropdown-menu) {
  min-width: 320px;
  padding: 6px;
  /* 用户 2026-09-30：浮框原来用靛蓝渐变底 + 靛蓝描边/阴影，和本系统（中性 slate 系）不是一套语言。
     统一成系统风格：纯白底 + #e2e8f0 细边 + 中性阴影 + 10px 圆角。 */
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #ffffff;
  box-shadow: 0 6px 20px rgba(15, 23, 42, 0.08), 0 1px 3px rgba(15, 23, 42, 0.04);
}

:global(.ontology-modeling-dropdown-overlay .ant-dropdown-menu-item) {
  min-height: 40px;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 8px;
  /* 禁止任何左侧竖条装饰（用户明确禁止）：显式置零，避免默认态/选中态冒出竖线。 */
  border-left: 0;
  transition: background-color .12s ease;
}

:global(.ontology-modeling-dropdown-overlay .ant-dropdown-menu-item:hover),
:global(.ontology-modeling-dropdown-overlay .ant-dropdown-menu-item-active),
:global(.ontology-modeling-dropdown-overlay .ant-dropdown-menu-item-selected) {
  background: #f1f5f9;
}

:global(.ontology-modeling-dropdown-overlay .ant-dropdown-menu-title-content) {
  min-width: 0;
  display: grid;
  grid-template-columns: 24px minmax(0, 1fr);
  align-items: center;
  gap: 8px;
}

.ontology-modeling-step-index {
  width: 24px;
  height: 24px;
  flex: 0 0 auto;
  display: inline-grid;
  place-items: center;
  /* 中性徽标（原来是靛蓝）：与系统其它小标签一致 */
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 10px;
  font-weight: 800;
}

.ontology-modeling-step-copy {
  min-width: 0;
  display: grid;
  flex: 1 1 auto;
  grid-template-columns: 72px minmax(0, 1fr);
  align-items: center;
  gap: 10px;
}

.ontology-modeling-step-copy strong {
  overflow: hidden;
  color: #1e293b;
  font-size: 12px;
  line-height: 16px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ontology-modeling-step-copy small {
  overflow: hidden;
  color: #64748b;
  font-size: 11px;
  line-height: 14px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pane-actions .pane-more-action:hover {
  border-color: #c7d2fe;
  background: #f8faff;
  color: #4f46e5;
}

:global(.ant-dropdown .ant-dropdown-menu.datasource-action-menu) {
  min-width: 168px;
  padding: 5px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  box-shadow: 0 12px 28px rgba(15, 23, 42, .14);
  background: #fff;
}

:global(.ant-dropdown .ant-dropdown-menu.datasource-action-menu .ant-dropdown-menu-item) {
  min-height: 34px;
  display: flex;
  align-items: center;
  padding: 0 10px;
  border-radius: 6px;
  color: #334155;
  font-size: 12px;
  line-height: 34px;
}

:global(.ant-dropdown .ant-dropdown-menu.datasource-action-menu .ant-dropdown-menu-item:hover),
:global(.ant-dropdown .ant-dropdown-menu.datasource-action-menu .ant-dropdown-menu-item-active) {
  background: #eef2ff;
  color: #4338ca;
}

:global(.ant-dropdown .ant-dropdown-menu.datasource-action-menu .datasource-action-menu-item--danger) {
  color: #dc2626;
}

:global(.ant-dropdown .ant-dropdown-menu.batch-action-menu .batch-delete-model-item) {
  color: #dc2626;
}

:global(.ant-dropdown .ant-dropdown-menu.batch-action-menu .batch-delete-model-item:hover) {
  background: #fef2f2;
  color: #b91c1c;
}

.pane-actions .question-extract-action,
.pane-actions .question-validate-all-action {
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4338ca;
  box-shadow: 0 6px 14px rgba(79, 70, 229, 0.12);
}

.pane-actions .pane-ai-draft-action {
  min-width: 68px;
  padding: 0 7px;
  gap: 4px;
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4338ca;
  box-shadow: 0 6px 14px rgba(79, 70, 229, 0.12);
}

.pane-actions .question-extract-action:hover,
.pane-actions .question-validate-all-action:hover,
.pane-actions .pane-ai-draft-action:hover {
  border-color: #818cf8;
  background: #e0e7ff;
  color: #312e81;
}

.tree-toolbar {
  display: grid;
  gap: 6px;
  padding: 10px;
  border-bottom: 1px solid #f1f5f9;
}

.tree-toolbar.batch-toolbar {
  /* 四个按钮都用自身宽度，最后一列吃掉剩余空间、把「取消」推到右侧；
     之前把「确认删除」放在 1fr 列里，红色按钮被拉得很宽。 */
  grid-template-columns: auto auto auto minmax(0, 1fr);
  align-items: center;
  gap: 6px;
}

.tree-toolbar.batch-toolbar > :last-child {
  justify-self: end;
}

.batch-checkbox {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  margin-right: 4px;
  cursor: pointer;
  flex: 0 0 auto;
}

.resource-tree--knowledge {
  padding-top: 6px;
}

.tree-toolbar--knowledge {
  grid-template-columns: minmax(0, 1fr) 96px;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
}

.tree-toolbar--ontology {
  grid-template-columns: minmax(0, 1fr);
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
}

.knowledge-tree-filter {
  width: 96px;
  min-width: 0;
  justify-self: stretch;
}

.knowledge-tree-filter :deep(.ant-select-selector) {
  height: 28px !important;
  padding: 0 10px !important;
  border-color: #dbe3ef !important;
  border-radius: 999px !important;
  background: #f8fafc !important;
  box-shadow: none !important;
}

.knowledge-tree-filter :deep(.ant-select-selection-item) {
  color: #334155;
  font-size: 12px;
  line-height: 26px !important;
}

.knowledge-tree-filter :deep(.ant-select-arrow) {
  color: #94a3b8;
  font-size: 10px;
}

.knowledge-tree-filter:hover :deep(.ant-select-selector),
.knowledge-tree-filter.ant-select-focused :deep(.ant-select-selector) {
  border-color: #c7d2fe !important;
  background: #fff !important;
}

.source-focus-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-bottom: 1px solid #e0e7ff;
  background: #f8fbff;
}

.source-focus-main {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.source-focus-count,
.source-focus-type {
  color: #64748b;
  font-size: 11px;
  line-height: 16px;
}

.source-focus-main strong {
  min-width: 0;
  color: #1e293b;
  font-size: 12px;
  font-weight: 700;
  line-height: 18px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-focus-type {
  width: fit-content;
  padding: 0 6px;
  border: 1px solid #c7d2fe;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
}

.source-focus-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.source-focus-actions button {
  width: 24px;
  height: 24px;
  display: grid;
  place-items: center;
  border: 1px solid #cbd5e1;
  border-radius: 5px;
  background: #fff;
  color: #475569;
  cursor: pointer;
}

.source-focus-actions button:hover {
  border-color: #4f46e5;
  color: #4f46e5;
  background: #eef2ff;
}

.resource-tree {
  --tree-hover-bg: rgba(79, 70, 229, 0.06);
  --tree-selected-bg: linear-gradient(90deg, rgba(79, 70, 229, 0.14), rgba(59, 130, 246, 0.08));
  --tree-selected-border: #a5b4fc;
  --tree-selected-text: #312e81;
  flex: 1;
  min-height: 0;
  padding: 8px 6px 12px;
  scroll-padding-bottom: 12px;
  overflow: auto;
}

/* Keep the ontology tree as dense as the custom datasource tree. */
.resource-tree--objects :deep(.ant-tree-indent-unit) {
  width: 14px !important;
}

.resource-tree--objects :deep(.ant-tree-switcher) {
  width: 18px !important;
}

.resource-tree :deep(.ant-tree-treenode) {
  min-width: 0;
  width: 100%;
}

.resource-tree :deep(.ant-tree-node-content-wrapper) {
  min-width: 0;
  max-width: 100%;
  display: flex;
  align-items: center;
  overflow: hidden;
  border-radius: 8px;
  transition: background .16s ease, box-shadow .16s ease, color .16s ease;
}

.resource-tree :deep(.ant-tree-node-content-wrapper:hover) {
  background: var(--tree-hover-bg);
}

.resource-tree :deep(.ant-tree-node-content-wrapper.ant-tree-node-selected) {
  background: var(--tree-selected-bg);
  box-shadow: inset 0 0 0 1px var(--tree-selected-border);
  color: var(--tree-selected-text);
  font-weight: 600;
}

.resource-tree :deep(.ant-tree-node-content-wrapper.ant-tree-node-selected) .tree-node-title {
  color: var(--tree-selected-text);
}

.resource-tree :deep(.ant-tree-node-content-wrapper.ant-tree-node-selected) .tree-node-icon {
  color: #4f46e5;
}

.resource-tree :deep(.ant-tree-node-content-wrapper.ant-tree-node-selected) .tree-node-subtitle,
.resource-tree :deep(.ant-tree-node-content-wrapper.ant-tree-node-selected) .tree-main em {
  color: #4f46e5;
}

.resource-tree :deep(.ant-tree-title) {
  min-width: 0;
  flex: 1;
}

.tree-empty {
  padding: 18px 8px;
  color: #94a3b8;
  font-size: 12px;
  text-align: center;
}

.tree-empty-guide {
  display: grid;
  gap: 8px;
  margin: 8px 4px;
  padding: 16px 12px;
  border: 1px dashed #cbd5e1;
  border-radius: 8px;
  background: #f8fafc;
  text-align: left;
}

.tree-empty-guide strong {
  color: #0f172a;
  font-size: 13px;
  line-height: 20px;
}

.tree-empty-guide p {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 19px;
}

.tree-empty-actions {
  display: grid;
  gap: 6px;
  margin-top: 2px;
}

.tree-empty-actions button {
  width: 100%;
  min-height: 28px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 0 8px;
  border: 1px solid #dbe3ef;
  border-radius: 6px;
  background: #fff;
  color: #334155;
  font-size: 12px;
  cursor: pointer;
}

.tree-empty-actions button:hover {
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4f46e5;
}

.tree-node-title {
  position: relative;
  width: 100%;
  min-width: 0;
  display: grid;
  grid-template-columns: 18px minmax(0, 1fr) auto auto;
  gap: 2px 8px;
  align-items: flex-start;
  padding: 2px 0;
}

.tree-node-title--ontology-domain,
.tree-node-title--ontology-object,
.tree-node-title--ontology-attribute {
  grid-template-columns: 12px minmax(0, 1fr);
  grid-auto-flow: column;
  grid-auto-columns: auto;
}

/* Object rows do not render a leading domain marker or structure icon. */
.tree-node-title--ontology-object {
  grid-template-columns: minmax(0, 1fr);
}

.tree-node-title--ontology-attribute.tree-node-title--rule-navigation {
  grid-template-columns: minmax(0, 1fr) auto;
  grid-auto-flow: column;
  grid-auto-columns: auto;
}

.tree-node-title--draggable {
  cursor: grab;
}

.tree-node-title--table,
.tree-node-title--field {
  align-items: flex-start;
}

.tree-node-title--datasource {
  position: relative;
  grid-template-columns: 18px minmax(0, 1fr);
  padding-right: 6px;
}

/* ── 知识资产：分类区块（与数据来源区块同一套语言，伸缩箭头在卡片内）────────────
   2026-09-19 用户要求：不要 a-tree 外面那一列伸缩/缩进图标，父子关系与伸缩样式都
   和数据来源保持一致，素材在同一张卡片里展开查看。 */
.knowledge-group-list {
  display: grid;
  gap: 8px;
  padding: 8px;
}

.knowledge-group {
  min-width: 0;
  overflow: hidden;
  border: 1px solid #dbe3ef;
  border-radius: 8px;
  background: #fff;
  transition: border-color .16s ease, box-shadow .16s ease;
}

.knowledge-group:hover {
  border-color: #cbd5e1;
}

.knowledge-group.is-selected {
  border-color: #a5b4fc;
  box-shadow: 0 0 0 1px rgba(99, 102, 241, .08);
}

.knowledge-group-header {
  min-width: 0;
  min-height: 52px;
  display: grid;
  grid-template-columns: 22px minmax(0, 1fr) auto;
  grid-template-areas:
    'expand identity actions'
    'expand subline subline';
  align-items: center;
  gap: 1px 6px;
  padding: 6px 7px 6px 6px;
  background: #f8fafc;
}

.knowledge-group-expand {
  grid-area: expand;
  align-self: stretch;
  display: inline-grid;
  place-items: center;
  width: 22px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #94a3b8;
  cursor: pointer;
}

.knowledge-group-expand:hover {
  background: #eef2ff;
  color: #4f46e5;
}

.knowledge-group-chevron {
  font-size: 11px;
  transition: transform .16s ease;
}

.knowledge-group-expand.expanded .knowledge-group-chevron {
  transform: rotate(90deg);
}

.knowledge-group-identity {
  grid-area: identity;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  text-align: left;
  cursor: pointer;
}

.knowledge-group-icon {
  flex: 0 0 auto;
  width: 20px;
  height: 20px;
  display: inline-grid;
  place-items: center;
  border-radius: 5px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 12px;
}

.knowledge-group-name {
  min-width: 0;
  overflow: hidden;
  color: #1e293b;
  font-size: 13px;
  font-weight: 700;
  line-height: 18px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.knowledge-group-actions {
  grid-area: actions;
  min-width: 0;
  display: flex;
  align-items: center;
}

.knowledge-group-actions button {
  width: 22px;
  height: 22px;
  display: inline-grid;
  place-items: center;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: #94a3b8;
  cursor: pointer;
}

.knowledge-group-actions button:hover {
  color: #4f46e5;
  background: #eef2ff;
}

.knowledge-group-subline {
  grid-area: subline;
  min-width: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.knowledge-group-desc {
  min-width: 0;
  overflow: hidden;
  color: #64748b;
  font-size: 11px;
  line-height: 15px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.knowledge-group-count {
  flex: 0 0 auto;
  min-width: 28px;
  height: 20px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0 7px;
  border: 1px solid #dbe3ef;
  border-radius: 999px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 11px;
  font-weight: 600;
  text-align: center;
  white-space: nowrap;
}

.knowledge-group-count.has-items {
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4338ca;
}

.knowledge-asset-list {
  min-width: 0;
  background: #fff;
}

.knowledge-asset-empty {
  margin: 0;
  padding: 14px 12px;
  color: #94a3b8;
  font-size: 12px;
  text-align: center;
}

.knowledge-asset-row {
  min-width: 0;
  min-height: 38px;
  display: grid;
  grid-template-columns: 20px minmax(0, 1fr) auto auto;
  grid-auto-flow: column;
  grid-auto-columns: auto;
  align-items: center;
  gap: 6px;
  padding: 5px 8px;
  color: #334155;
}

.knowledge-asset-row + .knowledge-asset-row {
  border-top: 1px solid #edf1f5;
}

.knowledge-asset-row:hover {
  background: #f8fafc;
}

.knowledge-asset-row.is-selected-directly {
  background: #fafbff;
  box-shadow: inset 2px 0 0 #6366f1;
}

.knowledge-asset-icon {
  width: 20px;
  height: 20px;
  display: inline-grid;
  place-items: center;
  border-radius: 5px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 12px;
}

.knowledge-asset-identity {
  min-width: 0;
  display: grid;
  align-content: center;
  gap: 1px;
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  text-align: left;
  cursor: pointer;
}

.knowledge-asset-name {
  min-width: 0;
  overflow: hidden;
  color: #1e293b;
  font-size: 12px;
  font-weight: 600;
  line-height: 17px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.knowledge-asset-summary {
  min-width: 0;
  overflow: hidden;
  color: #94a3b8;
  font-size: 11px;
  line-height: 15px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.knowledge-asset-actions {
  display: flex;
  align-items: center;
  gap: 2px;
}

.knowledge-asset-actions button {
  width: 20px;
  height: 20px;
  display: inline-grid;
  place-items: center;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: #94a3b8;
  cursor: pointer;
}

.knowledge-asset-actions button:hover {
  color: #4f46e5;
  background: #eef2ff;
}

.tree-node-title--business-question {
  grid-template-columns: minmax(0, 1fr) auto auto;
}

.tree-node-title--analytics-semantic-group {
  grid-template-columns: 18px minmax(0, 1fr) auto auto;
}

.tree-node-title--analytics-semantic-asset {
  grid-template-columns: minmax(0, 1fr) auto auto;
  gap: 2px 6px;
}

.tree-node-title--analytics-semantic-asset .tree-main {
  min-width: 0;
}

.tree-node-title--analytics-semantic-asset .tree-main > span:first-child {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 知识资产 rail 已改为卡片式区块（见 .knowledge-group-*），分类/素材的 a-tree 行样式不再需要 */
.tree-node-title--analytics-semantic-group .tree-main em {
  display: none;
}

.tree-node-title--draggable:active {
  cursor: grabbing;
}

.tree-node-title--source-related {
  margin: 0 -4px;
  padding: 2px 4px;
  border-radius: 6px;
  background: #f0f9ff;
}

.tree-node-title--source-active {
  background: #eef2ff;
  box-shadow: 0 0 0 1px #818cf8 inset;
}

.tree-node-icon {
  width: 18px;
  height: 18px;
  display: inline-grid;
  place-items: center;
  color: #94a3b8;
  font-size: 13px;
  line-height: 18px;
  transform: translateY(1px);
}

.tree-node-icon--datasource {
  color: #4f46e5;
}

.tree-node-icon--table {
  color: #0891b2;
}

.tree-node-icon--field {
  color: #64748b;
}

.tree-domain-color-mark {
  align-self: center;
  width: 8px;
  height: 8px;
  display: inline-block;
  margin: 0 2px 0 1px;
  border-radius: 2px;
  background: var(--tree-domain-color);
  box-shadow: none;
}

.tree-node-label {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.tree-main,
.tree-node-subtitle,
.tree-field-alias {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tree-main {
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: 6px;
  color: #0f172a;
  line-height: 20px;
}

.tree-node-type-badge {
  flex: 0 0 auto;
  min-width: 24px;
  height: 17px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0 4px;
  border: 1px solid #e2e8f0;
  border-radius: 4px;
  background: #f8fafc;
  color: #64748b;
  font-size: 10px;
  font-weight: 700;
  line-height: 15px;
}

.tree-node-type-badge--ontology-domain {
  /* 用户 2026-09-30：域标签改**亮** —— 原来是浅橙（和对象/属性标签区分度低），
     改用主题强调色实心 + 白字，配合加深的域行底纹，让"域 / 对象 / 属性"一眼可分。 */
  border-color: #4f46e5;
  background: #4f46e5;
  color: #fff;
}

.tree-node-type-badge--ontology-object {
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4338ca;
}

.tree-node-type-badge--ontology-attribute {
  border-color: #dbeafe;
  background: #eff6ff;
  color: #2563eb;
}

.tree-node-type-badge--field {
  border-color: #e2e8f0;
  background: #f8fafc;
  color: #64748b;
}

.tree-main > span:first-child:not(.tree-node-type-badge),
.tree-main > .tree-node-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tree-main em {
  flex-shrink: 0;
  color: #94a3b8;
  font-size: 11px;
  font-style: normal;
}

.tree-question-priority {
  flex: 0 0 auto;
  margin-left: auto;
  padding: 1px 6px;
  border: 1px solid #c7d2fe;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 11px;
  font-weight: 700;
  line-height: 16px;
}

.tree-question-priority--high {
  border-color: #bfdbfe;
  background: #eff6ff;
  color: #2563eb;
}

.tree-question-priority--medium {
  border-color: #cbd5e1;
  background: #f8fafc;
  color: #475569;
}

.tree-question-priority--low {
  border-color: #e2e8f0;
  background: #f8fafc;
  color: #94a3b8;
}

.tree-node-title--datasource .tree-main {
  display: grid;
  align-items: start;
  gap: 0;
  line-height: 18px;
}

.tree-node-title--datasource .tree-main em {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tree-field-alias {
  color: #64748b;
  font-size: 11px;
  line-height: 18px;
}

.tree-mapping-chip,
.tree-knowledge-chip {
  flex-shrink: 0;
  align-self: flex-start;
  margin-top: 1px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #f8fafc;
  color: #94a3b8;
  cursor: pointer;
  font-size: 11px;
  line-height: 16px;
}

.tree-mapping-chip {
  width: 18px;
  height: 18px;
  display: inline-grid;
  place-items: center;
  padding: 0;
}

.tree-knowledge-chip {
  height: 18px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0 6px;
  cursor: default;
  white-space: nowrap;
}

.tree-knowledge-chip--count {
  min-width: 28px;
  height: 20px;
  padding: 0 7px;
  border-color: #dbe3ef;
  background: #f8fafc;
  color: #64748b;
  font-size: 12px;
  font-weight: 600;
  text-align: center;
}

/* 分类下有素材时数量徽标上强调底色：一眼看出哪一层已经有内容可建模 */
.tree-knowledge-chip--count.has-items {
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4338ca;
}

.tree-mapping-chip.mapped {
  border-color: #bfdbfe;
  background: #eff6ff;
  color: #2563eb;
}

/* 知识状态徽标（候选/已采纳/已废弃）：状态是唯一对外口径，取代原先单独渲染的「已引」徽标。
   用背景色+文字区分，不用左侧竖条。 */
.tree-knowledge-chip.status {
  font-weight: 600;
}

.tree-knowledge-chip.status-candidate {
  border-color: #e2e8f0;
  background: #f8fafc;
  color: #64748b;
}

.tree-knowledge-chip.status-adopted {
  border-color: #bbf7d0;
  background: #f0fdf4;
  color: #15803d;
}

.tree-knowledge-chip.status-deprecated {
  border-color: #fecdd3;
  background: #fff1f2;
  color: #be123c;
}

/* 已忽略（字段级处置，不参与建模）：用琥珀色与「已映射（蓝）」「未映射（灰）」区分。
   2026-09-17 用户要求：被忽略的字段必须能在圆点组件上一眼看出，不能和"未映射"混为一谈。 */
.tree-mapping-chip.ignored {
  border-color: #fde68a;
  background: #fffbeb;
  color: #b45309;
}

.tree-mapping-chip.ignored .tree-mapping-dot {
  background: #d97706;
}

.tree-mapping-chip.focused {
  border-color: #818cf8;
  background: #eef2ff;
  color: #4f46e5;
}

.tree-mapping-dot {
  width: 7px;
  height: 7px;
  display: block;
  border-radius: 999px;
  background: currentColor;
}

.tree-knowledge-chip.referenced {
  border-color: #bbf7d0;
  background: #f0fdf4;
  color: #15803d;
}

.tree-mapping-chip:hover {
  border-color: #4f46e5;
  color: #4f46e5;
}

.tree-source-current-chip {
  align-self: flex-start;
  height: 18px;
  padding: 0 6px;
  margin-top: 1px;
  border: 1px solid #c7d2fe;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 11px;
  line-height: 16px;
}

.tree-change-badge {
  flex-shrink: 0;
  align-self: flex-start;
  height: 18px;
  display: inline-flex;
  align-items: center;
  padding: 0 6px;
  margin-top: 4px;
  border: 1px solid #fed7aa;
  border-radius: 999px;
  background: #fff7ed;
  color: #c2410c;
  font-size: 11px;
  line-height: 16px;
  white-space: nowrap;
}

.tree-excluded-badge {
  background: #f8fafc;
  color: #64748b;
  border-color: #e2e8f0;
  cursor: pointer;
  font-family: inherit;
}

.tree-excluded-badge:hover {
  background: #eef2ff;
  color: #4338ca;
  border-color: #c7d2fe;
}

.tree-change-badge.risk {
  border-color: #fecaca;
  background: #fef2f2;
  color: #b91c1c;
}

/* 类型待复核徽标（2026-10-11）：圆角胶囊 + 背景色表达"需要人看"，不用左侧竖条；
   与变更徽标的橙区分开（这是"真冲突"，不是结构变更）。 */
.tree-type-review-badge {
  flex-shrink: 0;
  align-self: flex-start;
  height: 18px;
  display: inline-flex;
  align-items: center;
  padding: 0 6px;
  margin-top: 4px;
  border: 1px solid #fde68a;
  border-radius: 999px;
  background: #fffbeb;
  color: #b45309;
  font-size: 11px;
  font-family: inherit;
  line-height: 16px;
  white-space: nowrap;
  cursor: pointer;
}

.tree-type-review-badge:hover {
  border-color: #fcd34d;
  background: #fef3c7;
  color: #92400e;
}

/* 身份就绪徽标（2026-10-11）：三类用同一形状、不同色调区分；不用左侧竖条装饰。
   候选待采用 = 弱（靛蓝描边）；身份未定 = 琥珀；未扫描 = 灰。 */
.tree-identity-badge {
  flex-shrink: 0;
  align-self: flex-start;
  height: 18px;
  display: inline-flex;
  align-items: center;
  padding: 0 6px;
  margin-top: 4px;
  border: 1px solid #c7d2fe;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 11px;
  font-family: inherit;
  line-height: 16px;
  white-space: nowrap;
  cursor: pointer;
}

.tree-identity-badge:hover {
  border-color: #a5b4fc;
  background: #e0e7ff;
}

.tree-identity-badge--no-identity {
  border-color: #fde68a;
  background: #fffbeb;
  color: #b45309;
}

.tree-identity-badge--no-identity:hover {
  border-color: #fcd34d;
  background: #fef3c7;
}

.tree-identity-badge--unscanned {
  border-color: #e2e8f0;
  background: #f8fafc;
  color: #64748b;
}

.tree-identity-badge--unscanned:hover {
  border-color: #cbd5e1;
  background: #f1f5f9;
}

/* 本体锁定徽标（用户 2026-10-01）：不用左侧竖条，用圆角胶囊 + 图标表达；
   自身锁 = 实心靛蓝，随上级锁 = 浅灰（提示"要先解上级"）。 */
.tree-lock-chip {
  flex-shrink: 0;
  align-self: flex-start;
  height: 18px;
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 0 7px;
  margin-top: 4px;
  border: 1px solid #c7d2fe;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 11px;
  line-height: 16px;
  white-space: nowrap;
}

.tree-lock-chip--domain,
.tree-lock-chip--entity {
  border-color: #e2e8f0;
  background: #f8fafc;
  color: #64748b;
}

.tree-row-actions {
  position: relative;
  z-index: 2;
  width: 0;
  min-width: 0;
  overflow: hidden;
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 2px;
  opacity: 0;
  pointer-events: auto;
  transition: opacity .12s ease;
}

.tree-row-actions--ontology {
  position: absolute;
  top: 50%;
  right: 2px;
  width: 0;
  transform: translateY(-50%);
  background: linear-gradient(90deg, rgba(255, 255, 255, 0), rgba(255, 255, 255, 0.94) 18px);
}

.tree-row-actions--table {
  width: 24px;
}

.tree-row-actions--semantic {
  width: 0;
}

.tree-row-actions--question {
  width: 0;
}

.tree-node-title--analytics-semantic-group .tree-row-actions--semantic {
  width: 0;
}

.resource-tree :deep(.ant-tree-treenode:hover) .tree-row-actions,
.resource-tree :deep(.ant-tree-node-selected) .tree-row-actions,
.tree-node-title:focus-within .tree-row-actions {
  opacity: 1;
}

.resource-tree :deep(.ant-tree-treenode:hover) .tree-row-actions,
.resource-tree :deep(.ant-tree-node-selected) .tree-row-actions,
.tree-node-title:focus-within .tree-row-actions {
  width: 112px;
}

.resource-tree :deep(.ant-tree-treenode:hover) .tree-row-actions--ontology,
.resource-tree :deep(.ant-tree-node-selected) .tree-row-actions--ontology,
.tree-node-title:focus-within .tree-row-actions--ontology {
  width: 116px;
}

.resource-tree :deep(.ant-tree-treenode:hover) .tree-node-title--ontology-domain .tree-row-actions--ontology,
.resource-tree :deep(.ant-tree-node-selected) .tree-node-title--ontology-domain .tree-row-actions--ontology,
.tree-node-title--ontology-domain:focus-within .tree-row-actions--ontology {
  width: 90px;
}

.resource-tree :deep(.ant-tree-treenode:hover) .tree-node-title--ontology-object .tree-row-actions--ontology,
.resource-tree :deep(.ant-tree-node-selected) .tree-node-title--ontology-object .tree-row-actions--ontology,
.tree-node-title--ontology-object:focus-within .tree-row-actions--ontology {
  width: 90px;
}

/* 属性行 4 个图标：查看详情 / 编辑 / 锁定 / 删除（「打开映射规则」已于 2026-11-25 删除）。 */
.resource-tree :deep(.ant-tree-treenode:hover) .tree-node-title--ontology-attribute .tree-row-actions--ontology,
.resource-tree :deep(.ant-tree-node-selected) .tree-node-title--ontology-attribute .tree-row-actions--ontology,
.tree-node-title--ontology-attribute:focus-within .tree-row-actions--ontology {
  width: 90px;
}

.resource-tree :deep(.ant-tree-treenode:hover) .tree-row-actions--table,
.resource-tree :deep(.ant-tree-node-selected) .tree-row-actions--table,
.tree-node-title:focus-within .tree-row-actions--table {
  width: 24px;
}

.resource-tree :deep(.ant-tree-treenode:hover) .tree-row-actions--semantic,
.resource-tree :deep(.ant-tree-node-selected) .tree-row-actions--semantic,
.tree-node-title:focus-within .tree-row-actions--semantic,
.resource-tree :deep(.ant-tree-treenode:hover) .tree-row-actions--question,
.resource-tree :deep(.ant-tree-node-selected) .tree-row-actions--question,
.tree-node-title:focus-within .tree-row-actions--question {
  width: 46px;
}

.resource-tree :deep(.ant-tree-treenode:hover) .tree-node-title--analytics-semantic-group .tree-row-actions--semantic,
.resource-tree :deep(.ant-tree-node-selected) .tree-node-title--analytics-semantic-group .tree-row-actions--semantic,
.tree-node-title--analytics-semantic-group:focus-within .tree-row-actions--semantic {
  width: 24px;
}

.tree-row-actions button {
  width: 20px;
  height: 20px;
  display: inline-grid;
  place-items: center;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: #94a3b8;
  cursor: pointer;
}

.tree-row-actions button:hover {
  color: #4F46E5;
  background: #EEF2FF;
}

.tree-node-title--datasource .tree-row-actions {
  position: absolute;
  top: 1px;
  right: 0;
  width: auto;
  padding-left: 18px;
  background: linear-gradient(90deg, rgba(255, 255, 255, 0), #fff 18px);
}

.resource-tree--data {
  padding: 8px;
}

.datasource-group-list {
  display: grid;
  gap: 8px;
}

.datasource-group {
  min-width: 0;
  overflow: hidden;
  border: 1px solid #dbe3ef;
  border-radius: 8px;
  background: #fff;
  transition: border-color .16s ease, box-shadow .16s ease;
}

.datasource-group:hover {
  border-color: #cbd5e1;
}

.datasource-group.is-selected {
  border-color: #a5b4fc;
  box-shadow: 0 0 0 1px rgba(99, 102, 241, .08);
}

.datasource-group-header {
  min-width: 0;
  min-height: 48px;
  display: grid;
  grid-template-columns: 22px minmax(0, 1fr) auto;
  /* 2026-10-11（用户截图反馈）：就绪徽标独立成第三行，不再挤标题行 */
  grid-template-areas:
    'expand identity actions'
    'expand subline subline'
    'expand readiness readiness';
  align-items: center;
  gap: 1px 6px;
  padding: 6px 7px 6px 6px;
  background: #f8fafc;
}

/* 就绪徽标行（数据来源级）：可换行、不截断、不设固定高度 */
.datasource-group-readiness-badges {
  grid-area: readiness;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  margin-top: 2px;
  min-width: 0;
  align-self: start;
}

/* 表行下的就绪徽标行：与表名对齐（左侧箭头列 + 内边距），可换行 */
.datasource-table-readiness-badges {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  margin: 2px 0 4px 26px;
  min-width: 0;
}

.datasource-group-readiness-badges .tree-type-review-badge,
.datasource-group-readiness-badges .tree-identity-badge,
.datasource-table-readiness-badges .tree-type-review-badge,
.datasource-table-readiness-badges .tree-identity-badge {
  margin-top: 0;
  align-self: center;
}

/* `+N` 折叠徽标：弱样式，只做"还有几项"的提示 */
.tree-readiness-badge--more {
  flex-shrink: 0;
  height: 18px;
  display: inline-flex;
  align-items: center;
  padding: 0 6px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #f8fafc;
  color: #64748b;
  font-size: 11px;
  line-height: 16px;
  white-space: nowrap;
}

.datasource-expand-button {
  grid-area: expand;
}

.datasource-group-identity {
  grid-area: identity;
}

.datasource-group-actions {
  grid-area: actions;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 2px;
}

/* 第二行：类型/质量摘要/表数 + 徽标，名称独占第一行不再被横向挤压 */
.datasource-group-subline {
  grid-area: subline;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
}

.datasource-group-subline-meta {
  min-width: 0;
  overflow: hidden;
  color: #64748b;
  font-size: 11px;
  line-height: 15px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.datasource-group-subline-badges {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 4px;
  margin-left: auto;
}

.datasource-group-subline-badges .tree-change-badge {
  margin-top: 0;
  align-self: center;
}

.datasource-group.is-expanded .datasource-group-header {
  border-bottom: 1px solid #e2e8f0;
}

.datasource-group.is-selected .datasource-group-header {
  background: #f5f7ff;
}

.datasource-group.is-selected-directly .datasource-group-header {
  background: #eef2ff;
}

.datasource-expand-button,
.datasource-table-expand-button,
.datasource-more-button,
.datasource-table-preview {
  display: inline-grid;
  place-items: center;
  border: 0;
  background: transparent;
  color: #64748b;
  cursor: pointer;
}

.datasource-expand-button {
  width: 22px;
  height: 28px;
  border-radius: 5px;
  font-size: 11px;
}

.datasource-expand-button:hover,
.datasource-table-expand-button:hover,
.datasource-more-button:hover,
.datasource-table-preview:hover {
  background: #e9edff;
  color: #4338ca;
}

.datasource-chevron {
  transition: transform .16s ease;
}

.datasource-expand-button.expanded .datasource-chevron,
.datasource-table-expand-button.expanded .datasource-chevron {
  transform: rotate(90deg);
}

.datasource-group-identity,
.datasource-table-identity,
.datasource-field-identity {
  min-width: 0;
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  text-align: left;
  cursor: pointer;
}

.datasource-group-identity {
  min-width: 0;
  display: flex;
  align-items: center;
  overflow: hidden;
}

.datasource-group-name {
  min-width: 0;
  overflow: hidden;
  color: #0f172a;
  font-size: 13px;
  font-weight: 600;
  line-height: 18px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.datasource-more-button {
  width: 26px;
  height: 26px;
  border-radius: 5px;
  font-size: 15px;
}

.datasource-table-list {
  min-width: 0;
  background: #fff;
}

.datasource-table-empty {
  padding: 14px 12px;
  color: #94a3b8;
  font-size: 12px;
  text-align: center;
}

.datasource-table-group + .datasource-table-group {
  border-top: 1px solid #edf1f5;
}

.datasource-table-group.is-selected {
  background: #fafbff;
}

.datasource-table-row {
  min-width: 0;
  min-height: 42px;
  display: grid;
  /* 2026-10-12：表行左侧的图标已去掉，首列只保留展开箭头（原来占了两列 20px，表名被挤进 20px 的箭头列） */
  grid-template-columns: 20px minmax(0, 1fr);
  grid-auto-flow: column;
  grid-auto-columns: auto;
  align-items: center;
  gap: 5px;
  padding: 5px 7px 5px 6px;
  color: #334155;
}

.datasource-table-row:hover {
  background: #f8fafc;
}

.datasource-table-row.is-selected-directly {
  background: #eef2ff;
  color: #312e81;
}

/* 多选（Ctrl/⌘ 点击）的表：与「当前选中」区分开——多选用左侧不到边的整块底色 + 描边，
   而不是彩色左侧竖条（用户明确禁止左侧竖条装饰）。 */
.datasource-table-row.is-multi-selected {
  background: #e0e7ff;
  box-shadow: inset 0 0 0 1px #a5b4fc;
  border-radius: 6px;
  color: #312e81;
}

.datasource-table-row.is-multi-selected:hover {
  background: #dbe3ff;
}

/* 多选表 → 一键映射操作条：贴着数据来源树底部（用户 2026-09-29） */
.source-table-selection-bar {
  position: sticky;
  bottom: 0;
  z-index: 3;
  margin-top: 8px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border: 1px solid #c7d2fe;
  border-radius: 8px;
  background: #eef2ff;
  color: #312e81;
  font-size: 12px;
}

.source-table-selection-count {
  font-weight: 600;
}

.source-table-selection-hint {
  flex: 1 1 100%;
  order: 3;
  color: #4f46e5;
  opacity: .85;
}

.source-table-selection-map,
.source-table-selection-clear {
  border-radius: 6px;
  font-size: 12px;
  cursor: pointer;
}

.source-table-selection-map {
  margin-left: auto;
  padding: 3px 10px;
  border: 1px solid #4f46e5;
  background: #4f46e5;
  color: #fff;
}

.source-table-selection-map:hover {
  background: #4338ca;
}

.source-table-selection-clear {
  padding: 3px 8px;
  border: 1px solid #c7d2fe;
  background: #fff;
  color: #4338ca;
}

.source-table-selection-clear:hover {
  border-color: #a5b4fc;
}

/* 表行右键菜单：挂在 body 上的固定定位浮层 */
.source-table-context-backdrop {
  position: fixed;
  inset: 0;
  z-index: 1090;
}

.source-table-context-menu {
  position: fixed;
  z-index: 1091;
  min-width: 208px;
  padding: 4px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  box-shadow: 0 8px 24px rgba(15, 23, 42, .14);
}

.source-table-context-item {
  display: block;
  width: 100%;
  padding: 7px 10px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #1f2937;
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}

.source-table-context-item:hover {
  background: #eef2ff;
  color: #3730a3;
}

.source-table-context-item:disabled,
.source-table-selection-map:disabled {
  color: #94a3b8;
  background: #f8fafc;
  border-color: #e2e8f0;
  cursor: not-allowed;
}

.source-table-context-item.is-danger {
  color: #b91c1c;
}

.source-table-context-item.is-danger:hover {
  background: #fef2f2;
  color: #991b1b;
}

.source-table-context-divider {
  height: 1px;
  margin: 4px 6px;
  background: #eef2f7;
}

.datasource-table-expand-button,
.datasource-table-expand-spacer {
  width: 20px;
  height: 26px;
}

.datasource-table-expand-button {
  border-radius: 5px;
  font-size: 10px;
}

.datasource-table-identity {
  display: grid;
  align-content: center;
  gap: 1px;
  overflow: hidden;
}

.datasource-field-identity {
  display: flex;
  align-items: baseline;
  gap: 6px;
  overflow: hidden;
}

.datasource-table-identity strong,
.datasource-table-identity span,
.datasource-field-identity strong,
.datasource-field-identity span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.datasource-field-identity .datasource-field-pk {
  flex: none;
  overflow: visible;
  text-overflow: clip;
  white-space: nowrap;
  padding: 0 4px;
  border-radius: 4px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 9px;
  font-weight: 700;
  line-height: 14px;
}

.datasource-table-identity strong {
  color: inherit;
  font-size: 12px;
  font-weight: 500;
  line-height: 16px;
}

.datasource-table-identity .datasource-table-alias {
  min-width: 0;
  display: block;
  color: #94a3b8;
  font-size: 10px;
  line-height: 14px;
}

.datasource-table-identity .datasource-table-alias.is-empty {
  color: #cbd5e1;
}

/* 表名第二行：中文别名 + 数据量（2026-11-06）。放在同一行避免每条表目多占一行高度；
   别名可省略，数据量不压缩（flex: none），保证用户始终看得到数据量。 */
.datasource-table-subline {
  display: flex;
  align-items: baseline;
  gap: 6px;
  min-width: 0;
  overflow: hidden;
}

.datasource-table-subline .datasource-table-alias {
  flex: 0 1 auto;
}

.datasource-table-rowcount {
  flex: none;
  color: #64748b;
  font-size: 10px;
  line-height: 14px;
  white-space: nowrap;
}

/* 空表是正常数据状态：用中性灰徽标表达，不用错误色。 */
.datasource-table-rowcount.is-empty {
  padding: 0 4px;
  border-radius: 4px;
  background: #f1f5f9;
  color: #94a3b8;
}

.datasource-table-rowcount.is-estimated {
  color: #94a3b8;
}

.datasource-table-rowcount.is-unknown {
  color: #cbd5e1;
}

.datasource-table-preview {
  width: 24px;
  height: 24px;
  border-radius: 5px;
  opacity: 1;
}

.datasource-table-preview:focus-visible {
  opacity: 1;
}

.datasource-field-list {
  padding: 2px 0 5px;
  border-top: 1px dashed #e2e8f0;
  background: #fbfdff;
}

.datasource-field-overflow-toggle {
  width: calc(100% - 26px);
  margin: 4px 6px 2px 20px;
  padding: 4px 8px;
  border: 1px dashed #c7d2fe;
  border-radius: 6px;
  background: #f8faff;
  color: #4f46e5;
  font-size: 12px;
  cursor: pointer;
}

.datasource-field-overflow-toggle:hover {
  border-style: solid;
  background: #eef2ff;
}

.datasource-field-row {
  min-width: 0;
  min-height: 28px;
  display: grid;
  grid-template-columns: 18px minmax(0, 1fr) auto;
  grid-auto-flow: column;
  grid-auto-columns: auto;
  align-items: center;
  gap: 5px;
  margin: 0 6px 0 20px;
  padding: 2px 3px 2px 8px;
  border-radius: 5px;
  color: #475569;
}

.datasource-field-row:hover {
  background: #f1f5f9;
}

.datasource-field-row.is-selected,
.datasource-field-row.is-source-active {
  background: #eef2ff;
  color: #312e81;
}

.datasource-field-row.is-source-related {
  box-shadow: inset 2px 0 0 #818cf8;
}

.datasource-field-icon {
  color: #94a3b8;
  font-size: 12px;
}

.datasource-field-identity strong {
  color: inherit;
  font-size: 12px;
  font-weight: 400;
}

.datasource-field-identity span {
  color: #94a3b8;
  font-size: 10px;
}

.tree-rule-status-icon {
  width: 18px;
  height: 18px;
  display: inline-grid;
  place-items: center;
  justify-self: end;
  border-radius: 999px;
  color: #94a3b8;
  font-size: 13px;
}

.tree-rule-status-icon--direct {
  color: #4f46e5;
  background: rgba(79, 70, 229, .08);
}

.tree-rule-status-icon--rule {
  color: #2563eb;
  background: rgba(37, 99, 235, .08);
}

.tree-rule-status-icon--identity {
  color: #7c3aed;
  background: rgba(124, 58, 237, .1);
}

.tree-rule-status-icon--missing {
  color: #d97706;
  background: rgba(245, 158, 11, .12);
}

.tree-rule-status-icon--empty {
  color: #94a3b8;
  background: #f1f5f9;
}

</style>






<style scoped>
/* 数据来源的「批量删除」：与模块顶栏同族的胶囊样式，弱红字表达破坏性（用户 2026-09-25） */
.pane-batch-delete-btn {
  flex: 0 0 auto;
  /* 侧栏那一行会把这颗按钮撑满整宽（真机实测 298px）→ 给紧凑上限，不依赖父容器是 flex 还是 grid */
  max-width: 108px;
  width: max-content;
  justify-self: start;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 10px;
  border: 1px solid #e8ecf3;
  border-radius: 999px;
  background: #fff;
  color: #b91c1c;
  font-size: 12px;
  cursor: pointer;
  transition: background-color .14s ease, border-color .14s ease, color .14s ease;
}
.pane-batch-delete-btn:hover { background: #fef2f2; border-color: #fecaca; color: #991b1b; }
</style>




<style scoped>
/* 树列底部固定操作区（用户 2026-09-25）：树在上方滚动，这里始终贴在列底。
   作用域=「这棵树」的动作；项目级动作仍在模块功能顶栏。 */
.tree-action-bar {
  flex: 0 0 auto;
  display: flex;
  align-items: stretch;
  gap: 0;
  padding: 0;
  border-top: 1px solid #eef0f2;
  background: #fff;
}
.tree-action-bar-btn {
  flex: 1 1 50%;
  min-width: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  height: 40px;
  padding: 0 8px;
  border: 0;
  border-radius: 0;
  background: transparent;
  color: #334155;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color .14s ease, color .14s ease;
}
/* 中间一条竖分割线：挂在第二个按钮的左边界上，不额外占宽 */
.tree-action-bar-btn + .tree-action-bar-btn {
  border-left: 1px solid #eef0f2;
}
.tree-action-bar-btn:hover { background: #f6f8fb; color: #1e293b; }
/* 用户 2026-09-25：页面**主体**动作就在这里 —— 「新建数据来源」做实心主按钮，
   与画布上方那三颗次级按钮形成明确层级（主体不能被配置类按钮抢走）。 */
.tree-action-bar-btn.is-primary {
  background: #4f46e5;
  color: #fff;
  font-weight: 600;
}
.tree-action-bar-btn.is-primary:hover { background: #4338ca; color: #fff; }
.tree-action-bar-btn.is-danger { color: #b91c1c; }
.tree-action-bar-btn.is-danger:hover { background: #fef2f2; color: #991b1b; }
</style>




<style scoped>
/* 用户 2026-09-25：左列顶部搜索区块（.tree-toolbar）要与右列顶部按钮条（.module-toolbar，40px）**等高**。
   原来靠上下各 10px 内边距撑出 45px，比右侧高 5px，两列第一行就不齐。
   现在固定 40px + 垂直居中：搜索框中心 68 = 右侧按钮中心 68，两列第一行完全对齐。 */
.resource-shell .tree-toolbar {
  height: 40px;
  min-height: 40px;
  box-sizing: border-box;
  align-items: center;
  padding-top: 0;
  padding-bottom: 0;
}
</style>





<style scoped>
/* 底部主按钮的三角形（用户 2026-09-25）：提示悬停还有其它建模方式可选。 */
.tree-action-bar-caret {
  margin-left: 1px;
  font-size: 10px;
  opacity: .85;
}

/* 顶部「批量操作」：从只有图标的 ⋯ 改成带文字 + 三角的按钮（用户 2026-09-25 问"应该怎么做"）——
   图标-only 表达不出"这里能做破坏性批量操作"，而且它是本体页唯一的全局清理入口，必须可发现。
   数据来源模块不显示它（那边的批量删除已挪到数据来源行的 ⋯ 菜单里）。 */
.pane-more-action--labeled {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  width: auto;
  height: 26px;
  padding: 0 8px;
  border: 1px solid #e8ecf3;
  border-radius: 6px;
  background: #fff;
  color: #52607a;
  font-size: 12px;
}
.pane-more-action--labeled:hover { background: #f8faff; border-color: #c7d2fe; color: #4338ca; }
.pane-more-action__caret { font-size: 10px; opacity: .8; }
</style>


<style scoped>
.tree-config-bar {
  flex: 0 0 auto;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px;
  padding: 6px 8px;
  border-top: 1px solid #eef0f2;
  background: #f8fafc;
}
.tree-config-bar__btn {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 32px;
  padding: 4px 8px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
  color: #334155;
  font-size: 12px;
  font-weight: 500;
  text-align: start;
  cursor: pointer;
}
.tree-config-bar__btn :deep(.anticon) { flex: 0 0 auto; color: #64748b; }
.tree-config-bar__btn:hover { background: #eef2ff; color: #4338ca; }
.tree-config-bar__btn:focus-visible { outline: 2px solid #6366f1; outline-offset: -2px; }
</style>

<style scoped>
/* 底部操作区上方的「批量操作」通栏（用户 2026-09-25）：刻意做得不显眼——
   整行通栏、细字灰字、无边框、悬停才出现浅底；点开仍是原来的 6 项破坏性批量操作。 */
.batch-action-bar {
  flex: 0 0 auto;
  display: flex;
  justify-content: center;
  border-top: 1px solid #f1f3f7;
  background: #fff;
}
.batch-action-bar__btn {
  flex: 1 1 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  height: 28px;
  border: 0;
  background: transparent;
  color: #94a3b8;
  font-size: 11.5px;
  cursor: pointer;
  transition: background-color .14s ease, color .14s ease;
}
.batch-action-bar__btn:hover { background: #f8fafc; color: #64748b; }
.batch-action-bar__caret { font-size: 10px; opacity: .9; }
</style>

<style scoped>
/* 用户 2026-09-25：批量操作通栏要位于底部操作区**上方**。
   模板里它插在两个底部操作区之间（data / objects 各一块），直接用 CSS order 排序更稳：
   pane-head 与 tree 用默认 order 0；通栏 order 1；两块底部操作区 order 2。
   用户 2026-10-09：数据来源模块的那条换成了 .tree-config-bar（三颗项目级入口），同一格、同一个 order。 */
.resource-pane > .batch-action-bar { order: 1; }
.resource-pane > .tree-config-bar { order: 1; }
.resource-pane > .tree-action-bar { order: 2; }
</style>

<style scoped>
/* 说明：下面这条 :empty 规则在真机上**没生效**（该元素含注释/文本节点，不算 empty），
   真正生效的是模板上的 v-if="paneHeadVisible && activeRailTab !== 'objects'"。保留此规则作兜底。 */
/* 用户 2026-09-25：本体模型左列上方有一大片空白 —— 第一块 .pane-head 高 56px 但**内容为空**
   （本体标题块本就不显示、顶部的建模动作/新增业务域又已下移到底部），纯白占位。
   用 :empty 让它"没内容就不占位"：将来若往这个头部再放东西，它会自动恢复显示。 */
.resource-shell .pane-head:empty {
  display: none;
}
</style>





<style scoped>
/* 用户 2026-09-25：本体对象树的对象行改成两行 —— 第一行中文名，第二行英文名（class_name）。
   只对对象行生效（模板给它加了 .tree-node-label--object），不影响属性/关系等其它行。 */
.tree-node-label--object {
  flex-direction: column;
  align-items: flex-start;
  gap: 1px;
  min-width: 0;
}
.tree-node-label--object .tree-node-en {
  display: block;
  /* 独占一行：徽标 + 中文名在第一行，英文名换到第二行（用户 2026-09-29） */
  flex-basis: 100%;
  max-width: 100%;
  overflow: hidden;
  color: #94a3b8;
  font-size: 11px;
  line-height: 1.2;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>



<style scoped>
/* 底部「发布」按钮右上角的发布检查角标（用户 2026-09-25）：与左栏「发布检查」胶囊角标同逻辑同配色。 */
.tree-action-bar-btn { position: relative; }
.tree-action-bar-badge {
  position: absolute;
  top: -6px;
  right: 6px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 14px;
  height: 14px;
  padding: 0 4px;
  border-radius: 999px;
  background: #dcfce7;
  color: #15803d;
  font-size: 9px;
  line-height: 1;
}
.tree-action-bar-badge.is-danger { background: #dc2626; color: #fff; }
</style>











<style scoped>
/* 用户 2026-09-29 修正：对象行两行的真正容器是 `.tree-main`（.tree-node-label 只是外层），
   之前把 flex-direction: column 加在外层，所以英文名仍与中文并排（真机实测 below=false）。 */
/* 用户 2026-09-29 修正：对象行要「徽标 + 中文名同一行，英文名单独第二行」——
   上一版把 .tree-main 整体改成 column，导致徽标/中文/英文各占一行（用户反馈"对象两个字单独起一行"）。
   现在用 flex-wrap + 让英文名独占一行实现。 */
.tree-node-label--object .tree-main {
  display: flex;
  flex-direction: row;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px 5px;
  min-width: 0;
}
.tree-node-label--object .tree-node-en {
  display: block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #94a3b8;
  font-size: 11px;
  line-height: 1.2;
}
</style>


<style scoped>
/* 用户 2026-09-29：本体树字号/字重收敛，解决"树的字体看着不对、比左栏菜单还重"的问题。
   实测原值：树名 14px/600/近黑（全页最重），左栏菜单 13px/400/灰蓝，类型徽标 10px/700/橙色。
   现在：树名统一 13px/500/深灰（与左栏菜单同一档），徽标由橙色高饱和降为中性灰底白字风格，英文名保持 11px。 */
.tree-node-title .tree-node-name {
  color: #334155;
  font-size: 13px;
  font-weight: 500;
}
/* 类型徽标（域/对象/属性）：中性化，不再用橙色高饱和 + 700 字重抢视线 */
.tree-node-title .tree-node-type-badge {
  border: 0;
  border-radius: 4px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 10px;
  font-weight: 500;
  line-height: 16px;
}
/* 两行对象行：行内留白稍放大，避免 13px 主行 + 11px 次行挤在一起 */
.tree-node-label--object {
  padding-top: 3px;
  padding-bottom: 3px;
}
.tree-node-label--object .tree-node-name { line-height: 18px; }
.tree-node-label--object .tree-node-en { line-height: 14px; }
/* 用户 2026-09-30：域标签改**亮** —— 上面那条 `.tree-node-title .tree-node-type-badge`（更靠后、更具体）
   会把 `.tree-node-type-badge--ontology-domain` 的配色覆盖成灰底 #f1f5f9，所以这里用**同等具体度 + 更靠后**
   把域标签盖回来：主题强调色实心 + 白字（对象/属性标签仍走通用灰底规则，不受影响）。 */
.tree-node-title .tree-node-type-badge--ontology-domain {
  border: 0;
  background: #4f46e5;
  color: #fff;
}
</style>

<style scoped>
/* 用户 2026-09-29 修复（本体树被压扁 / 数据来源树同样 + 底部两排按钮"跑到上面去"）：
   左栏在 .workbench-grid 里的摆放必须由**本组件自己**声明。
   父组件 ProjectWorkbench 里那条 `.workbench-grid > .resource-shell { grid-row: 1 / span 2 }`
   在真机上没匹配到本组件根元素（同段的 `.left-panel-resize-handle` 能匹配，说明是跨组件根元素的 scoped 属性问题），
   于是左栏被**隐式自动放置**到第 1 行：本体树能渲染出 23 行后，左栏高度被自身内容支配（真机曾测出 grid rows=271px 581px、
   左栏只剩 271px、树仅 160px）；数据来源树同样是这个原因。
   这里用本组件 scoped 规则显式声明定位，保证跨两行、撑满高度。 */
.resource-shell {
  grid-column: 1;
  grid-row: 1 / span 2;
  min-height: 0;
}
</style>


<style scoped>
/* 用户 2026-09-29：域行的第二行「N 个对象 · M 个属性」——与对象行的英文名同一套两行写法
   （父级是 flex row，所以用 flex-basis: 100% 让它独占第二行）。 */
.tree-node-title--ontology-domain .tree-main {
  display: flex;
  flex-direction: row;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px 5px;
  min-width: 0;
}
.tree-node-title--ontology-domain .tree-node-domain-stats {
  display: block;
  flex-basis: 100%;
  max-width: 100%;
  overflow: hidden;
  color: #94a3b8;
  font-size: 11px;
  line-height: 14px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.tree-node-title--ontology-domain {
  padding-top: 3px;
  padding-bottom: 3px;
}
</style>

<style scoped>
/* 用户 2026-09-29：本体对象树向数据来源树看齐 —— "去缩进、去图标占位、域行做成卡片头"，
   目标是省掉左侧多出的横向空间。保留 a-tree 的全部交互（展开/选中/逐行操作/批量/映射标签），只改视觉，
   因此全部用 :deep() 覆写 ant-tree 内部 DOM。 */
/* ① 干掉层级缩进（它的 indent-unit 同时承载 show-line 的贯穿竖线） */
.resource-tree--objects :deep(.ant-tree-indent) { display: none; }
/* ② 展开/收起方块图标收窄成一个小三角位，不再占大面积 */
.resource-tree--objects :deep(.ant-tree-switcher) {
  width: 16px;
  min-width: 16px;
  margin-right: 2px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.resource-tree--objects :deep(.ant-tree-node-content-wrapper) { padding: 0; }
.resource-tree--objects :deep(.ant-tree-treenode) { padding-bottom: 0; }
/* ③ 域行 = 卡片头：浅底 + 描边 + 圆角，先把"域"立起来 */
.resource-tree--objects :deep(.tree-node-title--ontology-domain) {
  margin: 6px 0 2px;
  padding: 6px 8px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}
/* ④ 对象行 / 属性行改用"小缩进"表达层级，替代 ant-tree 的大缩进 */
.resource-tree--objects :deep(.tree-node-title--ontology-object) { padding-left: 14px; }
.resource-tree--objects :deep(.tree-node-title--ontology-attribute) { padding-left: 28px; }
/* ⑤ 选中态保持可见（保留 a-tree 的选中类，不额外加左侧竖条） */
.resource-tree--objects :deep(.ant-tree-node-selected .tree-node-title--ontology-domain) {
  border-color: #c7d2fe;
  background: #eef2ff;
}
</style>


<style scoped>
/* 用户 2026-09-29：域卡片外壳（对齐数据来源树 .datasource-group 的观感）——
   卡片之间留 8px、圆角描边白底；卡片内那棵小树只负责对象/属性行。 */
.ontology-domain-list {
  display: grid;
  gap: 8px;
  padding: 8px 8px 12px;
}
.ontology-domain-card {
  min-width: 0;
  overflow: hidden;
  border: 1px solid #dbe3ef;
  border-radius: 8px;
  background: #fff;
  transition: border-color .16s ease, box-shadow .16s ease;
}
.ontology-domain-card:hover { border-color: #cbd5e1; }
.ontology-domain-card.is-selected {
  border-color: #a5b4fc;
  box-shadow: 0 0 0 1px rgba(99, 102, 241, .08);
}
/* 卡片内的树去掉外框与多余内边距；域行变成卡片内的"标题带"（不再是自带边框的小卡片） */
.ontology-domain-card :deep(.ant-tree) { background: transparent; }
.ontology-domain-card :deep(.ant-tree-indent) { display: none; }
.ontology-domain-card :deep(.ant-tree-node-content-wrapper) { padding: 0; }
.ontology-domain-card :deep(.ant-tree-treenode) { padding-bottom: 0; }
.ontology-domain-card :deep(.tree-node-title--ontology-domain) {
  margin: 0;
  padding: 7px 8px;
  border: 0;
  border-bottom: 1px solid #eef2f7;
  border-radius: 0;
  background: #f8fafc;
}
.ontology-domain-card :deep(.tree-node-title--ontology-object) { padding: 5px 8px 5px 14px; }
.ontology-domain-card :deep(.tree-node-title--ontology-attribute) { padding: 4px 8px 4px 26px; }
</style>


<style scoped>
/* 用户 2026-09-29：本体对象树的展开箭头严格对齐数据来源树（数值直接取自 .datasource-expand-button/.datasource-chevron）。 */
.ontology-tree-toggle {
  display: inline-grid;
  place-items: center;
  /* 用户 2026-09-30：收紧边距时把热区从 22px 缩到 14px，热区过小 → 出现"有时点不动/点成选中行"。
     这里放大到 20×28、撑满行高并给手型光标，保证稳定可点。 */
  width: 20px;
  height: 28px;
  min-height: 28px;
  border-radius: 5px;
  color: #64748b;
  font-size: 11px;
  cursor: pointer;
}
.ontology-tree-toggle:hover { background: #e9edff; color: #4338ca; }
.ontology-tree-chevron { transition: transform .16s ease; pointer-events: none; }
.ontology-tree-toggle.expanded .ontology-tree-chevron { transform: rotate(90deg); }
/* 箭头容器（a-tree 的 switcher）：与热区同宽、撑满行高、手型光标 —— 点箭头格任意位置都能展开/收起。 */
.ontology-domain-card :deep(.ant-tree-switcher) {
  width: 20px;
  min-width: 20px;
  height: 100%;
  margin-right: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}
/* 用户 2026-09-29：**整体取消左缩进** —— 域/对象/属性全部与卡片内边缘对齐（原来是 14/26px 逐级缩进）。 */
.ontology-domain-card :deep(.tree-node-title--ontology-object) { padding: 5px 8px; }
.ontology-domain-card :deep(.tree-node-title--ontology-attribute) { padding: 4px 8px; }
</style>


<style scoped>
/* 用户 2026-09-30：① 域行底纹要**覆盖左侧展开/收起箭头格**（原来底纹只画在 .tree-node-title 上，
   箭头所在的 .ant-tree-switcher 在它外面，所以左侧露出一格白）；② 域/对象/属性三行统一左对齐、不再有缩进。 */
.ontology-domain-card :deep(.ant-tree-treenode:has(.tree-node-title--ontology-domain)) {
  /* 用户 2026-09-30：① 域行底纹**加深**（#f8fafc → 主题浅靛蓝 #eef2ff），让"域"和"对象"一眼可分；
     ② 显式声明 background-image:none，保证是**纯色**不是渐变；
     ③ 左右不留内边距 → 底纹/选中**含左侧箭头格**，整行一体，不把箭头和文字区分开。 */
  background: #eef2ff;
  background-image: none;
  border-bottom: 1px solid #e0e7ff;
  padding: 3px 0;
}
/* 用户 2026-09-30：行内操作按钮所在区域（右侧图标条）与文字容器一律**透明**，不要白底
   —— 原来它们带白底，落在域行浅底上就是几块白斑。 */
.ontology-domain-card :deep(.tree-row-actions),
.ontology-domain-card :deep(.tree-row-actions--ontology),
.ontology-domain-card :deep(.tree-main),
.ontology-domain-card :deep(.tree-node-label) {
  background: transparent;
  background-image: none;
}
/* 用户 2026-09-30：整棵树的行一律**纯色**（显式关掉任何渐变），避免"每行颜色像渐变"的观感。 */
.ontology-domain-card :deep(.ant-tree-treenode),
.ontology-domain-card :deep(.ant-tree-node-content-wrapper),
.ontology-domain-card :deep(.tree-node-title) {
  background-image: none;
}
.ontology-domain-card :deep(.ant-tree-treenode:has(.tree-node-title--ontology-domain) .tree-node-title--ontology-domain) {
  margin: 0;
  padding: 4px 2px;
  border: 0;
  border-radius: 0;
  background: transparent;
}
.ontology-domain-card.is-selected :deep(.ant-tree-treenode:has(.tree-node-title--ontology-domain)) {
  background: var(--color-accent-soft, #eef2ff);
}
/* 三行统一：内容从卡片内边缘开始（switcher 22px + 统一 6px 间隔），属性行与对象行左边缘严格对齐 */
.ontology-domain-card :deep(.ant-tree-treenode) { padding-left: 0; }
.ontology-domain-card :deep(.ant-tree-switcher) { width: 22px; min-width: 22px; margin: 0; }
.ontology-domain-card :deep(.tree-node-title--ontology-object),
.ontology-domain-card :deep(.tree-node-title--ontology-attribute) {
  padding: 5px 6px 5px 0;
}
</style>


<style scoped>
/* 用户 2026-09-30：域行的底纹/选中一律**整行**表达（含右侧操作图标 ＋📁✏️🗑），
   不再只框住标题把图标隔在外面。历史上我在 .tree-node-title--ontology-domain 上留过
   「边框 + 圆角 + 底色」的旧规则（本轮遗留），会叠加出"隔开的一圈"，这里统一清掉：
   标题自身无边框、无圆角、无底色；底纹与选中态全部由整行 treenode / 卡片承载。 */
.resource-tree--objects :deep(.tree-node-title--ontology-domain),
.ontology-domain-card :deep(.tree-node-title--ontology-domain),
.ontology-domain-card :deep(.ant-tree-node-selected .tree-node-title--ontology-domain),
.ontology-domain-card :deep(.tree-node-title--ontology-domain:focus-within) {
  margin: 0;
  padding: 4px 2px;
  border: 0;
  border-radius: 0;
  background: transparent;
  box-shadow: none;
}
/* 选中/悬停的整行底色：左边缘不带圆角（圆角只由卡片外壳给，保证左右对称） */
.ontology-domain-card :deep(.ant-tree-treenode:has(.tree-node-title--ontology-domain)) {
  border-radius: 0;
}
.ontology-domain-card :deep(.ant-tree-treenode:has(.tree-node-title--ontology-domain):hover) {
  background: #f1f5f9;
}
.ontology-domain-card.is-selected :deep(.ant-tree-treenode:has(.tree-node-title--ontology-domain)) {
  background: var(--color-accent-soft, #eef2ff);
}
</style>

<style scoped>
/* 用户 2026-09-30：让域行的"内容容器 + 标题"**撑满整行** —— ant-tree 的 content-wrapper 默认宽度随内容，
   右侧操作图标（＋📁✏️🗑）会被挤到行外，看起来就像"底纹把图标隔开了"。
   这里把 wrapper 与 title 都设为一撑满的 flex 行，图标自然落在底纹内。 */
.ontology-domain-card :deep(.ant-tree-node-content-wrapper) {
  flex: 1 1 auto;
  width: 100%;
  min-width: 0;
  display: flex;
  align-items: center;
}
.ontology-domain-card :deep(.ant-tree-treenode) {
  width: 100%;
  display: flex;
  align-items: center;
}
.ontology-domain-card :deep(.tree-node-title) {
  flex: 1 1 auto;
  min-width: 0;
  width: 100%;
  display: flex;
  align-items: center;
}
</style>

<style scoped>
/* 用户 2026-09-30：本体树本来就窄（栏宽 258px），左侧却叠了近 48px 边距。逐项收紧：
   tree 容器 6 → 0（仅 objects 页）、卡片列表 8 → 3、行内边距 6 → 2、箭头按钮 22 → 16。
   合计省下约 21px，徽标起点从 ~48px 收到 ~27px；对象/属性行同步受益（它们共用同一左基线）。 */
.resource-tree--objects { padding-left: 0; padding-right: 4px; }
.ontology-domain-list { padding: 4px 3px 8px; }
/* 用户 2026-09-30：域行左右不留内边距 —— 底纹/选中要**含左侧箭头格**，整行一体
   （原来这里是 padding: 3px 2px，会让底纹左右各缩进 2px，视觉上把箭头和文字分开）。 */
.ontology-domain-card :deep(.ant-tree-treenode:has(.tree-node-title--ontology-domain)) { padding: 3px 0; }
.ontology-domain-card :deep(.ant-tree-switcher) { width: 16px; min-width: 16px; margin: 0; }
.ontology-domain-card :deep(.tree-node-title--ontology-domain) { padding: 4px 2px; }
.ontology-domain-card :deep(.tree-node-title--ontology-object),
.ontology-domain-card :deep(.tree-node-title--ontology-attribute) { padding: 5px 6px 5px 0; }
</style>

<style scoped>
/* 用户 2026-09-30：本体树每行本来就有「类型徽标」（域/对象/属性），前面再叠一个类型图标是**重复信息**，
   在 258px 的窄栏里白占约 16px 左空间。这里只在**本体对象树卡片**里隐藏类型图标（数据来源页保持原样），
   域色标记保留（它表达的是"哪个域"，徽标表达"是什么类型"，两者不重复）。 */
.ontology-domain-card :deep(.tree-node-icon) { display: none; }
</style>

<style scoped>
/* 用户 2026-09-30 续：再把剩余左基线收掉 —— 箭头按钮 16→14、卡片列表内边距 3→2、标签容器左内边距归零。
   （上一轮我隐藏 .tree-node-icon 对本体的**域行**是空操作——域行本就不渲染该图标；对象行仍有该图标，保持隐藏并不亏。） */
/* 用户 2026-09-30：这条是文件里**最后**一条箭头宽度规则（原来 14px），会覆盖前面所有同名规则 → 统一到 20px，
   与 .ontology-tree-toggle 同宽，保证"点箭头格任意位置都能展开/收起"（14px 时热区过小，表现为"有时点不动/点成选中行"）。
   用户 2026-09-30 追加：在这里（最后生效位置）给**对象行**补一点点左缩进（8px）—— 之前对象行左内边距为 0，
   选中时类型标签完全贴住左边缘不好看；**属性行**是叶子、没有箭头，保持贴边，避免与对象标签错位。 */
.ontology-domain-card :deep(.ant-tree-switcher) { width: 20px; min-width: 20px; }
/* 用户 2026-09-30（和谐 / 对齐）：
   ① 对象行的缩进改加在**整行 treenode** 上（含左侧箭头格）→ 箭头与文字一起右移 8px，
      不再出现"箭头留在最左、文字单独右移"造成的空隙（用户：箭头位置也要跟着往右一点点）；
   ② 属性行左内边距只用 8px —— ant-tree 给**子级**还会渲染一个 20px 的 indent 单位（实测属性徽标因此比对象徽标多出 20px），
      所以 20(indent) + 8 = 28px ≈ 对象徽标 29px → 属性徽标与**对象徽标落在同一条左基线**上，
      与对象的子集列表视觉对齐（用户：要和对象的子集属性列表对齐）。
   ⚠️ 这三条必须保持"文件里最后生效"的位置：对象/属性行内边距在文件中出现多次，只有最后的生效。 */
.ontology-domain-card :deep(.ant-tree-treenode:has(.tree-node-title--ontology-object)) { padding-left: 8px; }
.ontology-domain-card :deep(.tree-node-title--ontology-object) { padding: 5px 6px 5px 0; }
.ontology-domain-card :deep(.tree-node-title--ontology-attribute) { padding: 5px 6px 5px 8px; }
/* 用户 2026-09-30：箭头格的**可点击高度 = 整行高度** —— 对象行是两行文字（名称 + 英文名/简称），
   行高可达 40px+，而箭头格原来只有 28px，行的上下留白点不到（这也是"箭头有时点不动"的来源之一）。
   `align-self: stretch` 让箭头格随行高拉伸，内部箭头块再撑满，整行高度都能点到。 */
.ontology-domain-card :deep(.ant-tree-switcher) {
  align-self: stretch;
  height: auto;
  min-height: 28px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}
.ontology-domain-card :deep(.ontology-tree-toggle) { height: 100%; min-height: 28px; }
/* 用户 2026-09-30：域行同理 —— 原来域行自己有 `padding: 3px 0`，箭头格只能长到内容盒（实测 44px）
   而行高 51px，上下各留 3~4px 点不到。把这段内边距从**行**挪到**标题**上（视觉间距不变），
   箭头格就能吃满整行高度。 */
.ontology-domain-card :deep(.ant-tree-treenode:has(.tree-node-title--ontology-domain)) { padding: 0; }
.ontology-domain-card :deep(.tree-node-title--ontology-domain) { padding: 7px 2px; }
.ontology-domain-list { padding: 4px 2px 8px; }
.ontology-domain-card :deep(.tree-node-label) { padding-left: 0; }
.ontology-domain-card :deep(.tree-node-title) { gap: 2px; }
</style>

<style scoped>
/* 用户 2026-09-30：本体树每行右侧的操作图标（＋📁✏️🗑…）原来带**白色底**，
   在域行的浅色底纹上就是几块突兀的白斑。这里统一改为**透明底**，hover 才出浅色反馈。
   用 data-tree-row-action 属性直击（该属性是这些按钮的稳定标记，见模板），同时兜住 .tree-row-actions 容器。 */
.ontology-domain-card :deep(.tree-row-actions) button,
.ontology-domain-card :deep(.tree-row-actions--ontology) button,
.ontology-domain-card :deep(button[data-tree-row-action]),
.ontology-domain-card :deep(.tree-node-title [data-tree-row-action]) {
  background: transparent;
  border-color: transparent;
  box-shadow: none;
}
.ontology-domain-card :deep(.tree-row-actions) button:hover,
.ontology-domain-card :deep(.tree-row-actions--ontology) button:hover,
.ontology-domain-card :deep(button[data-tree-row-action]:hover),
.ontology-domain-card :deep(.tree-node-title [data-tree-row-action]:hover) {
  background: rgba(15, 23, 42, .07);
}
</style>








<style scoped>
/* 用户 2026-10-09：**缩窄本体树与右侧的间距**。
   实测：左列 260px（grid 260/0/460）、树行到 252px、而标签只到 237px → 右侧空出 ~23px。
   根因**不是滚动条**（滚动条是 overlay 型，实占 0px）：是 `.tree-node-title` 这个 grid 的
   `gap: 2px 8px`（两处 8px 列间距 ≈16px）+ `.resource-tree` 的 `padding-right: 6px`。
   这里把间距收到 4px、右内边距收到 2px → 标签右边缘 ~252px，与右侧间距由 23px 降到 ~8px。 */
.resource-tree {
  padding-right: 2px;
}
.resource-tree .tree-node-title--ontology-domain,
.resource-tree .tree-node-title--ontology-object,
.resource-tree .tree-node-title--ontology-attribute {
  gap: 2px 4px;
}
</style>



<style scoped>
.resource-shell .tree-toolbar--data {
  display: flex;
  flex-wrap: wrap;
  height: auto;
  padding-block: 6px;
}
.tree-toolbar--data > :first-child { flex: 1 1 104px; min-width: 0; }
.source-tree-filters { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 6px; min-width: 0; }
.source-tree-filter { margin-inline: 0; font-size: 12px; white-space: nowrap; }
.source-structure-placeholder { min-width: 0; flex: 1; color: #64748b; overflow-wrap: anywhere; padding: 5px 8px; }
.is-structure-focused { background: #eef2ff; outline: 1px solid #a5b4fc; outline-offset: -1px; }
</style>
