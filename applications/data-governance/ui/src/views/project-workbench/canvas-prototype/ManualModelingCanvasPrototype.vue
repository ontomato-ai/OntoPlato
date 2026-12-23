<template>
  <Teleport to="body">
    <div v-if="open" class="mcp-overlay" @click.self="handleClose">
      <div class="mcp-dialog" role="dialog" aria-modal="true" aria-label="手动建模画布交互原型">
        <!-- ── 头部 ─────────────────────────────────────────────── -->
        <header class="mcp-head">
          <div class="mcp-head-title">
            <span class="mcp-head-mark"><ApartmentOutlined /></span>
            <div class="mcp-head-copy">
              <div class="mcp-head-line">
                <strong>手动建模画布</strong>
                <span class="mcp-proto-badge">交互原型 · 不写回本体</span>
                <span v-if="demoMode" class="mcp-demo-badge" :title="demoReason || '当前使用内置演示数据'">演示数据</span>
              </div>
              <p>两块画布：左侧拖表卡 / 看字段样例，右侧拖对象 / 看小属性节点；点字段或属性互相定位，逐表逐对象确认。</p>
            </div>
          </div>

          <div class="mcp-head-search">
            <a-input
              ref="searchInputRef"
              v-model:value="searchText"
              size="small"
              allow-clear
              placeholder="搜表 / 字段 / 对象 / 属性"
              title="Ctrl+K 聚焦搜索，回车定位第一个匹配"
              @pressEnter="focusFirstMatch"
            >
              <template #prefix><SearchOutlined /></template>
            </a-input>
          </div>

          <div class="mcp-head-metrics">
            <div class="mcp-metric">
              <b>{{ summary.mappedFieldCount }}</b>
              <span>/ {{ summary.fieldCount }} 字段已映射</span>
            </div>
            <div class="mcp-metric">
              <b>{{ confirmedTableCount }}</b>
              <span>/ {{ summary.tableCount }} 表已确认</span>
            </div>
            <div class="mcp-metric">
              <b>{{ confirmedObjectCount }}</b>
              <span>/ {{ summary.objectCount }} 对象已确认</span>
            </div>
          </div>

          <button type="button" class="mcp-close-btn" title="关闭（Esc）" @click="handleClose">
            <CloseOutlined />
          </button>
        </header>

        <!-- ── 工具条 ───────────────────────────────────────────── -->
        <div class="mcp-toolbar">
          <div class="mcp-filter-group">
            <button
              v-for="option in fieldFilterOptions"
              :key="option.value"
              type="button"
              class="mcp-filter-btn"
              :class="{ 'is-active': fieldFilter === option.value }"
              @click="fieldFilter = option.value"
            >
              {{ option.label }}<em>{{ option.count }}</em>
            </button>
          </div>

          <span v-if="demoMode" class="mcp-demo-note" :title="demoReason">
            <InfoCircleOutlined /> {{ demoReason || '接口未返回数据，正在使用内置演示数据' }}
          </span>
          <span v-if="sampleStatus.loading" class="mcp-sample-status">
            <LoadingOutlined /> 样例后台加载 {{ sampleStatus.done }}/{{ sampleStatus.total || '…' }}
          </span>

          <div class="mcp-toolbar-spacer" />

          <div class="mcp-legend">
            <span><i class="mcp-legend-dot is-mapped" />已映射</span>
            <span><i class="mcp-legend-dot is-unmapped" />未映射</span>
            <span><i class="mcp-legend-dot is-ignored" />已忽略</span>
            <span><i class="mcp-legend-node" />属性节点</span>
          </div>

          <button
            type="button"
            class="mcp-ghost-btn"
            :class="{ 'is-active': showAllRelations }"
            title="显示 / 隐藏右画布上的本体关系线（选中对象时默认显示它的关系）"
            @click="showAllRelations = !showAllRelations"
          >
            <LinkOutlined /> 关系线
          </button>
          <button type="button" class="mcp-ghost-btn" title="把左右画布缩放到刚好看见全部内容" @click="fitAll">
            <CompressOutlined /> 适应画布
          </button>
          <button type="button" class="mcp-ghost-btn" title="按自动布局重新摆放左右卡片" @click="resetLayout">
            <ReloadOutlined /> 重排布局
          </button>
          <button type="button" class="mcp-ghost-btn" @click="startGuidedReview">
            <AimOutlined /> 从头逐表确认
          </button>
          <button type="button" class="mcp-ghost-btn" :disabled="!hasLocalEdits" @click="resetLocalEdits(true)">
            <UndoOutlined /> 重置本页改动
          </button>
        </div>

        <!-- ── 双画布 ───────────────────────────────────────────── -->
        <div ref="bodyRef" class="mcp-canvases" :class="{ 'has-dock': focusMode, 'has-bar': Boolean(selectionBarKind) }">
          <!-- 左画布：数据来源 → 表卡 → 字段行 -->
          <section class="mcp-pane" :style="{ flex: `0 0 ${leftPercent}%` }">
            <div class="mcp-pane-head">
              <div class="mcp-pane-title">
                <DatabaseOutlined />
                <strong>数据来源</strong>
                <span>{{ tables.length }} 张表 · {{ sources.length }} 个数据来源</span>
              </div>
              <div class="mcp-pane-head-extra">
                <span class="mcp-head-chip">画布 {{ canvasTableNodes.length }}/{{ tableNodes.length }} 张</span>
                <button
                  v-if="hiddenTableCount"
                  type="button"
                  class="mcp-head-link"
                  @click="showAllTables = true"
                >显示全部</button>
                <span class="mcp-pane-hint">滚轮缩放 · 拖空白平移 · 拖表头移动</span>
              </div>
            </div>

            <div
              ref="leftViewportRef"
              class="mcp-viewport"
              @mousedown="startPan('left', $event)"
              @wheel.prevent="onWheel('left', $event)"
            >
              <div class="mcp-world" :style="worldStyle(leftView)">
                <article
                  v-for="table in canvasTableNodes"
                  :key="table.key"
                  class="mcp-canvas-node mcp-table-card"
                  :class="tableNodeClass(table)"
                  :style="nodeStyle(table)"
                  :ref="el => setTableEl(table.key, el)"
                >
                  <header
                    class="mcp-table-head"
                    title="拖动表头移动；双击聚焦这张表"
                    @mousedown="startNodeDrag('left', 'table', table, $event, () => selectTable(table))"
                    @dblclick.stop="enterTableFocus(table)"
                  >
                    <div class="mcp-table-head-main">
                      <div class="mcp-table-name">
                        {{ table.tableName }}
                        <span v-if="table.alias" class="mcp-table-alias">{{ table.alias }}</span>
                      </div>
                      <div class="mcp-table-meta">
                        <span>{{ table.fieldCount }} 字段</span>
                        <em>·</em>
                        <span class="is-mapped">{{ table.mappedFieldCount }} 已映射</span>
                        <span v-if="table.ignoredFieldCount" class="is-ignored">{{ table.ignoredFieldCount }} 已忽略</span>
                        <span v-if="table.unmappedFieldCount" class="is-unmapped">{{ table.unmappedFieldCount }} 未映射</span>
                      </div>
                      <div class="mcp-table-targets">
                        <template v-if="table.targetClassAliases.length">
                          <span v-for="alias in table.targetClassAliases.slice(0, 3)" :key="alias" class="mcp-target-chip">
                            → {{ alias }}
                          </span>
                          <span v-if="table.targetClassAliases.length > 3" class="mcp-target-more">
                            +{{ table.targetClassAliases.length - 3 }}
                          </span>
                        </template>
                        <span v-else class="mcp-target-none">未映射对象</span>
                        <span v-if="isTableConfirmed(table.key)" class="mcp-confirmed-pill">
                          <CheckCircleFilled /> 已确认
                        </span>
                      </div>
                    </div>
                    <div class="mcp-table-head-actions">
                      <button
                        v-if="mode === 'overview'"
                        type="button"
                        class="mcp-node-btn"
                        title="看这张表的样例数据"
                        @mousedown.stop
                        @click.stop="openSamplePanel(table)"
                      ><EyeOutlined /></button>
                      <button
                        type="button"
                        class="mcp-node-btn is-primary"
                        title="逐表确认"
                        @mousedown.stop
                        @click.stop="enterTableFocus(table)"
                      ><AimOutlined /></button>
                    </div>
                  </header>

                  <div class="mcp-field-list">
                    <div
                      v-for="field in displayedFields(table)"
                      :key="field.key"
                      class="mcp-field-row"
                      :class="fieldRowClass(table, field)"
                      :ref="el => setFieldEl(field.key, el)"
                      @mousedown.stop
                      @click.stop="selectField(table, field)"
                      @mouseenter="hoveredField = { tableKey: table.key, fieldKey: field.key }"
                      @mouseleave="hoveredField = null"
                    >
                      <span class="mcp-field-dot" :class="`is-${field.status}`" />
                      <span class="mcp-field-name" :title="field.name">{{ field.name }}</span>
                      <span class="mcp-field-type">{{ field.type }}</span>
                      <span class="mcp-field-samples">
                        <template v-if="field.sampleValues.length">
                          <span
                            v-for="(sample, index) in field.sampleValues.slice(0, 1)"
                            :key="index"
                            class="mcp-sample-chip"
                            :title="field.sampleValues.join(' / ')"
                          >{{ sample }}</span>
                          <span v-if="field.sampleValues.length > 1" class="mcp-sample-more">
                            +{{ field.sampleValues.length - 1 }}
                          </span>
                        </template>
                        <span v-else class="mcp-sample-empty">{{ table.sampleLoaded ? '暂无样例' : '样例待加载' }}</span>
                      </span>
                      <span class="mcp-field-target" :class="`is-${field.status}`">
                        <i class="mcp-target-dot" :style="{ background: fieldTargetColor(field) }" />
                        <template v-if="field.status === 'mapped' && field.mappings[0]">
                          <span class="mcp-target-text">
                            {{ field.mappings[0].classAlias }}.{{ field.mappings[0].attributeAlias }}
                          </span>
                          <em v-if="field.mappings.length > 1" class="mcp-multi">+{{ field.mappings.length - 1 }}</em>
                        </template>
                        <span v-else-if="field.status === 'ignored'">已忽略</span>
                        <span v-else>未映射</span>
                      </span>
                    </div>

                    <button
                      v-if="table.fields.length > displayedFields(table).length"
                      type="button"
                      class="mcp-more-fields"
                      @mousedown.stop
                      @click.stop="enterTableFocus(table)"
                    >
                      还有 {{ table.fields.length - displayedFields(table).length }} 个字段 · 聚焦查看
                      <ArrowRightOutlined />
                    </button>

                    <div
                      v-if="hiddenLinkedFields(table).length"
                      class="mcp-hidden-links"
                      @mousedown.stop
                      @click.stop="enterTableFocus(table)"
                    >
                      <LinkOutlined />
                      高亮来源：{{ hiddenLinkedFields(table).slice(0, 2).map(field => field.name).join('、') }}
                      <em v-if="hiddenLinkedFields(table).length > 2">+{{ hiddenLinkedFields(table).length - 2 }}</em>
                      <span>聚焦查看</span>
                    </div>
                  </div>
                </article>
              </div>

              <div v-if="!canvasTableNodes.length" class="mcp-canvas-empty">
                <a-empty :image="simpleImage" description="没有匹配的数据表" />
              </div>

              <div class="mcp-canvas-hud" :style="{ bottom: `${hudBottom}px` }" @mousedown.stop>
                <button type="button" title="缩小" @click="zoomBy('left', 0.88)">−</button>
                <span>{{ Math.round(leftView.zoom * 100) }}%</span>
                <button type="button" title="放大" @click="zoomBy('left', 1.14)">＋</button>
                <button type="button" title="适应左画布" @click="fitCanvas('left')"><CompressOutlined /></button>
              </div>

              <!-- 样例数据浮层（不占画布布局） -->
              <div
                v-if="samplePanelTable"
                class="mcp-sample-panel"
                :style="{ bottom: selectionBarKind ? '78px' : '62px' }"
                @mousedown.stop
                @wheel.stop
              >
                <div class="mcp-sample-panel-head">
                  <div>
                    <strong><TableOutlined /> {{ samplePanelTable.tableName }} 样例数据</strong>
                    <span v-if="samplePanelTable.sampleLoaded">
                      {{ samplePanelTable.sampleRows.length }} 行 · {{ samplePanelTable.sampleColumns.length }} 列 ·
                      {{ samplePanelTable.datasourceName }}
                    </span>
                    <span v-else>样例加载中…</span>
                  </div>
                  <div class="mcp-sample-panel-actions">
                    <button type="button" class="mcp-node-btn is-primary" title="逐表确认" @click="enterTableFocus(samplePanelTable)">
                      <AimOutlined /> 聚焦
                    </button>
                    <button type="button" class="mcp-node-btn" title="关闭样例" @click="samplePanelKey = ''">
                      <CloseOutlined />
                    </button>
                  </div>
                </div>
                <div v-if="samplePanelTable.sampleRows.length" class="mcp-sample-scroll">
                  <table class="mcp-mini-table">
                    <thead>
                      <tr>
                        <th
                          v-for="column in samplePanelTable.sampleColumns"
                          :key="column"
                          :class="{ 'is-mapped-col': Boolean(columnTarget(samplePanelTable, column)) }"
                        >
                          <span class="mcp-th-name">{{ column }}</span>
                          <span v-if="columnTarget(samplePanelTable, column)" class="mcp-th-target">
                            {{ columnTarget(samplePanelTable, column) }}
                          </span>
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="(row, rowIndex) in samplePanelTable.sampleRows" :key="rowIndex">
                        <td
                          v-for="column in samplePanelTable.sampleColumns"
                          :key="column"
                          :class="{ 'is-mapped-col': Boolean(columnTarget(samplePanelTable, column)) }"
                        >{{ formatSampleCell(row[column]) }}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
                <div v-else class="mcp-sample-empty-panel">
                  {{ samplePanelTable.sampleLoaded ? '该表暂无可读样例（接口未返回行数据）' : '正在读取样例…' }}
                </div>
              </div>
            </div>
          </section>

          <!-- 分隔条：拖拽调整左右画布宽度 -->
          <div class="mcp-splitter" title="拖动调整左右宽度，双击恢复 50/50" @mousedown="startSplitter" @dblclick="leftPercent = 50">
            <span />
          </div>

          <!-- 右画布：业务域 → 对象卡 → 小属性节点 -->
          <section class="mcp-pane">
            <div class="mcp-pane-head">
              <div class="mcp-pane-title">
                <NodeIndexOutlined />
                <strong>本体对象</strong>
                <span>{{ classes.length }} 个对象 · {{ summary.attributeCount }} 个属性 · {{ summary.relationCount }} 条关系</span>
              </div>
              <div class="mcp-pane-head-extra">
                <span class="mcp-head-chip is-mapped">{{ summary.mappedAttributeCount }} 个属性已有来源</span>
                <span class="mcp-pane-hint">滚轮缩放 · 拖空白平移 · 拖对象头移动</span>
              </div>
            </div>

            <div
              ref="rightViewportRef"
              class="mcp-viewport"
              @mousedown="startPan('right', $event)"
              @wheel.prevent="onWheel('right', $event)"
            >
              <div class="mcp-world" :style="worldStyle(rightView)">
                <!-- 选中 / 聚焦对象时，把这个对象的关系画成连线 -->
                <svg
                  v-if="activeRelationLinks.length"
                  class="mcp-relation-layer"
                  :width="relationLayerSize.width"
                  :height="relationLayerSize.height"
                  aria-hidden="true"
                >
                  <g v-for="link in activeRelationLinks" :key="link.key">
                    <path :d="link.d" :class="{ 'is-strong': link.strong }" />
                  </g>
                </svg>

                <!-- 业务域底框（跟着对象位置自动撑开） -->
                <div
                  v-for="frame in domainFrames"
                  :key="frame.key"
                  class="mcp-domain-frame"
                  :style="domainFrameStyle(frame)"
                >
                  <div class="mcp-domain-frame-label">
                    <i :style="{ background: frame.color }" />
                    <strong>{{ frame.name }}</strong>
                    <span>{{ frame.classes.length }} 个对象</span>
                  </div>
                </div>

                <article
                  v-for="cls in objectNodes"
                  :key="cls.className"
                  class="mcp-canvas-node mcp-object-card"
                  :class="objectNodeClass(cls)"
                  :style="nodeStyle(cls)"
                  :ref="el => setObjectEl(cls.className, el)"
                >
                  <header
                    class="mcp-object-head"
                    title="拖动对象头移动；双击聚焦这个对象"
                    @mousedown="startNodeDrag('right', 'object', cls, $event, () => selectObject(cls))"
                    @dblclick.stop="enterObjectFocus(cls)"
                  >
                    <div class="mcp-object-name">
                      <i class="mcp-domain-dot" :style="{ background: cls.domainColor }" />
                      <strong>{{ cls.alias }}</strong>
                      <code>{{ cls.className }}</code>
                    </div>
                    <div class="mcp-object-head-actions">
                      <span class="mcp-attr-progress" :class="{ 'is-complete': cls.mappedAttributeCount === cls.attributes.length }">
                        {{ cls.mappedAttributeCount }}/{{ cls.attributes.length }}
                      </span>
                      <button
                        type="button"
                        class="mcp-node-btn"
                        title="逐对象确认"
                        @mousedown.stop
                        @click.stop="enterObjectFocus(cls)"
                      ><AimOutlined /></button>
                    </div>
                  </header>

                  <p class="mcp-object-desc" :title="cls.description">{{ cls.description || '暂无对象定义' }}</p>

                  <div class="mcp-attr-grid">
                    <button
                      v-for="attribute in cls.attributes"
                      :key="attribute.key"
                      type="button"
                      class="mcp-attr-node"
                      :class="attrNodeClass(cls, attribute)"
                      :ref="el => setAttrEl(attribute.key, el)"
                      :title="attributeTitle(attribute)"
                      @mousedown.stop
                      @click.stop="selectAttribute(cls, attribute)"
                      @mouseenter="hoveredAttributeKey = attribute.key"
                      @mouseleave="hoveredAttributeKey = ''"
                    >
                      <span class="mcp-attr-label">{{ attribute.alias }}</span>
                      <span v-if="attribute.isPrimaryKey" class="mcp-attr-tag is-pk">PK</span>
                      <span v-else-if="attribute.mappingType === 'identity'" class="mcp-attr-tag is-id">ID</span>
                    </button>
                  </div>

                  <footer class="mcp-object-foot">
                    <span class="mcp-object-sources" :title="cls.sourceTables.join('、')">
                      <LinkOutlined />
                      <template v-if="cls.sourceTables.length">
                        {{ cls.sourceTables.slice(0, 2).join('、') }}<em v-if="cls.sourceTables.length > 2">+{{ cls.sourceTables.length - 2 }}</em>
                      </template>
                      <template v-else>无来源表</template>
                    </span>
                    <span v-if="cls.relations.length" class="mcp-object-relations">
                      <template v-for="relation in cls.relations.slice(0, 2)" :key="relation.key">
                        · {{ relation.name }}
                      </template>
                      <em v-if="cls.relations.length > 2">+{{ cls.relations.length - 2 }}</em>
                    </span>
                  </footer>
                </article>
              </div>

              <div class="mcp-canvas-hud" :style="{ bottom: `${hudBottom}px` }" @mousedown.stop>
                <button type="button" title="缩小" @click="zoomBy('right', 0.88)">−</button>
                <span>{{ Math.round(rightView.zoom * 100) }}%</span>
                <button type="button" title="放大" @click="zoomBy('right', 1.14)">＋</button>
                <button type="button" title="适应右画布" @click="fitCanvas('right')"><CompressOutlined /></button>
              </div>
            </div>
          </section>

          <!-- 跨画布连线层 -->
          <svg class="mcp-link-layer" aria-hidden="true">
            <g v-for="link in connectorLinks" :key="link.key">
              <path :d="link.d" :class="{ 'is-strong': link.strong }" />
              <circle v-if="link.strong" :cx="link.x2" :cy="link.y2" r="3" class="mcp-link-dot" />
            </g>
          </svg>

          <!-- 选中详情条（浮在画布上，不占布局） -->
          <div
            v-if="selectionBarKind"
            class="mcp-selection-bar"
            :style="{ bottom: `${selectionBarBottom}px` }"
          >
            <template v-if="selectionBarKind === 'field' && selectedFieldContext">
              <div class="mcp-sel-main">
                <span class="mcp-sel-kicker">选中字段</span>
                <strong class="mcp-sel-name">
                  {{ selectedFieldContext.table.tableName }}<em>.</em>{{ selectedFieldContext.field.name }}
                </strong>
                <span class="mcp-sel-type">{{ selectedFieldContext.field.type }}</span>
                <span class="mcp-sel-samples">
                  <em>样例</em>
                  <span
                    v-for="(sample, index) in selectedFieldContext.field.sampleValues.slice(0, 3)"
                    :key="index"
                    class="mcp-sample-chip"
                  >{{ sample }}</span>
                  <span v-if="!selectedFieldContext.field.sampleValues.length" class="mcp-sample-empty">暂无</span>
                </span>
              </div>
              <div class="mcp-sel-actions">
                <span class="mcp-sel-label">映射到</span>
                <a-cascader
                  v-model:value="draftTarget"
                  :options="targetOptions"
                  size="small"
                  allow-clear
                  show-search
                  placeholder="选择 对象.属性"
                  class="mcp-target-cascader"
                  @change="applyTarget"
                />
                <a-button size="small" @click="ignoreField(selectedFieldContext.field)">忽略字段</a-button>
                <a-button
                  v-if="hasOverride(selectedFieldContext.field)"
                  size="small"
                  @click="revertField(selectedFieldContext.field)"
                >还原</a-button>
                <a-button size="small" type="primary" @click="confirmFieldMapping">确认映射</a-button>
              </div>
            </template>

            <template v-else-if="selectionBarKind === 'attribute' && selectedAttributeContext">
              <div class="mcp-sel-main">
                <span class="mcp-sel-kicker">选中属性</span>
                <strong class="mcp-sel-name">
                  {{ selectedAttributeContext.cls.alias }}<em>.</em>{{ selectedAttributeContext.attribute.alias }}
                </strong>
                <code class="mcp-sel-code">{{ selectedAttributeContext.attribute.name }}</code>
                <span class="mcp-sel-type">{{ selectedAttributeContext.attribute.type }}</span>
                <span class="mcp-sel-samples">
                  <em>来源</em>
                  <span
                    v-for="source in selectedAttributeContext.attribute.sources.slice(0, 3)"
                    :key="source.fieldKey"
                    class="mcp-source-ref"
                  >{{ source.tableName }}.{{ source.fieldName }}</span>
                  <span v-if="!selectedAttributeContext.attribute.sources.length" class="mcp-sample-empty">
                    还没有来源字段
                  </span>
                </span>
              </div>
              <div class="mcp-sel-actions">
                <a-button size="small" @click="startEditAttribute(selectedAttributeContext.attribute)">
                  <EditOutlined /> 编辑描述
                </a-button>
                <a-button
                  v-if="mode === 'overview'"
                  size="small"
                  type="primary"
                  @click="enterObjectFocus(selectedAttributeContext.cls)"
                >逐对象确认</a-button>
              </div>
            </template>

            <template v-else-if="selectionBarKind === 'table' && selectedTableContext">
              <div class="mcp-sel-main">
                <span class="mcp-sel-kicker">选中表</span>
                <strong class="mcp-sel-name">{{ selectedTableContext.tableName }}</strong>
                <span class="mcp-sel-type">{{ selectedTableContext.alias }}</span>
                <span class="mcp-sel-samples">
                  <em>目标对象</em>
                  <span v-if="selectedTableContext.targetClassAliases.length">
                    {{ selectedTableContext.targetClassAliases.join('、') }}
                  </span>
                  <span v-else class="mcp-sample-empty">未映射到任何对象</span>
                </span>
              </div>
              <div class="mcp-sel-actions">
                <a-button v-if="mode === 'overview'" size="small" @click="openSamplePanel(selectedTableContext)">查看样例数据</a-button>
                <a-button size="small" type="primary" @click="enterTableFocus(selectedTableContext)">
                  逐表确认 <ArrowRightOutlined />
                </a-button>
              </div>
            </template>

            <template v-else-if="selectionBarKind === 'object' && selectedObjectContext">
              <div class="mcp-sel-main">
                <span class="mcp-sel-kicker">选中对象</span>
                <strong class="mcp-sel-name">{{ selectedObjectContext.alias }}</strong>
                <code class="mcp-sel-code">{{ selectedObjectContext.className }}</code>
                <span class="mcp-sel-samples">
                  <em>覆盖</em>
                  {{ selectedObjectContext.mappedAttributeCount }}/{{ selectedObjectContext.attributes.length }} 属性 · 来源表
                  {{ selectedObjectContext.sourceTableCount }}
                </span>
              </div>
              <div class="mcp-sel-actions">
                <a-button size="small" type="primary" @click="enterObjectFocus(selectedObjectContext)">
                  逐对象确认 <ArrowRightOutlined />
                </a-button>
              </div>
            </template>

            <button type="button" class="mcp-sel-close" title="清除选择" @click="clearSelection">
              <CloseOutlined />
            </button>
          </div>

          <!-- 逐表 / 逐对象确认托盘：浮在画布底部，画布仍可缩放平移 -->
          <div
            v-if="focusMode"
            class="mcp-dock"
            :class="{ 'is-collapsed': dockCollapsed }"
            :style="{ height: dockCollapsed ? '44px' : `${dockHeight}px` }"
            @mousedown.stop
          >
            <header class="mcp-dock-head">
              <button type="button" class="mcp-back-btn" @click="exitFocus">
                <ArrowLeftOutlined /> 总览
              </button>
              <span class="mcp-modebar-kicker">{{ mode === 'table' ? '逐表确认' : '逐对象确认' }}</span>
              <strong class="mcp-dock-title">{{ focusTitle }}</strong>
              <span class="mcp-modebar-meta">{{ focusMeta }}</span>
              <div class="mcp-dock-progress">
                <div class="mcp-progress-track"><i :style="{ width: `${focusProgressPercent}%` }" /></div>
                <span>{{ focusProgressText }}</span>
              </div>
              <div class="mcp-dock-actions">
                <a-button size="small" :disabled="focusIndex <= 0" @click="focusPrev">
                  <ArrowLeftOutlined /> 上一个
                </a-button>
                <a-button size="small" :disabled="focusIndex >= focusTotal - 1" @click="focusNext">
                  下一个 <ArrowRightOutlined />
                </a-button>
                <a-button size="small" type="primary" @click="confirmFocus">
                  <CheckOutlined /> {{ mode === 'table' ? '确认这张表' : '确认这个对象' }}
                </a-button>
                <button
                  type="button"
                  class="mcp-node-btn"
                  :title="dockCollapsed ? '展开确认托盘' : '收起确认托盘'"
                  @click="dockCollapsed = !dockCollapsed"
                >
                  <DownOutlined v-if="dockCollapsed" />
                  <UpOutlined v-else />
                </button>
              </div>
            </header>

            <div v-if="!dockCollapsed" class="mcp-dock-body">
              <!-- 逐表：字段 → 属性 + 样例数据 + 对象定义 -->
              <template v-if="mode === 'table' && focusTable">
                <div class="mcp-dock-col">
                  <div class="mcp-dock-col-head">
                    <strong>字段 → 属性</strong>
                    <span>{{ focusTable.mappedFieldCount }}/{{ focusTable.fieldCount }} 已映射 · 点一行两侧同时定位</span>
                  </div>
                  <div class="mcp-dock-list">
                    <button
                      v-for="field in focusTable.fields"
                      :key="field.key"
                      type="button"
                      class="mcp-dock-row"
                      :class="{ 'is-selected': selectedFieldContext?.field.key === field.key }"
                      @click="selectField(focusTable, field)"
                    >
                      <span class="mcp-field-dot" :class="`is-${field.status}`" />
                      <span class="mcp-dock-row-name">{{ field.name }}</span>
                      <span class="mcp-dock-row-samples">
                        <span
                          v-for="(sample, index) in field.sampleValues.slice(0, 2)"
                          :key="index"
                          class="mcp-sample-chip"
                        >{{ sample }}</span>
                        <span v-if="!field.sampleValues.length" class="mcp-sample-empty">暂无样例</span>
                      </span>
                      <span class="mcp-dock-row-target" :class="`is-${field.status}`">
                        <template v-if="field.status === 'mapped' && field.mappings[0]">
                          {{ field.mappings[0].classAlias }}.{{ field.mappings[0].attributeAlias }}
                        </template>
                        <template v-else-if="field.status === 'ignored'">已忽略</template>
                        <template v-else>未映射</template>
                      </span>
                      <span class="mcp-map-type" :class="`is-${field.mappings[0]?.mappingTone || (field.status === 'ignored' ? 'ignored' : 'unmapped')}`">
                        {{ field.status === 'mapped' ? field.mappings[0]?.mappingTypeLabel : (field.status === 'ignored' ? '已忽略' : '未映射') }}
                      </span>
                    </button>
                  </div>
                </div>

                <div class="mcp-dock-col">
                  <div class="mcp-dock-col-head">
                    <strong>样例数据</strong>
                    <span>{{ focusTable.sampleRows.length }} 行 · 列头显示映射目标</span>
                  </div>
                  <div v-if="focusTable.sampleRows.length" class="mcp-dock-sample-scroll">
                    <table class="mcp-mini-table">
                      <thead>
                        <tr>
                          <th
                            v-for="column in focusTable.sampleColumns"
                            :key="column"
                            :class="{ 'is-mapped-col': Boolean(columnTarget(focusTable, column)) }"
                          >
                            <span class="mcp-th-name">{{ column }}</span>
                            <span v-if="columnTarget(focusTable, column)" class="mcp-th-target">
                              {{ columnTarget(focusTable, column) }}
                            </span>
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr v-for="(row, rowIndex) in focusTable.sampleRows" :key="rowIndex">
                          <td
                            v-for="column in focusTable.sampleColumns"
                            :key="column"
                            :class="{ 'is-mapped-col': Boolean(columnTarget(focusTable, column)) }"
                          >{{ formatSampleCell(row[column]) }}</td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                  <div v-else class="mcp-dock-empty">
                    {{ focusTable.sampleLoaded ? '该表暂无可读样例（接口未返回行数据）' : '正在读取样例…' }}
                  </div>

                  <div v-if="!focusTableClasses.length" class="mcp-dock-empty">
                    这张表还没有映射到任何对象
                  </div>
                  <div class="mcp-dock-defs">
                    <div v-for="cls in focusTableClasses" :key="cls.className" class="mcp-dock-def">
                      <div class="mcp-dock-def-head">
                        <strong>{{ cls.alias }}</strong>
                        <code>{{ cls.className }}</code>
                        <span>{{ cls.mappedAttributeCount }}/{{ cls.attributes.length }} 属性</span>
                        <button type="button" class="mcp-node-btn" @click="startEditObject(cls)">
                          <EditOutlined /> 编辑定义
                        </button>
                      </div>
                      <p>{{ cls.description || '（还没有对象定义，点编辑补充）' }}</p>
                    </div>
                  </div>
                </div>
              </template>

              <!-- 逐对象：定义 / 覆盖 + 属性来源明细 -->
              <template v-else-if="mode === 'object' && focusObject">
                <div class="mcp-dock-col mcp-dock-col-left">
                  <div class="mcp-dock-col-head">
                    <strong>对象定义 / 描述</strong>
                    <button type="button" class="mcp-node-btn" @click="startEditObject(focusObject)">
                      <EditOutlined /> 编辑
                    </button>
                  </div>
                  <p class="mcp-dock-object-desc">{{ focusObject.description || '（还没有对象定义，点编辑补充）' }}</p>
                  <div class="mcp-dock-stats">
                    <span>属性 <b>{{ focusObject.mappedAttributeCount }}/{{ focusObject.attributes.length }}</b> 已映射</span>
                    <span>来源表 <b>{{ focusObject.sourceTableCount }}</b></span>
                    <span>关系 <b>{{ focusObject.relations.length }}</b></span>
                  </div>
                  <div class="mcp-dock-source-tables">
                    <span v-for="tableName in focusObject.sourceTables.slice(0, 6)" :key="tableName" class="mcp-source-ref">
                      {{ tableName }}
                    </span>
                    <span v-if="!focusObject.sourceTables.length" class="mcp-sample-empty">还没有来源表</span>
                  </div>
                  <div class="mcp-dock-hint">
                    <InfoCircleOutlined />
                    点右侧属性行会在左侧画布定位来源字段；点「描述」可补充属性定义。
                  </div>
                </div>

                <div class="mcp-dock-col">
                  <div class="mcp-dock-col-head">
                    <strong>属性 ← 来源字段</strong>
                    <span>{{ focusObject.attributes.length }} 个属性 · 点一行两侧同时定位</span>
                  </div>
                  <div class="mcp-dock-list">
                    <div
                      v-for="attribute in focusObject.attributes"
                      :key="attribute.key"
                      class="mcp-dock-attr-row"
                      :class="{ 'is-selected': selectedAttributeContext?.attribute.key === attribute.key }"
                      @click="selectAttribute(focusObject, attribute)"
                    >
                      <div class="mcp-dock-attr-head">
                        <span class="mcp-dock-attr-name">{{ attribute.alias }}</span>
                        <code>{{ attribute.name }}</code>
                        <span class="mcp-attr-row-type">{{ attribute.type }}</span>
                        <span v-if="attribute.isPrimaryKey" class="mcp-attr-tag is-pk">主键</span>
                        <span class="mcp-map-type" :class="`is-${attribute.mappingType || 'unmapped'}`">
                          {{ attribute.mapped ? attribute.mappingTypeLabel : '未映射' }}
                        </span>
                        <button
                          type="button"
                          class="mcp-node-btn mcp-dock-attr-edit"
                          @click.stop="startEditAttribute(attribute)"
                        ><EditOutlined /> 描述</button>
                      </div>
                      <p class="mcp-dock-attr-desc">{{ attribute.description || '（暂无描述）' }}</p>
                      <div class="mcp-dock-attr-sources">
                        <template v-if="attribute.sources.length">
                          <span
                            v-for="source in attribute.sources.slice(0, 3)"
                            :key="source.fieldKey"
                            class="mcp-source-ref"
                          >
                            {{ source.tableName }}.{{ source.fieldName }}
                            <em v-if="source.sampleValues?.length">{{ source.sampleValues.slice(0, 2).join(' / ') }}</em>
                          </span>
                          <span v-if="attribute.sources.length > 3" class="mcp-source-more">
                            +{{ attribute.sources.length - 3 }}
                          </span>
                        </template>
                        <span v-else class="mcp-sample-empty">还没有来源字段</span>
                      </div>
                    </div>
                  </div>
                </div>
              </template>
            </div>
          </div>
        </div>

        <!-- 浮层编辑器：对象定义 / 属性描述 -->
        <div
          v-if="editingObjectKey || editingAttributeKey"
          class="mcp-float-editor"
          :style="{ bottom: `${floatEditorBottom}px` }"
        >
          <div class="mcp-float-editor-head">
            <strong>{{ editingObjectKey ? '编辑对象定义 / 描述' : '编辑属性描述' }}</strong>
            <span>{{ floatEditorLabel }}</span>
            <button type="button" class="mcp-float-editor-close" @click="cancelFloatEditor"><CloseOutlined /></button>
          </div>
          <a-textarea
            v-model:value="floatEditorText"
            :rows="4"
            :placeholder="editingObjectKey ? '写清这个对象是什么、边界在哪、和别的对象什么关系…' : '写清这个属性的业务含义、取值规则…'"
          />
          <div class="mcp-float-editor-actions">
            <span class="mcp-float-editor-hint">原型演示：不会写回本体</span>
            <a-button size="small" @click="cancelFloatEditor">取消</a-button>
            <a-button size="small" type="primary" @click="saveFloatEditor">保存</a-button>
          </div>
        </div>

        <div v-if="loading" class="mcp-loading">
          <a-spin size="large" />
          <strong>正在装配画布原型…</strong>
          <p>{{ loadingStep }}</p>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { Empty, message } from 'ant-design-vue'
