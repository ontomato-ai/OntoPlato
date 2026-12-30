<template>
  <Teleport to="body">
    <div v-if="open || pageMode" class="v3-overlay" :class="{ 'is-page': pageMode }" @click.self="!pageMode && handleClose()">
      <div class="v3-dialog" :class="{ 'is-page': pageMode }" role="dialog" aria-modal="true" aria-label="手动建模画布">
        <!-- ── 顶部 ─────────────────────────────────────────────── -->
        <header class="v3-head">
          <div class="v3-head-title">
            <span class="v3-mark"><ApartmentOutlined /></span>
            <div class="v3-head-copy">
              <div class="v3-head-line">
                <strong>手动建模画布</strong>
                <span class="v3-proto">{{ pageMode ? '页面版 · 交互验证' : '原型 v3 · 不写回本体' }}</span>
                <span v-if="demoMode" class="v3-demo" :title="demoReason">演示数据</span>
              </div>
              <p>左边是数据来源（表 / 字段 / 样例），右边是本体（对象 / 属性），中间是映射。点一张表，左右和面板一起切到这张表。</p>
            </div>
          </div>

          <div class="v3-search">
            <a-input
              ref="searchInputRef"
              v-model:value="searchText"
              size="small"
              allow-clear
              placeholder="搜表 / 字段 / 对象 / 属性"
              title="回车定位第一个匹配项"
              @pressEnter="focusSearchMatch"
            >
              <template #prefix><SearchOutlined /></template>
            </a-input>
          </div>

          <div class="v3-metrics">
            <div class="v3-metric"><b>{{ summary.mappedFieldCount }}</b><span>/ {{ summary.fieldCount }} 字段已映射</span></div>
            <div class="v3-metric"><b>{{ confirmedTableKeys.length }}</b><span>/ {{ mappedTables.length || summary.tableCount }} 表已确认</span></div>
            <div class="v3-metric"><b>{{ confirmedObjectKeys.length }}</b><span>/ {{ summary.objectCount }} 对象已确认</span></div>
          </div>

          <button
            type="button"
            class="v3-icon-btn"
            :title="inspectorOpen ? '收起对照面板' : '展开对照面板'"
            @click="toggleInspector"
          >
            <LayoutOutlined />
          </button>
          <button type="button" class="v3-icon-btn" :title="pageMode ? '返回工作台' : '关闭（Esc）'" @click="handleClose">
            <CloseOutlined />
          </button>
        </header>

        <!-- ── 工具栏 ───────────────────────────────────────────── -->
        <div class="v3-toolbar">
          <div class="v3-scope">
            <button
              type="button"
              class="v3-scope-btn"
              :class="{ 'is-active': viewScope === 'mapped' }"
              @click="viewScope = 'mapped'"
            >只看已映射 <em>{{ mappedTables.length }}</em></button>
            <button
              type="button"
              class="v3-scope-btn"
              :class="{ 'is-active': viewScope === 'all' }"
              @click="viewScope = 'all'"
            >全部表 <em>{{ tables.length }}</em></button>
          </div>

          <div class="v3-view-toggle">
            <button type="button" :class="{ 'is-active': viewMode === 'canvas' }" @click="viewMode = 'canvas'">画布</button>
            <button type="button" :class="{ 'is-active': viewMode === 'tree' }" @click="viewMode = 'tree'">树</button>
          </div>

          <span v-if="demoMode" class="v3-toolbar-note" :title="demoReason">{{ demoReason || '演示数据' }}</span>
          <span v-if="sampleStatus.loading" class="v3-sample-status">
            <LoadingOutlined /> 样例后台加载 {{ sampleStatus.done }}/{{ sampleStatus.total || '…' }}
          </span>

          <span class="v3-search-hint" v-if="searchLower">
            <SearchOutlined /> “{{ searchText }}” 命中 {{ searchMatchCount }} 张表 / {{ searchObjectMatchCount }} 个对象
          </span>

          <div class="v3-toolbar-spacer" />

          <div class="v3-legend">
            <span><i class="v3-dot is-mapped" />已映射</span>
            <span><i class="v3-dot is-unmapped" />未映射</span>
            <span><i class="v3-dot is-ignored" />已忽略</span>
          </div>

          <button v-if="unmappedTables.length" type="button" class="v3-btn" @click="focusUnmapped">
            <InfoCircleOutlined /> 未映射表 {{ unmappedTables.length }}
          </button>
          <button type="button" class="v3-btn" @click="fitCanvas"><CompressOutlined /> 适应画布</button>
          <button type="button" class="v3-btn" @click="resetLayout"><ReloadOutlined /> 重排布局</button>
          <button type="button" class="v3-btn" @click="startTableReview"><AimOutlined /> 从头逐表确认</button>
          <button type="button" class="v3-btn" :disabled="walkthroughStarting" @click="startWalkthrough('source')">
            <ApartmentOutlined /> {{ walkthrough ? '刷新本批' : '逐批建模' }}
          </button>
          <button v-if="!walkthrough" type="button" class="v3-btn" :disabled="walkthroughStarting" @click="startWalkthrough('relation')">
            <LinkOutlined /> 关系候选
          </button>
          <button v-if="!walkthrough" type="button" class="v3-btn" :disabled="walkthroughStarting" @click="startWalkthrough('object')">
            <ApartmentOutlined /> 对象候选
          </button>
          <button v-if="!walkthrough" type="button" class="v3-btn" :disabled="walkthroughStarting" @click="startWalkthrough('field_mapping')">
            <TableOutlined /> 字段处置
          </button>
          <button type="button" class="v3-btn" :disabled="!hasLocalEdits" @click="resetLocalEdits(true)">
            <UndoOutlined /> 重置本页改动
          </button>
        </div>

        <div v-if="walkthrough" class="v3-walkthrough-bar">
          <span class="v3-walkthrough-kicker"><AimOutlined /> 逐批建模 · {{ walkthrough.dimension === 'relation' ? '关系' : (walkthrough.dimension === 'object' ? '对象' : (walkthrough.dimension === 'field_mapping' ? '字段' : '数据来源')) }}</span>
          <strong>第 {{ walkthrough.current_batch_no }} / {{ walkthrough.batches?.length || 0 }} 批</strong>
          <span class="v3-walkthrough-title">{{ walkthrough.current_batch?.title || '等待批次' }}</span>
          <span class="v3-walkthrough-progress">
            待确认 {{ walkthrough.current_batch?.summary?.pending || 0 }} · 已接受 {{ walkthrough.current_batch?.summary?.accepted || 0 }} ·
            已落库 {{ walkthrough.current_batch?.summary?.applied || 0 }} · 已拒绝 {{ walkthrough.current_batch?.summary?.rejected || 0 }}
          </span>
          <div class="v3-toolbar-spacer" />
          <button type="button" class="v3-btn" @click="openBatchAi"><RobotOutlined /> AI 解释本批</button>
          <button type="button" class="v3-btn is-primary" :disabled="walkthroughBusy || walkthrough.current_batch?.status === 'completed' || ((walkthrough.current_batch?.summary?.pending || 0) + (walkthrough.current_batch?.summary?.deferred || 0) > 0)" :title="(walkthrough.current_batch?.summary?.pending || 0) + (walkthrough.current_batch?.summary?.deferred || 0) ? '先接受/拒绝本批全部项，延后项也需处理' : '提交本批已接受项'" @click="commitWalkthroughBatch">
            <CheckOutlined /> 确认本批
          </button>
          <button type="button" class="v3-btn" :disabled="walkthroughBusy || walkthrough.current_batch?.status !== 'completed'" @click="advanceWalkthroughBatch">
            下一批 <ArrowRightOutlined />
          </button>
          <button type="button" class="v3-btn" :disabled="walkthroughBusy" @click="closeWalkthrough">
            结束
          </button>
        </div>

        <!-- ── 画布 + 对照面板 ───────────────────────────────────── -->
        <div v-if="viewMode === 'canvas'" class="v3-body">
          <section class="v3-canvas-pane">
            <div class="v3-canvas-head">
              <div class="v3-zone-legend">
                <span class="v3-zone-pill is-left"><DatabaseOutlined /> 数据来源</span>
                <span class="v3-zone-pill is-mid"><NodeIndexOutlined /> 映射</span>
                <span class="v3-zone-pill is-right"><ApartmentOutlined /> 本体对象</span>
              </div>
              <span class="v3-canvas-hint">滚轮缩放 · 拖空白平移 · 拖表头 / 对象头移动 · 点映射条定位</span>
              <span class="v3-canvas-counts">{{ tables.length }} 表 · {{ classes.length }} 对象 · {{ summary.attributeCount }} 属性</span>
            </div>

            <div
              ref="viewportRef"
              class="v3-viewport"
              @mousedown="startPan"
              @wheel.prevent="onWheel"
            >
              <div class="v3-world" :style="worldStyle">
                <!-- 三个分区标题 -->
                <div class="v3-zone-label is-left" :style="{ left: `${TABLE_X}px`, top: '18px' }">
                  数据来源 · 表 / 字段 / 样例
                </div>
                <div class="v3-zone-label is-mid" :style="{ left: `${SEAM_X + 8}px`, top: '18px' }">
                  映射关系
                </div>
                <div class="v3-zone-label is-right" :style="{ left: `${OBJECT_X}px`, top: '18px' }">
                  本体对象 · 属性节点
                </div>

                <!-- 业务域底框 -->
                <div
                  v-for="frame in domainFrames"
                  :key="frame.key"
                  class="v3-domain-frame"
                  :style="domainFrameStyle(frame)"
                >
                  <div class="v3-domain-label">
                    <i :style="{ background: frame.color }" />
                    <strong>{{ frame.name }}</strong>
                    <span>{{ frame.classes.length }} 个对象</span>
                  </div>
                </div>

                <!-- 表 → 对象 主映射线（短，集中在中缝） -->
                <svg class="v3-links" :width="worldSize.width" :height="worldSize.height" aria-hidden="true">
                  <g v-for="link in mappingLinks" :key="link.key">
                    <path :d="link.d" :class="{ 'is-strong': link.strong }" />
                  </g>
                </svg>

                <!-- 中缝映射条 -->
                <button
                  v-for="chip in mappingChips"
                  :key="chip.key"
                  type="button"
                  class="v3-map-chip"
                  :class="{
                    'is-selected': chip.selected,
                    'is-unmapped': chip.unmapped,
                    'is-empty': chip.objectOnly,
                    'is-dim': chip.dim,
                  }"
                  :style="{ left: `${chip.x}px`, top: `${chip.y}px`, width: `${chip.width}px`, height: `${chip.height}px` }"
                  :title="chip.title"
                  @mousedown.stop
                  @click.stop="selectMappingChip(chip)"
                >
                  <span class="v3-map-chip-main">{{ chip.label }}</span>
                  <span class="v3-map-chip-target">{{ chip.target }}</span>
                  <span v-if="chip.more" class="v3-map-chip-more">{{ chip.more }}</span>
                </button>

                <!-- 左：表卡 -->
                <article
                  v-for="node in tableNodes"
                  :key="node.key"
                  class="v3-table-card"
                  :class="{
                    'is-detail': node.detail,
                    'is-summary': !node.detail,
                    'is-selected': selectedTableKey === node.key,
                    'is-confirmed': isTableConfirmed(node.key),
                    'is-dim': node.dim,
                    'is-walkthrough-current': isTableInWalkthroughBatch(node.table),
                  }"
                  :style="nodeStyle(node)"
                  :ref="el => setTableEl(node.key, el)"
                  @click.stop="selectTable(node.table)"
                >
                  <header
                    class="v3-card-head"
                    title="拖动表头移动；点表选中；双击逐表确认"
                    @mousedown="startNodeDrag('table', node, $event, () => selectTable(node.table))"
                    @click.stop
                    @dblclick.stop="startTableReviewAt(node.table)"
                  >
                    <div class="v3-card-head-main">
                      <div class="v3-card-title">
                        <span class="v3-card-name">{{ node.table.tableName }}</span>
                        <span v-if="node.table.alias" class="v3-card-alias">{{ node.table.alias }}</span>
                        <span v-if="isTableConfirmed(node.key)" class="v3-confirmed"><CheckCircleFilled /> 已确认</span>
                      </div>
                      <div class="v3-card-meta">
                        <span v-if="node.table.datasourceName" class="v3-source-chip"><DatabaseOutlined /> {{ node.table.datasourceName }}</span>
                        <span>{{ node.table.fieldCount }} 字段</span>
                        <em>·</em>
                        <span class="is-mapped">{{ node.table.mappedFieldCount }} 已映射</span>
                        <span v-if="node.table.ignoredFieldCount" class="is-ignored">{{ node.table.ignoredFieldCount }} 忽略</span>
                        <span v-if="node.table.unmappedFieldCount" class="is-unmapped">{{ node.table.unmappedFieldCount }} 未映射</span>
                      </div>
                      <div class="v3-card-targets">
                        <span v-for="alias in node.table.targetClassAliases.slice(0, 2)" :key="alias" class="v3-target-chip">→ {{ alias }}</span>
                        <span v-if="node.table.targetClassAliases.length > 2" class="v3-more">+{{ node.table.targetClassAliases.length - 2 }}</span>
                        <span v-if="!node.table.targetClassAliases.length" class="v3-target-none">未映射对象</span>
                      </div>
                    </div>
                    <div class="v3-card-actions">
                      <button
                        type="button"
                        class="v3-mini-btn"
                        :title="node.detail ? '看完整样例' : '看样例与映射'"
                        @mousedown.stop
                        @click.stop="openSampleFor(node.table)"
                      ><EyeOutlined /></button>
                      <button
                        type="button"
                        class="v3-mini-btn is-primary"
                        title="逐表确认"
                        @mousedown.stop
                        @click.stop="startTableReviewAt(node.table)"
                      ><AimOutlined /></button>
                    </div>
                  </header>

                  <div v-if="!node.detail" class="v3-summary-fields">
                    <div
                      v-for="field in node.table.fields.slice(0, 3)"
                      :key="field.key"
                      class="v3-summary-field"
                      @mousedown.stop
                      @click.stop="selectField(node.table, field)"
                    >
                      <span class="v3-field-dot" :class="`is-${field.status}`" />
                      <span class="v3-field-name">{{ field.name }}</span>
                      <span class="v3-field-sample">
                        <span v-if="field.sampleValues.length" class="v3-sample-chip">{{ field.sampleValues[0] }}</span>
                        <span v-else class="v3-empty">—</span>
                      </span>
                      <span class="v3-field-target" :class="`is-${field.status}`">
                        <template v-if="field.status === 'mapped' && field.mappings[0]">
                          {{ field.mappings[0].classAlias }}.{{ field.mappings[0].attributeAlias }}
                        </template>
                        <template v-else-if="field.status === 'ignored'">忽略</template>
                        <template v-else>未映射</template>
                      </span>
                    </div>
                    <div class="v3-summary-more">
                      {{ node.table.fields.length > 3 ? `还有 ${node.table.fields.length - 3} 个字段 · 点表展开` : '点表展开全部字段' }}
                    </div>
                  </div>

                  <template v-else>
                    <div class="v3-field-list">
                      <div
                        v-for="field in displayedFields(node.table)"
                        :key="field.key"
                        class="v3-field-row"
                        :class="fieldRowClass(node.table, field)"
                        :ref="el => setFieldEl(field.key, el)"
                        @mousedown.stop
                        @click.stop="selectField(node.table, field)"
                        @mouseenter="hoveredFieldKey = field.key"
                        @mouseleave="hoveredFieldKey = ''"
                      >
                        <span class="v3-field-dot" :class="`is-${field.status}`" />
                        <span class="v3-field-name" :title="field.name">{{ field.name }}</span>
                        <span class="v3-field-type">{{ field.type }}</span>
                        <span class="v3-field-sample">
                          <span v-if="field.sampleValues.length" class="v3-sample-chip" :title="field.sampleValues.join(' / ')">
                            {{ field.sampleValues[0] }}
                          </span>
                          <span v-else-if="!node.table.sampleLoaded" class="v3-empty">样例待加载</span>
                          <span v-else class="v3-empty">暂无样例</span>
                        </span>
                        <span class="v3-field-target" :class="`is-${field.status}`">
                          <template v-if="field.status === 'mapped' && field.mappings[0]">
                            {{ field.mappings[0].classAlias }}.{{ field.mappings[0].attributeAlias }}
                          </template>
                          <template v-else-if="field.status === 'ignored'">已忽略</template>
                          <template v-else>未映射</template>
                        </span>
                      </div>

                      <button
                        v-if="node.table.fields.length > displayedFields(node.table).length"
                        type="button"
                        class="v3-more-fields"
                        @mousedown.stop
                        @click.stop="openInspectorMapping"
                      >
                        还有 {{ node.table.fields.length - displayedFields(node.table).length }} 个字段 · 面板查看
                        <ArrowRightOutlined />
                      </button>
                    </div>

                    <div class="v3-inline-sample" @mousedown.stop @click.stop>
                      <div class="v3-inline-sample-head">
                        <span><TableOutlined /> 样例数据</span>
                        <span v-if="node.table.sampleLoaded">{{ node.table.sampleRows.length }} 行</span>
                        <span v-else>加载中…</span>
                        <button type="button" class="v3-link-btn" @click="openSampleFor(node.table, true)">
                          看全部 <ArrowRightOutlined />
                        </button>
                      </div>
                      <div v-if="node.table.sampleRows.length" class="v3-inline-sample-scroll">
                        <table class="v3-mini-table">
                          <thead>
                            <tr>
                              <th
                                v-for="column in node.table.sampleColumns.slice(0, 12)"
                                :key="column"
                                :class="{ 'is-mapped-col': Boolean(columnTarget(node.table, column)) }"
                              >
                                <span class="v3-th-name">{{ column }}</span>
                                <span v-if="columnTarget(node.table, column)" class="v3-th-target">
                                  {{ columnTarget(node.table, column) }}
                                </span>
                              </th>
                            </tr>
                          </thead>
                          <tbody>
                            <tr v-for="(row, index) in node.table.sampleRows.slice(0, 2)" :key="index">
                              <td
                                v-for="column in node.table.sampleColumns.slice(0, 12)"
                                :key="column"
                                :class="{ 'is-mapped-col': Boolean(columnTarget(node.table, column)) }"
                              >{{ formatSampleCell(row[column]) }}</td>
                            </tr>
                          </tbody>
                        </table>
                      </div>
                      <div v-else class="v3-inline-sample-empty">
                        {{ node.table.sampleLoaded ? '该表暂无可读样例' : '正在读取样例…' }}
                      </div>
                    </div>
                  </template>
                </article>

                <!-- 右：对象卡 -->
                <article
                  v-for="node in objectNodes"
                  :key="node.className"
                  class="v3-object-card"
                  :class="{
                    'is-detail': node.detail,
                    'is-summary': !node.detail,
                    'is-selected': selectedObjectKey === node.className,
                    'is-confirmed': isObjectConfirmed(node.className),
                    'is-dim': node.dim,
                    'is-walkthrough-current': isTableInWalkthroughBatch(node.table),
                  }"
                  :style="nodeStyle(node)"
                  :ref="el => setObjectEl(node.className, el)"
                  @click.stop="selectObject(node.cls)"
                >
                  <header
                    class="v3-card-head"
                    title="拖动对象头移动；点对象选中；双击逐对象确认"
                    @mousedown="startNodeDrag('object', node, $event, () => selectObject(node.cls))"
                    @click.stop
                    @dblclick.stop="startObjectReviewAt(node.cls)"
                  >
                    <div class="v3-card-head-main">
                      <div class="v3-card-title">
                        <i class="v3-domain-dot" :style="{ background: node.cls.domainColor }" />
                        <span class="v3-object-name">{{ node.cls.alias }}</span>
                        <code>{{ node.cls.className }}</code>
                        <span v-if="isObjectConfirmed(node.className)" class="v3-confirmed"><CheckCircleFilled /> 已确认</span>
                      </div>
                      <div class="v3-card-meta">
                        <span>{{ node.cls.mappedAttributeCount }}/{{ node.cls.attributes.length }} 属性已有来源</span>
                        <em>·</em>
                        <span>来源表 {{ node.cls.sourceTableCount }}</span>
                        <em>·</em>
                        <span>{{ node.cls.relations.length }} 关系</span>
                      </div>
                    </div>
                    <div class="v3-card-actions">
                      <span class="v3-coverage" :class="{ 'is-complete': node.cls.mappedAttributeCount === node.cls.attributes.length }">
                        {{ Math.round((node.cls.mappedAttributeCount / Math.max(node.cls.attributes.length, 1)) * 100) }}%
                      </span>
                      <button
                        type="button"
                        class="v3-mini-btn is-primary"
                        title="逐对象确认"
                        @mousedown.stop
                        @click.stop="startObjectReviewAt(node.cls)"
                      ><AimOutlined /></button>
                    </div>
                  </header>

                  <p class="v3-object-desc" :title="node.cls.description">{{ node.cls.description || '暂无对象定义' }}</p>

                  <div class="v3-attr-grid" :class="{ 'is-summary-grid': !node.detail }">
                    <button
                      v-for="attribute in (node.detail ? node.cls.attributes : node.cls.attributes.slice(0, 8))"
                      :key="attribute.key"
                      type="button"
                      class="v3-attr-node"
                      :class="attrNodeClass(attribute)"
                      :ref="el => setAttrEl(attribute.key, el)"
                      :title="attributeTitle(attribute)"
                      @mousedown.stop
                      @click.stop="selectAttribute(node.cls, attribute)"
                      @mouseenter="hoveredAttributeKey = attribute.key"
                      @mouseleave="hoveredAttributeKey = ''"
                    >
                      <span class="v3-attr-label">{{ attribute.alias }}</span>
                      <span v-if="attribute.isPrimaryKey" class="v3-attr-tag is-pk">PK</span>
                      <span v-else-if="attribute.mappingType === 'identity'" class="v3-attr-tag is-id">ID</span>
                    </button>
                    <span v-if="!node.detail && node.cls.attributes.length > 8" class="v3-attr-more">
                      +{{ node.cls.attributes.length - 8 }}
                    </span>
                  </div>

                  <footer class="v3-object-foot">
                    <span class="v3-object-sources" :title="node.cls.sourceTables.join('、')">
                      <LinkOutlined />
                      <template v-if="node.cls.sourceTables.length">
                        {{ node.cls.sourceTables.slice(0, 3).join('、') }}<em v-if="node.cls.sourceTables.length > 3">+{{ node.cls.sourceTables.length - 3 }}</em>
                      </template>
                      <template v-else>无来源表</template>
                    </span>
                    <span v-if="node.cls.relations.length" class="v3-object-relations">
                      关系：<em v-for="relation in node.cls.relations.slice(0, 2)" :key="relation.key">{{ relation.name }}（{{ relation.otherAlias }}）</em>
                      <em v-if="node.cls.relations.length > 2">+{{ node.cls.relations.length - 2 }}</em>
                    </span>
                  </footer>
                </article>

                <!-- 未映射表区 -->
                <template v-if="viewScope === 'all' && unmappedNodes.length">
                  <div class="v3-unmapped-head" :style="{ left: `${TABLE_X}px`, top: `${unmappedHeadY}px` }">
                    <strong>未映射表 {{ unmappedTables.length }} 张</strong>
                    <span>还没建立对象；点表看字段和样例，再决定新建对象 / 忽略</span>
                  </div>
                  <article
                    v-for="node in unmappedNodes"
                    :key="node.key"
                    class="v3-table-card"
                    :class="{
                      'is-detail': node.detail,
                      'is-summary': !node.detail,
                      'is-selected': selectedTableKey === node.key,
                      'is-dim': node.dim,
                    'is-walkthrough-current': isTableInWalkthroughBatch(node.table),
                    }"
                    :style="nodeStyle(node)"
                    :ref="el => setTableEl(node.key, el)"
                    @click.stop="selectTable(node.table)"
                  >
                    <header
                      class="v3-card-head"
                      @mousedown="startNodeDrag('table', node, $event, () => selectTable(node.table))"
                      @click.stop
                    >
                      <div class="v3-card-head-main">
                        <div class="v3-card-title">
                          <span class="v3-card-name">{{ node.table.tableName }}</span>
                          <span v-if="node.table.alias" class="v3-card-alias">{{ node.table.alias }}</span>
                        </div>
                        <div class="v3-card-meta">
                          <span>{{ node.table.fieldCount }} 字段</span>
                          <em>·</em>
                          <span class="is-unmapped">未映射对象</span>
                        </div>
                      </div>
                      <div class="v3-card-actions">
                        <button type="button" class="v3-mini-btn" @mousedown.stop @click.stop="openSampleFor(node.table)">
                          <EyeOutlined />
                        </button>
                      </div>
                    </header>

                    <div v-if="!node.detail" class="v3-summary-fields">
                      <div
                        v-for="field in node.table.fields.slice(0, 3)"
                        :key="field.key"
                        class="v3-summary-field"
                        @mousedown.stop
                        @click.stop="selectField(node.table, field)"
                      >
                        <span class="v3-field-dot" :class="`is-${field.status}`" />
                        <span class="v3-field-name">{{ field.name }}</span>
                        <span class="v3-field-sample">
                          <span v-if="field.sampleValues.length" class="v3-sample-chip">{{ field.sampleValues[0] }}</span>
                          <span v-else class="v3-empty">—</span>
                        </span>
                        <span class="v3-field-target" :class="`is-${field.status}`">{{ field.status === 'ignored' ? '已忽略' : '未映射' }}</span>
                      </div>
                      <div class="v3-summary-more">
                        {{ node.table.fields.length > 3 ? `还有 ${node.table.fields.length - 3} 个字段 · 点表展开` : '点表展开全部字段' }}
                      </div>
                    </div>

                    <template v-if="node.detail">
                      <div class="v3-field-list">
                        <div
                          v-for="field in displayedFields(node.table)"
                          :key="field.key"
                          class="v3-field-row"
                          :class="fieldRowClass(node.table, field)"
                          :ref="el => setFieldEl(field.key, el)"
                          @mousedown.stop
                          @click.stop="selectField(node.table, field)"
                        >
                          <span class="v3-field-dot" :class="`is-${field.status}`" />
                          <span class="v3-field-name">{{ field.name }}</span>
                          <span class="v3-field-type">{{ field.type }}</span>
                          <span class="v3-field-sample">
                            <span v-if="field.sampleValues.length" class="v3-sample-chip">{{ field.sampleValues[0] }}</span>
                            <span v-else class="v3-empty">样例待加载</span>
                          </span>
                          <span class="v3-field-target" :class="`is-${field.status}`">{{ field.status === 'ignored' ? '已忽略' : '未映射' }}</span>
                        </div>
                      </div>

                      <div class="v3-inline-sample" @mousedown.stop @click.stop>
                        <div class="v3-inline-sample-head">
                          <span><TableOutlined /> 样例数据</span>
                          <span v-if="node.table.sampleLoaded">{{ node.table.sampleRows.length }} 行</span>
                          <span v-else>加载中…</span>
                          <button type="button" class="v3-link-btn" @click="openSampleFor(node.table, true)">
                            看全部 <ArrowRightOutlined />
                          </button>
                        </div>
                        <div v-if="node.table.sampleRows.length" class="v3-inline-sample-scroll">
                          <table class="v3-mini-table">
                            <thead>
                              <tr>
                                <th
                                  v-for="column in node.table.sampleColumns.slice(0, 12)"
                                  :key="column"
                                >
                                  <span class="v3-th-name">{{ column }}</span>
                                </th>
                              </tr>
                            </thead>
                            <tbody>
                              <tr v-for="(row, index) in node.table.sampleRows.slice(0, 2)" :key="index">
                                <td v-for="column in node.table.sampleColumns.slice(0, 12)" :key="column">
                                  {{ formatSampleCell(row[column]) }}
                                </td>
                              </tr>
                            </tbody>
                          </table>
                        </div>
                        <div v-else class="v3-inline-sample-empty">
                          {{ node.table.sampleLoaded ? '该表暂无可读样例' : '正在读取样例…' }}
                        </div>
                      </div>

                      <div class="v3-unmapped-hint">
                        这张表还没有对象。可以选中字段后新建对象 / 忽略，或先在面板里确认这张表是否属于建模范围。
                      </div>
                    </template>
                  </article>
                  <button
                    v-if="hiddenUnmappedCount"
                    type="button"
                    class="v3-show-more"
                    :style="{ left: `${TABLE_X}px`, top: `${unmappedMoreY}px` }"
                    @click="showAllUnmapped = true"
                  >还有 {{ hiddenUnmappedCount }} 张未映射表 · 显示全部</button>
                </template>
              </div>

              <div v-if="!tableNodes.length && !objectNodes.length" class="v3-canvas-empty">
                <a-empty :image="simpleImage" description="没有可展示的数据" />
              </div>

              <div class="v3-hud" @mousedown.stop>
                <button type="button" title="缩小" @click="zoomBy(0.88)">−</button>
                <span>{{ Math.round(view.zoom * 100) }}%</span>
                <button type="button" title="放大" @click="zoomBy(1.14)">＋</button>
                <button type="button" title="适应画布" @click="fitCanvas"><CompressOutlined /></button>
              </div>

              <!-- 选中字段 → 属性 的连线（屏幕坐标，叠在 viewport 上） -->
              <svg class="v3-field-links" aria-hidden="true">
                <path v-for="link in fieldLinks" :key="link.key" :d="link.d" />
              </svg>
            </div>
          </section>

          <!-- ── 右侧固定对照面板 ─────────────────────────────── -->
          <aside v-if="inspectorOpen" class="v3-inspector">
            <header class="v3-insp-head">
              <div class="v3-insp-title">
                <span class="v3-insp-kicker">对照</span>
                <strong>{{ inspectorTitle }}</strong>
                <span>{{ inspectorSubtitle }}</span>
              </div>
              <button type="button" class="v3-icon-btn" title="收起面板" @click="inspectorOpen = false">
                <DoubleRightOutlined />
              </button>
            </header>

            <div v-if="reviewMode" class="v3-review">
              <div class="v3-review-main">
                <span class="v3-review-kicker">{{ reviewMode === 'table' ? '逐表确认' : '逐对象确认' }}</span>
                <strong>{{ reviewCurrentLabel }}</strong>
                <span class="v3-review-progress">{{ reviewIndex + 1 }} / {{ reviewKeys.length }}</span>
              </div>
              <div class="v3-review-track"><i :style="{ width: `${reviewPercent}%` }" /></div>
              <div class="v3-review-actions">
                <a-button size="small" :disabled="reviewIndex <= 0" @click="reviewPrev">上一个</a-button>
                <a-button size="small" :disabled="reviewIndex >= reviewKeys.length - 1" @click="reviewNext">下一个</a-button>
                <a-button size="small" type="primary" @click="reviewConfirm">
                  <CheckOutlined /> {{ reviewMode === 'table' ? '确认这张表' : '确认这个对象' }}
                </a-button>
              </div>
            </div>

            <nav class="v3-tabs">
              <button
                v-for="tab in inspectorTabs"
                :key="tab.key"
                type="button"
                class="v3-tab"
                :class="{ 'is-active': inspectorTab === tab.key }"
                @click="inspectorTab = tab.key"
              >{{ tab.label }}<em v-if="tab.count">{{ tab.count }}</em></button>
            </nav>

            <div class="v3-insp-body">
              <!-- 字段映射 -->
              <template v-if="inspectorTab === 'mapping'">
                <template v-if="selectedTableContext">
                  <div class="v3-insp-summary">
                    <div class="v3-insp-table-name">
                      {{ selectedTableContext.table.tableName }}
                      <span v-if="selectedTableContext.table.alias">{{ selectedTableContext.table.alias }}</span>
                    </div>
                    <div class="v3-insp-summary-meta">
                      {{ selectedTableContext.table.fieldCount }} 字段 · {{ selectedTableContext.table.mappedFieldCount }} 已映射 ·
                      {{ selectedTableContext.table.ignoredFieldCount }} 忽略 · {{ selectedTableContext.table.unmappedFieldCount }} 未映射
                    </div>
                  </div>

                  <div class="v3-map-list">
                    <button
                      v-for="field in selectedTableContext.table.fields"
                      :key="field.key"
                      type="button"
                      class="v3-map-row"
                      :class="{ 'is-selected': selectedFieldKey === field.key, 'is-ignored': field.status === 'ignored' }"
                      @click="selectField(selectedTableContext.table, field)"
                    >
                      <span class="v3-map-row-top">
                        <span class="v3-field-name">{{ field.name }}</span>
                        <span class="v3-field-type">{{ field.type }}</span>
                        <span class="v3-map-status" :class="`is-${field.status}`">
                          <i />{{ field.status === 'mapped' ? '已映射' : (field.status === 'ignored' ? '已忽略' : '未映射') }}
                        </span>
                      </span>
                      <span class="v3-map-row-bottom">
                        <span class="v3-map-sample">
                          <span v-if="field.sampleValues.length" class="v3-sample-chip" :title="field.sampleValues.join(' / ')">
                            {{ field.sampleValues[0] }}
                          </span>
                          <span v-else class="v3-empty">{{ selectedTableContext.table.sampleLoaded ? '暂无样例' : '样例待加载' }}</span>
                        </span>
                        <span class="v3-map-arrow"><ArrowRightOutlined /></span>
                        <span class="v3-map-tgt" :class="`is-${field.status}`">
                          <template v-if="field.status === 'mapped' && field.mappings[0]">
                            {{ field.mappings[0].classAlias }}.{{ field.mappings[0].attributeAlias }}
                          </template>
                          <template v-else-if="field.status === 'ignored'">已忽略</template>
                          <template v-else>未映射</template>
                        </span>
                      </span>
                    </button>
                  </div>

                  <div v-if="selectedFieldContext" class="v3-field-actions">
                    <div class="v3-field-actions-head">
                      <strong>{{ selectedFieldContext.field.name }}</strong>
                      <span>{{ selectedFieldContext.field.type }}</span>
                      <span class="v3-field-actions-samples">
                        样例：{{ selectedFieldContext.field.sampleValues.slice(0, 3).join(' / ') || '暂无' }}
                      </span>
                    </div>
                    <div class="v3-field-actions-row">
                      <span class="v3-action-label">映射到</span>
                      <a-cascader
                        v-model:value="draftTarget"
                        :options="targetOptions"
                        size="small"
                        allow-clear
                        show-search
                        placeholder="选择 对象.属性"
                        class="v3-cascader"
                        @change="applyTarget"
                      />
                      <a-button size="small" @click="ignoreSelectedField">忽略字段</a-button>
                      <a-button v-if="hasOverride(selectedFieldContext.field)" size="small" @click="revertSelectedField">还原</a-button>
                      <a-button size="small" type="primary" @click="confirmSelectedField">确认映射</a-button>
                    </div>
                  </div>
                  <div v-else class="v3-insp-hint">
                    <InfoCircleOutlined /> 点一行字段看样例、改映射；点右侧对象属性可以反向定位来源字段。
                  </div>
                </template>

                <template v-else-if="selectedObjectContext">
                  <div class="v3-insp-summary">
                    <div class="v3-insp-table-name">
                      {{ selectedObjectContext.cls.alias }} <code>{{ selectedObjectContext.cls.className }}</code>
                    </div>
                    <div class="v3-insp-summary-meta">
                      {{ selectedObjectContext.cls.mappedAttributeCount }}/{{ selectedObjectContext.cls.attributes.length }} 属性 · 来源表
                      {{ selectedObjectContext.cls.sourceTableCount }} · 关系 {{ selectedObjectContext.cls.relations.length }}
                    </div>
                  </div>
                  <div class="v3-map-list">
                    <button
                      v-for="attribute in selectedObjectContext.cls.attributes"
                      :key="attribute.key"
                      type="button"
                      class="v3-map-row is-attribute"
                      :class="{ 'is-selected': selectedAttributeKey === attribute.key }"
                      @click="selectAttribute(selectedObjectContext.cls, attribute)"
                    >
                      <span class="v3-map-row-top">
                        <span class="v3-field-name">{{ attribute.alias }}</span>
                        <span class="v3-field-type">{{ attribute.name }} · {{ attribute.type }}</span>
                        <span class="v3-map-status" :class="{ 'is-unmapped': !attribute.mapped }">
                          <i />{{ attribute.mapped ? '已映射' : '未映射' }}
                        </span>
                      </span>
                      <span class="v3-map-row-bottom">
                        <span class="v3-map-tgt" :class="{ 'is-unmapped': !attribute.mapped }">
                          {{ attribute.mapped ? `${attribute.sources.length} 个来源字段` : '无来源字段' }}
                        </span>
                        <span class="v3-map-sample">
                          {{ attribute.sources.slice(0, 2).map(source => `${source.tableName}.${source.fieldName}`).join('、') || '还没有来源' }}
                        </span>
                      </span>
                    </button>
                  </div>
                  <div v-if="selectedAttributeContext" class="v3-field-actions">
                    <div class="v3-field-actions-head">
                      <strong>{{ selectedAttributeContext.attribute.alias }}</strong>
                      <span class="v3-field-actions-samples">
                        来源：{{ selectedAttributeContext.attribute.sources.slice(0, 3).map(source => `${source.tableName}.${source.fieldName}`).join('、') || '暂无' }}
                      </span>
                      <a-button size="small" @click="startEditAttribute(selectedAttributeContext.attribute)">
                        <EditOutlined /> 编辑描述
                      </a-button>
                    </div>
                  </div>
                </template>

                <div v-else class="v3-insp-empty">
                  <a-empty :image="simpleImage" description="点画布上的表开始对照" />
                </div>
              </template>

              <!-- 逐批建模：本批确认 -->
              <template v-else-if="inspectorTab === 'walkthrough'">
                <template v-if="walkthrough">
                  <div class="v3-insp-summary">
                    <div class="v3-insp-table-name">
                      第 {{ walkthrough.current_batch_no }} 批 · {{ walkthrough.current_batch?.title || '本批' }}
                    </div>
                    <div class="v3-insp-summary-meta">
                      {{ walkthrough.current_batch?.items?.length || 0 }} 项 · 待确认 {{ walkthrough.current_batch?.summary?.pending || 0 }} ·
                      已接受 {{ walkthrough.current_batch?.summary?.accepted || 0 }}
                    </div>
                  </div>
                  <div class="v3-walkthrough-list">
                    <div
                      v-for="item in walkthroughItems"
                      :key="item.id"
                      class="v3-walkthrough-item"
                      :class="{ 'is-resolved': !['pending', 'deferred'].includes(item.status) }"
                      @click="focusWalkthroughItem(item)"
                    >
                      <div class="v3-walkthrough-item-head">
                        <span class="v3-walkthrough-type">{{ walkthroughItemTypeLabel(item) }}</span>
                        <strong>{{ walkthroughItemTitle(item) }}</strong>
                        <span class="v3-walkthrough-state" :class="`is-${item.status}`">{{ walkthroughItemStatusLabel(item.status) }}</span>
                      </div>
                      <p>{{ walkthroughItemSubtitle(item) }}</p>
                      <div v-if="item.proposal?.ai_suggestion" class="v3-ai-suggestion">
                        <span><RobotOutlined /> AI 建议：{{ aiSuggestionLabel(item) }}<em v-if="item.proposal.ai_suggestion.confidence"> · {{ Math.round(item.proposal.ai_suggestion.confidence * 100) }}%</em></span>
                        <button type="button" @click.stop="applyAiSuggestion(item)">采纳建议</button>
                      </div>
                      <select
                        v-if="item.item_type === 'field_disposition' && item.proposal?.target_candidates?.length"
                        class="v3-walkthrough-boundary"
                        :value="walkthroughMappingTargets[item.id] || ''"
                        @click.stop
                        @change="walkthroughMappingTargets[item.id] = $event.target.value"
                      >
                        <option value="">不建立映射（接受=忽略）</option>
                        <option
                          v-for="target in item.proposal.target_candidates"
                          :key="walkthroughTargetKey(target)"
                          :value="walkthroughTargetKey(target)"
                        >→ {{ walkthroughTargetLabel(target) }}</option>
                      </select>
                      <div v-if="item.item_type === 'field_disposition' && (item.status === 'pending' || item.status === 'deferred')" class="v3-walkthrough-new-target">
                        <button type="button" class="v3-link-btn" @click.stop="startNewFieldTarget(item, 'object')">+ 新建对象</button>
                        <button
                          v-if="walkthroughFieldTargetObjects(item).length"
                          type="button"
                          class="v3-link-btn"
                          @click.stop="startNewFieldTarget(item, 'attribute')"
                        >+ 新建属性</button>
                      </div>
                      <div v-if="walkthroughNewTargets[item.id] && (item.status === 'pending' || item.status === 'deferred')" class="v3-walkthrough-new-form" @click.stop>
                        <strong>{{ walkthroughNewTargets[item.id].mode === 'object' ? '新建对象' : '新建属性' }}</strong>
                        <input
                          v-model="walkthroughNewTargets[item.id].nameZh"
                          type="text"
                          placeholder="业务名称"
                          @click.stop
                        />
                        <select
                          v-if="walkthroughNewTargets[item.id].mode === 'attribute'"
                          v-model="walkthroughNewTargets[item.id].className"
                          @click.stop
                        >
                          <option value="">选择对象…</option>
                          <option v-for="targetObject in walkthroughFieldTargetObjects(item)" :key="targetObject.class_name" :value="targetObject.class_name">
                            {{ targetObject.label }}
                          </option>
                        </select>
                        <button type="button" class="v3-link-btn" @click.stop="cancelNewFieldTarget(item)">取消</button>
                      </div>
                      <details v-if="item.item_type === 'object_candidate'" class="v3-walkthrough-attrs">
                        <summary>属性 {{ item.proposal?.attributes?.length || 0 }} 个 · 点开勾选保留字段</summary>
                        <label v-for="attribute in item.proposal?.attributes || []" :key="attribute.name_en || attribute.source_field_refs?.field_name" class="v3-walkthrough-attr">
                          <input
                            type="checkbox"
                            :checked="!walkthroughFieldExcluded(item, attribute)"
                            :disabled="Boolean(attribute.is_identity)"
                            @click.stop
                            @change="toggleWalkthroughField(item, attribute)"
                          />
                          <span>{{ attribute.name_zh || attribute.name_en }}</span>
                          <em>{{ attribute.source_field_refs?.field_name }} · {{ attribute.governance_type }}</em>
                          <b v-if="attribute.is_identity">身份</b>
                        </label>
                      </details>
                      <select
                        v-if="item.item_type === 'table_boundary' && (item.status === 'pending' || item.status === 'deferred')"
                        class="v3-walkthrough-boundary"
                        :value="walkthroughBoundaryDrafts[item.id] ?? item.proposal?.boundary ?? ''"
                        @click.stop
                        @change="walkthroughBoundaryDrafts[item.id] = $event.target.value"
                      >
                        <option value="">选择边界…</option>
                        <option value="core_object">建对象（core_object）</option>
                        <option value="event_or_fact_object">事实对象（event_or_fact_object）</option>
                        <option value="enum_dictionary_merge">枚举内嵌（enum_dictionary_merge）</option>
                        <option value="attribute_extension">属性扩展（attribute_extension）</option>
                        <option value="relationship_evidence_only">仅关系依据</option>
                        <option value="technical_ignore">技术忽略</option>
                      </select>
                      <div v-if="item.status === 'pending' || item.status === 'deferred'" class="v3-walkthrough-actions">
                        <button type="button" class="v3-mini-btn is-primary" @click.stop="resolveWalkthroughItem(item, 'accept')">接受</button>
                        <button type="button" class="v3-mini-btn" @click.stop="resolveWalkthroughItem(item, 'reject')">拒绝</button>
                        <button type="button" class="v3-mini-btn" @click.stop="resolveWalkthroughItem(item, 'defer')">延后</button>
                      </div>
                    </div>
                    <div v-if="!walkthroughItems.length" class="v3-insp-empty">
                      <a-empty :image="simpleImage" description="本批没有待确认项" />
                    </div>
                  </div>
                </template>
                <div v-else class="v3-insp-empty">
                  <a-empty :image="simpleImage" description="点顶部「逐批建模」开始逐批确认" />
                </div>
              </template>

              <!-- 样例数据 -->
              <template v-else-if="inspectorTab === 'sample'">
                <template v-if="inspectorSampleTable">
                  <div class="v3-insp-summary">
                    <div class="v3-insp-table-name">{{ inspectorSampleTable.tableName }} <span>{{ inspectorSampleTable.alias }}</span></div>
                    <div class="v3-insp-summary-meta">
                      {{ inspectorSampleTable.sampleRows.length }} 行样例 · {{ inspectorSampleTable.sampleColumns.length }} 列 ·
                      列头标注映射目标
                    </div>
                  </div>
                  <div v-if="inspectorSampleTable.sampleRows.length" class="v3-insp-sample-scroll">
                    <table class="v3-mini-table">
                      <thead>
                        <tr>
                          <th
                            v-for="column in inspectorSampleTable.sampleColumns"
                            :key="column"
                            :class="{ 'is-mapped-col': Boolean(columnTarget(inspectorSampleTable, column)) }"
                          >
                            <span class="v3-th-name">{{ column }}</span>
                            <span v-if="columnTarget(inspectorSampleTable, column)" class="v3-th-target">
                              {{ columnTarget(inspectorSampleTable, column) }}
                            </span>
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr v-for="(row, index) in inspectorSampleTable.sampleRows" :key="index">
                          <td
                            v-for="column in inspectorSampleTable.sampleColumns"
                            :key="column"
                            :class="{ 'is-mapped-col': Boolean(columnTarget(inspectorSampleTable, column)) }"
                          >{{ formatSampleCell(row[column]) }}</td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                  <div v-else class="v3-insp-empty">
                    {{ inspectorSampleTable.sampleLoaded ? '该表暂无可读样例' : '正在读取样例…' }}
                  </div>
                </template>
                <div v-else class="v3-insp-empty">
                  <a-empty :image="simpleImage" description="先选一张表或一个对象" />
                </div>
              </template>

              <!-- 定义与描述 -->
              <template v-else-if="inspectorTab === 'definition'">
                <template v-if="selectedObjectContext">
                  <div class="v3-def-block">
                    <div class="v3-def-head">
                      <span>对象定义 / 描述</span>
                      <code>{{ selectedObjectContext.cls.className }}</code>
                    </div>
                    <a-textarea v-model:value="definitionDraft" :rows="4" placeholder="写清这个对象是什么、边界在哪、和别的对象什么关系…" />
                    <div class="v3-def-actions">
                      <span>原型演示：只在本页生效</span>
                      <a-button size="small" @click="resetDefinitionDraft">还原</a-button>
                      <a-button size="small" type="primary" @click="saveDefinition">保存描述</a-button>
                    </div>
                  </div>

                  <div class="v3-def-attrs">
                    <div class="v3-def-attrs-head">属性定义（{{ selectedObjectContext.cls.attributes.length }}）</div>
                    <div v-for="attribute in selectedObjectContext.cls.attributes" :key="attribute.key" class="v3-def-attr">
                      <div class="v3-def-attr-main">
                        <strong>{{ attribute.alias }}</strong>
                        <code>{{ attribute.name }}</code>
                        <span>{{ attribute.type }}</span>
                        <span v-if="attribute.isPrimaryKey" class="v3-attr-tag is-pk">PK</span>
                        <button type="button" class="v3-link-btn" @click="startEditAttribute(attribute)">
                          <EditOutlined /> 描述
                        </button>
                      </div>
                      <template v-if="editingAttributeKey === attribute.key">
                        <a-textarea v-model:value="attributeDraft" :rows="2" />
                        <div class="v3-def-actions">
                          <span />
                          <a-button size="small" @click="cancelEditAttribute">取消</a-button>
                          <a-button size="small" type="primary" @click="saveAttributeDescription(attribute)">保存</a-button>
                        </div>
                      </template>
                      <p v-else>{{ attribute.description || '（暂无属性描述）' }}</p>
                    </div>
                  </div>
                </template>
                <div v-else class="v3-insp-empty">
                  <a-empty :image="simpleImage" description="选中对象后编辑定义与属性描述" />
                </div>
              </template>

              <!-- 建议 / 待办 -->
              <template v-else>
                <div class="v3-suggest-summary">
                  <div class="v3-suggest-stat"><b>{{ unmappedTables.length }}</b><span>未映射表</span></div>
                  <div class="v3-suggest-stat"><b>{{ summary.unmappedFieldCount }}</b><span>未映射字段</span></div>
                  <div class="v3-suggest-stat"><b>{{ summary.ignoredFieldCount }}</b><span>已忽略字段</span></div>
                  <div class="v3-suggest-stat"><b>{{ summary.attributeCount - summary.mappedAttributeCount }}</b><span>无来源属性</span></div>
                </div>
                <div class="v3-suggest-list">
                  <div v-for="item in suggestionItems" :key="item.key" class="v3-suggest-item">
                    <div class="v3-suggest-head">
                      <span class="v3-suggest-tag" :class="`is-${item.tone}`">{{ item.tag }}</span>
                      <strong>{{ item.title }}</strong>
                    </div>
                    <p>{{ item.detail }}</p>
                    <button v-if="item.action" type="button" class="v3-link-btn" @click="item.action()">
                      {{ item.actionLabel }} <ArrowRightOutlined />
                    </button>
                  </div>
                  <div v-if="!suggestionItems.length" class="v3-insp-empty">当前没有明显待办。</div>
                </div>
              </template>
            </div>
          </aside>

          <button v-if="!inspectorOpen" type="button" class="v3-inspector-restore" @click="inspectorOpen = true">
            <DoubleLeftOutlined /> 对照面板
          </button>
        </div>

        <div v-else class="v3-tree-layout" ref="treeLayoutRef">
          <section class="v3-tree-column is-source" @scroll="updateTreeLink">
            <header class="v3-tree-head"><DatabaseOutlined /> 数据来源画布 <em>{{ tables.length }} 表 · {{ summary.fieldCount }} 字段</em></header>
            <div v-for="group in treeSourceGroups" :key="group.name" class="v3-tree-group">
              <div class="v3-tree-group-title"><DatabaseOutlined /> {{ group.name }}</div>
              <details
                v-for="table in group.tables"
                :key="table.key"
                class="v3-tree-table"
                :open="table.key === selectedTableKey"
                @toggle="nextTick(updateTreeLink)"
              >
                <summary @click.stop="selectTreeTable(table)">
                  <span class="v3-tree-table-name">{{ table.tableName }}</span>
                  <em>{{ table.alias }}</em>
                  <small>{{ table.fieldCount }} 字段</small>
                </summary>
                <button
                  v-for="field in table.fields"
                  :key="field.key"
                  type="button"
                  class="v3-tree-field"
                  :class="{ 'is-selected': selectedFieldKey === field.key, 'is-ignored': field.status === 'ignored' }"
                  :ref="el => setTreeFieldEl(field.key, el)"
                  @click.stop="selectTreeField(table, field)"
                >
                  <i :class="`is-${field.status}`" />
                  <span>{{ field.name }}</span>
                  <em>{{ field.type }}</em>
                  <b v-if="field.sampleValues.length">{{ field.sampleValues[0] }}</b>
                  <small v-if="field.mappings[0]">{{ field.mappings[0].classAlias }}.{{ field.mappings[0].attributeAlias }}</small>
                </button>
              </details>
            </div>
          </section>

          <section class="v3-tree-column is-middle">
            <header class="v3-tree-head"><NodeIndexOutlined /> 映射 <em>点源字段，再点右侧属性</em></header>
            <template v-if="selectedFieldContext">
              <div class="v3-tree-current">
                <strong>{{ selectedFieldContext.table.tableName }}.{{ selectedFieldContext.field.name }}</strong>
                <span>{{ selectedFieldContext.field.type }}</span>
                <p>{{ selectedFieldContext.field.sampleValues[0] || '暂无样例' }}</p>
              </div>
              <label class="v3-tree-target-pick">
                目标属性
                <select :value="mappedAttributeKey()" @change="mapTreeSelect">
                  <option value="">选择右侧属性…</option>
                  <optgroup v-for="cls in classes" :key="cls.className" :label="`${cls.alias}（${cls.className}）`">
                    <option v-for="attribute in cls.attributes" :key="attribute.key" :value="`${cls.className}::${attribute.name}`">
                      {{ attribute.alias }}（{{ attribute.name }}）
                    </option>
                  </optgroup>
                </select>
              </label>
            </template>
            <div v-else class="v3-tree-empty">点左侧字段开始连线</div>
            <div v-if="selectedTableContext" class="v3-tree-map-list">
              <div class="v3-tree-group-title">本表映射</div>
              <button
                v-for="field in selectedTableContext.table.fields"
                :key="field.key"
                type="button"
                class="v3-tree-map-row"
                :class="{ 'is-selected': selectedFieldKey === field.key }"
                @click="selectTreeField(selectedTableContext.table, field)"
              >
                <span>{{ field.name }}</span>
                <em>→</em>
                <b v-if="field.mappings[0]">{{ field.mappings[0].classAlias }}.{{ field.mappings[0].attributeAlias }}</b>
                <b v-else class="is-empty">{{ field.status === 'ignored' ? '已忽略' : '未映射' }}</b>
              </button>
            </div>
          </section>

          <section class="v3-tree-column is-ontology" @scroll="updateTreeLink">
            <header class="v3-tree-head"><ApartmentOutlined /> 本体画布 <em>{{ classes.length }} 对象 · {{ summary.attributeCount }} 属性</em></header>
            <div v-for="domain in treeOntologyGroups" :key="domain.key" class="v3-tree-group">
              <div class="v3-tree-group-title"><i :style="{ background: domain.color }" /> {{ domain.name }}</div>
              <details
                v-for="cls in domain.classes"
                :key="cls.className"
                class="v3-tree-object"
                :open="treeObjectOpen(cls)"
                @toggle="nextTick(updateTreeLink)"
              >
                <summary @click.stop="selectObject(cls)">
                  <span>{{ cls.alias }}</span>
                  <em>{{ cls.name }}</em>
                  <small>{{ cls.attributes.length }} 属性</small>
                </summary>
                <button
                  v-for="attribute in cls.attributes"
                  :key="attribute.key"
                  type="button"
                  class="v3-tree-attr"
                  :class="{ 'is-selected': selectedAttributeKey === attribute.key, 'is-mapped': mappedAttributeKey() === `${cls.className}::${attribute.name}` }"
                  :ref="el => setTreeAttrEl(`${cls.className}::${attribute.name}`, el)"
                  @click.stop="mapTreeTarget(cls, attribute)"
                >
                  <span>{{ attribute.alias }}</span>
                  <em>{{ attribute.name }}</em>
                  <b v-if="attribute.isPrimaryKey">PK</b>
                </button>
              </details>
            </div>
          </section>

          <svg class="v3-tree-link" aria-hidden="true">
            <path v-if="treeLink" :d="treeLink" />
          </svg>
        </div>

        <div v-if="aiDrawerOpen" class="v3-ai-drawer" @mousedown.stop>
          <header class="v3-ai-drawer-head">
            <span><RobotOutlined /> AI 解释本批</span>
            <em>第 {{ walkthrough?.current_batch_no || 0 }} 批 · {{ walkthrough?.current_batch?.title || '' }}</em>
            <button type="button" class="v3-ai-drawer-close" @click="closeBatchAi"><CloseOutlined /></button>
          </header>
          <div class="v3-ai-quick">
            <button type="button" @click="prefillBatchAiQuestion('explain')">解释本批</button>
            <button type="button" @click="prefillBatchAiQuestion('why')">为什么这么建议</button>
            <button type="button" @click="prefillBatchAiQuestion('ignore')">能不能忽略</button>
            <button type="button" @click="prefillBatchAiQuestion('writeback')">把建议写回批次</button>
          </div>
          <div class="v3-ai-drawer-body">
            <AiChatPanel
              :project-id="Number(props.projectId || 0) || null"
              :conversation-id="aiStore.workbenchConversationId"
              :page-context="walkthroughAiContext"
              module="general_ai"
              surface="side-panel"
              empty-title="本批 AI 解释"
              empty-hint="已带入当前批次摘要和待确认项，可以直接问：先看什么、为什么这么建议、这个字段能不能忽略。"
              :execution-chain-enabled="false"
            />
          </div>
        </div>

        <div v-if="loading" class="v3-loading">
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
  ArrowRightOutlined,
  CheckCircleFilled,
  CheckOutlined,
  CloseOutlined,
  CompressOutlined,
  DatabaseOutlined,
  DoubleLeftOutlined,
  DoubleRightOutlined,
  EditOutlined,
  EyeOutlined,
  InfoCircleOutlined,
  LayoutOutlined,
  LinkOutlined,
  LoadingOutlined,
  NodeIndexOutlined,
  ReloadOutlined,
  RobotOutlined,
  SearchOutlined,
  TableOutlined,
  UndoOutlined,
} from '@ant-design/icons-vue'
import api from '@/api'
import AiChatPanel from '@/components/ai/AiChatPanel.vue'
import { useAiRuntimeStore } from '@/stores/ai-runtime'
import {
  buildFieldSamples,
  buildPrototypeView,
  fetchTablePreview,
  loadPrototypeDataset,
  prefetchTableSamples,
  tableKeyOf,
} from './manualCanvasPrototypeData'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: 0 },
  projectName: { type: String, default: '' },
  pageMode: { type: Boolean, default: false },
})
const emit = defineEmits(['update:open', 'close'])

