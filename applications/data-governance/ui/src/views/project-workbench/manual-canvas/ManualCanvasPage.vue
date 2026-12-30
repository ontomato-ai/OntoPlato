<template>
  <Teleport to="body">
  <div class="mcv" @keydown.esc="onEscape">
    <!-- 顶栏 -->
    <header class="mcv-head">
      <div class="mcv-head-left">
        <button type="button" class="mcv-back" @click="backToWorkbench">← 返回工作台</button>
        <div class="mcv-brand">
          <div>
            <strong>手动建模画布</strong>
            <em>{{ dataset?.projectName || (loadError ? '数据读取失败' : '读取中…') }}</em>
          </div>
        </div>
        <div v-if="activeTable" class="mcv-source">
          <span class="mcv-source-dot"></span>
          <span class="mcv-source-name">{{ activeTable.datasourceName }}</span>
          <span class="mcv-source-type">{{ activeTable.datasourceType || '' }}</span>
        </div>
        <div v-if="dataset" class="mcv-stats">
          <span>{{ dataset.tables.length }} 表 · {{ sourceFieldCount }} 字段 → {{ dataset.classes.length }} 对象 · {{ attributeCount }} 属性</span>
          <span class="mcv-divider"></span>
          <span class="mcv-stat is-ok">已映射 {{ overallStats.ok }}</span>
          <a-tooltip :title="unresolvedTotal ? `其中 ${unresolvedTotal} 个是系统标记的「待定」字段（没有目标属性），已按未映射计入，需要重新选目标` : ''">
            <span class="mcv-stat is-un">未映射 {{ overallStats.un }}</span>
          </a-tooltip>
          <a-tooltip
            :title="overallStats.cf
              ? '点一下跳到第一张有冲突的表（顶栏是全局口径，逐表处理）'
              : ''"
          >
            <span
              class="mcv-stat is-cf"
              :class="{ 'is-active': overallStats.cf > 0, 'is-click': overallStats.cf > 0 }"
              @click="focusFirstConflictTable"
            >冲突 {{ overallStats.cf }}</span>
          </a-tooltip>
          <a-button v-if="overallStats.cf" size="small" @click="focusFirstConflictTable">处理冲突</a-button>
          <!-- 已忽略字段不参与「已映射 / 未映射」统计，以前完全不显示，导致 已映射+未映射 ≠ 字段总数 -->
          <a-tooltip v-if="overallStats.ig" title="这些字段已标记「忽略」，不参与建模与同步；点一下跳到第一张有忽略字段的表">
            <span class="mcv-stat is-ig is-click" @click="focusFirstTableWith('ig')">已忽略 {{ overallStats.ig }}</span>
          </a-tooltip>
        </div>
      </div>
      <div class="mcv-head-right">
        <button v-if="dataset?.tables.length" type="button" class="mcv-btn" @click="instanceDatasetOpen = true">生成实例数据集</button>
        <CanvasInstanceDataset v-model:open="instanceDatasetOpen" :tables="dataset?.tables || []" :lookup-tables="lookupTables" :project-id="projectId" @created="onCompositionDatasetCreated" />
        <button v-if="dataset?.ontologyId" type="button" class="mcv-btn" :disabled="saving || loading || !!dirtyCount" @click="openSharedRemapping">读取重映射草稿</button>
        <span v-if="dirtyCount" class="mcv-dirty">{{ dirtyCount }} 项未保存</span>
        <button v-if="dirtyCount" type="button" class="mcv-text-btn" @click="discardDrafts">放弃</button>
        <a-tooltip :title="loading ? '正在读取画布数据，读完后才能刷新' : '重新读取表结构与映射'" :trigger="['hover', 'focus']">
          <span class="canvas-tip-trigger">
            <button type="button" class="mcv-btn" :disabled="saving || loading" @click="reload">刷新</button>
          </span>
        </a-tooltip>
        <button
          type="button"
          class="mcv-btn is-primary"
          :disabled="!dirtyCount || saving"
          @click="saveAll"
        >{{ saving ? '保存中…' : '保存' }}</button>
      </div>
    </header>

    <div v-if="loadError" class="mcv-fatal">
      <strong>画布打不开</strong>
      <p>{{ loadError }}</p>
      <button type="button" class="mcv-btn" :disabled="loading" @click="reload">{{ loading ? '重试中…' : '重试' }}</button>
    </div>

    <div v-else-if="initialLoading" class="mcv-body is-skeleton">
      <aside class="mcv-skel-queue">
        <div class="mcv-skel-bar is-title"></div>
        <div class="mcv-skel-bar is-search"></div>
        <div v-for="index in 10" :key="`q${index}`" class="mcv-skel-row">
          <i class="is-dot"></i><span class="is-name"></span><b class="is-value"></b>
        </div>
      </aside>
      <main class="mcv-skel-main">
        <div class="mcv-skel-tools">
          <i></i><i></i><i></i><b></b>
        </div>
        <div class="mcv-skel-cards">
          <section class="mcv-skel-card">
            <div class="mcv-skel-bar is-head"></div>
            <div v-for="index in 13" :key="`f${index}`" class="mcv-skel-row">
              <i class="is-dot"></i><span class="is-name"></span><b class="is-value"></b>
            </div>
          </section>
          <div class="mcv-skel-gap">
            <span class="is-op"></span>
            <span class="is-op"></span>
            <span class="is-op"></span>
          </div>
          <section class="mcv-skel-card">
            <div class="mcv-skel-bar is-head"></div>
            <div v-for="index in 13" :key="`a${index}`" class="mcv-skel-row">
              <i class="is-dot"></i><span class="is-name"></span><b class="is-value"></b>
            </div>
          </section>
        </div>
        <p class="mcv-skel-tip">正在读取数据表与本体模型…</p>
        <div class="mcv-skel-sample">
          <b>数据样本</b>
          <i></i>
          <em></em>
        </div>
      </main>
      <aside class="mcv-skel-tree">
        <div class="mcv-skel-bar is-title"></div>
        <div class="mcv-skel-bar is-search"></div>
        <div v-for="index in 12" :key="`t${index}`" class="mcv-skel-row">
          <span class="is-name"></span><b class="is-value"></b>
        </div>
      </aside>
    </div>

    <div v-else class="mcv-body">
      <!-- 左：逐表建模 -->
      <aside class="mcv-queue">
        <div class="mcv-queue-head">
          <div class="mcv-pane-title">数据来源</div>
          <span v-if="onlyUnresolved" class="mcv-queue-progress is-todo">{{ unresolvedTotal }} 个待定字段</span>
          <span v-else class="mcv-queue-progress">{{ doneTables.size }} / {{ dataset?.tables.length || 0 }} 已确认</span>
        </div>
        <div class="mcv-search">
          <a-input v-model:value="queueSearch" allow-clear placeholder="搜索表名 / 中文名" />
        </div>
        <div v-if="queueGroups.length > 1" class="mcv-queue-tools">
          <button type="button" @click="toggleAllSources">
            {{ allSourcesCollapsed ? '展开全部数据来源' : '收起全部数据来源' }}
          </button>
        </div>
        <div class="mcv-queue-list">
          <section v-for="group in queueGroups" :key="group.key" class="mcv-qgroup">
            <!-- 数据来源层：与右侧本体树的「域」同一套长相，多数据来源时先看这一层 -->
            <div class="mcv-qgroup-head" role="button" tabindex="0" @click="toggleQueueSource(group.key)" @keydown.enter="toggleQueueSource(group.key)" @contextmenu.prevent.stop="openRowScopeMenu($event, null, group)">
              <span class="mcv-chevron">{{ isQueueSourceOpen(group.key) ? '▾' : '▸' }}</span>
              <span class="mcv-qgroup-dot"></span>
              <a-tooltip :title="`${group.label} · ${group.tables.length} 表 · ${group.fieldCount} 字段`" :trigger="['hover', 'focus']">
                <span class="mcv-tree-node-text">
                  <strong class="mcv-qgroup-name">{{ group.label }}</strong>
                  <span class="mcv-tree-node-sub">{{ group.tables.length }} 表 · {{ group.fieldCount }} 字段</span>
                </span>
              </a-tooltip>
              <SourceTreeStatusIcon
                v-if="sourceScopeOf(group)" kind="scope" :scope="sourceScopeOf(group)"
                :readonly="!scopePayload.can_edit"
                @activate="openScopeQuick(scopeNodeForSource(group), $event)"
              />
            </div>

            <template v-if="isQueueSourceOpen(group.key)">
              <div v-for="item in group.tables" :key="item.table.key" class="mcv-qtable">
                <div
                  class="mcv-queue-row"
                  :class="{ 'is-active': item.table.key === activeTableKey, 'has-conflict': item.stats.cf }"
                  :draggable="viewMode === 'table'"
                  @dragstart="startCanvasCardImport('table', item.table.key, $event)"
                  @dragend="canvasCardImport = null"
                  @click="openTableInCanvas(item.table.key)"
                  @contextmenu.prevent.stop="openRowScopeMenu($event, item.table, null)"
                >
                  <a-tooltip :title="isQueueTableOpen(item.table.key) ? '收起字段' : '展开字段'" :trigger="['hover', 'focus']">
                    <button
                      type="button"
                      class="mcv-chevron-btn"
                      :aria-expanded="isQueueTableOpen(item.table.key)" :aria-label="isQueueTableOpen(item.table.key) ? '收起字段' : '展开字段'" @click.stop="toggleQueueTable(item.table.key)"
                    >{{ isQueueTableOpen(item.table.key) ? '▾' : '▸' }}</button>
                  </a-tooltip>
                  <a-tooltip :title="item.table.tableName" :trigger="['hover', 'focus']">
                    <span class="mcv-tree-node-text">
                       <span class="mcv-queue-name">{{ item.table.alias || item.table.tableName }}</span>
                       <span v-if="item.table.alias && item.table.alias !== item.table.tableName" class="mcv-tree-node-sub">{{ item.table.tableName }}</span>
                     </span>
                  </a-tooltip>
                  <a-tooltip v-if="!item.stats.cf" title="把这张表整表映射到当前对象（缺的属性自动新建）">
                    <button type="button" class="mcv-queue-action" @click.stop="autoMatchTable(item.table)">映射</button>
                  </a-tooltip>
                  <SourceTreeStatusIcon
                    v-if="scopeForTable(item.table)" kind="scope" :scope="scopeForTable(item.table)"
                    :readonly="!scopePayload.can_edit"
                    @activate="openScopeQuick(scopeNodeForTable(item.table), $event)"
                  />
                  <SourceTreeStatusIcon
                    kind="mapping" :status="item.stats.cf ? 'conflict' : item.percent === 100 ? 'mapped' : ''"
                    :title="item.stats.cf ? `${item.stats.cf} 个字段有映射冲突：${tableConflictText(item.table)}` : (onlyUnresolved ? `待定 ${item.unresolved} 个字段` : `已处理 ${item.stats.ok + item.stats.ig}/${item.stats.total} 个字段`)"
                    @activate="item.stats.cf ? focusTableConflict(item.table) : openTableInCanvas(item.table.key)"
                  />
                  <CanvasCardGrip
                    v-if="viewMode === 'table'"
                    :label="canvasPinLabel('table', item.table.key, item.table.alias || item.table.tableName)"
                    :pinned="pinnedTables.has(item.table.key)"
                    @toggle="toggleCanvasCard('table', item.table.key)"
                    @dragstart="startCanvasCardImport('table', item.table.key, $event)"
                    @dragend="canvasCardImport = null"
                  />
                </div>

                <!-- 字段层：最小单位，与右侧属性行同样式 -->
                <template v-if="isQueueTableOpen(item.table.key)">
                  <div
                    v-for="{ field, scopeNode } in item.fields"
                    :key="field.key"
                    class="mcv-qfield"
                    :class="{ 'is-focus': field.key === focusFieldKey }"
                    @click="focusQueueField(item.table, field)"
                  >
                    <span class="mcv-qfield-main">
                      <span class="mcv-qfield-name">{{ field.alias || field.comment || field.name }}</span>
                      <span v-if="(field.alias || field.comment) && (field.alias || field.comment) !== field.name" class="mcv-qfield-alias">{{ field.name }}</span>
                    </span>
                    <!-- 这段文本还能再结构化：给个标签，悬停能直接进处理节点 -->
                    <a-tooltip v-if="showStructureTag(field.key)" :title="structureHintOf(field.key).reason" :trigger="['hover', 'focus']">
                      <span
                        class="mcv-qhint"
                        :class="`is-${structureHintOf(field.key).kind}`"
                      >{{ structureHintOf(field.key).label }}</span>
                    </a-tooltip>
                    <a-tooltip v-if="showStructureTag(field.key)" :title="`打开处理节点，按推荐方式「${structureHintOf(field.key).label}」处理这个字段`" :trigger="['hover', 'focus']">
                      <button
                        type="button"
                        class="mcv-qparse"
                        @click.stop="parseQueueField(item.table, field)"
                      >解析</button>
                    </a-tooltip>
                    <SourceTreeStatusIcon
                      v-if="scopeNode.modelingScope" kind="scope" :scope="scopeNode.modelingScope"
                      :readonly="!scopePayload.can_edit"
                      @activate="openScopeQuick(scopeNode, $event)"
                    />
                    <SourceTreeStatusIcon
                      kind="mapping" :status="queueFieldMappingStatus[fieldStatusOf(field.key)]?.kind"
                      :focused="field.key === focusFieldKey"
                      :title="fieldStatusOf(field.key) === 'cf' ? fieldConflictText(field.key) || '映射冲突' : queueFieldMappingStatus[fieldStatusOf(field.key)]?.label"
                      @activate="focusQueueField(item.table, field)"
                    />
                  </div>
                </template>
              </div>
            </template>
          </section>
          <div v-if="!queueGroups.length" class="mcv-queue-empty">没有符合条件的表</div>
        </div>
      </aside>

      <!-- 中：画布 + 样本 -->
      <main class="mcv-main">
        <!-- 映射关系可按来源表或本体对象聚焦；投影仍保留原建模操作 -->
        <div class="mcv-modebar">
          <div class="mcv-modes" role="tablist">
            <button
              v-for="(meta, key) in MODE_META"
              :key="key"
              type="button"
              role="tab"
              class="mcv-mode"
              :class="{ 'is-on': viewMode === key }"
              :aria-selected="viewMode === key"
              @click="setViewMode(key)"
            >{{ meta.label }}</button>
          </div>
          <small v-if="projectionDraftError" role="alert">合并草稿读取失败，来源统计可能不完整。<button type="button" @click="draftRetry++">重新读取</button></small>
          <small v-else-if="viewMode === 'proj' && projectionModel?.edges?.some(edge => edge.draft)">{{ projectionModel.edges.filter(edge => edge.draft).length }} 条中间表草稿连线（虚线）。正式同步使用已发布映射。</small>
          <div v-if="viewMode === 'table'" class="mcv-focus-modes" role="group" aria-label="画布主体">
            <span>以</span>
            <button type="button" :class="{ 'is-on': mappingFocus === 'table' }" @click="setMappingFocus('table')">数据表为主体</button>
            <button type="button" :class="{ 'is-on': mappingFocus === 'object' }" @click="setMappingFocus('object')">本体对象为主体</button>
          </div>
          <CanvasJointExtraction v-if="viewMode === 'table' && activeTable" :key="projectId + '/' + activeTable.key"
            :table="activeTable" :tables="dataset.tables" :project-id="projectId" :ontology-id="dataset.ontologyId"
            @navigate="openTableInCanvas" @created="onCompositionDatasetCreated" />
          <span class="mcv-mode-hint">{{ MODE_META[viewMode].hint }}</span>
          <button v-if="viewMode !== 'proj'" type="button" class="mcv-mode-back" @click="setViewMode('proj')">← 回投影</button>
        </div>

        <div v-if="viewMode === 'proj' && dataset && !dataset.sources.length && !dataset.classes.length && !dataset.rawDomains.length" class="mcv-fatal">
          <strong>从添加数据来源开始建模</strong>
          <p>也可以先创建本体对象和业务域。</p>
          <div>
            <button type="button" class="mcv-btn is-primary" @click="router.push({ path: `/project/${projectId}/data-access` })">去添加数据来源</button>
            <button type="button" class="mcv-btn" @click="openCreateObject()">新建对象</button>
          </div>
        </div>
        <ProjectionCanvas
          v-else-if="viewMode === 'proj'"
          :model="projectionModel"
          :active-table-key="activeTableKey"
          :active-class-name="objectFocusClassName"
          :expanded-key="projectionExpandedKey"
          :fields="projectionFields"
          :commands="projectionCommands"
          @drill="drillFromProjection"
          @map="onProjectionMap"
          @map-new="onProjectionCreate"
          @expand="onProjectionExpand"
          @map-field="onProjectionMapField"
          @move-domain="onProjectionMoveDomain"
          @map-new-in-domain="onProjectionMapNewInDomain"
          @domain-new-with-object="onProjectionDomainWithObject"
          @command="onProjectionCommand"
        />

        <div
          v-show="viewMode === 'table'"
          ref="canvasRef"
          class="mcv-canvas"
          :class="{ 'is-panning': panState.active, 'is-wiring': Boolean(wire), 'is-picking': Boolean(pickMode) }"
          @mousedown="onCanvasMouseDown"
          @wheel="onWheel"
          @dragover="allowCanvasCardImport"
          @drop="dropCanvasCard"
        >
          <div ref="worldRef" class="mcv-world" :style="worldStyle">
            <svg class="mcv-wires" :width="worldWidth" :height="worldHeight">
              <defs>
                <marker id="mcv-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">
                  <path d="M0 0L10 5L0 10Z" fill="#818cf8"></path>
                </marker>
                <marker id="mcv-rel-out" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">
                  <path d="M0 0L10 5L0 10Z" fill="#818cf8"></path>
                </marker>
                <marker id="mcv-rel-in" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">
                  <path d="M0 0L10 5L0 10Z" fill="#f59e0b"></path>
                </marker>
              </defs>
              <path
                v-for="wireItem in wires"
                :key="wireItem.id"
                :d="wireItem.d"
                fill="none"
                :stroke="wireItem.color"
                :stroke-width="wireItem.width"
                :stroke-dasharray="wireItem.dash"
                :opacity="wireItem.opacity"
                style="pointer-events: stroke; cursor: pointer"
                @mousedown.stop
                @click.stop="selectRuleById(wireItem.ruleId)"
              ></path>
              <!-- 业务关系：虚线 + 线中间写关系名，说明这个对象连到别的对象（属性往往来自别的表/数据来源） -->
              <g v-for="relationWire in relationWires" :key="`rel-${relationWire.id}`" opacity="0.95">
                <path
                  :d="relationWire.d"
                  fill="none"
                  :stroke="relationWire.color"
                  :stroke-width="relationWire.hovered ? 2.2 : 1.4"
                  stroke-dasharray="5 4"
                  :marker-end="`url(#${relationWire.marker})`"
                ></path>
              </g>
              <g v-for="edge in unionPaths" :key="edge.id" class="mcv-compose-edge" @mousedown.stop @click.stop="openCompositionEdge(edge)">
                <path :d="edge.d" fill="none" :stroke="edge.mode === 'direct' ? '#8274cb' : '#0ea5e9'" stroke-width="2" />
                <path :d="edge.d" fill="none" stroke="transparent" stroke-width="12" style="pointer-events:stroke;cursor:pointer"><title>{{ edge.from }} → {{ edge.to }} · 点击配置连线</title></path>
              </g>
              <path v-if="wireGhostPath" :d="wireGhostPath" fill="none" stroke="#6366f1" stroke-width="2" stroke-dasharray="6 4"></path>
            </svg>

            <section v-if="savedUnion && unionPosition" class="mcv-card mcv-union-node" :style="{left:unionPosition.x+'px', top:unionPosition.y+'px',width:'230px'}">
              <header class="mcv-card-head" @mousedown="startCardDrag(unionCardKey, unionPosition, $event)">
                <strong>{{ savedUnion.kind === 'join' ? '关联连接' : '按行合并' }} · 中间表</strong>
                <button v-if="savedUnion.kind === 'join'" class="mcv-split-main" @click.stop="editUnion()">配置连接</button>
                <button class="mcv-icon-btn" aria-label="移除合并草稿" @click.stop="removeUnion">×</button>
              </header>
              <div v-if="canAppendSource" class="mcv-append" @dragover.prevent.stop @drop.prevent.stop="dropUnion(unionTables[0], savedUnion.kind)">松手追加这张表</div>
              <details v-if="foldedSnapshot" class="mcv-union-note">
                <summary>{{ savedUnion.sources.length }} 张来源表 · 历史快照{{ foldedSnapshot.row_count == null ? '' : ` ${foldedSnapshot.row_count} 项` }} · 数据来源 #{{ foldedSnapshot.datasource_id }}</summary>
                <div>历史实现曾提前物化中间表；逻辑合并同步直接读取来源表，不需要该快照。</div><code style="overflow-wrap:anywhere">{{ foldedSnapshot.table_name }}</code>
              </details>
              <div v-else class="mcv-union-note" title="中间表保存在当前对象的画布草稿中。正式同步使用已发布的映射。">{{ savedUnion.sources.length }} 张来源表 · 画布草稿</div>
              <CanvasCompositionDataset
                :key="unionCardKey"
                :plan="savedUnion"
                :tables="unionTables"
                :project-id="projectId"
                :disabled="unionSaving"
                @created="onCompositionDatasetCreated"
              />
              <CanvasAttributeRows v-slot="{ rows, markerClass }" class="mcv-union-fields" data-card-scroll
                :scope="rowOrderScope('intermediate', unionTargetClass)" :rows="savedUnion.columns" row-key="name"
                @scroll="measure" @layout-change="measure">
                <div v-for="c in rows" :key="c.name" class="mcv-union-field" :class="markerClass(c.name)" :data-union-input="c.name" :data-order-key="c.name">
                  <span class="mcv-compose-port">○</span>
                  <button type="button" draggable="true" data-row-grip :aria-label="`调整 ${c.name} 的顺序`" title="上下拖动排序，也可使用 ↑ ↓ 键" @mousedown.stop @click.stop>⠿</button>
                  <span class="mcv-union-column" :title="[c.name, c.description].filter(Boolean).join(' · ')"><span>{{ c.alias ? `${c.alias} · ${c.name}` : c.name }}</span><small v-if="c.description">{{ c.description }}</small></span>
                  <small>{{ c.type }}</small>
                  <button type="button" :aria-label="`拖动 ${c.name} 映射属性`" @mousedown.stop="startWire({...c, unionColumn:true}, $event)">○</button>
                </div>
              </CanvasAttributeRows>
              <template v-if="savedUnion.kind !== 'join'">
                <div class="mcv-newprop-row">
                  <button type="button" class="mcv-derived" @click.stop="startUnionColumn()">＋ 属性</button>
                  <div class="mcv-newprop" data-union-new :class="{'is-drop':dropAttrKey === 'union:new'}">拖字段到此新建属性</div>
                </div>
                <RowUnionEditor :plan="savedUnion" :tables="unionTables" :project-id="projectId" :busy="unionSaving" @save="saveUnion" />
              </template>
            </section>
            <!-- 源表卡 -->
            <section v-for="table in editableTables" :key="table.key" :data-canvas-card="`t:${table.key}`" class="mcv-card is-table" :style="cardStyle('table', table.key)">
                <div v-if="canDropUnion(table)" class="mcv-merge-zones">
                  <button v-if="!savedUnion || savedUnion.kind !== 'join'" @dragover.prevent.stop @drop.prevent.stop="dropUnion(table,'union')">按行合并 · 每条记录都保留</button>
                  <button v-if="!savedUnion || savedUnion.kind === 'join'" @dragover.prevent.stop @drop.prevent.stop="dropUnion(table,'join')">按关联字段连接 · 选择内 / 左外连接</button>
                </div>
              <header class="mcv-card-head" @mousedown="startCardDrag(`t:${table.key}`, cardPosition('table', table.key), $event)">
                <button v-if="unionLoaded" class="mcv-icon-btn" draggable="true" title="拖到另一张表或中间表进行合并" aria-label="拖表合并" @dragstart="startCanvasCardImport('table', table.key, $event)" @dragend="canvasCardImport=null">⠿</button>
                <span class="mcv-card-icon is-table">表</span>
                <div class="mcv-card-title">
                  <strong>{{ table.tableName }}</strong>
                  <em>{{ table.alias || '无中文名' }} · {{ rowCountText(table) }}</em>
                </div>
                <!-- 主按钮 = 把这张表整表映射到当前对象（没有对象时按表名新建，等价数据来源页右键「整体映射为本体对象」）；
                     小箭头只保留一个高级选项「只映射同名属性」，不再让用户先理解两套术语 -->
                <span class="mcv-split">
                  <a-tooltip :title="objectCard
                      ? `把这张表的字段按名称映射到「${objectCard.alias || objectCard.className}」，缺的属性自动新建`
                      : '按表名新建对象，并把这张表的字段映射为属性'" :trigger="['hover', 'focus']">
                    <button
                      type="button"
                      class="mcv-split-main"
                      @click.stop="withCanvasTable(table, mapTableToObject)"
                    >{{ objectCard ? '映射整表' : '映射为本体对象' }}</button>
                  </a-tooltip>
                  <a-dropdown trigger="click" placement="bottomRight" overlay-class-name="mcv-menu-pop">
                    <button type="button" class="mcv-split-caret" @click.stop>▾</button>
                    <template #overlay>
                      <a-menu @click="withCanvasTable(table, () => onAutoMatchMenu($event))">
                        <a-menu-item key="create">
                          <div class="mcv-menu-title">整表映射（缺的属性自动新建）</div>
                          <div class="mcv-menu-desc">新表第一次建模用这个：字段 → 同名属性，没有的属性按字段名建</div>
                        </a-menu-item>
                        <a-menu-item key="existing" :disabled="!objectCard || !objectCard.attributes.length">
                          <div class="mcv-menu-title">只映射同名属性（不新建属性）</div>
                          <div class="mcv-menu-desc">对象已经有属性时用：只把能对上的字段接上，不新增属性</div>
                        </a-menu-item>
                      </a-menu>
                    </template>
                  </a-dropdown>
                </span>
                <a-tooltip title="查看数据样本">
                  <button type="button" class="mcv-icon-btn" @click="openSamples(table.key)" aria-label="查看数据样本"><TableOutlined /></button>
                </a-tooltip>
              </header>
              <div class="mcv-card-stats">
                <a-tooltip title="只看已映射的字段（再点一次取消）">
                  <button
                    type="button"
                    class="mcv-mini-stat is-ok is-click"
                    :class="{ 'is-on': fieldStatusFilter === 'ok' }"
                    @click="withCanvasTable(table, () => toggleFieldFilter('ok'))"
                  >已映射 {{ tableStatsOnCanvas(table).ok }}</button>
                </a-tooltip>
                <a-tooltip :title="unresolvedCountOfTable(table) ? `其中 ${unresolvedCountOfTable(table)} 个是系统标记的「待定」字段` : '只看未映射的字段'">
                  <button
                    type="button"
                    class="mcv-mini-stat is-un is-click"
                    :class="{ 'is-on': fieldStatusFilter === 'un' }"
                    @click="withCanvasTable(table, () => toggleFieldFilter('un'))"
                  >未映射 {{ tableStatsOnCanvas(table).un }}</button>
                </a-tooltip>
                <a-tooltip title="只看有冲突的字段（类型不兼容、两条规则写同一属性…）">
                  <button
                    type="button"
                    class="mcv-mini-stat is-cf is-click"
                    :class="{ 'is-on': fieldStatusFilter === 'cf', 'is-muted': !tableStatsOnCanvas(table).cf }"
                    @click="withCanvasTable(table, () => toggleFieldFilter('cf'))"
                  >冲突 {{ tableStatsOnCanvas(table).cf }}</button>
                </a-tooltip>
                <a-tooltip :title="selectionMode ? '退出多选（Esc）' : '多选：批量映射、批量断开、批量忽略'" :trigger="['hover', 'focus']">
                  <button
                    type="button"
                    class="mcv-mini-stat is-click mcv-multi"
                    :class="{ 'is-on': selectionMode }"
                    @click="toggleSelectionMode"
                  >{{ selectionMode ? '多选中' : '多选' }}</button>
                </a-tooltip>
                <a-input
                  v-if="table.fields.length > 6"
                  v-model:value="fieldSearch"
                  class="mcv-field-search"
                  size="small"
                  allow-clear
                  placeholder="筛字段"
                />
              </div>
              <div v-if="!fieldsOnCanvas(table).length" class="mcv-fields-empty">
                {{ onlyUnresolved ? '这张表没有「待定」字段了' : fieldStatusFilter ? '没有这一类的字段' : '没有匹配的字段' }}
                <button v-if="fieldFilterActive" type="button" class="mcv-link" @click="clearFieldFilters">取消筛选</button>
              </div>
              <div class="mcv-card-body" data-card-scroll @scroll="measure">
                <div
                  v-for="field in fieldsOnCanvas(table)"
                  :key="field.key"
                  class="mcv-row is-field"
                  :class="{
                    'is-focus': field.key === focusFieldKey,
                    'is-ignored': fieldStatusOf(field.key) === 'ig',
                    'is-suspect': fieldStatusOf(field.key) === 'cf',
                    'is-pickable': pickMode === 'merge',
                    'is-selected': selectedFields.has(field.key),
                  }"
                  :data-field-key="field.key"
                  @click.stop="onFieldClick(field, $event)"
                >
                  <span v-if="selectionMode" class="mcv-check" :class="{ 'is-on': selectedFields.has(field.key) }"></span>
                  <span class="mcv-key" :class="{ 'is-pk': field.isPrimaryKey }">{{ field.isPrimaryKey ? 'K' : '' }}</span>
                  <span class="mcv-row-name">{{ field.name }}</span>
                  <span class="mcv-row-alias">{{ field.alias || field.comment || '' }}</span>
                  <a-tooltip v-if="showStructureTag(field.key)" :title="`${structureHintOf(field.key).reason}（点这里插处理节点）`" :trigger="['hover', 'focus']">
                    <span
                      class="mcv-row-hint"
                      :class="`is-${structureHintOf(field.key).kind}`"
                      @click.stop="parseQueueField(table, field)"
                    >{{ structureHintOf(field.key).label }}</span>
                  </a-tooltip>
                  <span v-else class="mcv-row-type">{{ field.type }}</span>
                  <span
                    class="mcv-port is-right"
                    :class="`is-${fieldStatusOf(field.key)}`"
                    :data-port="`field:${field.key}`"
                    :data-field-key="field.key"
                    @mousedown.stop="startWire(field, $event)"
                  ></span>
                </div>
              </div>
            </section>

            <!-- 处理节点 -->
            <div
              v-for="node in opNodes"
              :key="node.rule.id"
              class="mcv-op"
              :class="{ 'is-selected': node.rule.id === focusRuleId }"
              :style="{ left: `${node.x}px`, top: `${node.top}px`, width: `${node.width}px` }"
              @click.stop="selectRule(node.rule)"
            >
              <div class="mcv-op-head">
                <span class="mcv-kind" :style="{ background: kindColor(node.kind) }">{{ kindLabel(node.kind) }}</span>
                <span class="mcv-op-name">{{ methodLabel(node.rule) }}</span>
              </div>
              <div class="mcv-op-note">{{ node.note }}</div>
            </div>

            <!-- 对象卡 -->
            <section v-for="object in editableObjects" :key="object?.className || 'empty'" :data-canvas-card="`o:${object?.className || 'empty'}`" class="mcv-card is-object" :class="{ 'is-empty': !object }" :style="cardStyle('object', object?.className || 'empty')">
              <template v-if="object">
                <header class="mcv-card-head" @mousedown="startCardDrag(`o:${object.className}`, cardPosition('object', object.className), $event)">
                  <span class="mcv-card-icon is-object" :style="{ background: object.domainColor }">对象</span>
                  <div class="mcv-card-title">
                    <strong>{{ object.alias || object.className }}</strong>
                    <em>
                      {{ object.className }} · {{ object.domainName }}
                      <a-tooltip v-if="objectSourceTables.length > 1" :title="objectSourceTableText">
                        <span class="mcv-src-count">{{ objectSourceTables.length }} 张表供数</span>
                      </a-tooltip>
                    </em>
                  </div>
                  <a-tooltip title="对象设置：业务域 / 身份规则 / 中文名 / 描述（复用本体对象设置弹框）" :trigger="['hover', 'focus']">
                    <button
                      type="button"
                      class="mcv-icon-btn"
                      @click.stop="openObjectSettings(object)"
                       aria-label="对象设置"
                     ><SettingOutlined /></button>
                  </a-tooltip>
                  <a-popover :open="objPickerOpen === object.className" @update:open="objPickerOpen = $event ? object.className : false" trigger="click" placement="bottomRight" overlay-class-name="mcv-obj-pop">
                    <template #content>
                      <div class="mcv-obj-picker">
                        <div class="mcv-obj-picker-head">切换对象卡</div>
                        <p class="mcv-obj-picker-tip">换完再拖字段，就写到这个对象。一张表可以写多个对象，一个对象也可以由多张表一起供数。</p>
                        <a-select
                          class="mcv-obj-select"
                          size="small"
                          show-search
                          :options="objectPickerOptions"
                          :value="object?.className"
                          :filter-option="filterObjectOption"
                          placeholder="搜索对象（中文名 / className）"
                          @change="switchObject"
                        />
                        <div v-if="tableTargetClasses.length" class="mcv-obj-quick">
                          <span>这张表写过的对象</span>
                          <button
                            v-for="item in tableTargetClasses.slice(0, 5)"
                            :key="item.className"
                            type="button"
                            :class="{ 'is-on': item.className === object.className }"
                            @click="switchObject(item.className)"
                          >{{ item.alias }} · {{ item.count }}</button>
                        </div>
                        <button v-if="objectOverrideKey" type="button" class="mcv-obj-reset" @click="resetObjectOverride">回到自动判定的主对象</button>
                      </div>
                    </template>
                    <a-tooltip title="切换对象卡（一张表的字段可以写到多个对象）" :trigger="['hover', 'focus']">
                      <button type="button" class="mcv-icon-btn" aria-label="切换对象卡"><SwapOutlined /></button>
                    </a-tooltip>
                  </a-popover>
                </header>
                <div class="mcv-card-stats">
                  <span class="mcv-mini-stat">{{ attributesOfCanvasObject(object).length }} 属性</span>
                  <a-tooltip title="只看已映射的属性（再点一次取消）">
                    <button
                      type="button"
                      class="mcv-mini-stat is-ok is-click"
                      :class="{ 'is-on': attrStatusFilter === 'ok' }"
                      @click="withCanvasObject(object, () => toggleAttrFilter('ok'))"
                    >已映射 {{ objectStatsOnCanvas(object).ok }}</button>
                  </a-tooltip>
                  <a-tooltip title="只看还没有来源的属性">
                    <button
                      type="button"
                      class="mcv-mini-stat is-un is-click"
                      :class="{ 'is-on': attrStatusFilter === 'un' }"
                      @click="withCanvasObject(object, () => toggleAttrFilter('un'))"
                    >无来源 {{ objectStatsOnCanvas(object).un }}</button>
                  </a-tooltip>
                  <a-tooltip title="只看有冲突的属性">
                    <button
                      type="button"
                      class="mcv-mini-stat is-cf is-click"
                      :class="{ 'is-on': attrStatusFilter === 'cf', 'is-muted': !objectStatsOnCanvas(object).cf }"
                      @click="withCanvasObject(object, () => toggleAttrFilter('cf'))"
                    >冲突 {{ objectStatsOnCanvas(object).cf }}</button>
                  </a-tooltip>
                </div>
                <div v-if="!attributesOnCanvas(object).length" class="mcv-fields-empty">
                  没有匹配的属性
                  <button type="button" class="mcv-link" @click="attrStatusFilter = ''">取消筛选</button>
                </div>
                <CanvasAttributeRows v-slot="{ rows, markerClass }" class="mcv-card-body" data-card-scroll
                  :scope="rowOrderScope('object', object.className)" :rows="attributesOfCanvasObject(object)"
                  :visible-rows="attributesOnCanvas(object)" row-key="key" @scroll="measure" @layout-change="measure">
                  <div
                    v-for="attribute in rows"
                    :key="attribute.key"
                    class="mcv-row is-attr"
                    :data-order-key="attribute.key"
                    :class="[markerClass(attribute.key), {
                      'is-focus': attribute.key === focusAttrKey,
                      'is-suspect': attributeStatusOf(attribute.key) === 'cf',
                      'is-pending': attribute.pending,
                      'is-drop': dropAttrKey === attribute.key,
                      'is-selected': selectedAttrs.has(attribute.key),
                      'is-multi': selectionMode,
                    }]"
                    :data-attr-key="attribute.key"
                    @click.stop="onAttributeClick(attribute, $event)"
                    @mouseenter="dropAttrKey = attribute.key"
                    @mouseleave="dropAttrKey = ''"
                  >
                    <span v-if="selectionMode" class="mcv-check" :class="{ 'is-on': selectedAttrs.has(attribute.key) }"></span>
                    <span
                      v-if="!attribute.systemGeneratedIdentity"
                      class="mcv-port is-left"
                      :class="`is-${attributeStatusOf(attribute.key)}`"
                      :data-port="`attr:${attribute.key}`"
                      :data-attr-key="attribute.key"
                    ></span>
                    <button type="button" draggable="true" data-row-grip :aria-label="`调整 ${attribute.alias || attribute.name} 的顺序`" title="上下拖动排序，也可使用 ↑ ↓ 键" @mousedown.stop @click.stop>⠿</button>
                    <span
                      class="mcv-key"
                      :class="{ 'is-pk': attribute.isIdentity || attribute.isPrimaryKey }"
                    >{{ attribute.isIdentity || attribute.isPrimaryKey ? 'K' : '' }}</span>
                    <span class="mcv-row-name is-attr-name">{{ attribute.alias || attribute.name }}</span>
                    <span class="mcv-row-alias is-code">{{ attribute.name }}</span>
                    <a-tooltip v-if="attributeExternalTables.get(attribute.key)" :title="`这个属性在本表之外还有来源：${attributeExternalDetail.get(attribute.key) || attributeExternalTables.get(attribute.key).join('、')}`" :trigger="['hover', 'focus']">
                      <span
                        class="mcv-other-src"
                      >他表</span>
                    </a-tooltip>
                    <span v-if="attribute.pending" class="mcv-pending">待新建</span>
                    <template v-else>
                      <a-tooltip
                        v-if="ruleMissingOf(attribute.key)"
                        placement="top"
                        title="映射已保存，但还没有可执行规则，同步时这条映射不会执行。请检查映射方式和参数。"
                      >
                        <span class="mcv-rule-missing">规则未生成</span>
                      </a-tooltip>
                      <span class="mcv-method" :style="{ color: methodColorOf(attribute.key) }">{{ methodTextOf(attribute.key) }}</span>
                    </template>
                    <span class="mcv-row-type">{{ attributeTypeOf(attribute) }}</span>
                    <a-tooltip
                      v-if="relationAnchorMap.get(attribute.key)"
                      placement="top"
                      overlay-class-name="mcv-rel-tip"
                      :title="relationTipText(attribute.key)"
                    >
                      <span
                        class="mcv-port is-right is-rel"
                        :class="{ 'is-hover': relationAnchorMap.get(attribute.key).some(node => node.className === hoveredRelation) }"
                        @click.stop="focusRelationByAttr(attribute.key)"
                        @mouseenter="hoveredRelation = (relationAnchorMap.get(attribute.key) || [])[0]?.className || ''"
                        @mouseleave="hoveredRelation = ''"
                      ></span>
                    </a-tooltip>
                  </div>
                </CanvasAttributeRows>
                <div class="mcv-newprop-row">
                  <button type="button" class="mcv-derived" :aria-label="`新增属性 ${object.alias || object.className}`" @click="openCanvasAttributeEditor(object)">＋ 属性</button>
                  <div
                    class="mcv-newprop"
                    :class="{ 'is-drop': dropAttrKey === `new:${object.className}` }"
                    :data-attr-new="object.className"
                    @mouseenter="dropAttrKey = `new:${object.className}`"
                    @mouseleave="dropAttrKey = ''"
                  >拖字段到此新建属性</div>
                </div>
              </template>
              <template v-else>
                <div class="mcv-object-empty">
                  <span class="mcv-card-icon is-object">对象</span>
                  <strong>这张表还没有对应的本体对象</strong>
                  <p v-if="dataset?.classes.length">新建一个同名对象，或直接挑一个已有对象（一张表可以写多个对象）。</p>
                  <p v-else>这是第一个对象：按表名新建后，字段就能接到属性上了。</p>
                  <div class="mcv-object-empty-actions">
                    <button type="button" class="mcv-btn is-primary" :disabled="creatingObject" @click="createObjectForTable">
                      {{ creatingObject ? '创建中…' : '按表名新建对象' }}
                    </button>
                    <a-popover v-if="dataset?.classes.length" v-model:open="objPickerOpen" trigger="click" placement="right" overlay-class-name="mcv-obj-pop">
                      <template #content>
                        <div class="mcv-obj-picker">
                          <div class="mcv-obj-picker-head">挑一个已有对象</div>
                          <p class="mcv-obj-picker-tip">选完对象卡就切过去，拖字段 / 点「映射整表」都写到它。</p>
                          <a-select
                            class="mcv-obj-select"
                            size="small"
                            show-search
                            :options="objectPickerOptions"
                            :value="object?.className"
                            :filter-option="filterObjectOption"
                            placeholder="搜索对象（中文名 / className）"
                            @change="switchObject"
                          />
                        </div>
                      </template>
                      <button type="button" class="mcv-btn">选已有对象</button>
                    </a-popover>
                  </div>
                </div>
              </template>
            </section>

            <!-- 关联对象：每条都带关系名虚线，锚在自己那个连接属性上 -->
            <a-tooltip
              v-for="related in relatedNodes"
              :key="related.key"
              placement="left"
              overlay-class-name="mcv-rel-tip"
              :title="related.tooltip || related.detail || related.hint"
            >
              <div
                class="mcv-related"
                :class="`is-${related.kind}`"
                :style="{ left: `${mappingColumns.relationX}px`, top: `${related.top}px`, width: `${GEO.relW}px` }"
                @click.stop="focusRelated(related)"
                @contextmenu.prevent.stop="related.kind !== 'more' && openEditRelation(related)"
                @mouseenter="hoveredRelation = related.className"
                @mouseleave="hoveredRelation = ''"
              >
                <div class="mcv-related-text">
                  <template v-if="related.kind !== 'more'">
                    <span class="mcv-related-type">对象关系</span>
                    <span class="mcv-related-name">{{ related.sourceLabel }} <span class="mcv-related-predicate">— {{ related.relationName }} →</span> {{ related.targetLabel }}</span>
                    <span v-if="related.joinText" class="mcv-related-hint">连接字段：{{ related.joinText }}</span>
                  </template>
                  <template v-else>
                    <span class="mcv-related-name">{{ related.alias }}</span>
                    <span class="mcv-related-hint">{{ related.hint }}</span>
                  </template>
                </div>
              </div>
            </a-tooltip>
          </div>

          <!-- 画布浮层 -->
          <div v-if="activeTable" class="mcv-ctx">
            <div v-if="navigableTables.length > 1" class="mcv-nav">
              <a-tooltip title="上一张表" placement="bottom"><button type="button" :disabled="!canPrevTable" @click="goTable(-1)">‹</button></a-tooltip>
              <span>{{ tablePos }} / {{ navigableTables.length }}</span>
              <a-tooltip title="下一张表" placement="bottom"><button type="button" :disabled="!canNextTable" @click="goTable(1)">›</button></a-tooltip>
            </div>
            <span class="mcv-ctx-chip">
              <em>表</em>
              <span class="mcv-mono">{{ activeTable.tableName }}</span>
              <b>→</b>
              <em>对象</em>
              <span>{{ objectCard ? objectCard.alias || objectCard.className : '未选择' }}</span>
              <span class="mcv-ctx-stat">已映射 {{ activeStats.ok + activeStats.cf }} / {{ activeStats.total }}</span>
              <span v-if="doneTables.has(activeTable.key)" class="mcv-ctx-done">已完成</span>
            </span>
          </div>

          <div class="mcv-tools">
            <button type="button" class="mcv-tool" @click="openCreateObject()">＋ 新建对象</button>
            <a-tooltip placement="bottom" :title="onlyUnresolved ? '退出待定筛选' : `${unresolvedTotal} 个字段只有系统留下的「待定」标记（没有目标属性），点这里只看它们`">
              <button
                type="button"
                class="mcv-tool is-todo"
                :class="{ 'is-on': onlyUnresolved }"
                :disabled="!unresolvedTotal"
                @click="toggleOnlyUnresolved"
              >待定字段{{ unresolvedTotal ? ` ${unresolvedTotal}` : '' }}</button>
            </a-tooltip>

            <!-- 没有冲突就不出现这个按钮 -->
            <a-tooltip v-if="activeStats.cf" placement="bottom" title="仅将当前表中类型不兼容的简单直连改为类型转换。其他问题请点字段逐条处理。">
              <button type="button" class="mcv-tool is-warn has-issue" @click="runFixIssues">
                批量改用类型转换
              </button>
            </a-tooltip>

            <a-tooltip v-if="onlyUnresolved" title="把这些只有待定标记、对象上没有同名属性的字段一次性标为忽略（仍可重新映射）" placement="bottom">
              <button type="button" class="mcv-tool" :disabled="!unresolvedActive" @click="ignoreUnresolvedFields">
                忽略待定 {{ unresolvedActive }}
              </button>
            </a-tooltip>

            <a-popover trigger="click" placement="bottomRight" overlay-class-name="mcv-help-pop">
              <template #content>
                <div class="mcv-help">
                  <div class="mcv-help-row">
                    <b>映射整表（表卡右上角）</b>
                    <p>把这张表还没映射的字段按名称接到本体：同名属性直接接上，缺的属性可选是否新建。菜单里两种范围。</p>
                  </div>
                  <div class="mcv-help-row">
                    <b>待定字段 N</b>
                    <p>系统识别时判不出来、只留了一个「待定」标记的字段（没有目标属性）。点开只看它们，可批量忽略。</p>
                  </div>
                  <div class="mcv-help-row">
                    <b>处理映射冲突</b>
                    <p>点击红色状态标记可打开有问题的规则。批量转换只处理简单直连的类型不兼容，重复来源需要确认取值方式。</p>
                  </div>
                  <div class="mcv-help-row">
                    <b>完成本表</b>
                    <p>标记这张表建完，自动跳到下一张没建完的表；也可以用左上角 ‹ › 手动翻上一张 / 下一张。</p>
                  </div>
                  <div class="mcv-help-row">
                    <b>多选（表卡统计行右侧）</b>
                    <p>勾上多个字段后可一次映射、断开或忽略；按住 Shift / Ctrl 点任意行也能直接多选。对象行的属性同样能多选，用来断开这些属性的来源。</p>
                  </div>
                  <div class="mcv-help-row">
                    <b>点统计数字就是筛选</b>
                    <p>卡片上的「已映射 / 未映射 / 冲突」都能点：点一下只看这一类，再点取消。和顶栏「待定字段」、卡内「筛字段」可以叠加。</p>
                  </div>
                </div>
              </template>
              <button type="button" class="mcv-tool is-help">?</button>
            </a-popover>

            <button type="button" class="mcv-tool is-primary" @click="markTableDone">完成本表</button>
          </div>

          <div v-if="pickMode" class="mcv-pickbar">
            <span>{{ pickMode === 'merge' ? `合并：点其它字段加入「${focusRule?.sources?.[0]?.fieldName || ''}」这一组` : '拆分：点本体属性勾选要写入的目标' }}</span>
            <button type="button" @click="cancelPick">结束</button>
          </div>

          <div v-if="showCanvasTip && !pickMode && !selectionMode" class="mcv-tip">
            <span>拖动字段右侧的圆点到属性即可映射；点连线可以改映射方式、拆分或合并。</span>
            <button type="button" aria-label="收起提示" @click="dismissCanvasTip">×</button>
          </div>

          <!-- 多选操作条：只在多选模式出现，和上面的新手提示同一个位置 -->
          <div v-if="selectionMode && !pickMode" class="mcv-selbar">
            <span class="mcv-selbar-count">
              {{ selectionSize ? `已选 ${selectionSize} 个${selectedFields.size ? '字段' : '属性'}` : '点行首方框勾选' }}
            </span>

            <template v-if="selectedFields.size">
              <a-tooltip :title="objectCard ? '把选中的字段按名称接到本体已有属性上，不新建属性' : '先给这张表确定目标对象'">
                <button type="button" class="mcv-selbar-btn is-primary" :disabled="!objectCard" @click="bulkMatchSelected(false)">接到同名属性</button>
              </a-tooltip>
              <a-tooltip :title="objectCard ? '同名属性接上，缺的按字段名批量新建' : '先给这张表确定目标对象'">
                <button type="button" class="mcv-selbar-btn" :disabled="!objectCard" @click="bulkMatchSelected(true)">新建属性并接</button>
              </a-tooltip>
              <button type="button" class="mcv-selbar-btn" @click="bulkDisconnectSelected">断开映射</button>
              <button type="button" class="mcv-selbar-btn" @click="bulkIgnoreSelected">忽略</button>
            </template>

            <template v-else-if="selectedAttrs.size">
              <button type="button" class="mcv-selbar-btn is-primary" @click="bulkDisconnectAttributes">断开这些属性的来源</button>
            </template>

            <span class="mcv-selbar-split"></span>
            <button
              type="button"
              class="mcv-selbar-btn is-ghost"
              @click="selectedAttrs.size ? selectUnmappedAttributes() : selectUnmappedFields()"
            >{{ selectedAttrs.size ? '全选无来源' : '全选未映射' }}</button>
            <button type="button" class="mcv-selbar-btn is-ghost" @click="clearSelection">清空</button>
            <a-tooltip title="退出多选（Esc）" :trigger="['hover', 'focus']">
              <button type="button" class="mcv-selbar-close" @click="toggleSelectionMode">×</button>
            </a-tooltip>
          </div>

          <div class="mcv-legend">
            <span class="mcv-legend-item"><i class="is-ok"></i>已映射</span>
            <span class="mcv-legend-item"><i class="is-un"></i>未映射</span>
            <span class="mcv-legend-item"><i class="is-cf"></i>冲突</span>
            <span class="mcv-legend-split"></span>
            <span class="mcv-legend-line" style="border-top-color: #a5b4fc"></span><span>直接</span>
            <span class="mcv-legend-line" style="border-top-color: #0ea5e9"></span><span>转换</span>
            <span class="mcv-legend-line" style="border-top-color: #8b5cf6"></span><span>拆分</span>
            <span class="mcv-legend-line" style="border-top-color: #14b8a6"></span><span>合并</span>
            <span class="mcv-legend-line" style="border-top-color: #d946ef"></span><span>派生</span>
            <span class="mcv-legend-split"></span>
            <span class="mcv-legend-line is-dashed" style="border-top-color: #818cf8"></span><span>业务关系</span>
            <i class="mcv-legend-ring"></i><span>关系连接点</span>
          </div>

          <div class="mcv-zoom">
            <button type="button" @click="zoomBy(1 / 1.15)">−</button>
            <span>{{ Math.round((view.zoom || 0) * 100) }}%</span>
            <button type="button" @click="zoomBy(1.15)">＋</button>
            <a-tooltip title="适应画布">
              <button type="button" @click="fitView">适</button>
            </a-tooltip>
          </div>

          <aside v-if="composeEdge" class="mcv-edge-settings" aria-label="字段连线" @mousedown.stop @wheel.stop @keydown.esc.stop="composeEdge=null">
            <header><strong>{{ composeEdge.branch < 0 ? '中间表' : unionTables[composeEdge.branch]?.tableName }} → {{ composeEdge.to }}</strong><button type="button" aria-label="关闭连线设置" @click="composeEdge=null">×</button></header>
            <CanvasInspector embedded embedded-compound :key="JSON.stringify([composeEdge.name,composeEdge.branch])" :field="{name:composeEdge.from}" :rule="composeEdge.rule" :attribute="{type:composeEdge.type}" :saving="unionSaving" @action="compositionAction" />
          </aside>
          <!-- 浮框：点源字段 → 往右展开；点本体属性 → 往左展开（原型那两处交互） -->
          <CanvasInspector
            v-if="inspector.open"
            :project-id="Number(projectId)"
            :ontology-id="Number(dataset?.ontologyId)"
            :kind="inspector.kind"
            :field="focusField"
            :source-field="focusSourceField"
            :attribute="focusTargetAttribute"
            :rule="focusRule"
            :current-attr-key="currentRuleAttrKey"
            :issues="focusIssues"
            :samples="focusFieldSamples"
            :null-rate="focusFieldNullRate"
            :object-groups="inspectorGroups"
            :compound-output-options="compoundOutputOptions"
            :independent-compound-output="independentCompoundOutput"
            :lookup-tables="lookupTables"
            :target-label="focusTargetLabel"
            :pending-target="Boolean(focusRule?.targets?.some(target => pendingAttrKeys.has(target.attrKey)))"
            :pick-mode="pickMode"
            :auto-mode="inspector.autoMode"
            :structure-hint="focusFieldStructure"
            :advice="fieldAdvice"
            :can-check="Boolean(focusRule?.mappingId) && !focusRule?.dirty"
            :check-running="ruleCheck.running"
            :check-result="ruleCheck.ruleId === focusRule?.id ? ruleCheck.result : null"
            :check-error="ruleCheck.ruleId === focusRule?.id ? ruleCheck.error : ''"
            :rule-dirty="Boolean(focusRule?.dirty || focusRule?.removed)"
            :dirty-count="dirtyCount"
            :saving="saving"
            :anchor="inspectorAnchor"
            :max-height="inspectorAnchor.maxHeight"
            @action="onInspectorAction"
          />
        </div>

        <WorkbenchModelingScopeQuickEdit
          :open="scopeQuickOpen"
          :node="scopeQuickNode"
          :anchor="scopeQuickAnchor"
          :scope="scopePayload"
          :previewing="scopePreviewing"
          :saving="scopeSaving"
          @update:open="scopeQuickOpen = $event"
          @preview-impact="handleScopePreview"
          @confirm-save="handleScopeSave"
          @refresh-scope="refreshScope"
          @review-reference="reviewScopeReference"
        />

        <ObjectModal
          :open="objectSettingsOpen"
          :is-editing="objectSettingsEditing"
          identity-mode="full"
          :can-edit="true"
          :form-data="objectSettingsForm"
          :domains="objectSettingsDomainOptions"
          :source-schema-tables="dataset?.tables || []"
          :loading="objectSettingsSaving"
          @cancel="objectSettingsOpen = false"
          @ok="saveObjectSettings"
          @add-domain="handleAddDomain"
          @validate-identity="handleObjectSettingsValidate"
        />

        <RelationModal
          :open="relationOpen"
          :is-editing="Boolean(relationEditingKey)"
          :persisted="Boolean(relationEditingKey)"
          :nav-active-relation-key="relationEditingKey || ''"
          :inline-preview="scopePayload.inline_preview !== false"
          :project-id="projectId"
          :ontology-id="dataset?.ontologyId || 0"
          :form-data="relationForm"
          :classes="relationClassOptions"
          :source-schema-tables="dataset?.tables || []"
          :mapping-definitions="dataset?.definitions || []"
          :loading="relationSaving"
          :relationship-key="relationEditingKey"
           :draft-pending="Boolean(pendingRelationshipEdits[relationEditingKey])"
           @validation-settled="load({ keepView: true })"
          @cancel="relationOpen = false"
          @ok="saveRelation"
          @open-modeling-scope="openRelationScope"
        />

        <DomainModal
          :open="domainOpen"
          :is-editing="Boolean(domainEditingKey)"
          :form-data="domainForm"
          :domains="domainOptions"
          :loading="domainSaving"
          @cancel="domainOpen = false"
          @ok="saveDomain"
        />

        <WorkbenchDatasourceModal
          v-model:open="attachDatasourceOpen"
          :loading="datasourceCreating"
          :project-id="projectId"
          mode="create"
          @create="handleAttachDatasource"
        />

        <CanvasSamplePanel
          v-show="viewMode === 'table'"
          :open="samplesOpen"
          :loading="activeSamples.loading"
          :table-key="samplesTableKey"
          :current-key="activeTableKey"
          :row-count="samplesTable?.rowCount || 0"
          :columns="activeSamples.columns"
          :rows="activeSamples.rows"
          :empty-reason="activeSamples.emptyReason"
          :table-options="dataset?.tables || []"
          :focus-field="focusField?.name || ''"
          :field-meta="sampleColumnMeta"
          @toggle="samplesOpen = !samplesOpen"
          @select-table="openSamples"
          @focus-field="focusFieldByName"
        />
      </main>

      <!-- 右：本体模型树（字段/属性的编辑走画布上的浮框，不再挤占这一栏） -->
      <aside class="mcv-tree">
        <!-- 必须带指令：裸 <template> 是惰性模板，里面的树一个节点都不会渲染 -->
        <template v-if="dataset">
          <div class="mcv-tree-head">
            <div class="mcv-pane-title">本体模型</div>
            <span class="mcv-tree-meta">{{ domainCount }} 域 · {{ dataset?.classes.length || 0 }} 对象 · {{ attributeCount }} 属性</span>
          </div>
          <div class="mcv-tree-actions">
            <button type="button" class="mcv-tool" @click="openCreateObject()">＋ 新建对象</button>
            <button type="button" class="mcv-tool" @click="openCreateDomain()">＋ 新建业务域</button>
          </div>
          <div class="mcv-search">
            <a-input v-model:value="treeSearch" allow-clear placeholder="搜索对象 / 属性" />
          </div>
          <div class="mcv-tree-hint">拖动行尾手柄加入画布，拖字段圆点连到属性</div>
          <div class="mcv-tree-body">
            <section v-for="domain in treeDomains" :key="domain.key" class="mcv-domain">
              <div class="mcv-domain-toolbar">
                <button type="button" class="mcv-domain-head" :aria-expanded="isDomainOpen(domain.key)" @click="toggleDomain(domain.key)">
                  <span class="mcv-chevron">{{ isDomainOpen(domain.key) ? '▾' : '▸' }}</span>
                  <span class="mcv-domain-dot" :style="{ background: domain.color }"></span>
                  <a-tooltip :title="domain.name" :trigger="['hover', 'focus']">
                    <span class="mcv-tree-node-text">
                       <strong class="mcv-domain-name">{{ domain.name }}</strong>
                       <span class="mcv-tree-node-sub">{{ domain.objects.length }} 对象 · {{ domain.attributeCount }} 属性</span>
                     </span>
                  </a-tooltip>
                </button>
                <template v-if="domain.isReal">
                  <a-tooltip title="在此域新建对象" :trigger="['hover', 'focus']">
                    <button type="button" class="mcv-pin-card" :aria-label="`在 ${domain.name} 新建对象`" @click="openCreateObject(domain.key)"><PlusOutlined /></button>
                  </a-tooltip>
                  <a-tooltip title="编辑业务域" :trigger="['hover', 'focus']">
                    <button type="button" class="mcv-pin-card" :aria-label="`编辑业务域 ${domain.name}`" @click="openEditDomain(domain.key)"><EditOutlined /></button>
                  </a-tooltip>
                  <a-tooltip title="删除业务域" :trigger="['hover', 'focus']">
                    <button type="button" class="mcv-pin-card is-danger" :aria-label="`删除业务域 ${domain.name}`" @click="deleteDomainOf(domain.key, domain.name)"><DeleteOutlined /></button>
                  </a-tooltip>
                </template>
              </div>
              <template v-if="isDomainOpen(domain.key)">
                <div v-for="object in domain.objects" :key="object.className" class="mcv-object">
                  <div class="mcv-object-row" :class="{ 'is-current': object.className === objectCard?.className }" :draggable="viewMode === 'table'" @dragstart="startCanvasCardImport('object', object.className, $event)" @dragend="canvasCardImport = null" @click="focusObject(object)">
                    <button type="button" class="mcv-chevron-btn" :aria-expanded="isObjectOpen(object.className)" :aria-label="isObjectOpen(object.className) ? '收起属性' : '展开属性'" @click.stop="toggleObject(object.className)">
                      {{ isObjectOpen(object.className) ? '▾' : '▸' }}
                    </button>
                    <span class="mcv-tree-node-text">
                       <span class="mcv-object-name">{{ object.alias || object.className }}</span>
                       <span v-if="object.alias && object.alias !== object.className" class="mcv-tree-node-sub">{{ object.className }}</span>
                     </span>
                    <span class="mcv-object-count">{{ object.mapped }}/{{ object.attributes.length }}</span>
                    <a-tooltip title="编辑对象" :trigger="['hover', 'focus']">
                      <button type="button" class="mcv-pin-card" :aria-label="`编辑对象 ${object.alias || object.className}`" @click.stop="openObjectSettingsOf(object.className)"><EditOutlined /></button>
                    </a-tooltip>
                    <a-tooltip title="删除对象" :trigger="['hover', 'focus']">
                      <button type="button" class="mcv-pin-card is-danger" :aria-label="`删除对象 ${object.alias || object.className}`" @click.stop="deleteObjectOf(object.className, object.alias || object.className)"><DeleteOutlined /></button>
                    </a-tooltip>
                    <CanvasCardGrip
                      v-if="viewMode === 'table'"
                      :label="canvasPinLabel('object', object.className, object.alias || object.className)"
                      :pinned="pinnedObjects.has(object.className)"
                      @toggle="toggleCanvasCard('object', object.className)"
                      @dragstart="startCanvasCardImport('object', object.className, $event)"
                      @dragend="canvasCardImport = null"
                    />
                  </div>
                  <template v-if="isObjectOpen(object.className)">
                    <div
                      v-for="attribute in object.attributes"
                      :key="attribute.key"
                      class="mcv-tattr"
                      :class="{ 'is-drop': dropAttrKey === attribute.key }"
                      :data-attr-key="attribute.key"
                      @mouseenter="dropAttrKey = attribute.key"
                      @mouseleave="dropAttrKey = ''"
                      @click.stop="focusTreeAttribute(attribute, object.className)"
                    >
                      <a-tooltip
                        v-if="attributeStatusOf(attribute.key) === 'cf'"
                        overlay-class-name="mcv-conflict-tip"
                        :title="attributeConflictText(attribute.key)"
                        :trigger="['hover', 'focus']"
                      >
                        <i class="mcv-tattr-dot is-cf is-help"></i>
                      </a-tooltip>
                      <i v-else-if="attributeStatusOf(attribute.key) === 'un'" class="mcv-tattr-dot is-un"></i>
                      <span class="mcv-tattr-main">
                        <span class="mcv-tattr-name">
                          {{ attribute.alias || attribute.name }}
                          <em v-if="attribute.isPrimaryKey" class="mcv-tattr-pk">PK</em>
                        </span>
                        <span class="mcv-tattr-sub">{{ attributeSourceText(attribute.key) }}</span>
                      </span>
                      <div class="mcv-tree-attr-actions">
                        <a-tooltip v-if="!attribute.pending" title="编辑属性" :trigger="['hover', 'focus']">
                          <button type="button" class="mcv-pin-card" :aria-label="`编辑属性 ${attribute.alias || attribute.name}`" @click.stop="openCanvasAttributeEditor(object, attribute)"><EditOutlined /></button>
                        </a-tooltip>
                        <a-tooltip v-if="!attribute.pending && !attribute.systemGeneratedIdentity" title="删除属性" :trigger="['hover', 'focus']">
                          <button type="button" class="mcv-pin-card is-danger" :aria-label="`删除属性 ${attribute.alias || attribute.name}`" @click.stop="deleteCanvasAttribute(object, attribute)"><DeleteOutlined /></button>
                        </a-tooltip>
                      </div>
                    </div>
                  </template>
                </div>
              </template>
            </section>
            <div v-if="!treeDomains.length" class="mcv-tree-empty">
              <template v-if="!dataset?.classes.length">
                还没有本体对象<br>
                <em>在中间的对象卡上点「按表名新建对象」开始</em>
              </template>
              <template v-else>没有符合条件的对象或属性</template>
            </div>
          </div>
        </template>
      </aside>
    </div>

    <WorkbenchAttributeEditModal
      v-if="columnDraft" open is-creating intermediate-column
      :selected-node="{ objectLabel: '中间表' }" :attribute-form="columnDraft" :saving="unionSaving"
      @close="!unionSaving && (columnDraft = null)" @save="submitUnionColumn"
      @request-attribute-type-change="columnDraft.type = $event.toType"
    />
    <CanvasAttributeEditor
      ref="canvasAttributeEditor"
      :project-id="projectId"
      :ontology-id="dataset?.ontologyId"
      :tables="dataset?.tables"
      :definitions="dataset?.definitions"
      @changed="reloadAfterAttributeWrite"
      @open-object-editor="openCanvasAttributeObjectSettings"
    />

    <!-- 左侧数据来源树：表/数据来源右键 → 数据行过滤（与工作台数据来源树同一套弹窗） -->
    <Teleport to="body">
      <div
        v-if="rowScopeMenu.open"
        class="mcv-menu-backdrop"
        @click="closeRowScopeMenu"
        @contextmenu.prevent="closeRowScopeMenu"
      />
      <div
        v-if="rowScopeMenu.open"
        class="mcv-row-menu"
        :style="{ left: `${rowScopeMenu.x}px`, top: `${rowScopeMenu.y}px` }"
        role="menu"
      >
        <button type="button" role="menuitem" @click="openRowScopeDialog">设置数据行过滤…</button>
      </div>
    </Teleport>

    <JoinEditor v-if="unionEdit?.plan.kind === 'join'" :key="unionEdit.key" v-bind="{tables:unionEdit.tables, plan:unionEdit.plan, busy:unionSaving, lookupTables}" @close="!unionSaving && (unionEdit=null)" @save="saveUnion" />
    <WorkbenchRowScopeModal
      v-model:open="rowScopeOpen"
      :project-id="projectId"
      :datasource-id="rowScopeTarget?.datasourceId || null"
      :datasource-name="rowScopeTarget?.datasourceName || ''"
      :table-name="rowScopeTarget?.tableName || ''"
      @saved="handleRowScopeSaved"
    />
  </div>
  </Teleport>
</template>

<script setup>
import { matchingCompositionSnapshot } from './compositionSnapshot.js'
import { compositionSourceGroupLabel } from './compositionSource.js'
import RowUnionEditor from './RowUnionEditor.vue'
import JoinEditor from './JoinEditor.vue'
import CanvasCompositionDataset from './CanvasCompositionDataset.vue'
import CanvasInstanceDataset from './CanvasInstanceDataset.vue'
import CanvasJointExtraction from './CanvasJointExtraction.vue'
import { competingCompositionRuleIds, compositionLineage, compositionObjectForTable, addUnionColumn, appendUnionSource, copyPlan, createUnion, normalizeUnionPlan, reconcileUnionPlan, validateUnion, writableAttribute } from './rowUnion.js'
import CanvasCardGrip from './CanvasCardGrip.vue'
import CanvasAttributeRows from './CanvasAttributeRows.vue'
import SourceTreeStatusIcon from '../components/SourceTreeStatusIcon.vue'
import { createRelationshipDefinition, cloneRelationshipDefinition, relationshipDefinitionPayload, isObjectRelationship } from '@/views/ontology-modeling/objectRelationshipDefinition.js'
import { computed, h, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import { DeleteOutlined, EditOutlined, PlusOutlined, SettingOutlined, SwapOutlined, TableOutlined } from '@ant-design/icons-vue'
import api from '@/api'
import CanvasInspector from './CanvasInspector.vue'
import CanvasSamplePanel from './CanvasSamplePanel.vue'
import ProjectionCanvas from './ProjectionCanvas.vue'
import { normalizeProjectionCardinality } from './projectionRelations.js'
import { buildMultiCardMapping } from './multiCardMapping.js'
import { activeGraphEdge } from '../../ontology-modeling/relationshipGraphPresentation.js'
import WorkbenchAttributeEditModal from '../WorkbenchAttributeEditModal.vue'
import CanvasAttributeEditor from './CanvasAttributeEditor.vue'
import WorkbenchModelingScopeQuickEdit from '../WorkbenchModelingScopeQuickEdit.vue'
import WorkbenchRowScopeModal from '../WorkbenchRowScopeModal.vue'
import WorkbenchDatasourceModal from '../WorkbenchDatasourceModal.vue'
import ObjectModal from '@/views/ontology-modeling/components/ObjectModal.vue'
import RelationModal from '@/views/ontology-modeling/components/RelationModal.vue'
import { relationshipSaveFeedback } from '@/views/ontology-modeling/relationshipValidation.js'
import DomainModal from '@/views/ontology-modeling/components/DomainModal.vue'
import { buildClassUpdatePayloadOf } from '@/views/ontology-modeling/components/objectIdentityShared'
import { buildIdentityExpression } from '@/views/ontology-modeling/identityRuleExpression'
import { DATASOURCE_DELETE_IMPACTS, confirmImpactDelete, confirmOntologyDelete } from '@/utils/ontologyDeleteConfirm'
import { useDataAccessStore } from '@/stores/data-access'
import {
  applyModelingScopeUpdate,
  buildModelingScopeIndex,
  excludedModelingScopeLast,
  findModelingScope,
  normalizeScope,
} from '../modelingScopeState'
import {
  attributeKeyOf,
  attributeTypeOf,
  fetchTableSamples,
  loadCanvasDataset,
  sampleValuesByField,
} from './manualCanvasData'
import {
  KIND_COLOR,
  KIND_LABEL,
  attributeStatus,
  buildRuleIndex,
  fieldStatus,
  kindOfRule,
  makeRule,
  methodLabel,
  planFixIssues,
  planNameMatch,
  preferredInspectorRule,
  objectStats,
  planWholeTableMapping,
  ruleIssues,
  ruleStatus,
  ruleToDefinitions,
  rulesFromDefinitions,
  sourceRefOf,
  tableStats,
  typeCompatibility,
  detectTextStructure,
  attributeTypeFromField,
} from './canvasRules'
import { canEditCompound, compoundIssues, expandCompoundOutputs } from './compoundSteps.js'
import { lookupIssue } from './tableLookup.js'
import { placeMappingOperation, canvasPointFromClient } from './mappingCardLayout'

const route = useRoute()
const router = useRouter()
/** 投影画布里"接入 / 删除数据来源"复用工作台同一个 store（建模范围与数据来源都在这条链路上） */
const dataAccessStore = useDataAccessStore()

const GEO = { tableX: 14, top: 56, tableW: 268, opW: 132, mappingGap: 14, objectX: 442, objectW: 292, relationGap: 58, relW: 264 }

const projectId = computed(() => Number(route.params.projectId || route.query.projectId || 0))

// 左侧数据来源树右键 → 数据行过滤（与工作台数据来源树共用同一个弹窗与同一套后端口径）
const rowScopeMenu = reactive({ open: false, x: 0, y: 0, datasourceId: 0, datasourceName: '', tableName: '' })
const rowScopeOpen = ref(false)
const rowScopeTarget = ref(null)

function openRowScopeMenu(event, table = null, group = null) {
  event?.preventDefault?.()
  event?.stopPropagation?.()
  const datasourceId = Number(table?.datasourceId || group?.key || 0)
  if (!datasourceId) return
  rowScopeMenu.open = true
  rowScopeMenu.x = Number(event?.clientX || 0)
  rowScopeMenu.y = Number(event?.clientY || 0)
  rowScopeMenu.datasourceId = datasourceId
  rowScopeMenu.datasourceName = String(table?.datasourceName || group?.name || '')
  rowScopeMenu.tableName = String(table?.tableName || '')
}

function closeRowScopeMenu() {
  rowScopeMenu.open = false
}

function openRowScopeDialog() {
  rowScopeMenu.open = false
  rowScopeTarget.value = {
    datasourceId: rowScopeMenu.datasourceId,
    datasourceName: rowScopeMenu.datasourceName,
    tableName: rowScopeMenu.tableName,
  }
  rowScopeOpen.value = true
}

async function handleRowScopeSaved() {
  // 行范围改变有效行集：重读画布数据（样本/行数/字段画像都会跟着变）
  try {
    await reload()
  } catch (error) {
    // 刷新失败不影响已保存的配置
  }
}

const loading = ref(true)
/** 初次加载（还没有任何数据）：画骨架屏，别把半空的壳子露出来 */
const initialLoading = computed(() => loading.value && !dataset.value)
const saving = ref(false)
const creatingObject = ref(false)
const loadError = ref('')
const dataset = ref(null)
const lookupTables = computed(() => (dataset.value?.tables || []).filter(table => (
  table.fields?.length && table.datasourceCapabilities?.can_sync_data !== false
  && !['http_api', 'api_source', 'mingdao_hap_v3', 'document_source'].includes(table.datasourceType)
)))
const rules = ref([])
const newAttributes = ref([])
const instanceDatasetOpen = ref(false)

const activeTableKey = ref('')
const focusFieldKey = ref('')
const focusRuleId = ref('')
const focusAttrKey = ref('')
const queueSearch = ref('')
const fieldSearch = ref('')
const onlyUnresolved = ref(false)
/** 用户手动切到哪个对象（空 = 按「映射最多」自动判定）；按表记住，切回来还是上次那个对象 */
const objectOverrideKey = ref('')
const objectOverrideByTable = reactive({})
const objPickerOpen = ref(false)

/* ---------------- 视图模式：投影（默认）/ 血缘（逐表接线，含「以对象为主体」） ---------------- */
const viewMode = ref('proj')
const mappingFocus = ref('table')
const focusedObject = ref('')
const pinnedTables = reactive(new Set())
const pinnedObjects = reactive(new Set())
const droppedTables = reactive(new Set())
const droppedObjects = reactive(new Set())
const compositionPinnedTables = reactive(new Set())
const canvasCardImport = ref(null)
const canvasFocusKey = computed(() => mappingFocus.value === 'object' ? focusedObject.value : activeTableKey.value)

watch([mappingFocus, canvasFocusKey, viewMode, projectId], () => {
  droppedTables.clear()
  droppedObjects.clear()
  canvasCardImport.value = null
}, { flush: 'sync' })

function canvasPins(kind) {
  return kind === 'table' ? pinnedTables : pinnedObjects
}

function releaseCompositionPins() {
  compositionPinnedTables.clear()
}

function canvasPinLabel(kind, key, label) {
  return canvasPins(kind).has(key) ? `取消固定 ${label}` : `加入画布 ${label}`
}

function toggleCanvasCard(kind, key) {
  if (canvasPins(kind).delete(key)) {
    syncEditableCanvas()
    return
  }
  addCanvasCard(kind, key)
}

function addCanvasCard(kind, key) {
  canvasPins(kind).add(key)
  syncEditableCanvas()
  fitView()
}

function startCanvasCardImport(kind, key, event) {
  if (viewMode.value !== 'table' || !event.dataTransfer) return
  canvasCardImport.value = { kind, key }
  event.dataTransfer.effectAllowed = 'copy'
  event.dataTransfer.setData('application/x-datagov-canvas-card', key)
}

function allowCanvasCardImport(event) {
  if (!canvasCardImport.value) return
  event.preventDefault()
  event.dataTransfer.dropEffect = 'copy'
}

function dropCanvasCard(event) {
  const item = canvasCardImport.value
  const world = worldRef.value
  if (!item || !world || viewMode.value !== 'table') return
  event.preventDefault()
  canvasCardImport.value = null
  const point = canvasPointFromClient(event.clientX, event.clientY, world.getBoundingClientRect(), view.zoom)
  const isTable = item.kind === 'table'
  const width = isTable ? GEO.tableW : GEO.objectW
  // 固定本次落放前已经展示的卡片，避免加入新节点后按列表顺序重新排位。
  for (const table of editableTables.value) {
    const key = `t:${table.key}`
    if (!manualCardPositions.has(key)) manualCardPositions.set(key, cardPosition('table', table.key))
  }
  for (const object of editableObjects.value) {
    if (!object) continue
    const key = `o:${object.className}`
    if (!manualCardPositions.has(key)) manualCardPositions.set(key, cardPosition('object', object.className))
  }
  // 让标题栏上部中央承接鼠标落点，松手后可以继续抓住卡头。
  manualCardPositions.set(`${isTable ? 't' : 'o'}:${item.key}`, { x: point.x - width / 2, y: point.y - 14 })
  const droppedCards = isTable ? droppedTables : droppedObjects
  droppedCards.add(item.key)
  syncEditableCanvas()
}
const MODE_META = {
  proj: { label: '投影', hint: '全景查看来源数据与本体之间的映射连线' },
  // 「血缘」= 逐表接线（表卡 → 处理节点 → 对象卡）。叫「按表」时用户读不出这层意思，
  // 而且它的本质就是字段到属性的血缘链路，所以标签统一改成血缘（2026-11-25）。
  table: { label: '血缘', hint: '逐表查看字段 → 处理节点 → 本体属性的完整链路' },
}
/** 画布是否取过景：投影模式下画布是 display:none，load 时 clientWidth=0 只能跳过，首次切进来得补一次 */
let canvasFitted = false
function setMappingFocus(mode) {
  if (mode === 'object' && !dataset.value?.classes?.some(item => item.className === focusedObject.value)) {
    focusedObject.value = objectCard.value?.className || dataset.value?.classes?.[0]?.className || ''
  }
  mappingFocus.value = mode
  syncEditableCanvas()
}
function setViewMode(mode) {
  if (!MODE_META[mode]) return
  viewMode.value = mode
  if (mode !== 'table') return
  nextTick(() => {
    bindObservers()
    measureNow()
    if (!canvasFitted) fitView()
  })
}
function syncEditableCanvas() {
  nextTick(() => { bindObservers(); measure() })
}

/**
 * 左/右树里点表、对象、字段：一律进「血缘」视图。
 * 投影只做全景浏览，停在投影上点树等于点了没反应（2026-11-25 用户反馈）。
 * 注意别把这段塞进 selectTable——投影里拖表映射等流程也会调它，会把人踢出投影。
 */
function enterCanvasMode() {
  if (viewMode.value !== 'table') setViewMode('table')
}

/** 左树点表：进血缘 + 选中这张表（主体回到「数据表」） */
function openTableInCanvas(tableKey) {
  enterCanvasMode()
  selectTable(tableKey)
  mappingFocus.value = 'table'
}

/** 投影里双击 / 右键下钻：表 → 血缘（数据表为主体）；对象 → 血缘（对象为主体） */
/**
 * 投影里把一个表拖到对象上（或反过来）：按整表映射落到同一份草稿里。
 * 方向不限——拖的是表就用这张表，拖的是对象就用对面那张表。
 */
/**
 * 拖到本体侧空白：按这张表**新建一个对象**再整表接入。
 * 与「把这表映射为本体对象」走同一条链路，只是入口从按钮变成拖拽。
 */
function onProjectionCreate(payload = {}) {
  const { tableKey } = payload
  const table = (dataset.value?.tables || []).find(item => item.key === tableKey)
  if (!table) return
  const alias = table.alias || table.tableName
  selectTable(tableKey)
  Modal.confirm({
    title: `新建对象「${alias}」并接入`,
    content: `会按表名新建一个本体对象，并把这张表的 ${(table.fields || []).length} 个字段按名映射过去；改动先留在画布，点「保存」才写入本体。`,
    okText: '新建并接入',
    cancelText: '取消',
    onOk: async () => {
      const className = await createObjectForTable({ silent: true })
      if (!className) return
      await nextTick()
      runWholeTable({ skipConfirm: true })
    },
  })
}

function onProjectionMap(payload = {}) {
  const { tableKey, className } = payload
  if (!tableKey || !className) return
  const table = (dataset.value?.tables || []).find(item => item.key === tableKey)
  const cls = (dataset.value?.classes || []).find(item => item.className === className)
  if (!table || !cls) return
  selectTable(table.key)
  nextTick(() => {
    mapWholeTableTo(className)
  })
}

/* ---------------- 投影里「点表 → 展开字段 → 拖字段到对象」 ---------------- */

/** 当前展开字段的那张表（空 = 没展开） */
const projectionExpandedKey = ref('')

function onProjectionExpand(payload = {}) {
  projectionExpandedKey.value = String(payload.tableKey || '')
}

/**
 * 展开表的字段明细。只算**当前这一张**表：字段明细不进 projectionModel——
 * 100 张表 × 20 字段放进投影模型，每次保存都要重算两千多条。
 * 状态口径与左侧字段队列同一个 fieldStatus，映射目标直接读已保存的映射。
 */
const projectionFields = computed(() => {
  const tableKey = projectionExpandedKey.value
  if (!tableKey) return []
  const table = (dataset.value?.tables || []).find(item => item.key === tableKey)
  if (!table) return []
  const index = ruleIndex.value
  const ctx = context.value
  return table.fields.map(field => {
    const rules = (index.byField.get(field.key) || []).filter(rule => !rule.removed && rule.mode !== 'field_ignore')
    const targets = []
    for (const rule of rules) {
      for (const target of rule.targets || []) {
        const label = `${target.classAlias || target.className}.${target.attributeAlias || target.attributeName}`
        if (label && !targets.includes(label)) targets.push(label)
      }
    }
    for (const path of ctx.composition.byField.get(field.key) || []) {
      targets.push(`${path.className}.${path.attributeName}（中间表草稿）`)
    }
    return {
      key: field.key,
      name: field.name,
      alias: field.alias || field.comment || field.name,
      type: field.type || '',
      status: fieldStatus(field.key, index, ctx),
      target: [...new Set(targets)].join('、'),
    }
  })
})

/**
 * 拖单个字段到某个对象上：
 * 有同名（或同别名）属性就直接映射过去，没有就在这个对象下新建一个属性再接上——
 * 这一步只改本地草稿，点「保存」才写入本体。
 */
/* ------------------------------------------------------------------ */
/* 投影画布上的增删改：命令表 + 复用既有弹框/接口/删除确认             */
/* ------------------------------------------------------------------ */

/**
 * 右键命令表。画布只负责"点到了什么"（blank/table/object/domain/relation/source），
 * 这里决定"能做什么"，每一项都落到下面已有的实现上——不在投影里另写一套业务。
 */
const projectionCommands = [
  { id: 'object.create', label: '新建对象', kinds: ['blank'] },
  { id: 'relation.create', label: '新建关系', kinds: ['blank', 'object'] },
  { id: 'domain.create', label: '新建业务域', kinds: ['blank'] },
  { id: 'source.attach', label: '接入数据来源', kinds: ['blank'] },
  { id: 'object.fromTable', label: '按这张表新建对象并接入', kinds: ['table'] },
  { id: 'table.scope', label: '建模范围（接入 / 排除）', kinds: ['table'] },
  { id: 'table.ignoreAll', label: '整表字段标成忽略', kinds: ['table'], danger: true },
  { id: 'object.edit', label: '对象设置（业务域 / 身份）', kinds: ['object'] },
  { id: 'object.delete', label: '删除对象', kinds: ['object'], danger: true },
  { id: 'relation.edit', label: '编辑关系', kinds: ['relation'] },
  { id: 'relation.delete', label: '删除关系', kinds: ['relation'], danger: true },
  { id: 'domain.newObject', label: '在这个域里新建对象', kinds: ['domain'] },
  { id: 'domain.edit', label: '编辑业务域', kinds: ['domain'] },
  { id: 'domain.delete', label: '删除业务域', kinds: ['domain'], danger: true },
  { id: 'source.scope', label: '数据来源建模范围', kinds: ['source'] },
  { id: 'source.delete', label: '删除数据来源', kinds: ['source'], danger: true },
]

function onProjectionCommand(payload = {}) {
  const { id, target } = payload
  if (!id || !target) return
  switch (id) {
    case 'object.create':
    case 'domain.newObject':
      return openCreateObject(target.domainKey || '')
    case 'object.edit':
      return openObjectSettingsOf(target.className)
    case 'object.delete':
      return deleteObjectOf(target.className, target.label)
    case 'object.fromTable':
      return onProjectionCreate({ tableKey: target.tableKey })
    case 'table.scope':
      return openScopeForTable(target.tableKey)
    case 'table.ignoreAll':
      return ignoreWholeTableOf(target.tableKey)
    case 'relation.create':
      return openCreateRelation(target.kind === 'object' ? target.className : '')
    case 'relation.edit':
      return openEditRelation(target)
    case 'relation.delete':
      return deleteRelationOf(target)
    case 'domain.create':
      return openCreateDomain()
    case 'domain.edit':
      return openEditDomain(target.domainKey)
    case 'domain.delete':
      return deleteDomainOf(target.domainKey, target.label)
    case 'source.scope':
      return openScopeForSource(target.datasourceId)
    case 'source.delete':
      return deleteDatasourceOf(target.datasourceId, target.label)
    case 'source.attach':
      return openAttachDatasource()
    default:
      return undefined
  }
}

/* ---------- 对象：新建 / 编辑 / 删除（复用 ObjectModal + api.ontology） ---------- */

const objectSettingsEditing = ref(true)

function resetObjectSettingsForm(domainKey = '') {
  Object.assign(objectSettingsForm, {
    class_name: '',
    class_alias: '',
    domain: domainKey || (dataset.value?.domains || []).find(item => item.key !== '__ungrouped__')?.key || '',
    description: '',
    source_table: '',
    source_tables: [],
    source_fields: [],
    source_refs: [],
    identity_rule: {},
    identity_validation: null,
  })
}

/** 空白处 / 业务域里「新建对象」：同一个 ObjectModal，只把 is-editing 切成 false */
function openCreateObject(domainKey = '') {
  if (!dataset.value) return
  objectSettingsEditing.value = false
  resetObjectSettingsForm(domainKey)
  objectSettingsOpen.value = true
}

/** 投影里右键某个对象 → 打开它的设置（不依赖"当前表对应的对象"） */
function openObjectSettingsOf(className) {
  const cls = (dataset.value?.classes || []).find(item => item.className === className)
  if (!cls) return
  objectSettingsEditing.value = true
  const raw = rawClassOf(className)
  const clone = (value) => (value && typeof value === 'object' ? JSON.parse(JSON.stringify(value)) : value)
  Object.assign(objectSettingsForm, {
    class_name: cls.className,
    class_alias: raw.class_alias || cls.alias || cls.className,
    domain: (cls.domainKey && cls.domainKey !== '__ungrouped__' && cls.domainKey !== '__unassigned__' ? cls.domainKey : '') || raw.domain_key || raw.domain || '',
    description: raw.description || cls.description || '',
    source_table: raw.source_table || cls.sourceTable || '',
    source_tables: Array.isArray(raw.source_tables) ? [...raw.source_tables] : [],
    source_fields: Array.isArray(raw.source_fields) ? [...raw.source_fields] : [],
    source_refs: Array.isArray(raw.source_refs) ? clone(raw.source_refs) : [],
    identity_rule: raw.identity_rule && typeof raw.identity_rule === 'object' ? clone(raw.identity_rule) : {},
    identity_validation: null,
  })
  objectSettingsOpen.value = true
}

function deleteObjectOf(className, label) {
  const cls = (dataset.value?.classes || []).find(item => item.className === className)
  if (!cls || !dataset.value || !canChangeCanvasStructure()) return
  const attributeCount = (cls.attributes || []).length
  confirmOntologyDelete({
    title: `删除本体对象「${label}」（真删）`,
    subject: `对象「${label}」及其 ${attributeCount} 个属性`,
    kind: 'object',
    extraImpacts: [
      `该对象的 ${attributeCount} 个属性会一起删除；这些属性上的字段映射与已编译的映射规则一并清理。`,
      '以它为一端、或由它存放连接键的本体关系会被删除；身份规则（主键）也随之消失。',
    ],
    onOk: async () => {
      if (!canChangeCanvasStructure()) return
      await api.ontology.deleteClass(projectId.value, dataset.value.ontologyId, className)
      pinnedObjects.delete(className)
      manualCardPositions.delete(`o:${className}`)
      if (focusedObject.value === className) focusedObject.value = ''
      if (objectOverrideKey.value === className) objectOverrideKey.value = ''
      for (const [tableKey, objectKey] of Object.entries(objectOverrideByTable)) {
        if (objectKey === className) delete objectOverrideByTable[tableKey]
      }
      closeInspector()
      if (projectionExpandedKey.value) projectionExpandedKey.value = ''
      await load({ keepView: true })
      message.success(`对象「${label}」已删除`)
    },
  })
}

/* ---------- 关系：新建 / 编辑 / 删除（复用 RelationModal + api.ontology.createRelation） ---------- */

const relationOpen = ref(false)
const relationSaving = ref(false)
const relationEditingKey = ref('')
const relationForm = reactive({
  from_class: '',
  to_class: '',
  edge_name: '',
  edge_alias: '',
  description: '',
  cardinality: null,
  direction: 'forward',
  materialization_mode: 'deferred',
  relationship_definition: createRelationshipDefinition(),
  relationship_mapping: {},
})
const relationClassOptions = computed(() => (dataset.value?.rawClasses || []).filter(item => item?.class_name || item?.entity_key))

function openCreateRelation(fromClass = '') {
  if ((relationClassOptions.value || []).length < 2) {
    message.warning('至少要有两个对象才能建关系；先用「新建对象」把骨架搭起来')
    return
  }
  relationEditingKey.value = ''
  Object.assign(relationForm, {
    from_class: fromClass || '',
    to_class: '',
    edge_name: '',
    edge_alias: '',
    description: '',
    cardinality: null,
    direction: 'forward',
    materialization_mode: 'deferred',
    relationship_definition: createRelationshipDefinition(),
    relationship_mapping: {},
    materialization_status: 'pending', validation_result: null, validation_evidence: null, evidence_refs: [],
    relationship_compilation: null, relationship_rule: {}, source_field_refs: [],
  })
  relationOpen.value = true
}

function openEditRelation(target = {}) {
  const raw = (dataset.value?.rawRelationships || []).find(item => String(item.relationship_key || item.id || '') === String(target.key || ''))
  if (!raw) {
    message.warning('这条关系还没落库（草稿），先在血缘视图里保存后再编辑')
    return
  }
  relationEditingKey.value = String(raw.relationship_key || raw.id || '')
  Object.assign(relationForm, {
    from_class: raw.from_class || raw.source_class || '',
    to_class: raw.to_class || raw.target_class || '',
    edge_name: raw.edge_name || raw.name || '',
    edge_alias: raw.edge_alias || raw.predicate_zh || raw.name_zh || '',
    description: raw.description || '',
    cardinality: raw.cardinality || null,
    direction: raw.direction || 'forward',
    materialization_mode: raw.materialization_mode || 'source_backed',
    relationship_definition: cloneRelationshipDefinition(raw.relationship_definition),
    relationship_mapping: JSON.parse(JSON.stringify(raw.relationship_mapping || {})),
    relationship_compilation: JSON.parse(JSON.stringify(raw.relationship_compilation || null)),
    validation_result: null,
    materialization_status: raw.materialization_status || 'pending',
    validation_evidence: raw.validation_evidence || null,
    evidence_refs: raw.evidence_refs || [],
    relationship_rule: JSON.parse(JSON.stringify(raw.relationship_rule || {})),
    source_field_refs: JSON.parse(JSON.stringify(raw.source_field_refs || [])),
    ...(pendingRelationshipEdits.value[relationEditingKey.value] || {}),
  })
  relationOpen.value = true
}

function relationPayloadOf() {
  const payload = {
    from_class: relationForm.from_class,
    to_class: relationForm.to_class,
    edge_name: String(relationForm.edge_name || '').trim(),
    edge_alias: String(relationForm.edge_alias || '').trim(),
    description: relationForm.description || '',
    cardinality: normalizeProjectionCardinality(relationForm.cardinality),
    relationship_mapping: JSON.parse(JSON.stringify(relationForm.relationship_mapping || {})),
    direction: relationForm.direction || 'forward',
    materialization_mode: relationForm.materialization_mode || 'source_backed',
    ...relationshipDefinitionPayload(relationForm),
  }
  if (isObjectRelationship(relationForm.relationship_definition)) delete payload.materialization_mode
  return payload
}

async function saveRelation() {
  if (!dataset.value) return
  if (!relationForm.from_class || !relationForm.to_class) {
    message.warning('关系的两端对象都要选')
    return
  }
  if (relationForm.from_class === relationForm.to_class) {
    message.warning('关系两端不能是同一个对象')
    return
  }
  if (!String(relationForm.edge_name || '').trim()) {
    message.warning('关系名（英文标识）不能为空')
    return
  }
  relationSaving.value = true
  try {
    const payload = relationPayloadOf()
    if (relationEditingKey.value) {
      pendingRelationshipEdits.value[relationEditingKey.value] = { ...payload, relationship_key: relationEditingKey.value }
      relationOpen.value = false
      message.info('关系改动已加入草稿，点击画布右上角「保存」应用。')
      return
    }
    const saved = await api.ontology.createRelation(projectId.value, dataset.value.ontologyId, payload)
    const feedback = relationshipSaveFeedback(saved)
    if (feedback) {
      message.warning(feedback, 8)
    } else {
      message.success(relationEditingKey.value ? '关系已更新' : '关系定义已创建')
    }
    relationOpen.value = false
    await load({ keepView: true })
  } catch (error) {
    message.error(error?.response?.data?.detail?.message || error?.response?.data?.detail || error?.message || '关系保存失败')
  } finally {
    relationSaving.value = false
  }
}

function deleteRelationOf(target = {}) {
  const raw = (dataset.value?.rawRelationships || []).find(item => String(item.relationship_key || item.id || '') === String(target.key || ''))
  if (!raw || !dataset.value) {
    message.warning('这条关系还没落库，删不了')
    return
  }
  const label = target.label || raw.edge_alias || raw.name || '关系'
  confirmOntologyDelete({
    title: `删除本体关系「${label}」（真删）`,
    subject: `关系「${label}」`,
    kind: 'relationship',
    onOk: async () => {
      await api.ontology.deleteRelation(projectId.value, dataset.value.ontologyId, String(raw.relationship_key || raw.id || ''))
      await load({ keepView: true })
      message.success(`关系「${label}」已删除`)
    },
  })
}

/* ---------- 业务域：新建 / 编辑 / 删除（复用 DomainModal + api.ontology） ---------- */

const domainOpen = ref(false)
const domainSaving = ref(false)
const domainEditingKey = ref('')
const domainForm = reactive({ name: '', parent_domain_id: null, color: '#6366f1', description: '' })
const domainOptions = computed(() => (dataset.value?.rawDomains || [])
  .map(item => ({ id: item.id, name: item.name_zh || item.name, key: item.domain_key || item.id }))
  .filter(item => item.id && String(item.id) !== domainEditingKey.value))

function openCreateDomain(objectToAssign = '') {
  domainEditingKey.value = ''
  pendingDomainObject.value = objectToAssign
  Object.assign(domainForm, { name: '', parent_domain_id: null, color: '#6366f1', description: '' })
  domainOpen.value = true
}

function openEditDomain(domainKey) {
  const raw = (dataset.value?.rawDomains || []).find(item => String(item.domain_key || item.id) === String(domainKey))
  if (!raw) {
    message.warning('这个业务域不是本体里真实存在的域（未分域对象汇聚出来的），编辑不了')
    return
  }
  domainEditingKey.value = String(raw.id || domainKey)
  domainForm.name = raw.name_zh || raw.name || ''
  domainForm.parent_domain_id = raw.parent_domain_id || null
  domainForm.color = raw.color || '#6366f1'
  domainForm.description = raw.description || ''
  domainOpen.value = true
}

async function saveDomain() {
  if (!dataset.value) return
  const name = String(domainForm.name || '').trim()
  if (!name) {
    message.warning('域名称不能为空')
    return
  }
  domainSaving.value = true
  try {
    const payload = { ...domainForm, name, parent_domain_id: domainForm.parent_domain_id || null }
    let createdKey = ''
    if (domainEditingKey.value) {
      await api.ontology.updateDomain(projectId.value, dataset.value.ontologyId, domainEditingKey.value, payload)
    } else {
      const response = await api.ontology.createDomain(projectId.value, dataset.value.ontologyId, payload)
      const body = response?.data || response || {}
      createdKey = String(body.domain_key || body.name || name)
    }
    message.success(domainEditingKey.value ? '业务域已更新' : `业务域「${name}」已创建`)
    domainOpen.value = false
    const pendingObject = pendingDomainObject.value
    pendingDomainObject.value = ''
    await load({ keepView: true })
    if (createdKey) openDomains.value.add(createdKey)
    // 拖对象到空白建域：域建成后把这个对象挂进去，省一次拖动
    if (createdKey && pendingObject) await assignObjectDomain(pendingObject, createdKey, name)
  } catch (error) {
    message.error(error?.response?.data?.detail?.message || error?.response?.data?.message || '业务域保存失败')
  } finally {
    domainSaving.value = false
  }
}

function deleteDomainOf(domainKey, label) {
  const raw = (dataset.value?.rawDomains || []).find(item => String(item.domain_key || item.id) === String(domainKey))
  if (!raw || !dataset.value) {
    message.warning('这个业务域不是本体里真实存在的域（未分域对象汇聚出来的），删不了')
    return
  }
  if (dataset.value.classes.some(object => object.domainKey === domainKey)) {
    message.warning('该业务域还有对象，请先在对象设置中调整它们的业务域，再删除此域')
    return
  }
  confirmOntologyDelete({
    title: `删除业务域「${label}」`,
    subject: `业务域「${label}」`,
    kind: 'domain',
    onOk: async () => {
      await api.ontology.deleteDomain(projectId.value, dataset.value.ontologyId, domainKey)
      openDomains.value.delete(domainKey)
      await load({ keepView: true })
      message.success(`业务域「${label}」已删除`)
    },
  })
}

/* ---------- 拖拽：换域 / 在域里新建对象 / 给对象新建域（都复用既有链路） ---------- */

/**
 * 拖对象到别的业务域框上＝换域。
 * 通过对象更新接口只改业务域，避免回写历史来源引用。
 */
async function onProjectionMoveDomain(payload = {}) {
  const { className, domainKey } = payload
  if (!className || !domainKey || !dataset.value) return
  const cls = (dataset.value.classes || []).find(item => item.className === className)
  const domain = (dataset.value.domains || []).find(item => item.key === domainKey)
  if (!cls) return
  if (cls.domainKey === domainKey) {
    message.info(`「${cls.alias || className}」已经在这个业务域里了`)
    return
  }
  await assignObjectDomain(className, domainKey, domain?.name || '')
}

async function assignObjectDomain(className, domainKey, domainLabel = '') {
  const cls = (dataset.value?.classes || []).find(item => item.className === className)
  if (!cls || !dataset.value) return
  try {
    const payload = { domain: domainKey || null }
    await api.ontology.updateClass(projectId.value, dataset.value.ontologyId, className, payload, { silentError: true })
    message.success(`「${cls.alias || className}」已移到业务域${domainLabel ? `「${domainLabel}」` : ''}`)
    await load({ keepView: true })
  } catch (error) {
    if (error?.code === 'identity_edit_cancelled') return
    message.error(error?.response?.data?.detail?.message || error?.response?.data?.message || '改业务域失败')
  }
}

/** 拖表到某个业务域框上＝在这个域里按表新建对象并整表接入 */
function onProjectionMapNewInDomain(payload = {}) {
  const { tableKey, domainKey } = payload
  const table = (dataset.value?.tables || []).find(item => item.key === tableKey)
  const domain = (dataset.value?.domains || []).find(item => item.key === domainKey)
  if (!table || !domainKey) return
  selectTable(tableKey)
  Modal.confirm({
    title: `在「${domain?.name || domainKey}」里新建对象「${table.alias || table.tableName}」并接入`,
    content: `会按表名新建一个对象放到这个业务域，并把 ${(table.fields || []).length} 个字段按名映射过去；改动先留在画布，点「保存」才写入本体。`,
    okText: '新建并接入',
    cancelText: '取消',
    onOk: async () => {
      createTargetDomainKey.value = domainKey
      const className = await createObjectForTable({ silent: true })
      createTargetDomainKey.value = ''
      if (!className) return
      await nextTick()
      runWholeTable({ skipConfirm: true })
    },
  })
}

/** 拖对象到空白＝新建一个业务域，把它放进去（先开域弹框，建成后自动挂过去） */
function onProjectionDomainWithObject(payload = {}) {
  const { className } = payload
  if (!className) return
  openCreateDomain(className)
}

/** 拖表/对象到域框时要能指定域：createObjectForTable 用这个变量拿目标域 */
const createTargetDomainKey = ref('')
/** 新建域后要挂进去的对象（拖对象到空白触发） */
const pendingDomainObject = ref('')

/**
 * 整表忽略：把这张表所有字段标成「忽略」（只改草稿，保存后生效）。
 * 复用左侧队列单点忽略的那套 markFieldIgnored，不另写一份忽略规则。
 */
function ignoreWholeTableOf(tableKey) {
  const table = (dataset.value?.tables || []).find(item => item.key === tableKey)
  if (!table) return
  const fields = table.fields || []
  const changed = fields.filter(field => markFieldIgnored(field.key)).length
  measure()
  if (changed) message.success(`已把「${table.alias || table.tableName}」的 ${changed} 个字段标成忽略，保存后生效`)
  else message.info('这张表的字段已经是忽略状态了')
}



/* ---------- 表 / 数据来源：建模范围与接入、删除（复用 QuickEdit + data-access store） ---------- */

function openRelationScope(payload = {}) {
  const ref = (payload.dependencies || []).find(item => item.code === 'scope_excluded') || payload.relationship_mapping || {}
  const table = (dataset.value?.tables || []).find(item => Number(item.datasourceId) === Number(ref.datasource_id)
    && [item.tableName, item.tableRef].includes(ref.table_name))
  if (!table) {
    message.info('来源已不存在，请重新接入数据来源，或保留关系并稍后配置')
    return
  }
  relationOpen.value = false
  openScopeForTable(table.key)
}

function openScopeForTable(tableKey) {
  const table = (dataset.value?.tables || []).find(item => item.key === tableKey)
  if (!table) return
  openScopeQuick(scopeNodeForTable(table), { clientX: window.innerWidth / 2, clientY: 160 })
}

function openScopeForSource(datasourceId) {
  const id = Number(datasourceId || 0)
  if (!id) return
  const tables = (dataset.value?.tables || []).filter(item => Number(item.datasourceId) === id)
  openScopeQuick(scopeNodeForSource({ key: id, tables: tables.map(table => ({ table })) }), { clientX: window.innerWidth / 2, clientY: 160 })
}

const datasourceCreating = ref(false)
const attachDatasourceOpen = ref(false)
const structureRecognitionPolls = new Map()

function watchStructureRecognition(sourceId) {
  if (!sourceId || typeof api?.dataAccess?.getStructureRecognitionStatus !== 'function') return
  const previous = structureRecognitionPolls.get(sourceId)
  if (previous) clearTimeout(previous.timer)
  const state = { active: true, timer: null }
  structureRecognitionPolls.set(sourceId, state)
  const check = async (attempt = 0) => {
    if (!state.active) return
    let data = {}
    try {
      const response = await api.dataAccess.getStructureRecognitionStatus(sourceId, projectId.value)
      data = response?.data || response || {}
    } catch {
      // A transient poll failure should not clear the existing source tree.
    }
    if (!state.active) return
    const stage = String(data.stage || '')
    const finished = stage
      ? stage === 'completed' || stage === 'failed'
      : data.ingestion_status === 'schema_recognized' || ['connected', 'connection_failed'].includes(data.status)
    if (finished || attempt >= 120) {
      state.active = false
      structureRecognitionPolls.delete(sourceId)
      try { await load({ keepView: true }) } catch {}
      return
    }
    state.timer = setTimeout(() => void check(attempt + 1), 1500)
  }
  state.timer = setTimeout(() => void check(), 300)
}

function openAttachDatasource() {
  datasourceCreating.value = false
  attachDatasourceOpen.value = true
}

/** 复用工作台的新增数据来源：同一个弹框 + 同一个 store 方法，只是入口搬到了投影画布 */
async function handleAttachDatasource(form = {}) {
  const name = String(form.name || '').trim()
  if (!name) {
    message.warning('数据来源名称不能为空')
    return
  }
  datasourceCreating.value = true
  try {
    const payload = form.datasourcePayload || {
      name,
      type: form.type || 'mysql',
      description: '',
      tags: [],
      host: form.host,
      port: form.port,
      database: form.database,
      schema: form.schema,
      username: form.username,
      user: form.username,
      password: form.password,
      config: {
        host: form.host,
        port: form.port,
        database: form.database,
        schema: form.schema,
        username: form.username,
        user: form.username,
        password: form.password,
        manual_parse: true,
      },
    }
    const result = await dataAccessStore.createDataSource(projectId.value, payload)
    const sourceId = result?.datasource?.id || result?.source?.id || result?.id
    attachDatasourceOpen.value = false
    message.success('数据来源已接入，正在后台读取表结构')
    if (sourceId && !['http_api', 'api_source'].includes(String(form.type || '').toLowerCase())) {
      try {
        await api.dataAccess.recognizeConnectionStructure(sourceId, projectId.value)
        watchStructureRecognition(sourceId)
      } catch (error) {
        console.warn('structure recognition failed', error)
      }
    }
    await load({ keepView: true })
  } catch (error) {
    message.error(error?.response?.data?.message || error?.message || '接入数据来源失败')
  } finally {
    datasourceCreating.value = false
  }
}

function deleteDatasourceOf(datasourceId, label) {
  const id = Number(datasourceId || 0)
  if (!id) return
  const tableCount = (dataset.value?.tables || []).filter(item => Number(item.datasourceId) === id).length
  confirmImpactDelete({
    title: `删除数据来源「${label}」（真删）`,
    subject: `数据来源「${label}」及其 ${tableCount} 张表`,
    impacts: [
      ...DATASOURCE_DELETE_IMPACTS,
      `这个项目里由它接入的 ${tableCount} 张表会从建模范围里消失；已经建出来的对象与属性不会被自动删除，需要手工清理。`,
    ],
    onOk: async () => {
      await dataAccessStore.deleteDataSource(id, projectId.value)
      if (projectionExpandedKey.value) projectionExpandedKey.value = ''
      await load({ keepView: true })
      message.success(`数据来源「${label}」已删除`)
    },
  })
}


/**
 * 拖单个字段到某个对象上：
 * 有同名（或同别名）属性就直接映射过去，没有就在这个对象下新建一个属性再接上——
 * 这一步只改本地草稿，点「保存」才写入本体。
 */
function onProjectionMapField(payload = {}) {
  const { fieldKey, className } = payload
  const entry = fieldIndex.value.get(fieldKey)
  const cls = (dataset.value?.classes || []).find(item => item.className === className)
  if (!entry || !cls) return
  const fieldName = String(entry.field.name || '').toLowerCase()
  const fieldAlias = String(entry.field.alias || entry.field.comment || entry.field.name || '').toLowerCase()
  const attributes = cls.attributes || []
  const same = attributes.find(item => String(item.name || '').toLowerCase() === fieldName)
    || attributes.find(item => String(item.alias || '').toLowerCase() === fieldAlias)
  if (same) {
    mapFieldToAttribute(fieldKey, attributeKeyOf(className, same.name))
    // 投影不挂浮框：映射完把它收掉，否则浮框会悬在投影图上
    closeInspector()
    message.success(`已把 ${entry.field.name} 映射到「${cls.alias || className}.${same.alias || same.name}」`)
    return
  }
  const created = createAttributeForClass(className, entry.field)
  closeInspector()
  if (created) {
    message.success(`「${cls.alias || className}」没有同名属性，已新建「${created.alias || created.name}」接上 ${entry.field.name}`)
  }
}

function drillFromProjection(payload = {}) {
  const { type, key } = payload
  if (!key) return
  if (type === 'table') {
    selectTable(key)
    mappingFocus.value = 'table'
  } else {
    focusedObject.value = key
    mappingFocus.value = 'object'
  }
  setViewMode('table')
  nextTick(() => measure())
}

/** 这个对象主要由哪张表供数（来源字段最多的那张；没有就留在当前表） */
function mainTableOfClass(className) {
  const sources = dataset.value?.attributeSources
  if (!sources) return ''
  const tableLookup = new Map()
  for (const table of dataset.value?.tables || []) {
    tableLookup.set(`${table.datasourceId}::${String(table.tableName).toLowerCase()}`, table)
  }
  const counter = new Map()
  sources.forEach((entries, attrKey) => {
    if (String(attrKey).split('::')[0] !== className) return
    for (const entry of entries || []) {
      for (const source of entry.sources || []) {
        const table = tableLookup.get(`${source.datasourceId}::${String(source.tableName || '').toLowerCase()}`)
        if (!table) continue
        counter.set(table.key, (counter.get(table.key) || 0) + 1)
      }
    }
  })
  let best = ''
  let bestCount = 0
  counter.forEach((count, key) => {
    if (count > bestCount) { best = key; bestCount = count }
  })
  return best || activeTableKey.value
}

/**
 * 投影模型：**两层两套分组**——表层按数据来源、本体层按业务域；再叠上映射边。
 * （2026-11-03 之前表层也借对象的域，结果两层长得一模一样，看不出"数据来源投射成本体"。）
 */
/** table.key 自身含 `::`；边是「表键 + 对象名」的复合键，分隔符用一个不可能出现在名字里的控制字符（写成转义，别在源码里留裸控制符）。 */
const EDGE_SEP = '\u0001'

/** 表层数据来源分组色（与本体层的域色区分开：这组偏冷、明度高，不会被误认成业务域） */
const SOURCE_GROUP_COLORS = ['#4f6bed', '#0ea5e9', '#0d9488', '#7c3aed', '#0891b2', '#2563eb']

const projectionDrafts = ref([])
const projectionDraftError = ref(false)
const draftRetry = ref(0)
let pendingDraftChanges = new Map()
function updateCompositionDraft(scope, plan) {
  if (scope[0] !== projectId.value || scope[1] !== dataset.value?.ontologyId) return
  pendingDraftChanges.set(scope[2], plan)
  projectionDrafts.value = projectionDrafts.value.filter(item => item.target !== scope[2]).concat(plan ? [plan] : [])
}
watch([projectId, () => dataset.value?.ontologyId, draftRetry], async ([project, ontology], _, onCleanup) => {
  let current = true
  onCleanup(() => { current = false })
  pendingDraftChanges = new Map()
  projectionDrafts.value = []
  projectionDraftError.value = false
  if (!project || !ontology) return
  try {
    const response = await api.ontology.getCompositionDrafts(project, ontology)
    if (!current) return
    const plans = (response?.data || response)?.plans || []
    projectionDrafts.value = plans.filter(plan => !pendingDraftChanges.has(plan.target))
      .concat([...pendingDraftChanges.values()].filter(Boolean))
  } catch {
    if (current) projectionDraftError.value = true
  }
}, { immediate: true })
const composition = computed(() => compositionLineage(dataset.value, projectionDrafts.value))
const compositionConflictRuleIds = computed(() => competingCompositionRuleIds(rules.value, composition.value))

const projectionModel = computed(() => {
  const ds = dataset.value
  if (!ds) return null
  const ctx = context.value
  const index = ruleIndex.value
  const domains = (ds.domains || [])
    .filter(item => item.key !== '__ungrouped__')
    .map(item => ({ key: item.key, name: item.name, color: item.color }))
  const domainKeySet = new Set(domains.map(item => item.key))
  const classByName = new Map((ds.classes || []).map(cls => [cls.className, cls]))

  /**
   * 表层分组口径（2026-11-03 定案）：**按数据来源**，不再借对象的业务域。
   *
   * 之前表层用"这张表给哪个域的对象供数最多"来分组，结果两层长得一模一样——
   * 表层成了本体层的镜像，"数据来源投射成本体"这件事在图上读不出来。
   * 数据来源才是表层真实存在的边界：同库同连接才可能有外键、才一起接入/排除、一起扫结构。
   * 本体层继续按业务域，两层各说各的语义。
   */
  const sourceGroups = new Map()
  for (const table of ds.tables || []) {
    const id = Number(table.datasourceId || 0)
    if (sourceGroups.has(id)) continue
    sourceGroups.set(id, {
      key: `ds:${id}`,
      name: table.datasourceName || `数据来源 ${id}`,
      color: SOURCE_GROUP_COLORS[sourceGroups.size % SOURCE_GROUP_COLORS.length],
      datasourceId: id,
      layer: 'tab',
    })
  }
  sourceGroups.forEach(group => {
    if (domainKeySet.has(group.key)) return
    domains.push({ key: group.key, name: group.name, color: group.color })
    domainKeySet.add(group.key)
  })

  // 边的口径直接用「已保存的映射事实」(attributeSources)：键是 className::attrName，
  // 每条 entry.sources 里带 datasourceId / tableName，比从草稿 rules 反推表更稳。
  const tableLookup = new Map()
  for (const table of ds.tables || []) {
    tableLookup.set(`${table.datasourceId}::${String(table.tableName).toLowerCase()}`, table)
  }

  const edgeCount = new Map()
  // 簇用：一张表主要给哪个业务域供数（只用于表层排布，不决定分组）
  const tableDomainCount = new Map()
  ;(ds.attributeSources || new Map()).forEach((entries, attrKey) => {
    const className = String(attrKey).split('::')[0]
    const cls = classByName.get(className)
    if (!cls) return
    const domainKey = (cls.domainKey && cls.domainKey !== '__ungrouped__') ? cls.domainKey : '__unassigned__'
    const seen = new Set()
    for (const entry of entries || []) {
      for (const source of entry.sources || []) {
        const table = tableLookup.get(`${source.datasourceId}::${String(source.tableName || '').toLowerCase()}`)
        if (!table || seen.has(table.key)) continue
        seen.add(table.key)
        const bucket = tableDomainCount.get(table.key) || new Map()
        bucket.set(domainKey, (bucket.get(domainKey) || 0) + 1)
        tableDomainCount.set(table.key, bucket)
        const edgeKey = `${table.key}${EDGE_SEP}${className}`
        edgeCount.set(edgeKey, (edgeCount.get(edgeKey) || 0) + 1)
      }
    }
  })

  const ensureUnassigned = () => {
    if (domainKeySet.has('__unassigned__')) return
    domains.push({ key: '__unassigned__', name: '未接入对象', color: '#cbd5e1' })
    domainKeySet.add('__unassigned__')
  }

  /**
   * 表属于哪个「域簇」（只影响表层排布）：它供数最多的那个域，没有就归「未接入对象」。
   * 注意这跟表层分组是两件事——分组看数据来源，簇只决定同一数据来源内部怎么聚。
   */
  const clusterOfTable = (tableKey) => {
    const bucket = tableDomainCount.get(tableKey)
    if (!bucket) return { key: '__unassigned__', label: '未接入对象', color: '#cbd5e1' }
    let bestKey = '__unassigned__'
    let bestCount = 0
    bucket.forEach((count, key) => {
      if (count > bestCount) { bestKey = key; bestCount = count }
    })
    const domain = domains.find(item => item.key === bestKey)
    return { key: bestKey, label: domain?.name || bestKey, color: domain?.color || '#cbd5e1' }
  }

  // 表 → 涉及的映射方式（合并/拆分/派生），给投影上的角标用
  const tableModes = new Map()
  const objectModes = new Map()
  const objectSourceTables = new Map()
  const bumpMode = (bucket, key, mode) => {
    const set = bucket.get(key) || new Set()
    set.add(mode)
    bucket.set(key, set)
  }
  for (const rule of rules.value) {
    if (rule.removed || rule.mode === 'field_ignore') continue
    const mode = String(rule.mode || '')
    const merged = ['merge', 'concat', 'coalesce'].includes(mode) || (rule.sources || []).length > 1
    const split = mode === 'split'
    const derived = mode === 'derive' || mode === 'expression'
    for (const source of rule.sources || []) {
      const tableKey = `${source.datasourceId}::${String(source.tableName || '').toLowerCase()}`
      if (merged) bumpMode(tableModes, tableKey, 'merge')
      if (split) bumpMode(tableModes, tableKey, 'split')
      if (derived) bumpMode(tableModes, tableKey, 'derive')
      for (const target of rule.targets || []) {
        const set = objectSourceTables.get(target.className) || new Set()
        set.add(tableKey)
        objectSourceTables.set(target.className, set)
      }
    }
    for (const target of rule.targets || []) {
      if (merged) bumpMode(objectModes, target.className, 'merge')
      if (split) bumpMode(objectModes, target.className, 'split')
      if (derived) bumpMode(objectModes, target.className, 'derive')
    }
  }

  // Only draw a branch if a live source column reaches a live target attribute.
  const draftEdges = new Set()
  for (const { tableKey, object, targets } of composition.value.branches) {
    const key = `${tableKey}${EDGE_SEP}${object.className}`
    draftEdges.add(key)
    edgeCount.set(key, Math.max(targets.size, edgeCount.get(key) || 0))
    const counts = tableDomainCount.get(tableKey) || new Map()
    const domain = object.domainKey || '__unassigned__'
    counts.set(domain, Math.max(counts.get(domain) || 0, targets.size))
    tableDomainCount.set(tableKey, counts)
    bumpMode(objectSourceTables, object.className, tableKey)
    bumpMode(tableModes, tableKey, 'merge')
    bumpMode(objectModes, object.className, 'merge')
  }

  const tables = (ds.tables || []).map(table => {
    const stats = tableStats(table, index, ctx)
    const scope = scopeForTable(table)
    const lookupKey = `${table.datasourceId}::${String(table.tableName).toLowerCase()}`
    const cluster = clusterOfTable(table.key)
    return {
      id: `t:${table.key}`,
      key: table.key,
      name: table.tableName,
      alias: table.alias || table.tableName,
      datasourceId: table.datasourceId,
      datasourceName: table.datasourceName,
      // 表层分组＝数据来源（`ds:<id>`）；本体层仍用业务域 key
      domainKey: `ds:${Number(table.datasourceId || 0)}`,
      groupLabel: sourceGroups.get(Number(table.datasourceId || 0))?.name || '',
      // 簇：同一数据来源里按"主要给哪个域供数"聚拢（只影响排布与淡框）
      clusterKey: cluster.key,
      clusterLabel: cluster.label,
      clusterColor: cluster.color,
      fields: table.fields.length,
      ok: stats.ok + stats.ig,
      un: stats.un,
      cf: stats.cf,
      excluded: scope?.effectiveState === 'exclude',
      modes: [...(tableModes.get(lookupKey) || [])],
    }
  })
  const objects = (ds.classes || []).map(cls => {
    const stats = objectStats(cls.className, cls.attributes, index, ctx)
    const sourceTables = objectSourceTables.get(cls.className) || new Set()
    const modes = new Set(objectModes.get(cls.className) || [])
    if (sourceTables.size > 1) modes.add('merge')
    return {
      id: `o:${cls.className}`,
      className: cls.className,
      name: cls.className,
      alias: cls.alias || cls.className,
      entityType: (ds.rawClasses || []).find(raw => (raw.class_name || raw.entity_key) === cls.className)?.entity_type || '',
      domainKey: (cls.domainKey && cls.domainKey !== '__ungrouped__') ? cls.domainKey : '__unassigned__',
      attrs: cls.attributes.length,
      ok: stats.ok,
      un: stats.un,
      cf: stats.cf,
      sourceTableCount: sourceTables.size,
      isNew: sourceTables.size === 0 && stats.ok === 0 && stats.un === 0,
      modes: [...modes],
    }
  })
  if (tables.some(item => item.domainKey === '__unassigned__') || objects.some(item => item.domainKey === '__unassigned__')) {
    ensureUnassigned()
  }
  const tableByKey = new Map(tables.map(item => [item.key, item]))
  const objectByClass = new Map(objects.map(item => [item.className, item]))
  // 合并＝一个对象有多张来源表；拆分＝一张表供多个对象。两个都用"线的形态"表达，不再靠徽标
  const objectTableCount = new Map()
  const tableObjectCount = new Map()
  edgeCount.forEach((weight, edgeKey) => {
    const parts = edgeKey.split(EDGE_SEP)
    objectTableCount.set(parts[1], (objectTableCount.get(parts[1]) || 0) + 1)
    tableObjectCount.set(parts[0], (tableObjectCount.get(parts[0]) || 0) + 1)
  })
  const edges = []
  edgeCount.forEach((weight, edgeKey) => {
    const parts = edgeKey.split(EDGE_SEP)
    const table = tableByKey.get(parts[0])
    const object = objectByClass.get(parts[1])
    if (!table || !object) return
    const merged = (objectTableCount.get(parts[1]) || 0) >= 2
    const splitted = (tableObjectCount.get(parts[0]) || 0) >= 2
    edges.push({
      from: `t:${parts[0]}`,
      to: `o:${parts[1]}`,
      weight,
      draft: draftEdges.has(edgeKey),
      kind: table.cf ? 'cf' : 'ok',
      semantic: merged ? 'merge' : (splitted ? 'split' : ''),
    })
  })
  // 本体关系只连接真实业务对象；物理源表不从对象主表推测关系或关联实体。
  const rawRelationByKey = new Map((ds.rawRelationships || []).map(rel => [String(rel.relationship_key || rel.id || ''), rel]))
  const relations = []
  for (const rel of ds.relationships || []) {
    if (!rel.sourceClass || !rel.targetClass) continue
    if (classByName.has(rel.sourceClass) && classByName.has(rel.targetClass)) {
      const raw = rawRelationByKey.get(String(rel.key)) || {}
      const display = activeGraphEdge({from_class:rel.sourceClass, to_class:rel.targetClass, cardinality:rel.cardinality}, rel.name)
      relations.push({ from: `o:${display.source}`, to: `o:${display.target}`, name: display.label, key: rel.key,
        cardinality: normalizeProjectionCardinality(display.cardinality || rel.cardinality),
        definition: raw.relationship_definition || null,
        relationship_mapping: raw.relationship_mapping || {},
      })
    }
  }

  const summarized = {
    merge: objects.filter(item => item.modes.includes('merge')).length,
    split: objects.filter(item => item.modes.includes('split')).length,
    create: objects.filter(item => item.isNew).length,
    derive: objects.filter(item => item.modes.includes('derive')).length,
    excluded: tables.filter(item => item.excluded).length,
    unbuilt: tables.filter(item => !item.excluded && item.ok === 0).length,
  }
  return { domains, tables, objects, edges, relations, summary: summarized }
})

const objectFocusClassName = computed(() => objectCard.value?.className || '')


const showCanvasTip = ref(true)
const treeSearch = ref('')
const pickMode = ref('')
const doneTables = ref(new Set())
const samplesOpen = ref(false)
const samplesTableKey = ref('')
const samplesState = reactive({})
const dropAttrKey = ref('')

const canvasRef = ref(null)
const worldRef = ref(null)

const view = reactive({ x: 0, y: 0, zoom: 1 })
const panState = reactive({ active: false, startX: 0, startY: 0, originX: 0, originY: 0, moved: false })
const wire = ref(null)
const wireGhostPath = ref('')
const fieldY = reactive({})
const attrY = reactive({})
const fieldX = reactive({})
const attrX = reactive({})
const manualCardPositions = reactive(new Map())
let cardDrag = null
const openDomains = ref(new Set())
const openObjects = ref(new Set())
// 由 selectTable 自动展开的对象（换表时收起上一次的，避免右树属性行无限累积）
const autoOpenObjectKey = ref('')

const inspector = reactive({ open: false, kind: 'field', autoMode: false })

/* ---------------- 建模范围（复用工作台 WorkbenchModelingScopeQuickEdit + modelingScopeState） ---------------- */
const scopePayload = ref({
  revision: 0,
  scope_hash: '',
  items: [],
  conflicts: [],
  conflict_summary: {},
  can_edit: false,
  loaded: false,
})
const scopeQuickOpen = ref(false)
const scopeQuickNode = ref(null)
const scopeQuickAnchor = ref({ x: 0, y: 0 })
const scopePreviewing = ref(false)
const scopeSaving = ref(false)

const scopeIndex = computed(() => buildModelingScopeIndex(scopePayload.value))

function scopeOfSelector(selector) {
  if (!selector) return null
  const item = scopeIndex.value.get(selector)
  return item ? normalizeScope(item, scopePayload.value) : null
}

/** 表级范围（与数据来源页同一套 direct/effective/inherited 口径） */
function scopeForTable(table) {
  if (!table) return null
  return findModelingScope(scopeIndex.value, { ...table, nodeType: 'table' }, scopePayload.value)
    || table.scope
    || null
}

function scopeNodeForField(table, field) {
  const node = {
    nodeType: 'field',
    key: field.key,
    datasourceId: table.datasourceId,
    tableSchemaId: table.tableSchemaId,
    tableName: table.tableName,
    tableRef: table.tableRef,
    title: field.name,
    raw: { name: field.name, source_ref: { physical_key: field.physicalKey } },
  }
  const modelingScope = findModelingScope(scopeIndex.value, node, scopePayload.value)
  return { ...node, modelingScope }
}

function sourceScopeOf(group) {
  if (!group) return null
  const id = Number(group.key || group.tables?.[0]?.table?.datasourceId || 0)
  return id ? scopeOfSelector(`d:${id}`) : null
}

/** 给 QuickEdit 用的节点（形状与工作台资源树节点一致，组件是纯受控的） */
function scopeNodeForTable(table) {
  if (!table) return null
  return {
    nodeType: 'table',
    key: table.key,
    datasourceId: Number(table.datasourceId || 0),
    tableSchemaId: table.tableSchemaId,
    tableName: table.tableName,
    tableRef: table.tableRef || table.tableName,
    title: table.alias || table.tableName,
    raw: { table_name: table.tableName, table_ref: table.tableRef || table.tableName },
    modelingScope: scopeForTable(table) || {},
  }
}

function scopeNodeForSource(group) {
  if (!group) return null
  const id = Number(group.key || group.tables?.[0]?.table?.datasourceId || 0)
  return {
    nodeType: 'datasource',
    key: `d:${id}`,
    datasourceId: id,
    rawSource: { id },
    title: group.name || group.label || `数据来源 ${id}`,
    modelingScope: sourceScopeOf(group) || {},
  }
}

const queueFieldMappingStatus = {
  ok: { kind: 'mapped', label: '已映射到本体属性' },
  un: { kind: '', label: '未映射到本体属性' },
  ig: { kind: 'ignored', label: '已忽略' },
  cf: { kind: 'conflict', label: '映射冲突' },
}

function openScopeQuick(node, event) {
  if (!node) return
  scopeQuickNode.value = node
  scopeQuickAnchor.value = { x: Number(event?.clientX || 0), y: Number(event?.clientY || 0) }
  scopeQuickOpen.value = true
}

function scopeErrorCode(error) {
  return String(
    error?.response?.data?.detail?.code
    || error?.response?.data?.error_code
    || error?.code
    || '',
  )
}

async function handleScopePreview(payload, hooks = {}) {
  scopePreviewing.value = true
  try {
    const response = await api.dataAccess.previewModelingScopeImpact(payload, projectId.value)
    hooks.onSuccess?.(response?.data || response || {})
  } catch (error) {
    hooks.onError?.(scopeErrorCode(error))
    if (!['scope_revision_conflict', 'scope_impact_changed'].includes(scopeErrorCode(error))) {
      message.error(error?.response?.data?.message || '预览建模范围影响失败')
    }
  } finally {
    scopePreviewing.value = false
  }
}

async function handleScopeSave(payload, hooks = {}) {
  scopeSaving.value = true
  try {
    const response = await api.dataAccess.updateModelingScope(payload, projectId.value)
    const saved = response?.data || response || {}
    scopePayload.value = {
      ...applyModelingScopeUpdate(scopePayload.value, saved),
      conflicts: Array.isArray(saved.conflicts) ? saved.conflicts : scopePayload.value.conflicts,
      conflict_summary: saved.conflict_summary || scopePayload.value.conflict_summary,
    }
    const refreshed = await refreshScope()
    if (refreshed && Number(scopePayload.value.revision) >= Number(saved.revision)) message.success('建模范围已更新；发布仍需独立检查')
    else message.warning('范围已提交，但未完成回读；请刷新后确认。')
    hooks.onSuccess?.(scopePayload.value)
  } catch (error) {
    hooks.onError?.(scopeErrorCode(error))
    const code = scopeErrorCode(error)
    if (!['scope_revision_conflict', 'scope_impact_changed'].includes(code)) {
      message.error(error?.response?.data?.message || '保存建模范围失败')
    }
  } finally {
    scopeSaving.value = false
  }
}

async function refreshScope() {
  try {
    const response = await api.dataAccess.getModelingScope(projectId.value)
    const payload = response?.data || response || {}
    if (!Array.isArray(payload.items)) return
    scopePayload.value = {
      revision: Number(payload.revision || 0),
      scope_hash: String(payload.scope_hash || ''),
      items: payload.items,
      conflicts: Array.isArray(payload.conflicts) ? payload.conflicts : [],
      conflict_summary: payload.conflict_summary || {},
      inline_preview: payload.inline_preview !== false,
        can_edit: payload.can_edit !== false,
      loaded: true,
    }
    return true
  } catch (error) {
    console.error('读取建模范围失败', error)
    return false
  }
}

function reviewScopeReference(ref) {
  const table = dataset.value?.tables.find(t => Number(t.datasourceId) === Number(ref.datasource_id) && t.tableName === ref.table_name)
  if (table) { openTableInCanvas(table.key); if (ref.field_name) focusQueueField(table, ref.field_name); return }
  message.info('当前画布没有这条引用的来源，请到对应本体查看。范围未修改。')
}

/* ---------------- 对象设置：业务域 + 身份规则（复用 ontology-modeling/ObjectModal + objectIdentityShared） ---------------- */
const objectSettingsOpen = ref(false)
const objectSettingsSaving = ref(false)
const objectSettingsForm = reactive({
  class_name: '',
  class_alias: '',
  domain: '',
  description: '',
  source_table: '',
  source_tables: [],
  source_fields: [],
  source_refs: [],
  identity_rule: {},
  identity_validation: null,
})

const objectSettingsDomainOptions = computed(() => (dataset.value?.domains || [])
  .filter(item => item?.key && item.key !== '__ungrouped__')
  .map(item => ({ id: item.key, name: item.name, color: item.color })))

function rawClassOf(className) {
  return (dataset.value?.rawClasses || []).find(item => String(item.class_name || item.entity_key || '') === String(className || '')) || {}
}

/** 打开对象设置：数据取 rawClasses（带 source_refs），归一化后的 classes 丢了 source_refs */
function openObjectSettings(cls = objectCard.value) {
  if (!cls) return
  objectSettingsEditing.value = true
  const raw = rawClassOf(cls.className)
  const clone = (value) => (value && typeof value === 'object' ? JSON.parse(JSON.stringify(value)) : value)
  Object.assign(objectSettingsForm, {
    class_name: cls.className,
    class_alias: raw.class_alias || cls.alias || cls.className,
    domain: (cls.domainKey && cls.domainKey !== '__ungrouped__' ? cls.domainKey : '') || raw.domain_key || raw.domain || '',
    description: raw.description || cls.description || '',
    source_table: raw.source_table || cls.sourceTable || '',
    source_tables: Array.isArray(raw.source_tables) ? [...raw.source_tables] : [],
    source_fields: Array.isArray(raw.source_fields) ? [...raw.source_fields] : [],
    source_refs: Array.isArray(raw.source_refs) ? clone(raw.source_refs) : [],
    identity_rule: raw.identity_rule && typeof raw.identity_rule === 'object' ? clone(raw.identity_rule) : {},
    identity_validation: null,
    ...(pendingIdentityEdits.value[cls.className] || {}),
  })
  objectSettingsOpen.value = true
}

/**
 * 保存前把身份规则补全到「可发布」形态：
 * - datasource_id：身份契约要求 >0，面板没让用户填，从主来源表反查；
 * - id_expression：平台已去掉手填入口，由 identityRuleExpression 统一生成；
 *   **只在为空时生成**——已有表达式（含 hash_v1 这类自定义前缀）一律原样保留，
 *   否则一次保存就会改写对象 ID（真机 R1 风险）。
 */
function finalizeObjectIdentityRule(raw = {}) {
  const rule = { ...(objectSettingsForm.identity_rule || {}) }
  const fields = (rule.source_key_fields || rule.source_columns || []).map(item => String(item || '').trim()).filter(Boolean)
  const primaryTable = String(rule.primary_source_table || '').trim()
  if (!fields.length || !primaryTable) return null
  rule.source_key_fields = fields
  if (!Array.isArray(rule.source_columns) || !rule.source_columns.length) rule.source_columns = [...fields]
  if (!String(rule.strategy || '').trim()) rule.strategy = fields.length > 1 ? 'composite_key' : 'declared_pk'
  if (!Number(rule.datasource_id || 0)) {
    const table = (dataset.value?.tables || []).find(item => String(item.tableName || '').toLowerCase() === primaryTable.toLowerCase())
    const fromRef = (Array.isArray(raw.source_refs) ? raw.source_refs : []).find(item => String(item?.table_name || '').toLowerCase() === primaryTable.toLowerCase())
    rule.datasource_id = Number(table?.datasourceId || fromRef?.datasource_id || 0) || undefined
  }
  if (!String(rule.id_expression || '').trim()) {
    const expression = buildIdentityExpression(rule, { prefix: objectSettingsForm.class_name || primaryTable })
    if (expression) rule.id_expression = expression
  }
  // 表达式/数据来源是保存时补的：之前「校验身份样本」存下来的结论（往往因为缺表达式/数据来源被判 blocked）
  // 已经过期，留着会让对象状态自相矛盾（一致性口径同 ObjectModal.syncIdExpression）。
  if (!rule.sample_validation || !rule.datasource_id) delete rule.sample_validation
  else if (!String(rule.sample_validation.validated_expression || '').trim()) delete rule.sample_validation
  return rule
}

async function saveObjectSettings() {
  if (!dataset.value) return
  // 同一个弹框两种态：新建（投影空白/业务域右键）与编辑（对象右键/按表卡上的设置）
  if (!objectSettingsEditing.value) {
    const className = String(objectSettingsForm.class_name || '').trim()
    if (!className) {
      message.warning('对象英文名不能为空')
      return
    }
    // 与 ObjectModal 里那条 pattern 完全一致（那边是唯一门禁，这里只兜底，不另立标准）
    if (!/^[A-Za-z][A-Za-z0-9]{0,63}$/.test(className)) {
      message.warning('对象英文名需为字母开头的英文标识，如 CustomerProfile')
      return
    }
    objectSettingsSaving.value = true
    try {
      await api.ontology.createClass(projectId.value, dataset.value.ontologyId, {
        class_name: className,
        class_alias: objectSettingsForm.class_alias || className,
        domain: objectSettingsForm.domain || null,
        description: objectSettingsForm.description || '',
        source_table: null,
        source_tables: [],
        source_type: 'manual',
      })
      message.success(`对象「${objectSettingsForm.class_alias || className}」已创建，接着可以拖字段进来映射属性`)
      objectSettingsOpen.value = false
      await load({ keepView: true })
      if (viewMode.value === 'table') {
        const created = dataset.value?.classes.find(object => object.className.toLowerCase() === className.toLowerCase())
        if (created) addCanvasCard('object', created.className)
      }
    } catch (error) {
      message.error(error?.response?.data?.detail?.message || error?.response?.data?.message || '新建对象失败')
    } finally {
      objectSettingsSaving.value = false
    }
    return
  }
  const cls = dataset.value.classes.find(object => object.className === objectSettingsForm.class_name)
  if (!cls) return
  objectSettingsSaving.value = true
  try {
    const raw = rawClassOf(cls.className)
    const payload = buildClassUpdatePayloadOf({
      ...raw,
      class_alias: objectSettingsForm.class_alias,
      domain: objectSettingsForm.domain || null,
      description: objectSettingsForm.description,
    }, objectSettingsForm)
    const identityRule = finalizeObjectIdentityRule(raw)
    if (identityRule) {
      payload.identity_rule = identityRule
      // source_refs 显式传入时后端会整段替换，每条 ref 都要带上同一份身份规则，
      // 否则「对象上有身份规则、来源引用里没有」，发布检查仍报 missing_identity_rule。
      payload.source_refs = (Array.isArray(payload.source_refs) ? payload.source_refs : []).map(ref => ({
        ...ref,
        identity_rule: identityRule,
      }))
    } else {
      payload.identity_rule = payload.identity_rule || null
    }
    if (identityRule) {
      pendingIdentityEdits.value[cls.className] = { ...payload, entity_key: cls.className, _replace_source_refs: true }
      objectSettingsOpen.value = false
      message.info('对象设置已加入草稿，点击画布右上角「保存」应用。')
      return
    }
    const saved = await api.ontology.updateClass(projectId.value, dataset.value.ontologyId, cls.className, payload, { silentError: true })
    const feedback = saved?.source_change_feedback
    const issues = [
      ...(feedback?.mapping_issues || []).map(issue => issue.reason),
      ...Object.entries(feedback?.relationships || {}).map(([key, binding]) => `关系「${key}」${binding.message}`),
    ].filter(Boolean)
    if (issues.length) {
      Modal.warning({
        title: '对象设置已保存，以下映射或关系需要调整',
        content: h('ul', issues.map(text => h('li', text))),
      })
    } else {
      message.success('对象设置已保存')
    }
    objectSettingsOpen.value = false
    await load({ keepView: true })
  } catch (error) {
    if (error?.code === 'identity_edit_cancelled') return
    const detail = error?.response?.data?.detail
    const issues = Array.isArray(detail?.issues) ? detail.issues : []
    const lines = issues.length
      ? issues.slice(0, 5).map(item => item.message || item.code || '').filter(Boolean)
      : [error?.response?.data?.message || (typeof detail === 'string' ? detail : '') || error?.message || '保存对象设置失败']
    Modal.error({
      title: '对象设置没有保存',
      content: h('div', { style: 'white-space: pre-line; line-height: 1.7;' }, lines.join('\n')),
    })
  } finally {
    objectSettingsSaving.value = false
  }
}

async function handleObjectSettingsValidate(payload = {}) {
  try {
    const raw = rawClassOf(objectSettingsForm.class_name)
    // 先把「保存时会自动补」的两项（datasource_id / id_expression）补上再送校验，
    // 否则新对象第一次校验永远报「请补全对象 ID 表达式 / 请选择身份所属数据来源」。
    const merged = { ...(objectSettingsForm.identity_rule || {}), ...(payload.identity_rule || {}) }
    objectSettingsForm.identity_rule = merged
    const finalized = finalizeObjectIdentityRule(raw) || merged
    const result = await api.ontology.validateProjectIdentityRule(projectId.value, {
      identity_rule: { ...finalized },
      source_refs: Array.isArray(payload.source_refs) ? payload.source_refs : [],
    })
    const body = result?.data || result || {}
    objectSettingsForm.identity_validation = body
    if (body.identity_rule && typeof body.identity_rule === 'object') {
      objectSettingsForm.identity_rule = { ...objectSettingsForm.identity_rule, ...body.identity_rule }
    }
    if (body.passed) message.success('身份规则样本校验通过')
    else message.warning(body.issues?.[0]?.message || '身份规则样本校验未通过（不是保存门禁，可继续调整）')
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || '身份规则校验失败')
  }
}

async function handleAddDomain(name) {
  const label = String(name || '').trim()
  if (!label || !dataset.value) return
  try {
    const response = await api.ontology.createDomain(projectId.value, dataset.value.ontologyId, { name: label })
    const body = response?.data || response || {}
    await load({ keepView: true })
    objectSettingsForm.domain = String(body.domain_key || body.name || label)
    message.success(`已新建业务域「${body.name || label}」并选中；保存对象设置后生效`)
  } catch (error) {
    message.error(error?.response?.data?.detail?.message || error?.response?.data?.message || '新建业务域失败')
  }
}
const INSPECTOR_WIDTH = 318

/* ------------------------------------------------------------------ */
/* 基础派生                                                            */
/* ------------------------------------------------------------------ */

const activeTable = computed(() => dataset.value?.tables.find(table => table.key === activeTableKey.value) || null)

/**
 * 画布上的筛选：点卡片头部的统计数字就能只看那一类（再点一次取消）。
 * 和顶栏「待定字段」、卡内「筛字段」是并列关系，三者同时生效。
 */
const fieldStatusFilter = ref('')
const attrStatusFilter = ref('')

function toggleFieldFilter(value) {
  fieldStatusFilter.value = fieldStatusFilter.value === value ? '' : value
  if (fieldStatusFilter.value) onlyUnresolved.value = false
}

function toggleAttrFilter(value) {
  attrStatusFilter.value = attrStatusFilter.value === value ? '' : value
}

const fieldFilterActive = computed(() => Boolean(onlyUnresolved.value || fieldStatusFilter.value || fieldSearch.value.trim()))
const attrFilterActive = computed(() => Boolean(attrStatusFilter.value))

function clearFieldFilters() {
  onlyUnresolved.value = false
  fieldStatusFilter.value = ''
  fieldSearch.value = ''
}

const visibleFields = computed(() => {
  let list = activeTable.value?.fields || []
  if (onlyUnresolved.value) list = list.filter(isUnresolvedOnly)
  if (fieldStatusFilter.value) list = list.filter(field => fieldStatusOf(field.key) === fieldStatusFilter.value)
  const keyword = fieldSearch.value.trim().toLowerCase()
  if (!keyword) return list
  return list.filter(field => `${field.name} ${field.alias || ''} ${field.comment || ''}`.toLowerCase().includes(keyword))
})

const fieldIndex = computed(() => {
  const map = new Map()
  for (const table of dataset.value?.tables || []) {
    for (const field of table.fields) map.set(field.key, { table, field })
  }
  return map
})

const attributeIndex = computed(() => {
  const map = new Map()
  for (const cls of dataset.value?.classes || []) {
    for (const attribute of cls.attributes) {
      map.set(attribute.key, { ...attribute, className: cls.className, classAlias: cls.alias, domainColor: cls.domainColor })
    }
  }
  for (const attribute of newAttributes.value) {
    map.set(attributeKeyOf(attribute.className, attribute.name), {
      key: attributeKeyOf(attribute.className, attribute.name),
      name: attribute.name,
      alias: attribute.alias,
      type: attribute.type,
      data_type: attribute.type,
      nullable: attribute.nullable,
      isPrimaryKey: attribute.isPrimaryKey,
      className: attribute.className,
      pending: true,
    })
  }
  return map
})

const pendingAttrKeys = computed(() => new Set(
  newAttributes.value.map(attribute => attributeKeyOf(attribute.className, attribute.name)),
))

const sampleIndex = computed(() => {
  const map = new Map()
  // 先铺结构识别阶段留下的取值画像（每个字段都有，不用打样本接口）
  for (const [key, profile] of dataset.value?.fieldValueProfiles || []) {
    map.set(key, profile.values || [])
  }
  for (const [tableKey, state] of Object.entries(samplesState)) {
    const table = dataset.value?.tables.find(item => item.key === tableKey)
    if (!table || !state?.rows?.length) continue
    const byField = sampleValuesByField(state.columns || [], state.rows)
    for (const field of table.fields) {
      if (byField[field.name]?.length) map.set(field.key, byField[field.name])
    }
  }
  return map
})

const ruleIndex = computed(() => buildRuleIndex(rules.value))

/**
 * 表键 → 写过这张表的规则。
 *
 * objectCard / tableTargetClasses / relatedObjects 以前每次切表都各自 `for (const rule of rules.value)`
 * 全量扫一遍（409 有 8121 条规则，每条还要读 sources/targets 的 Vue 代理 → 一次切表三次全扫，
 * 实测 long task 470–1350ms 的主要来源）。这里一次建索引，三个 computed 只读自己表那一小撮。
 */
const rulesByTableKey = computed(() => {
  const map = new Map()
  for (const rule of rules.value) {
    if (rule.removed || rule.mode === 'field_ignore') continue
    const keys = new Set()
    for (const source of rule.sources || []) {
      const datasourceId = Number(source.datasourceId || 0)
      const tableName = String(source.tableName || '').toLowerCase()
      if (tableName) keys.add(`${datasourceId}::${tableName}`)
    }
    for (const key of keys) {
      const list = map.get(key) || []
      list.push(rule)
      map.set(key, list)
    }
  }
  return map
})

function rulesOfTable(table) {
  if (!table) return []
  return rulesByTableKey.value.get(table.key) || []
}

/** table.key 是 `${datasourceId}::${tableNameLower}`（manualCanvasData.tableKeyOf），字段键是 `${tableKey}::${fieldLower}` */
/** 对象 identity_rule 涉及的属性键（dataset.classes[].attributes[].isIdentity 由 normalizeClass 算出） */
function identityAttributeKeysOf(classes = []) {
  const keys = new Set()
  for (const cls of Array.isArray(classes) ? classes : []) {
    for (const attribute of cls.attributes || []) {
      if (attribute.isIdentity) keys.add(attribute.key)
    }
  }
  return keys
}

function tableKeyOfFieldKey(fieldKey) {
  return String(fieldKey || '').split('::').slice(0, 2).join('::')
}

/**
 * 每个字段的「还能再结构化」提示（JSON / 日期 / 可拆分 / 带单位）。
 *
 * 以前是一个扫全库的 computed（409 是 8070 字段），任何 samplesState 变化（每次切表都会
 * loading→loaded）都会让它整体重算，是切表卡顿的放大器之一。现在改成**按表懒算 + 表级缓存**：
 * 只有真正展开/显示的表才计算；样本加载完成后该表版本号变化，下一帧重算这一张表。
 */
const fieldsByTableKey = computed(() => {
  const map = new Map()
  for (const table of dataset.value?.tables || []) map.set(table.key, table.fields)
  return map
})
const structureHintCache = new Map()

function structureHintsForTable(tableKey) {
  const fields = fieldsByTableKey.value.get(tableKey) || []
  const state = samplesState[tableKey]
  // 版本号：样本还没加载时用 value_profile 判（"按字段名猜"），加载后升级成"照样本判"
  const version = state?.loaded ? `L${(state.rows || []).length}` : 'P'
  const cached = structureHintCache.get(tableKey)
  if (cached && cached.version === version && cached.fields === fields) return cached.hints
  const hints = new Map()
  const liveSamples = sampleIndex.value
  for (const field of fields) {
    const hint = detectTextStructure(field, liveSamples.get(field.key) || [])
    if (hint) hints.set(field.key, hint)
  }
  structureHintCache.set(tableKey, { version, fields, hints })
  return hints
}

function structureHintOf(fieldKey) {
  if (!fieldKey) return null
  return structureHintsForTable(tableKeyOfFieldKey(fieldKey)).get(fieldKey) || null
}

/** 已经加了处理节点的字段不再提示；直接写入/类型转换的还值得提示一次 */
function showStructureTag(fieldKey) {
  if (!structureHintOf(fieldKey)) return false
  if (fieldStatusOf(fieldKey) !== 'ok') return true
  const rule = (ruleIndex.value.byField.get(fieldKey) || []).find(item => !item.removed && item.mode !== 'field_ignore')
  return !rule || rule.mode === 'direct' || rule.mode === 'type_cast'
}

/** 系统标记的「待定」字段（没有目标属性，也没被任何真实映射接住）：按未映射处理，但要在统计里说明 */
const fieldsWithRealRule = computed(() => new Set(ruleIndex.value.byField.keys()))
const unresolvedTotal = computed(() => {
  const marked = dataset.value?.unresolvedFields
  if (!marked?.size) return 0
  const mapped = fieldsWithRealRule.value
  let total = 0
  for (const table of dataset.value.tables) {
    for (const field of table.fields) {
      if (marked.has(field.key) && !mapped.has(field.key)) total += 1
    }
  }
  return total
})
/** 一个字段是不是"只剩系统待定标记"（有真实映射的不算，映射完自动退出这个视图） */
function isUnresolvedOnly(field) {
  const marked = dataset.value?.unresolvedFields
  if (!marked?.has(field.key)) return false
  return !fieldsWithRealRule.value.has(field.key)
}

function unresolvedCountOfTable(table) {
  if (!table) return 0
  return table.fields.filter(isUnresolvedOnly).length
}

const unresolvedActive = computed(() => {
  const marked = dataset.value?.unresolvedFields
  const table = activeTable.value
  if (!marked?.size || !table) return 0
  const mapped = fieldsWithRealRule.value
  return table.fields.filter(field => marked.has(field.key) && !mapped.has(field.key)).length
})


/**
 * 「不随样本接口变化」的样本索引：只用结构识别留下的 value_profile。
 *
 * 为什么要把它们分开：`ensureSamples()` 每次切表都会改 `samplesState`（loading → loaded），
 * 如果状态判定用的 sampleIndex 直接依赖 samplesState，那么**每切一次表**都会让
 * overallStats / queueGroups / 各字段状态全部重算一遍（409 是 8070 个字段 × 8121 条规则，
 * 实测一次切表 470–1350ms 的 long task 主要就是这个）。状态色只需要"典型值"级别的精度，
 * value_profile 已经够用；真正要看当前表样本的地方（浮框样本、结构提示）用 live 版。
 */
const profileSampleIndex = computed(() => {
  const map = new Map()
  for (const [key, profile] of dataset.value?.fieldValueProfiles || []) {
    map.set(key, profile.values || [])
  }
  return map
})

const context = computed(() => ({
  composition: composition.value,
  attributeIndex: attributeIndex.value,
  fieldIndex: fieldIndex.value,
  sampleIndex: profileSampleIndex.value,
  byAttribute: ruleIndex.value.byAttribute,
}))

const attributeCount = computed(() => (dataset.value?.classes || []).reduce((sum, cls) => sum + cls.attributes.length, 0) + newAttributes.value.length)
const sourceFieldCount = computed(() => (dataset.value?.tables || []).reduce((sum, table) => sum + table.fields.length, 0))

const overallStats = computed(() => {
  const stats = { ok: 0, un: 0, cf: 0, ig: 0 }
  for (const table of dataset.value?.tables || []) {
    const item = tableStats(table, ruleIndex.value, context.value)
    stats.ok += item.ok
    stats.un += item.un
    stats.cf += item.cf
    stats.ig += item.ig
  }
  return stats
})

const activeStats = computed(() => (
  activeTable.value
    ? tableStats(activeTable.value, ruleIndex.value, context.value)
    : { ok: 0, un: 0, cf: 0, ig: 0, total: 0 }
))

const queueGroups = computed(() => {
  const keyword = queueSearch.value.trim().toLowerCase()
  const groups = new Map()
  for (const table of dataset.value?.tables || []) {
    const hit = !keyword || `${table.tableName} ${table.alias || ''}`.toLowerCase().includes(keyword)
    if (!hit) continue
    const key = `${table.datasourceId}`
    if (!groups.has(key)) {
      groups.set(key, { key, name: table.datasourceName, type: table.datasourceType || '', tables: [], fieldCount: 0, compositionCount: 0 })
    }
    if (table.composition) groups.get(key).compositionCount += 1
    const unresolved = unresolvedCountOfTable(table)
    if (onlyUnresolved.value && !unresolved && table.key !== activeTableKey.value) continue
    const stats = tableStats(table, ruleIndex.value, context.value)
    const handled = stats.ok + stats.ig
    groups.get(key).fieldCount += table.fields.length
    groups.get(key).tables.push({
      table,
      stats,
      unresolved,
      // 「只看待定」时字段层也只留待定字段，和画布卡片同一口径
      fields: excludedModelingScopeLast(
        (onlyUnresolved.value ? table.fields.filter(isUnresolvedOnly) : table.fields)
          .map(field => ({ field, scopeNode: scopeNodeForField(table, field) })),
        item => item.scopeNode.modelingScope,
      ),
      percent: stats.total ? Math.round((handled / stats.total) * 100) : 0,
    })
  }
  const list = Array.from(groups.values())
  // 同名数据来源（批量导入常见）必须能分开：先补类型，类型也撞再带编号
  const nameCount = new Map()
  const nameTypeCount = new Map()
  for (const group of list) {
    nameCount.set(group.name, (nameCount.get(group.name) || 0) + 1)
    const combo = `${group.name}||${group.type}`
    nameTypeCount.set(combo, (nameTypeCount.get(combo) || 0) + 1)
  }
  for (const group of list) {
    group.tables = excludedModelingScopeLast(group.tables, item => scopeForTable(item.table))
    const compositionLabel = compositionSourceGroupLabel(group.compositionCount, group.tables.length)
    if (compositionLabel) { group.label = compositionLabel; continue }
    if (nameCount.get(group.name) <= 1) { group.label = group.name; continue }
    const combo = `${group.name}||${group.type}`
    group.label = nameTypeCount.get(combo) > 1
      ? `${group.name} · ${group.type || '数据来源'} #${group.key}`
      : `${group.name} · ${group.type || '数据来源'}`
  }
  return list
})

/** 一张表的「主对象」：被它映射属性最多的那个；没有映射时按表名/中文名猜一个。 */
/**
 * 主对象默认按「这张表映射最多的那个对象」猜；
 * `objectOverrideKey` 是用户手动切过去的对象——一张表的字段本来就可能写到别的对象上
 * （一表拆多对象），所以对象卡必须能换，不能钉死一个。
 */
const objectCard = computed(() => {
  const table = activeTable.value
  const classes = dataset.value?.classes || []
  const override = mappingFocus.value === 'object' ? focusedObject.value : objectOverrideKey.value
  if (override) {
    const hit = classes.find(cls => cls.className === override)
    if (hit) return hit
  }
  if (!table) return null
  const counts = new Map()
  for (const rule of rulesOfTable(table)) {
    for (const target of rule.targets) counts.set(target.className, (counts.get(target.className) || 0) + 1)
  }
  let best = null
  let bestCount = 0
  for (const [className, count] of counts.entries()) {
    if (count > bestCount) {
      best = classes.find(cls => cls.className === className) || null
      bestCount = count
    }
  }
  if (best) return best
  const compositionObject = compositionObjectForTable(composition.value, table.key)
  if (compositionObject) return compositionObject
  const tableName = table.tableName.toLowerCase()
  return classes.find(cls => cls.className.toLowerCase() === tableName)
    || classes.find(cls => (cls.alias || '').toLowerCase() === (table.alias || '').toLowerCase() && table.alias)
    || null
})

/** 这张表除了主对象之外，还写过哪些对象（一表拆多对象时列在这里） */
const tableTargetClasses = computed(() => {
  const table = activeTable.value
  if (!table) return []
  const seen = new Map()
  for (const rule of rulesOfTable(table)) {
    for (const target of rule.targets) {
      if (!target.className) continue
      seen.set(target.className, (seen.get(target.className) || 0) + 1)
    }
  }
  const classes = dataset.value?.classes || []
  return Array.from(seen.entries())
    .map(([className, count]) => {
      const cls = classes.find(item => item.className === className)
      return { className, count, alias: cls?.alias || className }
    })
    .sort((a, b) => b.count - a.count)
})

/** 对象选择器的选项：拍平成一列（带域名前缀），搜索才不会因为"分组头不匹配"整组消失 */
const objectPickerOptions = computed(() => (dataset.value?.classes || []).map(cls => ({
  value: cls.className,
  label: `${cls.domainName || '未分域'} · ${cls.alias || cls.className} · ${cls.className}`,
})))

function switchObject(className, options = {}) {
  if (mappingFocus.value === 'object') focusedObject.value = className || ''
  objectOverrideKey.value = className || ''
  objPickerOpen.value = false
  if (activeTableKey.value) {
    if (className) objectOverrideByTable[activeTableKey.value] = className
    else delete objectOverrideByTable[activeTableKey.value]
  }
  // 换了对象，原来选中的属性/规则就不在这个对象上了：先清掉，别让浮框指着一个不存在的行
  focusAttrKey.value = ''
  focusRuleId.value = ''
  closeInspector()
  const cls = dataset.value?.classes.find(item => item.className === className)
  if (cls && !options.silent) {
    message.success(`对象卡已切到「${cls.alias || cls.className}」：现在拖字段过去就写到它`)
  }
  nextTick(() => {
    measure()
    fitView()
  })
}

function resetObjectOverride() {
  switchObject('', { silent: true })
}

/** 对象下拉的搜索：按"中文名 · className"过滤（含域分组时也要能搜到子项） */
function filterObjectOption(input, option) {
  const keyword = String(input || '').trim().toLowerCase()
  if (!keyword) return true
  return String(option?.label || '').toLowerCase().includes(keyword)
}

/** 这个对象的属性分别由哪几张表供数（多表合一对象的可见证据） */
const objectSourceTables = computed(() => {
  const cls = objectCard.value
  if (!cls) return []
  const tables = new Map()
  for (const attribute of objectAttributes.value) {
    const entries = dataset.value?.attributeSources?.get(attribute.key) || []
    for (const entry of entries) {
      for (const source of entry.sources || []) {
        const tableName = String(source.tableName || '')
        if (!tableName) continue
        const item = tables.get(tableName) || { tableName, fields: new Set() }
        if (source.fieldName) item.fields.add(source.fieldName)
        tables.set(tableName, item)
      }
    }
  }
  return Array.from(tables.values()).map(item => ({
    tableName: item.tableName,
    fields: Array.from(item.fields),
  }))
})

const objectSourceTableText = computed(() => {
  if (!objectSourceTables.value.length) return '还没有字段来源'
  return objectSourceTables.value
    .map(item => `${item.tableName}：${item.fields.slice(0, 4).join('、')}${item.fields.length > 4 ? ' 等' : ''}`)
    .join('；')
})

const activeObjectStats = computed(() => {
  const cls = objectCard.value
  if (!cls) return { ok: 0, un: 0, cf: 0, total: 0 }
  const stats = { ok: 0, un: 0, cf: 0, total: 0 }
  for (const attribute of objectAttributes.value) {
    const status = attributeStatus(attribute.key, ruleIndex.value, context.value)
    if (status === 'ig') continue
    stats[status] += 1
    stats.total += 1
  }
  return stats
})

/** 对象卡里的属性 = 本体已有属性 + 本地待新建属性（保存前也要看得见，否则整表映射像没生效） */
const objectAttributes = computed(() => {
  const cls = objectCard.value
  if (!cls) return []
  const pending = newAttributes.value
    .filter(attribute => attribute.className === cls.className)
    .map(attribute => ({
      key: attributeKeyOf(attribute.className, attribute.name),
      name: attribute.name,
      alias: attribute.alias,
      type: attribute.type,
      nullable: attribute.nullable,
      isPrimaryKey: attribute.isPrimaryKey,
      pending: true,
    }))
  return [...cls.attributes, ...pending]
})

/** 对象卡上真正渲染的行：状态筛选只影响显示，不影响「N 属性」总数 */
const visibleAttributes = computed(() => {
  if (!attrStatusFilter.value) return objectAttributes.value
  return objectAttributes.value.filter(attribute => attributeStatusOf(attribute.key) === attrStatusFilter.value)
})

/**
 * 右侧「关联对象」：按原型那套语义，不是一张孤零零的卡片，而是一条带关系名的虚线。
 *   - out：本对象做主语，经某个「连接字段」指向另一个对象（锚在那个属性行上）
 *   - in ：别的对象指向本对象（锚在本对象卡顶部，琥珀色，箭头朝里）
 */
const relatedObjects = computed(() => {
  const primary = objectCard.value
  const cards = [...editableObjects.value].filter(Boolean)
  if (primary && !cards.some(card => card.className === primary.className)) cards.unshift(primary)
  cards.sort((a, b) => Number(b.className === primary?.className) - Number(a.className === primary?.className))
  const list = []
  const seen = new Set()
  for (const current of cards) {
    for (const relation of dataset.value?.relationships || []) {
      const display = activeGraphEdge({from_class:relation.sourceClass, to_class:relation.targetClass, cardinality:relation.cardinality}, relation.name)
      const isFrom = display.source === current.className
      const isTo = display.target === current.className
      if ((!isFrom && !isTo) || seen.has(relation.key)) continue
      seen.add(relation.key)
      const otherName = isFrom ? display.target : display.source
      if (!otherName) continue
      const cls = dataset.value?.classes.find(item => item.className === otherName)
      // 两端各自的连接字段都找出来：让人看懂"本对象哪个属性"对"对方哪个属性"
      const currentAnchorKey = anchorAttributeKeyOf(current, relation)
      const otherAnchorKey = cls ? anchorAttributeKeyOf(cls, relation) : ''
      const currentAttr = currentAnchorKey ? attributeIndex.value.get(currentAnchorKey) : null
      const otherAttr = otherAnchorKey ? attributeIndex.value.get(otherAnchorKey) : null
      const nameOf = attr => (attr ? (attr.alias || attr.name) : '')
      const joinText = isFrom
        ? `${nameOf(currentAttr) || '?'} → ${nameOf(otherAttr) || '?'}`
        : `${nameOf(otherAttr) || '?'} → ${nameOf(currentAttr) || '?'}`
      const cardinality = display.cardinality || CARDINALITY_LABEL[relation.cardinality] || ''
      const currentLabel = current?.alias || current?.className || '本对象'
      const otherLabel = cls?.alias || otherName
      list.push({
        key: relation.key,
        ownerClass: current.className,
        className: otherName,
        alias: otherLabel,
        domainColor: cls?.domainColor || '#94a3b8',
        kind: isFrom ? 'out' : 'in',
        relationName: display.label || '关联',
        sourceLabel: isFrom ? currentLabel : otherLabel,
        targetLabel: isFrom ? otherLabel : currentLabel,
        // 入向也锚在本对象的连接字段上：箭头落在那个属性旁边，才知道是谁和我连的
        anchorAttrKey: currentAnchorKey,
        anchorLabel: nameOf(currentAttr),
        otherAnchorLabel: nameOf(otherAttr),
        cardinality,
        joinText: currentAttr && otherAttr ? joinText : '',
        hint: currentAttr && otherAttr ? joinText : '未声明连接字段',
        detail: isFrom
          ? `${currentLabel}.${nameOf(currentAttr) || '?'} → ${otherLabel}.${nameOf(otherAttr) || '?'}（${display.label}${cardinality ? `，${cardinality}` : ''}）`
          : `${otherLabel}.${nameOf(otherAttr) || '?'} → ${currentLabel}.${nameOf(currentAttr) || '?'}（${display.label}${cardinality ? `，${cardinality}` : ''}）`,
        tooltip: `${isFrom ? currentLabel : otherLabel} — ${display.label || '关联'} → ${isFrom ? otherLabel : currentLabel}${cardinality ? `（${cardinality}）` : ''}`,
      })
    }
  }
  return list
})

/**
 * 关系虚线锚在哪个属性上：拿关系的 source_field_refs（两端各用哪张表哪个字段连的），
 * 先找本对象自己的来源表里的那个字段，再按属性 source_field_refs / 同名属性兜底。
 */
function anchorAttributeKeyOf(cls, relation = {}) {
  if (!cls) return ''
  const ownTable = String(cls.sourceTable || activeTable.value?.tableName || '').toLowerCase()
  const joinFields = relation.joinFields || []
  const pickFromField = (field) => {
    const matchRef = (cls.attributes || []).find(attribute => (attribute.sourceFieldRefs || []).some(ref => (
      String(ref.table_name || '').toLowerCase() === field.tableName.toLowerCase()
      && String(ref.field_name || '').toLowerCase() === field.fieldName.toLowerCase()
    )))
    if (matchRef) return matchRef.key
    const matchName = (cls.attributes || []).find(attribute => String(attribute.name || '').toLowerCase() === field.fieldName.toLowerCase())
    return matchName?.key || ''
  }
  for (const field of joinFields) {
    if (String(field.tableName || '').toLowerCase() !== ownTable) continue
    const key = pickFromField(field)
    if (key) return key
  }
  // join_condition 里再捞一次本表字段（source_field_refs 缺失的老数据）
  for (const match of String(relation.joinCondition || '').matchAll(/([A-Za-z0-9_]+)\.([A-Za-z0-9_]+)/g)) {
    if (String(match[1]).toLowerCase() !== ownTable) continue
    const key = pickFromField({ tableName: match[1], fieldName: match[2] })
    if (key) return key
  }
  return ''
}

/** 悬停高亮：卡片/圆点 ↔ 虚线一起亮 */
const hoveredRelation = ref('')

/** 属性 → 用到它的关系（右侧连接点靠它渲染） */
const relationAnchorMap = computed(() => {
  const map = new Map()
  for (const node of relatedNodes.value) {
    if (!node.anchorAttrKey) continue
    const list = map.get(node.anchorAttrKey) || []
    list.push(node)
    map.set(node.anchorAttrKey, list)
  }
  return map
})

function relationTipText(attrKey) {
  const nodes = relationAnchorMap.value.get(attrKey) || []
  if (!nodes.length) return ''
  return nodes.map(node => node.detail || node.hint).join('；')
}

/** 点属性行右侧的连接点：跳到那条关系指向的对象 */
function focusRelationByAttr(attrKey) {
  const node = (relationAnchorMap.value.get(attrKey) || [])[0]
  if (node) focusRelated(node)
}

/** 关系基数 → 中文 */
const CARDINALITY_LABEL = {
  one_to_one: '一对一',
  one_to_many: '一对多',
  many_to_one: '多对一',
  many_to_many: '多对多',
}

/** 关联卡上限：再多就把画布挤成列表了，剩下的收进「还有 N 个」 */
const RELATED_LIMIT = 6

/** 给关联卡排位置：贴着它的锚点属性，互相不压（原型那套「按 want 排序后依次往下推」）。 */
const relatedNodes = computed(() => {
  const all = relatedObjects.value
  const visible = all.slice(0, RELATED_LIMIT)
  const rest = all.length - visible.length
  const items = visible.map((item) => {
    const anchorY = item.anchorAttrKey && typeof attrY[item.anchorAttrKey] === 'number'
      ? attrY[item.anchorAttrKey]
      : cardPosition('object', item.ownerClass).y + 46
    return { ...item, anchorY }
  })
  items.sort((a, b) => a.anchorY - b.anchorY)
  let cursor = GEO.top
  for (const item of items) {
    item.top = Math.max(cursor, item.anchorY - 27)
    cursor = item.top + 54
  }
  if (rest > 0) {
    items.push({
      key: '__more__',
      className: '__more__',
      alias: `还有 ${rest} 条对象关系`,
      hint: '点开看全部',
      kind: 'more',
      relationName: '',
      anchorAttrKey: '',
      anchorY: cursor + 26,
      top: cursor,
      domainColor: '#cbd5e1',
    })
  }
  return items
})

/** 关联虚线：从对象卡（或属性行）拉到关联卡，线中间写关系名 */
const relationWires = computed(() => {
  const list = []
  const x2 = mappingColumns.value.relationX + 2
  for (const node of relatedNodes.value) {
    if (node.kind === 'more') continue
    const position = cardPosition('object', node.ownerClass)
    const x1 = position.x + GEO.objectW - 2
    const inbound = node.kind === 'in'
    const objectY = Math.max(GEO.top + 24, node.anchorY)
    // 入向箭头顶在圆点外侧，别钻到圆点底下
    const objectX = inbound ? x1 - 4 : x1
    const relatedY = node.top + 26
    // 入向箭头朝当前对象，出向箭头朝关联对象。
    const pathStart = inbound ? { x: x2, y: relatedY } : { x: x1, y: objectY }
    const pathEnd = inbound ? { x: objectX, y: objectY } : { x: x2, y: relatedY }
    const color = inbound ? '#f59e0b' : node.kind === 'target' ? '#a5b4fc' : '#818cf8'
    list.push({
      id: node.key,
      d: curve(pathStart.x, pathStart.y, pathEnd.x, pathEnd.y),
      label: node.relationName,
      // 标签贴在目标卡左侧：多条关系时 y 天然错开，不会在中缝堆成一团
      labelX: x2 - 6,
      labelY: relatedY - 11,
      color,
      hovered: node.className === hoveredRelation.value,
      textColor: inbound ? '#b45309' : '#4f46e5',
      marker: inbound ? 'mcv-rel-in' : 'mcv-rel-out',
    })
  }
  return list
})

/** 属性来源里有没有「别的表」：让用户一眼看出这个对象的属性不只来自当前这张表 */
const attributeExternalTables = computed(() => {
  const map = new Map()
  const currentTable = activeTable.value?.tableName?.toLowerCase() || ''
  for (const [attrKey, list] of dataset.value?.attributeSources || []) {
    const tables = new Set()
    for (const item of list) {
      for (const source of item.sources || []) {
        const tableName = String(source.tableName || '')
        if (!tableName) continue
        if (tableName.toLowerCase() === currentTable) continue
        tables.add(tableName)
      }
    }
    if (tables.size) map.set(attrKey, Array.from(tables))
  }
  return map
})

/** 「他表」小标的详细内容：表.字段 · 方式（多表供数时一次看全） */
const attributeExternalDetail = computed(() => {
  const map = new Map()
  const currentTable = activeTable.value?.tableName?.toLowerCase() || ''
  for (const [attrKey, list] of dataset.value?.attributeSources || []) {
    const parts = []
    for (const item of list) {
      const sources = (item.sources || []).filter(source => (
        source.tableName && String(source.tableName).toLowerCase() !== currentTable
      ))
      if (!sources.length) continue
      const label = methodLabel({ mode: item.mappingType || 'direct', sources, targets: [{ attrKey }] })
      parts.push(`${sources.map(source => `${source.tableName}.${source.fieldName}`).join(' + ')} · ${label}`)
    }
    if (parts.length) map.set(attrKey, parts.join('；'))
  }
  return map
})

const treeDomains = computed(() => {
  const keyword = treeSearch.value.trim().toLowerCase()
  const realKeys = new Set((dataset.value?.rawDomains || []).map(domain => String(domain.domain_key || domain.id || domain.name)))
  const domains = new Map((dataset.value?.domains || []).filter(domain => realKeys.has(domain.key))
    .map(domain => [domain.key, { ...domain, isReal: true, objects: [], attributeCount: 0 }]))
  for (const cls of dataset.value?.classes || []) {
    const key = cls.domainKey || '__ungrouped__'
    if (!domains.has(key)) {
      domains.set(key, { key, name: cls.domainName || '未分域对象', color: cls.domainColor || '#94a3b8', objects: [], attributeCount: 0 })
    }
    const attributes = cls.attributes.map(attribute => ({
      ...attribute,
      key: attribute.key || attributeKeyOf(cls.className, attribute.name),
    }))
    const objectHit = !keyword || `${cls.alias} ${cls.className}`.toLowerCase().includes(keyword)
    const shownAttributes = objectHit ? attributes : attributes.filter(attribute => `${attribute.name} ${attribute.alias}`.toLowerCase().includes(keyword))
    // 没有属性也要显示对象（刚新建的对象就是这样）；只有"搜索中且没命中"才跳过
    if (keyword && !objectHit && !shownAttributes.length) continue
    const mapped = attributes.filter(attribute => attributeStatus(attribute.key, ruleIndex.value, context.value) === 'ok').length
    const group = domains.get(key)
    group.objects.push({
      className: cls.className,
      alias: cls.alias,
      attributes: shownAttributes,
      mapped,
      domainKey: key,
      domainColor: cls.domainColor,
    })
    group.attributeCount += attributes.length
  }
  return Array.from(domains.values()).filter(domain => domain.objects.length || (domain.isReal && domain.name.toLowerCase().includes(keyword)))
})

const domainCount = computed(() => treeDomains.value.length)
const pendingIdentityEdits = ref({})
const pendingRelationshipEdits = ref({})
const dirtyCount = computed(() => rules.value.filter(rule => rule.dirty || rule.removed).length + newAttributes.value.length + (loadedRemapping.value?.attributes?.length || 0)
  + Object.keys(pendingIdentityEdits.value).length + Object.keys(pendingRelationshipEdits.value).length)

const focusField = computed(() => (focusFieldKey.value ? fieldIndex.value.get(focusFieldKey.value)?.field || null : null))
const focusRule = computed(() => {
  if (focusRuleId.value) return rules.value.find(rule => rule.id === focusRuleId.value) || null
  if (!focusFieldKey.value) return null
  return preferredInspectorRule(ruleIndex.value.byField.get(focusFieldKey.value), context.value)
})
const focusIssues = computed(() => (focusRule.value ? ruleIssues(focusRule.value, context.value) : []))
const focusFieldSamples = computed(() => (focusFieldKey.value ? sampleIndex.value.get(focusFieldKey.value) || [] : []))
const focusFieldStructure = computed(() => (
  focusFieldKey.value ? structureHintOf(focusFieldKey.value) : null
))
const focusFieldNullRate = computed(() => {
  const samples = focusFieldSamples.value
  if (!samples.length) return 0
  const empty = samples.filter(value => value === null || value === undefined || String(value).trim() === '').length
  return Math.round((empty / samples.length) * 100)
})
const currentRuleAttrKey = computed(() => focusRule.value?.targets?.[0]?.attrKey || '')
const independentCompoundOutput = computed(() => {
  const rule = focusRule.value
  if (rule?.mode !== 'compound') return false
  return (ruleIndex.value.byField.get(rule.sources[0]?.key) || [])
    .some(item => item !== rule && item.mode !== 'field_ignore')
})
const compoundOutputOptions = computed(() => {
  if (!canEditCompound(focusRule.value)) return []
  const className = focusRule.value.targets[0].className
  const group = inspectorGroups.value.find(item => item.className === className)
  return (group?.attributes || []).filter(attribute => (
    attribute.key !== currentRuleAttrKey.value && !attribute.isIdentity && !attribute.isPrimaryKey
    && !attribute.systemGeneratedIdentity && !ruleIndex.value.byAttribute.get(attribute.key)?.length
  )).map(attribute => ({ value: attribute.key, label: `${attribute.alias || attribute.name} · ${attribute.name}` }))
})

/** 浮框里展示的「目标属性」：字段浮框看这条映射的目标；属性浮框看被点的那个属性 */
const focusTargetAttribute = computed(() => {
  const key = inspector.kind === 'attr'
    ? (focusAttrKey.value || currentRuleAttrKey.value)
    : currentRuleAttrKey.value
  if (!key) return null
  return attributeIndex.value.get(key) || null
})

/** 属性浮框里展示的「来源字段」：这条映射的第一个来源 */
const focusSourceField = computed(() => {
  const source = focusRule.value?.sources?.[0]
  if (!source) return null
  return fieldIndex.value.get(source.key)?.field || { name: source.fieldName, type: source.fieldType }
})
const focusTargetLabel = computed(() => {
  const target = focusRule.value?.targets?.[0]
  if (!target) return ''
  const attribute = attributeIndex.value.get(target.attrKey)
  return attribute ? `${attribute.classAlias || target.className} . ${attribute.alias || attribute.name}` : target.attributeName
})
const inspectorGroups = computed(() => {
  const classes = dataset.value?.classes || []
  const groups = []
  const current = objectCard.value
  const ordered = current ? [current, ...classes.filter(cls => cls.className !== current.className)] : classes
  for (const cls of ordered) {
    const attributes = cls.attributes.map(attribute => ({
      ...attribute,
      key: attribute.key || attributeKeyOf(cls.className, attribute.name),
    }))
    if (!attributes.length) continue
    groups.push({ className: cls.className, classAlias: cls.alias, attributes })
  }
  return groups
})
/**
 * 浮框贴在被点的那一行上：点字段往右展开，点属性往左展开（原型两处交互的位置关系）。
 * 平移/缩放时靠 computed 跟着世界坐标重算，不会和行错位。
 */
const inspectorAnchor = computed(() => {
  if (!inspector.open) return { x: 0, y: 0 }
  const canvas = canvasRef.value
  const canvasWidth = canvas?.clientWidth || 900
  const canvasHeight = canvas?.clientHeight || 600
  const zoom = view.zoom || 1
  const rowY = inspector.kind === 'attr'
    ? (typeof attrY[focusAttrKey.value] === 'number' ? attrY[focusAttrKey.value] : GEO.top + 40)
    : (typeof fieldY[focusFieldKey.value] === 'number' ? fieldY[focusFieldKey.value] : GEO.top + 40)
  const screenY = view.y + rowY * zoom - 26
  // 带处理节点菜单打开时浮框高一倍，底部要多留位置，否则菜单会被画布下沿切掉
  const reserveBottom = inspector.autoMode ? 470 : 240
  const clampY = Math.max(8, Math.min(screenY, canvasHeight - reserveBottom))
  /**
   * 浮框位置（按原型语义区分，用户 2026-11-01 反馈过"属性弹框位置不对"）：
   * - 属性浮框 → 贴在**对象卡左侧**（盖住处理节点列/源表卡右缘，但不挡对象卡的属性行）；
   * - 字段浮框 → 贴在**对象卡右侧**（不挡对象卡的属性行，用户才能点「输出属性」chip / 另一条属性）。
   * 两种浮框都不压对象卡属性行，这是上一轮"点不动"修复的前提。
   */
  const rawX = inspector.kind === 'attr'
    ? view.x + ((attrX[focusAttrKey.value] ?? GEO.objectX) - 10) * zoom - INSPECTOR_WIDTH
    : view.x + (Math.max(fieldX[focusFieldKey.value] ?? 0, GEO.objectX + GEO.objectW) + 12) * zoom
  const clampX = Math.max(8, Math.min(rawX, canvasWidth - INSPECTOR_WIDTH - 8))
  // 浮框最大高度：按画布可视高度算，保证 y + 高度不越出画布（否则底部草稿条会被裁掉）
  const panelMaxHeight = Math.max(260, Math.min(720, canvasHeight - 16))
  const clampYWithPanel = Math.max(8, Math.min(clampY, canvasHeight - panelMaxHeight - 8))
  return { x: Math.round(clampX), y: Math.round(clampYWithPanel), maxHeight: Math.round(panelMaxHeight) }
})

const activeSamplesTable = computed(() => dataset.value?.tables.find(table => table.key === samplesTableKey.value) || null)
const activeSamples = computed(() => samplesState[samplesTableKey.value] || { columns: [], rows: [], loading: false })
const samplesTable = computed(() => activeSamplesTable.value || activeTable.value)
const sampleColumnMeta = computed(() => {
  const meta = {}
  const table = samplesTable.value
  if (!table) return meta
  for (const field of table.fields) {
    const rules_ = (ruleIndex.value.byField.get(field.key) || []).filter(rule => !rule.removed && rule.mode !== 'field_ignore')
    if (!rules_.length) {
      meta[field.name] = { label: '未映射', color: '#b45309' }
      continue
    }
    const rule = rules_[0]
    const target = rule.targets?.[0]
    const attribute = target ? attributeIndex.value.get(target.attrKey) : null
    meta[field.name] = {
      label: `→ ${attribute?.alias || target?.attributeName || '属性'}`,
      color: kindColor(kindOfRule(rule)),
    }
  }
  return meta
})

const worldStyle = computed(() => ({ transform: `translate(${view.x}px, ${view.y}px) scale(${view.zoom})` }))
const worldWidth = computed(() => mappingColumns.value.relationX + GEO.relW + 120)
const worldHeight = 3200

/* ------------------------------------------------------------------ */
/* 连线                                                                */
/* ------------------------------------------------------------------ */

const multiClasses = computed(() => (dataset.value?.classes || []).map(item => ({
  ...item, attributes: [...item.attributes, ...newAttributes.value.filter(attribute => attribute.className === item.className).map(attribute => ({ ...attribute, key: attributeKeyOf(attribute.className, attribute.name), pending: true }))],
})))
const editableModel = computed(() => buildMultiCardMapping({
  tables: dataset.value?.tables || [], classes: multiClasses.value, rules: rules.value,
  focusMode: mappingFocus.value,
  focusKey: canvasFocusKey.value,
  pinnedTables: [...pinnedTables, ...droppedTables, ...compositionPinnedTables],
  pinnedObjects: [...pinnedObjects, ...droppedObjects],
  layout: { tableX: GEO.tableX, objectX: GEO.objectX, top: GEO.top, rowHeight: 24, headerHeight: 116 },
}))
const savedUnion = ref(null)
const snapshotCandidates = ref([])
const foldedSnapshot = computed(() => matchingCompositionSnapshot({
  plan: savedUnion.value, target: objectCard.value?.className, candidates: snapshotCandidates.value,
  tables: editableModel.value.tableCards, rules: rules.value,
}))
const editableTables = computed(() => editableModel.value.tableCards.filter(table =>
  table.datasourceId !== foldedSnapshot.value?.datasource_id || table.tableName !== foldedSnapshot.value?.table_name))
const editableObjects = computed(() => {
  const objects = editableModel.value.objectCards.slice()
  if (mappingFocus.value === 'table' && objectCard.value && !objects.some(row => row.className === objectCard.value.className)) {
    objects.unshift(objectCard.value)
  }
  return objects.length ? objects : activeTable.value ? [null] : []
})
function fieldsOnCanvas(table) { return table.key === activeTableKey.value ? visibleFields.value : table.fields }
function attributesOfCanvasObject(object) {
  return multiClasses.value.find(row => row.className === object.className)?.attributes || []
}
function rowOrderScope(kind, className) {
  return `manual-canvas:row-order:${dataset.value?.projectId}:${dataset.value?.ontologyId}:${kind}:${className}`
}
function attributesOnCanvas(object) { return object.className === objectCard.value?.className ? visibleAttributes.value : attributesOfCanvasObject(object) }
function tableStatsOnCanvas(table) { return tableStats(table, ruleIndex.value, context.value) }
function objectStatsOnCanvas(object) { return objectStats(object.className, attributesOfCanvasObject(object), ruleIndex.value, context.value) }
function withCanvasTable(table, action) {
  if (table.key !== activeTableKey.value) {
    const mode = mappingFocus.value
    selectTable(table.key)
    mappingFocus.value = mode
    if (mode === 'object' && focusedObject.value) objectOverrideKey.value = focusedObject.value
  }
  return action()
}
function withCanvasObject(object, action) {
  if (mappingFocus.value === 'object') focusedObject.value = object.className
  else objectOverrideKey.value = object.className
  return action()
}

const tableRules = computed(() => {
  const table = activeTable.value
  if (!table) return []
  return rules.value.filter(rule => (
    !rule.removed
    && (rule.sources || []).some(source => source.tableName === table.tableName && source.datasourceId === table.datasourceId)
  ))
})

const opNodes = computed(() => {
  const nodes = []
  for (const rule of editableModel.value.rules) {
    if (foldedSnapshot.value?.rules.has(rule.id)) continue
    const kind = kindOfRule(rule)
    if ((kind === 'direct' && rule.sources.length === 1 && rule.targets.length === 1) || kind === 'ignore' || kind === 'unresolved') continue
    const sources = (rule.sources || []).map(source => fieldX[source.key]).filter(Number.isFinite)
    const targets = (rule.targets || []).map(target => attrX[target.attrKey]).filter(Number.isFinite)
    const placement = placeMappingOperation(sources, targets, {
      operationWidth: GEO.opW,
      mappingGap: GEO.mappingGap,
    })
    if (!placement) continue
    const ys = [
      ...(rule.sources || []).map(source => fieldY[source.key]),
      ...(rule.targets || []).map(target => attrY[target.attrKey]),
    ].filter(Number.isFinite)
    const want = ys.reduce((sum, value) => sum + value, 0) / ys.length - 19
    nodes.push({ rule, kind, want, note: nodeNote(rule), top: 0, ...placement })
  }
  nodes.sort((a, b) => a.want - b.want)
  let cursor = GEO.top
  for (const node of nodes) {
    node.top = Math.max(cursor, node.want)
    cursor = node.top + 44
  }
  return nodes
})

const wires = computed(() => {
  const list = []
  const focusField = focusFieldKey.value
  const focusRuleValue = focusRule.value
  const opByRule = new Map(opNodes.value.map(node => [node.rule.id, node]))

  for (const rule of editableModel.value.rules) {
    if (foldedSnapshot.value?.rules.has(rule.id)) continue
    const kind = kindOfRule(rule)
    const status = ruleStatus(rule, context.value)
    const selected = focusRuleValue?.id === rule.id
    const related = !focusField || rule.sources.some(source => source.key === focusField) || selected
    const opacity = related ? 0.92 : 0.16
    const color = status === 'cf' ? '#f43f5e' : selected ? '#4f46e5' : kindColor(kind)
    const width = selected ? 2.2 : 1.2
    const dash = status === 'cf' ? '5 3' : undefined

    if (kind === 'ignore') continue
    const node = opByRule.get(rule.id)
    if (!node) {
      // 空间不足时仍可点击连线查看原规则，连线颜色保留映射类型。
      for (const source of rule.sources || []) {
        const y1 = fieldY[source.key]
        if (!Number.isFinite(y1)) continue
        for (const target of rule.targets || []) {
          const y2 = attrY[target.attrKey]
          if (!Number.isFinite(y2)) continue
          list.push({ id: JSON.stringify([rule.id, source.key, target.attrKey]), ruleId: rule.id,
            d: curve(fieldX[source.key], y1, attrX[target.attrKey], y2), color, width, dash, opacity })
        }
      }
      continue
    }
    const opLeft = node.x
    const opRight = node.x + node.width
    const centerY = node.top + 19
    for (const source of rule.sources || []) {
      const y = fieldY[source.key]
      if (typeof y !== 'number') continue
      list.push({ id: `${rule.id}-in-${source.key}`, ruleId: rule.id, d: curve(fieldX[source.key], y, opLeft, centerY), color, width, dash, opacity })
    }
    for (const target of rule.targets || []) {
      const y = attrY[target.attrKey]
      if (typeof y !== 'number') continue
      list.push({ id: `${rule.id}-out-${target.attrKey}`, ruleId: rule.id, d: curve(opRight, centerY, attrX[target.attrKey], y), color, width, dash, opacity })
    }
  }
  return list
})

function curve(x1, y1, x2, y2) {
  const gap = Math.max(Math.abs(x2 - x1) / 2, 28) * (x2 < x1 ? -1 : 1)
  return `M${x1} ${y1} C${x1 + gap} ${y1} ${x2 - gap} ${y2} ${x2} ${y2}`
}

function nodeNote(rule) {
  if (rule.note) return rule.note
  if (rule.mode === 'split') return `按「${rule.params?.separator || '分隔符'}」拆分到 ${rule.targets.length} 个属性`
  if (rule.mode === 'merge' || rule.mode === 'concat') return `${rule.sources.length} 个字段按顺序连接`
  if (rule.mode === 'coalesce') return `${rule.sources.length} 个字段依次取第一个非空值`
  if (rule.mode === 'compute') return '待配置计算表达式'
  if (rule.mode === 'type_cast') return `类型转换${rule.targets?.[0] ? ` → ${attributeTypeOf(attributeIndex.value.get(rule.targets[0].attrKey) || {})}` : ''}`
  return methodLabel(rule)
}

/* ------------------------------------------------------------------ */
/* 几何测量                                                            */
/* ------------------------------------------------------------------ */

function rawCardX(which, key) {
  const isTable = which === 'table'
  return manualCardPositions.get(`${isTable ? 't' : 'o'}:${key}`)?.x ?? (isTable ? GEO.tableX : GEO.objectX)
}

const mappingColumns = computed(() => {
  const tables = editableTables.value.map(table => rawCardX('table', table.key))
  const objects = editableObjects.value.map(object => rawCardX('object', object?.className || 'empty'))
  const tableRight = (tables.length ? Math.max(...tables) : GEO.tableX) + GEO.tableW
  const objectRight = (objects.length ? Math.max(...objects) : GEO.objectX) + GEO.objectW
  return { relationX: Math.max(tableRight, objectRight) + GEO.relationGap }
})

function cardPosition(which, key) {
  const isTable = which === 'table'
  const placed = manualCardPositions.get(`${isTable ? 't' : 'o'}:${key}`)
  if (placed) return placed
  const cards = isTable ? editableTables.value : editableObjects.value
  const index = cards.findIndex(row => (isTable ? row?.key : row?.className) === key)
  const top = cards.slice(0, Math.max(0, index)).reduce((y, row) => y + 160 + Math.min(566, 24 * (isTable ? (row.fields?.length || 0) : attributesOfCanvasObject(row).length)), GEO.top)
  return { x: rawCardX(which, key), y: top }
}
function cardStyle(which, key) {
  const { x, y } = cardPosition(which, key)
  return { left: x + 'px', top: y + 'px', width: (which === 'table' ? GEO.tableW : GEO.objectW) + 'px' }
}
function startCardDrag(key, origin, event) {
  if (event.button !== 0 || event.target.closest('button, input, a, [role="button"], .ant-select')) return
  event.preventDefault()
  cardDrag = { key, startX: event.clientX, startY: event.clientY, origin }
  window.addEventListener('mousemove', moveCard)
  window.addEventListener('mouseup', stopCard)
  window.addEventListener('blur', stopCard)
}
function moveCard(event) {
  if (!cardDrag) return
  const { key, startX, startY, origin } = cardDrag
  if (Math.abs(event.clientX - startX) + Math.abs(event.clientY - startY) < 3 && !cardDrag.moved) return
  cardDrag.moved = true
  manualCardPositions.set(key, { x: origin.x + (event.clientX - startX) / view.zoom, y: origin.y + (event.clientY - startY) / view.zoom })
  measure()
}
function stopCard() {
  cardDrag = null
  window.removeEventListener('mousemove', moveCard)
  window.removeEventListener('mouseup', stopCard)
  window.removeEventListener('blur', stopCard)
}

let measureTimer = 0
function measure() {
  if (measureTimer) return
  measureTimer = window.setTimeout(() => {
    measureTimer = 0
    measureNow()
  }, 16)
}

/**
 * 量端口位置。行高固定（`.mcv-row` 24px），所以直接按「容器矩形 + 行序号 × 行高」算：
 * 每次只读 1 个容器矩形 + 1 个行高，再对可见的约 20 行取端口。
 * 以前是每个端口两次 getBoundingClientRect（100+ 行 = 两百多次布局读），滚动必掉帧。
 */
function measureNow() {
  const world = worldRef.value
  if (!world) return
  const worldRect = world.getBoundingClientRect()
  const scale = view.zoom || 1

  const collect = (portSelector, store, horizontal, right) => {
    for (const key of Object.keys(horizontal)) delete horizontal[key]
    for (const key of Object.keys(store)) delete store[key]
    for (const scroller of world.querySelectorAll('.mcv-card-body')) {
      const rows = scroller.children
      if (!rows.length) continue
      const box = scroller.getBoundingClientRect()
      const rowH = rows[0].getBoundingClientRect().height / scale
      if (!rowH) continue
      const bodyTop = (box.top - worldRect.top) / scale
      const card = scroller.closest('.mcv-card').getBoundingClientRect()
      const x = ((right ? card.right : card.left) - worldRect.left) / scale
      const bodyHeight = box.height / scale
      const scrollTop = scroller.scrollTop
      // 只扫可见行（上下各留一行，避免边缘缺线）
      const first = Math.max(0, Math.floor(scrollTop / rowH) - 1)
      const last = Math.min(rows.length - 1, Math.ceil((scrollTop + bodyHeight) / rowH))
      for (let index = first; index <= last; index += 1) {
        const port = rows[index].querySelector(portSelector)
        if (!port) continue
        const raw = port.getAttribute('data-port') || ''
        // 端口键形如 `field:635::md_material::id`，键自身就带 `::`，不能再按冒号分段
        const key = raw.slice(raw.indexOf(':') + 1)
        if (!key) continue
        horizontal[key] = x
        store[key] = bodyTop - scrollTop + index * rowH + rowH / 2
      }
    }
  }
  collect('[data-port^="field:"]', fieldY, fieldX, true)
  collect('[data-port^="attr:"]', attrY, attrX, false)
  const points = new Map()
  const box = world.querySelector('.mcv-union-fields')
  if (box?.firstElementChild) {
    const rect = box.getBoundingClientRect()
    const h = box.firstElementChild.offsetHeight
    if (h > 0) {
      const first = Math.max(0,Math.floor(box.scrollTop/h))
      const last = Math.min(box.children.length,Math.ceil((box.scrollTop+box.clientHeight)/h))
      for (let i=first;i<last;i++) {
        const name = box.children[i].dataset.unionInput
        if (name) points.set(name,{left:(rect.left-worldRect.left)/scale, right:(rect.right-worldRect.left)/scale,
          y:(rect.top-worldRect.top)/scale-box.scrollTop+(i+.5)*h})
      }
    }
  }
  unionPortPositions.value=points
}

let resizeObserver = null
function bindObservers() {
  resizeObserver?.disconnect()
  resizeObserver = new ResizeObserver(() => measure())
  if (canvasRef.value) resizeObserver.observe(canvasRef.value)
  for (const el of worldRef.value?.querySelectorAll('.mcv-card') || []) resizeObserver.observe(el)
}

/* ------------------------------------------------------------------ */
/* 加载                                                                */
/* ------------------------------------------------------------------ */

/**
 * @param {{ keepView?: boolean, dropDrafts?: boolean }} options
 *   keepView：保留平移缩放（刷新/保存后用）
 *   dropDrafts：**保存成功后**重新读库，不再把本地草稿贴回来。
 *     后端 `ontology_repository` 会按类型证据把 `direct` 重写成 `type_cast` 等
 *     （`recommended_simple_mapping_type`），而 `mergeDraftRules` 的指纹带 mode，
 *     于是刚保存成功的草稿会被判定"没落库"贴回来，同一属性被两条规则写 → 假冲突、
 *     「N 项未保存」永远不归零。保存是整批原子成功，成功后草稿必然已落库，直接丢弃。
 */
async function load({ keepView = false, dropDrafts = false } = {}) {
  if (!projectId.value) {
    loadError.value = '地址里没有项目 ID，无法打开建模画布'
    loading.value = false
    return
  }
  loading.value = true
  loadError.value = ''
  try {
    const pendingAttributes = newAttributes.value.slice()
    const data = await loadCanvasDataset(projectId.value, {
      onProgress: (text) => { /* 进度文案直接丢弃，画布只显示一次加载态 */ void text },
    })
    dataset.value = data
    if (!scopePayload.value.loaded) {
      // 首帧不阻塞：范围状态异步补（409 的 scope items 上万条）
      nextTick(() => { refreshScope() })
    }
    if (data.modelingScope && data.modelingScope.loaded) {
      const scope = data.modelingScope
      scopePayload.value = {
        revision: Number(scope.revision || 0),
        scope_hash: String(scope.scopeHash || ''),
        items: Array.isArray(scope.items) ? scope.items : [],
        conflicts: Array.isArray(scope.conflicts) ? scope.conflicts : [],
        conflict_summary: scope.conflictSummary || {},
        can_edit: scope.canEdit !== false,
        loaded: Boolean(scope.loaded),
      }
    }
    if (data.ontologyCreated) {
      message.info('这个项目还没有本体，已自动创建一份空的本体工作副本：直接在画布上「按表名新建对象」就能开始')
    }
    // 待新建属性在重新加载后依然要保留（还没保存的那部分改动不能丢）
    const existingAttributeKeys = new Set()
    for (const cls of data.classes) for (const attribute of cls.attributes) existingAttributeKeys.add(attribute.key)
    newAttributes.value = pendingAttributes.filter(attribute => (
      !existingAttributeKeys.has(attributeKeyOf(attribute.className, attribute.name))
    ))
    const rebuilt = rulesFromDefinitions(data.definitions || [], { identityTargets: identityAttributeKeysOf(data.classes), generatedIdentityTargets: data.generatedIdentityTargets })
    rules.value = keepView && !dropDrafts ? mergeDraftRules(rebuilt) : rebuilt
    if (!activeTableKey.value || !data.tables.some(table => table.key === activeTableKey.value)) {
      activeTableKey.value = data.tables[0]?.key || ''
    }
    if (!samplesTableKey.value) samplesTableKey.value = activeTableKey.value
    const firstDomain = treeDomains.value[0]
    if (firstDomain && !openDomains.value.size) openDomains.value = new Set([firstDomain.key])
    if (objectCard.value) {
      openDomains.value = new Set([...openDomains.value, objectCard.value.domainKey])
      openObjects.value = new Set([...openObjects.value, objectCard.value.className])
    }
    await nextTick()
    bindObservers()
    ensureSamples(activeTableKey.value)
    measureNow()
    if (!keepView) fitView()
  } catch (error) {
    loadError.value = error?.response?.data?.message || error?.message || '读取项目数据失败'
  } finally {
    loading.value = false
  }
}

function mergeDraftRules(rebuilt) {
  // 重新加载后原先的本地草稿（未保存的规则）按 sources 指纹贴回来，
  // 保证「保存」只刷新已落库的部分，不会把用户还没保存的改动冲掉。
  const drafts = rules.value.filter(rule => rule.origin === 'local' || rule.dirty || rule.removed)
  if (!drafts.length) return rebuilt
  const editedIds = new Set(drafts.map(draft => draft.mappingId).filter(Boolean))
  const merged = rebuilt.filter(rule => !editedIds.has(rule.mappingId))
  for (const draft of drafts) {
    if (draft.mappingId) {
      merged.push(draft)
      continue
    }
    if (draft.removed || merged.some(rule => ruleSignature(rule) === ruleSignature(draft))) continue
    merged.push(draft)
  }
  return merged
}

function ruleSignature(rule) {
  const sources = (rule.sources || []).map(source => source.key).sort().join('|')
  const targets = (rule.targets || []).map(target => target.attrKey).sort().join('|')
  return `${rule.mode}::${sources}::${targets}`
}

async function reload() {
  await load({ keepView: true })
}

const canvasAttributeEditor = ref(null)

function openCanvasAttributeObjectSettings(className) {
  const object = dataset.value?.classes.find(row => row.className === className)
  if (object) openObjectSettings(object)
}

async function reloadAfterAttributeWrite() {
  closeInspector()
  await load({ keepView: true, dropDrafts: true })
}

function canChangeCanvasStructure() {
  if (loading.value || saving.value) return false
  if (!dirtyCount.value) return true
  message.info('请先保存或放弃画布上的映射草稿，再修改本体结构')
  return false
}

function openCanvasAttributeEditor(object, attribute = null) {
  if (!canChangeCanvasStructure() || attribute?.pending) return
  const raw = rawClassOf(object.className).attributes?.find(row =>
    (row.attr_key || row.attribute_key || row.name) === attribute?.name)
  canvasAttributeEditor.value?.open(object, attribute, raw)
}

function deleteCanvasAttribute(object, attribute) {
  if (!canChangeCanvasStructure() || attribute.pending || attribute.systemGeneratedIdentity) return
  Modal.confirm({
    title: '确认删除属性',
    content: `确定删除「${object.alias || object.className}」的属性「${attribute.alias || attribute.name}」吗？删除后相关映射与规则需要重新复核。`,
    okText: '删除',
    okType: 'danger',
    cancelText: '取消',
    async onOk() {
      if (!canChangeCanvasStructure()) return
      await api.ontology.deleteAttribute(projectId.value, dataset.value.ontologyId, object.className, attribute.name)
      if (focusAttrKey.value === attribute.key) focusAttrKey.value = ''
      await reloadAfterAttributeWrite()
      message.success('属性已删除')
    },
  })
}

/** 放弃本次所有未保存改动：重新从后端读一遍，本地草稿与待建属性全部作废。 */
async function discardDrafts() {
  Modal.confirm({
    title: '放弃未保存的改动？',
    content: `${dirtyCount.value} 项改动会被丢弃，回到上次保存的状态。`,
    okText: '放弃',
    okType: 'danger',
    cancelText: '继续编辑',
    onOk: async () => {
      rules.value = rulesFromDefinitions(dataset.value?.definitions || [], { identityTargets: identityAttributeKeysOf(dataset.value?.classes), generatedIdentityTargets: dataset.value?.generatedIdentityTargets })
      newAttributes.value = []
      pendingIdentityEdits.value = {}
      pendingRelationshipEdits.value = {}
      loadedRemapping.value = null
      closeInspector()
      await load({ keepView: false })
    },
  })
}

/* ------------------------------------------------------------------ */
/* 样本                                                                */
/* ------------------------------------------------------------------ */

async function ensureSamples(tableKey) {
  const table = dataset.value?.tables.find(item => item.key === tableKey)
  if (!table) return
  if (samplesState[tableKey]?.loaded || samplesState[tableKey]?.loading) return
  samplesState[tableKey] = { columns: [], rows: [], loading: true, loaded: false }
  try {
    const sample = await fetchTableSamples(table, projectId.value)
    samplesState[tableKey] = { ...sample, loading: false, loaded: true }
  } catch (error) {
    samplesState[tableKey] = { columns: [], rows: [], loading: false, loaded: true }
  }
  await nextTick()
  measure()
}

function openSamples(tableKey) {
  samplesOpen.value = true
  samplesTableKey.value = tableKey || activeTableKey.value
  ensureSamples(samplesTableKey.value)
}

function focusFieldByName(fieldName) {
  const table = samplesTable.value
  const field = table?.fields.find(item => item.name === fieldName)
  if (!field) return
  if (table.key !== activeTableKey.value) selectTable(table.key)
  focusFieldKey.value = field.key
  openInspector('field')
}

/* ------------------------------------------------------------------ */
/* 多选：批量接入 / 批量断开 / 批量忽略                                  */
/* ------------------------------------------------------------------ */

const selectionMode = ref(false)
const selectedFields = ref(new Set())
const selectedAttrs = ref(new Set())

const selectionSize = computed(() => selectedFields.value.size + selectedAttrs.value.size)
const selectedFieldList = computed(() => Array.from(selectedFields.value)
  .map(key => fieldIndex.value.get(key)?.field)
  .filter(Boolean))

function toggleSelectionMode() {
  selectionMode.value = !selectionMode.value
  if (!selectionMode.value) clearSelection()
}

function clearSelection() {
  selectedFields.value = new Set()
  selectedAttrs.value = new Set()
}

/** 字段和属性不同时选：混在一起「接到同名属性」就没有主语了 */
function toggleFieldSelected(field) {
  const next = new Set(selectedFields.value)
  if (next.has(field.key)) next.delete(field.key)
  else next.add(field.key)
  selectedFields.value = next
  if (next.size && selectedAttrs.value.size) selectedAttrs.value = new Set()
}

function toggleAttrSelected(attrKey) {
  const next = new Set(selectedAttrs.value)
  if (next.has(attrKey)) next.delete(attrKey)
  else next.add(attrKey)
  selectedAttrs.value = next
  if (next.size && selectedFields.value.size) selectedFields.value = new Set()
}

/** 全选当前列表里未映射的字段（筛选后只选筛出来的那批） */
function selectUnmappedFields() {
  const keys = visibleFields.value
    .filter(field => fieldStatusOf(field.key) === 'un')
    .map(field => field.key)
  selectedAttrs.value = new Set()
  selectedFields.value = new Set(keys)
  if (!keys.length) message.info('当前列表里没有未映射的字段')
}

function selectUnmappedAttributes() {
  const keys = visibleAttributes.value
    .filter(attribute => attributeStatusOf(attribute.key) === 'un')
    .map(attribute => attribute.key)
  selectedFields.value = new Set()
  selectedAttrs.value = new Set(keys)
  if (!keys.length) message.info('当前列表里没有无来源的属性')
}

/**
 * 批量映射：把选中的字段当成一张「小表」交给整表映射的同一套计划函数，
 * 不另写匹配逻辑（`createMissing` 就是菜单里「整表映射（缺的属性自动新建）」那一条）。
 */
function bulkMatchSelected(createMissing) {
  const cls = objectCard.value
  if (!cls) {
    message.warning('先给这张表确定目标对象')
    return
  }
  const fields = selectedFieldList.value
  if (!fields.length) return
  const plan = planWholeTableMapping({
    table: { ...activeTable.value, fields },
    className: cls.className,
    classAlias: cls.alias,
    attributes: cls.attributes,
    index: ruleIndex.value,
    options: { createMissing },
  })
  if (!plan.rules.length) {
    const mapped = fields.filter(field => (ruleIndex.value.byField.get(field.key) || [])
      .some(rule => !rule.removed && rule.mode !== 'field_ignore')).length
    if (mapped === fields.length) message.info(`选中的 ${fields.length} 个字段都已经映射过；要改目标就点连线改，或先「断开映射」`)
    else message.info(createMissing ? '选中的字段都已经映射过了' : '选中的字段里没有能按名称对上的属性，可试「新建属性并接」')
    return
  }
  applyWholeTablePlan(plan, cls.alias || cls.className)
}

/** 批量忽略：逐字段走 `markFieldIgnored`，和单个「忽略」完全同一条路 */
function bulkIgnoreSelected() {
  const fields = selectedFieldList.value
  if (!fields.length) return
  Modal.confirm({
    title: `把选中的 ${fields.length} 个字段标记为忽略？`,
    content: '忽略后这些字段按「已忽略」统计（灰色），不再是未映射；点右上角「保存」才写库，之后仍可重新映射。',
    okText: `忽略 ${fields.length} 个`,
    cancelText: '取消',
    onOk: () => {
      for (const field of fields) markFieldIgnored(field.key)
      clearSelection()
      closeInspector()
      nextTick(measure)
      message.success(`已忽略 ${fields.length} 个字段`)
    },
  })
}

/** 批量断开：和单个「断开」同语义——已落库的写成忽略，本地草稿直接作废 */
function bulkDisconnectSelected() {
  const keys = Array.from(selectedFields.value)
  if (!keys.length) return
  const dropped = rules.value.filter(rule => (
    !rule.removed
    && rule.mode !== 'field_ignore'
    && rule.sources?.some(source => keys.includes(source.key))
  ))
  if (!dropped.length) {
    message.info('选中的字段还没有映射')
    return
  }
  const saved = dropped.some(rule => rule.mappingId)
  Modal.confirm({
    title: `断开 ${keys.length} 个字段的映射？`,
    content: saved
      ? `其中 ${dropped.filter(rule => rule.mappingId).length} 条已保存。点击画布「保存」后解除这些映射，字段可重新映射。`
      : '这些映射还没保存过，断开就直接作废，不会写库。',
    okText: '断开',
    okType: 'danger',
    cancelText: '取消',
    onOk: () => {
      for (const rule of dropped) rule.removed = true
      clearSelection()
      closeInspector()
      nextTick(measure)
      message.success(`已断开 ${dropped.length} 条映射`)
    },
  })
}

/** 属性侧批量断开：走的是同一条「把来源规则标 removed」的路 */
function bulkDisconnectAttributes() {
  const keys = Array.from(selectedAttrs.value)
  if (!keys.length) return
  const dropped = rules.value.filter(rule => (
    !rule.removed
    && rule.mode !== 'field_ignore'
    && rule.targets?.some(target => keys.includes(target.attrKey))
  ))
  if (!dropped.length) {
    message.info('选中的属性还没有来源')
    return
  }
  const fieldNames = dropped.map(rule => rule.sources?.map(source => source.fieldName).join('+')).filter(Boolean)
  Modal.confirm({
    title: `断开 ${keys.length} 个属性的来源？`,
    content: `会断开 ${dropped.length} 条映射${fieldNames.length ? `（${fieldNames.slice(0, 4).join('、')}${fieldNames.length > 4 ? ' 等' : ''}）` : ''}。断开等于把这些来源字段标记为「忽略」；保存后生效。`,
    okText: '断开',
    okType: 'danger',
    cancelText: '取消',
    onOk: () => {
      for (const rule of dropped) rule.removed = true
      clearSelection()
      closeInspector()
      nextTick(measure)
      message.success(`已断开 ${dropped.length} 条映射`)
    },
  })
}

/* ------------------------------------------------------------------ */
/* 交互：表切换 / 缩放 / 平移                                           */
/* ------------------------------------------------------------------ */

/** 左侧树的收起状态：数据来源默认展开（关闭的记在 closed 里），表默认收起（展开的记在 open 里） */
const closedQueueSources = ref(new Set())
const openQueueTables = ref(new Set())

function isQueueSourceOpen(key) {
  return !closedQueueSources.value.has(key)
}

const allSourcesCollapsed = computed(() => (
  queueGroups.value.length > 0 && queueGroups.value.every(group => closedQueueSources.value.has(group.key))
))

/** 多数据来源时一键收干净，只留分组头，方便在源之间跳 */
function toggleAllSources() {
  closedQueueSources.value = allSourcesCollapsed.value
    ? new Set()
    : new Set(queueGroups.value.map(group => group.key))
}

function toggleQueueSource(key) {
  const next = new Set(closedQueueSources.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  closedQueueSources.value = next
}

function isQueueTableOpen(key) {
  return openQueueTables.value.has(key)
}

function toggleQueueTable(key) {
  const next = new Set(openQueueTables.value)
  if (next.has(key)) next.delete(key)
  else {
    next.add(key)
    // 展开时才去取这张表的样例：结构提示从「按字段名猜」升级成「照样本判」，样例面板也顺带就绪
    ensureSamples(key)
  }
  openQueueTables.value = next
}

/** 点左侧树里的字段：切到那张表并把字段浮框打开，和点画布上的字段一致 */
function focusQueueField(table, field, options = {}) {
  enterCanvasMode()
  if (activeTableKey.value !== table.key) selectTable(table.key)
  nextTick(() => {
    // 刚从投影切过来时画布才显示，行坐标得重新量一次，否则浮框会贴错行
    measureNow()
    focusFieldKey.value = field.key
    const candidates = ruleIndex.value.byField.get(field.key) || []
    const rule = candidates.find(item => item.id === options.ruleId && !item.removed)
      || preferredInspectorRule(candidates, context.value)
    focusRuleId.value = rule?.id || ''
    focusAttrKey.value = rule?.targets?.[0]?.attrKey || ''
    openFieldInspector({ autoMode: Boolean(options.autoMode) })
  })
}

/**
 * 左栏字段行上的「解析」：切到这张表 → 打开该字段浮框 → 直接展开处理节点菜单。
 * 走的是同一条 `focusQueueField`，只是多带一个 autoMode，不另开编辑入口。
 */
function parseQueueField(table, field) {
  focusQueueField(table, field, { autoMode: true })
}

/**
 * 顶栏「冲突 N / 已忽略 N」是**全局**口径（所有表求和），而工具栏「修复冲突」只在当前表
 * 有冲突时出现。用户看到顶栏有数字却找不到入口，所以这里让统计数字可点：跳到第一张有该类
 * 字段的表，冲突时顺手把字段筛选切到「冲突」。
 */
function focusFirstConflictTable() {
  if (!overallStats.value.cf) return
  focusFirstTableWith('cf')
  fieldSearch.value = ''
  const table = activeTable.value
  const field = table?.fields.find(item => fieldStatusOf(item.key) === 'cf')
  if (field) focusQueueField(table, field)
}

function focusFirstTableWith(status) {
  const tables = dataset.value?.tables || []
  const hit = tables.find(table => tableStats(table, ruleIndex.value, context.value)[status] > 0)
  if (!hit) return
  selectTable(hit.key)
  if (status === 'cf') fieldStatusFilter.value = 'cf'
  else fieldStatusFilter.value = ''
  if (status === 'ig') message.info('这张表有已忽略字段（灰色）；点字段可重新映射，或用「多选 → 忽略」继续批量处理')
}

/**
 * 点左栏表行的冲突图标：进血缘 + 选中这张表 + 只留冲突字段 + 打开第一个冲突字段的浮框。
 * 冲突数字从"只能看的红字"变成入口——比旁边再挤一个「映射」按钮有用得多。
 */
function focusTableConflict(table) {
  openTableInCanvas(table.key)
  fieldStatusFilter.value = 'cf'
  nextTick(() => {
    const field = activeTable.value?.fields.find(item => fieldStatusOf(item.key) === 'cf')
    if (field) focusQueueField(table, field)
  })
}

function selectTable(tableKey) {
  if (viewMode.value === 'table') mappingFocus.value = 'table'
  activeTableKey.value = tableKey
  // 每张表记住自己上次切到的对象；没切过的表回到自动判定的主对象
  objectOverrideKey.value = objectOverrideByTable[tableKey] || ''
  // 选中的表所在的源分组要展开，别让它藏在收起的分组里
  const table = dataset.value?.tables.find(item => item.key === tableKey)
  if (table && closedQueueSources.value.has(String(table.datasourceId))) {
    const next = new Set(closedQueueSources.value)
    next.delete(String(table.datasourceId))
    closedQueueSources.value = next
  }
  focusFieldKey.value = ''
  focusRuleId.value = ''
  focusAttrKey.value = ''
  pickMode.value = ''
  clearSelection()
  closeInspector()
  samplesTableKey.value = tableKey
  ensureSamples(tableKey)
  nextTick(() => {
    measureNow()
    fitView()
    const cls = objectCard.value
    if (cls) {
      // 右树只自动展开「当前表对应的对象」，把上一次自动展开的收起来：
      // 不这样做的话，逐表看下去 openObjects 只增不减，右树属性行会越堆越多
      // （409 实测连切 9 张表从 21 行涨到 573 行，DOM 越大每次渲染越慢）。
      // 用户手动展开的对象不在 autoOpenObjectKey 里，不会被收起。
      const prevAuto = autoOpenObjectKey.value
      if (prevAuto && prevAuto !== cls.className) {
        const next = new Set(openObjects.value)
        next.delete(prevAuto)
        openObjects.value = next
      }
      autoOpenObjectKey.value = cls.className
      openObjects.value = new Set([...openObjects.value, cls.className])
      openDomains.value = new Set([...openDomains.value, cls.domainKey])
    }
  })
}

async function fitView() {
  // 等卡片及根据端口定位的处理节点渲染后，再用实际内容取景。
  await nextTick()
  const canvas = canvasRef.value
  const world = worldRef.value
  if (!canvas?.clientWidth || !canvas.clientHeight || !world) return
  measureNow()
  await nextTick()
  if (worldRef.value !== world) return
  const cards = [...world.querySelectorAll('.mcv-card, .mcv-op, .mcv-related')]
  if (!cards.length) return

  const worldRect = world.getBoundingClientRect()
  const boxes = cards.map(card => card.getBoundingClientRect())
  const left = (Math.min(...boxes.map(box => box.left)) - worldRect.left) / view.zoom
  const right = (Math.max(...boxes.map(box => box.right)) - worldRect.left) / view.zoom
  const top = (Math.min(...boxes.map(box => box.top)) - worldRect.top) / view.zoom
  const bottom = (Math.max(...boxes.map(box => box.bottom)) - worldRect.top) / view.zoom
  const horizontalPadding = 16
  const canvasRect = canvas.getBoundingClientRect()
  const toolbar = canvas.querySelector('.mcv-tools')?.getBoundingClientRect()
  const legend = canvas.querySelector('.mcv-legend')?.getBoundingClientRect()
  // 窄画布的工具栏与图例会换行，适配时按实际高度留出空间。
  const topPadding = Math.max(GEO.top, toolbar ? toolbar.bottom - canvasRect.top + 12 : 0)
  const bottomPadding = Math.max(44, legend ? canvasRect.bottom - legend.top + 12 : 0)
  const width = right - left
  const height = bottom - top
  const zoom = Math.max(0.4, Math.min(1,
    (canvas.clientWidth - 2 * horizontalPadding) / width,
    (canvas.clientHeight - topPadding - bottomPadding) / height,
  ))
  view.zoom = zoom
  view.x = Math.max(horizontalPadding, (canvas.clientWidth - width * zoom) / 2) - left * zoom
  view.y = topPadding - top * zoom
  canvasFitted = true
  // 点击或键盘聚焦卡片按钮时，浏览器可能滚动 overflow:hidden 的视口。
  canvas.scrollTo(0, 0)
  nextTick(measure)
}

function zoomBy(factor) {
  const canvas = canvasRef.value
  if (!canvas) return
  zoomAt(factor, canvas.clientWidth / 2, canvas.clientHeight / 2)
}

function zoomAt(factor, cx, cy) {
  const next = Math.max(0.4, Math.min(1.6, view.zoom * factor))
  view.x = cx - (cx - view.x) * next / view.zoom
  view.y = cy - (cy - view.y) * next / view.zoom
  view.zoom = next
  nextTick(measure)
}

function onWheel(event) {
  if (event.ctrlKey || event.metaKey) {
    event.preventDefault()
    const rect = canvasRef.value.getBoundingClientRect()
    zoomAt(event.deltaY < 0 ? 1.1 : 1 / 1.1, event.clientX - rect.left, event.clientY - rect.top)
    return
  }
  // 字段或属性列表沿用浏览器滚动，卡头和卡底的滚轮也交给同一列表。
  const card = event.target.closest('.mcv-card')
  if (card) {
    if (event.target.closest('[data-card-scroll]')) return
    event.preventDefault()
    const scroller = card.querySelector('[data-card-scroll]')
    if (scroller) {
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? scroller.clientHeight : 1
      scroller.scrollTop += event.deltaY * unit
    }
    return
  }
  event.preventDefault()
  view.x -= event.deltaX
  view.y -= event.deltaY
  nextTick(measure)
}

function onCanvasMouseDown(event) {
  if (event.button !== 0) return
  if (event.target.closest('.mcv-card, .mcv-op, .mcv-related, .mcv-tools, .mcv-legend, .mcv-zoom, .mcv-ctx, .mcv-pickbar, .mcv-tip, .mcv-selbar')) return
  panState.active = true
  panState.moved = false
  panState.startX = event.clientX
  panState.startY = event.clientY
  panState.originX = view.x
  panState.originY = view.y
  window.addEventListener('mousemove', onPanMove)
  window.addEventListener('mouseup', onPanEnd)
}

function onPanMove(event) {
  if (!panState.active) return
  const dx = event.clientX - panState.startX
  const dy = event.clientY - panState.startY
  if (Math.abs(dx) + Math.abs(dy) > 3) panState.moved = true
  view.x = panState.originX + dx
  view.y = panState.originY + dy
  measure()
}

function onPanEnd() {
  if (panState.active && !panState.moved) {
    closeInspector()
    focusFieldKey.value = ''
    focusRuleId.value = ''
    focusAttrKey.value = ''
  }
  panState.active = false
  window.removeEventListener('mousemove', onPanMove)
  window.removeEventListener('mouseup', onPanEnd)
}

/* ------------------------------------------------------------------ */
/* 交互：拖线                                                          */
/* ------------------------------------------------------------------ */

function startWire(field, event) {
  if (event.button !== 0) return
  event.preventDefault()
  // 拖线时先收浮框：浮框会盖住字段圆点所在的边，挡住就不方便从别的字段起拖
  closeInspector()
  const port = event.currentTarget.getBoundingClientRect()
  const world = worldRef.value.getBoundingClientRect()
  const x = (port.left + port.width / 2 - world.left) / view.zoom
  const y = (port.top + port.height / 2 - world.top) / view.zoom
  wire.value = { x, fieldKey: field.key, field, y: typeof y === 'number' ? y : 0, startX: event.clientX, startY: event.clientY, moved: false }
  window.addEventListener('mousemove', onWireMove)
  window.addEventListener('mouseup', onWireEnd)
}

function onWireMove(event) {
  const current = wire.value
  if (!current) return
  if (Math.abs(event.clientX - current.startX) + Math.abs(event.clientY - current.startY) > 4) current.moved = true
  if (!current.moved) return
  const rect = canvasRef.value.getBoundingClientRect()
  const x2 = (event.clientX - rect.left - view.x) / view.zoom
  const y2 = (event.clientY - rect.top - view.y) / view.zoom
  wireGhostPath.value = curve(current.x, current.y, x2, y2)
  const element = document.elementFromPoint(event.clientX, event.clientY)
  const row = element?.closest('[data-attr-key], [data-attr-new], [data-union-new], [data-union-input]')
  if (row?.hasAttribute('data-union-new')) { dropAttrKey.value='union:new'; return }
  dropAttrKey.value = row ? (row.getAttribute('data-attr-key') || 'new:' + row.getAttribute('data-attr-new')) : ''
}

function onWireEnd(event) {
  const current = wire.value
  window.removeEventListener('mousemove', onWireMove)
  window.removeEventListener('mouseup', onWireEnd)
  wire.value = null
  wireGhostPath.value = ''
  const row = document.elementFromPoint(event.clientX, event.clientY)?.closest('[data-attr-key], [data-attr-new], [data-union-new], [data-union-input]')
  const attrKey = row?.getAttribute('data-attr-key') || ''
  const isNew = row?.hasAttribute('data-attr-new')
  dropAttrKey.value = ''
  if (!current?.moved) return
  if (unionSaving.value && (current.field.unionColumn || row?.hasAttribute('data-union-input'))) { message.info('正在保存，请稍后再连接'); return }
  if (row?.hasAttribute('data-union-input')) {
    const branch = savedUnion.value.sources.indexOf(current.field.tableKey)
    if (branch < 0 || current.field.unionColumn) return
    const col = savedUnion.value.columns.find(c => c.name === row.dataset.unionInput)
    if (savedUnion.value.kind === 'join' && col.projection.table !== current.field.tableKey) {
      message.info('请连接到这张来源表的输出列，可在「配置连接」中添加字段'); return
    }
    connectComposition({name:col.name, branch, from:current.field.name, to:col.name, type:col.type}, current.field.type)
    return
  }
  if (row?.hasAttribute('data-union-new')) {
    if (!current.field.unionColumn) startUnionColumn(current.field)
    return
  }
  if ((isNew || attrKey) && savedUnion.value) {
    const attr = attributesOfCanvasObject(objectCard.value).find(item => item.key === attrKey)
    const sameTarget = isNew ? row.getAttribute('data-attr-new') === savedUnion.value.target : attr?.className === savedUnion.value.target
    if (sameTarget && current.field.unionColumn) {
      if (!isNew && (!attr || !writableAttribute(attr))) { message.info('请连接业务属性'); return }
      if (isNew && !writableAttribute(current.field)) { message.info('请先新建业务属性，再连接此字段'); return }
      const target = isNew ? createAttributeForClass(savedUnion.value.target, current.field, false) : attr
      connectComposition({name:current.field.name, branch:-1, from:current.field.name, to:target.name, type:target.type}, current.field.type)
      return
    }
  }
  if (current.field.unionColumn) return
  if (isNew) {
    createAttributeForField(current.field, row.getAttribute('data-attr-new'))
    return
  }
  if (attrKey) mapFieldToAttribute(current.field.key, attrKey)
}

/* ------------------------------------------------------------------ */
/* 交互：选中与检查器                                                   */
/* ------------------------------------------------------------------ */

function openFieldInspector(options = {}) {
  inspector.kind = 'field'
  inspector.autoMode = Boolean(options.autoMode)
  inspector.open = true
}

/* ------------------------------------------------------------------ */
/* AI 处理建议：复用现有 field_modeling_advice（生成 → 轮询 → 采纳）    */
/* ------------------------------------------------------------------ */

/** 后端只给粗粒度建议，落成画布上的映射方式要再过一层 */
const ADVICE_MODE = {
  keep_direct: 'direct',
  transform: 'type_cast',
  split: 'split',
  merge: 'merge',
  discard: 'field_ignore',
}

const fieldAdvice = reactive({ status: 'idle', loading: false, data: null, error: '', timer: 0, key: '' })

function adviceLocatorOf(field) {
  const table = activeTable.value
  if (!field || !table || !table.datasourceId) return null
  return {
    project_id: projectId.value,
    datasource_id: table.datasourceId,
    schema_name: table.schemaName || null,
    table_name: table.tableName,
    field_name: field.name,
  }
}

function stopAdvicePolling() {
  if (fieldAdvice.timer) {
    window.clearTimeout(fieldAdvice.timer)
    fieldAdvice.timer = 0
  }
}

function resetFieldAdvice() {
  stopAdvicePolling()
  fieldAdvice.status = 'idle'
  fieldAdvice.loading = false
  fieldAdvice.data = null
  fieldAdvice.error = ''
  fieldAdvice.key = ''
}

/** 生成（或读缓存）一条字段处理建议；后台异步，拿到的可能是 generating，继续轮询 */
async function requestFieldAdvice({ force = false } = {}) {
  const field = focusField.value
  const locator = adviceLocatorOf(field)
  if (!locator) {
    message.warning('这张表没有可用的数据来源连接，取不到字段样本')
    return
  }
  const key = `${locator.datasource_id}::${locator.table_name}::${locator.field_name}`
  if (fieldAdvice.loading && fieldAdvice.key === key) return
  stopAdvicePolling()
  fieldAdvice.key = key
  fieldAdvice.loading = true
  fieldAdvice.error = ''
  fieldAdvice.status = 'generating'
  let attempts = 0
  const poll = async () => {
    if (fieldAdvice.key !== key) return
    try {
      const response = await api.aiQuickTasks.getFieldModelingAdvice(locator)
      const data = unwrapAdvice(response)
      if (fieldAdvice.key !== key) return
      const status = String(data?.status || '').toLowerCase()
      if (status === 'generating' || status === 'pending' || status === 'queued') {
        attempts += 1
        if (attempts > 40) {
          fieldAdvice.loading = false
          fieldAdvice.error = '生成超时，可稍后重试'
          return
        }
        fieldAdvice.timer = window.setTimeout(poll, 1500)
        return
      }
      fieldAdvice.loading = false
      fieldAdvice.status = status || 'completed'
      fieldAdvice.data = data
      if (status === 'failed') fieldAdvice.error = data?.error_message || '生成失败'
    } catch (error) {
      if (fieldAdvice.key !== key) return
      fieldAdvice.loading = false
      fieldAdvice.error = error?.response?.data?.message || error?.message || '生成失败'
    }
  }
  try {
    const response = await api.aiQuickTasks.generateFieldModelingAdvice({ ...locator, force })
    const data = unwrapAdvice(response)
    if (fieldAdvice.key !== key) return
    const status = String(data?.status || '').toLowerCase()
    if (status && status !== 'generating' && status !== 'pending' && status !== 'queued') {
      fieldAdvice.loading = false
      fieldAdvice.status = status
      fieldAdvice.data = data
      return
    }
    fieldAdvice.timer = window.setTimeout(poll, 1200)
  } catch (error) {
    if (fieldAdvice.key !== key) return
    fieldAdvice.loading = false
    fieldAdvice.error = error?.response?.data?.message || error?.message || '生成失败'
  }
}

function unwrapAdvice(response) {
  return response?.data?.data || response?.data || response || null
}

/** 采纳：只改本地草稿，仍然要点「保存」才落库 */
function applyFieldAdvice() {
  const advice = fieldAdvice.data?.advice || {}
  const recommendation = String(advice.recommendation || '')
  const rule = focusRule.value
  if (recommendation === 'needs_review') {
    message.info('AI 建议是「需要人工确认」，先按上面的理由核一遍再决定')
    return
  }
  if (!rule) {
    message.info('先把字段映射到一个属性，再按建议改处理方式')
    return
  }
  if (recommendation === 'llm_structuring') {
    const outputField = (advice.llm_structuring?.output_fields || [])[0] || {}
    const target = rule.targets?.[0] || {}
    setRuleMode(rule, 'llm_structuring')
    setRuleParam(rule, 'llm', {
      // 契约只允许 1 个输出字段 = 当前目标属性，所以指令就用"抽这一个"的口径；
      // AI 的 summary（常常一次列好几个字段）留给"为什么适合结构化"。
      instruction: String(outputField.description || '').trim()
        || `从「${rule.sources?.[0]?.fieldName || '文本'}」中抽取「${target.attributeAlias || target.attributeName || '目标属性'}」`,
      guidance: String(outputField.description || '').trim(),
      label: String(target.attributeAlias || target.attributeName || outputField.display_name || '').trim(),
      field_type: String(outputField.data_type || 'string'),
      eligibility_reason: [advice.summary, ...(advice.reasons || [])].filter(Boolean).join('；'),
      rejected_alternatives: (advice.risks || []).join('\n'),
      sample_evidence: (focusFieldSamples.value || []).filter(Boolean).slice(0, 3),
    })
    message.success('已按建议配成「文本结构化」，检查抽取指令后保存')
    return
  }
  const mode = ADVICE_MODE[recommendation]
  if (!mode) {
    message.info('这条建议没有对应的映射方式，按理由手工选一个即可')
    return
  }
  if (mode === 'split' && (rule.targets || []).length < 2) {
    enterPickMode('split', '建议拆分：再点一个属性凑够两个目标，就会切成拆分（点「结束」回到编辑）')
    return
  }
  if (mode === 'merge' && (rule.sources || []).length < 2) {
    enterPickMode('merge', '建议合并：点左侧其它字段加入这一组（点「结束」回到编辑）')
    return
  }
  setRuleMode(rule, mode)
  message.success('已按建议改成对应方式，确认参数后保存')
}

/** 点本体属性：浮框往左展开，锚在这一行；顺手把这条属性对应的规则/来源字段带上 */
function openAttributeInspector(attrKey) {
  if (attrKey) focusAttrKey.value = attrKey
  const rule = preferredInspectorRule(ruleIndex.value.byAttribute.get(attrKey), context.value)
  if (rule) {
    focusRuleId.value = rule.id
    focusFieldKey.value = rule.sources?.[0]?.key || ''
  } else {
    focusRuleId.value = ''
    focusFieldKey.value = ''
  }
  inspector.kind = 'attr'
  inspector.open = true
}

/** 兼容老调用：'field' 打开字段浮框，其余按当前规则的目标属性打开属性浮框 */
function openInspector(kind) {
  if (kind === 'field') return openFieldInspector()
  const attrKey = focusRule.value?.targets?.[0]?.attrKey || focusAttrKey.value
  if (attrKey) {
    focusAttrKey.value = attrKey
    inspector.kind = 'attr'
    inspector.open = true
    return
  }
  inspector.open = false
}

function closeInspector() {
  inspector.open = false
  stopAdvicePolling()
}

/**
 * 进入「挑选属性/字段」状态：**先把浮框收起来**。
 * 浮框会压住对象卡属性行/源表卡字段行；挑选态的下一步恰恰是点属性行（拆分第二目标）
 * 或点左侧字段（合并来源）。收浮框由底部 pickbar 接管提示，「结束」后回到编辑。
 * （注意：这个函数曾被并发编辑误删，只留下调用点 → 点「＋」会 ReferenceError，已补回。）
 */
function enterPickMode(mode, hint = '') {
  pickMode.value = mode
  closeInspector()
  if (hint) message.info(hint)
  nextTick(measure)
}

/** 多选模式或按住 Shift/Ctrl 时，点字段 = 勾选；否则还是打开字段浮框 */
function wantsSelection(event) {
  return selectionMode.value || Boolean(event?.shiftKey || event?.ctrlKey || event?.metaKey)
}

function onFieldClick(field, event) {
  if (pickMode.value === 'merge' && focusRule.value) {
    const exists = focusRule.value.sources.some(source => source.key === field.key)
    if (!exists) {
      focusRule.value.sources.push(sourceRefOf(field))
      focusRule.value.dirty = true
      message.success(`已把 ${field.name} 加入合并`)
    }
    return
  }
  if (wantsSelection(event)) {
    if (!selectionMode.value) selectionMode.value = true
    toggleFieldSelected(field)
    return
  }
  focusFieldKey.value = field.key
  focusRuleId.value = ''
  openInspector('field')
}

function onAttributeClick(attrRow, event) {
  const attrKey = attrRow.key
  if (attrRow.systemGeneratedIdentity) {
    message.info('唯一标识由系统按对象身份规则自动生成，无需连接源字段')
    return
  }

  if (pickMode.value === 'split' && focusRule.value) {
    const exists = focusRule.value.targets.some(target => target.attrKey === attrKey)
    if (exists) focusRule.value.targets = focusRule.value.targets.filter(target => target.attrKey !== attrKey)
    else focusRule.value.targets.push(targetFromAttribute(attrKey))
    focusRule.value.dirty = true
    return
  }

  if (pickMode.value === 'merge' && focusRule.value) {
    const ruleForThisAttr = (ruleIndex.value.byAttribute.get(attrKey) || []).find(rule => !rule.removed && rule.mode !== 'field_ignore')
    if (ruleForThisAttr) {
      pickMode.value = ''
      focusRuleId.value = ruleForThisAttr.id
      focusFieldKey.value = ruleForThisAttr.sources?.[0]?.key || ''
      openInspector('rule')
      return
    }
  }

  if (wantsSelection(event)) {
    if (!selectionMode.value) selectionMode.value = true
    toggleAttrSelected(attrKey)
    return
  }

  const myRule = focusFieldKey.value
    ? (ruleIndex.value.byField.get(focusFieldKey.value) || []).find(rule => !rule.removed && rule.targets.some(target => target.attrKey === attrKey))
    : null
  if (focusFieldKey.value && !myRule) {
    // 这个属性已经有别的来源：先打开它的浮框看，不要把当前字段硬接上去
    const occupied = (ruleIndex.value.byAttribute.get(attrKey) || []).some(rule => !rule.removed && rule.mode !== 'field_ignore')
    if (occupied) {
      openAttributeInspector(attrKey)
      return
    }
    mapFieldToAttribute(focusFieldKey.value, attrKey)
    return
  }

  focusAttrKey.value = attrKey
  const rule = (ruleIndex.value.byAttribute.get(attrKey) || []).find(item => !item.removed && item.mode !== 'field_ignore')
  if (rule) {
    focusRuleId.value = rule.id
    focusFieldKey.value = rule.sources?.[0]?.key || ''
    openInspector('rule')
    return
  }
  const attribute = attributeIndex.value.get(attrKey)
  message.info(`「${attribute?.alias || attribute?.name || '该属性'}」还没有来源字段：把左侧字段圆点拖到它上面，或点字段后在检查器里选择`)
}

function selectRule(rule) {
  focusRuleId.value = rule.id
  focusFieldKey.value = rule.sources?.[0]?.key || ''
  openInspector('rule')
}

function selectRuleById(ruleId) {
  const rule = rules.value.find(item => item.id === ruleId)
  if (rule) selectRule(rule)
}

function onEscape() {
  if (pickMode.value) {
    cancelPick()
    return
  }
  if (selectionSize.value) {
    clearSelection()
    return
  }
  if (selectionMode.value) {
    toggleSelectionMode()
    return
  }
  closeInspector()
}

function cancelPick() {
  pickMode.value = ''
}

/* ------------------------------------------------------------------ */
/* 映射动作                                                            */
/* ------------------------------------------------------------------ */

function targetFromAttribute(attrKey) {
  const attribute = attributeIndex.value.get(attrKey)
  return {
    attrKey,
    className: attribute?.className || objectCard.value?.className || '',
    attributeName: attribute?.name || attrKey.split('::')[1] || '',
    classAlias: attribute?.classAlias || '',
    attributeAlias: attribute?.alias || '',
  }
}

function mapFieldToAttribute(fieldKey, attrKey) {
  const entry = fieldIndex.value.get(fieldKey)
  const attribute = attributeIndex.value.get(attrKey)
  if (!entry || !attribute) return
  if (attribute.systemGeneratedIdentity) {
    message.warning('系统标识由对象身份规则生成，不能手工接线')
    return
  }
  const target = targetFromAttribute(attrKey)

  /**
   * 派生属性（「＋ 派生」建的 compute/reference_enrich 规则，初始没有来源字段）：
   * 后端 MappingDefinition.source 必填，把拖过来的字段当作它的来源字段（表达式里用 {source}）。
   * 不这样做的话，派生规则会被构建器塞一个 datasource_id=0 的占位 source → 整批 422。
   */
  const derivedRule = (ruleIndex.value.byAttribute.get(attrKey) || []).find(rule => (
    !rule.removed
    && rule.mode !== 'field_ignore'
    && !(rule.sources || []).length
    && ['compute', 'reference_enrich', 'expression'].includes(rule.mode)
  ))
  if (derivedRule) {
    derivedRule.sources = [sourceRefOf(entry.field)]
    derivedRule.dirty = true
    focusRuleId.value = derivedRule.id
    focusFieldKey.value = ''
    // startWire 拖线时会把浮框收掉，这里把派生规则的浮框重新打开，方便直接填表达式
    openInspector('rule')
    nextTick(measure)
    message.success(`已把 ${entry.field.name} 设为「${attribute.alias || attribute.name}」的来源字段；表达式里用 {source} 引用它`)
    return
  }

  // 同一对象内继续复用原规则；接到另一个对象时不能搬走已有连线。
  const candidates = (ruleIndex.value.byField.get(fieldKey) || []).filter(rule =>
    !rule.removed && rule.mode !== 'field_ignore' && rule.mode !== 'identity'
    && rule.sources?.length === 1 && rule.targets?.length === 1
    && rule.targets[0].className === target.className)
  const draftWithoutTarget = focusRule.value
  const existing = (draftWithoutTarget && !draftWithoutTarget.removed
    && !['identity', 'field_ignore'].includes(draftWithoutTarget.mode)
    && !draftWithoutTarget.targets.length && draftWithoutTarget.sources.some(source => source.key === fieldKey)
    ? draftWithoutTarget : null)
    || candidates.find(rule => rule.targets[0].attrKey === attrKey)
    || (candidates.length === 1 ? candidates[0] : null)
  const occupied = (ruleIndex.value.byAttribute.get(attrKey) || [])
    .filter(rule => !rule.removed && rule.mode !== 'field_ignore' && !rule.sources.some(source => source.key === fieldKey))
  const verdict = typeCompatibility(entry.field.type, attribute.type || attribute.data_type || '', sampleIndex.value.get(fieldKey) || [])

  if (existing) {
    if (existing.mode === 'identity') {
      message.warning('身份规则由本体主键维护，不能在画布上直接改目标')
      return
    }
    existing.targets = [target]
    existing.dirty = true
    if (verdict === 'conflict' && existing.mode === 'direct') existing.mode = 'type_cast'
  } else {
    const rule = makeRule({
      mode: verdict === 'ok' ? 'direct' : 'type_cast',
      sources: [sourceRefOf(entry.field)],
      targets: [target],
    })
    rules.value.push(rule)
    focusRuleId.value = rule.id
  }
  // 该字段原先被忽略的，改映射后忽略规则失效
  for (const rule of rules.value) {
    if (rule.mode === 'field_ignore' && !rule.removed && rule.sources?.some(source => source.key === fieldKey)) rule.removed = true
  }
  focusFieldKey.value = fieldKey
  openInspector('field')
  measure()
  if (occupied.length) {
    const attribute = attributeIndex.value.get(attrKey)
    const others = occupied.map(rule => rule.sources.map(source => source.fieldName).join('+') || '派生规则').join('、')
    message.warning(`「${attribute?.alias || attribute?.name}」已有来源（${others}）。请在映射详情中确认保留哪条规则。`)
  }
}

function createAttributeForField(field, className = objectCard.value?.className) {
  if (!className) {
    message.warning('这张表还没有对应对象，先「按表名新建对象」')
    return
  }
  const attribute = createAttributeForClass(className, field)
  message.success(`已新建属性「${attribute.alias || attribute.name}」，保存时一起写入本体`)
}

/**
 * 在指定对象下按字段新建属性并立刻映射（血缘视图与投影拖拽共用）。
 * 名字只保留小写字母/数字/下划线，撞名就加序号——与后端属性名约束一致。
 */
function createAttributeForClass(className, field, mapSource = true) {
  const cls = dataset.value?.classes.find(item => item.className === className)
  const used = new Set([
    ...(cls?.attributes || []).map(item => item.name.toLowerCase()),
    ...newAttributes.value.filter(item => item.className === className).map(item => item.name.toLowerCase()),
  ])
  let name = String(field.name || '').toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '')
  if (!name) name = `attr_${Date.now().toString(36).slice(-4)}`
  let finalName = name
  let index = 2
  while (used.has(finalName)) {
    finalName = `${name}_${index}`
    index += 1
  }
  const attribute = {
    className,
    name: finalName,
    alias: field.alias || field.comment || field.name,
    type: attributeTypeFromFieldValue(field),
    nullable: field.nullable !== false,
    isPrimaryKey: Boolean(field.isPrimaryKey),
  }
  newAttributes.value.push(attribute)
  if (mapSource) mapFieldToAttribute(field.key, attributeKeyOf(className, finalName))
  return attribute
}

function attributeTypeFromFieldValue(field) {
  // 只保留一处类型口径（canvasRules.attributeTypeFromField）：以前这里和 canvasRules 各一份，
  // bigint 被收窄成 int 的 BUG 就同时在两处存在。
  return attributeTypeFromField(field)
}

/** 把一个字段标成忽略：只改本地草稿，保存时才落库（单点 / 批量共用） */
function markFieldIgnored(fieldKey) {
  const entry = fieldIndex.value.get(fieldKey)
  if (!entry) return false
  for (const rule of rules.value) {
    if (!rule.removed && rule.mode !== 'field_ignore' && rule.sources?.some(source => source.key === fieldKey)) rule.removed = true
  }
  const existingIgnore = rules.value.find(rule => !rule.removed && rule.mode === 'field_ignore' && rule.sources?.some(source => source.key === fieldKey))
  if (!existingIgnore) {
    rules.value.push(makeRule({ mode: 'field_ignore', sources: [sourceRefOf(entry.field)], targets: [] }))
  }
  return true
}

function ignoreField(fieldKey) {
  if (!markFieldIgnored(fieldKey)) return
  focusFieldKey.value = fieldKey
  closeInspector()
  nextTick(measure)
}

/**
 * 批量忽略「待定」字段：这些字段只有系统留的待办标记，对象上也没有同名属性，
 * 一次性写成忽略（灰色）比逐个点快；仍走保存，不直接落库。
 */
function ignoreUnresolvedFields() {
  const targets = visibleFields.value.filter(field => isUnresolvedOnly(field) && fieldStatusOf(field.key) !== 'ig')
  if (!targets.length) {
    message.info('当前列表里没有可忽略的待定字段')
    return
  }
  Modal.confirm({
    title: `把 ${targets.length} 个「待定」字段标记为忽略？`,
    content: '这些字段只有系统留下的待定标记、对象上也没有同名属性。忽略后它们按「已忽略」统计（灰色），不再是未映射；保存后写库，之后仍可重新映射。',
    okText: `忽略 ${targets.length} 个`,
    cancelText: '取消',
    onOk: () => {
      for (const field of targets) markFieldIgnored(field.key)
      closeInspector()
      nextTick(measure)
      message.success(`已把 ${targets.length} 个字段加入忽略，点右上角「保存」写库`)
    },
  })
}

function removeCompoundOutput(rule) {
  if (!rule || saving.value) return
  rule.removed = true
  closeInspector()
  nextTick(measure)
}

function unmapField(fieldKey) {
  const matchingRules = rules.value.filter(rule => (
    !rule.removed && rule.mode !== 'field_ignore' && rule.sources?.some(source => source.key === fieldKey)
  ))
  const selectedRule = matchingRules.includes(focusRule.value) ? focusRule.value : null
  const target = selectedRule || (matchingRules.length === 1 ? matchingRules[0] : null)
  if (!target) {
    if (matchingRules.length > 1) message.info('此字段有多条映射，请选中要断开的连线。')
    return
  }
  target.removed = true
  closeInspector()
  nextTick(measure)
}

/**
 * 整表映射（主按钮）：按名称接，缺的属性批量新建。
 * 「只映射同名属性」放在小箭头菜单里，两个范围不再各占一个按钮。
 */
function runAutoMatch() {
  runWholeTable()
}

/** 左侧树表行上的「映射」：先切到那张表，再按当前目标对象整表映射一遍 */
/**
 * 把当前数据表整表映射为本体对象（等价数据来源页表格右键「整体映射为本体对象」）：
 * - 还没有对象：先按表名建对象，再把字段 → 同名属性（缺的属性自动新建）；
 * - 已有对象：直接整表映射到对象卡当前对象。
 * 术语统一成「映射」，不再用「接入/整表接入」。
 */
function mapTableToObject() {
  const table = activeTable.value
  if (!table || !dataset.value) return
  if (!objectCard.value) {
    const alias = table.alias || table.tableName
    const fieldCount = (table.fields || []).length
    Modal.confirm({
      title: '把这张表映射为本体对象',
      content: `会按表名新建对象「${alias}」，并把这张表的 ${fieldCount} 个字段映射为属性（没有同名属性的按字段名新建）。改动先留在画布上，点「保存」才写入本体。`,
      okText: '创建并映射',
      cancelText: '取消',
      onOk: async () => {
        const className = await createObjectForTable({ silent: true })
        if (!className) return
        await nextTick()
        runWholeTable({ skipConfirm: true })
      },
    })
    return
  }
  runWholeTable()
}

function autoMatchTable(table) {
  if (!table) return
  if (table.key !== activeTableKey.value) selectTable(table.key)
  nextTick(() => mapTableToObject())
}

function onAutoMatchMenu({ key }) {
  if (key === 'existing') runNameMatch()
  else runWholeTable()
}

/** 翻页范围：看全部表，或只看当前筛出来的表 */
const navigableTables = computed(() => {
  const tables = dataset.value?.tables || []
  return onlyUnresolved.value ? tables.filter(table => unresolvedCountOfTable(table) > 0) : tables
})
const tablePos = computed(() => {
  const index = navigableTables.value.findIndex(table => table.key === activeTableKey.value)
  return index >= 0 ? index + 1 : 0
})
const canPrevTable = computed(() => tablePos.value > 1)
const canNextTable = computed(() => tablePos.value > 0 && tablePos.value < navigableTables.value.length)

function goTable(step) {
  const list = navigableTables.value
  const index = list.findIndex(table => table.key === activeTableKey.value)
  const target = list[index + step]
  if (target) selectTable(target.key)
}

function runWholeTable(options = {}) {
  if (!activeTable.value || !objectCard.value) {
    message.warning('先给这张表确定目标对象')
    return
  }
  const plan = planWholeTableMapping({
    table: activeTable.value,
    className: objectCard.value.className,
    classAlias: objectCard.value.alias,
    attributes: objectCard.value.attributes,
    index: ruleIndex.value,
  })
  applyWholeTablePlan(plan, objectCard.value.alias || objectCard.value.className, objectCard.value.className, options)
}

function mapWholeTableTo(className) {
  const cls = dataset.value?.classes.find(item => item.className === className)
  if (!cls || !activeTable.value) return
  const plan = planWholeTableMapping({
    table: activeTable.value,
    className,
    classAlias: cls.alias,
    attributes: cls.attributes,
    index: ruleIndex.value,
  })
  applyWholeTablePlan(plan, cls.alias || className, className)
}

/** 整表映射会顺带新建属性，先讲清代价再动手（不弹确认就会一口价写出几十个属性） */
function applyWholeTablePlan(plan, objectLabel, className = '', options = {}) {
  if (!plan.rules.length) {
    message.info('这张表没有可再映射的字段')
    return
  }
  const apply = () => {
    rules.value.push(...plan.rules)
    newAttributes.value.push(...plan.newAttributes)
    nextTick(() => {
      measure()
      if (className) openObjects.value = new Set([...openObjects.value, className])
      const cls = objectCard.value
      if (cls) openDomains.value = new Set([...openDomains.value, cls.domainKey])
      // 新建的属性排在对象卡末尾，整表映射后滚过去，否则用户以为没生效
      if (plan.newAttributes.length) {
        const card = [...(worldRef.value?.querySelectorAll('.mcv-card.is-object') || [])].find(el => el.dataset.canvasCard === `o:${className || cls?.className}`)
        const firstPending = card?.querySelector('.mcv-row.is-pending')
        firstPending?.scrollIntoView({ block: 'nearest' })
        measureNow()
      }
    })
    message.success(`已映射 ${plan.rules.length} 条：匹配 ${plan.matched} 条、新建 ${plan.created} 个属性、自动转换 ${plan.converted} 条`)
  }
  // skipConfirm：调用方（「映射为本体对象」确认框）已经把「会新建 N 个属性」讲清楚了，
  // 不再二次弹确认，避免同一次操作连点两个框。
  if (!plan.created || options.skipConfirm) {
    apply()
    return
  }
  Modal.confirm({
    title: `把整张表映射到「${objectLabel}」并新建属性`,
    content: `会把 ${plan.rules.length} 个字段接上，其中 ${plan.created} 个字段在本体里没有同名属性，将新建 ${plan.created} 个属性。这些改动先放在画布上，点「保存」才写入本体。`,
    okText: '继续映射',
    cancelText: '取消',
    onOk: apply,
  })
}

function runNameMatch() {
  if (!activeTable.value || !objectCard.value) {
    message.warning('先给这张表确定目标对象')
    return
  }
  const plan = planNameMatch({
    table: activeTable.value,
    className: objectCard.value.className,
    classAlias: objectCard.value.alias,
    attributes: objectCard.value.attributes,
    index: ruleIndex.value,
  })
  if (!plan.rules.length) {
    message.info('没有能按名称对上的属性；可试「整表映射」批量新建属性')
    return
  }
  rules.value.push(...plan.rules)
  nextTick(measure)
  message.success(`按名称匹配了 ${plan.rules.length} 个字段`)
}

function runFixIssues() {
  const scoped = tableRules.value
  const result = planFixIssues({ rules: scoped, context: context.value })
  if (!result.fixed) {
    message.info('当前表没有可批量转换的映射，请点红色字段查看处理建议。')
    return
  }
  nextTick(measure)
  message.success(`已将 ${result.fixed} 条映射改为类型转换。请检查结果后保存。`)
}

function dismissCanvasTip() {
  showCanvasTip.value = false
  try {
    window.localStorage.setItem('manual-canvas:hint-hidden', '1')
  } catch (error) {
    /* 隐私模式写不进去，本次会话内不再显示即可 */
  }
}

function markTableDone() {
  if (!activeTable.value) return
  const key = activeTable.value.key
  const stats = activeStats.value
  doneTables.value = new Set([...doneTables.value, key])
  persistDoneTables()
  if (stats.cf || stats.un) {
    message.warning(`${activeTable.value.tableName} 已标记完成，但还有 ${stats.cf} 个冲突、${stats.un} 个未映射字段`)
  } else {
    message.success(`${activeTable.value.tableName} 建模完成`)
  }
  const tables = dataset.value?.tables || []
  const index = tables.findIndex(table => table.key === key)
  const next = tables.slice(index + 1).concat(tables.slice(0, index)).find(table => !doneTables.value.has(table.key))
  if (next) selectTable(next.key)
}

/* 「已确认」是人的进度标记，不是落库数据：只记在这台机器的浏览器里，换个人打开不该看到别人的进度 */
function doneStorageKey() {
  return `manual-canvas:done:${projectId.value}`
}

function loadDoneTables() {
  try {
    const raw = window.localStorage.getItem(doneStorageKey())
    const list = raw ? JSON.parse(raw) : []
    if (Array.isArray(list)) doneTables.value = new Set(list.map(String))
  } catch (error) {
    doneTables.value = new Set()
  }
}

function persistDoneTables() {
  try {
    window.localStorage.setItem(doneStorageKey(), JSON.stringify([...doneTables.value]))
  } catch (error) {
    /* 隐私模式下写不进去，进度只在本次会话有效 */
  }
}

/* ------------------------------------------------------------------ */
/* 检查器动作                                                          */
/* ------------------------------------------------------------------ */

function onInspectorAction(action = {}) {
  const rule = focusRule.value
  switch (action.type) {
    case 'close':
      closeInspector()
      break
    case 'advice-generate':
      requestFieldAdvice({ force: Boolean(action.force) })
      break
    case 'advice-apply':
      applyFieldAdvice()
      break
    case 'map':
      if (focusFieldKey.value) mapFieldToAttribute(focusFieldKey.value, action.attrKey)
      break
    case 'map-new':
      if (focusField.value) createAttributeForField(focusField.value)
      break
    case 'ignore':
      if (focusFieldKey.value) ignoreField(focusFieldKey.value)
      break
    case 'unmap':
      if (independentCompoundOutput.value) removeCompoundOutput(rule)
      else if (focusFieldKey.value) unmapField(focusFieldKey.value)
      break
    case 'remove-rule':
      if (rule) {
        rule.removed = true
        closeInspector()
        nextTick(measure)
      }
      break
    case 'mode': {
      if (!rule) break
      const nextMode = String(action.mode || '').toLowerCase()
      if (nextMode === 'split') {
        enterPickMode('split', '再选一个属性，凑够两个目标就会切成拆分（点「结束」回到编辑）')
        break
      }
      setRuleMode(rule, action.mode)
      if (['merge', 'concat', 'coalesce'].includes(nextMode) && (rule.sources || []).length < 2) {
        enterPickMode('merge', '合并需要至少两个来源：点左侧其它字段加入（点「结束」回到编辑）')
      }
      if (nextMode === 'llm_structuring') {
        // 后端要求「真实文本样本」才肯编译这条规则：切过来的同时把样本证据带上，
        // 没有样本就直接说清楚，别让人保存完才发现规则没生成。
        const samples = (focusFieldSamples.value || []).filter(Boolean).slice(0, 3).map(String)
        const current = rule.params?.llm || {}
        const fieldName = rule.sources?.[0]?.fieldName || '文本'
        const targetLabel = rule.targets?.[0]?.attributeAlias || rule.targets?.[0]?.attributeName || '目标属性'
        rule.params = {
          ...(rule.params || {}),
          llm: {
            ...current,
            sample_evidence: samples.length ? samples : [],
            instruction: current.instruction
              || `从「${fieldName}」的文本里抽取「${targetLabel}」；只取文中明确写到的内容，判断不了留空`,
          },
        }
        rule.dirty = true
        if (!samples.length) {
          message.warning('这个字段还没有样本值：文本结构化要真实文本样本才能编译，先去「看样例」确认数据')
        }
      }
      break
    }
    case 'compound-steps': {
      if (!canEditCompound(rule)) break
      try {
        const allowed = new Set(compoundOutputOptions.value.map(option => option.value))
        const outputs = (action.outputs || []).map(({ attrKey, index }) => {
          if (!allowed.has(attrKey)) throw new Error('目标已被映射或无法使用，请重新选择。')
          return { target: targetFromAttribute(attrKey), index }
        })
        const [primary, ...branches] = expandCompoundOutputs(action.steps, rule, outputs)
        rule.params = primary.params
        setRuleMode(rule, 'compound')
        for (const branch of branches) {
          rules.value.push(makeRule({ ...branch, sources: rule.sources.map(source => ({ ...source })) }))
        }
      } catch (error) {
        message.warning(error.message)
      }
      break
    }
    case 'param':
      if (rule) setRuleParam(rule, action.key, action.value)
      break
    case 'add-target':
    case 'split': {
      if (!rule) break
      // 进挑选态：先收浮框，避免压住对象卡的属性行；目标不足两个时不改方式
      enterPickMode('split')
      // 目标不足两个时先不改方式：否则一按就变成"拆分但只有一个目标"的冲突
      if ((rule.targets || []).length >= 2) {
        if (rule.mode !== 'split') {
          rule.mode = 'split'
          rule.dirty = true
        }
        message.info('再点属性可以增减目标；点「结束」完成')
      } else {
        enterPickMode('split', '再选一个属性，凑够两个目标就会切成拆分（点「结束」回到编辑）')
      }
      break
    }
    case 'start-merge':
      if (rule) {
        enterPickMode('merge')
        if (rule.sources.length < 2) {
          // 先转成合并方式，用户继续点其它字段加入
          rule.mode = 'coalesce'
          rule.dirty = true
        }
        message.info('点左侧其它字段，把它们加进这条合并规则')
      }
      break
    case 'remove-source':
      if (rule) {
        rule.sources = rule.sources.filter(source => source.key !== action.fieldKey)
        rule.dirty = true
        if (!rule.sources.length) rule.mode = 'compute'
      }
      break
    case 'remove-target':
      if (rule) {
        rule.targets = rule.targets.filter(target => target.attrKey !== action.attrKey)
        rule.dirty = true
      }
      break
    case 'fix':
      if (rule) applyIssueFix(rule, action.issue)
      break
    case 'open-samples':
      openSamples(activeTableKey.value)
      break
    case 'run-rule-check':
      runRuleCheck()
      break
    case 'read-rule-check':
    case 'compare-rule-check':
      runRuleCheck(action.type, action.runId)
      break
    case 'focus-target': {
      // 输出属性 chip：跳到那个属性的浮框（可看它其它来源、改属性契约）
      const attrKey = String(action.attrKey || '')
      if (!attrKey) break
      const [className] = attrKey.split('::')
      if (className && objectCard.value?.className !== className) switchObject(className, { silent: true })
      nextTick(() => openAttributeInspector(attrKey))
      break
    }
    case 'focus-field': {
      // 属性浮框 → 来源字段浮框（浮框贴在对象卡左侧会盖住源表卡，用这个入口跳转）
      const fieldKey = String(action.fieldKey || '')
      if (!fieldKey) break
      focusFieldKey.value = fieldKey
      const nextRule = (ruleIndex.value.byField.get(fieldKey) || []).find(item => !item.removed && item.mode !== 'field_ignore')
      focusRuleId.value = nextRule?.id || ''
      focusAttrKey.value = nextRule?.targets?.[0]?.attrKey || ''
      openFieldInspector()
      break
    }
    case 'edit-identity':
      // 身份规则不在这块浮框里造第二套编辑器：复用对象设置弹框（业务域+身份+别名一起改）
      closeInspector()
      openObjectSettings()
      break
    case 'save':
      saveAll()
      break
    case 'revert-rule':
      revertFocusedRule()
      break
    default:
      break
  }
}

/**
 * 撤销「当前这一条」规则的未保存改动（浮框草稿条上的「撤销本条」）：
 * - 已落库的规则：从 dataset.definitions 重建这一条，恢复成库里的状态；
 * - 本地新建的规则：直接丢掉，并清掉只为它建的待新建属性。
 * 不动其它字段/规则，所以不会把用户在别处攒的草稿一起冲掉。
 */
function revertFocusedRule() {
  const rule = focusRule.value
  if (!rule) return
  if (rule.mappingId) {
    const definition = (dataset.value?.definitions || []).find(item => String(item.id || '') === rule.mappingId)
    const rebuilt = definition ? rulesFromDefinitions([definition])[0] : null
    if (rebuilt) {
      Object.assign(rule, rebuilt)
      message.success('已撤销这条映射的未保存改动')
      nextTick(measure)
      return
    }
  }
  const targetKeys = new Set((rule.targets || []).map(target => target.attrKey))
  rules.value = rules.value.filter(item => item !== rule)
  if (targetKeys.size) {
    newAttributes.value = newAttributes.value.filter(attribute => (
      !targetKeys.has(attributeKeyOf(attribute.className, attribute.name))
    ))
  }
  closeInspector()
  nextTick(measure)
  message.success('已撤销这条未保存的映射')
}

function setRuleMode(rule, mode) {
  rule.mode = mode
  rule.dirty = true
  if (mode === 'split' && rule.targets.length < 2) {
    enterPickMode('split', '拆分需要至少两个目标属性：点画布或右侧树里的属性勾选（点「结束」回到编辑）')
  }
  if (['merge', 'concat', 'coalesce'].includes(mode) && rule.sources.length < 2) {
    enterPickMode('merge', '合并需要至少两个来源字段：点左侧其它字段加入（点「结束」回到编辑）')
  }
  nextTick(measure)
}

function setRuleParam(rule, key, value) {
  const params = { ...(rule.params || {}) }
  if (key === 'enum_mappings') {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return
    // 精确保存高级编辑器已经校验的源编码，含前导零及首尾空格。
    params.enum_mappings = value
  } else if (key === 'lookup') {
    // 浮框现在直接传对象 `{mapping: {源值: 目标值}}`；老的多行/JSON 文本继续兼容
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      params.lookup = value
    } else {
      try {
        params.lookup = value ? JSON.parse(value) : {}
      } catch (error) {
        message.warning('对照表需要是合法 JSON，暂时没有保存这次修改')
        return
      }
    }
  } else if (key === 'llm') {
    params.llm = { ...(params.llm || {}), ...(value || {}) }
  } else if (key === 'group') {
    params.group = Number(value) || 0
  } else {
    params[key] = value
  }
  rule.params = params
  rule.dirty = true
}

function applyIssueFix(rule, issue) {
  if (issue?.fix !== 'type_cast' || rule.mode !== 'direct') return
  rule.mode = 'type_cast'
  rule.dirty = true
  message.success('草稿已改用类型转换。保存后可用「规则检查」试跑样例。')
  nextTick(measure)
}

/** 只看待定：切过去时如果当前表没有待定字段，自动跳到第一张有的表 */
function toggleOnlyUnresolved() {
  onlyUnresolved.value = !onlyUnresolved.value
  fieldSearch.value = ''
  if (!onlyUnresolved.value) {
    nextTick(measure)
    return
  }
  if (unresolvedActive.value) {
    nextTick(measure)
    return
  }
  const target = (dataset.value?.tables || []).find(table => unresolvedCountOfTable(table) > 0)
  if (target) selectTable(target.key)
  else nextTick(measure)
}

/* ------------------------------------------------------------------ */
/* 规则检查（样例试跑）：直接调既有 rule-canvas/validate，不用再进规则画布 */
/* ------------------------------------------------------------------ */

const ruleCheck = reactive({ running: false, result: null, error: '', ruleId: '' })

async function runRuleCheck(action = 'run-rule-check', runId = '') {
  const rule = focusRule.value
  if (!rule?.mappingId) {
    message.info('这条映射还没保存，先保存再试跑')
    return
  }
  if (!dataset.value?.ontologyId || ruleCheck.running) return
  ruleCheck.running = true
  ruleCheck.ruleId = rule.id
  const previous = ruleCheck.result
  if (action !== 'compare-rule-check') ruleCheck.result = null
  ruleCheck.error = ''
  try {
    const ids = [projectId.value, dataset.value.ontologyId, rule.mappingId]
    let response
    if (action === 'read-rule-check') {
      response = await api.ontology.readMappingTrial(...ids, runId)
    } else if (action === 'compare-rule-check') {
      response = await api.ontology.compareMappingTrial(...ids, runId)
    } else {
      response = await api.ontology.validateMappingRuleCanvas(...ids, {
        sample_rows: [],
        sample_scope: { source: 'manual_modeling_canvas', mapping_id: rule.mappingId },
        generate_llm_structuring_outputs: rule.mode === 'llm_structuring' || rule.params?.steps?.[0]?.type === 'llm_structuring',
      })
    }
    if (ruleCheck.ruleId !== rule.id) return
    const data = response?.data || response || null
    ruleCheck.result = action === 'compare-rule-check' ? { ...previous, comparison: data } : data
  } catch (error) {
    if (ruleCheck.ruleId !== rule.id) return
    const body = error?.response?.data
    ruleCheck.error = (typeof body?.detail === 'string' && body.detail) || body?.message || error?.message || '试跑失败'
  } finally {
    if (ruleCheck.ruleId === rule.id) ruleCheck.running = false
  }
}

/* ------------------------------------------------------------------ */
/* 保存                                                                */
/* ------------------------------------------------------------------ */

/** 保存前把「后端一定会拒」的明显缺口先挑出来，给一句人话，而不是让用户吃 422。 */
function collectSaveBlockers() {
  const entries = []
  for (const rule of rules.value) {
    if (rule.removed || !rule.dirty || rule.mode === 'field_ignore') continue
    const problems = []
    const label = rule.sources?.map(source => [source.tableName, source.fieldName].filter(Boolean).join('.')).join(' + ') || '派生规则'
    if (!(rule.targets || []).length) problems.push(`「${label}」还没有目标属性`)
    if (['compute', 'expression', 'reference_enrich'].includes(rule.mode) && !(rule.sources || []).length) {
      // 后端 MappingDefinition.source 是必填（datasource_id > 0）：派生规则也必须带一个来源字段，
      // 否则整批 422（RequestValidationError，连 issues 都没有，用户只看到裸 Pydantic 报错）。
      problems.push(`「${label}」是派生计算，还没有来源字段：把左侧一个字段拖到这个属性上，再填表达式`)
    }
    if (['compute', 'expression', 'reference_enrich'].includes(rule.mode) && !String(rule.params?.expression || '').trim()) {
      problems.push(`「${label}」是派生计算，需要填表达式`)
    }
    if (rule.mode === 'json_extract' && !String(rule.params?.json_path || '').trim()) {
      problems.push(`「${label}」是 JSON 取值，需要填 JSON 路径`)
    }
    if (rule.mode === 'regex_extract' && !String(rule.params?.pattern || '').trim()) {
      problems.push(`「${label}」是正则提取，需要填正则表达式`)
    }
    if (rule.mode === 'enum_map' && !Object.keys(rule.params?.enum_mappings || {}).length) {
      problems.push(`「${label}」是枚举映射，映射表至少要有一条`)
    }
    if (rule.mode === 'compound') {
      for (const problem of compoundIssues(rule.params?.steps, rule)) problems.push(`「${label}」${problem}`)
    }
    if (rule.mode === 'split' && (rule.targets || []).length < 2) problems.push(`「${label}」拆分至少要两个目标属性`)
    if (['merge', 'concat', 'coalesce'].includes(rule.mode) && (rule.sources || []).length < 2) problems.push(`「${label}」合并至少要两个来源字段`)
    if (rule.mode === 'lookup_map') {
      const problem = lookupIssue(rule)
      if (problem) problems.push(`「${label}」${problem}`)
    }
    if (rule.mode === 'llm_structuring') {
      const llm = rule.params?.llm || {}
      if (!String(llm.instruction || '').trim()) problems.push(`「${label}」是文本结构化，要写抽取指令`)
      if (!String(llm.guidance || '').trim() && !String(llm.enum_values || '').trim()) {
        problems.push(`「${label}」文本结构化要给「取值依据」或「枚举候选」`)
      }
      if (!(llm.sample_evidence || []).filter(Boolean).length) {
        problems.push(`「${label}」没有文本样本：文本结构化必须拿到真实样本才能编译，先去「看样例」确认这个字段有值`)
      }
    }
    if (problems.length) entries.push({ ruleId: rule.id, description: problems.join('\n') })
  }
  // 建模范围：画布保存映射这条链路**不会**报 ontology_modeling_scope_conflict（后端门禁在规则编译/发布校验），
  // 但保存后规则编译会被拒。这里提前说清楚，别让用户保存完才发现规则没生成。
  const outOfScope = new Set()
  for (const rule of rules.value) {
    if (rule.removed || !rule.dirty || rule.mode === 'field_ignore') continue
    for (const source of rule.sources || []) {
      const entry = fieldIndex.value.get(source.key)
      const scope = entry
        ? scopeNodeForField(entry.table, entry.field).modelingScope || scopeForTable(entry.table)
        : null
      if (scope?.effectiveState === 'exclude') {
        outOfScope.add(`${source.tableName}.${source.fieldName}`)
        if (outOfScope.size >= 3) break
      }
    }
    if (outOfScope.size >= 3) break
  }
  if (outOfScope.size) {
    entries.push({ description: `映射引用了已排除的来源字段（最多列出 3 个）：${Array.from(outOfScope).join('、')}。请调整映射，或在左栏将相关字段改回参与后再保存。` })
  }
  return entries
}

function showMappingSaveIssues(title, entries, note = '') {
  let dialog
  dialog = Modal.error({
    title,
    width: 650,
    content: h('div', [
      h('p', note || '映射改动已保留在画布。处理下列问题后可重新保存。'),
      h('ul', { style: 'max-height: 45vh; overflow: auto; padding-inline-start: 20px;' }, entries.map(entry => {
        const rule = rules.value.find(item => item.id === entry.ruleId && !item.removed)
        const source = (rule?.sources || []).map(item => fieldIndex.value.get(item.key)).find(Boolean)
        return h('li', { style: 'margin-bottom: 9px; white-space: pre-line; overflow-wrap: anywhere;' }, [
          h('div', entry.description),
          source ? h('button', { type: 'button', class: 'ant-btn ant-btn-link ant-btn-sm', onClick: () => {
            dialog.destroy()
            focusQueueField(source.table, source.field, { ruleId: rule.id })
          } }, '打开映射') : null,
          entry.code ? h('details', [h('summary', '技术详情'), h('code', entry.code)]) : null,
        ])
      })),
    ]),
  })
}

const loadedRemapping = ref(null)

async function openSharedRemapping() {
  try {
    const response = await api.ontology.readModelingDraft(projectId.value, dataset.value.ontologyId, { draftKey: 'remapping' })
    const draft = (response?.data || response)?.draft
    if (!draft?.payload?.remapping || draft.status === 'applied' || draft.status === 'discarded') {
      message.info('当前没有共享重映射草稿')
      return
    }
    const changes = draft.payload.remapping
    pendingIdentityEdits.value = Object.fromEntries((changes.entities || []).map(item => [item.entity_key || item.class_name, item]))
    pendingRelationshipEdits.value = Object.fromEntries((changes.relationships || []).map(item => [item.relationship_key, item]))
    loadedRemapping.value = { ...changes, revision: draft.revision }
    const definitions = changes.field_mappings || []
    const editedRules = rulesFromDefinitions(definitions, { identityTargets: identityAttributeKeysOf(dataset.value.classes), generatedIdentityTargets: dataset.value.generatedIdentityTargets })
    const pendingKeys = new Set([...definitions.map(item => item.id), ...(changes.remove_mapping_keys || [])])
    rules.value = [...rules.value.map(rule => pendingKeys.has(rule.mappingId) ? { ...rule, removed: true } : rule),
      ...editedRules.map(rule => ({ ...rule, dirty: true }))]
    await nextTick()
    measure()
    message.success('已读取共享重映射草稿，可以在画布继续编辑')
  } catch (error) {
    message.error(error?.message || '无法读取重映射草稿')
  }
}

async function applyCanvasRemapping(remapping) {
  const payload = { ontologyId: dataset.value.ontologyId, remapping }
  const preview = await api.ontology.previewManualCanvas(projectId.value, payload)
  const impact = preview?.data || preview
  if (!impact?.effect) throw new Error('未取得变更预览，请重试')
  const identityIssues = impact.identity_feedback?.issues || []
  const lines = [
    ...(remapping.attributes || []).map(item => `属性 ${item.entity_key}.${item.attr_key}`),
    ...(remapping.field_mappings || []).map(item => `映射 ${item.source.table_name}.${item.source.field_name} → ${item.target?.class_name || '治理处置'}.${item.target?.attribute_name || ''}`),
    ...(impact.removed_mapping_keys || []).map(key => `解除映射 ${key}`),
    ...(impact.affected_relationship_keys || []).map(key => `受影响关系 ${key}`),
    ...identityIssues.map(issue => issue.reason),
  ]
  const confirmed = await new Promise(resolve => Modal.confirm({
    title: '应用画布改动？',
    content: h('div', { style: 'max-height: 320px; overflow: auto' }, lines.map(line => h('div', line))),
    okText: '应用到工作稿',
    cancelText: '继续编辑',
    onOk: () => resolve(true),
    onCancel: () => resolve(false),
  }))
  if (!confirmed) throw Object.assign(new Error('已保留画布草稿'), { code: 'identity_edit_cancelled' })
  const decision = {
    expectedEffect: impact.effect,
    identityDecision: identityIssues.length ? 'draft_only' : undefined,
    identityDecisionRef: impact.identity_feedback?.decision_ref,
  }
  if (loadedRemapping.value) {
    const draftKey = 'remapping'
    const response = await api.ontology.saveModelingDraft(projectId.value, payload.ontologyId, {
      draftKey, payload: { remapping }, replace: true, expectedRevision: loadedRemapping.value.revision,
    })
    const revision = (response?.data || response)?.draft?.revision
    if (!revision) throw new Error('共享草稿保存失败，请重新读取')
    loadedRemapping.value.revision = revision
    return api.ontology.applyModelingDraft(projectId.value, payload.ontologyId, { draftKey, ...decision })
  }
  return api.ontology.commitManualCanvas(projectId.value, { ...payload, ...decision })
}

async function saveAll() {
  if (!dataset.value || saving.value) return
  const invalid = collectSaveBlockers()
  if (invalid.length) {
    showMappingSaveIssues('还有映射需要配置，本次未保存', invalid)
    return
  }
  saving.value = true
  const pendingAttributes = newAttributes.value.map(attribute => ({
    entity_key: attribute.className,
    attr_key: attribute.name,
    name_zh: attribute.alias || attribute.name,
    data_type: attribute.type,
    nullable: attribute.nullable !== false,
    is_primary_key: Boolean(attribute.isPrimaryKey),
  }))
  // 大批量保存时给一条可更新的进度提示（568 实测 42 条映射要 50s，以前全程没有反馈）
  const progressKey = `manual-canvas-save-${Date.now()}`
  let progressShown = false
  const showProgress = (content) => {
    progressShown = true
    message.loading({ content, key: progressKey, duration: 0 })
  }
  const hideProgress = () => {
    if (!progressShown) return
    message.destroy(progressKey)
    progressShown = false
  }
  try {
    // 属性与选中的映射一起应用，校验失败时整批回滚。
    const definitions = []
    const removeMappingKeys = new Set()
    for (const rule of rules.value) {
      if (rule.removed) {
        if (rule.mappingId) removeMappingKeys.add(rule.mappingId)
        continue
      }
      if (!rule.dirty) continue
      const payloads = ruleToDefinitions(rule)
      if (!payloads.length) {
        throw new Error(`${methodLabel(rule)} 缺少来源字段或目标属性，先补齐再保存`)
      }
      definitions.push(...payloads)
    }

    const deduped = new Map()
    for (const definition of definitions) deduped.set(definition.id, definition)
    const list = Array.from(deduped.values())

    const entities = Object.values(pendingIdentityEdits.value)
    const relationships = Object.values(pendingRelationshipEdits.value)
    if (loadedRemapping.value || pendingAttributes.length || list.length || removeMappingKeys.size || entities.length || relationships.length) {
      showProgress('正在校验并保存映射改动…')
      await applyCanvasRemapping({
        entities,
        relationships,
        attributes: [...(loadedRemapping.value?.attributes || []), ...pendingAttributes],
        field_mappings: list,
        remove_mapping_keys: [...removeMappingKeys],
      })
    }
    pendingIdentityEdits.value = {}
    pendingRelationshipEdits.value = {}
    loadedRemapping.value = null
    newAttributes.value = []
    hideProgress()
    message.success(`已保存 ${list.length} 条映射，断开 ${removeMappingKeys.size} 条，新建 ${pendingAttributes.length} 个属性`)
    await load({ keepView: true, dropDrafts: true })
  } catch (error) {
    const detail = error?.response?.data?.detail
    const issues = Array.isArray(detail?.issues) ? detail.issues : []
    if (issues.length) {
      const rulesByDefinitionId = new Map()
      for (const rule of rules.value) {
        if (rule.dirty && !rule.removed) {
          for (const definition of ruleToDefinitions(rule)) rulesByDefinitionId.set(definition.id, rule.id)
        }
      }
      const entries = issues.map(item => {
        const where = [item.table_name, item.field_name].filter(Boolean).join('.')
        const target = [item.target_class, item.target_attribute].filter(Boolean).join('.')
        const location = [where, target].filter(Boolean).join(' → ')
        const reason = item.message || detail?.message || '映射未通过校验。'
        return {
          ruleId: rulesByDefinitionId.get(item.mapping_definition_id),
          description: [location, reason].filter(Boolean).join('\n'),
          code: item.code,
        }
      })
      showMappingSaveIssues(`这批映射没有写入（${issues.length} 条问题）`, entries, '画布上的改动已保留。')
    } else {
      message.error((typeof detail === 'string' && detail) || detail?.message || error?.response?.data?.message || error?.message || '保存失败')
    }
  } finally {
    hideProgress()
    saving.value = false
  }
}

/* ------------------------------------------------------------------ */
/* 对象与树                                                            */
/* ------------------------------------------------------------------ */

async function createObjectForTable(options = {}) {
  const table = activeTable.value
  if (!table || !dataset.value) return ''
  creatingObject.value = true
  try {
    const className = String(table.tableName || '').toLowerCase().replace(/[^a-z0-9_]+/g, '_')
    const alias = table.alias || table.tableName
    await api.ontology.createClass(projectId.value, dataset.value.ontologyId, {
      class_name: className,
      class_alias: alias,
      // 域口径：domains 里混着前端合成域 __ungrouped__（「未分域对象」），必须过滤；
      // 后端挂域按 domain_key 匹配（传显示名重名会歧义，传合成域会静默不挂域）。
      // 拖到某个域框上时用这个域（createTargetDomainKey），否则沿用"第一个真实域"的旧行为。
      domain: createTargetDomainKey.value
        || dataset.value.domains.find(item => item.key !== '__ungrouped__')?.key
        || null,
      description: `从源表 ${table.tableName} 新建的本体对象`,
      source_table: table.tableName,
      source_tables: [table.tableName],
      source_type: 'manual',
    })
    if (!options.silent) message.success(`已新建对象「${alias}」，可以点「映射整表」把字段一次性映射为属性`)
    await load({ keepView: true })
    nextTick(() => {
      const cls = objectCard.value
      if (cls) {
        openObjects.value = new Set([...openObjects.value, cls.className])
        openDomains.value = new Set([...openDomains.value, cls.domainKey])
      }
    })
    return className
  } catch (error) {
    message.error(error?.response?.data?.message || '新建对象失败')
    return ''
  } finally {
    creatingObject.value = false
  }
}

/**
 * 右树点对象：进「血缘」视图，并把画布主体切到这个对象（它的所有来源表会一起摆出来）。
 * 以前在投影下点对象什么都不发生——这也是"点了没反应"的一半原因。
 */
function focusObject(object) {
  enterCanvasMode()
  focusedObject.value = object.className
  setMappingFocus('object')
  if (!tableOfObject(object.className) && !composition.value.branches.some(branch => branch.object.className === object.className)) {
    message.info(`「${object.alias || object.className}」还没有对应的数据表：先把某张表的字段拖到它上面，它就有人供数了`)
  }
}

/**
 * 右树点属性：先切「血缘」并把对象卡切到它所属的对象，再走**和画布属性行同一条**点击逻辑
 * （挑选态 / 快捷映射 / 打开浮框都在 onAttributeClick 里，这里不另写一套）。
 * 不切对象的话，浮框会按当前对象卡里同名行的坐标定位，指到别的对象上。
 */
function focusTreeAttribute(attribute, className) {
  enterCanvasMode()
  if (className && className !== objectCard.value?.className) {
    focusedObject.value = className
    setMappingFocus('object')
  }
  nextTick(() => {
    measureNow()
    onAttributeClick(attribute, {})
  })
}

function focusRelated(related) {
  if (related?.kind === 'more') {
    message.info(`还有 ${related.alias || '若干'} 个关联对象，可在右侧本体树里查看`)
    return
  }
  const table = tableOfObject(related.className)
  if (table) selectTable(table.key)
  else message.info(`「${related.alias || related.className}」没有对应的数据表`)
}

function tableOfObject(className) {
  if (!className) return null
  const target = String(className).toLowerCase()
  return (dataset.value?.tables || []).find(table => (
    table.tableName.toLowerCase() === target
    || table.targetClassNames?.some(name => String(name).toLowerCase() === target)
  )) || null
}

function toggleDomain(key) {
  const next = new Set(openDomains.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  openDomains.value = next
}

function toggleObject(className) {
  const next = new Set(openObjects.value)
  if (next.has(className)) next.delete(className)
  else next.add(className)
  openObjects.value = next
}

function isDomainOpen(key) {
  return openDomains.value.has(key) || Boolean(treeSearch.value.trim())
}

function isObjectOpen(className) {
  return openObjects.value.has(className) || Boolean(treeSearch.value.trim())
}

/* ------------------------------------------------------------------ */
/* 显示辅助                                                            */
/* ------------------------------------------------------------------ */

function kindColor(kind) {
  return KIND_COLOR[kind] || '#94a3b8'
}

function kindLabel(kind) {
  return KIND_LABEL[kind] || '处理'
}

function fieldStatusOf(fieldKey) {
  return fieldStatus(fieldKey, ruleIndex.value, context.value)
}

function attributeStatusOf(attrKey) {
  return attributeStatus(attrKey, ruleIndex.value, context.value)
}

/**
 * 冲突原因（悬停用）：把 ruleIssues 的 error 汇总成人话。
 * 只给「确实有冲突」的行调用（模板里的 v-if 先拦住），不会为全库字段重算。
 */
function conflictLines(rules = []) {
  const lines = []
  for (const rule of rules) {
    if (!rule || rule.removed || rule.mode === 'field_ignore') continue
    for (const issue of ruleIssues(rule, context.value)) {
      if (issue.level !== 'error') continue
      if (!lines.includes(issue.message)) lines.push(issue.message)
    }
  }
  return lines
}

function conflictTextOf(lines) {
  if (!lines.length) return '这条映射有冲突，点开浮框看具体原因'
  const shown = lines.slice(0, 4).map(line => `· ${line}`)
  const rest = lines.length - shown.length
  return rest > 0 ? `${shown.join('\n')}\n还有 ${rest} 条…` : shown.join('\n')
}

/** 左栏表行的「N 冲突」悬停：逐条说清这张表里冲突在哪（哪个字段、哪个属性、为什么） */
function tableConflictText(table) {
  return `${conflictTextOf(conflictLines(rulesOfTable(table)))}\n（点映射状态图标直接打开第一个冲突字段）`
}

function fieldConflictText(fieldKey) {
  return conflictTextOf(conflictLines(ruleIndex.value.byField.get(fieldKey) || []))
}

function attributeConflictText(attrKey) {
  return conflictTextOf(conflictLines(ruleIndex.value.byAttribute.get(attrKey) || []))
}

function methodColorOf(attrKey) {
  if (attributeIndex.value.get(attrKey)?.systemGeneratedIdentity) return '#64748b'
  const rule = (ruleIndex.value.byAttribute.get(attrKey) || []).find(item => !item.removed && item.mode !== 'field_ignore')
  if (!rule) return composition.value.byAttribute.has(attrKey) ? '#0d9488' : '#b45309'
  return kindColor(kindOfRule(rule))
}

function methodTextOf(attrKey) {
  if (attributeIndex.value.get(attrKey)?.systemGeneratedIdentity) return '系统自动生成'
  const rules_ = (ruleIndex.value.byAttribute.get(attrKey) || []).filter(item => !item.removed && item.mode !== 'field_ignore')
  if (!rules_.length) return composition.value.byAttribute.has(attrKey) ? '中间表草稿' : '无来源'
  const rule = rules_[0]
  return rules_.length > 1 ? `${methodLabel(rule)} 等 ${rules_.length} 条` : methodLabel(rule)
}

/**
 * 已落库但后端没编译出可执行规则（rule_canvas_status=missing）。
 * 画布以前只按"有没有目标属性"判已映射，这类映射看起来是绿色的「直接映射」，
 * 实际同步时不会执行——必须显式标出来（典型：bigint unsigned 源类型需要显式转换）。
 */
function ruleMissingOf(attrKey) {
  return (ruleIndex.value.byAttribute.get(attrKey) || []).some(rule => (
    !rule.removed
    && rule.mode !== 'field_ignore'
    && Boolean(rule.mappingId)
    && rule.hasExecutableRule === false
    && String(rule.ruleCanvasStatus || '').toLowerCase() === 'missing'
  ))
}

function attributeSourceText(attrKey) {
  const attribute = attributeIndex.value.get(attrKey)
  if (attribute?.pending) return '待新建属性'
  if (attribute?.systemGeneratedIdentity) return '系统自动生成 · 无需映射'
  const paths = composition.value.byAttribute.get(attrKey)
  if (paths?.length) {
    const labels = paths.map(path => `${path.tableName}.${path.fieldName || '固定值'} → ${path.columnName}`)
    return `${[...new Set(labels)].join('、')}（中间表草稿）`
  }
  const list = dataset.value?.attributeSources.get(attrKey) || []
  if (!list.length) {
    const localRules = (ruleIndex.value.byAttribute.get(attrKey) || []).filter(rule => !rule.removed && rule.mode !== 'field_ignore')
    if (!localRules.length) return '未映射'
    const rule = localRules[0]
    const sourceText = rule.sources.map(source => source.fieldName).join(' + ')
    return `${sourceText} · ${methodLabel(rule)}（未保存）`
  }
  const first = list[0]
  const sourceText = first.sources.map(source => source.fieldName).join(' + ') || '无源字段'
  const mode = String(first.mappingType || 'direct')
  const label = methodLabel({ mode, sources: first.sources, targets: [{ attrKey }] })
  return `${sourceText} · ${label}`
}

function rowCountText(table) {
  return table.rowCount ? `${table.rowCount.toLocaleString('zh-CN')} 行` : '行数未知'
}

/** 有未保存草稿时离开要先确认：以前「返回工作台」/关标签都是静默丢弃（刷新反而保留草稿，口径不一致） */
function hasUnsavedDrafts() {
  return Number(dirtyCount.value || 0) > 0
}

let skipLeaveGuardOnce = false

function confirmLeaveWithDrafts(actionLabel = '离开画布') {
  if (!hasUnsavedDrafts()) return Promise.resolve(true)
  return new Promise((resolve) => {
    Modal.confirm({
      title: '还有未保存的改动',
      content: `${dirtyCount.value} 项改动还没保存，${actionLabel}会丢掉这些改动。可以点「继续编辑」回去保存，或点「放弃并离开」。`,
      okText: '放弃并离开',
      okType: 'danger',
      cancelText: '继续编辑',
      onOk: () => resolve(true),
      onCancel: () => resolve(false),
    })
  })
}

function handleBeforeUnload(event) {
  if (!hasUnsavedDrafts()) return undefined
  // 浏览器只允许显示通用文案；这里的作用是拦住误关标签页
  event.preventDefault()
  event.returnValue = ''
  return ''
}

async function backToWorkbench() {
  if (!(await confirmLeaveWithDrafts('返回工作台'))) return
  skipLeaveGuardOnce = true
  // view 只标识模块，首次进入画布的用户可能还没有任何已打开面板；返回时显式打开本体面板。
  router.push({ name: 'project-workbench', params: { projectId: projectId.value }, query: { panel: 'ontology.model' } })
}

onBeforeRouteLeave(async () => {
  if (skipLeaveGuardOnce) {
    skipLeaveGuardOnce = false
    return true
  }
  return confirmLeaveWithDrafts('离开画布')
})

/* ------------------------------------------------------------------ */
/* 生命周期                                                            */
/* ------------------------------------------------------------------ */

watch(activeTableKey, () => {
  fieldSearch.value = ''
  nextTick(() => {
    measure()
    bindObservers()
  })
})

const autoDeletingCompositionConflicts = ref(false)
const currentUnionConflictRules = computed(() => {
  const target = savedUnion.value?.target
  if (!target) return []
  return rules.value.filter(rule => (
    compositionConflictRuleIds.value.has(rule.id)
    && (rule.targets || []).some(item => item.className === target)
  ))
})
async function autoDeleteCompositionConflicts() {
  if (autoDeletingCompositionConflicts.value || !dataset.value?.ontologyId) return
  const conflicts = currentUnionConflictRules.value.slice()
  if (!conflicts.length) return
  autoDeletingCompositionConflicts.value = true
  try {
    const saved = conflicts.filter(rule => rule.mappingId)
    const local = conflicts.filter(rule => !rule.mappingId)
    for (const rule of saved) {
      await api.ontology.deleteMappingDefinition(
        projectId.value,
        dataset.value.ontologyId,
        rule.mappingId,
        { reason: '中间表已接管同一属性，系统自动删除被替代的原始表直连映射' },
      )
    }
    for (const rule of local) rule.removed = true
    await reload()
    message.success(`已由中间表自动接管 ${saved.length + local.length} 条旧直连映射`)
  } catch (error) {
    message.warning('中间表已保存，但旧直连自动删除失败；请刷新后重试或使用发布检查处理')
  } finally {
    autoDeletingCompositionConflicts.value = false
  }
}
watch([savedUnion, compositionConflictRuleIds], () => {
  if (savedUnion.value && compositionConflictRuleIds.value.size) {
    nextTick(() => autoDeleteCompositionConflicts())
  }
}, { flush: 'post' })
function onCompositionDatasetCreated(result) {
  message.success(`数据集「${result.dataset_name}」已生成，共 ${result.row_count} 行。可在数据来源中选用。`)
  void load({ keepView: true })
}


const unionEdit = ref(null)
const unionSaving = ref(false)
const columnDraft = ref(null)
function startUnionColumn(field = null) {
  const plan = savedUnion.value
  if (!plan || unionSaving.value) return
  if (field && !plan.sources.includes(field.tableKey)) { message.info('请从这张中间表的来源表拖入字段'); return }
  closeInspector()
  composeEdge.value = null
  let name = field?.name || ''
  if (name && plan.columns.some(c => c.name === name)) name = `${name}_2`
  columnDraft.value = { name, alias: field?.alias || '', description:'', type:field?.type || 'text', field }
}
async function submitUnionColumn() {
  const draft = columnDraft.value
  if (!draft || unionSaving.value) return
  try {
    const plan = addUnionColumn(savedUnion.value, draft.name, draft.type, draft.field, draft.description, draft.alias)
    if (await saveUnion(plan)) {
      columnDraft.value = null
      await nextTick()
      const box = worldRef.value?.querySelector('.mcv-union-fields')
      if (box) box.scrollTop = box.scrollHeight
    }
  } catch (e) { message.warning(e.message) }
}
const composeEdge = ref(null)
const unionPortPositions = ref(new Map())
const unionLoaded = ref(false)
const unionTargetClass = computed(() => {
  if (mappingFocus.value === 'object') return objectCard.value?.className || ''
  if (mappingFocus.value === 'table') {
    return compositionObjectForTable(composition.value, activeTableKey.value)?.className || ''
  }
  return ''
})
const unionScope = computed(() => (
  viewMode.value === 'table'
  && unionTargetClass.value
  && dataset.value?.ontologyId
) ? [projectId.value, dataset.value.ontologyId, unionTargetClass.value] : null)
function unionLayoutKey(name) {
  let hash = 2166136261
  for (const ch of name) hash = Math.imul(hash ^ ch.charCodeAt(0), 16777619)
  return `manual-union-v1-${name.slice(0,48)}-${hash>>>0}`
}
const unionTables = computed(() => (savedUnion.value?.sources || []).map(k=>dataset.value.tables.find(t=>t.key===k)))
function arrangeUnion(plan) {
  const [a] = plan.sources
  releaseCompositionPins()
  for (const key of plan.sources) compositionPinnedTables.add(key)
  const pos = cardPosition('table',a)
  let y = pos.y
  for (const [index, tableKey] of plan.sources.entries()) {
    if (index > 0) manualCardPositions.set(`t:${tableKey}`, { x: pos.x, y })
    // Cards might not be mounted yet when restoring a saved composition.
    const card = worldRef.value?.querySelector(`[data-canvas-card="${CSS.escape(`t:${tableKey}`)}"]`)
    const table = dataset.value.tables.find(t => t.key === tableKey)
    const estimatedHeight = 170 + Math.min(566, 24 * (table?.fields.length || 0))
    y += Math.max(card?.offsetHeight || 0, estimatedHeight) + 30
  }
  manualCardPositions.set(`o:${plan.target}`,{x:pos.x+790,y:pos.y})
  nextTick(fitView)
}
watch(unionScope, async (scope,old,onCleanup)=>{
  let live=true;onCleanup(()=>{live=false})
  releaseCompositionPins()
  snapshotCandidates.value = []
  savedUnion.value=null;columnDraft.value=null;unionEdit.value=null;composeEdge.value=null;unionLoaded.value=false
  if(!scope)return
  const [project,ontology,name]=scope
  try{
    const response=await api.ontology.getLayout(project,ontology,{view_key:unionLayoutKey(name)})
    if(!live)return
    const layout = response?.data || response
    const stored=layout?.nodes?.union
    if(stored && (![1,2].includes(stored.version) || stored.target!==name || !Array.isArray(stored.columns) || !(stored.sources?.length >= 2) || !stored.sources.every(k=>dataset.value.tables.some(t=>t.key===k)))){message.warning('合并草稿引用的对象或来源已变化');return}
    if(stored){
      const reconciled=reconcileUnionPlan(stored,dataset.value.tables,objectCard.value)
      if(reconciled.changed){
        await api.ontology.saveLayout(project,ontology,{nodes:{union:reconciled.plan}},unionLayoutKey(name))
        if (!live) return
        updateCompositionDraft(scope,reconciled.plan)
        const removed=reconciled.removedColumns.length+reconciled.removedConstants.length
        message.info(removed
          ? `已清理 ${removed} 个不再属于当前对象或来源表的中间表字段`
          : '已清理中间表中失效的来源字段')
      }
      savedUnion.value={kind:'union',...reconciled.plan,version:2}
      snapshotCandidates.value = reconciled.changed ? [] : (layout.composition_snapshots || [])
      arrangeUnion(savedUnion.value)
    }
    unionLoaded.value=true
  }catch{if(live)message.warning('合并草稿读取失败，请重新进入对象视图')}
},{immediate:true})
const unionCardKey = computed(() => unionScope.value && savedUnion.value
  ? `u:${JSON.stringify(unionScope.value)}`
  : null)
const unionPosition = computed(() => {
  if (!unionCardKey.value) return null
  const placed = manualCardPositions.get(unionCardKey.value)
  if (placed) return placed
  const source = cardPosition('table', savedUnion.value.sources[0])
  return { x: source.x + 350, y: source.y + 30 }
})
const unionPaths = computed(() => {
  const plan = savedUnion.value
  if (!plan || !objectCard.value || !unionPosition.value) return []
  const edges = []
  const fields = unionTables.value.map(t => new Map(t?.fields.map(f=>[f.name,f]) || []))
  const attrs = new Map(attributesOfCanvasObject(objectCard.value).map(a=>[a.name,a]))
  for (const c of plan.columns) {
    const p = unionPortPositions.value.get(c.name)
    if (!p) continue
    c.inputs.forEach((name, branch) => {
      const f = fields[branch]?.get(name)
      if (!f || fieldY[f.key] == null) return
      edges.push({id:JSON.stringify([c.name,branch]), name:c.name, branch, from:name, to:c.name, type:c.type,
        mode:c.inputRules?.[branch]?.mode || 'direct', d:curve(fieldX[f.key],fieldY[f.key],p.left,p.y)})
    })
    const attr = attrs.get(c.target)
    if (attr && attrY[attr.key] != null) edges.push({id:JSON.stringify([c.name,-1]), name:c.name, branch:-1, from:c.name, to:c.target, type:attr.type,
      mode:c.outputRule?.mode || 'direct', d:curve(p.right,p.y,attrX[attr.key],attrY[attr.key])})
  }
  return edges
})
function connectComposition(edge, sourceType) {
  if (unionSaving.value) { message.info('正在保存，请稍后再连接'); return }
  openCompositionEdge(edge)
  const rule = composeEdge.value.rule
  if (rule.mode === 'direct' && typeCompatibility(sourceType, edge.type) !== 'ok') rule.mode = 'type_cast'
  compositionAction({type:'save'})
}
function openCompositionEdge(edge) {
  closeInspector()
  const c = savedUnion.value.columns.find(c=>c.name === edge.name)
  const previous = edge.branch < 0 ? c.outputRule : c.inputRules?.[edge.branch]
  composeEdge.value = {...edge, rule:{...copyPlan(previous || {mode:'direct',params:{}}), sources:[{fieldName:edge.from}], targets:[{attributeName:edge.to}]}}
}
function compositionAction(action) {
  const edge = composeEdge.value
  if (!edge || unionSaving.value) return
  if (action.type === 'close') { composeEdge.value=null; return }
  if (action.type === 'mode') { edge.rule.mode=action.mode; edge.rule.params={}; return }
  if (action.type === 'param') { edge.rule.params[action.key]=action.value; return }
  if (action.type === 'compound-steps') {
    edge.rule.mode = 'compound'
    edge.rule.params = { steps: action.steps }
    return
  }
  if (!['save','unmap'].includes(action.type)) return
  const plan = copyPlan(savedUnion.value)
  const c = plan.columns.find(c=>c.name === edge.name)
  const rule = action.type === 'save' ? {mode:edge.rule.mode,params:edge.rule.params} : null
  if (edge.branch < 0) { c.target=rule ? edge.to : ''; c.outputRule=rule }
  else {
    c.inputs[edge.branch] = rule ? edge.from : null
    c.inputRules ??= Array(plan.sources.length).fill(null)
    c.inputRules[edge.branch]=rule
  }
  saveUnion(plan)
}
const canAppendSource = computed(() => savedUnion.value && unionLoaded.value && canvasCardImport.value?.kind === 'table' && !savedUnion.value.sources.includes(canvasCardImport.value.key))
function canDropUnion(table) {
  return unionLoaded.value && canvasCardImport.value?.kind === 'table' && canvasCardImport.value.key !== table.key && (!savedUnion.value || (canAppendSource.value && savedUnion.value.sources.includes(table.key)))
}
function dropUnion(table, kind) {
  const b = dataset.value.tables.find(t=>t.key === canvasCardImport.value?.key)
  canvasCardImport.value=null
  if (!b || !objectCard.value || unionSaving.value) return
  try {
    if (kind !== 'join') {
      const plan = savedUnion.value ? appendUnionSource(savedUnion.value,b) : createUnion(table,b,objectCard.value,rules.value)
      saveUnion(plan)
      return
    }
    const tables = savedUnion.value ? [...unionTables.value,b] : [table,b]
    const plan = {...(savedUnion.value || {version:2,kind:'join',target:objectCard.value.className,constants:{},columns:[]}), sources:tables.map(t=>t.key)}
    unionEdit.value = {key:Date.now(),tables,plan:copyPlan(plan)}
  } catch(e) { message.warning(e.message) }
}
function editUnion(suggested=''){
  if(!savedUnion.value || unionTables.value.some(t=>!t))return
  unionEdit.value={key:Date.now(),tables:unionTables.value,plan:JSON.parse(JSON.stringify(savedUnion.value)),suggested}
}
function removeUnion(){
  const scope=unionScope.value
  if(!scope || unionSaving.value)return
  const cardKey = unionCardKey.value
  Modal.confirm({title:'移除这个对象的合并草稿？',content: foldedSnapshot.value
    ? `这里只移除画布草稿；历史快照数据来源 #${foldedSnapshot.value.datasource_id} 不会被自动删除。逻辑同步不依赖该快照，建议在确认受影响映射后单独清理。`
    : '这里只移除画布草稿；已经保存的逻辑血缘和分支字段映射会保留。若要撤销合并结果，请先确认受影响的字段映射。',okText:'移除草稿',cancelText:'取消',onOk:async()=>{
    await api.ontology.saveLayout(scope[0],scope[1],{nodes:{}},unionLayoutKey(scope[2]))
    updateCompositionDraft(scope, null)
    manualCardPositions.delete(cardKey)
    releaseCompositionPins()
    if(unionScope.value===scope){savedUnion.value=null;unionEdit.value=null;composeEdge.value=null;columnDraft.value=null}
  }})
}
async function saveUnion(plan){
  const scope=unionScope.value;if(!scope || unionSaving.value)return
  try { validateUnion(plan) } catch(e) { message.warning(e.message); return }
  unionSaving.value=true
  try{
    await api.ontology.saveLayout(scope[0],scope[1],{nodes:{union:plan}},unionLayoutKey(scope[2]))
    updateCompositionDraft(scope, plan)
    if(unionScope.value!==scope)return
    const first=!savedUnion.value || savedUnion.value.sources.length !== plan.sources.length
    snapshotCandidates.value = []
    savedUnion.value=plan;unionEdit.value=null;composeEdge.value=null
    nextTick(measure)
    if(first)arrangeUnion(plan);message.success('已保存当前对象的合并草稿')
    return true
  }catch{message.error('合并草稿保存失败，请重试')}finally{unionSaving.value=false}
}
watch([editableTables, editableObjects], syncEditableCanvas, { flush: 'post' })
watch([fieldSearch, fieldStatusFilter, attrStatusFilter, onlyUnresolved], () => nextTick(measure))

watch([focusFieldKey, focusRuleId, focusAttrKey], () => {
  // 浮框位置是 computed 跟着行坐标走的，这里只需要重新量一次端口
  nextTick(measure)
  // 规则检查结果是针对「上一条规则」的：切到别的字段/属性后必须清掉，
  // 否则会一直显示旧结果（用户反馈 #2）。ruleId 同时作为渲染守卫，避免竞态回填。
  if (ruleCheck.running) {
    ruleCheck.running = false
  }
  ruleCheck.result = null
  ruleCheck.error = ''
  ruleCheck.ruleId = ''
})

// 换字段就作废上一条 AI 建议：不同字段的建议混着显示比没有更糟
watch(focusFieldKey, () => {
  resetFieldAdvice()
})

onMounted(async () => {
  try {
    showCanvasTip.value = window.localStorage.getItem('manual-canvas:hint-hidden') !== '1'
  } catch (error) {
    showCanvasTip.value = true
  }
  loadDoneTables()
  window.addEventListener('beforeunload', handleBeforeUnload)
  await load()
  if (!dataset.value) return
  // 深链：?table=xxx[&field=yyy] 或工作台老链接的 ?focus=table[::field]
  const focus = String(route.query.focus || '').trim()
  const [focusTable, focusFieldPart] = focus.includes('::') ? focus.split('::') : [focus, '']
  const queryTable = String(route.query.table || focusTable || '').trim()
  const queryField = String(route.query.field || focusFieldPart || '').trim()
  if (queryTable) {
    const table = dataset.value.tables.find(item => item.tableName.toLowerCase() === queryTable.toLowerCase())
    if (table) {
      // 深链是"打开某张表"，不是"停在投影"：走树里点表同一条路（进血缘 + 选中 + 必要时打开字段浮框）
      openTableInCanvas(table.key)
      if (queryField) {
        const field = table.fields.find(item => item.name.toLowerCase() === queryField.toLowerCase())
        if (field) focusQueueField(table, field)
      }
    }
  }
})

onBeforeUnmount(() => {
  stopCard()
  clearTimeout(measureTimer)
  stopAdvicePolling()
  window.removeEventListener('beforeunload', handleBeforeUnload)
  window.removeEventListener('mousemove', onPanMove)
  window.removeEventListener('mouseup', onPanEnd)
  window.removeEventListener('mousemove', onWireMove)
  window.removeEventListener('mouseup', onWireEnd)
  resizeObserver?.disconnect()
})
</script>

<style scoped>
/* 字号阶梯（本页唯一口径，2026-11-25 统一）：
   15 页面标题｜14 栏目标题·分组头｜13 表/对象/字段/属性名·卡片标题·顶栏统计
   12 副行（英文名·来源·说明）·指标·按钮｜11 chip·角标
   改动时只在这五档里选，别再出现 13px 的副行或 14px 的小按钮。 */
.mcv {
  position: fixed;
  inset: 0;
  display: flex;
  flex-direction: column;
  background: #f1f5f9;
  color: #1e293b;
  font-size: 13px;
  z-index: 900;
}
.mcv-mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }

/* 顶栏 */
.mcv-head {
  flex: none; display: flex; align-items: center; gap: 12px;
  height: 52px; padding: 0 14px;
  background: #fff; border-bottom: 1px solid var(--color-border);
}
.mcv-head-left { display: flex; align-items: center; gap: 12px; min-width: 0; }
.mcv-back {
  height: 30px; padding: 0 10px; border: 1px solid var(--color-border); border-radius: 6px;
  background: #fff; color: #475569; font-size: 12px; cursor: pointer;
}
.mcv-back:hover { border-color: #c7d2fe; color: #4338ca; }
.mcv-brand { display: flex; align-items: center; gap: 8px; }
.mcv-brand strong { display: block; font-size: 15px; color: #0f172a; }
.mcv-brand em { display: block; font-size: 12px; color: #94a3b8; font-style: normal; }
.mcv-source { display: flex; align-items: center; gap: 6px; height: 26px; padding: 0 9px; border: 1px solid var(--color-border); border-radius: 6px; background: #f8fafc; }
.mcv-source-dot { width: 6px; height: 6px; border-radius: 50%; background: #4f46e5; }
.mcv-source-name { color: #334155; font-size: 12px; }
.mcv-source-type { color: #94a3b8; font-size: 12px; }
.mcv-stats { display: flex; align-items: center; gap: 10px; min-width: 0; overflow: hidden; white-space: nowrap; color: #64748b; font-size: 13px; }
/* 顶栏里唯一的 antd 小按钮：默认 14px 会比周围的 13px 统计高出一头 */
.mcv-stats :deep(.ant-btn-sm) { height: 22px; padding: 0 8px; font-size: 12px; border-radius: 5px; }
/* 数字用等宽数字，跳动时不抖 */
.mcv-stat { font-variant-numeric: tabular-nums; }
.mcv-divider { width: 1px; height: 13px; background: var(--color-border); }
.mcv-stat.is-ok { color: #059669; }
.mcv-stat.is-un { color: #b45309; }
.mcv-stat.is-cf { color: #64748b; }
.mcv-stat.is-cf.is-active { color: #e11d48; font-weight: 600; }
.mcv-stat.is-ig { color: #94a3b8; }
/* 统计数字当筛选/跳转开关用（冲突、已忽略） */
.mcv-stat.is-click { cursor: pointer; }
.mcv-stat.is-click:hover { text-decoration: underline; }
.mcv-head-right { display: flex; align-items: center; gap: 8px; margin-left: auto; }
.mcv-dirty { color: #b45309; font-size: 13px; }
.mcv-text-btn { border: 0; background: transparent; color: #64748b; font-size: 13px; cursor: pointer; padding: 0 2px; }
.mcv-text-btn:hover { color: #e11d48; }
.mcv-btn {
  height: 30px; padding: 0 12px; border: 1px solid var(--color-border); border-radius: 6px;
  background: #fff; color: #475569; font-size: 12px; cursor: pointer;
}
.mcv-btn:hover { border-color: #c7d2fe; color: #4338ca; }
.mcv-btn.is-primary { background: #4f46e5; border-color: #4f46e5; color: #fff; }
.mcv-btn.is-primary:hover { background: #4338ca; }
.mcv-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.mcv-fatal { flex: 1; display: grid; place-content: center; gap: 10px; text-align: center; color: #475569; }

/* 三栏 */
.mcv-body { flex: 1 1 auto; min-height: 0; display: flex; }

/* 左侧队列 */
/* ───────── 初次加载的骨架屏 ───────── */
.mcv-body.is-skeleton { pointer-events: none; }
.mcv-skel-queue, .mcv-skel-tree { flex: none; width: var(--mcv-tree-width); padding: 12px 12px 0; background: #fff; border-right: 1px solid var(--color-border); }
.mcv-skel-tree { border-right: 0; border-left: 1px solid var(--color-border); }
.mcv-skel-main {
  flex: 1 1 auto; display: flex; flex-direction: column; align-items: center; padding: 14px 24px 0; min-width: 0;
  /* 和真实画布一样铺点阵底，别让下半页看着像空白 */
  background-image: radial-gradient(#e8eef6 1px, transparent 1px);
  background-size: 16px 16px;
}
.mcv-skel-tools { display: flex; align-items: center; justify-content: flex-end; gap: 8px; width: 100%; max-width: 960px; margin-bottom: 26px; }
.mcv-skel-tools i { width: 62px; height: 24px; border-radius: 6px; background: #eef2f7; }
.mcv-skel-tools b { width: 76px; height: 24px; border-radius: 6px; background: #e2e8f0; }
.mcv-skel-cards { display: flex; align-items: stretch; gap: 26px; width: 100%; max-width: 960px; }
.mcv-skel-card { flex: 1 1 0; padding: 10px 12px; border: 1px solid var(--color-border); border-radius: 10px; background: #fff; box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04); }
.mcv-skel-gap { flex: 0 0 96px; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 26px; }
.mcv-skel-gap .is-op { width: 54px; height: 22px; border-radius: 6px; border: 1px dashed #dbe3ee; background: #f8fafc; }
.mcv-skel-tip { margin: auto 0; color: #94a3b8; font-size: 13px; letter-spacing: 0.2px; }
.mcv-skel-sample { margin-top: auto; display: flex; align-items: center; gap: 12px; width: 100%; max-width: 960px; height: 34px; padding: 0 4px; border-top: 1px solid var(--color-border); }
.mcv-skel-sample b { color: #e2e8f0; font-size: 13px; font-weight: 600; }
.mcv-skel-sample i { width: 180px; height: 12px; border-radius: 5px; background: #f1f5f9; }
.mcv-skel-sample em { margin-left: auto; width: 90px; height: 10px; border-radius: 5px; background: #f1f5f9; }
.mcv-skel-row { display: flex; align-items: center; gap: 8px; height: 30px; }
.mcv-skel-row i.is-dot { width: 7px; height: 7px; border-radius: 50%; background: #e2e8f0; flex: none; }
.mcv-skel-row span.is-name { height: 9px; border-radius: 4px; background: #eef2f7; flex: 1 1 auto; }
.mcv-skel-row b.is-value { height: 9px; width: 34px; border-radius: 4px; background: #f1f5f9; flex: none; }
.mcv-skel-bar { border-radius: 5px; background: #eef2f7; }
.mcv-skel-bar.is-title { height: 12px; width: 72px; margin: 4px 0 12px; }
.mcv-skel-bar.is-search { height: 26px; margin-bottom: 10px; }
.mcv-skel-bar.is-head { height: 13px; width: 120px; margin: 2px 0 12px; }
/* 交错宽度，别像一排等长条 */
.mcv-skel-row:nth-child(3n) span.is-name { flex-basis: 62%; }
.mcv-skel-row:nth-child(4n) span.is-name { flex-basis: 78%; }
.mcv-skel-queue .mcv-skel-row span.is-name,
.mcv-skel-tree .mcv-skel-row span.is-name { background: #f1f5f9; }
/* 微光扫过 */
.mcv-body.is-skeleton .mcv-skel-card,
.mcv-body.is-skeleton .mcv-skel-tools i,
.mcv-body.is-skeleton .mcv-skel-tools b,
.mcv-body.is-skeleton .mcv-skel-sample i,
.mcv-body.is-skeleton .mcv-skel-sample em,
.mcv-body.is-skeleton .mcv-skel-gap .is-op,
.mcv-body.is-skeleton .mcv-skel-row span,
.mcv-body.is-skeleton .mcv-skel-row b,
.mcv-body.is-skeleton .mcv-skel-bar {
  background-image: linear-gradient(90deg, rgba(226, 232, 240, 0) 0%, rgba(226, 232, 240, 0.85) 50%, rgba(226, 232, 240, 0) 100%);
  background-size: 220% 100%;
  background-repeat: no-repeat;
  animation: mcv-shimmer 1.5s ease-in-out infinite;
}
.mcv-body.is-skeleton .mcv-skel-card { background-color: #fff; }
.mcv-body.is-skeleton .mcv-skel-row span.is-name,
.mcv-body.is-skeleton .mcv-skel-row b.is-value,
.mcv-body.is-skeleton .mcv-skel-bar { background-color: #f1f5f9; }
@keyframes mcv-shimmer {
  0% { background-position: 130% 0; }
  100% { background-position: -30% 0; }
}

.mcv-body {
  --mcv-tree-width: clamp(252px, 20vw, 328px);
  --mcv-tree-control-width: 26px;
  --mcv-tree-chevron-width: 22px;
  --mcv-tree-row-gap: 4px;
  --mcv-tree-row-inset: 7px;
  --mcv-tree-label-inset: calc(var(--mcv-tree-row-inset) + var(--mcv-tree-chevron-width) + var(--mcv-tree-row-gap));
  --mcv-tree-leaf-inset: calc(var(--mcv-tree-label-inset) + 14px);
}
.mcv-queue { flex: none; width: var(--mcv-tree-width); display: flex; flex-direction: column; background: #fff; border-right: 1px solid var(--color-border); }
.mcv-queue-head, .mcv-tree-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 8px; padding: 12px 12px 8px; }
.mcv-pane-title { color: #0f172a; font-size: 15px; font-weight: 650; }
.mcv-queue-progress, .mcv-tree-meta { margin-left: auto; color: #64748b; font-size: 12px; }
.mcv-search { padding: 0 10px 8px; }
.mcv-search :deep(.ant-input) { font-size: 13px; }
.mcv-queue-tools { display: flex; justify-content: flex-end; padding: 0 10px 6px; }
.mcv-queue-tools button {
  border: 0; background: transparent; color: #94a3b8; font-size: 12px; cursor: pointer; padding: 0;
}
.mcv-queue-tools button:hover { color: #4f46e5; }
.mcv-queue-list { flex: 1 1 auto; min-height: 0; overflow-y: auto; padding: 0 8px 12px; }
/* 左树：数据来源 → 表 → 字段，与右树「域 → 对象 → 属性」同高同序 */
.mcv-qgroup, .mcv-domain { margin-bottom: 8px; border: 1px solid var(--color-border); border-radius: 8px; overflow: hidden; }
.mcv-qgroup:focus-within, .mcv-domain:focus-within { border-color: #a5b4fc; }
.mcv-tree-node-text { flex: 1 1 auto; min-width: 0; display: grid; gap: 2px; line-height: 1.35; }
.mcv-tree-node-text > strong, .mcv-tree-node-sub, .mcv-queue-name, .mcv-object-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mcv-tree-node-sub { color: #64748b; font-size: 12px; font-weight: 400; }
.mcv-queue .mcv-pin-card, .mcv-tree .mcv-pin-card, .mcv-chevron-btn {
  flex: 0 0 var(--mcv-tree-control-width); display: inline-grid; place-items: center; width: var(--mcv-tree-control-width); height: 30px;
  font-size: 14px; color: #475569; border-radius: 6px;
}
.mcv-chevron-btn:hover, .mcv-chevron-btn:focus-visible { background: #e0e7ff; color: #4338ca; }
.mcv-qgroup-head {
  width: 100%; min-height: 54px; display: flex; align-items: center; gap: 6px; padding: 8px 9px;
  border: 0; background: #eef2ff; color: #1e293b;
  font-size: 14px; font-weight: 600; text-align: left; cursor: pointer;
}
.mcv-chevron { flex: 0 0 14px; color: #64748b; font-size: 14px; }
.mcv-qgroup-dot { flex: none; width: 6px; height: 6px; border-radius: 2px; background: #64748b; }
.mcv-qgroup-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 600; }
/* 两侧共享展开列，名称位置不随视图切换而变化。 */
.mcv-chevron-btn { flex-basis: var(--mcv-tree-chevron-width); width: var(--mcv-tree-chevron-width); }
.mcv-queue-row, .mcv-object-row {
  display: flex; align-items: center; min-height: 46px; gap: var(--mcv-tree-row-gap);
  padding: 5px var(--mcv-tree-row-inset); cursor: pointer;
}
.mcv-qtable + .mcv-qtable { border-top: 1px solid #eef2f7; }
.mcv-queue-row:hover { background: #f8fafc; }
.mcv-queue-row.is-active { background: #eef2ff; border-radius: 5px; }
.mcv-queue-name, .mcv-object-name { color: #1e293b; font-size: 13px; font-weight: 400; }
.mcv-queue-row.is-active .mcv-queue-name { color: #4338ca; }
.mcv-object-count { flex: none; color: #64748b; font-size: 12px; white-space: nowrap; }
.mcv-queue-action {
  flex: none; display: none; min-height: 28px; padding: 0 6px; border: 0; border-radius: 6px;
  background: #eef2ff; color: #4338ca; font-size: 12px; cursor: pointer;
}
.mcv-queue-row:is(:hover, :focus-within) .mcv-queue-action { display: inline-flex; align-items: center; }
.is-help { cursor: help; }
/* 字段和属性在父级名称的基础上再缩进一级。 */
.mcv-qfield, .mcv-tattr {
  position: relative; width: 100%; min-height: 40px; display: flex; align-items: center; gap: 7px;
  padding: 5px var(--mcv-tree-row-inset) 5px var(--mcv-tree-leaf-inset); cursor: pointer;
}
.mcv-qfield { border: 0; background: transparent; text-align: left; }
.mcv-qfield:hover { background: #f8fafc; }
.mcv-qfield.is-focus { background: #eef2ff; }
.mcv-qfield-main, .mcv-tattr-main { min-width: 0; flex: 1 1 auto; display: grid; line-height: 1.35; }
.mcv-qfield-name {
  color: #334155; font-size: 13px;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
/* 副行（字段英文名 / 属性来源）统一比主名小一档：同号会让一行读成两行并列的主信息 */
.mcv-qfield-alias, .mcv-tattr-sub { color: #64748b; font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
/* 「这段文本还能再结构化」标签：左栏与画布卡片共用同一套配色（JSON/日期/拆分/单位） */
.mcv-qhint, .mcv-row-hint {
  flex: none; padding: 0 4px; border-radius: 3px; font-size: 11px; line-height: 14px; white-space: nowrap;
}
.mcv-qhint { align-self: center; }
.mcv-row-hint { cursor: pointer; }
.mcv-row-hint:hover { text-decoration: underline; }
.mcv-qhint.is-json, .mcv-row-hint.is-json { background: #ede9fe; color: #6d28d9; }
.mcv-qhint.is-date, .mcv-row-hint.is-date { background: #e0f2fe; color: #0369a1; }
.mcv-qhint.is-split, .mcv-row-hint.is-split { background: #ecfdf5; color: #047857; }
.mcv-qhint.is-unit, .mcv-row-hint.is-unit { background: #fff7ed; color: #c2410c; }
/* 悬停时标签让位给「解析」：点一下直接进处理节点菜单 */
.mcv-qparse {
  display: none; flex: none; align-self: center; min-height: 26px; padding: 0 5px; border: 0; border-radius: 4px;
  background: #4f46e5; color: #fff; font-size: 11px; cursor: pointer;
}
.mcv-qfield:hover .mcv-qhint { display: none; }
.mcv-qfield:hover .mcv-qparse { display: inline-flex; align-items: center; }
.mcv-queue-empty { padding: 20px 0; color: #94a3b8; font-size: 13px; text-align: center; }

/* 画布 */
.mcv-main { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; }
.mcv-canvas {
  position: relative; flex: 1 1 auto; min-height: 0; overflow: hidden;
  background-color: #f8fafc;
  background-image: radial-gradient(#dbe3ef 1px, transparent 1px);
  background-size: 20px 20px;
  cursor: grab;
}
.mcv-canvas.is-panning { cursor: grabbing; }
.mcv-canvas.is-wiring { cursor: crosshair; }
.mcv-world { position: absolute; left: 0; top: 0; transform-origin: 0 0; will-change: transform; }
.mcv-wires { position: absolute; left: 0; top: 0; overflow: visible; pointer-events: none; }
.mcv-wires path { stroke-linecap: round; transition: opacity 0.15s ease, stroke-width 0.12s ease; }

/* 卡片 */
.mcv-card {
  position: absolute; background: #fff; border: 1px solid #e3e9f2; border-radius: 9px;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
  transition: box-shadow 0.15s ease;
  /* 不能 overflow:hidden：字段/属性圆点故意探出卡片 6px，裁掉后只剩半个圆点，拖不动也点不准 */
  overflow: visible;
}
.mcv-card-head { border-radius: 9px 9px 0 0; cursor: move; user-select: none; }
.mcv-card-stats { border-radius: 0; }
.mcv-newprop-row { border-radius: 0 0 9px 9px; }
.mcv-card.is-object { border-color: #dbe3ef; }
.mcv-card-head { display: flex; align-items: center; gap: 7px; padding: 7px 9px 5px; }
.mcv-split {
  flex: none; display: inline-flex; align-items: center; height: 20px; padding: 0 2px;
  border-radius: 5px; transition: background-color 0.12s ease;
}
.mcv-split:hover { background: #eef2ff; }
.mcv-split.is-disabled { opacity: 0.45; }
.mcv-split-main {
  border: 0; padding: 0 4px; background: transparent; color: #4f46e5; font-size: 12px; cursor: pointer;
}
.mcv-split-caret {
  border: 0; padding: 0 3px; background: transparent; color: #6366f1;
  font-size: 11px; line-height: 1; cursor: pointer;
}
.mcv-split-main:disabled, .mcv-split-caret:disabled { cursor: not-allowed; }
.mcv-card-icon { flex: none; display: inline-flex; align-items: center; justify-content: center; width: 22px; height: 22px; border-radius: 6px; font-size: 11px; color: #fff; }
.mcv-card-icon.is-table { background: #e2e8f0; color: #475569; }
.mcv-card-icon.is-object { background: #4f46e5; }
.mcv-card-title { min-width: 0; flex: 1 1 auto; display: grid; }
.mcv-card-title strong { color: #0f172a; font-size: 14px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mcv-card-title em { color: #64748b; font-size: 12px; font-style: normal; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mcv-icon-btn {
  flex: none; width: 22px; height: 22px; border: 1px solid transparent; border-radius: 5px;
  background: transparent; color: #94a3b8; font-size: 12px; cursor: pointer;
}
.mcv-icon-btn:hover { border-color: #c7d2fe; color: #4338ca; background: #f5f7ff; }
/* 对象卡：多表供数标记 + 切换对象的面板 */
.mcv-src-count {
  margin-left: 3px; padding: 0 4px; border-radius: 3px;
  background: #eef2ff; color: #4338ca; font-size: 11px; cursor: help;
}
.mcv-obj-picker { width: 268px; }
.mcv-obj-picker-head { color: #0f172a; font-size: 13px; font-weight: 600; }
.mcv-obj-picker-tip { margin: 3px 0 7px; color: #94a3b8; font-size: 12px; line-height: 1.5; }
.mcv-obj-select { width: 100%; }
.mcv-obj-select :deep(.ant-select-selector) { font-size: 12px; }
.mcv-obj-quick { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; margin-top: 8px; }
.mcv-obj-quick > span { color: #94a3b8; font-size: 11px; }
.mcv-obj-quick button {
  height: 19px; padding: 0 6px; border: 1px solid #e2e8f0; border-radius: 10px;
  background: #fff; color: #475569; font-size: 11px; cursor: pointer;
}
.mcv-obj-quick button:hover { border-color: #c7d2fe; color: #4338ca; }
.mcv-obj-quick button.is-on { border-color: #4f46e5; background: #eef2ff; color: #4338ca; }
.mcv-obj-reset {
  margin-top: 7px; height: 21px; padding: 0 7px; border: 0; border-radius: 5px;
  background: #f1f5f9; color: #64748b; font-size: 11px; cursor: pointer;
}
.mcv-obj-reset:hover { background: #e2e8f0; }
.mcv-card-stats { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 6px; padding: 0 9px 5px; }
.mcv-mini-stat { color: #94a3b8; font-size: 12px; }
.mcv-mini-stat.is-ok { color: #059669; }
.mcv-mini-stat.is-un { color: #b45309; }
.mcv-mini-stat.is-cf { color: #e11d48; }
.mcv-mini-stat.is-cf.is-muted { color: #cbd5e1; }
/* 统计数字本身是筛选开关：点一下只看这一类，再点取消（不弹出任何面板） */
.mcv-mini-stat.is-click {
  padding: 0 2px; border: 0; background: transparent; font: inherit; font-size: 12px;
  cursor: pointer; border-radius: 3px;
}
.mcv-mini-stat.is-click:hover { background: #f1f5f9; }
.mcv-mini-stat.is-click.is-on { background: #eef2ff; box-shadow: inset 0 -1.5px 0 currentColor; }
.mcv-multi { margin-left: auto; color: #64748b; }
.mcv-multi.is-on { color: #4338ca; background: #eef2ff; font-weight: 600; box-shadow: none; }
.mcv-field-search { flex: 1 1 100%; width: 100%; }
.mcv-field-search :deep(.ant-input) { font-size: 12px; border-radius: 5px; }
.mcv-card-body { max-height: 566px; overflow-y: auto; overscroll-behavior: contain; border-top: 1px solid #f1f5f9; padding-bottom: 3px; }

.mcv-row {
  position: relative; display: flex; align-items: center; gap: 5px;
  height: 24px; padding: 0 8px 0 10px; cursor: pointer;
  transition: background-color 0.12s ease, box-shadow 0.12s ease;
}
.mcv-row:hover { background: #f8fafc; }
.mcv-row.is-focus { background: #eef2ff; }
.mcv-row.is-ignored { opacity: 0.5; }
.mcv-row.is-suspect { background: #fff5f6; }
.mcv-row.is-drop { background: #e0e7ff; box-shadow: inset 0 0 0 2px #818cf8; }
.mcv-row.is-pickable:hover { background: #ecfdf5; }
.mcv-row.is-pending { background: #fdfaff; }
/* 多选：行首方框 + 选中底色（放在最后，压过冲突行的浅红底） */
.mcv-row.is-selected { background: #eef2ff; }
.mcv-row.is-selected .mcv-row-name { color: #4338ca; }
.mcv-check {
  flex: none; width: 11px; height: 11px; border: 1px solid #cbd5e1; border-radius: 3px;
  background: #fff; display: inline-flex; align-items: center; justify-content: center;
  font-size: 10px; line-height: 1; color: transparent;
}
.mcv-check.is-on { border-color: #4f46e5; background: #4f46e5; color: #fff; }
/* 对象行的左端口贴在 left:0，多选时给方框让出位置，别叠在圆点上 */
.mcv-row.is-attr.is-multi { padding-left: 24px; }
.mcv-check.is-on::after { content: '✓'; }
.mcv-other-src {
  flex: none; padding: 0 3px; border: 1px solid #bae6fd; border-radius: 3px;
  background: #f0f9ff; color: #0369a1; font-size: 11px; line-height: 13px;
}
.mcv-pending {
  flex: none; padding: 0 4px; border: 1px dashed #e879f9; border-radius: 3px;
  color: #a21caf; font-size: 11px; line-height: 14px;
}
.mcv-key { flex: none; width: 10px; color: #f59e0b; font-size: 11px; font-weight: 700; }
.mcv-row-name { flex: none; max-width: 122px; color: #1e293b; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mcv-row-name.is-attr-name { font-family: inherit; max-width: 100px; }
.mcv-row-alias { flex: 1 1 auto; min-width: 0; color: #64748b; font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mcv-row-alias.is-code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; color: #64748b; max-width: 78px; }
.mcv-row-type { flex: none; max-width: 54px; color: #64748b; font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mcv-method { flex: none; max-width: 62px; font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
/* 已存库但后端没编译出可执行规则：画布上不能继续显示成"正常已映射" */
.mcv-rule-missing {
  flex: none; padding: 0 4px; border-radius: 3px; background: #fffbeb;
  border: 1px solid #fde68a; color: #b45309; font-size: 11px; line-height: 13px;
}

.mcv-port {
  position: absolute; top: 50%; width: 11px; height: 11px; margin-top: -5.5px;
  border: 2px solid #cbd5e1; border-radius: 50%; background: #fff; cursor: crosshair; z-index: 4;
}
.mcv-port.is-right { right: 0; }
.mcv-port.is-left { left: 0; }
.mcv-port:hover { transform: scale(1.3); }
/* 业务关系的连接点：空心靛蓝，和"字段-属性映射"的实心点区分开 */
.mcv-port.is-rel {
  right: 0; width: 9px; height: 9px; margin-top: -4.5px;
  border: 2px solid #818cf8; background: #fff; cursor: pointer; z-index: 5;
}
.mcv-port.is-rel:hover, .mcv-port.is-rel.is-hover {
  transform: none; background: #818cf8; box-shadow: 0 0 0 3px rgba(129, 140, 248, 0.18);
}
.mcv-row.is-attr { padding-right: 18px; }
.mcv-row.is-attr .mcv-row-name { flex-shrink: 1; min-width: 0; }
.mcv-port.is-ok { border-color: #10b981; background: #10b981; }
.mcv-port.is-un { border-color: #f59e0b; }
.mcv-port.is-cf { border-color: #f43f5e; background: #f43f5e; }
.mcv-port.is-ig { border-color: #cbd5e1; }

.mcv-newprop-row { flex: none; display: flex; flex-wrap: wrap; gap: 6px; padding: 6px 8px; border-top: 1px solid #f1f5f9; }
.mcv-pin-card { flex: none; display: inline-grid; place-items: center; width: 18px; height: 18px; padding: 0; border: 1px solid transparent; border-radius: 4px; background: transparent; color: #475569; line-height: 16px; cursor: pointer; }
.mcv-pin-card:hover, .mcv-pin-card:focus-visible, .mcv-pin-card[aria-pressed='true'] { color: #4338ca; background: #eef2ff; border-color: #c7d2fe; }
.mcv-pin-card.is-danger:hover { color: #b91c1c; background: #fef2f2; border-color: #fecaca; }
.canvas-tip-trigger { display: inline-flex; align-items: center; }
.mcv-newprop {
  flex: 1 1 auto; height: 26px; border: 1px dashed #cbd5e1; border-radius: 6px;
  display: flex; align-items: center; justify-content: center; color: #94a3b8; font-size: 12px;
}
.mcv-derived {
  flex: none; height: 26px; padding: 0 8px; border: 1px dashed #f0abfc; border-radius: 6px;
  background: #fff; color: #a21caf; font-size: 12px; cursor: pointer;
}
.mcv-derived:hover { background: #fdf4ff; }
.mcv-newprop.is-drop { border-color: #4f46e5; color: #4338ca; background: #eef2ff; }

.mcv-object-empty { padding: 16px; display: grid; gap: 6px; justify-items: start; }
.mcv-object-empty strong { color: #0f172a; font-size: 13px; }
.mcv-object-empty p { margin: 0; color: #94a3b8; font-size: 12px; line-height: 1.5; }
.mcv-object-empty-actions { display: flex; align-items: center; gap: 6px; margin-top: 2px; }

/* 处理节点 */
.mcv-op {
  position: absolute; height: 38px; padding: 4px 8px; background: #fff; border: 1px solid #e8eef6;
  border-radius: 7px; box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04); cursor: pointer; overflow: hidden;
  transition: box-shadow 0.12s ease, border-color 0.12s ease;
}
.mcv-op:hover { box-shadow: 0 4px 10px -6px rgba(15, 23, 42, 0.32); }
.mcv-op.is-selected { border-color: #4f46e5; box-shadow: 0 0 0 2px #e0e7ff; }
.mcv-op-head { display: flex; align-items: center; gap: 5px; line-height: 14px; }
.mcv-kind { flex: none; padding: 0 4px; border-radius: 3px; color: #fff; font-size: 11px; line-height: 14px; }
.mcv-op-name { color: #334155; font-size: 12px; font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mcv-op-note { margin-top: 1px; line-height: 13px; color: #64748b; font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

/* 关联对象 */
.mcv-related {
  transition: border-color 0.12s ease, box-shadow 0.12s ease, transform 0.12s ease;
  position: absolute; height: 50px; display: flex; align-items: center; padding: 0 9px;
  background: #fff; border: 1px solid #e2e8f0; border-radius: 7px; cursor: pointer; overflow: hidden;
}
.mcv-related:hover { border-color: #a5b4fc; }
.mcv-related.is-out { border-color: #c7d2fe; background: #f5f7ff; }
.mcv-related.is-in { border-color: #fde68a; background: #fffbeb; }
.mcv-related.is-more { border-style: dashed; border-color: #e2e8f0; background: #fff; }
.mcv-related-text { min-width: 0; display: grid; gap: 1px; line-height: 14px; }
.mcv-related-type { color: #475569; font-size: 11px; }
.mcv-related-name { color: #1e293b; font-size: 13px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mcv-related-predicate { color: #4338ca; font-weight: 500; }
.mcv-related.is-in .mcv-related-predicate { color: #92400e; }
.mcv-related-hint { color: #64748b; font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

/* 浮层 */
.mcv-ctx { position: absolute; left: 12px; top: 10px; display: flex; align-items: center; gap: 6px; max-width: calc(100% - 24px); }
/* 上一张 / 下一张：切表不必回左栏找 */
.mcv-nav {
  display: flex; align-items: center; gap: 2px; height: 30px; padding: 0 4px;
  background: rgba(255, 255, 255, 0.94); border: 1px solid var(--color-border); border-radius: 7px;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.05);
}
.mcv-nav button {
  width: 22px; height: 22px; border: 0; border-radius: 5px; background: transparent;
  color: #64748b; font-size: 14px; line-height: 1; cursor: pointer;
}
.mcv-nav button:hover:not(:disabled) { background: #eef2ff; color: #4338ca; }
.mcv-nav button:disabled { color: #e2e8f0; cursor: not-allowed; }
.mcv-nav span { min-width: 46px; text-align: center; color: #64748b; font-size: 12px; font-variant-numeric: tabular-nums; }
.mcv-ctx-chip {
  min-width: 0; overflow: hidden; white-space: nowrap; display: inline-flex; align-items: center; gap: 6px; height: 30px; padding: 0 10px;
  background: rgba(255, 255, 255, 0.94); border: 1px solid var(--color-border); border-radius: 7px;
  color: #475569; font-size: 13px; box-shadow: 0 1px 2px rgba(15, 23, 42, 0.05);
}
.mcv-ctx-chip em { padding: 0 4px; border-radius: 3px; background: #f1f5f9; color: #64748b; font-size: 11px; font-style: normal; }
.mcv-ctx-chip b { color: #cbd5e1; font-weight: 400; }
.mcv-ctx-stat { color: #94a3b8; }
.mcv-ctx-done { padding: 0 5px; border-radius: 4px; background: #ecfdf5; color: #047857; font-size: 12px; }

.mcv-tools { position: absolute; right: 12px; top: 10px; display: flex; gap: 6px; }
.mcv-tool {
  height: 30px; padding: 0 10px; border: 1px solid var(--color-border); border-radius: 6px;
  background: #fff; color: #475569; font-size: 13px; cursor: pointer; box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
}
.mcv-tool:hover:not(:disabled) { border-color: #a5b4fc; color: #4338ca; }
.mcv-tool:disabled { opacity: 0.45; cursor: not-allowed; }
.mcv-caret { margin-left: 4px; font-size: 11px; color: #818cf8; }
.mcv-tool.is-help { width: 28px; padding: 0; color: #94a3b8; font-weight: 600; }
.mcv-tool.is-help:hover { color: #4338ca; }

/* 下拉菜单与帮助气泡都渲染到 body，得用 :global */
:global(.mcv-menu-pop .ant-dropdown-menu) { padding: 4px; }
:global(.mcv-menu-pop .ant-dropdown-menu-item) { padding: 7px 10px; border-radius: 6px; line-height: 1.4; }
:global(.mcv-menu-title) { color: #334155; font-size: 12px; font-weight: 500; }
:global(.mcv-menu-desc) { margin-top: 2px; color: #94a3b8; font-size: 12px; }
:global(.mcv-help) { max-width: 300px; }
:global(.mcv-help-row) { padding: 6px 0; }
:global(.mcv-help-row + .mcv-help-row) { border-top: 1px dashed #eef2f7; }
:global(.mcv-help-row b) { display: block; color: #0f172a; font-size: 12px; }
:global(.mcv-help-row p) { margin: 2px 0 0; color: #64748b; font-size: 12px; line-height: 1.6; }
.mcv-tool.is-accent { border-color: #c7d2fe; color: #4338ca; background: #f5f7ff; }
.mcv-tool.is-warn.has-issue { border-color: #fecdd3; color: #be123c; background: #fff1f2; }
.mcv-tool.is-primary { background: #4f46e5; border-color: #4f46e5; color: #fff; }
.mcv-tool.is-primary:hover { background: #4338ca; color: #fff; }

.mcv-pickbar {
  /* 放底部中间：顶部是工具栏，压上去两边都读不清 */
  position: absolute; left: 50%; bottom: 46px; transform: translateX(-50%);
  display: flex; align-items: center; gap: 10px; height: 28px; padding: 0 8px 0 12px;
  background: #0f172a; border-radius: 14px; color: #e2e8f0; font-size: 13px; box-shadow: 0 6px 16px -8px rgba(15, 23, 42, 0.5);
}
.mcv-pickbar button { height: 20px; padding: 0 8px; border: 0; border-radius: 10px; background: #4f46e5; color: #fff; font-size: 12px; cursor: pointer; }

.mcv-tip {
  position: absolute; left: 50%; bottom: 44px; transform: translateX(-50%);
  display: flex; align-items: center; gap: 10px; max-width: 620px;
  padding: 6px 8px 6px 12px; background: #1e293b; border-radius: 16px;
  color: #e2e8f0; font-size: 12px; line-height: 1.5;
  box-shadow: 0 8px 20px -10px rgba(15, 23, 42, 0.55);
}
.mcv-tip button {
  flex: none; width: 18px; height: 18px; border: 0; border-radius: 50%;
  background: rgba(255, 255, 255, 0.12); color: #cbd5e1; font-size: 12px; line-height: 1; cursor: pointer;
}
.mcv-tip button:hover { background: rgba(255, 255, 255, 0.22); color: #fff; }

/* 多选操作条：深色药丸，和「拆分/合并」的选择条同一套 */
.mcv-selbar {
  position: absolute; left: 50%; bottom: 44px; transform: translateX(-50%);
  display: flex; align-items: center; gap: 6px; height: 32px; padding: 0 6px 0 12px;
  background: #1e293b; border-radius: 16px; color: #e2e8f0; font-size: 12px;
  box-shadow: 0 10px 24px -12px rgba(15, 23, 42, 0.65); z-index: 4; white-space: nowrap;
}
.mcv-selbar-count { color: #cbd5e1; }
.mcv-selbar-btn {
  height: 22px; padding: 0 9px; border: 0; border-radius: 11px;
  background: rgba(255, 255, 255, 0.12); color: #e2e8f0; font-size: 12px; cursor: pointer;
}
.mcv-selbar-btn:hover:not(:disabled) { background: rgba(255, 255, 255, 0.22); }
.mcv-selbar-btn:disabled { opacity: 0.4; cursor: not-allowed; }
.mcv-selbar-btn.is-primary { background: #4f46e5; color: #fff; }
.mcv-selbar-btn.is-primary:hover:not(:disabled) { background: #4338ca; }
.mcv-selbar-btn.is-ghost { background: transparent; color: #94a3b8; }
.mcv-selbar-btn.is-ghost:hover { color: #e2e8f0; background: rgba(255, 255, 255, 0.1); }
.mcv-selbar-split { width: 1px; height: 12px; background: rgba(255, 255, 255, 0.18); }
.mcv-selbar-close {
  width: 18px; height: 18px; border: 0; border-radius: 50%;
  background: rgba(255, 255, 255, 0.12); color: #cbd5e1; font-size: 12px; line-height: 1; cursor: pointer;
}
.mcv-selbar-close:hover { background: rgba(255, 255, 255, 0.24); color: #fff; }

.mcv-legend {
  position: absolute; left: 12px; bottom: 10px; display: flex; align-items: center; gap: 4px 8px; flex-wrap: wrap; max-width: calc(100% - 150px);
  min-height: 28px; padding: 0 10px; background: rgba(255, 255, 255, 0.94);
  border: 1px solid var(--color-border); border-radius: 7px; color: #64748b; font-size: 12px;
}
.mcv-legend-item { display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; }
.mcv-legend-item i { width: 6px; height: 6px; border-radius: 50%; }
.mcv-legend-item i.is-ok { background: #10b981; }
.mcv-legend-item i.is-un { background: #f59e0b; }
.mcv-legend-item i.is-cf { background: #f43f5e; }
.mcv-legend-split { width: 1px; height: 11px; background: var(--color-border); }
/* 关系解释气泡：中文长句要限宽，否则一条横穿画布 */
:global(.mcv-rel-tip .ant-tooltip-inner) { max-width: 260px; line-height: 1.6; font-size: 13px; }
/* 冲突原因气泡：一条冲突一行，别挤成一坨 */
:global(.mcv-conflict-tip .ant-tooltip-inner) { max-width: 340px; line-height: 1.65; font-size: 12px; white-space: pre-line; }
.mcv-legend-ring { width: 7px; height: 7px; border: 1.5px solid #818cf8; border-radius: 50%; background: #fff; }
.mcv-legend-line { width: 14px; height: 0; border-top: 2px solid transparent; }
.mcv-legend-line.is-dashed { border-top-style: dashed; }


.mcv-zoom {
  position: absolute; right: 12px; bottom: 10px; display: flex; align-items: center;
  height: 28px; background: #fff; border: 1px solid var(--color-border); border-radius: 7px; overflow: hidden;
}
.mcv-zoom button { width: 26px; height: 26px; border: 0; background: transparent; color: #64748b; font-size: 12px; cursor: pointer; }
.mcv-zoom button:hover { background: #f1f5f9; color: #4338ca; }
.mcv-zoom span { min-width: 38px; text-align: center; color: #94a3b8; font-size: 12px; }

/* 右树 */
.mcv-tree { flex: none; width: var(--mcv-tree-width); display: flex; flex-direction: column; background: #fff; border-left: 1px solid var(--color-border); }
.mcv-tree-hint { padding: 0 12px 8px; color: #64748b; font-size: 12px; }
.mcv-tree-body { flex: 1 1 auto; min-height: 0; overflow-y: auto; padding: 0 8px 12px; }
.mcv-tree-actions { display: flex; gap: 6px; padding: 0 12px 6px; }
.mcv-domain-toolbar { display: flex; align-items: center; gap: 2px; padding-right: 7px; background: #eef2ff; }
.mcv-domain-head {
  flex: 1; min-width: 0; min-height: 54px; display: flex; align-items: center; gap: 6px; padding: 8px 0 8px 9px;
  border: 0; background: #eef2ff; color: #1e293b; font-size: 14px; font-weight: 600; text-align: left; cursor: pointer;
}
.mcv-domain-dot { flex: none; width: 6px; height: 6px; border-radius: 2px; }
.mcv-domain-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 600; }
.mcv-object-row:hover { background: #f8fafc; }
.mcv-object-row.is-current { background: #f5f7ff; }
.mcv-chevron-btn { border: 0; background: transparent; cursor: pointer; padding: 0; }
.mcv-tree-attr-actions { flex: none; display: grid; grid-template-columns: repeat(2, 26px); gap: 3px; }
.mcv-tree-attr-actions .is-danger { grid-column: 2; }
.mcv-tattr:hover { background: #f8fafc; }
.mcv-tattr.is-drop { background: #e0e7ff; }
.mcv-tattr-dot { position: absolute; inset-inline-start: calc(var(--mcv-tree-leaf-inset) - 13px); width: 6px; height: 6px; border-radius: 50%; background: #cbd5e1; }
.mcv-tattr-dot.is-un { background: #f59e0b; }
.mcv-tattr-dot.is-cf { background: #f43f5e; }
.mcv-tattr-name { color: #334155; font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mcv-tattr-pk { margin-left: 3px; color: #f59e0b; font-size: 11px; font-style: normal; }
.mcv-tree-empty { padding: 20px 0; color: #94a3b8; font-size: 13px; text-align: center; }

.mcv-link { border: 0; background: transparent; color: #4f46e5; font-size: 12px; cursor: pointer; padding: 0 0 0 4px; }

/* 第二个 TAB：映射规则（既有规则画布占满内容区，不再另开一个页面） */

/* 左侧数据来源树的表行右键菜单（数据行过滤入口） */
.mcv-menu-backdrop { position: fixed; inset: 0; z-index: 1200; background: transparent; }
.mcv-row-menu {
  position: fixed;
  z-index: 1201;
  min-width: 168px;
  padding: 4px;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
  background: #fff;
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.14);
}
.mcv-row-menu button {
  display: block;
  width: 100%;
  padding: 6px 10px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #334155;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}
.mcv-row-menu button:hover { background: #f1f5f9; }


/* ---------------- 模式切换条 ---------------- */
.mcv-main { container-type: inline-size; }
.mcv-modebar {
  flex: none; display: flex; align-items: center; gap: 10px;
  padding: 6px 12px; background: #fff; border-bottom: 1px solid var(--color-border);
}
.mcv-modes { display: flex; gap: 2px; padding: 2px; background: #f1f5f9; border-radius: 8px; }
.mcv-mode {
  height: 28px; padding: 0 12px; border: 0; border-radius: 6px; background: transparent;
  color: #64748b; font-size: 13px; cursor: pointer; transition: color .12s ease, background .12s ease;
}
.mcv-mode:hover { color: #334155; }
.mcv-mode.is-on { background: #fff; color: #4338ca; font-weight: 600; box-shadow: 0 1px 2px rgba(15, 23, 42, .08); }
.mcv-mode-hint { min-width: 0; color: #94a3b8; font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mcv-mode-meta { margin-left: auto; flex: none; color: #475569; font-size: 12px; }
.mcv-mode-back {
  flex: none; height: 28px; padding: 0 8px; border: 1px solid #e2e8f0; border-radius: 6px;
  background: #fff; color: #64748b; font-size: 12px; cursor: pointer;
}
.mcv-mode-back:hover { border-color: #c7d2fe; color: #4338ca; }

.mcv-focus-modes { display:flex; align-items:center; gap:5px; flex:none; color:#64748b; font-size: 12px; }
.mcv-focus-modes button { height: 28px; padding:0 8px; border:1px solid #e2e8f0; border-radius:5px; background:#fff; color:#64748b; font-size: 12px; cursor:pointer; }
.mcv-focus-modes button.is-on { border-color:#a5b4fc; background:#eef2ff; color:#3730a3; font-weight:600; }
@media (max-width:850px) { .mcv-mode-hint { display:none; } .mcv-modebar { flex-wrap:wrap; } }

@container (max-width: 860px) {
  .mcv-tools { top: 46px; }
  .mcv-modebar { flex-wrap: wrap; }
  .mcv-tip, .mcv-pickbar, .mcv-selbar { bottom: 64px; }
}

.mcv-union-drop{position:absolute;inset:0;z-index:3;width:100%;border:2px dashed #6055c9;border-radius:8px;background:#f3f1ff;color:#443b9d;font-weight:600}.mcv-card-head:has(.mcv-union-drop){position:relative}.mcv-union-node{z-index:4;border-color:#9288df}.mcv-union-note,.mcv-union-field{padding:4px 12px}.mcv-union-note{color:#6654a9}.mcv-union-fields{max-height:220px;overflow:auto;overscroll-behavior:contain}.mcv-union-field{display:flex;justify-content:space-between;gap:8px}.mcv-union-field span{overflow:hidden;text-overflow:ellipsis}.mcv-union-field button{color:#6557bf;border:0;background:none;cursor:crosshair}
.mcv-merge-zones{position:absolute;inset:0;z-index:8;display:grid;grid-auto-rows:1fr;border-radius:8px;overflow:hidden}.mcv-merge-zones button,.mcv-append{border:1px dashed #7464ba;background:#f3f1ff;color:#49379b;font-weight:600}.mcv-merge-zones button:hover{background:#ded8ff}.mcv-append{padding:12px;text-align:center}.mcv-union-field{height:26px;box-sizing:border-box;align-items:center;padding:0 4px}.mcv-union-field small{margin-left:auto;color:#667085}.mcv-compose-port{color:#6557bf;flex-shrink:0}.mcv-union-column{display:flex;gap:6px;min-width:0}.mcv-union-column small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.mcv-union-field>small,.mcv-union-field>button{flex-shrink:0}
.mcv-edge-settings{position:absolute;right:10px;top:54px;z-index:9;display:flex;flex-direction:column;width:min(340px,calc(100% - 20px));max-height:calc(100% - 105px);background:white;border:1px solid #d9d6ed;border-radius:8px;box-shadow:0 4px 18px #27335b24;overflow:hidden}.mcv-edge-settings header{display:flex;align-items:center;justify-content:space-between;padding:7px 12px;border-bottom:1px solid #e7e8ef}.mcv-edge-settings header button{border:0;background:none;cursor:pointer}.mcv-edge-settings :deep(.ci-embedded){min-height:0}.mcv-column-form{display:flex;gap:4px;flex-wrap:wrap;padding:5px}.mcv-column-form input{width:100%}.mcv-column-form input,.mcv-column-form select{border:1px solid #cbd5e1;border-radius:4px;padding:3px 5px}
</style>