import {
  AimOutlined,
  ApartmentOutlined,
  ArrowLeftOutlined,
  ArrowRightOutlined,
  CheckCircleFilled,
  CheckOutlined,
  CloseOutlined,
  CompressOutlined,
  DatabaseOutlined,
  DownOutlined,
  EditOutlined,
  EyeOutlined,
  InfoCircleOutlined,
  LinkOutlined,
  LoadingOutlined,
  NodeIndexOutlined,
  ReloadOutlined,
  SearchOutlined,
  TableOutlined,
  UndoOutlined,
  UpOutlined,
} from '@ant-design/icons-vue'
import {
  buildFieldSamples,
  buildPrototypeView,
  fetchTablePreview,
  loadPrototypeDataset,
  prefetchTableSamples,
} from './manualCanvasPrototypeData'

const simpleImage = Empty.PRESENTED_IMAGE_SIMPLE

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: 0 },
  projectName: { type: String, default: '' },
})

const emit = defineEmits(['update:open', 'close'])

/* ── 画布常量 ─────────────────────────────────────────────────────── */
const TABLE_WIDTH = 380
const TABLE_COL_GAP = 38
const OBJECT_WIDTH = 320
const OBJECT_COL_GAP = 24
const TABLE_CANVAS_LIMIT = 48
const DOCK_HEIGHT = 246