const simpleImage = Empty.PRESENTED_IMAGE_SIMPLE

/* ── 画布坐标 ─────────────────────────────────────────────────────── */
const TABLE_X = 40
const TABLE_W = 360
const SEAM_X = 430
const SEAM_W = 180
const OBJECT_X = 640
const OBJECT_W = 360
const ROW_GAP = 24
const TOP_Y = 76
const SUMMARY_TABLE_H = 158
const SUMMARY_OBJECT_H = 158
const UNMAPPED_LIMIT = 40

/* ── 状态 ─────────────────────────────────────────────────────────── */
const searchInputRef = ref(null)
const viewportRef = ref(null)
const loading = ref(false)
const loadingStep = ref('')
const dataset = ref(null)
const loadedProjectId = ref('')
const demoMode = ref(false)
const demoReason = ref('')
const sampleStatus = ref({ loading: false, done: 0, total: 0 })
const sampleRequests = new Set()
let loadToken = 0

const view = reactive({ x: 30, y: 30, zoom: 0.9 })
const tableOffsets = ref({})
const objectOffsets = ref({})

const searchText = ref('')
const viewScope = ref('mapped')
const showAllUnmapped = ref(false)

const selectedTableKey = ref('')
const selectedObjectKey = ref('')
const selectedFieldKey = ref('')
const selectedAttributeKey = ref('')
const hoveredFieldKey = ref('')
const hoveredAttributeKey = ref('')