/* ── 数据 ─────────────────────────────────────────────────────────── */
const searchInputRef = ref(null)
const loading = ref(false)
const loadingStep = ref('')
const dataset = ref(null)
const loadedProjectId = ref('')
const demoMode = ref(false)
const demoReason = ref('')
const sampleStatus = ref({ loading: false, done: 0, total: 0 })
const sampleRequests = new Set()
let loadToken = 0

const overrides = ref({})
const editedDescriptions = ref({})
const editedAttributeDescriptions = ref({})
const confirmedTableKeys = ref([])
const confirmedObjectKeys = ref([])

/* ── 画布视图状态 ─────────────────────────────────────────────────── */
const leftView = reactive({ x: 28, y: 24, zoom: 0.8 })
const rightView = reactive({ x: 28, y: 24, zoom: 0.86 })
const leftPercent = ref(52)
const tablePositions = ref({})
const objectPositions = ref({})
const dragState = ref(null)

/* ── 浏览 / 选中状态 ──────────────────────────────────────────────── */
const searchText = ref('')
const fieldFilter = ref('all')
const showAllTables = ref(false)
const showAllRelations = ref(false)
const hoveredField = ref(null)
const hoveredAttributeKey = ref('')

const selectedField = ref(null)
const selectedAttribute = ref(null)
const selectedTableKey = ref('')
const selectedObjectKey = ref('')

const mode = ref('overview')
const focusTableKey = ref('')
const focusObjectKey = ref('')
const dockCollapsed = ref(false)

const draftTarget = ref([])
const samplePanelKey = ref('')

/* ── 浮层编辑器 ───────────────────────────────────────────────────── */
const editingObjectKey = ref('')
const editingAttributeKey = ref('')
const floatEditorText = ref('')

/* ── 派生数据 ─────────────────────────────────────────────────────── */
const view = computed(() => (dataset.value
  ? buildPrototypeView(dataset.value, {
      overrides: overrides.value,
      editedDescriptions: editedDescriptions.value,
      editedAttributeDescriptions: editedAttributeDescriptions.value,
    })
  : null))

const tables = computed(() => view.value?.tables || [])
const classes = computed(() => view.value?.classes || [])
const sources = computed(() => view.value?.sources || [])
const domains = computed(() => view.value?.domains || [])
const summary = computed(() => view.value?.summary || {
  tableCount: 0,
  fieldCount: 0,
  mappedFieldCount: 0,
  ignoredFieldCount: 0,
  unmappedFieldCount: 0,
  objectCount: 0,
  attributeCount: 0,
  mappedAttributeCount: 0,
  coverageRate: 0,
  relationCount: 0,
})

const searchLower = computed(() => searchText.value.trim().toLowerCase())

const confirmedTableCount = computed(() => confirmedTableKeys.value.filter(key => tables.value.some(table => table.key === key)).length)
const confirmedObjectCount = computed(() => confirmedObjectKeys.value.filter(key => classes.value.some(cls => cls.className === key)).length)

function isTableConfirmed(key) {
  return confirmedTableKeys.value.includes(key)
}
function isObjectConfirmed(key) {
  return confirmedObjectKeys.value.includes(key)
}

/* ── 过滤 / 搜索 ──────────────────────────────────────────────────── */
const filterCounts = computed(() => {
  const fields = tables.value.flatMap(table => table.fields)
  return {
    all: fields.length,
    mapped: fields.filter(field => field.status === 'mapped').length,
    unmapped: fields.filter(field => field.status === 'unmapped').length,
    ignored: fields.filter(field => field.status === 'ignored').length,
  }
})

const fieldFilterOptions = computed(() => [
  { value: 'all', label: '全部字段', count: filterCounts.value.all },
  { value: 'mapped', label: '已映射', count: filterCounts.value.mapped },
  { value: 'unmapped', label: '未映射', count: filterCounts.value.unmapped },
  { value: 'ignored', label: '已忽略', count: filterCounts.value.ignored },
])

function fieldMatchesFilter(field) {
  if (fieldFilter.value === 'all') return true
  return field.status === fieldFilter.value
}

function tableNameMatchesSearch(table) {
  if (!searchLower.value) return true
  return `${table.tableName} ${table.alias} ${table.datasourceName} ${table.targetClassAliases.join(' ')}`
    .toLowerCase()
    .includes(searchLower.value)
}

function fieldMatchesSearch(table, field) {
  if (!searchLower.value) return true
  if (tableNameMatchesSearch(table)) return true
  const mappingText = field.mappings.map(mapping => `${mapping.classAlias}${mapping.attributeAlias}`).join(' ')
  return `${field.name} ${field.alias} ${field.type} ${field.comment} ${mappingText}`
    .toLowerCase()
    .includes(searchLower.value)
}

function matchingFields(table) {
  return table.fields.filter(field => fieldMatchesFilter(field) && fieldMatchesSearch(table, field))
}

function classMatchesSearch(cls) {
  if (!searchLower.value) return true
  const ownText = `${cls.alias} ${cls.className} ${cls.description}`.toLowerCase()
  if (ownText.includes(searchLower.value)) return true
  return cls.attributes.some(attribute => `${attribute.alias} ${attribute.name} ${attribute.description}`
    .toLowerCase()
    .includes(searchLower.value))
}

/* ── 自动布局 / 节点 ──────────────────────────────────────────────── */
function tableShownFieldCount(table) {
  return Math.min(table.fields.length, 8)
}

function estimateTableHeight(table) {
  const shown = tableShownFieldCount(table)
  const more = table.fields.length > shown ? 22 : 0
  return 74 + shown * 27 + more + 10
}

function estimateObjectHeight(cls) {
  const rows = Math.ceil(Math.max(cls.attributes.length, 1) / 3)
  return 88 + rows * 24 + 26
}

function layoutTables() {
  const positions = {}
  const columns = 3
  const columnHeights = new Array(columns).fill(44)
  for (const table of tables.value) {
    const height = estimateTableHeight(table)
    let column = 0
    for (let index = 1; index < columns; index += 1) {
      if (columnHeights[index] < columnHeights[column]) column = index
    }
    positions[table.key] = {
      x: 34 + column * (TABLE_WIDTH + TABLE_COL_GAP),
      y: columnHeights[column],
    }
    columnHeights[column] += height + 28
  }
  tablePositions.value = positions
}

const domainGroups = computed(() => {
  const groups = []
  const byKey = new Map()
  for (const domain of domains.value) {
    const group = {
      key: domain.key,
      name: domain.name,
      color: domain.color,
      description: domain.description,
      classes: [],
    }
    groups.push(group)
    byKey.set(domain.key, group)
  }
  for (const cls of classes.value) {
    let group = byKey.get(cls.domainKey)
    if (!group) {
      group = { key: cls.domainKey, name: cls.domainName, color: cls.domainColor, description: '', classes: [] }
      groups.push(group)
      byKey.set(cls.domainKey, group)
    }
    group.classes.push(cls)
  }
  return groups.filter(group => group.classes.length > 0)
})

function layoutObjects() {
  const positions = {}
  let domainX = 40
  for (const group of domainGroups.value) {
    const columnHeights = [76, 76]
    for (const cls of group.classes) {
      const height = estimateObjectHeight(cls)
      let column = 0
      if (columnHeights[1] < columnHeights[0]) column = 1
      positions[cls.className] = {
        x: domainX + column * (OBJECT_WIDTH + OBJECT_COL_GAP),
        y: columnHeights[column],
      }
      columnHeights[column] += height + 20
    }
    domainX += 2 * OBJECT_WIDTH + OBJECT_COL_GAP + 64
  }
  objectPositions.value = positions
}

function layoutAll() {
  layoutTables()
  layoutObjects()
}

const tableNodes = computed(() => tables.value.map(table => {
  const position = tablePositions.value[table.key] || { x: 40, y: 40 }
  return {
    ...table,
    x: position.x,
    y: position.y,
    width: TABLE_WIDTH,
    height: estimateTableHeight(table),
  }
}))

const requiredTableKeys = computed(() => {
  const keys = new Set()
  if (focusTableKey.value) keys.add(focusTableKey.value)
  if (selectedTableKey.value) keys.add(selectedTableKey.value)
  if (selectedFieldContext.value) keys.add(selectedFieldContext.value.table.key)
  if (selectedAttributeContext.value) {
    selectedAttributeContext.value.attribute.sources.forEach(source => keys.add(source.tableKey))
  }
  if (selectedObjectContext.value) {
    selectedObjectTableKeys.value.forEach(key => keys.add(key))
  }
  return keys
})

function layoutCompactTables(nodes) {
  // 搜索 / 筛选时把命中的表紧凑排列，避免原坐标相隔很远、命中卡片被切在屏幕外。
  const columns = 3
  const heights = new Array(columns).fill(40)
  return nodes.map(node => {
    let column = 0
    for (let index = 1; index < columns; index += 1) {
      if (heights[index] < heights[column]) column = index
    }
    const x = 34 + column * (TABLE_WIDTH + TABLE_COL_GAP)
    const y = heights[column]
    heights[column] += node.height + 28
    return { ...node, x, y }
  })
}

const canvasTableNodes = computed(() => {
  const filtering = Boolean(searchLower.value) || fieldFilter.value !== 'all'
  let nodes
  if (filtering) {
    nodes = layoutCompactTables(tableNodes.value.filter(node => matchingFields(node).length > 0))
  } else if (showAllTables.value) {
    nodes = tableNodes.value
  } else {
    nodes = tableNodes.value.slice(0, TABLE_CANVAS_LIMIT)
  }
  const present = new Set(nodes.map(node => node.key))
  const missing = []
  for (const key of requiredTableKeys.value) {
    if (present.has(key)) continue
    const node = tableNodes.value.find(item => item.key === key)
    if (node) missing.push(node)
  }
  return missing.length ? [...nodes, ...missing] : nodes
})

const hiddenTableCount = computed(() => {
  if (searchLower.value || fieldFilter.value !== 'all') return 0
  return Math.max(tableNodes.value.length - canvasTableNodes.value.length, 0)
})

const objectNodes = computed(() => classes.value.map(cls => {
  const position = objectPositions.value[cls.className] || { x: 40, y: 60 }
  return {
    ...cls,
    x: position.x,
    y: position.y,
    width: OBJECT_WIDTH,
    height: estimateObjectHeight(cls),
  }
}))

const objectNodeIndex = computed(() => new Map(objectNodes.value.map(node => [node.className, node])))

const relationFocusClass = computed(() => {
  if (mode.value === 'object' && focusObject.value) return focusObject.value
  if (selectedObjectContext.value) return selectedObjectContext.value
  return null
})

function buildRelationLink(source, target, strong = false) {
  if (!source || !target) return null
  const sourceCenterX = source.x + source.width / 2
  const targetCenterX = target.x + target.width / 2
  const toRight = targetCenterX >= sourceCenterX
  const x1 = toRight ? source.x + source.width : source.x
  const x2 = toRight ? target.x : target.x + target.width
  const y1 = source.y + 34
  const y2 = target.y + 34
  const direction = toRight ? 1 : -1
  const curve = Math.max(46, Math.abs(x2 - x1) / 2)
  return {
    d: `M ${x1} ${y1} C ${x1 + direction * curve} ${y1}, ${x2 - direction * curve} ${y2}, ${x2} ${y2}`,
    strong,
  }
}

const activeRelationLinks = computed(() => {
  if (showAllRelations.value) {
    const links = []
    const seen = new Set()
    for (const cls of classes.value) {
      const source = objectNodeIndex.value.get(cls.className)
      if (!source) continue
      for (const relation of cls.relations) {
        const target = objectNodeIndex.value.get(relation.otherClass)
        if (!target) continue
        const pairKey = [cls.className, relation.otherClass].sort().join('::')
        if (seen.has(pairKey)) continue
        seen.add(pairKey)
        const link = buildRelationLink(source, target, false)
        if (link) links.push({ key: pairKey, ...link })
      }
    }
    return links
  }
  const cls = relationFocusClass.value
  if (!cls) return []
  const source = objectNodeIndex.value.get(cls.className)
  if (!source) return []
  return cls.relations
    .map((relation) => {
      const target = objectNodeIndex.value.get(relation.otherClass)
      const link = buildRelationLink(source, target, true)
      return link ? { key: `${cls.className}-${relation.key}-${relation.otherClass}`, ...link } : null
    })
    .filter(Boolean)
})

const relationLayerSize = computed(() => {
  if (!objectNodes.value.length) return { width: 1600, height: 1200 }
  const maxX = Math.max(...objectNodes.value.map(node => node.x + node.width)) + 220
  const maxY = Math.max(...objectNodes.value.map(node => node.y + node.height)) + 220
  return { width: Math.max(maxX, 1600), height: Math.max(maxY, 1200) }
})

const selectedObjectRelationClasses = computed(() => new Set(
  (selectedObjectContext.value?.relations || []).map(relation => relation.otherClass),
))
const focusObjectRelationClasses = computed(() => new Set(
  (focusObject.value?.relations || []).map(relation => relation.otherClass),
))

const domainFrames = computed(() => domainGroups.value.map(group => {
  const nodes = objectNodes.value.filter(node => node.domainKey === group.key)
  if (!nodes.length) return null
  const minX = Math.min(...nodes.map(node => node.x)) - 18
  const minY = Math.min(...nodes.map(node => node.y)) - 40
  const maxX = Math.max(...nodes.map(node => node.x + node.width)) + 18
  const maxY = Math.max(...nodes.map(node => node.y + node.height)) + 18
  return {
    key: group.key,
    name: group.name,
    color: group.color,
    classes: group.classes,
    x: minX,
    y: minY,
    width: maxX - minX,
    height: maxY - minY,
  }
}).filter(Boolean))

function nodeStyle(node) {
  return {
    left: `${node.x}px`,
    top: `${node.y}px`,
    width: `${node.width}px`,
  }
}

function worldStyle(viewState) {
  return {
    transform: `translate(${viewState.x}px, ${viewState.y}px) scale(${viewState.zoom})`,
  }
}

function domainFrameStyle(frame) {
  return {
    left: `${frame.x}px`,
    top: `${frame.y}px`,
    width: `${frame.width}px`,
    height: `${frame.height}px`,
    borderColor: `${frame.color}55`,
    background: `${frame.color}0d`,
  }
}

/* ── 节点样式 / 置灰 ──────────────────────────────────────────────── */
function tableNodeClass(node) {
  const selected = selectedTableKey.value === node.key
  const focus = mode.value === 'table' && focusTableKey.value === node.key
  return {
    'is-selected': selected,
    'is-focus': focus,
    'is-confirmed': isTableConfirmed(node.key),
    'is-dimmed': tableNodeDimmed(node),
    'is-dragging': dragState.value?.kind === 'table' && dragState.value.key === node.key,
  }
}

function objectNodeClass(node) {
  const selected = selectedObjectKey.value === node.className
  const focus = mode.value === 'object' && focusObjectKey.value === node.className
  const related = selectedTableClassNames.value.has(node.className)
    || selectedObjectRelationClasses.value.has(node.className)
    || focusObjectRelationClasses.value.has(node.className)
  return {
    'is-selected': selected,
    'is-focus': focus,
    'is-related': related,
    'is-confirmed': isObjectConfirmed(node.className),
    'is-dimmed': objectNodeDimmed(node),
    'is-dragging': dragState.value?.kind === 'object' && dragState.value.key === node.className,
  }
}

const selectedTableClassNames = computed(() => new Set(selectedTableContext.value?.targetClassNames || []))

const focusTableClassNames = computed(() => new Set(focusTableClasses.value.map(cls => cls.className)))

const focusObjectFieldKeys = computed(() => {
  if (!focusObject.value) return new Set()
  return new Set(focusObject.value.attributes.flatMap(attribute => attribute.sources.map(source => source.fieldKey)))
})

const focusObjectTableKeys = computed(() => {
  if (!focusObject.value) return new Set()
  const keys = new Set()
  for (const table of tables.value) {
    if (table.fields.some(field => focusObjectFieldKeys.value.has(field.key))) keys.add(table.key)
  }
  return keys
})

const selectedObjectFieldKeys = computed(() => {
  if (!selectedObjectContext.value) return new Set()
  return new Set(selectedObjectContext.value.attributes.flatMap(attribute => attribute.sources.map(source => source.fieldKey)))
})

const selectedObjectTableKeys = computed(() => {
  if (!selectedObjectContext.value) return new Set()
  const keys = new Set()
  for (const table of tables.value) {
    if (table.fields.some(field => selectedObjectFieldKeys.value.has(field.key))) keys.add(table.key)
  }
  return keys
})

function tableNodeDimmed(node) {
  if (searchLower.value || fieldFilter.value !== 'all') return false
  if (mode.value === 'table') return focusTableKey.value !== node.key
  if (mode.value === 'object') return !focusObjectTableKeys.value.has(node.key)
  if (selectedTableKey.value) return selectedTableKey.value !== node.key
  if (selectedObjectKey.value) return !selectedObjectTableKeys.value.has(node.key)
  return false
}

function objectNodeDimmed(node) {
  if (mode.value === 'table') return !focusTableClassNames.value.has(node.className)
  if (mode.value === 'object') {
    return focusObjectKey.value !== node.className && !focusObjectRelationClasses.value.has(node.className)
  }
  if (selectedTableKey.value) return !selectedTableClassNames.value.has(node.className)
  if (selectedObjectKey.value) {
    return selectedObjectKey.value !== node.className && !selectedObjectRelationClasses.value.has(node.className)
  }
  return false
}

/* ── 选中上下文 ───────────────────────────────────────────────────── */
const selectedFieldContext = computed(() => {
  if (!selectedField.value) return null
  const table = tables.value.find(item => item.key === selectedField.value.tableKey)
  const field = table?.fields.find(item => item.key === selectedField.value.fieldKey)
  return table && field ? { table, field } : null
})

const selectedAttributeContext = computed(() => {
  if (!selectedAttribute.value) return null
  const cls = classes.value.find(item => item.className === selectedAttribute.value.className)
  const attribute = cls?.attributes.find(item => item.key === selectedAttribute.value.attrKey)
  return cls && attribute ? { cls, attribute } : null
})

const selectedTableContext = computed(() => tables.value.find(table => table.key === selectedTableKey.value) || null)
const selectedObjectContext = computed(() => classes.value.find(cls => cls.className === selectedObjectKey.value) || null)

const hoveredFieldContext = computed(() => {
  if (!hoveredField.value) return null
  const table = tables.value.find(item => item.key === hoveredField.value.tableKey)
  const field = table?.fields.find(item => item.key === hoveredField.value.fieldKey)
  return table && field ? { table, field } : null
})

const hoveredAttributeContext = computed(() => {
  if (!hoveredAttributeKey.value) return null
  for (const cls of classes.value) {
    const attribute = cls.attributes.find(item => item.key === hoveredAttributeKey.value)
    if (attribute) return { cls, attribute }
  }
  return null
})

const highlightAttrKeys = computed(() => {
  const context = selectedFieldContext.value || hoveredFieldContext.value
  const keys = new Set()
  if (context) {
    context.field.mappings.forEach(mapping => keys.add(mapping.attributeKey))
    return keys
  }
  const table = selectedTableContext.value
  if (table) {
    const fieldKeys = new Set(table.fields.map(field => field.key))
    for (const cls of classes.value) {
      for (const attribute of cls.attributes) {
        if (attribute.sources.some(source => fieldKeys.has(source.fieldKey))) keys.add(attribute.key)
      }
    }
  }
  return keys
})

const highlightFieldKeys = computed(() => {
  const attributeContext = selectedAttributeContext.value || hoveredAttributeContext.value
  const keys = new Set()
  if (attributeContext) {
    attributeContext.attribute.sources.forEach(source => keys.add(source.fieldKey))
    return keys
  }
  if (selectedFieldContext.value) {
    keys.add(selectedFieldContext.value.field.key)
    return keys
  }
  const object = selectedObjectContext.value
  if (object) {
    object.attributes.forEach(attribute => attribute.sources.forEach(source => keys.add(source.fieldKey)))
  }
  return keys
})

const selectionBarKind = computed(() => {
  if (selectedFieldContext.value) return 'field'
  if (selectedAttributeContext.value) return 'attribute'
  if (selectedTableContext.value) return 'table'
  if (selectedObjectContext.value) return 'object'
  return ''
})

/* ── 焦点 / 逐条确认 ──────────────────────────────────────────────── */
const focusMode = computed(() => mode.value !== 'overview')
const focusTable = computed(() => tables.value.find(table => table.key === focusTableKey.value) || null)
const focusObject = computed(() => classes.value.find(cls => cls.className === focusObjectKey.value) || null)

const reviewTables = computed(() => tables.value.filter(table => table.fields.length > 0))
const reviewObjects = computed(() => classes.value)

const focusTotal = computed(() => (mode.value === 'table' ? reviewTables.value.length : reviewObjects.value.length))
const focusIndex = computed(() => {
  if (mode.value === 'table') return reviewTables.value.findIndex(table => table.key === focusTableKey.value)
  return reviewObjects.value.findIndex(cls => cls.className === focusObjectKey.value)
})

const focusProgressPercent = computed(() => {
  if (!focusTotal.value) return 0
  return Math.round(((focusIndex.value + 1) / focusTotal.value) * 100)
})

const focusProgressText = computed(() => {
  if (mode.value === 'table') return `第 ${focusIndex.value + 1} / ${focusTotal.value} 张表`
  return `第 ${focusIndex.value + 1} / ${focusTotal.value} 个对象`
})

const focusTitle = computed(() => {
  if (mode.value === 'table' && focusTable.value) {
    const targets = focusTable.value.targetClassAliases.join('、')
    return `${focusTable.value.tableName}${focusTable.value.alias ? `（${focusTable.value.alias}）` : ''}${targets ? ` → ${targets}` : ' → 未映射对象'}`
  }
  if (mode.value === 'object' && focusObject.value) {
    return `${focusObject.value.alias}（${focusObject.value.className}）`
  }
  return ''
})

const focusMeta = computed(() => {
  if (mode.value === 'table' && focusTable.value) {
    const table = focusTable.value
    return `字段 ${table.fieldCount} · 已映射 ${table.mappedFieldCount} · 已忽略 ${table.ignoredFieldCount} · 目标对象 ${table.targetClassNames.length} 个`
  }
  if (mode.value === 'object' && focusObject.value) {
    const cls = focusObject.value
    return `属性 ${cls.attributes.length} · 已映射 ${cls.mappedAttributeCount} · 来源表 ${cls.sourceTableCount} 个`
  }
  return ''
})

const focusTableClasses = computed(() => {
  if (!focusTable.value) return []
  const targetNames = new Set(focusTable.value.fields.flatMap(field => field.mappings.map(mapping => mapping.className)))
  return classes.value.filter(cls => targetNames.has(cls.className))
})

const focusObjectTables = computed(() => {
  if (!focusObject.value) return []
  const fieldKeys = new Set(focusObject.value.attributes.flatMap(attribute => attribute.sources.map(source => source.fieldKey)))
  return tables.value
    .map(table => ({ ...table, fields: table.fields.filter(field => fieldKeys.has(field.key)) }))
    .filter(table => table.fields.length > 0)
})

const dockHeight = DOCK_HEIGHT
const selectionBarBottom = computed(() => {
  if (focusMode.value) return dockCollapsed.value ? 58 : dockHeight + 14
  return 12
})
const floatEditorBottom = computed(() => selectionBarBottom.value + (selectionBarKind.value ? 66 : 8))
/** 缩放 HUD 要让开底部浮层，否则被选中条 / 确认托盘盖住。 */
const hudBottom = computed(() => {
  if (focusMode.value) {
    return selectionBarKind.value ? selectionBarBottom.value + 64 : dockHeight + 16
  }
  return selectionBarKind.value ? 76 : 12
})

/* ── 样例面板 / 字段展示 ──────────────────────────────────────────── */
const samplePanelTable = computed(() => tables.value.find(table => table.key === samplePanelKey.value) || null)

function displayedFields(table) {
  const base = table.fields.slice(0, 8)
  const context = selectedFieldContext.value
  if (context && context.table.key === table.key && !base.some(field => field.key === context.field.key)) {
    base.push(context.field)
  }
  return base
}

/** 选右侧属性 / 对象时，来源字段若在卡片前 8 行之外，卡片底部给出明确入口（避免「高亮了但看不见」）。 */
function hiddenLinkedFields(table) {
  if (!highlightFieldKeys.value.size) return []
  const shown = new Set(displayedFields(table).map(field => field.key))
  return table.fields.filter(field => highlightFieldKeys.value.has(field.key) && !shown.has(field.key))
}

function openSamplePanel(table) {
  if (!table) return
  samplePanelKey.value = table.key
  void ensureTableSamples(table)
}

function columnTarget(table, columnName) {
  const field = table.fields.find(item => item.name === columnName)
  const mapping = field?.mappings?.[0]
  return mapping ? `${mapping.classAlias}.${mapping.attributeAlias}` : ''
}

function formatSampleCell(value) {
  if (value === null || value === undefined) return 'NULL'
  const text = String(value)
  return text.length > 60 ? `${text.slice(0, 60)}…` : text
}