const inspectorOpen = ref(true)
const inspectorTab = ref('mapping')

// 逐批建模（walkthrough）：状态在服务端，画布只负责展示和逐项裁决
const walkthrough = ref(null)
const aiStore = useAiRuntimeStore()
const aiDrawerOpen = ref(false)
const aiPreviousPageContext = ref(null)
const aiPreviousConversationId = ref('')
const walkthroughAiContext = computed(() => {
  const batchItems = walkthroughItems.value.map(item => ({
    id: item.id,
    item_type: item.item_type,
    item_key: item.item_key,
    status: item.status,
    source_refs: item.source_refs,
    proposal: item.proposal,
  })).slice(0, 30)
  return {
    module: 'general_ai',
    routeName: 'manual-modeling-walkthrough',
    routePath: `/canvas-preview/${props.projectId || ''}`,
    projectId: Number(props.projectId || 0) || null,
    entityType: 'modeling_walkthrough',
    entityId: walkthrough.value?.walkthrough_id || null,
    summary: `逐批建模第 ${walkthrough.value?.current_batch_no || 0} 批：${walkthrough.value?.current_batch?.title || ''}`,
    selection: {
      walkthrough_id: walkthrough.value?.walkthrough_id || '',
      dimension: walkthrough.value?.dimension || '',
      current_batch_no: walkthrough.value?.current_batch_no || 0,
      batch_title: walkthrough.value?.current_batch?.title || '',
      batch_summary: walkthrough.value?.current_batch?.summary || {},
      batch_items: batchItems,
    },
    runtimeSummary: {
      walkthrough_id: walkthrough.value?.walkthrough_id || '',
      batch_items_count: batchItems.length,
      pending_count: walkthrough.value?.current_batch?.summary?.pending || 0,
    },
    filters: {},
  }
})

async function openBatchAi() {
  if (aiDrawerOpen.value) return
  const walkthroughId = walkthrough.value?.walkthrough_id || ''
  aiPreviousPageContext.value = aiStore.currentPageContext
    ? JSON.parse(JSON.stringify(aiStore.currentPageContext))
    : null
  aiPreviousConversationId.value = aiStore.workbenchConversationId || ''
  let existingConversationId = ''
  if (walkthroughId && props.projectId) {
    try {
      const list = await api.aiRuntime.listConversations({
        project_id: Number(props.projectId),
        related_entity_type: 'modeling_walkthrough',
        related_entity_id: walkthroughId,
        limit: 20,
      })
      const conversationItems = list?.items || list?.data?.items || []
      existingConversationId = conversationItems[0]?.conversation_id || ''
    } catch {
      existingConversationId = ''
    }
  }
  if (existingConversationId) {
    await aiStore.switchWorkbenchConversation(existingConversationId).catch(() => null)
  } else {
    aiStore.createNewWorkbenchConversation({
      projectId: Number(props.projectId || 0) || null,
      module: 'general_ai',
      entityType: 'modeling_walkthrough',
      entityId: walkthroughId,
    })
  }
  aiDrawerOpen.value = true
  startBatchAiPolling()
}

function closeBatchAi() {
  aiDrawerOpen.value = false
  stopBatchAiPolling()
  aiStore.setPageContext(aiPreviousPageContext.value || null)
  const previous = aiPreviousConversationId.value
  aiPreviousConversationId.value = ''
  if (previous && !previous.startsWith('draft_')) {
    void aiStore.switchWorkbenchConversation(previous).catch(() => null)
  } else {
    aiStore.resetConversationScope()
  }
}

function prefillBatchAiQuestion(kind) {
  const pending = walkthroughItems.value.filter(entry => ['pending', 'deferred'].includes(entry.status))
  const item = pending[0]
  const title = item ? walkthroughItemTitle(item) : '本批'
  const itemNames = pending.slice(0, 8).map(walkthroughItemTitle).join('、')
  const batch = walkthrough.value?.current_batch
  const prefix = `【当前批次】第 ${walkthrough.value?.current_batch_no || 0} 批：${batch?.title || ''}；待确认 ${batch?.summary?.pending || 0} 项；已接受 ${batch?.summary?.accepted || 0} 项；已落库 ${batch?.summary?.applied || 0} 项。\n【待确认项】${itemNames || '无'}\n`
  const prompts = {
    explain: `${prefix}请解释当前批次的重点、风险和应该先处理什么，尽量引用具体字段/对象。`,
    why: `${prefix}请解释为什么建议把「${title}」这样处理，依据是什么，有哪些反例。`,
    ignore: `${prefix}「${title}」这个字段/项能不能忽略？忽略后会影响哪些对象或映射？`,
    writeback: `${prefix}请基于当前批次给出处理建议，并调用逐批建模状态工具的 suggest 操作，把建议写进对应 item 的 proposal.ai_suggestion；不要直接接受/拒绝/提交，也不要改本体。`,
  }
  aiStore.prefillWorkbenchInput(prompts[kind] || prompts.explain)
}


let aiBatchPollTimer = 0

function startBatchAiPolling() {
  stopBatchAiPolling()
  aiBatchPollTimer = window.setInterval(() => {
    if (aiDrawerOpen.value && !walkthroughBusy.value) void refreshWalkthrough()
  }, 2500)
}

function stopBatchAiPolling() {
  if (aiBatchPollTimer) {
    window.clearInterval(aiBatchPollTimer)
    aiBatchPollTimer = 0
  }
}