function fieldTargetColor(field) {
  if (field.status === 'ignored') return '#9CA3AF'
  if (field.status === 'unmapped') return '#F59E0B'
  const cls = classes.value.find(item => item.className === field.mappings[0]?.className)
  return cls?.domainColor || '#10B981'
}

function attributeTitle(attribute) {
  const parts = [attribute.alias, attribute.description].filter(Boolean)
  if (attribute.sources.length) {
    parts.push(`来源：${attribute.sources.slice(0, 2).map(source => `${source.tableName}.${source.fieldName}`).join('、')}`)
  }
  return parts.join(' · ')
}

function fieldRowClass(table, field) {
  const selected = selectedFieldContext.value?.field.key === field.key
  const linked = highlightFieldKeys.value.has(field.key)
  return {
    'is-selected': selected,
    'is-linked': linked && !selected,
    'is-ignored': field.status === 'ignored',
    'is-unmapped': field.status === 'unmapped',
    'is-search-dim': (Boolean(searchLower.value) && !fieldMatchesSearch(table, field))
      || (fieldFilter.value !== 'all' && !fieldMatchesFilter(field)),
  }
}

function attrNodeClass(cls, attribute) {
  const selected = selectedAttributeContext.value?.attribute.key === attribute.key
  const linked = highlightAttrKeys.value.has(attribute.key)
  const searchDim = Boolean(searchLower.value) && !classMatchesSearch(cls)
    && !`${attribute.alias} ${attribute.name} ${attribute.description}`.toLowerCase().includes(searchLower.value)
  return {
    'is-mapped': attribute.mapped,
    'is-unmapped': !attribute.mapped,
    'is-identity': attribute.isPrimaryKey || attribute.mappingType === 'identity',
    'is-selected': selected,
    'is-linked': linked && !selected,
    'is-search-dim': searchDim,
  }
}

/* ── 选择交互 ─────────────────────────────────────────────────────── */
function selectField(table, field) {
  void ensureTableSamples(table)
  selectedField.value = { tableKey: table.key, fieldKey: field.key }
  selectedAttribute.value = null
  selectedTableKey.value = ''
  selectedObjectKey.value = ''
  nextTick(() => {
    const mapping = field.mappings[0]
    if (mapping) revealElement('right', attrEls.get(mapping.attributeKey))
    scheduleLinks()
  })
}

function selectAttribute(cls, attribute) {
  selectedAttribute.value = { className: cls.className, attrKey: attribute.key }
  selectedField.value = null
  selectedTableKey.value = ''
  selectedObjectKey.value = ''
  const firstSource = attribute.sources[0]
  if (firstSource) {
    nextTick(() => {
      revealElement('left', fieldEls.get(firstSource.fieldKey) || tableEls.get(firstSource.tableKey))
      scheduleLinks()
    })
  } else {
    nextTick(scheduleLinks)
  }
}

function selectTable(table) {
  void ensureTableSamples(table)
  selectedTableKey.value = table.key
  selectedObjectKey.value = ''
  selectedField.value = null
  selectedAttribute.value = null
  nextTick(() => {
    const firstClassName = table.targetClassNames[0]
    if (firstClassName) {
      const node = objectNodeIndex.value.get(firstClassName)
      if (node) revealElement('right', objectEls.get(firstClassName))
    }
    scheduleLinks()
  })
}

function selectObject(cls) {
  selectedObjectKey.value = cls.className
  selectedTableKey.value = ''
  selectedField.value = null
  selectedAttribute.value = null
  const firstSource = cls.attributes.flatMap(attribute => attribute.sources)[0]
  if (firstSource) {
    nextTick(() => {
      revealElement('left', fieldEls.get(firstSource.fieldKey) || tableEls.get(firstSource.tableKey))
      scheduleLinks()
    })
  } else {
    nextTick(scheduleLinks)
  }
}

function clearSelection() {
  selectedField.value = null
  selectedAttribute.value = null
  selectedTableKey.value = ''
  selectedObjectKey.value = ''
  nextTick(scheduleLinks)
}

/* ── 聚焦 / 逐表逐对象 ───────────────────────────────────────────── */
function enterTableFocus(table) {
  if (!table) return
  void ensureTableSamples(table)
  mode.value = 'table'
  focusTableKey.value = table.key
  focusObjectKey.value = ''
  dockCollapsed.value = false
  samplePanelKey.value = ''
  selectedTableKey.value = table.key
  selectedObjectKey.value = ''
  selectedAttribute.value = null
  const firstField = table.fields.find(field => field.status === 'mapped' && field.mappings.length) || table.fields[0]
  selectedField.value = firstField ? { tableKey: table.key, fieldKey: firstField.key } : null
  nextTick(() => {
    const tableNode = tableNodes.value.find(node => node.key === table.key)
    if (tableNode) centerNode('left', tableNode, Math.max(leftView.zoom, 0.9))
    const firstTarget = focusTableClasses.value[0]
    if (firstTarget) {
      const targetNode = objectNodeIndex.value.get(firstTarget.className)
      if (targetNode) centerNode('right', targetNode, Math.max(rightView.zoom, 0.95))
    }
    if (firstField?.mappings?.[0]) revealElement('right', attrEls.get(firstField.mappings[0].attributeKey))
    scheduleLinks()
  })
}

function enterObjectFocus(cls) {
  if (!cls) return
  mode.value = 'object'
  focusObjectKey.value = cls.className
  focusTableKey.value = ''
  dockCollapsed.value = false
  samplePanelKey.value = ''
  selectedObjectKey.value = cls.className
  selectedTableKey.value = ''
  selectedField.value = null
  const firstAttribute = cls.attributes.find(attribute => attribute.sources.length) || cls.attributes[0]
  selectedAttribute.value = firstAttribute ? { className: cls.className, attrKey: firstAttribute.key } : null
  nextTick(() => {
    const objectNode = objectNodeIndex.value.get(cls.className)
    if (objectNode) centerNode('right', objectNode, Math.max(rightView.zoom, 0.95))
    const firstTable = focusObjectTables.value[0]
    if (firstTable) {
      const tableNode = tableNodes.value.find(node => node.key === firstTable.key)
      if (tableNode) centerNode('left', tableNode, Math.max(leftView.zoom, 0.9))
    }
    if (firstAttribute?.sources?.[0]) revealElement('left', fieldEls.get(firstAttribute.sources[0].fieldKey))
    scheduleLinks()
  })
}

function exitFocus() {
  mode.value = 'overview'
  focusTableKey.value = ''
  focusObjectKey.value = ''
  dockCollapsed.value = false
  clearSelection()
  nextTick(scheduleLinks)
}

function focusPrev() {
  if (mode.value === 'table') {
    const previous = reviewTables.value[focusIndex.value - 1]
    if (previous) enterTableFocus(previous)
    return
  }
  const previous = reviewObjects.value[focusIndex.value - 1]
  if (previous) enterObjectFocus(previous)
}

function focusNext() {
  if (mode.value === 'table') {
    const next = reviewTables.value[focusIndex.value + 1]
    if (next) enterTableFocus(next)
    return
  }
  const next = reviewObjects.value[focusIndex.value + 1]
  if (next) enterObjectFocus(next)
}

function startGuidedReview() {
  const first = reviewTables.value.find(table => !isTableConfirmed(table.key)) || reviewTables.value[0]
  if (first) enterTableFocus(first)
}

function confirmFocus() {
  if (mode.value === 'table' && focusTable.value) {
    const table = focusTable.value
    if (!isTableConfirmed(table.key)) confirmedTableKeys.value = [...confirmedTableKeys.value, table.key]
    message.success(`已确认「${table.tableName}」的字段映射（原型演示，不写回本体）`)
    const next = reviewTables.value.find(item => !isTableConfirmed(item.key))
    if (next) enterTableFocus(next)
    else {
      exitFocus()
      message.success('所有表都确认完了（原型演示）')
    }
    return
  }
  if (mode.value === 'object' && focusObject.value) {
    const cls = focusObject.value
    if (!isObjectConfirmed(cls.className)) confirmedObjectKeys.value = [...confirmedObjectKeys.value, cls.className]
    message.success(`已确认对象「${cls.alias}」的属性定义（原型演示，不写回本体）`)
    const next = reviewObjects.value.find(item => !isObjectConfirmed(item.className))
    if (next) enterObjectFocus(next)
    else {
      exitFocus()
      message.success('所有对象都确认完了（原型演示）')
    }
  }
}

/* ── 映射编辑（本页生效） ─────────────────────────────────────────── */
const targetOptions = computed(() => classes.value.map(cls => ({
  value: cls.className,
  label: `${cls.alias}（${cls.className}）`,
  children: cls.attributes.map(attribute => ({
    value: attribute.name,
    label: `${attribute.alias}（${attribute.name}）`,
  })),
})))

function hasOverride(field) {
  return Boolean(overrides.value[field?.key])
}

function applyTarget(value) {
  const context = selectedFieldContext.value
  if (!context) return
  if (!Array.isArray(value) || value.length < 2) return
  const [className, attributeName] = value
  const cls = classes.value.find(item => item.className === className)
  const attribute = cls?.attributes.find(item => item.name === attributeName)
  overrides.value = {
    ...overrides.value,
    [context.field.key]: { className, attributeName },
  }
  message.success(`原型演示：${context.field.name} 已临时改为映射到 ${cls?.alias || className}.${attribute?.alias || attributeName}`)
}

function ignoreField(field) {
  if (!field) return
  overrides.value = { ...overrides.value, [field.key]: { ignored: true } }
  message.success(`原型演示：${field.name} 在本页临时标记为忽略`)
}

function revertField(field) {
  if (!field) return
  const next = { ...overrides.value }
  delete next[field.key]
  overrides.value = next
  message.info('已还原为原始映射')
}

function confirmFieldMapping() {
  const context = selectedFieldContext.value
  if (!context) return
  const mapping = context.field.mappings[0]
  if (mapping) {
    message.success(`已确认：${context.field.name} → ${mapping.classAlias}.${mapping.attributeAlias}（原型演示）`)
  } else {
    message.info(`已确认：${context.field.name} 保持未映射（原型演示）`)
  }
}

/* ── 浮层编辑 ─────────────────────────────────────────────────────── */
const floatEditorLabel = computed(() => {
  if (editingObjectKey.value) {
    const cls = classes.value.find(item => item.className === editingObjectKey.value)
    return cls ? `${cls.alias}（${cls.className}）` : editingObjectKey.value
  }
  if (editingAttributeKey.value) {
    const attribute = view.value?.attributeMap?.get(editingAttributeKey.value)
    if (!attribute) return editingAttributeKey.value
    const cls = classes.value.find(item => item.className === attribute.className)
    return `${cls?.alias || attribute.className}.${attribute.alias}`
  }
  return ''
})

function startEditObject(cls) {
  if (!cls) return
  editingAttributeKey.value = ''
  editingObjectKey.value = cls.className
  floatEditorText.value = cls.description || ''
}

function startEditAttribute(attribute) {
  if (!attribute) return
  editingObjectKey.value = ''
  editingAttributeKey.value = attribute.key
  floatEditorText.value = attribute.description || ''
}

function cancelFloatEditor() {
  editingObjectKey.value = ''
  editingAttributeKey.value = ''
  floatEditorText.value = ''
}

function saveFloatEditor() {
  if (editingObjectKey.value) {
    editedDescriptions.value = {
      ...editedDescriptions.value,
      [editingObjectKey.value]: floatEditorText.value.trim(),
    }
    message.success('对象定义已更新（原型演示，不写回本体）')
  } else if (editingAttributeKey.value) {
    editedAttributeDescriptions.value = {
      ...editedAttributeDescriptions.value,
      [editingAttributeKey.value]: floatEditorText.value.trim(),
    }
    message.success('属性描述已更新（原型演示，不写回本体）')
  }
  cancelFloatEditor()
}

/* ── 重置 ─────────────────────────────────────────────────────────── */
const hasLocalEdits = computed(() => (
  Object.keys(overrides.value).length > 0
  || Object.keys(editedDescriptions.value).length > 0
  || Object.keys(editedAttributeDescriptions.value).length > 0
  || confirmedTableKeys.value.length > 0
  || confirmedObjectKeys.value.length > 0
))

function resetLocalEdits(withToast = false) {
  overrides.value = {}
  editedDescriptions.value = {}
  editedAttributeDescriptions.value = {}
  confirmedTableKeys.value = []
  confirmedObjectKeys.value = []
  cancelFloatEditor()
  clearSelection()
  if (withToast) message.info('已重置本页所有临时改动（原型演示）')
}

/* ── 画布手势：缩放 / 平移 / 拖卡片 / 分隔条 ─────────────────────── */
const bodyRef = ref(null)
const leftViewportRef = ref(null)
const rightViewportRef = ref(null)

const tableEls = new Map()
const objectEls = new Map()
const fieldEls = new Map()
const attrEls = new Map()

function setTableEl(key, el) {
  if (el) tableEls.set(key, el)
  else tableEls.delete(key)
}
function setObjectEl(key, el) {
  if (el) objectEls.set(key, el)
  else objectEls.delete(key)
}
function setFieldEl(key, el) {
  if (el) fieldEls.set(key, el)
  else fieldEls.delete(key)
}
function setAttrEl(key, el) {
  if (el) attrEls.set(key, el)
  else attrEls.delete(key)
}

let interactionCleanup = null
function beginInteraction(moveHandler, endHandler) {
  const move = (event) => moveHandler(event)
  const end = (event) => {
    window.removeEventListener('mousemove', move)
    window.removeEventListener('mouseup', end)
    interactionCleanup = null
    endHandler?.(event)
  }
  window.addEventListener('mousemove', move)
  window.addEventListener('mouseup', end)
  interactionCleanup = () => {
    window.removeEventListener('mousemove', move)
    window.removeEventListener('mouseup', end)
  }
}

function viewportOf(side) {
  return side === 'left' ? leftViewportRef.value : rightViewportRef.value
}
function viewOf(side) {
  return side === 'left' ? leftView : rightView
}

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value))
}

function zoomBy(side, factor) {
  const viewState = viewOf(side)
  const viewport = viewportOf(side)
  if (!viewport) return
  const rect = viewport.getBoundingClientRect()
  const nextZoom = clamp(viewState.zoom * factor, 0.26, 1.8)
  const centerX = rect.width / 2
  const centerY = rect.height / 2
  const worldX = (centerX - viewState.x) / viewState.zoom
  const worldY = (centerY - viewState.y) / viewState.zoom
  viewState.zoom = nextZoom
  viewState.x = centerX - worldX * nextZoom
  viewState.y = centerY - worldY * nextZoom
  scheduleLinks()
}

function onWheel(side, event) {
  const viewState = viewOf(side)
  const viewport = viewportOf(side)
  if (!viewport) return
  const rect = viewport.getBoundingClientRect()
  const pointerX = event.clientX - rect.left
  const pointerY = event.clientY - rect.top
  const factor = event.deltaY < 0 ? 1.1 : 0.9
  const nextZoom = clamp(viewState.zoom * factor, 0.26, 1.8)
  const worldX = (pointerX - viewState.x) / viewState.zoom
  const worldY = (pointerY - viewState.y) / viewState.zoom
  viewState.zoom = nextZoom
  viewState.x = pointerX - worldX * nextZoom
  viewState.y = pointerY - worldY * nextZoom
  scheduleLinks()
}

function startPan(side, event) {
  if (event.button !== 0 && event.button !== 1) return
  if (event.target.closest('.mcp-canvas-node') || event.target.closest('.mcp-sample-panel') || event.target.closest('.mcp-canvas-hud')) return
  event.preventDefault()
  const viewState = viewOf(side)
  const startX = event.clientX
  const startY = event.clientY
  const originX = viewState.x
  const originY = viewState.y
  let moved = false
  beginInteraction((moveEvent) => {
    const dx = moveEvent.clientX - startX
    const dy = moveEvent.clientY - startY
    if (Math.abs(dx) + Math.abs(dy) > 3) moved = true
    viewState.x = originX + dx
    viewState.y = originY + dy
    scheduleLinks()
  }, () => {
    if (!moved) clearSelection()
    scheduleLinks()
  })
}

function startNodeDrag(side, kind, node, event, onSelect) {
  if (event.button !== 0) return
  // 搜索/筛选下卡片是临时紧凑布局，拖拽没有稳定的落点，先禁止。
  if (searchLower.value || fieldFilter.value !== 'all') return
  event.preventDefault()
  event.stopPropagation()
  const viewState = viewOf(side)
  const key = kind === 'table' ? node.key : node.className
  const startX = event.clientX
  const startY = event.clientY
  const originX = node.x
  const originY = node.y
  let moved = false
  dragState.value = { kind, key }
  beginInteraction((moveEvent) => {
    const dx = (moveEvent.clientX - startX) / viewState.zoom
    const dy = (moveEvent.clientY - startY) / viewState.zoom
    if (Math.abs(dx) + Math.abs(dy) > 4) moved = true
    const positions = kind === 'table' ? tablePositions : objectPositions
    positions.value = {
      ...positions.value,
      [key]: { x: originX + dx, y: originY + dy },
    }
    scheduleLinks()
  }, () => {
    dragState.value = null
    if (!moved) onSelect?.()
    nextTick(scheduleLinks)
  })
}

function startSplitter(event) {
  if (event.button !== 0) return
  event.preventDefault()
  const total = bodyRef.value?.getBoundingClientRect().width || 1
  const startX = event.clientX
  const startPercent = leftPercent.value
  beginInteraction((moveEvent) => {
    leftPercent.value = clamp(startPercent + ((moveEvent.clientX - startX) / total) * 100, 32, 68)
    scheduleLinks()
  }, () => scheduleLinks())
}

function fitNodes(side, nodes) {
  const viewport = viewportOf(side)
  if (!viewport || !nodes.length) return
  const minX = Math.min(...nodes.map(node => node.x))
  const minY = Math.min(...nodes.map(node => node.y))
  const maxX = Math.max(...nodes.map(node => node.x + node.width))
  const maxY = Math.max(...nodes.map(node => node.y + node.height))
  const width = Math.max(maxX - minX, 1)
  const height = Math.max(maxY - minY, 1)
  const rect = viewport.getBoundingClientRect()
  const usableHeight = rect.height - (focusMode.value ? dockHeight + 16 : 0)
  const zoom = clamp(Math.min((rect.width - 48) / width, (usableHeight - 48) / height), 0.24, 1.1)
  const viewState = viewOf(side)
  viewState.zoom = zoom
  viewState.x = (rect.width - width * zoom) / 2 - minX * zoom
  viewState.y = (usableHeight - height * zoom) / 2 - minY * zoom
  scheduleLinks()
}

function fitCanvas(side) {
  fitNodes(side, side === 'left' ? canvasTableNodes.value : objectNodes.value)
}

function fitAll() {
  fitCanvas('left')
  fitCanvas('right')
}

function resetLayout() {
  layoutAll()
  nextTick(() => {
    leftView.zoom = 0.74
    leftView.x = 12
    leftView.y = 18
    rightView.zoom = 0.8
    rightView.x = 20
    rightView.y = 18
    scheduleLinks()
  })
}

function centerNode(side, node, targetZoom = 0.9) {
  const viewport = viewportOf(side)
  if (!viewport || !node) return
  const rect = viewport.getBoundingClientRect()
  const usableHeight = rect.height - (focusMode.value ? dockHeight + 16 : 0)
  const viewState = viewOf(side)
  viewState.zoom = clamp(targetZoom, 0.26, 1.8)
  viewState.x = rect.width / 2 - (node.x + node.width / 2) * viewState.zoom
  viewState.y = usableHeight / 2 - (node.y + node.height / 2) * viewState.zoom
  scheduleLinks()
}

function revealElement(side, el) {
  if (!el) return
  const viewport = viewportOf(side)
  const viewState = viewOf(side)
  if (!viewport) return
  const viewportRect = viewport.getBoundingClientRect()
  const rect = el.getBoundingClientRect()
  const margin = 56
  const bottomReserve = focusMode.value ? dockHeight + 24 : 72
  let dx = 0
  let dy = 0
  if (rect.left < viewportRect.left + margin) dx = viewportRect.left + margin - rect.left
  else if (rect.right > viewportRect.right - margin) dx = viewportRect.right - margin - rect.right
  if (rect.top < viewportRect.top + margin) dy = viewportRect.top + margin - rect.top
  else if (rect.bottom > viewportRect.bottom - bottomReserve) dy = viewportRect.bottom - bottomReserve - rect.bottom
  if (!dx && !dy) return
  viewState.x += dx
  viewState.y += dy
  scheduleLinks()
}

/* ── 跨画布连线 ───────────────────────────────────────────────────── */
const connectorLinks = ref([])
let linkFrame = 0

const linkPairs = computed(() => {
  const pairs = []
  const push = (fieldKey, attrKey, strong) => {
    if (!fieldKey || !attrKey) return
    pairs.push({ key: `${fieldKey}->${attrKey}`, fieldKey, attrKey, strong })
  }
  const fieldContext = selectedFieldContext.value || hoveredFieldContext.value
  if (fieldContext) {
    for (const mapping of fieldContext.field.mappings) push(fieldContext.field.key, mapping.attributeKey, true)
  }
  const attributeContext = selectedAttributeContext.value || hoveredAttributeContext.value
  if (attributeContext) {
    for (const source of attributeContext.attribute.sources) push(source.fieldKey, attributeContext.attribute.key, true)
  }
  return pairs
})

function scheduleLinks() {
  if (linkFrame) return
  linkFrame = requestAnimationFrame(() => {
    linkFrame = 0
    updateConnectors()
  })
}

function updateConnectors() {
  const container = bodyRef.value
  const leftViewport = leftViewportRef.value
  const rightViewport = rightViewportRef.value
  if (!container || !leftViewport || !rightViewport) {
    connectorLinks.value = []
    return
  }
  const containerRect = container.getBoundingClientRect()
  const leftRect = leftViewport.getBoundingClientRect()
  const rightRect = rightViewport.getBoundingClientRect()
  const links = []
  for (const pair of linkPairs.value) {
    const fieldEl = fieldEls.get(pair.fieldKey)
    const attrEl = attrEls.get(pair.attrKey)
    if (!fieldEl || !attrEl) continue
    const fieldRect = fieldEl.getBoundingClientRect()
    const attrRect = attrEl.getBoundingClientRect()
    if (fieldRect.bottom < leftRect.top || fieldRect.top > leftRect.bottom) continue
    if (attrRect.bottom < rightRect.top || attrRect.top > rightRect.bottom) continue
    const x1 = fieldRect.right - containerRect.left - 3
    const y1 = fieldRect.top - containerRect.top + fieldRect.height / 2
    const x2 = attrRect.left - containerRect.left + 3
    const y2 = attrRect.top - containerRect.top + attrRect.height / 2
    const curve = Math.max(36, Math.abs(x2 - x1) / 2)
    links.push({
      key: pair.key,
      strong: pair.strong,
      x2,
      y2,
      d: `M ${x1} ${y1} C ${x1 + curve} ${y1}, ${x2 - curve} ${y2}, ${x2} ${y2}`,
    })
  }
  connectorLinks.value = links.slice(0, 60)
}

function focusFirstMatch() {
  // 搜索匹配到多张表时按所有匹配项取景（只居中第一张会把第二张切在屏幕边缘）。
  const tableNodes = canvasTableNodes.value
  if (tableNodes.length === 1) centerNode('left', tableNodes[0], 0.95)
  else if (tableNodes.length > 1) fitNodes('left', tableNodes)

  const matchedObjects = objectNodes.value.filter(node => classMatchesSearch(node))
  if (matchedObjects.length === 1) centerNode('right', matchedObjects[0], 0.95)
  else if (matchedObjects.length > 1) fitNodes('right', matchedObjects)
  scheduleLinks()
}

/* ── 样例懒加载 ───────────────────────────────────────────────────── */
function applyTableSamples(tableKey, preview) {
  const table = dataset.value?.tables?.find(item => item.key === tableKey)
  if (!table) return
  const columns = Array.isArray(preview?.columns) ? preview.columns : []
  const rows = Array.isArray(preview?.rows) ? preview.rows : []
  const samples = buildFieldSamples(columns, rows)
  table.sampleColumns = columns.length ? columns : table.fields.map(field => field.name)
  table.sampleRows = rows.slice(0, 5)
  table.sampleLoaded = true
  for (const field of table.fields) {
    field.sampleValues = (samples[field.name] || []).slice(0, 4)
  }
}

async function ensureTableSamples(table) {
  const current = dataset.value
  if (!table || !current || current.demo || table.sampleLoaded) return
  if (sampleRequests.has(table.key)) return
  sampleRequests.add(table.key)
  const preview = await fetchTablePreview(table.datasourceId, Number(current.projectId || props.projectId), {
    tableName: table.tableName,
    tableRef: table.tableRef,
    schemaName: table.schemaName,
  })
  applyTableSamples(table.key, preview)
  sampleRequests.delete(table.key)
}

async function prefetchSamples(token) {
  const current = dataset.value
  if (!current || current.demo) return
  sampleStatus.value = { loading: true, done: 0, total: 0 }
  try {
    await prefetchTableSamples(current, Number(current.projectId || props.projectId), {
      limit: 10,
      concurrency: 3,
      onTableSamples: (tableKey, preview, done, total) => {
        if (token !== loadToken) return
        applyTableSamples(tableKey, preview)
        sampleStatus.value = { loading: done < total, done, total }
      },
    })
  } finally {
    if (token === loadToken) sampleStatus.value = { ...sampleStatus.value, loading: false }
  }
}

/* ── 数据加载 ─────────────────────────────────────────────────────── */
async function loadData() {
  const token = ++loadToken
  loading.value = true
  loadingStep.value = '读取项目上下文…'
  try {
    const result = await loadPrototypeDataset(props.projectId, {
      onProgress: step => {
        if (token === loadToken) loadingStep.value = step
      },
    })
    if (token !== loadToken) return
    sampleStatus.value = { loading: false, done: 0, total: 0 }
    dataset.value = result.dataset
    demoMode.value = result.demo
    demoReason.value = result.reason || ''
    loadedProjectId.value = String(props.projectId || result.dataset?.projectId || '')
    resetLocalEdits(false)
    mode.value = 'overview'
    focusTableKey.value = ''
    focusObjectKey.value = ''
    samplePanelKey.value = ''
    showAllTables.value = false
    nextTick(() => {
      layoutAll()
      nextTick(() => {
        // 初始视野：从世界左上角开始，不把第一张卡居中（居中会留下大片空白、像“飘在画布中间”）。
        leftView.zoom = 0.74
        leftView.x = 12
        leftView.y = 18
        rightView.zoom = 0.8
        rightView.x = 20
        rightView.y = 18
        scheduleLinks()
      })
    })
    void prefetchSamples(token)
  } catch (error) {
    if (token !== loadToken) return
    console.warn('[manual-canvas-prototype] 加载失败：', error)
    message.error('原型数据加载失败，已切到内置演示数据')
  } finally {
    if (token === loadToken) {
      loading.value = false
      nextTick(scheduleLinks)
    }
  }
}

watch(
  () => [props.open, String(props.projectId || '')],
  ([open, projectId]) => {
    if (!open) return
    if (!dataset.value || loadedProjectId.value !== projectId) loadData()
    nextTick(() => {
      updateConnectors()
      searchInputRef.value?.focus?.()
    })
  },
  { immediate: true },
)

watch(
  () => {
    const field = selectedFieldContext.value?.field
    const mapping = field?.mappings?.[0]
    return `${field?.key || ''}|${mapping?.className || ''}|${mapping?.attributeName || ''}`
  },
  () => {
    const mapping = selectedFieldContext.value?.field?.mappings?.[0]
    draftTarget.value = mapping ? [mapping.className, mapping.attributeName] : []
  },
)

watch([searchText, fieldFilter], () => {
  nextTick(() => {
    if (searchLower.value) focusFirstMatch()
    scheduleLinks()
  })
})

watch([linkPairs, () => [leftView.x, leftView.y, leftView.zoom, rightView.x, rightView.y, rightView.zoom]], () => {
  nextTick(scheduleLinks)
})

/* ── 生命周期 / 快捷键 ───────────────────────────────────────────── */
function handleClose() {
  if (loading.value) return
  emit('update:open', false)
  emit('close')
}

function handleKeydown(event) {
  if (!props.open) return
  if (event.key === 'Escape') {
    if (editingObjectKey.value || editingAttributeKey.value) {
      cancelFloatEditor()
      event.stopPropagation()
      return
    }
    if (mode.value !== 'overview') {
      exitFocus()
      event.stopPropagation()
      return
    }
    handleClose()
    return
  }
  if ((event.ctrlKey || event.metaKey) && String(event.key).toLowerCase() === 'k') {
    event.preventDefault()
    searchInputRef.value?.focus?.()
  }
}

function handleResize() {
  scheduleLinks()
}

onMounted(() => {
  window.addEventListener('keydown', handleKeydown)
  window.addEventListener('resize', handleResize)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown)
  window.removeEventListener('resize', handleResize)
  interactionCleanup?.()
  if (linkFrame) cancelAnimationFrame(linkFrame)
})
</script>

<style scoped>
/* ── 外壳 ─────────────────────────────────────────────────────────── */
.mcp-overlay {
  position: fixed;
  inset: 0;
  /* 低于 antd message(1010) / dropdown(1050)，否则 toast 会被原型弹框盖住 */
  z-index: 1000;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 14px;
  background: rgba(15, 23, 42, 0.46);
  backdrop-filter: blur(3px);
}

.mcp-dialog {
  position: relative;
  width: min(96vw, 1900px);
  height: min(92vh, 1180px);
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border-radius: 18px;
  background: #f4f6fa;
  box-shadow: 0 30px 90px rgba(15, 23, 42, 0.38);
}

/* ── 头部 ─────────────────────────────────────────────────────────── */
.mcp-head {
  flex: none;
  display: flex;
  align-items: center;
  gap: 18px;
  padding: 12px 18px;
  background: #fff;
  border-bottom: 1px solid #e5e7eb;
}

.mcp-head-title {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.mcp-head-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 38px;
  height: 38px;
  flex: none;
  border-radius: 11px;
  color: #fff;
  font-size: 19px;
  background: linear-gradient(135deg, #3b82f6, #6366f1);
  box-shadow: 0 6px 16px rgba(59, 130, 246, 0.32);
}

.mcp-head-copy {
  min-width: 0;
}

.mcp-head-line {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.mcp-head-line strong {
  font-size: 16px;
  color: #0f172a;
  letter-spacing: 0.2px;
}

.mcp-head-copy p {
  margin: 3px 0 0;
  font-size: 11.5px;
  color: #64748b;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.mcp-proto-badge {
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 11px;
  color: #1d4ed8;
  background: #eff6ff;
  border: 1px solid #bfdbfe;
}

.mcp-demo-badge {
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 11px;
  color: #b45309;
  background: #fffbeb;
  border: 1px solid #fde68a;
  cursor: help;
}

.mcp-head-search {
  width: 260px;
  flex: none;
}

.mcp-head-search :deep(.ant-input) {
  border-radius: 8px;
  background: #f8fafc;
}

.mcp-head-metrics {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 16px;
  flex: none;
}

.mcp-metric {
  display: flex;
  align-items: baseline;
  gap: 4px;
  font-size: 11px;
  color: #64748b;
}

.mcp-metric b {
  font-size: 17px;
  font-weight: 600;
  color: #0f172a;
  font-variant-numeric: tabular-nums;
}

.mcp-close-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  flex: none;
  border: 1px solid #e2e8f0;
  border-radius: 9px;
  background: #fff;
  color: #64748b;
  cursor: pointer;
  transition: all 0.15s ease;
}

.mcp-close-btn:hover {
  color: #0f172a;
  border-color: #cbd5e1;
  background: #f8fafc;
}

/* ── 工具条 ───────────────────────────────────────────────────────── */
.mcp-toolbar {
  flex: none;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  row-gap: 6px;
  padding: 7px 18px;
  background: #fff;
  border-bottom: 1px solid #eef2f7;
}

.mcp-filter-group {
  display: inline-flex;
  gap: 4px;
  padding: 2px;
  border-radius: 9px;
  background: #f1f5f9;
  flex: none;
}

.mcp-filter-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 10px;
  border: none;
  border-radius: 7px;
  background: transparent;
  color: #64748b;
  font-size: 11.5px;
  cursor: pointer;
  transition: all 0.15s ease;
}