function aiSuggestionLabel(item) {
  const suggestion = item?.proposal?.ai_suggestion
  if (!suggestion) return ''
  if (item?.item_type === 'field_disposition' && (suggestion.action === 'ignore' || suggestion.boundary === 'technical_ignore')) {
    return '忽略该字段'
  }
  const target = suggestion.target || {}
  if (target.class_name && target.attribute_name) {
    return `${suggestion.action === 'reject' ? '拒绝' : '映射到'} ${target.class_name}.${target.attribute_name}`
  }
  if (target.new_object?.name_zh) return `新建对象「${target.new_object.name_zh}」并映射`
  if (target.new_attribute?.name_zh) return `新建属性「${target.new_attribute.name_zh}」并映射`
  if (suggestion.boundary) return `边界 ${suggestion.boundary}`
  if (suggestion.action === 'reject') return '建议拒绝'
  if (suggestion.action === 'defer') return '建议延后'
  return '接受'
}

async function applyAiSuggestion(item) {
  const suggestion = item?.proposal?.ai_suggestion
  if (!suggestion || !walkthrough.value || walkthroughBusy.value) return
  walkthroughBusy.value = true
  try {
    const rawAction = suggestion.action || 'accept'
    const action = ['ignore', 'map', 'technical_ignore'].includes(rawAction) ? 'accept' : rawAction
    const result = await api.ontology.resolveModelingWalkthroughItems(
      props.projectId,
      walkthrough.value.walkthrough_id,
      [{
        item_id: item.id,
        action,
        decision: {
          boundary: suggestion.boundary || '',
          target: suggestion.target || {},
          excluded_fields: suggestion.excluded_fields || [],
        },
      }],
    )
    _setWalkthroughState(result)
    if (action === 'accept') focusFirstWalkthroughItem()
  } catch (error) {
    message.error(error?.response?.data?.message || '采纳 AI 建议失败')
  } finally {
    walkthroughBusy.value = false
  }
}

const walkthroughStarting = ref(false)
const walkthroughBusy = ref(false)
const walkthroughBoundaryDrafts = reactive({})
const walkthroughExcludedFields = reactive({})
const walkthroughMappingTargets = reactive({})
// 字段批次里当场新建对象/属性（item.id -> { mode, nameZh, className }）
const walkthroughNewTargets = reactive({})
const walkthroughItems = computed(() => walkthrough.value?.current_batch?.items || [])
const walkthroughTableKeys = computed(() => {
  const keys = new Set()
  for (const item of walkthroughItems.value) {
    for (const ref of item.source_refs || []) {
      if (ref.table_name) keys.add(tableKeyOf(ref.datasource_id, ref.table_name))
      const source = ref.source || {}
      if (source.table_name) keys.add(tableKeyOf(source.datasource_id, source.table_name))
      const target = ref.target || {}
      if (target.table_name) keys.add(tableKeyOf(target.datasource_id, target.table_name))
    }
  }
  return keys
})

function isTableInWalkthroughBatch(table) {
  return walkthroughTableKeys.value.has(table?.key)
}

function walkthroughItemTypeLabel(item) {
  return {
    table_boundary: '表边界',
    field_disposition: '字段处置',
    relation_candidate: '关系候选',
    object_candidate: '对象候选',
    attribute_candidate: '属性候选',
    mapping_candidate: '映射候选',
  }[item?.item_type] || '待确认'
}

function walkthroughItemTitle(item) {
  const ref = (item?.source_refs || [])[0] || {}
  if (item?.item_type === 'relation_candidate') {
    const source = ref.source || {}
    const target = ref.target || {}
    return `${source.table_name || '?'}.${source.field_name || '?'} → ${target.table_name || '?'}.${target.field_name || '?'}`
  }
  if (item?.item_type === 'object_candidate') {
    const object = item?.proposal?.object || {}
    return object.name_zh || object.class_name || ref.table_name || '对象候选'
  }
  if (item?.item_type === 'field_disposition') {
    return `${ref.table_name || '?'}.${ref.field_name || '?'}`
  }
  return ref.table_name || ref.field_name || item?.item_key || '本批待确认项'
}

function walkthroughItemSubtitle(item) {
  const proposal = item?.proposal || {}
  if (item?.item_type === 'relation_candidate') {
    return proposal.predicate || item?.evidence?.reason || '确认这条关系是否成立'
  }
  if (item?.item_type === 'object_candidate') {
    const count = proposal.attributes?.length || 0
    return `表：${proposal.table_comment || item?.source_refs?.[0]?.table_name || ''} · ${count} 个属性 · 勾选要保留的字段`
  }
  if (item?.item_type === 'field_disposition') {
    const count = proposal.target_candidates?.length || 0
    return `${proposal.field_type || '字段'} · 未映射字段 · ${count ? '选目标=建立映射；不选=忽略' : '接受=忽略 / 拒绝=保留'}`
  }
  if (proposal.boundary) return `建议：${proposal.boundary}${proposal.actions?.length ? ` · ${proposal.actions.join(' / ')}` : ''}`
  return proposal.needs_user ? '扫描没有给出明确边界，需要你判断' : '等待确认'
}

function walkthroughTargetKey(target) {
  const className = target?.class_name || ''
  const attributeName = target?.attribute_name || ''
  return className && attributeName ? `${className}::${attributeName}` : ''
}

function walkthroughTargetLabel(target) {
  return `${target?.class_name || ''}.${target?.attribute_alias || target?.attribute_name || ''}`
}

function walkthroughFieldTargetObjects(item) {
  const seen = new Map()
  for (const target of item?.proposal?.target_candidates || []) {
    if (!seen.has(target.class_name)) {
      seen.set(target.class_name, {
        class_name: target.class_name,
        label: target.class_name,
      })
    }
  }
  return [...seen.values()]
}

function startNewFieldTarget(item, mode) {
  if (!item) return
  walkthroughMappingTargets[item.id] = ''
  walkthroughNewTargets[item.id] = {
    mode,
    nameZh: item.proposal?.field_comment || item.proposal?.field_name || '',
    className: (item.proposal?.target_candidates || [])[0]?.class_name || '',
  }
}

function cancelNewFieldTarget(item) {
  if (item) delete walkthroughNewTargets[item.id]
}

function walkthroughFieldExcluded(item, attribute) {
  const fieldName = attribute?.source_field_refs?.field_name || attribute?.name_en || ''
  return (walkthroughExcludedFields[item?.id] || []).includes(fieldName)
}

function toggleWalkthroughField(item, attribute) {
  if (!item || attribute?.is_identity) return
  const fieldName = attribute?.source_field_refs?.field_name || attribute?.name_en || ''
  if (!fieldName) return
  const current = new Set(walkthroughExcludedFields[item.id] || [])
  if (current.has(fieldName)) current.delete(fieldName)
  else current.add(fieldName)
  walkthroughExcludedFields[item.id] = [...current]
}

function walkthroughItemStatusLabel(status) {
  return {
    pending: '待确认',
    accepted: '已接受',
    edited: '已修改',
    rejected: '已拒绝',
    deferred: '延后',
    applied: '已落库',
    conflict: '冲突',
  }[status] || status
}

function _setWalkthroughState(data) {
  if (!data) return
  walkthrough.value = data.walkthrough || data
}

async function refreshWalkthrough() {
  if (!props.projectId) return
  try {
    const list = await api.ontology.listModelingWalkthroughs(props.projectId, { status: 'active' })
    const active = (list?.items || [])[0]
    if (!active) {
      walkthrough.value = null
      return
    }
    const detail = await api.ontology.getModelingWalkthrough(props.projectId, active.walkthrough_id)
    _setWalkthroughState(detail)
  } catch {
    walkthrough.value = null
  }
}

async function startWalkthrough(dimension = 'source') {
  if (!props.projectId) {
    message.warning('缺少项目上下文，暂时不能开始逐批建模')
    return
  }
  walkthroughStarting.value = true
  try {
    const result = await api.ontology.createModelingWalkthrough(props.projectId, {
      dimension,
      batchSize: dimension === 'relation' ? 5 : (dimension === 'object' ? 2 : (dimension === 'field_mapping' ? 20 : 4)),
    })
    _setWalkthroughState(result)
    inspectorTab.value = 'walkthrough'
    if (inspectorOpen.value) {
      // 保持右侧面板可见
    }
    message.success('逐批建模已开始：先确认这一批表的边界')
    focusFirstWalkthroughItem()
  } catch (error) {
    // 已有进行中的 walkthrough：直接加载，不重复创建
    await refreshWalkthrough()
    if (walkthrough.value) {
      inspectorTab.value = 'walkthrough'
      message.info('继续上次的逐批建模')
    } else {
      message.error(error?.response?.data?.message || error?.message || '开始逐批建模失败')
    }
  } finally {
    walkthroughStarting.value = false
  }
}

async function resolveWalkthroughItem(item, action) {
  if (!walkthrough.value || walkthroughBusy.value) return
  walkthroughBusy.value = true
  try {
    const boundary = walkthroughBoundaryDrafts[item.id] ?? item.proposal?.boundary ?? ''
    if (action === 'accept' && item.item_type === 'table_boundary' && !boundary) {
      message.warning('先给这张表选一个边界，再接受')
      walkthroughBusy.value = false
      return
    }
    const targetKey = walkthroughMappingTargets[item.id] || ''
    const targetParts = targetKey.split('::')
    const newTarget = walkthroughNewTargets[item.id]
    let fieldTarget = targetParts.length === 2 ? { class_name: targetParts[0], attribute_name: targetParts[1] } : {}
    if (item.item_type === 'field_disposition' && newTarget) {
      if (!newTarget.nameZh?.trim()) {
        message.warning('先给新对象/新属性起一个名称')
        walkthroughBusy.value = false
        return
      }
      if (newTarget.mode === 'object') {
        fieldTarget = {
          new_object: {
            name_zh: newTarget.nameZh.trim(),
            name_en: item.source_refs?.[0]?.field_name || '',
          },
        }
      } else {
        if (!newTarget.className) {
          message.warning('先选择要挂到哪个对象')
          walkthroughBusy.value = false
          return
        }
        fieldTarget = {
          new_attribute: {
            class_name: newTarget.className,
            name_zh: newTarget.nameZh.trim(),
          },
        }
      }
    }
    const decision = {
      boundary,
      excluded_fields: item.item_type === 'object_candidate' ? (walkthroughExcludedFields[item.id] || []) : [],
      target: fieldTarget,
    }
    const result = await api.ontology.resolveModelingWalkthroughItems(
      props.projectId,
      walkthrough.value.walkthrough_id,
      [{ item_id: item.id, action, decision }],
    )
    _setWalkthroughState(result)
    if (action === 'accept') focusFirstWalkthroughItem()
  } catch (error) {
    message.error(error?.response?.data?.message || '保存裁决失败')
  } finally {
    walkthroughBusy.value = false
  }
}

async function commitWalkthroughBatch() {
  if (!walkthrough.value || walkthroughBusy.value) return
  walkthroughBusy.value = true
  try {
    const result = await api.ontology.commitModelingWalkthroughBatch(
      props.projectId,
      walkthrough.value.walkthrough_id,
    )
    _setWalkthroughState(result)
    message.success('本批已确认落库，可以推进下一批')
  } catch (error) {
    message.error(error?.response?.data?.message || '确认本批失败')
  } finally {
    walkthroughBusy.value = false
  }
}

async function advanceWalkthroughBatch() {
  if (!walkthrough.value || walkthroughBusy.value) return
  walkthroughBusy.value = true
  try {
    const result = await api.ontology.advanceModelingWalkthrough(
      props.projectId,
      walkthrough.value.walkthrough_id,
    )
    _setWalkthroughState(result)
    inspectorTab.value = 'walkthrough'
    message.success('已进入下一批')
    focusFirstWalkthroughItem()
  } catch (error) {
    message.error(error?.response?.data?.message || '推进下一批失败')
  } finally {
    walkthroughBusy.value = false
  }
}

async function closeWalkthrough() {
  if (!walkthrough.value || walkthroughBusy.value) return
  walkthroughBusy.value = true
  try {
    await api.ontology.closeModelingWalkthrough(
      props.projectId,
      walkthrough.value.walkthrough_id,
      'paused',
    )
    walkthrough.value = null
    inspectorTab.value = 'mapping'
    message.info('本轮逐批建模已结束，可稍后重新开始')
  } catch (error) {
    message.error(error?.response?.data?.message || '结束逐批建模失败')
  } finally {
    walkthroughBusy.value = false
  }
}

function focusFirstWalkthroughItem() {
  const item = walkthroughItems.value.find(entry => ['pending', 'deferred'].includes(entry.status))
  if (item) focusWalkthroughItem(item)
}

function focusWalkthroughItem(item) {
  const ref = (item?.source_refs || [])[0] || {}
  const tableRef = ref.table_name ? ref : (ref.source || {})
  const key = tableRef.table_name
    ? tableKeyOf(tableRef.datasource_id, tableRef.table_name)
    : ''
  const table = tables.value.find(entry => entry.key === key)
  if (table) {
    selectTable(table)
    // selectTable 会把面板切到字段映射；逐批确认时保持在批次页
    inspectorTab.value = 'walkthrough'
  }
}

const reviewMode = ref('')
const reviewKeys = ref([])
const reviewIndex = ref(0)
const reviewSilent = ref(false)

const overrides = ref({})
const editedDescriptions = ref({})
const editedAttributeDescriptions = ref({})
const confirmedTableKeys = ref([])
const confirmedObjectKeys = ref([])

const definitionDraft = ref('')
const editingAttributeKey = ref('')
const attributeDraft = ref('')

const draftTarget = ref([])

/* ── 数据视图 ─────────────────────────────────────────────────────── */
const viewData = computed(() => (dataset.value
  ? buildPrototypeView(dataset.value, {
      overrides: overrides.value,
      editedDescriptions: editedDescriptions.value,
      editedAttributeDescriptions: editedAttributeDescriptions.value,
    })
  : null))
const tables = computed(() => viewData.value?.tables || [])
const classes = computed(() => viewData.value?.classes || [])
const domains = computed(() => viewData.value?.domains || [])
const summary = computed(() => viewData.value?.summary || {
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

const orderedClasses = computed(() => {
  const list = []
  const seen = new Set()
  for (const domain of domains.value) {
    for (const cls of classes.value) {
      if (cls.domainKey !== domain.key || seen.has(cls.className)) continue
      list.push(cls)
      seen.add(cls.className)
    }
  }
  for (const cls of classes.value) {
    if (!seen.has(cls.className)) list.push(cls)
  }
  return list
})

const classOrder = computed(() => new Map(orderedClasses.value.map((cls, index) => [cls.className, index])))

const primaryClassByTable = computed(() => {
  const order = classOrder.value
  const result = new Map()
  for (const table of tables.value) {
    const counts = new Map()
    for (const field of table.fields) {
      for (const mapping of field.mappings) {
        if (!mapping.className) continue
        counts.set(mapping.className, (counts.get(mapping.className) || 0) + 1)
      }
    }
    let best = ''
    let bestCount = -1
    for (const [className, count] of counts) {
      const index = order.get(className) ?? 9999
      const bestIndex = best ? (order.get(best) ?? 9999) : 9999
      if (count > bestCount || (count === bestCount && index < bestIndex)) {
        best = className
        bestCount = count
      }
    }
    if (!best && table.targetClassNames.length) best = table.targetClassNames[0]
    result.set(table.key, best)
  }
  return result
})

const mappedTables = computed(() => tables.value.filter(table => primaryClassByTable.value.get(table.key)))
const unmappedTables = computed(() => tables.value.filter(table => !primaryClassByTable.value.get(table.key)))
const scopeTables = computed(() => (viewScope.value === 'mapped' ? mappedTables.value : tables.value))

const primaryTablesByClass = computed(() => {
  const map = new Map()
  for (const table of mappedTables.value) {
    const className = primaryClassByTable.value.get(table.key)
    if (!className) continue
    if (!map.has(className)) map.set(className, [])
    map.get(className).push(table)
  }
  return map
})

const visibleUnmappedTables = computed(() => (
  showAllUnmapped.value ? unmappedTables.value : unmappedTables.value.slice(0, UNMAPPED_LIMIT)
))
const hiddenUnmappedCount = computed(() => Math.max(unmappedTables.value.length - visibleUnmappedTables.value.length, 0))

/* ── 高度估算 / 展开 ──────────────────────────────────────────────── */
function displayedFields(table) {
  const base = table.fields.slice(0, 6)
  if (selectedTableKey.value === table.key && selectedFieldKey.value) {
    const field = table.fields.find(item => item.key === selectedFieldKey.value)
    if (field && !base.some(item => item.key === field.key)) base.push(field)
  }
  return base
}

function tableHeight(table, detail) {
  if (!detail) return SUMMARY_TABLE_H
  const fields = displayedFields(table).length
  const more = table.fields.length > fields ? 20 : 0
  return 86 + fields * 27 + more + 92
}

function objectHeight(cls, detail) {
  if (!detail) return SUMMARY_OBJECT_H
  const rows = Math.ceil(Math.max(cls.attributes.length, 1) / 3)
  return 112 + rows * 21
}

/* ── 语义布局 ─────────────────────────────────────────────────────── */
const layout = computed(() => {
  let y = TOP_Y
  const rows = []
  const allTableNodes = []
  const allObjectNodes = []

  for (const cls of orderedClasses.value) {
    const sourceTables = primaryTablesByClass.value.get(cls.className) || []
    const objectDetail = selectedObjectKey.value === cls.className
    const objectW = OBJECT_W
    const objectH = objectHeight(cls, objectDetail)
    const tableNodes = []
    let stackHeight = 0
    for (const table of sourceTables) {
      const detail = selectedTableKey.value === table.key
      const height = tableHeight(table, detail)
      const offset = tableOffsets.value[table.key] || { dx: 0, dy: 0 }
      const node = {
        key: table.key,
        table,
        x: TABLE_X + offset.dx,
        y: y + stackHeight + offset.dy,
        width: TABLE_W,
        height,
        detail,
        dim: tableNodeDim(table),
      }
      tableNodes.push(node)
      allTableNodes.push(node)
      stackHeight += height + 10
    }
    const objectOffset = objectOffsets.value[cls.className] || { dx: 0, dy: 0 }
    const objectNode = {
      key: cls.className,
      className: cls.className,
      cls,
      x: OBJECT_X + objectOffset.dx,
      y: y + objectOffset.dy,
      width: objectW,
      height: objectH,
      detail: objectDetail,
      dim: objectNodeDim(cls),
    }
    allObjectNodes.push(objectNode)
    const contentHeight = Math.max(stackHeight ? stackHeight - 10 : 0, objectH, 88)
    rows.push({
      key: `row:${cls.className}`,
      className: cls.className,
      cls,
      tables: tableNodes,
      objectNode,
      y,
      height: contentHeight,
    })
    y += contentHeight + ROW_GAP
  }

  let unmappedHeadY = y
  const unmappedNodes = []
  if (viewScope.value === 'all' && visibleUnmappedTables.value.length) {
    y += 34
    for (const table of visibleUnmappedTables.value) {
      const detail = selectedTableKey.value === table.key
      const height = tableHeight(table, detail)
      const offset = tableOffsets.value[table.key] || { dx: 0, dy: 0 }
      const node = {
        key: table.key,
        table,
        x: TABLE_X + offset.dx,
        y: y + offset.dy,
        width: TABLE_W,
        height,
        detail,
        dim: tableNodeDim(table),
      }
      unmappedNodes.push(node)
      y += height + 12
    }
  }

  const worldWidth = OBJECT_X + OBJECT_W + 60
  const worldHeight = Math.max(y + 40, 700)

  const domainFrames = []
  for (const domain of domains.value) {
    const nodes = allObjectNodes.filter(node => node.cls.domainKey === domain.key)
    if (!nodes.length) continue
    const minX = Math.min(...nodes.map(node => node.x)) - 18
    const minY = Math.min(...nodes.map(node => node.y)) - 34
    const maxX = Math.max(...nodes.map(node => node.x + node.width)) + 18
    const maxY = Math.max(...nodes.map(node => node.y + node.height)) + 16
    domainFrames.push({
      key: domain.key,
      name: domain.name,
      color: domain.color,
      classes: nodes,
      x: minX,
      y: minY,
      width: maxX - minX,
      height: maxY - minY,
    })
  }

  // 中缝映射条 + 主映射线
  const chips = []
  const links = []
  for (const row of rows) {
    if (!row.tables.length) {
      chips.push({
        key: `chip:object:${row.className}`,
        objectOnly: true,
        tableKey: '',
        className: row.className,
        x: SEAM_X + 6,
        y: row.objectNode.y + 22,
        width: SEAM_W - 12,
        height: 28,
        label: '无来源表',
        target: row.cls.alias,
        more: '',
        selected: selectedObjectKey.value === row.className,
        dim: row.objectNode.dim,
        title: `${row.cls.alias} 还没有来源表`,
      })
      continue
    }
    for (const tableNode of row.tables) {
      const table = tableNode.table
      const mappingClasses = new Set()
      for (const field of table.fields) {
        for (const mapping of field.mappings) if (mapping.className) mappingClasses.add(mapping.className)
      }
      const secondary = Array.from(mappingClasses).filter(className => className !== row.className).length
      const selected = selectedTableKey.value === table.key || selectedObjectKey.value === row.className
      const chipY = tableNode.y + 22
      chips.push({
        key: `chip:${table.key}:${row.className}`,
        tableKey: table.key,
        className: row.className,
        x: SEAM_X + 6,
        y: chipY,
        width: SEAM_W - 12,
        height: 28,
        label: `${table.mappedFieldCount} 字段`,
        target: row.cls.alias,
        more: secondary ? `+${secondary}` : '',
        selected,
        dim: tableNode.dim || row.objectNode.dim,
        title: `${table.tableName} → ${row.cls.alias}（${table.mappedFieldCount} 字段${secondary ? `，另有 ${secondary} 个对象` : ''}）`,
      })

      const x1 = tableNode.x + tableNode.width + 3
      const x2 = SEAM_X + 6
      const x3 = SEAM_X + SEAM_W - 6
      const x4 = row.objectNode.x - 3
      const y1 = tableNode.y + 22
      const y2 = row.objectNode.y + 22
      links.push({
        key: `link:${table.key}:${row.className}:left`,
        d: `M ${x1} ${y1} L ${x2} ${y1}`,
        strong: selected,
      })
      links.push({
        key: `link:${table.key}:${row.className}:right`,
        d: `M ${x3} ${chipY} C ${x3 + 20} ${chipY}, ${x4 - 20} ${y2}, ${x4} ${y2}`,
        strong: selected,
      })
    }
  }

  // 未映射表：中缝“未映射”条
  for (const node of unmappedNodes) {
    chips.push({
      key: `chip:unmapped:${node.key}`,
      tableKey: node.key,
      className: '',
      x: SEAM_X + 6,
      y: node.y + 22,
      width: SEAM_W - 12,
      height: 28,
      label: '未映射',
      target: '未建立对象',
      more: '',
      unmapped: true,
      selected: selectedTableKey.value === node.key,
      dim: node.dim,
      title: `${node.table.tableName} 还没有映射到对象`,
    })
  }

  return {
    rows,
    tableNodes: allTableNodes,
    objectNodes: allObjectNodes,
    unmappedNodes,
    unmappedHeadY,
    unmappedMoreY: y + 4,
    domainFrames,
    mappingChips: chips,
    mappingLinks: links,
    worldSize: { width: worldWidth, height: worldHeight },
  }
})

const tableNodes = computed(() => layout.value.tableNodes)
const objectNodes = computed(() => layout.value.objectNodes)
const unmappedNodes = computed(() => layout.value.unmappedNodes)
const unmappedHeadY = computed(() => layout.value.unmappedHeadY)
const unmappedMoreY = computed(() => layout.value.unmappedMoreY)
const domainFrames = computed(() => layout.value.domainFrames)
const mappingChips = computed(() => layout.value.mappingChips)
const mappingLinks = computed(() => layout.value.mappingLinks)

// ── 视图：画布 / 树 ───────────────────────────────────────────────
const viewMode = ref('canvas')
const treeLayoutRef = ref(null)
const treeFieldEls = new Map()
const treeAttrEls = new Map()
const treeLink = ref('')
const treeSourceGroups = computed(() => {
  const groups = new Map()
  for (const table of tables.value) {
    const name = table.datasourceName || '未命名数据来源'
    if (!groups.has(name)) groups.set(name, { name, tables: [] })
    groups.get(name).tables.push(table)
  }
  return [...groups.values()]
})
const treeOntologyGroups = computed(() => domains.value.map(domain => ({
  ...domain,
  classes: classes.value.filter(cls => cls.domainKey === domain.key),
})))

function setTreeFieldEl(key, el) {
  if (el) treeFieldEls.set(key, el)
  else treeFieldEls.delete(key)
}

function setTreeAttrEl(key, el) {
  if (el) treeAttrEls.set(key, el)
  else treeAttrEls.delete(key)
}

function mappedAttributeKey() {
  const mapping = selectedFieldContext.value?.field?.mappings?.[0]
  return mapping ? `${mapping.className}::${mapping.attributeName}` : ''
}

function treeObjectOpen(cls) {
  return Boolean(
    cls?.className
    && (cls.className === selectedObjectKey.value
      || cls.className === selectedFieldContext.value?.field?.mappings?.[0]?.className),
  )
}

function updateTreeLink() {
  const root = treeLayoutRef.value
  const fieldEl = treeFieldEls.get(selectedFieldKey.value)
  const attrEl = treeAttrEls.get(mappedAttributeKey())
  if (!root || !fieldEl || !attrEl) {
    treeLink.value = ''
    return
  }
  const rootRect = root.getBoundingClientRect()
  const fieldRect = fieldEl.getBoundingClientRect()
  const attrRect = attrEl.getBoundingClientRect()
  const x1 = fieldRect.right - rootRect.left
  const y1 = fieldRect.top + fieldRect.height / 2 - rootRect.top
  const x2 = attrRect.left - rootRect.left
  const y2 = attrRect.top + attrRect.height / 2 - rootRect.top
  const bend = Math.max(24, Math.abs(x2 - x1) * 0.35)
  treeLink.value = `M ${x1} ${y1} C ${x1 + bend} ${y1}, ${x2 - bend} ${y2}, ${x2} ${y2}`
}

function selectTreeTable(table) {
  selectTable(table)
  nextTick(updateTreeLink)
}

function selectTreeField(table, field) {
  selectField(table, field)
  nextTick(updateTreeLink)
}

function mapTreeTarget(cls, attribute) {
  if (selectedFieldKey.value) {
    applyTarget([cls.className, attribute.name])
    selectedAttributeKey.value = attribute.key || ''
    nextTick(updateTreeLink)
  } else {
    selectAttribute(cls, attribute)
  }
}

function mapTreeSelect(event) {
  const value = String(event?.target?.value || '')
  if (!value.includes('::')) return
  const [className, attributeName] = value.split('::')
  const cls = classes.value.find(item => item.className === className)
  const attribute = cls?.attributes.find(item => item.name === attributeName)
  if (cls && attribute) mapTreeTarget(cls, attribute)
}

watch([selectedFieldKey, selectedAttributeKey, selectedObjectKey, viewMode], () => {
  nextTick(updateTreeLink)
})
const worldSize = computed(() => layout.value.worldSize)
const worldStyle = computed(() => ({
  width: `${worldSize.value.width}px`,
  height: `${worldSize.value.height}px`,
  transform: `translate(${view.x}px, ${view.y}px) scale(${view.zoom})`,
}))

/* ── 选中上下文 ───────────────────────────────────────────────────── */
const selectedTableContext = computed(() => {
  const table = tables.value.find(item => item.key === selectedTableKey.value)
  return table ? { table } : null
})
const selectedObjectContext = computed(() => {
  const cls = classes.value.find(item => item.className === selectedObjectKey.value)
  return cls ? { cls } : null
})
const selectedFieldContext = computed(() => {
  const table = selectedTableContext.value?.table
  if (!table || !selectedFieldKey.value) return null
  const field = table.fields.find(item => item.key === selectedFieldKey.value)
  return field ? { table, field } : null
})
const selectedAttributeContext = computed(() => {
  const cls = selectedObjectContext.value?.cls
  if (!cls || !selectedAttributeKey.value) return null
  const attribute = cls.attributes.find(item => item.key === selectedAttributeKey.value)
  return attribute ? { cls, attribute } : null
})

const highlightFieldKeys = computed(() => {
  const keys = new Set()
  const attributeContext = selectedAttributeContext.value
  if (attributeContext) {
    attributeContext.attribute.sources.forEach(source => keys.add(source.fieldKey))
    return keys
  }
  if (selectedFieldContext.value) {
    keys.add(selectedFieldContext.value.field.key)
    return keys
  }
  if (selectedObjectContext.value) {
    selectedObjectContext.value.cls.attributes.forEach(attribute => {
      attribute.sources.forEach(source => keys.add(source.fieldKey))
    })
  }
  return keys
})

const highlightAttrKeys = computed(() => {
  const keys = new Set()
  if (selectedFieldContext.value) {
    selectedFieldContext.value.field.mappings.forEach(mapping => keys.add(mapping.attributeKey))
    return keys
  }
  const table = selectedTableContext.value?.table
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

function fieldRowClass(table, field) {
  const selected = selectedFieldKey.value === field.key
  const linked = highlightFieldKeys.value.has(field.key)
  const searchDim = Boolean(searchLower.value) && !fieldMatchesSearch(table, field)
  return {
    'is-selected': selected,
    'is-linked': linked && !selected,
    'is-ignored': field.status === 'ignored',
    'is-unmapped': field.status === 'unmapped',
    'is-search-dim': searchDim,
  }
}

function attrNodeClass(attribute) {
  const selected = selectedAttributeKey.value === attribute.key
  const linked = highlightAttrKeys.value.has(attribute.key)
  const searchDim = Boolean(searchLower.value) && !attributeMatchesSearch(attribute)
  return {
    'is-mapped': attribute.mapped,
    'is-unmapped': !attribute.mapped,
    'is-identity': attribute.isPrimaryKey || attribute.mappingType === 'identity',
    'is-selected': selected,
    'is-linked': linked && !selected,
    'is-search-dim': searchDim,
  }
}

/* ── 搜索 / 维度 ──────────────────────────────────────────────────── */
function tableMatchesSearch(table) {
  if (!searchLower.value) return true
  const own = `${table.tableName} ${table.alias} ${table.datasourceName} ${table.targetClassAliases.join(' ')}`.toLowerCase()
  if (own.includes(searchLower.value)) return true
  return table.fields.some(field => fieldMatchesSearch(table, field))
}
function fieldMatchesSearch(table, field) {
  if (!searchLower.value) return true
  if (tableMatchesSearch({ ...table, fields: [] })) return true
  const mappingText = field.mappings.map(mapping => `${mapping.classAlias}${mapping.attributeAlias}`).join(' ')
  return `${field.name} ${field.alias} ${field.type} ${field.comment} ${mappingText}`.toLowerCase().includes(searchLower.value)
}
function classMatchesSearch(cls) {
  if (!searchLower.value) return true
  const own = `${cls.alias} ${cls.className} ${cls.description}`.toLowerCase()
  if (own.includes(searchLower.value)) return true
  return cls.attributes.some(attribute => attributeMatchesSearch(attribute))
}
function attributeMatchesSearch(attribute) {
  if (!searchLower.value) return true
  return `${attribute.alias} ${attribute.name} ${attribute.type} ${attribute.description}`.toLowerCase().includes(searchLower.value)
}
function tableNodeDim(table) {
  if (!searchLower.value) return false
  return !tableMatchesSearch(table)
}
function objectNodeDim(cls) {
  if (!searchLower.value) return false
  return !classMatchesSearch(cls)
}
const searchMatchCount = computed(() => (searchLower.value ? tables.value.filter(tableMatchesSearch).length : 0))
const searchObjectMatchCount = computed(() => (searchLower.value ? classes.value.filter(classMatchesSearch).length : 0))

function focusUnmapped() {
  if (!unmappedTables.value.length) return
  viewScope.value = 'all'
  nextTick(() => {
    const node = unmappedNodes.value[0]
    if (node) {
      selectTable(node.table)
      nextTick(() => centerNodeList([node], node.y))
    }
  })
}

function focusSearchMatch() {
  if (!searchLower.value) return
  const table = tables.value.find(item => tableMatchesSearch(item))
  if (table) {
    if (viewScope.value === 'mapped' && !primaryClassByTable.value.get(table.key)) {
      viewScope.value = 'all'
      nextTick(() => selectTable(table))
      return
    }
    selectTable(table)
    return
  }
  const cls = orderedClasses.value.find(item => classMatchesSearch(item))
  if (cls) selectObject(cls)
}

/* ── 选中动作 ─────────────────────────────────────────────────────── */
const primaryClassByTableValue = primaryClassByTable

function firstTableOfClass(className) {
  return (primaryTablesByClass.value.get(className) || [])[0] || null
}

function selectTable(table, options = {}) {
  if (!table) return
  selectedTableKey.value = table.key
  const primary = primaryClassByTable.value.get(table.key)
    || table.targetClassNames[0]
    || ''
  selectedObjectKey.value = primary
  selectedFieldKey.value = ''
  selectedAttributeKey.value = ''
  inspectorOpen.value = true
  inspectorTab.value = 'mapping'
  if (!options.keepReview) reviewMode.value = ''
  void ensureTableSamples(table)
  definitionDraft.value = selectedObjectContext.value?.cls.description || ''
  resetAttributeEditor()
  if (options.center !== false) nextTick(() => centerSelected())
}

function selectObject(cls, options = {}) {
  if (!cls) return
  selectedObjectKey.value = cls.className
  const table = firstTableOfClass(cls.className)
  selectedTableKey.value = table?.key || ''
  selectedFieldKey.value = ''
  selectedAttributeKey.value = ''
  inspectorOpen.value = true
  inspectorTab.value = 'mapping'
  if (!options.keepReview) reviewMode.value = ''
  if (table) void ensureTableSamples(table)
  definitionDraft.value = cls.description || ''
  resetAttributeEditor()
  if (options.center !== false) nextTick(() => centerSelected())
}

function selectField(table, field) {
  if (!table || !field) return
  selectedTableKey.value = table.key
  selectedObjectKey.value = field.mappings[0]?.className
    || primaryClassByTable.value.get(table.key)
    || ''
  selectedFieldKey.value = field.key
  selectedAttributeKey.value = ''
  inspectorOpen.value = true
  inspectorTab.value = 'mapping'
  void ensureTableSamples(table)
  resetAttributeEditor()
  nextTick(() => {
    centerSelection()
    scheduleFieldLinks()
  })
}

function selectAttribute(cls, attribute) {
  if (!cls || !attribute) return
  selectedObjectKey.value = cls.className
  selectedAttributeKey.value = attribute.key
  selectedFieldKey.value = ''
  const sourceTable = attribute.sources[0]?.tableKey
  selectedTableKey.value = sourceTable || firstTableOfClass(cls.className)?.key || ''
  inspectorOpen.value = true
  inspectorTab.value = 'mapping'
  if (selectedTableKey.value) {
    const table = tables.value.find(item => item.key === selectedTableKey.value)
    if (table) void ensureTableSamples(table)
  }
  resetAttributeEditor()
  nextTick(() => {
    centerSelection()
    scheduleFieldLinks()
  })
}

function selectMappingChip(chip) {
  if (!chip) return
  if (chip.objectOnly) {
    const cls = classes.value.find(item => item.className === chip.className)
    if (cls) selectObject(cls)
    return
  }
  const table = tables.value.find(item => item.key === chip.tableKey)
  if (!table) return
  if (chip.className) {
    selectTable(table)
    selectedObjectKey.value = chip.className
    nextTick(() => centerSelected())
  } else {
    selectTable(table)
  }
}

function centerNodeList(nodes, fallbackTop = 0) {
  if (!nodes.length) return
  const viewport = viewportRef.value
  if (!viewport) return
  const minX = Math.min(...nodes.map(node => node.x), SEAM_X)
  const maxX = Math.max(...nodes.map(node => node.x + node.width), SEAM_X + SEAM_W)
  const minY = Math.min(...nodes.map(node => node.y), fallbackTop)
  const maxY = Math.max(...nodes.map(node => node.y + node.height), fallbackTop + 100)
  const rect = viewport.getBoundingClientRect()
  const width = Math.max(maxX - minX, 1)
  const height = Math.max(maxY - minY, 1)
  const zoom = clamp(Math.min((rect.width - 90) / width, (rect.height - 90) / height), 0.5, 1.12)
  view.zoom = zoom
  view.x = rect.width / 2 - (minX + width / 2) * zoom
  view.y = rect.height / 2 - (minY + height / 2) * zoom
  // 第一行没有更上面的内容时，不要把它居中留出半屏空白，贴着顶部放。
  if (minY <= TOP_Y + 4) {
    const topScreen = minY * zoom + view.y
    if (topScreen > 84) view.y -= topScreen - 84
  }
  scheduleFieldLinks()
}

function centerSelected() {
  const unmappedNode = layout.value.unmappedNodes.find(node => node.key === selectedTableKey.value)
  if (unmappedNode) {
    centerNodeList([unmappedNode], unmappedNode.y)
    return
  }
  const row = layout.value.rows.find(item => (
    selectedTableKey.value && item.tables.some(node => node.key === selectedTableKey.value)
  ) || (selectedObjectKey.value && item.className === selectedObjectKey.value))
  if (!row) return
  centerNodeList([...row.tables, row.objectNode].filter(Boolean), row.y)
}

/** 字段映射到非主对象时，表格和对象不在同一行：同时取景，保证连线两端都可见。 */
function centerSelection() {
  const tableNode = tableNodes.value.find(node => node.key === selectedTableKey.value)
  const objectNode = objectNodes.value.find(node => node.className === selectedObjectKey.value)
  if (tableNode && objectNode) {
    centerNodeList([tableNode, objectNode], Math.min(tableNode.y, objectNode.y))
    return
  }
  centerSelected()
}

/* ── 画布缩放/平移/拖动 ───────────────────────────────────────────── */
function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value))
}
function zoomBy(factor) {
  const viewport = viewportRef.value
  if (!viewport) return
  const rect = viewport.getBoundingClientRect()
  const next = clamp(view.zoom * factor, 0.24, 1.8)
  const cx = rect.width / 2
  const cy = rect.height / 2
  const wx = (cx - view.x) / view.zoom
  const wy = (cy - view.y) / view.zoom
  view.zoom = next
  view.x = cx - wx * next
  view.y = cy - wy * next
  scheduleFieldLinks()
}
function onWheel(event) {
  const viewport = viewportRef.value
  if (!viewport) return
  const rect = viewport.getBoundingClientRect()
  const px = event.clientX - rect.left
  const py = event.clientY - rect.top
  const factor = event.deltaY < 0 ? 1.1 : 0.9
  const next = clamp(view.zoom * factor, 0.24, 1.8)
  const wx = (px - view.x) / view.zoom
  const wy = (py - view.y) / view.zoom
  view.zoom = next
  view.x = px - wx * next
  view.y = py - wy * next
  scheduleFieldLinks()
}

let interactionCleanup = null
function beginInteraction(onMove, onEnd) {
  const move = event => onMove(event)
  const end = event => {
    window.removeEventListener('mousemove', move)
    window.removeEventListener('mouseup', end)
    interactionCleanup = null
    onEnd?.(event)
  }
  window.addEventListener('mousemove', move)
  window.addEventListener('mouseup', end)
  interactionCleanup = () => {
    window.removeEventListener('mousemove', move)
    window.removeEventListener('mouseup', end)
  }
}

function startPan(event) {
  if (event.button !== 0 && event.button !== 1) return
  if (event.target.closest('.v3-table-card')
    || event.target.closest('.v3-object-card')
    || event.target.closest('.v3-map-chip')
    || event.target.closest('.v3-hud')) return
  event.preventDefault()
  const sx = event.clientX
  const sy = event.clientY
  const ox = view.x
  const oy = view.y
  let moved = false
  beginInteraction((moveEvent) => {
    const dx = moveEvent.clientX - sx
    const dy = moveEvent.clientY - sy
    if (Math.abs(dx) + Math.abs(dy) > 3) moved = true
    view.x = ox + dx
    view.y = oy + dy
    scheduleFieldLinks()
  }, () => {
    if (!moved) clearSelection()
  })
}

function startNodeDrag(kind, node, event, onSelect) {
  if (event.button !== 0) return
  if (searchLower.value) return
  event.preventDefault()
  event.stopPropagation()
  const sx = event.clientX
  const sy = event.clientY
  const sourceX = kind === 'table' ? (tableOffsets.value[node.key]?.dx || 0) : (objectOffsets.value[node.key]?.dx || 0)
  const sourceY = kind === 'table' ? (tableOffsets.value[node.key]?.dy || 0) : (objectOffsets.value[node.key]?.dy || 0)
  const zoom = view.zoom
  let moved = false
  beginInteraction((moveEvent) => {
    const dx = (moveEvent.clientX - sx) / zoom
    const dy = (moveEvent.clientY - sy) / zoom
    if (Math.abs(dx) + Math.abs(dy) > 4) moved = true
    if (kind === 'table') {
      tableOffsets.value = {
        ...tableOffsets.value,
        [node.key]: { dx: sourceX + dx, dy: sourceY + dy },
      }
    } else {
      objectOffsets.value = {
        ...objectOffsets.value,
        [node.key]: { dx: sourceX + dx, dy: sourceY + dy },
      }
    }
    scheduleFieldLinks()
  }, () => {
    if (!moved) onSelect?.()
  })
}

function resetLayout() {
  tableOffsets.value = {}
  objectOffsets.value = {}
  nextTick(() => {
    centerSelected()
    scheduleFieldLinks()
  })
}

function fitCanvas() {
  const viewport = viewportRef.value
  if (!viewport) return
  const nodes = [...tableNodes.value, ...objectNodes.value, ...unmappedNodes.value]
  if (!nodes.length) return
  const minX = Math.min(...nodes.map(node => node.x), SEAM_X)
  const minY = Math.min(...nodes.map(node => node.y), TOP_Y)
  const maxX = Math.max(...nodes.map(node => node.x + node.width), SEAM_X + SEAM_W)
  const maxY = Math.max(...nodes.map(node => node.y + node.height), layout.value.unmappedMoreY || 0)
  const width = Math.max(maxX - minX, 1)
  const height = Math.max(maxY - minY, 1)
  const rect = viewport.getBoundingClientRect()
  const zoom = clamp(Math.min((rect.width - 60) / width, (rect.height - 60) / height), 0.2, 1.1)
  view.zoom = zoom
  view.x = (rect.width - width * zoom) / 2 - minX * zoom
  view.y = (rect.height - height * zoom) / 2 - minY * zoom
  scheduleFieldLinks()
}

function toggleInspector() {
  inspectorOpen.value = !inspectorOpen.value
  nextTick(() => {
    centerSelected()
    scheduleFieldLinks()
  })
}

/* ── 字段 → 属性 连线（屏幕坐标，覆盖在画布上） ─────────────────── */
const tableEls = new Map()
const objectEls = new Map()
const fieldEls = new Map()
const attrEls = new Map()
function setTableEl(key, el) { if (el) tableEls.set(key, el); else tableEls.delete(key) }
function setObjectEl(key, el) { if (el) objectEls.set(key, el); else objectEls.delete(key) }
function setFieldEl(key, el) { if (el) fieldEls.set(key, el); else fieldEls.delete(key) }
function setAttrEl(key, el) { if (el) attrEls.set(key, el); else attrEls.delete(key) }

const fieldLinks = ref([])
let linkFrame = 0
function scheduleFieldLinks() {
  if (linkFrame) return
  linkFrame = requestAnimationFrame(() => {
    linkFrame = 0
    updateFieldLinks()
  })
}
function updateFieldLinks() {
  const viewport = viewportRef.value
  if (!viewport) {
    fieldLinks.value = []
    return
  }
  const container = viewport.getBoundingClientRect()
  const links = []
  const fieldContext = selectedFieldContext.value
  if (fieldContext) {
    const fieldEl = fieldEls.get(fieldContext.field.key)
    for (const mapping of fieldContext.field.mappings) {
      const attrEl = attrEls.get(mapping.attributeKey)
      if (!fieldEl || !attrEl) continue
      const fr = fieldEl.getBoundingClientRect()
      const ar = attrEl.getBoundingClientRect()
      const x1 = fr.right - container.left
      const y1 = fr.top - container.top + fr.height / 2
      const x2 = ar.left - container.left
      const y2 = ar.top - container.top + ar.height / 2
      const curve = Math.max(30, Math.abs(x2 - x1) / 2)
      links.push({
        key: `${fieldContext.field.key}-${mapping.attributeKey}`,
        d: `M ${x1} ${y1} C ${x1 + curve} ${y1}, ${x2 - curve} ${y2}, ${x2} ${y2}`,
      })
    }
  }
  const attributeContext = selectedAttributeContext.value
  if (attributeContext) {
    const attrEl = attrEls.get(attributeContext.attribute.key)
    for (const source of attributeContext.attribute.sources) {
      const fieldEl = fieldEls.get(source.fieldKey)
      if (!fieldEl || !attrEl) continue
      const fr = fieldEl.getBoundingClientRect()
      const ar = attrEl.getBoundingClientRect()
      const x1 = fr.right - container.left
      const y1 = fr.top - container.top + fr.height / 2
      const x2 = ar.left - container.left
      const y2 = ar.top - container.top + ar.height / 2
      const curve = Math.max(30, Math.abs(x2 - x1) / 2)
      links.push({
        key: `${source.fieldKey}-${attributeContext.attribute.key}`,
        d: `M ${x1} ${y1} C ${x1 + curve} ${y1}, ${x2 - curve} ${y2}, ${x2} ${y2}`,
      })
    }
  }
  fieldLinks.value = links
}

/* ── 提示 / 动作 ──────────────────────────────────────────────────── */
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

watch(selectedFieldContext, (context) => {
  const mapping = context?.field?.mappings?.[0]
  draftTarget.value = mapping ? [mapping.className, mapping.attributeName] : []
}, { immediate: true })

function applyTarget(value) {
  const context = selectedFieldContext.value
  if (!context || !Array.isArray(value) || value.length < 2) return
  const [className, attributeName] = value
  overrides.value = {
    ...overrides.value,
    [context.field.key]: { className, attributeName },
  }
  const cls = classes.value.find(item => item.className === className)
  const attribute = cls?.attributes.find(item => item.name === attributeName)
  selectedObjectKey.value = className
  message.success(`原型演示：${context.field.name} 已临时改为映射到 ${cls?.alias || className}.${attribute?.alias || attributeName}`)
  nextTick(() => {
    centerSelection()
    scheduleFieldLinks()
  })
}
function ignoreSelectedField() {
  const context = selectedFieldContext.value
  if (!context) return
  overrides.value = { ...overrides.value, [context.field.key]: { ignored: true } }
  const primary = primaryClassByTable.value.get(context.table.key) || ''
  selectedObjectKey.value = primary
  message.success(`原型演示：${context.field.name} 在本页临时标记为忽略`)
  nextTick(centerSelected)
}
function revertSelectedField() {
  const context = selectedFieldContext.value
  if (!context) return
  const next = { ...overrides.value }
  delete next[context.field.key]
  overrides.value = next
  selectedObjectKey.value = primaryClassByTable.value.get(context.table.key) || ''
  message.info('已还原为原始映射')
  nextTick(centerSelected)
}
function confirmSelectedField() {
  const context = selectedFieldContext.value
  if (!context) return
  const mapping = context.field.mappings[0]
  message.success(mapping
    ? `已确认：${context.field.name} → ${mapping.classAlias}.${mapping.attributeAlias}（原型演示）`
    : `已确认：${context.field.name} 保持未映射（原型演示）`)
}

function openInspectorMapping() {
  inspectorOpen.value = true
  inspectorTab.value = 'mapping'
}
function openSampleFor(table, full = false) {
  if (!table) return
  selectedTableKey.value = table.key
  const primary = primaryClassByTable.value.get(table.key)
  if (primary) selectedObjectKey.value = primary
  selectedFieldKey.value = ''
  selectedAttributeKey.value = ''
  inspectorOpen.value = true
  inspectorTab.value = full ? 'sample' : 'sample'
  void ensureTableSamples(table)
  nextTick(() => {
    centerSelected()
    scheduleFieldLinks()
  })
}

/* ── 定义编辑 ─────────────────────────────────────────────────────── */
function resetDefinitionDraft() {
  definitionDraft.value = selectedObjectContext.value?.cls.description || ''
}
function saveDefinition() {
  const cls = selectedObjectContext.value?.cls
  if (!cls) return
  editedDescriptions.value = { ...editedDescriptions.value, [cls.className]: definitionDraft.value.trim() }
  message.success('对象定义已更新（原型演示，不写回本体）')
}
function startEditAttribute(attribute) {
  if (!attribute) return
  inspectorOpen.value = true
  inspectorTab.value = 'definition'
  editingAttributeKey.value = attribute.key
  attributeDraft.value = attribute.description || ''
}
function cancelEditAttribute() {
  editingAttributeKey.value = ''
  attributeDraft.value = ''
}
function resetAttributeEditor() {
  editingAttributeKey.value = ''
  attributeDraft.value = ''
}
function saveAttributeDescription(attribute) {
  if (!attribute) return
  editedAttributeDescriptions.value = {
    ...editedAttributeDescriptions.value,
    [attribute.key]: attributeDraft.value.trim(),
  }
  message.success('属性描述已更新（原型演示，不写回本体）')
  cancelEditAttribute()
}

watch(selectedObjectContext, (context) => {
  definitionDraft.value = context?.cls?.description || ''
  resetAttributeEditor()
}, { immediate: true })

/* ── 逐表 / 逐对象确认 ───────────────────────────────────────────── */
const reviewPercent = computed(() => {
  if (!reviewKeys.value.length) return 0
  return Math.round(((reviewIndex.value + 1) / reviewKeys.value.length) * 100)
})
const reviewCurrentLabel = computed(() => {
  if (reviewMode.value === 'table') {
    const key = reviewKeys.value[reviewIndex.value]
    const table = tables.value.find(item => item.key === key)
    return table ? `${table.tableName}${table.targetClassAliases.length ? ` → ${table.targetClassAliases.join('、')}` : ''}` : ''
  }
  const className = reviewKeys.value[reviewIndex.value]
  const cls = classes.value.find(item => item.className === className)
  return cls ? `${cls.alias}（${cls.className}）` : ''
})

function startTableReview() {
  const keys = mappedTables.value.map(table => table.key)
  if (!keys.length) {
    message.info('当前没有已映射的表')
    return
  }
  reviewMode.value = 'table'
  reviewKeys.value = keys
  const firstUnconfirmed = keys.findIndex(key => !isTableConfirmed(key))
  reviewIndex.value = firstUnconfirmed >= 0 ? firstUnconfirmed : 0
  selectTable(tables.value.find(table => table.key === keys[reviewIndex.value]), { keepReview: true })
}
function startTableReviewAt(table) {
  if (!table) return
  const keys = mappedTables.value.map(item => item.key)
  const index = keys.indexOf(table.key)
  reviewMode.value = 'table'
  reviewKeys.value = keys
  reviewIndex.value = index >= 0 ? index : 0
  selectTable(table, { keepReview: true })
}
function startObjectReviewAt(cls) {
  if (!cls) return
  const keys = orderedClasses.value.map(item => item.className)
  const index = keys.indexOf(cls.className)
  reviewMode.value = 'object'
  reviewKeys.value = keys
  reviewIndex.value = index >= 0 ? index : 0
  selectObject(cls, { keepReview: true })
}
function reviewPrev() {
  if (reviewIndex.value <= 0) return
  reviewIndex.value -= 1
  syncReviewSelection()
}
function reviewNext() {
  if (reviewIndex.value >= reviewKeys.value.length - 1) return
  reviewIndex.value += 1
  syncReviewSelection()
}
function syncReviewSelection() {
  if (reviewMode.value === 'table') {
    const table = tables.value.find(item => item.key === reviewKeys.value[reviewIndex.value])
    if (table) selectTable(table, { keepReview: true })
    return
  }
  const cls = classes.value.find(item => item.className === reviewKeys.value[reviewIndex.value])
  if (cls) selectObject(cls, { keepReview: true })
}
function reviewConfirm() {
  if (reviewMode.value === 'table') {
    const key = reviewKeys.value[reviewIndex.value]
    const table = tables.value.find(item => item.key === key)
    if (key && !isTableConfirmed(key)) confirmedTableKeys.value = [...confirmedTableKeys.value, key]
    message.success(`已确认「${table?.tableName || key}」的映射（原型演示，不写回本体）`)
    const next = reviewKeys.value.findIndex((item, index) => index > reviewIndex.value && !isTableConfirmed(item))
    if (next >= 0) {
      reviewIndex.value = next
      syncReviewSelection()
    } else {
      reviewMode.value = ''
      message.success('所有表都确认完了（原型演示）')
    }
    return
  }
  const className = reviewKeys.value[reviewIndex.value]
  const cls = classes.value.find(item => item.className === className)
  if (className && !isObjectConfirmed(className)) confirmedObjectKeys.value = [...confirmedObjectKeys.value, className]
  message.success(`已确认对象「${cls?.alias || className}」（原型演示，不写回本体）`)
  const next = reviewKeys.value.findIndex((item, index) => index > reviewIndex.value && !isObjectConfirmed(item))
  if (next >= 0) {
    reviewIndex.value = next
    syncReviewSelection()
  } else {
    reviewMode.value = ''
    message.success('所有对象都确认完了（原型演示）')
  }
}

/* ── 确认状态 / 重置 ──────────────────────────────────────────────── */
function isTableConfirmed(key) {
  return confirmedTableKeys.value.includes(key)
}
function isObjectConfirmed(key) {
  return confirmedObjectKeys.value.includes(key)
}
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
  resetAttributeEditor()
  if (withToast) message.info('已重置本页所有临时改动（原型演示）')
}