.mcp-filter-btn em {
  font-style: normal;
  font-size: 10px;
  padding: 0 5px;
  border-radius: 999px;
  background: #e2e8f0;
  color: #64748b;
}

.mcp-filter-btn.is-active {
  background: #fff;
  color: #1d4ed8;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.12);
}

.mcp-filter-btn.is-active em {
  background: #dbeafe;
  color: #1d4ed8;
}

.mcp-demo-note {
  max-width: 320px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
  color: #b45309;
  background: #fffbeb;
  border: 1px solid #fde68a;
  border-radius: 7px;
  padding: 2px 8px;
}

.mcp-sample-status {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  border-radius: 7px;
  background: #eff6ff;
  border: 1px solid #bfdbfe;
  color: #1d4ed8;
  font-size: 11px;
  white-space: nowrap;
}

.mcp-toolbar-spacer {
  flex: 1 1 auto;
}

.mcp-legend {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 11px;
  color: #64748b;
  flex: none;
}

.mcp-legend span {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.mcp-legend-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  display: inline-block;
}

.mcp-legend-dot.is-mapped {
  background: #10b981;
}

.mcp-legend-dot.is-unmapped {
  background: #f59e0b;
}

.mcp-legend-dot.is-ignored {
  background: #9ca3af;
}

.mcp-legend-node {
  width: 10px;
  height: 8px;
  border-radius: 3px;
  border: 1px solid #a7f3d0;
  background: #ecfdf5;
  display: inline-block;
}

.mcp-ghost-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 10px;
  border: 1px solid #dbe3ee;
  border-radius: 8px;
  background: #fff;
  color: #475569;
  font-size: 11.5px;
  cursor: pointer;
  transition: all 0.15s ease;
  flex: none;
}

.mcp-ghost-btn:hover:not(:disabled),
.mcp-ghost-btn.is-active {
  border-color: #93c5fd;
  color: #1d4ed8;
  background: #eff6ff;
}

.mcp-ghost-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

/* ── 双画布容器 ───────────────────────────────────────────────────── */
.mcp-canvases {
  position: relative;
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  gap: 0;
  padding: 10px;
  background-color: #eef2f8;
  background-image: radial-gradient(#cbd5e1 0.7px, transparent 0.7px);
  background-size: 20px 20px;
}

.mcp-pane {
  position: relative;
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  border: 1px solid #dbe3ee;
  border-radius: 14px;
  background: #f8fafc;
  overflow: hidden;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
}

.mcp-pane:last-of-type {
  flex: 1 1 0;
  min-width: 0;
}

.mcp-pane-head {
  flex: none;
  min-height: 40px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 12px;
  background: #fff;
  border-bottom: 1px solid #eef2f7;
  z-index: 2;
}

.mcp-pane-title {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
  font-size: 12px;
  color: #0f172a;
}

.mcp-pane-title :deep(.anticon) {
  color: #3b82f6;
  font-size: 13px;
}

.mcp-pane-title strong {
  font-weight: 600;
}

.mcp-pane-title span {
  color: #94a3b8;
  font-size: 11px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.mcp-pane-head-extra {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 8px;
  overflow: hidden;
}

.mcp-head-chip {
  padding: 1px 8px;
  border-radius: 6px;
  background: #f1f5f9;
  color: #475569;
  font-size: 10.5px;
  white-space: nowrap;
}

.mcp-head-chip.is-mapped {
  background: #ecfdf5;
  color: #047857;
}

.mcp-head-link {
  border: none;
  background: transparent;
  color: #1d4ed8;
  font-size: 10.5px;
  cursor: pointer;
  padding: 0 2px;
}

.mcp-pane-hint {
  color: #cbd5e1 !important;
  font-size: 10px !important;
  white-space: nowrap;
}

.mcp-viewport {
  position: relative;
  flex: 1 1 auto;
  min-height: 0;
  overflow: hidden;
  cursor: grab;
  touch-action: none;
  background-color: #f8fafc;
  background-image: radial-gradient(#d7e0ec 0.7px, transparent 0.7px);
  background-size: 18px 18px;
}

.mcp-viewport:active {
  cursor: grabbing;
}

.mcp-world {
  position: absolute;
  left: 0;
  top: 0;
  transform-origin: 0 0;
  will-change: transform;
}

/* ── 画布节点通用 ─────────────────────────────────────────────────── */
.mcp-canvas-node {
  position: absolute;
  z-index: 2;
  user-select: none;
  transition: box-shadow 0.15s ease, border-color 0.15s ease, opacity 0.15s ease;
}

.mcp-canvas-node.is-selected {
  z-index: 4;
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.2), 0 14px 40px rgba(15, 23, 42, 0.14);
}

.mcp-canvas-node.is-focus {
  z-index: 4;
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.26), 0 18px 50px rgba(15, 23, 42, 0.18);
}

.mcp-canvas-node.is-dimmed {
  opacity: 0.3;
}

.mcp-canvas-node.is-dragging {
  z-index: 20;
  cursor: grabbing;
  box-shadow: 0 24px 60px rgba(15, 23, 42, 0.24);
}

.mcp-node-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 3px;
  min-width: 24px;
  height: 22px;
  padding: 0 5px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
  color: #64748b;
  font-size: 10px;
  cursor: pointer;
  transition: all 0.15s ease;
}

.mcp-node-btn:hover {
  border-color: #93c5fd;
  color: #1d4ed8;
  background: #f8fbff;
}

.mcp-node-btn.is-primary {
  border-color: #bfdbfe;
  background: #eff6ff;
  color: #1d4ed8;
}

/* ── 左画布：表卡 ─────────────────────────────────────────────────── */
.mcp-table-card {
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  background: #fff;
  overflow: hidden;
  box-shadow: 0 10px 28px rgba(15, 23, 42, 0.08);
  cursor: default;
}

.mcp-table-card.is-confirmed {
  border-color: #a7f3d0;
}

.mcp-table-head {
  display: flex;
  gap: 8px;
  padding: 8px 10px;
  background: linear-gradient(180deg, #fbfcfe, #f6f9fc);
  border-bottom: 1px solid #eef2f7;
  cursor: grab;
}

.mcp-table-head:active {
  cursor: grabbing;
}

.mcp-table-head-main {
  min-width: 0;
  flex: 1 1 auto;
}

.mcp-table-name {
  display: flex;
  align-items: baseline;
  gap: 6px;
  flex-wrap: wrap;
  font-family: 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace;
  font-size: 12.5px;
  font-weight: 600;
  color: #0f172a;
}

.mcp-table-alias {
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif;
  font-size: 11px;
  font-weight: 400;
  color: #64748b;
}

.mcp-table-meta {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
  margin-top: 2px;
  font-size: 10px;
  color: #94a3b8;
}

.mcp-table-meta em {
  font-style: normal;
  color: #cbd5e1;
}

.mcp-table-meta .is-mapped {
  color: #059669;
}

.mcp-table-meta .is-ignored {
  color: #9ca3af;
}

.mcp-table-meta .is-unmapped {
  color: #d97706;
}

.mcp-table-targets {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
  margin-top: 5px;
}

.mcp-target-chip {
  padding: 0 5px;
  border-radius: 4px;
  background: #eff6ff;
  color: #1d4ed8;
  font-size: 9.5px;
  line-height: 16px;
  white-space: nowrap;
}

.mcp-target-more {
  font-size: 9.5px;
  color: #94a3b8;
}

.mcp-target-none {
  font-size: 9.5px;
  color: #b45309;
  background: #fffbeb;
  border-radius: 4px;
  padding: 0 5px;
}

.mcp-table-head-actions {
  display: flex;
  align-items: flex-start;
  gap: 4px;
  flex: none;
}

.mcp-confirmed-pill {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 0 6px;
  border-radius: 999px;
  background: #ecfdf5;
  border: 1px solid #a7f3d0;
  color: #047857;
  font-size: 9.5px;
  line-height: 16px;
  white-space: nowrap;
}

.mcp-field-list {
  padding: 3px 6px 5px;
}

.mcp-field-row {
  display: flex;
  align-items: center;
  gap: 7px;
  min-height: 27px;
  padding: 1px 5px;
  border-radius: 6px;
  cursor: pointer;
  transition: background 0.12s ease;
}

.mcp-field-row:hover {
  background: #f8fafc;
}

.mcp-field-row.is-selected {
  background: #eff6ff;
  box-shadow: inset 0 0 0 1px #bfdbfe;
}

.mcp-field-row.is-linked {
  background: #f0f9ff;
}

.mcp-field-row.is-search-dim {
  opacity: 0.3;
}

.mcp-hidden-links {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-top: 3px;
  padding: 3px 6px;
  border-radius: 6px;
  background: #f0f9ff;
  color: #1d4ed8;
  font-size: 9.5px;
  cursor: pointer;
}

.mcp-hidden-links em {
  font-style: normal;
  color: #64748b;
}

.mcp-hidden-links span {
  margin-left: auto;
  color: #94a3b8;
  font-size: 9px;
}

.mcp-field-row.is-ignored .mcp-field-name {
  color: #94a3b8;
  text-decoration: line-through;
}

.mcp-field-dot {
  width: 6px;
  height: 6px;
  flex: none;
  border-radius: 50%;
}

.mcp-field-dot.is-mapped {
  background: #10b981;
}

.mcp-field-dot.is-unmapped {
  background: #f59e0b;
}

.mcp-field-dot.is-ignored {
  background: #cbd5e1;
}

.mcp-field-name {
  flex: 0 0 104px;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace;
  font-size: 11px;
  color: #1f2937;
}

.mcp-field-type {
  flex: 0 0 44px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 9.5px;
  color: #94a3b8;
}

.mcp-field-samples {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 3px;
  overflow: hidden;
}

.mcp-sample-chip {
  display: inline-block;
  max-width: 54px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  padding: 0 4px;
  border-radius: 4px;
  background: #f1f5f9;
  color: #475569;
  font-size: 9.5px;
  line-height: 15px;
  vertical-align: middle;
}

.mcp-sample-more {
  flex: none;
  font-size: 9.5px;
  color: #94a3b8;
}

.mcp-sample-empty {
  font-size: 9.5px;
  color: #cbd5e1;
}

.mcp-field-target {
  flex: 0 0 106px;
  display: flex;
  align-items: center;
  gap: 4px;
  overflow: hidden;
  font-size: 9.5px;
  color: #475569;
}

.mcp-field-target.is-unmapped {
  color: #b45309;
}

.mcp-field-target.is-ignored {
  color: #94a3b8;
}

.mcp-target-dot {
  width: 6px;
  height: 6px;
  flex: none;
  border-radius: 2px;
}

.mcp-target-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mcp-multi {
  flex: none;
  font-style: normal;
  font-size: 9px;
  color: #94a3b8;
}

.mcp-more-fields {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  width: 100%;
  margin-top: 3px;
  padding: 3px 6px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: #2563eb;
  font-size: 10px;
  cursor: pointer;
}

.mcp-more-fields:hover {
  background: #f8fbff;
}

/* ── 右画布：业务域 / 对象卡 / 小属性节点 ────────────────────────── */
.mcp-relation-layer {
  position: absolute;
  left: 0;
  top: 0;
  z-index: 1;
  overflow: visible;
  pointer-events: none;
}

.mcp-relation-layer path {
  fill: none;
  stroke: #94a3b8;
  stroke-width: 1.3;
  stroke-dasharray: 5 4;
  opacity: 0.55;
}

.mcp-relation-layer path.is-strong {
  stroke: #2563eb;
  opacity: 0.72;
}

.mcp-domain-frame {
  position: absolute;
  z-index: 0;
  border: 1px dashed;
  border-radius: 16px;
  pointer-events: none;
}

.mcp-domain-frame-label {
  position: absolute;
  left: 14px;
  top: 8px;
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 2px 8px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.82);
  color: #334155;
  font-size: 11px;
  white-space: nowrap;
}

.mcp-domain-frame-label i {
  width: 8px;
  height: 8px;
  border-radius: 3px;
}

.mcp-domain-frame-label strong {
  font-weight: 600;
}

.mcp-domain-frame-label span {
  color: #94a3b8;
  font-size: 10px;
}

.mcp-object-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 9px 11px;
  border: 1px solid #e5e7eb;
  border-radius: 12px;
  background: #fff;
  box-shadow: 0 10px 28px rgba(15, 23, 42, 0.07);
}

.mcp-object-card.is-related {
  border-color: #93c5fd;
}

.mcp-object-card.is-confirmed {
  border-color: #a7f3d0;
}

.mcp-object-head {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  cursor: grab;
}

.mcp-object-head:active {
  cursor: grabbing;
}

.mcp-object-name {
  display: flex;
  align-items: baseline;
  gap: 6px;
  min-width: 0;
  flex: 1 1 auto;
}

.mcp-domain-dot {
  width: 8px;
  height: 8px;
  flex: none;
  border-radius: 3px;
  align-self: center;
}

.mcp-object-name strong {
  font-size: 13px;
  color: #0f172a;
}

.mcp-object-name code {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 10px;
  color: #94a3b8;
}

.mcp-object-head-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex: none;
}

.mcp-attr-progress {
  padding: 0 6px;
  border-radius: 999px;
  background: #fef3c7;
  color: #b45309;
  font-size: 9px;
  line-height: 17px;
  white-space: nowrap;
}

.mcp-attr-progress.is-complete {
  background: #ecfdf5;
  color: #047857;
}

.mcp-object-desc {
  margin: 0;
  font-size: 10px;
  line-height: 1.5;
  color: #64748b;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.mcp-attr-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.mcp-attr-node {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 1px 6px;
  border: 1px solid #e2e8f0;
  border-radius: 5px;
  background: #f8fafc;
  color: #64748b;
  font-size: 10px;
  line-height: 17px;
  cursor: pointer;
  transition: all 0.12s ease;
  user-select: none;
}

.mcp-attr-node:hover {
  border-color: #93c5fd;
  background: #f8fbff;
  color: #1d4ed8;
}

.mcp-attr-node.is-mapped {
  border-color: #bbf7d0;
  background: #ecfdf5;
  color: #047857;
}

.mcp-attr-node.is-unmapped {
  border-style: dashed;
  background: #fff;
  color: #94a3b8;
}

.mcp-attr-node.is-identity {
  border-color: #ddd6fe;
  background: #f5f3ff;
  color: #6d28d9;
}

.mcp-attr-node.is-selected,
.mcp-attr-node.is-linked {
  border-color: #2563eb;
  background: #eff6ff;
  color: #1d4ed8;
  box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.16);
}

.mcp-attr-node.is-search-dim {
  opacity: 0.25;
}