/* ── 样例懒加载 ───────────────────────────────────────────────────── */
function applyTableSamples(tableKey, preview) {
  const table = dataset.value?.tables?.find(item => item.key === tableKey)
  if (!table) return
  const columns = Array.isArray(preview?.columns) ? preview.columns : []
  const rows = Array.isArray(preview?.rows) ? preview.rows : []
  const samples = buildFieldSamples(columns, rows)
  table.sampleColumns = columns.length ? columns : table.fields.map(field => field.name)
  table.sampleRows = rows.slice(0, 10)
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

/* ── 辅助展示 ─────────────────────────────────────────────────────── */
const inspectorSampleTable = computed(() => {
  if (selectedTableContext.value?.table) return selectedTableContext.value.table
  const cls = selectedObjectContext.value?.cls
  if (!cls) return null
  const table = firstTableOfClass(cls.className)
  return table || null
})
const inspectorTabs = computed(() => [
  ...(walkthrough.value
    ? [{ key: 'walkthrough', label: '本批确认', count: walkthroughItems.value.filter(item => ['pending', 'deferred'].includes(item.status)).length }]
    : []),
  { key: 'mapping', label: '字段映射', count: selectedTableContext.value?.table.fieldCount || selectedObjectContext.value?.cls.attributes.length || 0 },
  { key: 'sample', label: '样例数据', count: inspectorSampleTable.value?.sampleRows?.length || 0 },
  { key: 'definition', label: '定义描述', count: selectedObjectContext.value?.cls.attributes.length || 0 },
  { key: 'suggestions', label: '建议待办', count: suggestionItems.value.length || 0 },
])
const inspectorTitle = computed(() => {
  const table = selectedTableContext.value?.table
  const cls = selectedObjectContext.value?.cls
  if (table && cls) return `${table.tableName} → ${cls.alias}`
  if (table) return `${table.tableName}（未映射对象）`
  if (cls) return `${cls.alias}（${cls.className}）`
  return '对照面板'
})
const inspectorSubtitle = computed(() => {
  const table = selectedTableContext.value?.table
  const cls = selectedObjectContext.value?.cls
  if (table && cls) {
    return `${table.mappedFieldCount}/${table.fieldCount} 字段 · ${cls.mappedAttributeCount}/${cls.attributes.length} 属性`
  }
  if (table) return `${table.fieldCount} 字段 · 未映射`
  if (cls) return `${cls.mappedAttributeCount}/${cls.attributes.length} 属性`
  return '点左侧表 / 右侧对象开始'
})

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
function attributeTitle(attribute) {
  const parts = [attribute.alias, attribute.description].filter(Boolean)
  if (attribute.sources.length) {
    parts.push(`来源：${attribute.sources.slice(0, 2).map(source => `${source.tableName}.${source.fieldName}`).join('、')}`)
  }
  return parts.join(' · ')
}
function nodeStyle(node) {
  return {
    left: `${node.x}px`,
    top: `${node.y}px`,
    width: `${node.width}px`,
    height: `${node.height}px`,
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

const suggestionItems = computed(() => {
  const items = []
  const table = selectedTableContext.value?.table
  const cls = selectedObjectContext.value?.cls
  if (table) {
    if (table.unmappedFieldCount) {
      items.push({
        key: 'table-unmapped',
        tag: '字段',
        tone: 'warning',
        title: `${table.tableName} 有 ${table.unmappedFieldCount} 个字段未映射`,
        detail: '在“字段映射”里逐行确认，或选中字段后改派 / 忽略。',
        action: () => { inspectorTab.value = 'mapping' },
        actionLabel: '去处理字段',
      })
    }
    if (!table.targetClassAliases.length) {
      items.push({
        key: 'table-no-object',
        tag: '表',
        tone: 'danger',
        title: `${table.tableName} 还没有映射到任何对象`,
        detail: '确认这张表是否属于建模范围；需要新对象时从字段映射里选目标属性。',
        action: () => { inspectorTab.value = 'mapping' },
        actionLabel: '看字段',
      })
    }
    if (table.ignoredFieldCount) {
      items.push({
        key: 'table-ignored',
        tag: '忽略',
        tone: 'muted',
        title: `${table.ignoredFieldCount} 个字段已忽略`,
        detail: '确认这些忽略是有意为之（字典 / 审计字段等），避免把业务字段漏掉。',
        action: null,
      })
    }
  }
  if (cls) {
    const noSource = cls.attributes.filter(attribute => !attribute.mapped)
    if (noSource.length) {
      items.push({
        key: 'object-no-source',
        tag: '属性',
        tone: 'warning',
        title: `${cls.alias} 有 ${noSource.length} 个属性没有来源字段`,
        detail: '可能是本体需要的派生属性，也可能需要从别的表补字段。',
        action: () => { inspectorTab.value = 'definition' },
        actionLabel: '看属性定义',
      })
    }
  }
  if (unmappedTables.value.length) {
    items.push({
      key: 'unmapped-tables',
      tag: '范围',
      tone: 'info',
      title: `还有 ${unmappedTables.value.length} 张表未建立对象`,
      detail: '切到“全部表”查看未映射表，判断是忽略、合并还是新建对象。',
      action: focusUnmapped,
      actionLabel: '去处理未映射表',
    })
  }
  return items
})

/* ── 数据加载 ─────────────────────────────────────────────────────── */
function clearSelection() {
  selectedTableKey.value = ''
  selectedObjectKey.value = ''
  selectedFieldKey.value = ''
  selectedAttributeKey.value = ''
  scheduleFieldLinks()
}

function resetViewScope() {
  viewScope.value = mappedTables.value.length ? 'mapped' : 'all'
}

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
    reviewMode.value = ''
    tableOffsets.value = {}
    objectOffsets.value = {}
    inspectorOpen.value = true
    inspectorTab.value = 'mapping'
    nextTick(() => {
      viewScope.value = mappedTables.value.length ? 'mapped' : 'all'
      const firstTable = mappedTables.value[0] || tables.value[0]
      if (firstTable) {
        selectedTableKey.value = firstTable.key
        selectedObjectKey.value = primaryClassByTable.value.get(firstTable.key) || firstTable.targetClassNames[0] || ''
        selectedFieldKey.value = ''
        selectedAttributeKey.value = ''
        void ensureTableSamples(firstTable)
        nextTick(() => {
          centerSelected()
          scheduleFieldLinks()
        })
      }
    })
    void prefetchSamples(token)
    void refreshWalkthrough()
  } catch (error) {
    if (token !== loadToken) return
    console.warn('[manual-canvas-v3] 加载失败：', error)
    message.error('原型数据加载失败，已切到内置演示数据')
  } finally {
    if (token === loadToken) {
      loading.value = false
      nextTick(scheduleFieldLinks)
    }
  }
}

watch(
  () => [props.open, String(props.projectId || '')],
  ([open, projectId]) => {
    if (!open) return
    if (!dataset.value || loadedProjectId.value !== projectId) loadData()
    else void refreshWalkthrough()
    nextTick(() => {
      scheduleFieldLinks()
      searchInputRef.value?.focus?.()
    })
  },
  { immediate: true },
)

watch(viewScope, () => {
  nextTick(() => {
    if (selectedTableKey.value && !scopeTables.value.some(table => table.key === selectedTableKey.value)) {
      const first = scopeTables.value[0]
      if (first) selectTable(first)
    } else {
      centerSelected()
    }
    scheduleFieldLinks()
  })
})

watch([searchText, selectedFieldKey, selectedAttributeKey, selectedTableKey, selectedObjectKey, inspectorOpen], () => {
  nextTick(() => {
    scheduleFieldLinks()
  })
})

watch([() => view.x, () => view.y, () => view.zoom], () => {
  scheduleFieldLinks()
})

watch(inspectorTab, (tab) => {
  if (tab === 'sample' && inspectorSampleTable.value) {
    void ensureTableSamples(inspectorSampleTable.value)
  }
})

/* ── 生命周期 / 快捷键 ───────────────────────────────────────────── */
const searchHotkey = event => {
  if (!props.open) return
  if (event.key === 'Escape') {
    if (reviewMode.value) {
      reviewMode.value = ''
      return
    }
    if (inspectorOpen.value && (selectedTableKey.value || selectedObjectKey.value)) {
      clearSelection()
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
const resizeHandler = () => scheduleFieldLinks()
onMounted(() => {
  window.addEventListener('keydown', searchHotkey)
  window.addEventListener('resize', resizeHandler)
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', searchHotkey)
  window.removeEventListener('resize', resizeHandler)
  interactionCleanup?.()
  if (linkFrame) cancelAnimationFrame(linkFrame)
})

function handleClose() {
  if (loading.value) return
  if (aiDrawerOpen.value) closeBatchAi()
  emit('update:open', false)
  emit('close')
}
</script>

<style scoped>
/* ── 外壳 ─────────────────────────────────────────────────────────── */
.v3-overlay {
  position: fixed;
  inset: 0;
  z-index: 1000;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 14px;
  background: rgba(15, 23, 42, 0.46);
  backdrop-filter: blur(3px);
}
.v3-dialog,
.v3-dialog * {
  box-sizing: border-box;
}
.v3-overlay.is-page {
  padding: 0;
  background: #f4f6fa;
  backdrop-filter: none;
}
.v3-dialog.is-page {
  width: 100vw;
  height: 100vh;
  max-width: none;
  max-height: none;
  border-radius: 0;
  box-shadow: none;
}.v3-dialog {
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
.v3-head {
  flex: none;
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 11px 16px;
  background: #fff;
  border-bottom: 1px solid #e5e7eb;
}
.v3-head-title { display: flex; align-items: center; gap: 11px; min-width: 0; }
.v3-mark {
  display: inline-flex; align-items: center; justify-content: center;
  width: 36px; height: 36px; flex: none; border-radius: 10px;
  color: #fff; font-size: 18px;
  background: linear-gradient(135deg, #3b82f6, #6366f1);
  box-shadow: 0 6px 16px rgba(59, 130, 246, 0.3);
}
.v3-head-copy { min-width: 0; }
.v3-head-line { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
.v3-head-line strong { font-size: 15.5px; color: #0f172a; }
.v3-head-copy p {
  margin: 2px 0 0; font-size: 11px; color: #64748b;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.v3-proto {
  padding: 1px 7px; border-radius: 999px; font-size: 10px;
  color: #1d4ed8; background: #eff6ff; border: 1px solid #bfdbfe;
}
.v3-demo {
  padding: 1px 7px; border-radius: 999px; font-size: 10px;
  color: #b45309; background: #fffbeb; border: 1px solid #fde68a;
}
.v3-search { width: 250px; flex: none; }
.v3-search :deep(.ant-input) { border-radius: 8px; background: #f8fafc; }
.v3-metrics { margin-left: auto; display: flex; align-items: center; gap: 14px; flex: none; }
.v3-metric { display: flex; align-items: baseline; gap: 4px; font-size: 10.5px; color: #64748b; }
.v3-metric b { font-size: 16px; color: #0f172a; font-variant-numeric: tabular-nums; }
.v3-icon-btn {
  display: inline-flex; align-items: center; justify-content: center;
  width: 28px; height: 28px; flex: none;
  border: 1px solid #e2e8f0; border-radius: 8px; background: #fff;
  color: #64748b; cursor: pointer;
}
.v3-icon-btn:hover { color: #0f172a; border-color: #cbd5e1; background: #f8fafc; }

/* ── 工具栏 ───────────────────────────────────────────────────────── */
.v3-toolbar {
  flex: none; display: flex; align-items: center; flex-wrap: wrap;
  gap: 10px; row-gap: 6px; padding: 6px 16px;
  background: #fff; border-bottom: 1px solid #eef2f7;
}
.v3-scope { display: inline-flex; gap: 3px; padding: 2px; border-radius: 8px; background: #f1f5f9; }
.v3-scope-btn {
  display: inline-flex; align-items: center; gap: 5px;
  padding: 3px 9px; border: none; border-radius: 6px;
  background: transparent; color: #64748b; font-size: 11px; cursor: pointer;
}
.v3-scope-btn em { font-style: normal; font-size: 9.5px; padding: 0 5px; border-radius: 999px; background: #e2e8f0; color: #64748b; }
.v3-scope-btn.is-active { background: #fff; color: #1d4ed8; box-shadow: 0 1px 3px rgba(15,23,42,.12); }
.v3-scope-btn.is-active em { background: #dbeafe; color: #1d4ed8; }
.v3-toolbar-note {
  max-width: 280px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  padding: 2px 7px; border-radius: 6px; font-size: 10.5px;
  color: #b45309; background: #fffbeb; border: 1px solid #fde68a;
}
.v3-sample-status {
  display: inline-flex; align-items: center; gap: 4px;
  padding: 2px 7px; border-radius: 6px; font-size: 10.5px;
  color: #1d4ed8; background: #eff6ff; border: 1px solid #bfdbfe;
}
.v3-search-hint { font-size: 10.5px; color: #64748b; white-space: nowrap; }
.v3-view-toggle {
  display: inline-flex; padding: 2px; border-radius: 7px;
  background: #f1f5f9; border: 1px solid #e2e8f0;
}
.v3-view-toggle button {
  border: none; border-radius: 5px; padding: 3px 9px;
  background: transparent; color: #64748b; font-size: 10px; cursor: pointer;
}
.v3-view-toggle button.is-active { background: #fff; color: #1d4ed8; box-shadow: 0 1px 3px rgba(15, 23, 42, .1); }

.v3-tree-layout {
  position: relative; flex: 1 1 auto; min-height: 0; margin: 0 8px 8px;
  display: grid; grid-template-columns: minmax(0, 1.15fr) minmax(220px, .72fr) minmax(0, 1.35fr);
  gap: 8px;
}
.v3-tree-column {
  min-width: 0; overflow: auto; border: 1px solid #dbe3ee; border-radius: 10px;
  background: #fff;
}
.v3-tree-head {
  position: sticky; top: 0; z-index: 2;
  display: flex; align-items: center; gap: 6px; padding: 7px 9px;
  border-bottom: 1px solid #e2e8f0; background: #f8fafc;
  color: #334155; font-size: 10px; font-weight: 600;
}
.v3-tree-head em { margin-left: auto; color: #94a3b8; font-style: normal; font-weight: 400; font-size: 8.5px; }
.v3-tree-group { padding: 4px 6px 6px; }
.v3-tree-group-title {
  display: flex; align-items: center; gap: 5px;
  padding: 5px 4px 3px; color: #64748b; font-size: 9px; font-weight: 600;
}
.v3-tree-group-title i { width: 6px; height: 6px; border-radius: 50%; }
.v3-tree-table, .v3-tree-object { margin: 2px 0; border-radius: 7px; background: #f8fafc; }
.v3-tree-table summary, .v3-tree-object summary {
  display: flex; align-items: center; gap: 5px; cursor: pointer;
  padding: 5px 6px; color: #1e293b; font-size: 9.5px;
}
.v3-tree-table summary em, .v3-tree-object summary em {
  color: #94a3b8; font-style: normal; font-size: 8px;
}
.v3-tree-table summary small, .v3-tree-object summary small { margin-left: auto; color: #94a3b8; font-size: 8px; }
.v3-tree-field, .v3-tree-attr {
  display: flex; align-items: center; gap: 4px; width: calc(100% - 8px); margin: 1px 4px;
  padding: 2px 4px; border: none; border-radius: 4px; background: #fff;
  color: #334155; font-size: 8.5px; text-align: left; cursor: pointer;
}
.v3-tree-field:hover, .v3-tree-attr:hover { background: #eef2ff; }
.v3-tree-field.is-selected, .v3-tree-attr.is-selected { background: #dbeafe; color: #1d4ed8; }
.v3-tree-field.is-ignored { opacity: .5; }
.v3-tree-field i { width: 5px; height: 5px; border-radius: 50%; background: #cbd5e1; }
.v3-tree-field i.is-mapped { background: #10b981; }
.v3-tree-field i.is-unmapped { background: #f59e0b; }
.v3-tree-field span, .v3-tree-attr span { flex: 0 0 auto; max-width: 42%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.v3-tree-field em, .v3-tree-attr em { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #94a3b8; font-style: normal; font-size: 7.5px; }
.v3-tree-field b { flex: 0 0 auto; max-width: 26%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #64748b; font-weight: 400; font-size: 7.5px; }
.v3-tree-field small { flex: 0 0 auto; max-width: 32%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #047857; font-size: 7.5px; }
.v3-tree-attr b { flex: none; color: #047857; font-size: 7px; }
.v3-tree-attr.is-mapped { background: #ecfdf5; }
.v3-tree-current { margin: 7px; padding: 7px; border-radius: 8px; background: #eff6ff; }
.v3-tree-current strong { display: block; color: #1e3a8a; font-size: 10px; }
.v3-tree-current span { color: #3b82f6; font-size: 8px; }
.v3-tree-current p { margin: 3px 0 0; color: #64748b; font-size: 8.5px; }
.v3-tree-target-pick { display: flex; flex-direction: column; gap: 3px; margin: 0 7px 7px; color: #64748b; font-size: 8.5px; }
.v3-tree-target-pick select { height: 26px; border: 1px solid #dbe3ee; border-radius: 6px; background: #fff; color: #334155; font-size: 9px; }
.v3-tree-empty { margin: 12px 8px; color: #94a3b8; font-size: 9px; text-align: center; }
.v3-tree-map-list { margin: 0 7px 7px; }
.v3-tree-map-row {
  display: flex; align-items: center; gap: 4px; width: 100%;
  padding: 3px 4px; border: none; border-radius: 4px; background: transparent;
  color: #334155; font-size: 8.5px; text-align: left; cursor: pointer;
}
.v3-tree-map-row:hover { background: #f1f5f9; }
.v3-tree-map-row.is-selected { background: #dbeafe; }
.v3-tree-map-row span { flex: 0 0 auto; max-width: 45%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.v3-tree-map-row em { color: #cbd5e1; font-style: normal; }
.v3-tree-map-row b { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #047857; font-weight: 400; }
.v3-tree-map-row b.is-empty { color: #b45309; }
.v3-tree-link { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; overflow: visible; }
.v3-tree-link path { fill: none; stroke: #2563eb; stroke-width: 1.6; stroke-dasharray: 5 3; opacity: .8; }.v3-toolbar-spacer { flex: 1 1 auto; }
.v3-legend { display: flex; align-items: center; gap: 10px; font-size: 10.5px; color: #64748b; }
.v3-legend span { display: inline-flex; align-items: center; gap: 4px; }
.v3-dot { width: 6px; height: 6px; border-radius: 50%; display: inline-block; }
.v3-dot.is-mapped { background: #10b981; }
.v3-dot.is-unmapped { background: #f59e0b; }
.v3-dot.is-ignored { background: #9ca3af; }
.v3-btn {
  display: inline-flex; align-items: center; gap: 4px;
  padding: 4px 9px; border: 1px solid #dbe3ee; border-radius: 7px;
  background: #fff; color: #475569; font-size: 11px; cursor: pointer;
  white-space: nowrap;
}
.v3-btn:hover:not(:disabled) { border-color: #93c5fd; color: #1d4ed8; background: #f8fbff; }
.v3-btn:disabled { opacity: .45; cursor: not-allowed; }

/* ── 主体 ─────────────────────────────────────────────────────────── */
.v3-body { position: relative; flex: 1 1 auto; min-height: 0; display: flex; padding: 9px 10px; gap: 9px; background: #eef2f8; }
.v3-canvas-pane {
  position: relative; flex: 1 1 auto; min-width: 0; min-height: 0;
  display: flex; flex-direction: column;
  border: 1px solid #dbe3ee; border-radius: 13px; background: #f8fafc;
  overflow: hidden;
}
.v3-canvas-head {
  flex: none; min-height: 38px; display: flex; align-items: center; gap: 10px;
  padding: 5px 11px; background: #fff; border-bottom: 1px solid #eef2f7;
}
.v3-zone-legend { display: flex; align-items: center; gap: 6px; }
.v3-zone-pill {
  display: inline-flex; align-items: center; gap: 4px;
  padding: 2px 7px; border-radius: 5px; font-size: 10.5px;
}
.v3-zone-pill.is-left { background: #eff6ff; color: #1d4ed8; }
.v3-zone-pill.is-mid { background: #f1f5f9; color: #475569; }
.v3-zone-pill.is-right { background: #ecfdf5; color: #047857; }
.v3-canvas-hint { font-size: 10px; color: #cbd5e1; margin-left: auto; white-space: nowrap; }
.v3-canvas-counts { font-size: 10px; color: #94a3b8; white-space: nowrap; }
.v3-viewport {
  position: relative; flex: 1 1 auto; min-height: 0; overflow: hidden;
  cursor: grab; touch-action: none;
  background-color: #f8fafc;
  background-image: radial-gradient(#d7e0ec .7px, transparent .7px);
  background-size: 18px 18px;
}
.v3-viewport:active { cursor: grabbing; }
.v3-world {
  position: absolute; left: 0; top: 0;
  transform-origin: 0 0; will-change: transform;
}
.v3-zone-label {
  position: absolute; z-index: 1;
  padding: 2px 7px; border-radius: 5px;
  font-size: 10px; color: #64748b; background: rgba(255,255,255,.8);
  border: 1px solid #e2e8f0; pointer-events: none;
}
.v3-zone-label.is-left { color: #1d4ed8; border-color: #bfdbfe; }
.v3-zone-label.is-right { color: #047857; border-color: #a7f3d0; }

/* ── 业务域 / 映射线 ─────────────────────────────────────────────── */
.v3-domain-frame {
  position: absolute; z-index: 0;
  border: 1px dashed; border-radius: 14px; pointer-events: none;
}
.v3-domain-label {
  position: absolute; left: 10px; top: 6px;
  display: flex; align-items: center; gap: 5px;
  padding: 1px 7px; border-radius: 5px;
  background: rgba(255,255,255,.82); font-size: 10px; color: #334155;
  white-space: nowrap;
}
.v3-domain-label i { width: 7px; height: 7px; border-radius: 2px; }
.v3-domain-label span { color: #94a3b8; font-size: 9px; }
.v3-links { position: absolute; left: 0; top: 0; z-index: 1; overflow: visible; pointer-events: none; }
.v3-links path { fill: none; stroke: #cbd5e1; stroke-width: 1.4; stroke-dasharray: 4 4; opacity: .55; }
.v3-links path.is-strong { stroke: #2563eb; stroke-width: 2; stroke-dasharray: none; opacity: .85; }
.v3-map-chip {
  position: absolute; z-index: 3;
  display: flex; align-items: center; gap: 5px;
  padding: 0 8px; border: 1px solid #dbe3ee; border-radius: 7px;
  background: rgba(255,255,255,.96); color: #475569;
  font-size: 10px; cursor: pointer; text-align: left;
  box-shadow: 0 2px 8px rgba(15,23,42,.06);
  overflow: hidden;
}
.v3-map-chip:hover { border-color: #93c5fd; background: #f8fbff; }
.v3-map-chip-main { font-weight: 600; color: #334155; white-space: nowrap; }
.v3-map-chip-target { color: #1d4ed8; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.v3-map-chip:not(.is-empty):not(.is-unmapped) .v3-map-chip-target::before { content: '→ '; color: #94a3b8; }
.v3-map-chip-more { margin-left: auto; color: #94a3b8; font-size: 9px; }
.v3-map-chip.is-selected { border-color: #2563eb; background: #eff6ff; box-shadow: 0 0 0 2px rgba(37,99,235,.14); }
.v3-map-chip.is-unmapped { border-style: dashed; color: #b45309; background: #fffbeb; }
.v3-map-chip.is-unmapped .v3-map-chip-target { color: #b45309; }
.v3-map-chip.is-empty { border-style: dashed; color: #94a3b8; background: #f8fafc; }
.v3-map-chip.is-empty .v3-map-chip-target { color: #94a3b8; }
.v3-map-chip.is-dim { opacity: .3; }

/* ── 表卡 / 对象卡通用 ───────────────────────────────────────────── */
.v3-table-card, .v3-object-card {
  position: absolute; z-index: 2;
  border: 1px solid #e2e8f0; border-radius: 11px;
  background: #fff; overflow: hidden;
  box-shadow: 0 6px 20px rgba(15,23,42,.07);
  user-select: none;
  transition: box-shadow .15s ease, border-color .15s ease, opacity .15s ease;
}
.v3-table-card.is-summary, .v3-object-card.is-summary { cursor: pointer; }
.v3-table-card.is-selected, .v3-object-card.is-selected {
  z-index: 4;
  border-color: #2563eb;
  box-shadow: 0 0 0 3px rgba(37,99,235,.16), 0 14px 38px rgba(15,23,42,.14);
}
.v3-table-card.is-detail, .v3-object-card.is-detail {
  z-index: 4;
  border-color: #93c5fd;
  box-shadow: 0 14px 42px rgba(15,23,42,.13);
}
.v3-table-card.is-confirmed, .v3-object-card.is-confirmed { border-color: #a7f3d0; }
.v3-table-card.is-dim, .v3-object-card.is-dim { opacity: .28; }
.v3-card-head {
  display: flex; gap: 8px; padding: 7px 9px;
  background: linear-gradient(180deg, #fbfcfe, #f7f9fc);
  border-bottom: 1px solid #eef2f7;
  cursor: grab;
}
.v3-card-head:active { cursor: grabbing; }
.v3-card-head-main { min-width: 0; flex: 1 1 auto; }
.v3-card-title { display: flex; align-items: baseline; gap: 5px; flex-wrap: wrap; }
.v3-card-name { font-family: 'SFMono-Regular', Consolas, monospace; font-size: 12px; font-weight: 600; color: #0f172a; }
.v3-card-alias { font-size: 10px; color: #64748b; }
.v3-object-name { font-size: 12.5px; font-weight: 600; color: #0f172a; }
.v3-card-title code { font-size: 9px; color: #94a3b8; }
.v3-domain-dot { width: 7px; height: 7px; border-radius: 2px; align-self: center; }
.v3-source-chip {
  display: inline-flex; align-items: center; gap: 3px;
  padding: 1px 5px; border-radius: 4px;
  background: #eef2ff; color: #4338ca; font-size: 8px;
}.v3-card-meta { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; margin-top: 2px; font-size: 9.5px; color: #94a3b8; }
.v3-card-meta em { font-style: normal; color: #cbd5e1; }
.v3-card-meta .is-mapped { color: #059669; }
.v3-card-meta .is-ignored { color: #9ca3af; }
.v3-card-meta .is-unmapped { color: #d97706; }
.v3-card-targets { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; margin-top: 3px; }
.v3-target-chip { padding: 0 5px; border-radius: 4px; background: #eff6ff; color: #1d4ed8; font-size: 9px; line-height: 15px; }
.v3-target-none { padding: 0 5px; border-radius: 4px; background: #fffbeb; color: #b45309; font-size: 9px; line-height: 15px; }
.v3-more { font-size: 9px; color: #94a3b8; }
.v3-confirmed {
  display: inline-flex; align-items: center; gap: 2px;
  padding: 0 5px; border-radius: 999px; font-size: 9px; line-height: 15px;
  background: #ecfdf5; border: 1px solid #a7f3d0; color: #047857;
}
.v3-card-actions { display: flex; align-items: flex-start; gap: 4px; flex: none; }
.v3-mini-btn {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 23px; height: 21px; padding: 0 4px;
  border: 1px solid #e2e8f0; border-radius: 5px; background: #fff;
  color: #64748b; font-size: 10px; cursor: pointer;
}
.v3-mini-btn:hover { border-color: #93c5fd; color: #1d4ed8; background: #f8fbff; }
.v3-mini-btn.is-primary { border-color: #bfdbfe; background: #eff6ff; color: #1d4ed8; }
.v3-coverage {
  padding: 0 5px; border-radius: 999px; font-size: 9px; line-height: 16px;
  background: #fef3c7; color: #b45309;
}
.v3-coverage.is-complete { background: #ecfdf5; color: #047857; }

/* ── 表卡：字段 / 样例 ───────────────────────────────────────────── */
.v3-summary-fields { padding: 3px 6px 4px; }
.v3-summary-field {
  display: flex; align-items: center; gap: 5px; height: 23px;
  padding: 0 4px; border-radius: 4px; cursor: pointer;
}
.v3-summary-field:hover { background: #f8fafc; }
.v3-summary-field .v3-field-name { flex: 0 0 98px; font-size: 9.5px; }
.v3-summary-field .v3-field-sample { flex: 1 1 auto; min-width: 0; overflow: hidden; }
.v3-summary-field .v3-sample-chip { max-width: 74px; font-size: 8.5px; line-height: 14px; }
.v3-summary-field .v3-field-target { flex: 0 0 98px; font-size: 8.5px; }
.v3-summary-more { padding: 1px 4px 0; text-align: center; font-size: 8.5px; color: #94a3b8; }.v3-field-list { padding: 3px 5px 2px; }
.v3-field-row {
  display: flex; align-items: center; gap: 5px;
  min-height: 27px; padding: 1px 5px; border-radius: 5px;
  cursor: pointer;
}
.v3-field-row:hover { background: #f8fafc; }
.v3-field-row.is-selected { background: #eff6ff; box-shadow: inset 0 0 0 1px #bfdbfe; }
.v3-field-row.is-linked { background: #f0f9ff; }
.v3-field-row.is-search-dim { opacity: .28; }
.v3-field-row.is-ignored .v3-field-name { color: #94a3b8; text-decoration: line-through; }
.v3-field-dot { width: 5px; height: 5px; flex: none; border-radius: 50%; }
.v3-field-dot.is-mapped { background: #10b981; }
.v3-field-dot.is-unmapped { background: #f59e0b; }
.v3-field-dot.is-ignored { background: #cbd5e1; }
.v3-field-name {
  flex: 0 0 100px; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  font-family: 'SFMono-Regular', Consolas, monospace; font-size: 10.5px; color: #1f2937;
}
.v3-field-type { flex: 0 0 42px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 9px; color: #94a3b8; }
.v3-field-sample { flex: 1 1 auto; min-width: 0; display: flex; align-items: center; gap: 3px; overflow: hidden; }
.v3-sample-chip {
  display: inline-block; max-width: 74px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  padding: 0 4px; border-radius: 3px; background: #f1f5f9; color: #475569;
  font-size: 9px; line-height: 15px;
}
.v3-empty { font-size: 9px; color: #cbd5e1; white-space: nowrap; }
.v3-field-target {
  flex: 0 0 102px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  font-size: 9px; color: #047857;
}
.v3-field-target.is-unmapped { color: #b45309; }
.v3-field-target.is-ignored { color: #94a3b8; }
.v3-more-fields {
  display: flex; align-items: center; justify-content: center; gap: 4px;
  width: 100%; padding: 3px; border: none; border-radius: 5px;
  background: transparent; color: #2563eb; font-size: 9.5px; cursor: pointer;
}
.v3-more-fields:hover { background: #f8fbff; }
.v3-inline-sample { border-top: 1px solid #eef2f7; background: #fbfcfe; }
.v3-inline-sample-head {
  display: flex; align-items: center; gap: 6px; padding: 3px 8px;
  font-size: 9px; color: #64748b;
}
.v3-inline-sample-head span:first-child { color: #334155; font-weight: 500; }
.v3-link-btn {
  display: inline-flex; align-items: center; gap: 2px;
  border: none; background: transparent; color: #1d4ed8; font-size: 9px; cursor: pointer; padding: 0;
}
.v3-inline-sample-head .v3-link-btn { margin-left: auto; }
.v3-inline-sample-scroll { max-height: 92px; overflow: auto; border-top: 1px solid #f1f5f9; }
.v3-inline-sample-empty { padding: 12px; text-align: center; font-size: 9.5px; color: #94a3b8; }

/* ── 对象卡 ───────────────────────────────────────────────────────── */
.v3-object-desc {
  margin: 0; padding: 5px 9px 2px;
  font-size: 9.5px; line-height: 1.45; color: #64748b;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}
.v3-attr-grid { display: flex; flex-wrap: wrap; gap: 3px; padding: 3px 8px 4px; }
.v3-attr-grid.is-summary-grid { gap: 2px; padding: 2px 8px 3px; }
.v3-attr-grid.is-summary-grid .v3-attr-node { padding: 0 4px; font-size: 8px; line-height: 14px; }
.v3-attr-more {
  display: inline-flex; align-items: center; padding: 0 4px;
  border-radius: 4px; background: #f1f5f9; color: #94a3b8;
  font-size: 8px; line-height: 14px;
}
.v3-attr-node {
  display: inline-flex; align-items: center; gap: 3px;
  padding: 0 5px; border: 1px solid #e2e8f0; border-radius: 4px;
  background: #f8fafc; color: #64748b; font-size: 9px; line-height: 16px;
  cursor: pointer;
}
.v3-attr-node:hover { border-color: #93c5fd; color: #1d4ed8; background: #f8fbff; }
.v3-attr-node.is-mapped { border-color: #bbf7d0; background: #ecfdf5; color: #047857; }
.v3-attr-node.is-unmapped { border-style: dashed; background: #fff; color: #94a3b8; }
.v3-attr-node.is-identity { border-color: #ddd6fe; background: #f5f3ff; color: #6d28d9; }
.v3-attr-node.is-selected, .v3-attr-node.is-linked {
  border-color: #2563eb; background: #eff6ff; color: #1d4ed8;
  box-shadow: 0 0 0 2px rgba(37,99,235,.14);
}
.v3-attr-node.is-search-dim { opacity: .25; }
.v3-attr-label { max-width: 100px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.v3-attr-tag { padding: 0 2px; border-radius: 2px; font-size: 7px; line-height: 11px; font-weight: 600; }
.v3-attr-tag.is-pk { background: #ede9fe; color: #6d28d9; }
.v3-attr-tag.is-id { background: #dbeafe; color: #1d4ed8; }
.v3-object-foot {
  display: flex; align-items: center; gap: 7px;
  padding: 4px 9px 6px; font-size: 8.5px; color: #94a3b8;
  overflow: hidden;
}
.v3-object-sources { display: inline-flex; align-items: center; gap: 3px; max-width: 58%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.v3-object-sources em { font-style: normal; color: #64748b; }
.v3-object-relations { margin-left: auto; max-width: 46%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.v3-object-relations em { font-style: normal; color: #64748b; margin-left: 3px; }

/* ── 未映射区 ─────────────────────────────────────────────────────── */
.v3-unmapped-head {
  position: absolute; z-index: 2;
  display: flex; align-items: center; gap: 8px;
  padding: 3px 8px; border-radius: 6px;
  background: #f8fafc; border: 1px dashed #dbe3ee;
  font-size: 10px; color: #64748b; white-space: nowrap;
}
.v3-unmapped-head strong { color: #334155; font-weight: 600; }
.v3-unmapped-head span { font-size: 9px; color: #94a3b8; }
.v3-unmapped-hint { padding: 5px 9px 7px; font-size: 9px; line-height: 1.5; color: #b45309; background: #fffbeb; }
.v3-show-more {
  position: absolute; z-index: 2;
  padding: 4px 8px; border: 1px dashed #bfdbfe; border-radius: 6px;
  background: #f8fbff; color: #1d4ed8; font-size: 9.5px; cursor: pointer;
}

/* ── 画布 HUD / 空态 ─────────────────────────────────────────────── */
.v3-hud {
  position: absolute; right: 10px; bottom: 10px; z-index: 9;
  display: flex; align-items: center; gap: 2px;
  padding: 2px; border: 1px solid #e2e8f0; border-radius: 8px;
  background: rgba(255,255,255,.95); box-shadow: 0 3px 12px rgba(15,23,42,.08);
}
.v3-hud button {
  width: 22px; height: 20px; border: none; border-radius: 5px;
  background: transparent; color: #475569; font-size: 12px; cursor: pointer;
}
.v3-hud button:hover { background: #f1f5f9; color: #1d4ed8; }
.v3-hud span { min-width: 38px; text-align: center; font-size: 9.5px; color: #64748b; font-variant-numeric: tabular-nums; }
.v3-canvas-empty {
  position: absolute; inset: 0; z-index: 5;
  display: flex; align-items: center; justify-content: center;
  pointer-events: none; opacity: .7;
}

/* ── 对照面板 ─────────────────────────────────────────────────────── */
.v3-inspector {
  position: relative; flex: 0 0 398px; min-width: 320px; max-width: 440px;
  display: flex; flex-direction: column;
  border: 1px solid #dbe3ee; border-radius: 13px; background: #fff;
  overflow: hidden;
}
.v3-insp-head {
  flex: none; display: flex; align-items: center; gap: 8px;
  padding: 8px 10px; border-bottom: 1px solid #eef2f7;
  background: #fbfcfe;
}
.v3-insp-title { display: flex; align-items: baseline; gap: 6px; flex-wrap: wrap; min-width: 0; }
.v3-insp-kicker { padding: 0 5px; border-radius: 4px; background: #eff6ff; color: #1d4ed8; font-size: 9px; line-height: 16px; }
.v3-insp-title strong { font-size: 11.5px; color: #0f172a; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 230px; }
.v3-insp-title span:last-child { font-size: 9.5px; color: #94a3b8; }
.v3-insp-head .v3-icon-btn { margin-left: auto; }
.v3-review {
  flex: none; padding: 7px 10px; border-bottom: 1px solid #dbeafe;
  background: linear-gradient(90deg, #eff6ff, #f8fbff);
}
.v3-review-main { display: flex; align-items: baseline; gap: 6px; flex-wrap: wrap; }
.v3-review-kicker { padding: 0 5px; border-radius: 4px; background: #dbeafe; color: #1d4ed8; font-size: 9px; line-height: 16px; }
.v3-review-main strong { font-size: 11px; color: #0f172a; }
.v3-review-progress { font-size: 9.5px; color: #64748b; }
.v3-review-track { height: 4px; margin: 5px 0; border-radius: 999px; background: #dbeafe; overflow: hidden; }
.v3-review-track i { display: block; height: 100%; border-radius: 999px; background: linear-gradient(90deg, #3b82f6, #6366f1); transition: width .25s ease; }
.v3-review-actions { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; }
.v3-tabs { flex: none; display: flex; gap: 2px; padding: 0 8px; border-bottom: 1px solid #eef2f7; background: #fff; }
.v3-tab { white-space: nowrap;
  display: inline-flex; align-items: center; gap: 4px;
  padding: 7px 7px 6px; border: none; border-bottom: 2px solid transparent;
  background: transparent; color: #64748b; font-size: 10.5px; cursor: pointer;
}
.v3-tab em { font-style: normal; font-size: 9px; padding: 0 4px; border-radius: 999px; background: #f1f5f9; color: #94a3b8; }
.v3-tab.is-active { color: #1d4ed8; border-bottom-color: #2563eb; }
.v3-tab.is-active em { background: #dbeafe; color: #1d4ed8; }
.v3-insp-body { flex: 1 1 auto; min-height: 0; overflow: auto; padding: 9px 10px 14px; }

.v3-insp-summary { padding: 6px 8px; border-radius: 7px; background: #f8fafc; border: 1px solid #eef2f7; }
.v3-insp-table-name { font-family: 'SFMono-Regular', Consolas, monospace; font-size: 11.5px; font-weight: 600; color: #0f172a; }
.v3-insp-table-name span { font-weight: 400; color: #64748b; font-size: 10px; margin-left: 4px; }
.v3-insp-summary-meta { margin-top: 2px; font-size: 9.5px; color: #94a3b8; }
.v3-map-list { margin-top: 6px; border: 1px solid #eef2f7; border-radius: 8px; overflow: auto; max-height: 42%; }
.v3-map-row {
  display: flex; flex-direction: column; align-items: stretch; gap: 2px; width: 100%;
  padding: 4px 6px; border: none; border-bottom: 1px solid #f1f5f9;
  background: transparent; text-align: left; cursor: pointer;
}
.v3-map-row:last-child { border-bottom: none; }
.v3-map-row:hover { background: #f8fafc; }
.v3-map-row.is-selected { background: #eff6ff; box-shadow: inset 2px 0 0 #2563eb; }
.v3-map-row.is-ignored { opacity: .65; }
.v3-map-row-top,
.v3-map-row-bottom { display: flex; align-items: center; gap: 5px; width: 100%; min-width: 0; }
.v3-map-row-top .v3-field-name { flex: 0 0 auto; max-width: 132px; }
.v3-map-row-top .v3-field-type { flex: 0 0 auto; max-width: 92px; }
.v3-map-row-top .v3-map-status { margin-left: auto; }
.v3-map-sample { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.v3-map-arrow { flex: none; color: #cbd5e1; font-size: 9px; }
.v3-map-tgt { flex: 0 0 auto; max-width: 62%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 9.5px; color: #047857; }
.v3-map-tgt.is-unmapped { color: #b45309; }
.v3-map-tgt.is-ignored { color: #94a3b8; }
.v3-map-status { flex: none; display: inline-flex; align-items: center; gap: 3px; font-size: 8.5px; color: #64748b; white-space: nowrap; }
.v3-map-status i { width: 5px; height: 5px; border-radius: 50%; background: #cbd5e1; }
.v3-map-status.is-mapped i { background: #10b981; }
.v3-map-status.is-unmapped i { background: #f59e0b; }
.v3-map-status.is-ignored i { background: #9ca3af; }
.v3-map-row.is-attribute .v3-map-tgt { flex-basis: 130px; }

.v3-field-actions { margin-top: 8px; padding: 7px 8px; border: 1px solid #dbeafe; border-radius: 8px; background: #f8fbff; }
.v3-field-actions-head { display: flex; align-items: baseline; gap: 6px; flex-wrap: wrap; font-size: 9.5px; color: #64748b; }
.v3-field-actions-head strong { font-size: 10.5px; color: #0f172a; }
.v3-field-actions-samples { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 100%; }
.v3-field-actions-row { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; margin-top: 5px; }
.v3-action-label { font-size: 9px; color: #94a3b8; }
.v3-cascader { width: 200px; }
.v3-insp-hint { display: flex; align-items: flex-start; gap: 4px; margin-top: 7px; padding: 5px 7px; border-radius: 6px; background: #f0f7ff; color: #1e3a8a; font-size: 9px; line-height: 1.5; }
.v3-insp-empty { padding: 26px 8px; }
.v3-insp-sample-scroll { margin-top: 6px; border: 1px solid #eef2f7; border-radius: 8px; overflow: auto; max-height: calc(100vh - 410px); }
.v3-insp-sample-scroll .v3-mini-table { min-width: max-content; }

/* ── 小表格 ───────────────────────────────────────────────────────── */
.v3-mini-table { width: max-content; min-width: 100%; border-collapse: separate; border-spacing: 0; font-size: 9px; }
.v3-mini-table th {
  position: sticky; top: 0; z-index: 1; min-width: 74px; padding: 3px 6px;
  background: #f8fafc; border-bottom: 1px solid #e2e8f0;
  text-align: left; font-weight: 500; color: #64748b; white-space: nowrap;
}
.v3-mini-table th.is-mapped-col { background: #ecfdf5; color: #047857; }
.v3-th-name { display: block; font-family: 'SFMono-Regular', Consolas, monospace; font-size: 8.5px; }
.v3-th-target { display: block; margin-top: 1px; font-size: 8px; color: #059669; }
.v3-mini-table td {
  max-width: 190px; padding: 2px 6px; border-bottom: 1px solid #f1f5f9;
  color: #475569; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.v3-mini-table td.is-mapped-col { background: rgba(236,253,245,.55); }

/* ── 定义编辑 ─────────────────────────────────────────────────────── */
.v3-def-block { padding: 7px 8px; border: 1px solid #eef2f7; border-radius: 8px; background: #fbfcfe; }
.v3-def-head { display: flex; align-items: center; gap: 6px; font-size: 10px; color: #334155; margin-bottom: 5px; }
.v3-def-head code { font-size: 9px; color: #94a3b8; }
.v3-def-actions { display: flex; align-items: center; gap: 5px; margin-top: 5px; }
.v3-def-actions span:first-child { margin-right: auto; font-size: 9px; color: #b45309; }
.v3-def-attrs { margin-top: 8px; }
.v3-def-attrs-head { font-size: 10px; color: #334155; margin-bottom: 4px; }
.v3-def-attr { padding: 5px 6px; border: 1px solid #eef2f7; border-radius: 7px; margin-bottom: 4px; }
.v3-def-attr-main { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; font-size: 9.5px; color: #64748b; }
.v3-def-attr-main strong { color: #0f172a; font-size: 10px; }
.v3-def-attr-main code { font-size: 9px; color: #94a3b8; }
.v3-def-attr-main .v3-link-btn { margin-left: auto; }
.v3-def-attr p { margin: 2px 0 0; font-size: 9px; line-height: 1.45; color: #64748b; }

/* ── 建议 ─────────────────────────────────────────────────────────── */
.v3-suggest-summary { display: flex; gap: 5px; }
.v3-suggest-stat { flex: 1 1 0; padding: 6px 5px; border: 1px solid #eef2f7; border-radius: 7px; background: #f8fafc; text-align: center; }
.v3-suggest-stat b { display: block; font-size: 14px; color: #0f172a; }
.v3-suggest-stat span { font-size: 8.5px; color: #94a3b8; }
.v3-suggest-list { margin-top: 8px; display: flex; flex-direction: column; gap: 6px; }
.v3-suggest-item { padding: 6px 7px; border: 1px solid #eef2f7; border-radius: 7px; }
.v3-suggest-head { display: flex; align-items: center; gap: 5px; }
.v3-suggest-tag { padding: 0 4px; border-radius: 3px; font-size: 8px; line-height: 14px; background: #f1f5f9; color: #64748b; }
.v3-suggest-tag.is-warning { background: #fffbeb; color: #b45309; }
.v3-suggest-tag.is-danger { background: #fef2f2; color: #b91c1c; }
.v3-suggest-tag.is-info { background: #eff6ff; color: #1d4ed8; }
.v3-suggest-tag.is-muted { background: #f3f4f6; color: #6b7280; }
.v3-suggest-head strong { font-size: 10px; color: #0f172a; }
.v3-suggest-item p { margin: 3px 0 0; font-size: 9px; line-height: 1.5; color: #64748b; }
.v3-suggest-item .v3-link-btn { margin-top: 3px; }

/* ── 悬浮恢复按钮 / 加载 ─────────────────────────────────────────── */
.v3-inspector-restore {
  position: absolute; right: 16px; top: 10px; z-index: 20;
  display: inline-flex; align-items: center; gap: 4px;
  padding: 4px 8px; border: 1px solid #bfdbfe; border-radius: 7px;
  background: #fff; color: #1d4ed8; font-size: 10px; cursor: pointer;
  box-shadow: 0 4px 14px rgba(15,23,42,.1);
}
.v3-ai-drawer {
  position: fixed; right: 24px; bottom: 24px; z-index: 1200;
  width: 380px; height: min(560px, 74vh);
  display: flex; flex-direction: column;
  border: 1px solid #dbe3ee; border-radius: 12px;
  background: #fff; box-shadow: 0 18px 48px rgba(15, 23, 42, .22);
  overflow: hidden;
}
.v3-ai-drawer-head {
  display: flex; align-items: center; gap: 8px;
  padding: 8px 10px; border-bottom: 1px solid #eef2f7;
  background: #f8fafc; color: #0f172a; font-size: 11px;
}
.v3-ai-drawer-head span { display: inline-flex; align-items: center; gap: 4px; font-weight: 600; }
.v3-ai-drawer-head em { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #94a3b8; font-style: normal; font-size: 9px; }
.v3-ai-drawer-close { border: none; background: transparent; color: #64748b; cursor: pointer; }
.v3-ai-suggestion {
  display: flex; align-items: center; gap: 6px; margin-top: 5px; padding: 5px 6px;
  border-radius: 6px; background: #eef2ff; color: #3730a3; font-size: 9px;
}
.v3-ai-suggestion span { flex: 1 1 auto; min-width: 0; }
.v3-ai-suggestion em { color: #6366f1; font-style: normal; }
.v3-ai-suggestion button {
  flex: none; border: 1px solid #c7d2fe; border-radius: 5px;
  background: #fff; color: #4338ca; font-size: 8.5px; padding: 2px 5px; cursor: pointer;
}.v3-ai-quick { display: flex; gap: 5px; padding: 6px 8px; border-bottom: 1px solid #f1f5f9; }
.v3-ai-quick button {
  border: 1px solid #e2e8f0; border-radius: 12px; background: #f8fafc;
  color: #475569; font-size: 9px; padding: 3px 7px; cursor: pointer;
}
.v3-ai-quick button:hover { background: #eef2ff; border-color: #c7d2fe; color: #4338ca; }.v3-ai-drawer-body { flex: 1 1 auto; min-height: 0; overflow: hidden; }
.v3-ai-drawer-body .ai-chat-panel { height: 100%; }.v3-loading {
  position: absolute; inset: 0; z-index: 40;
  display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 9px;
  background: rgba(248,250,252,.86); backdrop-filter: blur(2px); color: #475569;
}
.v3-loading strong { font-size: 12px; }
.v3-loading p { margin: 0; font-size: 10px; color: #94a3b8; }

/* ── 字段 → 属性 连线层 ─────────────────────────────────────────── */
.v3-field-links {
  position: absolute; inset: 0; z-index: 6;
  width: 100%; height: 100%; pointer-events: none; overflow: visible;
}
.v3-field-links path { fill: none; stroke: #2563eb; stroke-width: 2; opacity: .85; }

@media (max-width: 1500px) {
  .v3-inspector { flex-basis: 340px; min-width: 300px; }
  .v3-search { width: 220px; }
  .v3-canvas-hint { display: none; }
  .v3-toolbar .v3-legend { display: none; }
}
@media (max-width: 1280px) {
  .v3-search { width: 180px; }
  .v3-metric span { display: none; }
  .v3-inspector { flex-basis: 310px; min-width: 280px; }
  .v3-btn { padding: 4px 6px; }
}
/* ── 逐批建模（walkthrough） ───────────────────────────────────── */
.v3-walkthrough-bar {
  display: flex; align-items: center; flex-wrap: wrap; gap: 10px;
  padding: 7px 12px; margin: 0 0 8px; border-radius: 10px;
  background: #fffbeb; border: 1px solid #fde68a; color: #92400e;
  font-size: 11px;
}
.v3-walkthrough-kicker { display: inline-flex; align-items: center; gap: 4px; font-weight: 700; color: #b45309; }
.v3-walkthrough-bar strong { color: #78350f; }
.v3-walkthrough-title { color: #92400e; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 260px; }
.v3-walkthrough-progress { color: #a16207; }
.v3-walkthrough-list { display: flex; flex-direction: column; gap: 7px; padding: 6px 10px 12px; }
.v3-walkthrough-item {
  padding: 8px 9px; border: 1px solid #e2e8f0; border-radius: 8px;
  background: #fff; cursor: pointer;
}
.v3-walkthrough-item:hover { background: #f8fafc; }
.v3-walkthrough-item.is-resolved { opacity: .72; }
.v3-walkthrough-item-head { display: flex; align-items: center; gap: 6px; }
.v3-walkthrough-type {
  flex: none; padding: 1px 5px; border-radius: 4px;
  background: #eff6ff; color: #1d4ed8; font-size: 8.5px;
}
.v3-walkthrough-item-head strong { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 10.5px; color: #0f172a; }
.v3-walkthrough-state { flex: none; font-size: 8.5px; color: #64748b; }
.v3-walkthrough-state.is-pending { color: #b45309; }
.v3-walkthrough-state.is-accepted, .v3-walkthrough-state.is-applied { color: #047857; }
.v3-walkthrough-state.is-rejected { color: #94a3b8; }
.v3-walkthrough-state.is-deferred { color: #2563eb; }
.v3-walkthrough-item p { margin: 4px 0 0; color: #64748b; font-size: 9.5px; line-height: 1.5; }
.v3-walkthrough-new-target { display: flex; gap: 8px; margin-top: 3px; }
.v3-walkthrough-new-form {
  display: flex; flex-wrap: wrap; align-items: center; gap: 4px;
  margin-top: 5px; padding: 6px; border-radius: 6px; background: #f8fafc;
}
.v3-walkthrough-new-form strong { flex: 0 0 100%; font-size: 9px; color: #475569; }
.v3-walkthrough-new-form input,
.v3-walkthrough-new-form select {
  height: 24px; min-width: 0; padding: 0 5px;
  border: 1px solid #e2e8f0; border-radius: 5px;
  background: #fff; color: #334155; font-size: 9px;
}
.v3-walkthrough-new-form input { flex: 1 1 120px; }
.v3-walkthrough-new-form select { flex: 1 1 130px; }.v3-walkthrough-attrs { margin-top: 5px; }
.v3-walkthrough-attrs summary { cursor: pointer; color: #475569; font-size: 9px; }
.v3-walkthrough-attr {
  display: flex; align-items: center; gap: 5px; min-width: 0;
  padding: 2px 0; color: #334155; font-size: 9px;
}
.v3-walkthrough-attr span { flex: 0 0 auto; max-width: 45%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.v3-walkthrough-attr em { flex: 1 1 auto; min-width: 0; color: #94a3b8; font-style: normal; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.v3-walkthrough-attr b { flex: none; padding: 0 3px; border-radius: 3px; background: #ecfdf5; color: #047857; font-size: 8px; font-weight: 500; }.v3-walkthrough-boundary {
  margin-top: 5px; width: 100%; height: 25px; padding: 0 6px;
  border: 1px solid #e2e8f0; border-radius: 6px;
  background: #f8fafc; color: #334155; font-size: 9.5px;
}
.v3-walkthrough-actions { display: flex; gap: 5px; margin-top: 6px; }
.v3-walkthrough-actions .v3-mini-btn.is-primary { color: #047857; border-color: #a7f3d0; background: #ecfdf5; }
.v3-table-card.is-walkthrough-current, .v3-object-card.is-walkthrough-current {
  outline: 2px solid #f59e0b; outline-offset: 1px;
}
</style>


































