.mcp-attr-label {
  max-width: 118px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mcp-attr-tag {
  padding: 0 3px;
  border-radius: 3px;
  font-size: 8px;
  line-height: 12px;
  font-weight: 600;
}

.mcp-attr-tag.is-pk {
  background: #ede9fe;
  color: #6d28d9;
}

.mcp-attr-tag.is-id {
  background: #dbeafe;
  color: #1d4ed8;
}

.mcp-object-foot {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 9px;
  color: #94a3b8;
  overflow: hidden;
}

.mcp-object-sources {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  max-width: 58%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mcp-object-sources em {
  font-style: normal;
  color: #64748b;
}

.mcp-object-relations {
  margin-left: auto;
  max-width: 46%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mcp-object-relations em {
  font-style: normal;
  color: #64748b;
}

/* ── 画布 HUD ─────────────────────────────────────────────────────── */
.mcp-canvas-hud {
  position: absolute;
  right: 12px;
  bottom: 12px;
  z-index: 7;
  display: flex;
  align-items: center;
  gap: 3px;
  padding: 3px;
  border: 1px solid #e2e8f0;
  border-radius: 9px;
  background: rgba(255, 255, 255, 0.94);
  box-shadow: 0 4px 14px rgba(15, 23, 42, 0.08);
  transform: scale(1);
}

.mcp-canvas-hud button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 22px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: #475569;
  font-size: 13px;
  cursor: pointer;
}

.mcp-canvas-hud button:hover {
  background: #f1f5f9;
  color: #1d4ed8;
}

.mcp-canvas-empty {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  pointer-events: none;
  opacity: 0.7;
}

.mcp-canvas-hud span {
  min-width: 40px;
  text-align: center;
  font-size: 10px;
  color: #64748b;
  font-variant-numeric: tabular-nums;
}

/* ── 样例浮层 ─────────────────────────────────────────────────────── */
.mcp-sample-panel {
  position: absolute;
  left: 12px;
  bottom: 62px;
  z-index: 9;
  width: min(680px, calc(100% - 24px));
  max-height: 300px;
  display: flex;
  flex-direction: column;
  border: 1px solid #dbe3ee;
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.97);
  box-shadow: 0 18px 50px rgba(15, 23, 42, 0.2);
  overflow: hidden;
}

.mcp-sample-panel-head {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 7px 10px;
  border-bottom: 1px solid #eef2f7;
  background: #fbfcfe;
}

.mcp-sample-panel-head strong {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
  color: #0f172a;
}

.mcp-sample-panel-head span {
  margin-left: 6px;
  font-size: 10px;
  color: #94a3b8;
}

.mcp-sample-panel-actions {
  margin-left: auto;
  display: flex;
  gap: 4px;
}

.mcp-sample-scroll {
  overflow: auto;
  max-height: 230px;
}

.mcp-dock-sample-scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
}

.mcp-mini-table {
  width: max-content;
  min-width: 100%;
  border-collapse: separate;
  border-spacing: 0;
  font-size: 10px;
}

.mcp-mini-table th {
  position: sticky;
  top: 0;
  z-index: 1;
  min-width: 88px;
  padding: 4px 7px;
  background: #f8fafc;
  border-bottom: 1px solid #e2e8f0;
  text-align: left;
  font-weight: 500;
  color: #64748b;
  white-space: nowrap;
}

.mcp-mini-table th.is-mapped-col {
  background: #ecfdf5;
  color: #047857;
}

.mcp-th-name {
  display: block;
  font-family: 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace;
  font-size: 9.5px;
}

.mcp-th-target {
  display: block;
  margin-top: 1px;
  font-size: 9px;
  font-weight: 400;
  color: #059669;
}

.mcp-mini-table td {
  max-width: 220px;
  padding: 3px 7px;
  border-bottom: 1px solid #f1f5f9;
  color: #475569;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.mcp-mini-table td.is-mapped-col {
  background: rgba(236, 253, 245, 0.55);
}

.mcp-sample-empty-panel {
  padding: 18px;
  text-align: center;
  font-size: 11px;
  color: #94a3b8;
}

/* ── 分隔条 ───────────────────────────────────────────────────────── */
.mcp-splitter {
  flex: none;
  width: 10px;
  cursor: col-resize;
  display: flex;
  align-items: center;
  justify-content: center;
}

.mcp-splitter span {
  width: 2px;
  height: 46px;
  border-radius: 2px;
  background: #cbd5e1;
  transition: background 0.15s ease, height 0.15s ease;
}

.mcp-splitter:hover span {
  height: 80px;
  background: #93c5fd;
}

/* ── 跨画布连线 ───────────────────────────────────────────────────── */
.mcp-link-layer {
  position: absolute;
  inset: 0;
  z-index: 6;
  width: 100%;
  height: 100%;
  pointer-events: none;
  overflow: visible;
}

.mcp-link-layer path {
  fill: none;
  stroke: #60a5fa;
  stroke-width: 1.5;
  stroke-dasharray: 4 4;
  opacity: 0.75;
}

.mcp-link-layer path.is-strong {
  stroke: #2563eb;
  stroke-width: 2.1;
  stroke-dasharray: none;
  opacity: 0.92;
}

.mcp-link-dot {
  fill: #2563eb;
  opacity: 0.85;
}

/* ── 选中详情条（浮动） ───────────────────────────────────────────── */
.mcp-selection-bar {
  position: absolute;
  left: 14px;
  right: 14px;
  z-index: 13;
  display: flex;
  align-items: center;
  gap: 14px;
  min-height: 56px;
  padding: 8px 14px;
  border: 1px solid #dbe3ee;
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.97);
  box-shadow: 0 16px 44px rgba(15, 23, 42, 0.16);
  backdrop-filter: blur(3px);
}

.mcp-sel-main {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
  flex: 1 1 auto;
}

.mcp-sel-kicker {
  flex: none;
  padding: 1px 7px;
  border-radius: 5px;
  background: #eff6ff;
  color: #1d4ed8;
  font-size: 10px;
}

.mcp-sel-name {
  font-size: 12px;
  color: #0f172a;
  white-space: nowrap;
}

.mcp-sel-name em {
  font-style: normal;
  color: #94a3b8;
  margin: 0 1px;
}

.mcp-sel-code {
  font-size: 9.5px;
  color: #94a3b8;
}

.mcp-sel-type {
  font-size: 10px;
  color: #94a3b8;
}

.mcp-sel-samples {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  overflow: hidden;
  font-size: 10px;
  color: #475569;
}

.mcp-sel-samples em {
  font-style: normal;
  color: #94a3b8;
}

.mcp-sel-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: none;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.mcp-sel-label {
  font-size: 10px;
  color: #94a3b8;
}

.mcp-target-cascader {
  width: 226px;
}

.mcp-sel-close {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  flex: none;
  border: 1px solid #e2e8f0;
  border-radius: 7px;
  background: #fff;
  color: #94a3b8;
  cursor: pointer;
}

.mcp-sel-close:hover {
  color: #475569;
  background: #f8fafc;
}

/* ── 逐表 / 逐对象确认托盘 ────────────────────────────────────────── */
.mcp-dock {
  position: absolute;
  left: 14px;
  right: 14px;
  bottom: 12px;
  z-index: 10;
  display: flex;
  flex-direction: column;
  border: 1px solid #dbe3ee;
  border-radius: 13px;
  background: rgba(255, 255, 255, 0.98);
  box-shadow: 0 22px 60px rgba(15, 23, 42, 0.22);
  overflow: hidden;
  backdrop-filter: blur(4px);
}

.mcp-dock.is-collapsed .mcp-dock-head {
  border-bottom: none;
}

.mcp-dock-head {
  flex: none;
  min-height: 43px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 10px;
  border-bottom: 1px solid #eef2f7;
  background: linear-gradient(90deg, #eff6ff, #f8fbff);
}

.mcp-back-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 9px;
  border: 1px solid #bfdbfe;
  border-radius: 7px;
  background: #fff;
  color: #1d4ed8;
  font-size: 10.5px;
  cursor: pointer;
  flex: none;
}

.mcp-modebar-kicker {
  flex: none;
  padding: 1px 6px;
  border-radius: 5px;
  background: #dbeafe;
  color: #1d4ed8;
  font-size: 10px;
}

.mcp-dock-title {
  font-size: 12.5px;
  color: #0f172a;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 40%;
}

.mcp-modebar-meta {
  font-size: 10.5px;
  color: #64748b;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 30%;
}

.mcp-dock-progress {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 180px;
  font-size: 10.5px;
  color: #475569;
  flex: none;
}

.mcp-progress-track {
  flex: 1 1 auto;
  height: 4px;
  border-radius: 999px;
  background: #dbeafe;
  overflow: hidden;
}

.mcp-progress-track i {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, #3b82f6, #6366f1);
  transition: width 0.25s ease;
}

.mcp-dock-actions {
  display: flex;
  align-items: center;
  gap: 5px;
  flex: none;
}

.mcp-dock-body {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  gap: 12px;
  padding: 9px 10px;
}

.mcp-dock-col {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
  flex: 1 1 50%;
}

.mcp-dock-col-left {
  flex: 0 0 38%;
}

.mcp-dock-col-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  color: #334155;
  flex: none;
}

.mcp-dock-col-head strong {
  font-weight: 600;
}

.mcp-dock-col-head span {
  color: #94a3b8;
  font-size: 10px;
}

.mcp-dock-col-head .mcp-node-btn {
  margin-left: auto;
}

.mcp-dock-list {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  border: 1px solid #eef2f7;
  border-radius: 9px;
  padding: 3px;
}

.mcp-dock-row {
  display: flex;
  align-items: center;
  gap: 7px;
  width: 100%;
  padding: 3px 5px;
  border: none;
  border-radius: 6px;
  background: transparent;
  text-align: left;
  cursor: pointer;
  font-size: 10.5px;
  color: #334155;
}

.mcp-dock-row:hover {
  background: #f8fafc;
}

.mcp-dock-row.is-selected {
  background: #eff6ff;
  box-shadow: inset 0 0 0 1px #bfdbfe;
}

.mcp-dock-row-name {
  flex: 0 0 130px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace;
  font-size: 10px;
  color: #1f2937;
}

.mcp-dock-row-samples {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  gap: 3px;
  overflow: hidden;
}

.mcp-dock-row-target {
  flex: 0 0 150px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 10px;
  color: #047857;
}

.mcp-dock-row-target.is-unmapped {
  color: #b45309;
}

.mcp-dock-row-target.is-ignored {
  color: #94a3b8;
}

.mcp-map-type {
  flex: none;
  padding: 0 5px;
  border-radius: 4px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 9px;
  line-height: 15px;
  white-space: nowrap;
}

.mcp-map-type.is-identity {
  background: #f5f3ff;
  color: #6d28d9;
}

.mcp-map-type.is-direct {
  background: #ecfdf5;
  color: #047857;
}

.mcp-map-type.is-transform,
.mcp-map-type.is-model_ref {
  background: #eff6ff;
  color: #1d4ed8;
}

.mcp-map-type.is-ignored {
  background: #f3f4f6;
  color: #6b7280;
}

.mcp-map-type.is-unmapped {
  background: #fffbeb;
  color: #b45309;
}

.mcp-dock-empty {
  padding: 18px;
  text-align: center;
  font-size: 11px;
  color: #94a3b8;
}

.mcp-dock-defs {
  flex: none;
  max-height: 64px;
  overflow: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.mcp-dock-def {
  padding: 4px 7px;
  border: 1px solid #eef2f7;
  border-radius: 8px;
  background: #fbfcfe;
}

.mcp-dock-def-head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 10.5px;
  color: #0f172a;
}

.mcp-dock-def-head code {
  font-size: 9px;
  color: #94a3b8;
}

.mcp-dock-def-head span {
  font-size: 9.5px;
  color: #94a3b8;
}

.mcp-dock-def-head .mcp-node-btn {
  margin-left: auto;
}

.mcp-dock-def p {
  margin: 3px 0 0;
  font-size: 10px;
  line-height: 1.5;
  color: #64748b;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.mcp-dock-object-desc {
  margin: 0;
  font-size: 11px;
  line-height: 1.6;
  color: #334155;
}

.mcp-dock-stats {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 10px;
  color: #64748b;
}

.mcp-dock-stats b {
  color: #0f172a;
}

.mcp-dock-source-tables {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.mcp-source-ref {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 100%;
  overflow: hidden;
  padding: 0 5px;
  border: 1px solid #e2e8f0;
  border-radius: 4px;
  background: #f8fafc;
  font-size: 9px;
  line-height: 16px;
  color: #475569;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mcp-source-ref em {
  font-style: normal;
  color: #94a3b8;
  overflow: hidden;
  text-overflow: ellipsis;
}

.mcp-source-more {
  font-size: 9px;
  color: #64748b;
}

.mcp-dock-attr-row {
  padding: 5px 6px;
  border: 1px solid #eef2f7;
  border-radius: 8px;
  cursor: pointer;
}

.mcp-dock-attr-row:hover {
  background: #f8fafc;
}

.mcp-dock-attr-row.is-selected {
  border-color: #2563eb;
  background: #f8fbff;
  box-shadow: 0 0 0 1px rgba(37, 99, 235, 0.12);
}

.mcp-dock-attr-head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.mcp-dock-attr-name {
  font-size: 10.5px;
  font-weight: 600;
  color: #0f172a;
}

.mcp-dock-attr-head code {
  font-size: 9px;
  color: #94a3b8;
}

.mcp-attr-row-type {
  font-size: 9px;
  color: #94a3b8;
}

.mcp-dock-attr-edit {
  margin-left: auto;
}

.mcp-dock-attr-desc {
  margin: 2px 0 0;
  font-size: 9.5px;
  line-height: 1.45;
  color: #64748b;
}

.mcp-dock-attr-sources {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 2px;
}

.mcp-dock-hint {
  display: flex;
  align-items: flex-start;
  gap: 5px;
  margin-top: auto;
  padding: 6px 8px;
  border-radius: 7px;
  background: #f0f7ff;
  color: #1e3a8a;
  font-size: 9.5px;
  line-height: 1.5;
}

/* ── 浮层编辑器 ───────────────────────────────────────────────────── */
.mcp-float-editor {
  position: absolute;
  right: 18px;
  z-index: 30;
  width: 400px;
  padding: 12px;
  border: 1px solid #dbe3ee;
  border-radius: 12px;
  background: #fff;
  box-shadow: 0 18px 50px rgba(15, 23, 42, 0.2);
}

.mcp-float-editor-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
  font-size: 12px;
  color: #0f172a;
}

.mcp-float-editor-head span {
  font-size: 10.5px;
  color: #94a3b8;
}

.mcp-float-editor-close {
  margin-left: auto;
  border: none;
  background: transparent;
  color: #94a3b8;
  cursor: pointer;
}

.mcp-float-editor-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 8px;
}

.mcp-float-editor-hint {
  margin-right: auto;
  font-size: 10px;
  color: #b45309;
}

/* ── 加载 ─────────────────────────────────────────────────────────── */
.mcp-loading {
  position: absolute;
  inset: 0;
  z-index: 40;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  background: rgba(248, 250, 252, 0.86);
  backdrop-filter: blur(2px);
  color: #475569;
}

.mcp-loading strong {
  font-size: 13px;
}

.mcp-loading p {
  margin: 0;
  font-size: 11px;
  color: #94a3b8;
}

@media (max-width: 1500px) {
  .mcp-head-search {
    width: 238px;
  }

  .mcp-head-metrics {
    gap: 10px;
  }

  .mcp-toolbar .mcp-legend {
    display: none;
  }

  .mcp-dock-title {
    max-width: 30%;
  }

  .mcp-modebar-meta {
    display: none;
  }
}

@media (max-width: 1280px) {
  .mcp-head-search {
    width: 190px;
  }

  .mcp-metric span {
    display: none;
  }

  .mcp-ghost-btn {
    padding: 4px 7px;
  }
}
</style>




