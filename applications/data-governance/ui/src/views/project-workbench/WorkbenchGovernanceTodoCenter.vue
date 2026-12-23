<template>
  <a-modal
    :open="open"
    :width="compactCheck ? 'min(640px, calc(100vw - 32px))' : 'min(1240px, calc(100vw - 48px))'"
    :footer="null"
    :centered="activeTopTab === 'check'"
    :destroy-on-close="false"
    wrap-class-name="workbench-governance-todo-modal"
    @update:open="$emit('update:open', $event)"
  >
    <!-- 用户 2026-10-10：**顶级 TAB「发布检查 / 版本与发布」**，且**与弹框标题同一行**（不另起一行）。
         以前「版本与发布」是另一个独立弹框且没有任何主入口（只有变更待办里的旁路），
         而本弹框里那句"请在「版本与变更」中确认后发布"点了没反应 —— 合并成一个宿主、两个顶级 TAB。
         用户同日二次要求：用系统统一的**胶囊式** TAB（共享件 WorkbenchSegmentedTabs：
         浅灰轨道 + 白色选中胶囊，与「资料库/知识资产/技能与工具/大模型配置」同款）；
         三次要求：**放进标题这一行**（省掉一整行高度）——
         因此这里不再用 `.governance-top-tabs-wrap` 那层居中容器，改为标题 flex 行内的第二项。 -->
    <template #title>
      <div class="governance-todo-title">
        <strong>{{ $t('本体发布') }}</strong>
        <WorkbenchSegmentedTabs
          :model-value="activeTopTab"
          size="sm"
          :options="topTabOptions"
          :aria-label="$t('本体发布')"
          @change="$emit('update:activeTopTab', $event)"
        />
      </div>
    </template>

    <div v-show="activeTopTab === 'check'" class="governance-todo-body">
      <section class="governance-todo-topbar" :class="{ 'is-compact': compactCheck }" :aria-label="$t('待办工具栏')">
        <div class="governance-todo-check-note" :class="{ 'is-warning': checkState?.status === 'failed' }" role="status">
          <strong>{{ checkStatusText }}</strong>
          <span v-if="checkState?.status === 'failed' && checkState.error">{{ checkState.error }}</span>
          <span v-if="checkState?.checked_at">{{ $t('上次检查') }} {{ new Date(checkState.checked_at).toLocaleString() }}</span>
        </div>
        <div class="governance-todo-check-actions">
          <a-button v-if="batchAiItems.length && (!checkState || checkState.status === 'current')" size="small" @click="$emit('batch-ai', batchAiItems)">
            <AiSparkleIcon /> {{ $t('AI 批量处理') }}（{{ batchAiItems.length }}）
          </a-button>
          <a-button type="primary" size="small" :loading="loading" @click="$emit('refresh')">
            {{ loading ? $t('检查中…') : $t('运行发布检查') }}
          </a-button>
        </div>
      </section>
      <p v-if="activeAi" class="governance-todo-ai-note">{{ $t('项目内可能仍有 AI 在建模，检查结果可能反映尚未完成的工作稿') }}</p>

      <a-alert v-if="pendingCandidateVersion" :type="['blocked','failed'].includes(pendingCandidatePhase) ? 'warning' : 'info'" show-icon>
        <template #message>{{ $t('待提交版本 {0}', [pendingCandidateVersion]) }} · {{ candidateStatusHint }}</template>
        <template #action><a-button size="small" @click="$emit('view-candidate')">{{ $t('查看版本记录') }}</a-button></template>
      </a-alert>

      <!-- 用户 2026-09-30：**顶部「还差 N 步即可发布」整栏删掉**（左栏概览已给结论与各率；
           "为什么不能发布"改由底部「发布本体版本」的 tips 说明，见 footer）。 -->

      <!-- 用户 2026-09-30：「第二栏（分类筛选）」去掉 —— 它和顶部步骤条、下面处置状态构成多层筛选，
           且"全部 N"与状态栏的"全部 N"重复；分类信息在每行的标题与标签里已经表达清楚。
           现在全弹框只有一层筛选：处置状态（待处理 / 已忽略 / 全部）。 -->
      <!-- 用户 2026-10-16：右栏「AI 处理」点了没反应 —— 根因是下面这个 `<a-spin :spinning="loading">`
           在加载中给内容加 `.ant-spin-blur{pointer-events:none}`，把**整块（列表 + 右栏动作）**变成不可点；
           大项目刷新一次要几十秒，用户看到的就是"按钮点不了"（其实按钮 disabled=false）。
           处理见样式里的 `.governance-todo-body :deep(.ant-spin-blur)`：保留 loading 视觉，但把交互放回来
           —— 页面用的是已渲染的那份数据，点已有条目的动作是安全的。 -->
      <a-spin v-if="!checkState || checkState.status === 'current'" :spinning="loading">
        <!-- 工具栏（搜索 + 处置状态筛选）必须常驻：此前整个布局以 `visibleItems.length` 为前提，
             全部待办都被忽略（或筛选结果为空）时，连"已忽略 / 全部"标签一起被摘掉 →
             用户既看不到列表也切不回来（2026-09-21 真机）。空态改为只作用于列表体。 -->
        <div :class="['governance-todo-layout', { 'without-items': !items.length }]">
          <!-- 左栏（用户 2026-09-30 拍板三栏布局）：**概览** —— 分数与各种"率/完成度"用大号数字显眼展示，
               不再挤在顶部一条线上。 -->
          <aside class="governance-overview" :aria-label="$t('建模概览')">
            <!-- 用户 2026-10-14（本轮拍板，选"彻底删掉分数"）：「建模质量 89 分没有任何意义 ——
                 用户看不懂，也不知道分怎么来的，其实用户知道要处理什么问题就够了」
                 ⇒ 左栏**不再显示总分**（分数与蛛网图都没了：蛛网图那几个维度是平台内部口径）。
                 多维度几何口径仍保留在 `workbenchQualityRadar.js`（`WorkbenchModelingReportPanel` 那张图在用）。
                 这里只留"要处理什么"（阻断项）与三个**用户看得懂、能指导下一步**的比率。 -->
            <div class="governance-overview-actions">
              <div v-if="blockingCount > 0" class="governance-overview-todo is-blocking">
                <span>{{ $t('还要处理') }}</span>
                <strong>{{ blockingCount }}</strong>
                <span>{{ $t('项工作稿阻断') }}</span>
              </div>
              <div v-else-if="!checkState || checkState.status === 'current'" class="governance-overview-todo is-ready">
                <span>{{ $t('工作稿检查通过') }}</span>
              </div>
            </div>
            <!-- 用户 2026-10-14：「把'源侧还有 N 张表没定唯一标识'从画布托盘里解放出来，放进发布检查左栏」——
                 它是**建议级**（不影响本体发布，但同步会因缺身份规则失败），所以单独一条、文案写给用户看，
                 并把入口指到「数据来源」（那里能逐张确认，或在数据来源行一键全部采纳）。
                 ⚠️ 与右栏「对象·阻断：N 个对象的唯一标识需要处理」是**两个维度**：那条是本体对象，这条是源表。 -->
            <div v-if="sourceIdentityPendingCount > 0" class="governance-overview-source-identity">
              <div class="governance-overview-line">
                <span>{{ $t('源侧未定唯一标识') }}</span>
                <strong class="governance-overview-source-identity__count">{{ sourceIdentityPendingCount }}<em>{{ $t(' 张表') }}</em></strong>
              </div>
              <em class="governance-overview-guide">{{ $t('源表还没定唯一标识，同步会失败') }}</em>
              <a-button
                type="primary"
                size="small"
                class="governance-overview-source-identity__entry"
                @click="$emit('action', { item: {}, action: 'open-source-identity' })"
              > {{ $t('去数据来源确认') }} </a-button>
            </div>
            <ul class="governance-overview-list">
              <li v-if="sourceDispositionRate !== null">
                <div class="governance-overview-line">
                  <a-tooltip :title="$t('源字段处置率 = （已映射 + 已忽略 + 依据不足）的源字段 / 纳入建模的源字段总数；100% 只表示每个字段都有去向，不代表都建成了属性。')" placement="top">
                    <span>{{ $t('源字段处置率') }}</span>
                  </a-tooltip>
                  <strong>{{ sourceDispositionRate }}<em>%</em></strong>
                </div>
                <i class="governance-overview-bar"><b :style="{ width: `${clampPercent(sourceDispositionRate)}%` }" /></i>
                <em class="governance-overview-guide">
                  {{ sourceDispositionUnhandledCount > 0
                    ? $t('还有 {0} 个源字段没有处置，发布会漏掉这些字段', [sourceDispositionUnhandledCount])
                    : $t('所有源字段已完成处置') }}
                </em>
              </li>
              <li>
                <div class="governance-overview-line">
                  <a-tooltip :title="$t('属性映射率 = 已接到来源字段的本体属性 / 需要来源映射的本体属性；不含未建模源字段')" placement="top">
                    <span>{{ $t('属性映射率') }}</span>
                  </a-tooltip>
                  <strong v-if="attributeMappingRate !== null">{{ attributeMappingRate }}<em>%</em></strong>
                  <strong v-else>--</strong>
                </div>
                <i v-if="attributeMappingRate !== null" class="governance-overview-bar"><b :style="{ width: `${clampPercent(attributeMappingRate)}%` }" /></i>
              </li>
              <!-- 用户 2026-10-14：去掉「已映射属性 143/147」—— 它与「字段映射率 99.3%」是同一事实的两种表达，
                   留率即可（用户："已映射属性是否没有必要"）。 -->
              <!-- 用户 2026-09-30：去掉「可执行规则 N 条」—— 规则条数对用户没有意义（内部实现细节）。 -->
              <li v-if="answerabilityRate !== null">
                <div class="governance-overview-line">
                  <a-tooltip :title="$t('可回答率 = 完全可回答的业务问题 / 已保存业务问题总数；没有业务问题时显示 --。')" placement="top">
                    <span>{{ $t('可回答率') }}</span>
                  </a-tooltip>
                  <strong>{{ answerabilityRate }}<em>%</em></strong>
                </div>
                <i class="governance-overview-bar"><b :style="{ width: `${clampPercent(answerabilityRate)}%` }" /></i>
                <em class="governance-overview-guide">{{ $t('指业务问题能用这份模型答出多少，低就去补对象/关系') }}</em>
              </li>
            </ul>
            <!-- 规模计数单独一组：它们是"体量"，不是"率"，用三格紧凑排，避免和上面的率混在一起。 -->
            <div v-if="stats" class="governance-overview-scale">
              <span><b>{{ stats.object_count || 0 }}</b>{{ $t('对象') }}</span>
              <span><b>{{ stats.attribute_count || 0 }}</b>{{ $t('属性') }}</span>
              <span><b>{{ stats.relationship_count || 0 }}</b>{{ $t('关系') }}</span>
            </div>
          </aside>

          <!-- 中栏：筛选（按归属 + 按处置状态，同一排两组 chips）+ 搜索 + 问题列表 -->
          <div v-if="items.length" class="governance-todo-left">
            <div class="governance-filter-bar">
              <div v-if="dimensionPills.length" class="governance-guide-pills" role="tablist" :aria-label="$t('按问题维度筛选')">
                <button
                  v-for="pill in dimensionPills"
                  :key="pill.key"
                  type="button"
                  role="tab"
                  :aria-selected="activeDimension === pill.key"
                  :class="['governance-guide-pill', { 'is-active': activeDimension === pill.key }]"
                  @click="activeDimension = activeDimension === pill.key ? '' : pill.key"
                >
                  {{ pill.label }}
                  <i>{{ pill.count }}</i>
                </button>
              </div>
              <div class="governance-todo-status-filter" role="tablist" :aria-label="$t('处置状态')">
                <button
                  v-for="option in statusFilters"
                  :key="option.key"
                  type="button"
                  role="tab"
                  :aria-selected="statusFilter === option.key"
                  :class="{ active: statusFilter === option.key }"
                  @click="statusFilter = option.key"
                >
                  <span>{{ option.label }}</span>
                  <i>{{ option.count }}</i>
                </button>
              </div>
            </div>
            <div class="governance-todo-toolbar">
              <a-input
                v-model:value="searchText"
                allow-clear
                size="small"
                class="governance-todo-search"
                :placeholder="$t('搜索待办标题或对象')"
              >
                <template #prefix><SearchOutlined /></template>
              </a-input>
            </div>
            <div v-if="!visibleItems.length" class="governance-todo-empty">
              <p>{{ $t('当前筛选「\u007b0\u007d」没有待办。', [currentStatusLabel]) }}</p>
              <div class="governance-todo-empty-actions">
                <a-button
                  v-if="ignoredCount"
                  type="link"
                  size="small"
                  @click="statusFilter = 'ignored'"
                >{{ $t('查看已忽略（\u007b0\u007d）', [ignoredCount]) }}</a-button>
                <a-button type="link" size="small" @click="statusFilter = 'all'"> {{ $t('查看全部（\u007b0\u007d）', [baseItems.length]) }} </a-button>
              </div>
            </div>
            <div v-else class="governance-todo-list">
              <!-- 用户 2026-09-30：按**统一维度**分组显示（对象 / 属性 / 关系 / 源字段 / 建模完整度），
                   每行也带维度标签；不新增筛选层，只是把"维度混着"改成"一眼看出是哪一类问题"。 -->
              <!-- 用户 2026-10-14：**不再按维度分组**（每行前面已经有维度+状态标签，
                   再顶一行分组标题属于重复、标签也太多）⇒ 回到扁平列表，一行一个标签。 -->
              <article
                v-for="item in visibleItems"
                :key="item.todo_key"
                class="governance-todo-row"
                :class="{
                  'is-blocking': item.blocking,
                  'is-ignored': item.ignored,
                  selected: selectedItem?.todo_key === item.todo_key,
                }"
                @click="selectedKey = item.todo_key"
              >
                <div class="governance-todo-main">
                  <div class="governance-todo-head">
                    <!-- 类别、是否影响发布、当前处理状态分开显示。 -->
                    <span class="governance-todo-row-tag is-advice">{{ dimensionLabel(item) }}</span>
                    <span
                      class="governance-todo-row-tag"
                      :class="item.ignored ? 'is-ignored' : (item.blocking ? 'is-blocking' : 'is-advice')"
                    >
                      {{ item.ignored ? $t('已忽略') : (item.blocking ? $t('阻断发布') : $t('建议处理，不阻断发布')) }}
                    </span>
                    <strong>{{ issueTitle(item) }}</strong>
                  </div>
                  <p v-if="item.targets?.length" class="governance-todo-row-targets">
                    {{ item.targets.slice(0, 2).map(name => readableTargetName(name)).join('、') }}{{ item.targets.length > 2 ? $t(' 等 \u007b0\u007d 项', [item.targets.length]) : '' }}
                  </p>
                </div>
              </article>
            </div>
          </div>
          <div v-else class="governance-todo-empty">
            {{
              listScopeStep
                ? $t('本步没有待办项；点击步骤条「全部」可查看所有待办。')
                : (checkState && (checkState.status !== 'current' || !checkState.details) ? (loading ? $t('正在检查当前草稿') : $t('请手动运行发布检查以查看当前结果'))
                  : $t('当前没有需要处理的本体发布检查项，可以继续建模和发布流程。'))
            }}
          </div>

          <!-- 右栏：选中问题的详情与处理动作 -->
          <aside v-if="items.length" class="governance-todo-detail">
            <template v-if="selectedItem">
              <div :key="selectedItem.todo_key" class="governance-detail-content" role="region" :aria-label="issueTitle(selectedItem)" tabindex="0">
                <header class="governance-todo-detail-head">
                  <div class="governance-todo-head">
                    <span v-if="selectedItem.blocking" class="governance-todo-block-tag">{{ $t('阻断发布') }}</span>
                    <span v-else-if="!selectedItem.ignored" class="governance-todo-advice-tag">{{ $t('建议处理，不阻断发布') }}</span>
                    <span v-if="selectedItem.ignored" class="governance-todo-ignored-tag">{{ $t('已忽略') }}</span>
                  </div>
                  <strong class="governance-todo-detail-title">{{ issueTitle(selectedItem) }}</strong>
                  <span v-if="!hasRowDetails(selectedItem)" class="governance-todo-detail-meta">
                    {{ selectedItem.category || $t('本体质量') }} · {{ severityLabel(selectedItem.severity) }}{{ selectedItem.source ? ` · ${sourceLabel(selectedItem.source)}` : '' }}
                  </span>
                </header>

                <!-- 有「逐条处理」结构化明细时，不再重复聚合说明 / 涉及明细 / 定位信息 / 处理建议：
                     同一批对象·属性在标题、说明、明细、定位里各说一遍属于冗余（用户 2026-10-12）。 -->
                <section v-if="!hasRowDetails(selectedItem)" class="governance-todo-detail-section">
                  <span class="governance-todo-detail-label">{{ $t('问题说明') }}</span>
                  <p>{{ selectedGuidance.problem || $t('该项检查未通过，详见下方明细与建议。') }}</p>
                  <details v-if="selectedGuidance.technical">
                    <summary>{{ $t('技术详情') }}</summary>
                    <p>{{ selectedGuidance.technical }}</p>
                  </details>
                </section>

                <section v-if="!hasRowDetails(selectedItem) && !selectedItem.finding_details?.length && selectedItem.targets?.length" class="governance-todo-detail-section">
                  <span class="governance-todo-detail-label"> {{ $t('涉及明细（\u007b0\u007d）', [selectedItem.targets.length]) }} </span>
                  <div class="governance-todo-target-list">
                    <span
                      v-for="target in selectedItem.targets"
                      :key="target"
                      class="governance-todo-target-tag"
                    >
                      {{ target }}
                    </span>
                  </div>
                </section>

                <!-- 源字段级待办（来源字段全空 / 字段语义依据不足 …）：逐字段成行、行内直接给动作，
                     与其他条目形式统一（用户 2026-10-14）。 -->
                <section v-if="selectedItem.finding_details?.length" class="governance-todo-detail-section">
                  <span class="governance-todo-detail-label">{{ $t('逐条处理') }}（{{ selectedItem.finding_details.length }}）</span>
                  <div v-for="finding in selectedItem.finding_details" :key="finding.finding_id" class="governance-todo-target-action-row">
                    <div class="governance-todo-target-action-copy">
                      <strong>{{ finding.label }}</strong><span>{{ governanceIssueGuidance(finding).problem }}</span>
                    </div>
                    <a-button size="small" type="primary" @click="$emit('action', { item: { ...selectedItem, ...finding, finding_details: [], locator: finding.locator }, action: 'handle' })">{{ $t('处理字段') }}</a-button>
                  </div>
                </section>
                <section v-if="fieldTargetRows(selectedItem).length" class="governance-todo-detail-section">
                  <span class="governance-todo-detail-label"> {{ $t('逐条处理（\u007b0\u007d）', [fieldTargetRows(selectedItem).length]) }} </span>
                  <div class="governance-todo-target-action-list">
                    <div
                      v-for="row in fieldTargetRows(selectedItem)"
                      :key="row.key"
                      class="governance-todo-target-action-row"
                    >
                      <div class="governance-todo-target-action-copy">
                        <strong>{{ row.label }}</strong>
                      </div>
                      <!-- 2026-10-15（用户："每行有操作按钮"）：这一段的按钮曾在"字段覆盖只留百分比"时被删掉，
                           但**源字段未建成本体属性**这类待办的每一行必须能直接处理 ⇒ 行自带 `emit`/`actionLabel`
                           时渲染按钮（动作＝去「数据来源」看这张表的字段并建成本体属性）。 -->
                      <a-button
                        v-if="row.emit"
                        size="small"
                        type="primary"
                        @click="$emit('action', { item: selectedItem, ...detailRowEvent(row) })"
                      > {{ detailRowAction(row).label }} </a-button>
                    </div>
                  </div>
                </section>

                <!-- 逐条处理：对象 → 编辑对象、属性 → 编辑属性、关系 → 编辑关系。
                     所有聚合类问题（缺属性/缺来源字段/缺唯一标识/孤立对象/语义关系…）共用这一块
                     （用户 2026-10-12：都要像前面那样，是明细列表，每行后面直接编辑）。 -->
                <section v-if="detailRows(selectedItem).length" class="governance-todo-detail-section">
                  <span class="governance-todo-detail-label"> {{ $t('逐条处理（\u007b0\u007d）', [detailRows(selectedItem).length]) }} </span>
                  <div class="governance-todo-target-action-list">
                    <div
                      v-for="row in detailRows(selectedItem)"
                      :key="row.key"
                      class="governance-todo-target-action-row"
                    >
                      <div class="governance-todo-target-action-copy">
                        <strong>{{ row.label }}</strong>
                        <span v-if="row.reason" class="governance-todo-target-reason">{{ row.reason }}</span>
                      </div>
                      <!-- 2026-10-15（用户拍板）：字段覆盖只显示百分比，**不给入口/清单** ——
                           动作为 open-field-coverage 的行只作为说明，不再渲染按钮（该动作本就是空实现）。 -->
                      <a-button
                        v-if="detailRowAction(row).action !== 'open-field-coverage'"
                        size="small"
                        type="primary"
                        @click="$emit('action', { item: selectedItem, ...detailRowEvent(row) })"
                      > {{ detailRowAction(row).label }} </a-button>
                    </div>
                  </div>
                </section>

                <!-- 建模范围冲突（归一化）：同族冲突合并成一条，明细在这里逐条处理 -->
                <section v-if="scopeReferenceRows(selectedItem).length" class="governance-todo-detail-section">
                  <span class="governance-todo-detail-label"> {{ $t('逐条处理（\u007b0\u007d', [scopeReferenceRows(selectedItem).length]) }}<template v-if="scopeReferenceTotal(selectedItem) > scopeReferenceRows(selectedItem).length"> {{ $t('/ 共 \u007b0\u007d', [scopeReferenceTotal(selectedItem)]) }}</template>）
                  </span>
                  <p class="governance-todo-detail-hint"> {{ $t('先选择保留业务定义并调整来源，或将来源重新纳入建模范围。只有业务关系确实不再需要时才删除；修改保存后会刷新发布检查。') }} </p>
                  <div class="governance-todo-target-action-list">
                    <div
                      v-for="row in scopeReferenceRows(selectedItem)"
                      :key="row.key"
                      class="governance-todo-target-action-row"
                    >
                      <div class="governance-todo-target-action-copy">
                        <strong>{{ row.ownerLabel }}</strong>
                        <span class="governance-todo-scope-source">{{ $t('来源 \u007b0\u007d（已排除建模）', [row.sourceLabel]) }}</span>
                        <span v-if="row.ownerKindLabel" class="governance-todo-scope-kind">{{ row.ownerKindLabel }}</span>
                      </div>
                      <a-space size="small" wrap>
                        <a-button
                          v-if="row.actions.includes('edit_relationship')"
                          size="small"
                          type="primary"
                          @click="$emit('action', { item: selectedItem, action: 'detail', targetKey: row.key, detailAction: 'edit_relationship' })"
                        >{{ $t('编辑关联映射') }}</a-button>
                        <a-button
                          v-if="row.actions.includes('adjust_scope')"
                          size="small"
                          @click="$emit('action', { item: selectedItem, action: 'detail', targetKey: row.key, detailAction: 'adjust_scope' })"
                        >{{ $t('调整来源范围') }}</a-button>
                        <a-button
                          v-if="row.actions.includes('ai')"
                          size="small"
                          @click="$emit('action', { item: selectedItem, action: 'ai', targetKey: row.key })"
                        >
                          <AiSparkleIcon /> {{ $t('AI 处理') }} </a-button>
                        <a-button
                          v-if="row.actions.includes('remove_attribute')"
                          size="small"
                          danger
                          @click="$emit('action', { item: selectedItem, action: 'detail', targetKey: row.key, detailAction: 'remove_attribute' })"
                        > {{ $t('移除该属性') }} </a-button>
                        <a-button
                          v-else-if="row.actions.includes('remove_relationship')"
                          size="small"
                          danger
                          @click="$emit('action', { item: selectedItem, action: 'detail', targetKey: row.key, detailAction: 'remove_relationship' })"
                        > {{ $t('移除该关系') }} </a-button>
                        <a-button
                          v-else-if="row.actions.includes('locate_object')"
                          size="small"
                          @click="$emit('action', { item: selectedItem, action: 'detail', targetKey: row.key, detailAction: 'locate_object' })"
                        > {{ $t('打开对象') }} </a-button>
                        <a-button
                          v-else-if="row.actions.includes('locate_mapping')"
                          size="small"
                          @click="$emit('action', { item: selectedItem, action: 'detail', targetKey: row.key, detailAction: 'locate_mapping' })"
                        > {{ $t('定位属性') }} </a-button>
                        <a-button
                          v-else-if="row.actions.includes('recompile_rules')"
                          size="small"
                          @click="$emit('action', { item: selectedItem, action: 'detail', targetKey: row.key, detailAction: 'recompile_rules' })"
                        > {{ $t('重新编译规则') }} </a-button>
                      </a-space>
                    </div>
                  </div>
                </section>

                <section v-if="!hasRowDetails(selectedItem) && locatorRows(selectedItem).length" class="governance-todo-detail-section">
                  <span class="governance-todo-detail-label">{{ $t('定位信息') }}</span>
                  <dl class="governance-todo-detail-locator">
                    <div v-for="row in locatorRows(selectedItem)" :key="row.label">
                      <dt>{{ row.label }}</dt>
                      <dd>{{ row.value }}</dd>
                    </div>
                  </dl>
                </section>

                <section v-if="!hasRowDetails(selectedItem) && selectedGuidance.action" class="governance-todo-detail-section">
                  <span class="governance-todo-detail-label">{{ $t('处理建议') }}</span>
                  <p class="governance-todo-detail-suggestion">{{ selectedGuidance.action }}</p>
                </section>

              </div>
              <footer class="governance-todo-detail-actions">
                <a-button v-if="canValidateRelations && ['relationship_materialization_not_validated', 'relationship_cardinality_conflict'].includes(selectedItem.issue_kind)" size="small" type="primary" :loading="validatingRelations"
                  @click="$emit('action', { item: selectedItem, action: 'validate-source-relations' })">{{ $t('运行来源关系校验') }}</a-button>
                <a-button v-if="canAcceptRebuild && selectedItem.actions?.includes('accept-identity-rebuild')" size="small" type="primary"
                  @click="$emit('action', { item: selectedItem, action: 'accept-identity-rebuild' })">{{ $t('接受全量重建') }}</a-button>
                <a-button v-if="selectedItem.actions?.includes('review-identity-migration')" size="small"
                  @click="$emit('action', { item: selectedItem, action: 'review-identity-migration' })">{{ $t('查看身份变更影响') }}</a-button>
                <a-button
                  v-if="selectedItem.actions?.includes('reopen')"
                  size="small"
                  @click="$emit('action', { item: selectedItem, action: 'reopen' })"
                > {{ $t('重新打开') }} </a-button>
                <a-button
                  v-if="(selectedItem.actions?.includes('locate') || selectedItem.actions?.includes('open'))
                    && !isRelationshipTodo(selectedItem)
                    && !selectedItem.finding_details?.length
                    && !detailRows(selectedItem).length"
                  size="small"
                  type="primary"
                  @click="$emit('action', { item: selectedItem, action: 'handle' })"
                >
                  {{ manualActionLabel(selectedItem) }}
                </a-button>
                <a-button
                  v-if="selectedItem.actions?.includes('preview')"
                  size="small"
                  @click="$emit('action', { item: selectedItem, action: 'preview' })"
                > {{ $t('数据预览') }} </a-button>
                <a-button
                  v-if="selectedItem.actions?.includes('ai')"
                  size="small"
                  @click="$emit('action', { item: selectedItem, action: 'ai' })"
                >
                  <AiSparkleIcon /> {{ $t('AI 处理') }} </a-button>
                <a-button
                  v-if="selectedItem.actions?.includes('ignore')"
                  size="small"
                  @click="$emit('action', { item: selectedItem, action: 'ignore' })"
                > {{ $t('忽略') }} </a-button>
                <a-button
                  v-if="selectedItem.actions?.includes('mark')"
                  size="small"
                  @click="$emit('action', { item: selectedItem, action: 'mark' })"
                > {{ $t('标记已处理') }} </a-button>
              </footer>
            </template>
            <div v-else class="governance-todo-detail-empty"> {{ $t('从左侧选择一条待办查看详情与处理入口。') }} </div>
          </aside>
        </div>
      </a-spin>
    </div>

    <!-- 顶级 TAB 2：版本与发布（内容由宿主页面传入，见 ProjectWorkbench 的 #version-panel 插槽）。
         懒挂载：切到该 TAB 才渲染内部组件，避免首屏多做一遍无用布局。 -->
    <div v-if="activeTopTab === 'version'" class="governance-version-pane">
      <slot name="version-panel" />
    </div>

    <!-- 用户 2026-09-30：弹框底部操作条 —— 主操作"发布本体版本"放这里（右对齐、标准尺寸、**始终可见**）。
         2026-10-10：随顶级 TAB 一起提到两个 TAB 之外，两个 TAB 共用同一条（不再各自一份）。 -->
    <footer class="governance-footer">
      <!-- 用户 2026-09-30：①「关闭」挪到「发布本体版本」左侧**挨着**（原来是贴弹框左边缘）；
           ②「发布本体版本」不可点击时用 tips 说明原因（顶部那栏"还差 N 步"已删，原因改在这里给）。 -->
      <span class="governance-footer-actions">
        <a-button @click="$emit('update:open', false)">{{ $t('关闭') }}</a-button>
        <a-tooltip :title="publishButtonDisabledReason">
          <span class="governance-footer-publish">
            <a-button type="primary" :disabled="publishButtonDisabled" @click="$emit('publish')">
              <CloudUploadOutlined /> {{ $t('发布本体版本') }}
            </a-button>
          </span>
        </a-tooltip>
      </span>
    </footer>
  </a-modal>
</template>

<script setup>
import { attributeCoveragePercent } from './workbenchSourceCoverage.js'
import { computed, ref, watch } from 'vue'
import {
  AppstoreOutlined,
  BulbOutlined,
  CheckCircleFilled,
  ClockCircleFilled,
  CloudUploadOutlined,
  InfoCircleOutlined,
  LockOutlined,
  PlayCircleFilled,
  SearchOutlined,
  WarningFilled,
} from '@ant-design/icons-vue'
import AiSparkleIcon from '@/components/icons/AiSparkleIcon.vue'

import { scopeReferenceRows, scopeReferenceTotal } from './governanceScopeConflict.js'
import { attributeSourceRefRows, mappingMissingCoverageRows, ontologyEmptyStateRows } from './governanceTodoRowBuilders.js'
// 用户 2026-10-10：顶级 TAB 走平台共享分段控件（胶囊式），不再自写 tab 样式（布局规范第 2 条）。
import WorkbenchSegmentedTabs from './components/WorkbenchSegmentedTabs.vue'
import { t } from '@/i18n'
import { phaseLabels } from './releaseCheckState.js'
import { governanceIssueGuidance, sampleCheckText } from './governanceIssueGuidance.js'
import { relationshipDataSetupSummary, relationshipDependencyLabel, relationshipModelOnlyAdvice, relationshipSourceSetupAdvice, relationshipSourceSetupNeeded, relationshipSourceSetupSummary } from '@/views/ontology-modeling/relationshipValidation.js'

const props = defineProps({
  canValidateRelations: Boolean,
  validatingRelations: Boolean,
  attributeCoverage: { type: Object, default: null },
  open: { type: Boolean, default: false },
  /** 用户 2026-10-10：顶级 TAB —— 'check'（发布检查）/ 'version'（版本与发布）。 */
  activeTopTab: { type: String, default: 'check' },
  items: { type: Array, default: () => [] },
  blockingCount: { type: Number, default: 0 },
  ignoredCount: { type: Number, default: 0 },
  // 用户 2026-09-30：建模健康度分数并入发布检查；**2026-10-14 用户拍板彻底删掉**（见模板注释），
  // 连 `healthDimensions`（蛛网图数据）一起去掉——那几个维度是平台内部口径，用户看不懂。
  // 字段覆盖率与可回答率保留（用户看得懂、能指导下一步），null = 未取到则不显示该指标。
  fieldCoverageRate: { type: Number, default: null },
  // 发布检查的源字段主指标：已处置率（映射/忽略/依据不足），不是建模覆盖率。
  sourceDispositionRate: { type: Number, default: null },
  attributeMappingRate: { type: Number, default: null },
  sourceDispositionUnhandledCount: { type: Number, default: 0 },
  answerabilityRate: { type: Number, default: null },
  /**
   * 源侧还没定唯一标识的**表数**（建议级，不阻断本体发布）。
   * 同一份事实就是数据来源树徽标上的「主键候选 / 身份未定 / 身份未扫描」三个计数之和，
   * 由宿主从 `treeGroups.data` 汇总传入（不要在这里另算一套）。
   */
  sourceIdentityPendingCount: { type: Number, default: 0 },
  loading: { type: Boolean, default: false },
  activeAi: { type: Boolean, default: false },
  checkState: { type: Object, default: null },
  // 打开时预筛的类别（数据来源统计栏点击传入 quality_finding）
  initialKind: { type: String, default: '' },
  // 本体状态总览统计与发布动作
  stats: { type: Object, default: null },
  canPublish: { type: Boolean, default: false },
  canAcceptRebuild: { type: Boolean, default: false },
  // 发布进度引导（后端聚合的步骤：建模基础/对象身份/关系物化/映射规则）
  publishSteps: { type: Array, default: () => [] },
  // 第⑤步「发布版本」：待确认/待审核候选与最近已发布版本
  pendingCandidateVersion: { type: String, default: '' },
  pendingCandidatePhase: { type: String, default: '' },
  // 该待提交版本已通过检查（含已记录豁免）：可以直接发布，不必再去「版本与变更」
  pendingCandidateReady: { type: Boolean, default: false },
  latestPublishedVersion: { type: String, default: '' },
})
const attributeRate = computed(() => attributeCoveragePercent(props.attributeCoverage))
const compactCheck = computed(() => props.activeTopTab === 'check'
  && ((props.checkState && props.checkState.status !== 'current') || !props.items.length))
const checkStatusText = computed(() => {
  if (props.checkState?.status === 'refreshing') return t('正在检查当前草稿')
  if (props.loading) return t('正在读取检查状态')
  if (props.checkState?.status === 'current') return t('当前草稿的检查结果已更新')
  if (props.checkState?.status === 'failed') return t('检查更新失败，请重试')
  return t('请手动运行发布检查以查看当前结果')
})

defineEmits(['update:open', 'update:activeTopTab', 'refresh', 'action', 'publish', 'batch-ai', 'view-candidate'])

/** 顶级 TAB 选项（共享分段控件 WorkbenchSegmentedTabs 的 options 形状）。 */
const topTabOptions = [
  { key: 'check', label: t('发布检查') },
  { key: 'version', label: t('版本与发布') },
]

const searchText = ref('')
const activeGroup = ref('all')
const selectedKey = ref('')
// 处置状态筛选（2026-09-21 用户要求）：忽略过的问题不能"消失"，要能筛出来继续处理/重新打开。
const selectedStatusFilter = ref('')
const statusFilter = computed({
  get: () => selectedStatusFilter.value || (props.blockingCount > 0 ? 'blocking' : 'pending'),
  set: value => { selectedStatusFilter.value = value },
})

// ── 发布进度引导与问题列表联动（一处问题区域） ──
// 步骤条就是列表的一级筛选：''=全部、publish_version=发布、其余为步骤 key。
// 点击步骤 → 概览面板切到该步 + 下方列表只显示该步的阻断/建议项（并自动选中第一条）。
const activeStepKey = ref('')
const candidateStatusHint = computed(() => t(phaseLabels[props.pendingCandidatePhase] || phaseLabels.unknown))
const blockedStepCount = computed(() => (
  props.publishSteps.filter(step => step.state === 'blocked').length
))
const guideSummary = computed(() => {
  // 用户 2026-09-30：原来只说"还差 N 步"，用户不知道差哪几步 ⇒ 把未完成步骤名带出来。
  if (blockedStepCount.value > 0) {
    const names = props.publishSteps
      .filter(step => step.state === 'blocked')
      .map(step => step.label)
      .filter(Boolean)
      .slice(0, 3)
      .join('、')
    return names
      ? t('工作稿还有 {0} 个检查步骤待处理（{1}）', [blockedStepCount.value, names])
      : t('工作稿还有 {0} 个检查步骤待处理', [blockedStepCount.value])
  }
  if (props.pendingCandidateVersion) return candidateStatusHint.value
  if (props.latestPublishedVersion) return t('当前已发布 {0}', [props.latestPublishedVersion])
  return props.canPublish ? t('工作稿检查通过，待核验候选版本') : t('请先处理阻断项')
})
const finalStepTone = computed(() => {
  if (props.pendingCandidateVersion) return 'governance-guide-step--pending'
  if (props.canPublish) return 'governance-guide-step--ready'
  if (props.latestPublishedVersion) return 'governance-guide-step--published'
  return 'governance-guide-step--blocked'
})
const STEP_STATE_ICONS = { blocked: WarningFilled, hint: BulbOutlined, done: CheckCircleFilled }
const stepStateIcon = (step = {}) => STEP_STATE_ICONS[step.state] || InfoCircleOutlined
const finalStepIcon = computed(() => {
  if (props.pendingCandidateVersion) return ClockCircleFilled
  if (props.latestPublishedVersion) return CheckCircleFilled
  if (props.canPublish) return PlayCircleFilled
  return LockOutlined
})
// 横排步骤条用短标签，面板标题用完整标签
const STEP_SHORT_LABELS = {
  modeling_basics: t('建模'),
  identity_structure: t('身份'),
  relationship_materialization: t('关系'),
  mapping_readiness: t('规则'),
}
const guideStepShortLabel = (step = {}) => STEP_SHORT_LABELS[step.key] || step.label || step.key
// 选中步骤 = 概览面板聚焦 + 列表筛选（发布步骤只聚焦面板，列表保持全部可见）
const finalGuideStep = { key: 'publish_version', label: t('发布版本'), state: 'final', blocking: [], hints: [] }
const allGuideStep = { key: '', label: t('全部待办'), state: 'all', blocking: [], hints: [] }
// 用户 2026-09-30：步骤条只显示**真正有内容**的步骤（没有阻断也没有建议的步骤不再显示 `—` 占位）。
const stepsWithContent = computed(() =>
  (props.publishSteps || []).filter(step => Number(step.blocking_count || 0) > 0 || Number(step.hint_count || 0) > 0)
)
const focusedStep = computed(() => {
  if (activeStepKey.value === 'publish_version') return finalGuideStep
  const matched = props.publishSteps.find(step => step.key === activeStepKey.value)
  return matched || allGuideStep
})
const listScopeStep = computed(() => (
  activeStepKey.value && activeStepKey.value !== 'publish_version' ? activeStepKey.value : ''
))
const focusedStepTitle = computed(() => {
  const step = focusedStep.value
  if (!step) return ''
  if (step.key === 'publish_version') {
    if (props.pendingCandidateVersion) return `${t('待提交版本 {0}', [props.pendingCandidateVersion])} · ${candidateStatusHint.value}`
    if (props.blockingCount > 0) return t('{0} 项阻断待处理', [props.blockingCount])
    if (!props.canPublish) return t('暂无发布权限')
    if (props.latestPublishedVersion) return t('已发布 {0}', [props.latestPublishedVersion])
    return t('工作稿检查通过，待核验候选版本')
  }
  if (step.key === '') return t('共 {0} 项待办（{1} 项阻断）', [baseItems.value.length, props.blockingCount])
  if (step.state === 'blocked') return t('{0} 项阻断、{1} 条建议', [step.blocking_count || 0, step.hint_count || 0])
  if (step.state === 'hint') return t('{0} 条建议', [step.hint_count || 0])
  return t('已完成')
})
// 概览面板只给结论与指引：问题明细统一在下方列表（与步骤联动，不重复展示）
const focusedStepGuideText = computed(() => {
  const step = focusedStep.value
  if (!step) return ''
  if (step.key === 'publish_version') return publishStepHint.value
  if (step.key === '') return t('下方列表为全部待办；点击任一步骤，列表会同步筛选到该步的问题。')
  if (step.state === 'blocked') return t('本步的问题已筛选到下方列表，逐条打开即可处理（定位 / AI 处理 / 忽略）。')
  if (step.state === 'hint') return t('本步的建议（不阻断）已筛选到下方列表，可逐条查看。')
  return t('本步已通过，无待处理项。')
})
function selectStep(key) {
  activeStepKey.value = key
  activeGroup.value = 'all'
  const blockingCount = key && key !== 'publish_version' ? focusedStep.value.blocking_count : props.blockingCount
  statusFilter.value = blockingCount > 0 ? 'blocking' : 'pending'
  searchText.value = ''
  const first = visibleItems.value[0]
  selectedKey.value = first?.todo_key || ''
}
// 发布按钮常驻：有问题也显示（禁用），让用户随时知道现在能不能发布。
// 待提交版本**已通过检查（含已记录豁免）**时不再禁用：点一次直接发布它，
// 不把用户挡回「版本与变更」里重复点第二次。
const publishButtonDisabled = computed(() => !props.canPublish)
const publishButtonDisabledReason = computed(() => props.canPublish ? '' : t('当前账号没有发布权限'))

const publishStepHint = computed(() => {
  if (!props.canPublish) return t('当前账号没有发布权限，请联系项目管理员授权。')
  if (props.blockingCount > 0) return t('当前工作稿有 {0} 项发布问题，可在下方查看。', [props.blockingCount])
  if (props.pendingCandidateVersion) return t('工作稿可直接发布。已暂存的 {0} 可在「版本与发布」中单独发布。', [props.pendingCandidateVersion])
  if (props.latestPublishedVersion) return t('当前已发布 {0}。可将工作稿保存为下一个正式版本。', [props.latestPublishedVersion])
  return t('可直接发布当前工作稿，也可将它暂存以便交接。')
})
// 用户 2026-09-30：原「单行指标」（对象/属性/关系/各率/可执行规则）已由**左栏概览卡片**取代
// （顶部不再挤一条长指标行），故删除该 computed；「可执行规则 N 条」按用户意见也不再展示。

// 按成因分组的 TAB（替代原来的 kind 下拉筛选）：
// 数据质量 / 字段映射 / 映射规则 / 校验未通过 / 建议，逐类直达
// 变更已拆到独立的变更待办中心，这里只保留质量与建模类待办；
// 非阻断的本体问题（建模报告/决策留痕/问题验证/问数资产等）归「建议」分组
const groupTabs = [
  { key: 'all', label: t('全部') },
  // 用户 2026-09-30：**去掉「数据质量」分类** —— 数据来源/字段质量与本体发布是**两个维度**
  // （数据质量发现有自己的集中质量中心，且按已定口径不阻断本体发布），
  // 放在这里只会常年显示 0、让人误以为"这里也能处理数据质量问题"。
  { key: 'field_mapping', label: t('字段映射') },
  { key: 'mapping_rule', label: t('映射规则') },
  { key: 'validation', label: t('校验未通过') },
  { key: 'suggestion', label: t('建议') },
]

// 数据来源统计栏点击直达时把旧 kind 映射到分组 TAB
const INITIAL_KIND_TO_GROUP = {
  // 「数据质量」分类已移除（两个维度），质量发现统一到集中质量中心 ⇒ 这里回落到「全部」。
  quality_finding: 'all',
  scope_conflict: 'field_mapping',
  ontology_pending_publish: 'suggestion',
}

// 打开弹框时重置筛选：用户 2026-09-30 去掉「分类」行后，**只有处置状态这一层筛选**，
// 外部预筛类别（数据来源统计栏直达）不再设分类，避免"筛了但看不见筛在哪"。
watch(() => props.open, value => {
  if (!value) return
  activeStepKey.value = ''
  activeGroup.value = 'all'
  selectedStatusFilter.value = ''
  searchText.value = ''
  selectedKey.value = ''
})

const KIND_LABELS = {
  ontology_issue: t('本体问题'),
  quality_finding: t('数据质量'),
  scope_conflict: t('范围冲突'),
  ontology_pending_publish: t('本体变更'),
}

// 列表基集：双保险过滤（待处理变更走独立变更中心；非阻断数据质量发现走集中质量中心）。
// 后端已把非阻断 group=quality 质量发现排除出 items，这里再按 group 过滤一次做防御。
// **已忽略项保留在基集里**（由上面的处置状态筛选决定显示与否）：忽略不是"删除"，
// 用户要能筛出来看、能重新打开。
const baseItems = computed(() => props.items.filter(item => {
  if (item.kind === 'pending_change') return false
  if (item.kind === 'quality_finding' && !item.blocking && item.group === 'quality') return false
  return true
}))

// 处置状态筛选：阻断发布 / 建议处理 / 已忽略 / 全部。角标与列表口径一致。
// 用户 2026-09-30（拍板 (a)）：「已处置的提醒级」问题（例如 source_field_semantic_exception
// ——字段暂时判断不了业务含义、已记录原因且不阻断）**不进「待处理」**，默认列表更干净；
// 但**保留在「全部」**里，用户想看仍能看到（不丢信息、也不改后端口径）。
const DISPOSED_HINT_ISSUE_KINDS = new Set(['source_field_semantic_exception'])

function isDisposedHint(item) {
  return DISPOSED_HINT_ISSUE_KINDS.has(String(item?.issue_kind || '').trim())
}

const statusFilters = computed(() => ([
  { key: 'blocking', label: t('阻断发布'), count: baseItems.value.filter(item => item.blocking && !item.ignored).length },
  { key: 'pending', label: t('建议处理'), count: baseItems.value.filter(item => !item.blocking && !item.ignored && !isDisposedHint(item)).length },
  { key: 'ignored', label: t('已忽略'), count: baseItems.value.filter(item => item.ignored).length },
  { key: 'all', label: t('全部'), count: baseItems.value.length },
]))

const currentStatusLabel = computed(
  () => statusFilters.value.find(option => option.key === statusFilter.value)?.label || t('全部')
)
// 空态里的"查看已忽略"入口只在真有忽略项时出现，避免给出点了也没用的按钮。
const ignoredCount = computed(() => baseItems.value.filter(item => item.ignored).length)

function matchesStatusFilter(item) {
  // 提醒级（已处置）项归入「全部」，默认「待处理」不显示它们。
  if (statusFilter.value === 'blocking') return item.blocking && !item.ignored
  if (statusFilter.value === 'pending') return !item.blocking && !item.ignored && !isDisposedHint(item)
  if (statusFilter.value === 'ignored') return Boolean(item.ignored)
  return true
}

// 步骤联动：选中步骤时列表只显示该步的阻断/建议项（发布步骤与「全部」都显示全集）
const scopedBaseItems = computed(() => {
  const scope = listScopeStep.value
  if (!scope) return baseItems.value
  const step = props.publishSteps.find(item => item.key === scope)
  if (!step) return baseItems.value
  const keys = new Set(
    [...(step.blocking || []), ...(step.hints || [])]
      .map(item => item?.todo_key)
      .filter(Boolean),
  )
  return baseItems.value.filter(item => keys.has(item.todo_key))
})

// 分组 TAB 角标与列表可见口径一致：在选中步骤的范围内统计
const groupCounts = computed(() => {
  const map = { all: scopedBaseItems.value.length }
  for (const tab of groupTabs) {
    map[tab.key] = tab.key === 'all' ? scopedBaseItems.value.length : scopedBaseItems.value.filter(item => item.group === tab.key).length
  }
  return map
})

function countByGroup(key) {
  return groupCounts.value[key] || 0
}

// 用户 2026-09-30：左侧列表原来**维度是混的**（有的按对象、有的按属性、有的按关系、有的按源字段）。
// 这里按 issue_kind 统一成一套**固定维度**（对象 / 属性 / 关系 / 源字段 / 建模完整度），
// 每行显示维度标签，并按维度分组显示（分组标题，不新增筛选层）。
const DIMENSION_BY_ISSUE_KIND = {
  entity_identity_source_issues: 'object',
  entity_without_attributes: 'object',
  isolated_entity_closure_required: 'object',
  entity_without_domain: 'object',
  source_backed_attribute_without_field_mapping: 'attribute',
  attribute_mapping_missing: 'attribute',
  competing_composition_mapping_sources: 'attribute',
  attribute_mapping_without_identity: 'attribute',
  semantic_only_relationship_not_materialized: 'relationship',
  missing_relationship_source: 'relationship',
  missing_relationship_target: 'relationship',
  missing_relationship_predicate: 'relationship',
  relationship_definition_binding_pending: 'relationship',
  relationship_definition_invalid: 'relationship',
  relationship_cardinality_conflict: 'relationship',
  mapping_source_field_all_null: 'field',
  source_field_semantic_exception: 'field',
  source_field_coverage_incomplete: 'field',
  source_schema_recognition_incomplete: 'field',
}

const DIMENSION_LABEL_KEYS = {
  object: t('对象'),
  attribute: t('属性'),
  relationship: t('关系'),
  field: t('源字段'),
  completeness: t('建模完整度'),
}

function issueTitle(item = {}) {
  if (item.issue_kind === 'relationship_definition_binding_pending') {
    const label = item.detail_rows?.[0]?.label || item.target_details?.[0]?.label || ''
    const missingSource = item.relationships?.some(relation => relationshipSourceSetupNeeded({ relationship_compilation: relation }))
    if (missingSource) return label ? t('关系「{0}」缺少用于生成数据的来源字段', [label]) : t('关系缺少用于生成数据的来源字段')
    return label ? t('关系「{0}」还不能按来源数据生成', [label]) : t('关系还不能按来源数据生成')
  }
  if (item.issue_kind === 'entity_without_attributes') return t('这些对象暂时没有属性')
  if (item.issue_kind === 'semantic_only_relationship_not_materialized') return t('这些关系只记录业务含义')
  return sampleCheckText(item.title)
}

function dimensionOf(item = {}) {
  const kind = String(item.issue_kind || '').trim()
  return DIMENSION_BY_ISSUE_KIND[kind]
    || (['mapping_rule', 'field_mapping'].includes(item.group) ? 'attribute' : (item.kind === 'quality_finding' ? 'field' : 'completeness'))
}

function dimensionLabel(item = {}) {
  return t(DIMENSION_LABEL_KEYS[dimensionOf(item)] || t('建模完整度'))
}

// 用户 2026-09-30：**筛选与列表统一口径** —— 顶部胶囊改成与列表分组同名的**维度**
// （对象 / 属性 / 关系 / 源字段 / 建模完整度），点它就是按该维度筛选，和下方分组一一对应。
const activeDimension = ref('')

const dimensionPills = computed(() => {
  const counter = new Map()
  let total = 0
  for (const item of baseItems.value) {
    if (item.ignored) continue
    total += 1
    const key = dimensionOf(item)
    counter.set(key, (counter.get(key) || 0) + 1)
  }
  const order = ['object', 'attribute', 'relationship', 'field', 'completeness']
  const pills = order
    .filter(key => counter.get(key))
    .map(key => ({ key, label: t(DIMENSION_LABEL_KEYS[key] || t('建模完整度')), count: counter.get(key) }))
  if (!pills.length) return []
  // 用户 2026-10-14：「不选任何一个就是全部」这件事在界面上**看不出来**（点已选中的会反选回全部，
  // 但没有任何提示告诉用户），所以在最前面补一个「全部」胶囊 —— 它既是默认态，也是"反选"的可见出口。
  // ⚠️ 标签叫「全部类型」而不是「全部」：同一排下面的「处置状态」已经有一颗「全部」，
  // 两颗同名的胶囊（计数还都是 7）会让人以为是重复控件。这颗管的是"哪一类问题"。
  return [{ key: '', label: t('全部类型'), count: total }, ...pills]
})
// 用户 2026-10-14：左栏概览的进度条与分数状态色。
function clampPercent(value) {
  const num = Number(value)
  if (!Number.isFinite(num)) return 0
  return Math.max(0, Math.min(100, num))
}

// `scoreTone`（按分数着色）随 2026-10-14「彻底删掉分数」一起删除：左栏不再有总分。
const visibleItems = computed(() => {
  const search = searchText.value.trim().toLowerCase()
  return scopedBaseItems.value.filter(item => {
    if (!matchesStatusFilter(item)) return false
    if (activeGroup.value !== 'all' && item.group !== activeGroup.value) return false
    // 用户 2026-09-30：按**维度**筛选（与列表分组同一套口径）
    if (activeDimension.value && dimensionOf(item) !== activeDimension.value) return false
    if (search) {
      const haystack = [issueTitle(item), item.title, item.detail, item.category, ...(item.targets || []), item.locator?.table_name, item.locator?.field_name]
        .filter(Boolean)
        .join(' ')
        .toLowerCase()
      if (!haystack.includes(search)) return false
    }
    return true
  })
})

// 按维度分组（组内保持原有顺序；空组不显示）
const groupedVisibleItems = computed(() => {
  const groups = new Map()
  for (const item of visibleItems.value) {
    const key = dimensionOf(item)
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key).push(item)
  }
  return Array.from(groups.entries()).map(([key, list]) => ({
    key,
    label: t(DIMENSION_LABEL_KEYS[key] || t('建模完整度')),
    items: list,
  }))
})

// 右栏展示的选中项：筛选/刷新后若不再可见，自动回落到第一条可见待办
const selectedItem = computed(() => (
  visibleItems.value.find(item => item.todo_key === selectedKey.value)
  || visibleItems.value[0]
  || null
))
const selectedGuidance = computed(() => governanceIssueGuidance(selectedItem.value || {}, {
  pendingVersion: props.pendingCandidateVersion,
  pendingVersionReady: props.pendingCandidateReady && !publishButtonDisabled.value,
}))
const batchAiItems = computed(() => visibleItems.value.filter(item => !item.ignored && item.actions?.includes('ai')))

// 「全部」视图下，选中项所属的步骤在步骤条上轻量高亮，提示该问题来自哪一步
const selectedItemStepKey = computed(() => {
  const item = selectedItem.value
  if (!item) return ''
  const step = props.publishSteps.find(candidate => (
    [...(candidate.blocking || []), ...(candidate.hints || [])]
      .some(entry => entry?.todo_key === item.todo_key)
  ))
  return step?.key || ''
})

function kindLabel(item = {}) {
  const kind = typeof item === 'string' ? item : item.kind
  // 质量报告来源的问题按“数据质量”标注，避免与描述里的“数据质量问题”自相矛盾
  if (typeof item === 'object' && item.kind === 'ontology_issue' && (item.source === 'quality_reports' || item.group === 'quality')) return t('数据质量')
  return KIND_LABELS[kind] || t('本体发布检查')
}

function kindColor(item = {}) {
  const kind = typeof item === 'string' ? item : item.kind
  if (typeof item === 'object' && item.kind === 'ontology_issue' && (item.source === 'quality_reports' || item.group === 'quality')) return 'blue'
  return ({
    ontology_issue: 'purple',
    quality_finding: 'blue',
    scope_conflict: 'orange',
    ontology_pending_publish: 'cyan',
  }[kind] || 'default')
}

function severityLabel(severity = '') {
  return ({
    fatal: t('必须处理'),
    critical: t('必须处理'),
    error: t('需处理'),
    high: t('高'),
    medium: t('中'),
    warning: t('提醒'),
    low: t('低'),
    info: t('提示'),
  }[String(severity || '').toLowerCase()] || String(severity || '') || '-')
}

function sourceLabel(source = '') {
  return ({
    quality_reports: t('数据质量评估'),
    manual_readiness: t('手动建模就绪检查'),
    deterministic: t('确定性检查'),
    quality_findings: t('质量发现'),
    relationship_validation: t('关系物化校验'),
    publish_gate_live: t('发布门禁检查'),
    live_relationship_governance: t('本体关系治理'),
    live_evidence_governance: t('建模留痕检查'),
  }[String(source || '')] || String(source || ''))
}

function locatorRows(item = {}) {
  const locator = item.locator && typeof item.locator === 'object' ? item.locator : {}
  // 用户可读中文名与英文技术名组合展示：中文名（english_name）
  const labelWithTechnical = (label, technical) => {
    label = String(label || '').trim()
    technical = String(technical || '').trim()
    if (label && technical && label.toLowerCase() !== technical.toLowerCase()) return `${label}（${technical}）`
    return technical || label
  }
  const rows = []
  if (locator.ontology_object_name) rows.push({ label: t('本体对象'), value: locator.ontology_object_name })
  if (locator.attribute_name) rows.push({ label: t('本体属性'), value: locator.attribute_name })
  if (locator.relationship_key) rows.push({ label: t('本体关系'), value: locator.relationship_key })
  if (locator.table_name) rows.push({ label: t('来源表'), value: labelWithTechnical(item.table_label, locator.table_name) })
  if (locator.field_name) rows.push({ label: t('来源字段'), value: labelWithTechnical(item.field_label, locator.field_name) })
  return rows
}

// ── 建模范围冲突归一化明细（2026-09-21）──
// 左侧只保留一条「N 处本体定义引用了不参与本体建模的来源」，右侧按行给处理入口：
// 每行 AI 处理 / 移除该属性 / 移除该关系 / 定位（对象身份规则、字段映射）。
// 行口径的唯一实现在 ./governanceScopeConflict.js，改字段要两边一起改。

// 「手动处理」按钮按问题成因给出可执行的动作用语，与右侧「AI 处理」形成两条处理路径
function manualActionLabel(item = {}) {
  const issueKind = String(item.issue_kind || '').toLowerCase()
  const locator = item.locator && typeof item.locator === 'object' ? item.locator : {}
  if (item.kind === 'quality_finding') return item.group === 'mapping_rule' ? t('定位属性') : t('查看质量发现')
  if (item.kind === 'scope_conflict') return t('打开建模范围')
  if (String(item.issue_kind || '').toLowerCase() === 'source_backed_attribute_without_field_mapping'
    || String(item.issue_kind || '').toLowerCase() === 'attribute_mapping_missing') {
    // 用户 2026-10-12：不再把用户丢进映射画布（不知道该怎么用），直接编辑属性补来源字段
    return t('编辑属性')
  }
  if (item.group === 'field_mapping') return t('定位处理')
  // 与 handleGovernanceTodoManual 的 source_field 分支同口径：只有这两种才打开字段覆盖面板。
  // 用精确匹配，避免 invalid_attribute_source_field_refs 等含 source_field 字样的问题
  // 误显示「查看字段覆盖」，实际却走定位属性。
  if (issueKind === 'source_field_semantic_exception' || issueKind === 'source_field_coverage_incomplete') return t('查看字段覆盖')
  if (issueKind.includes('source_schema_recognition')) return t('发起结构识别')
  if (
    issueKind.includes('relationship')
    || issueKind.includes('same_table_split')
    || locator.relationship_key
    || locator.relationship_name
  ) return t('编辑关系')
  if (issueKind.includes('identity')) {
    // identity_conflict 是源数据冲突（无本体对象，只有表/字段），不能编辑对象；
    // 只有本体身份规则类问题（带 ontology_object_key）才给「编辑对象」。
    return (locator.ontology_object_key || locator.ontology_object_name) ? t('编辑对象') : t('定位')
  }
  if (issueKind.includes('llm_structuring')) return t('让 AI 承接文本输出')
  return t('查看详情')
}

function isRelationshipTodo(item = {}) {
  const kind = String(item.issue_kind || '').toLowerCase()
  if (kind.includes('relationship')) return true
  // 关系级问题但 issue_kind 不含 relationship 字样（如 semantic_only_evidence_missing）：
  // 靠 locator 的关系键识别，才能显示逐条「编辑关系」入口并隐藏笼统的「查看详情」按钮。
  const locator = item.locator && typeof item.locator === 'object' ? item.locator : {}
  return Boolean(locator.relationship_key || locator.relationship_name)
}

const RELATION_STATUS_LABELS = {
  pending: t('待校验'),
  blocked: t('上次检查发现问题'),
  stale: t('目前没有可用的检查结果'),
  validated: t('受控样本中已观察到连接实例'),
  not_required: t('不生成关系数据'),
}

// 身份类待办逐对象明细行：每条给出「对象 · 为什么不行」，并可直接编辑该对象
// （2026-10-12 用户要求：明细要能逐条处理，而不是只给一句"身份规则有问题"）。
function identityEntities(item = {}) {
  const rows = Array.isArray(item.identity_entities) ? item.identity_entities : []
  return rows
    .map(row => ({
      key: String(row?.entity_key || '').trim(),
      name: String(row?.entity_name || row?.entity_key || '').trim(),
      reason: String(row?.reason || '').trim(),
    }))
    .filter(row => row.key)
}

// 通用「逐条处理」明细行（对象 / 属性 / 关系）：后端 detail_rows 是唯一形状；
// 没有 detail_rows 的历史条目退化为身份/属性/关系的结构化数组
// （用户 2026-10-12：所有聚合问题都要像前面那样逐行给出「编辑」按钮）。
const ROW_ACTION_BY_TYPE = {
  identity_writer: { label: t('更新标识生成规则'), action: 'repair-identity-writer' },
  object: { label: t('编辑对象'), action: 'edit-object' },
  attribute: { label: t('编辑属性'), action: 'edit-attribute' },
  relationship: { label: t('编辑关系'), action: 'handle' },
}

// 用户 2026-09-30：右侧（以及需要展示对象/属性/关系名的地方）**中文优先**。
// 真机取数发现：这些对象的 `name_zh` 就是技术名（`table_9ad79462`）、`table_label`/`field_label` 为空
// ⇒ 直接把英文丢给用户看不懂。这里统一处理：含中文就原样用；否则补一个「未命名X · 技术名」的说明。
function readableTargetName(raw, kindLabel = '') {
  const text = String(raw || '').trim()
  if (!text) return ''
  if (/[\u4e00-\u9fff]/.test(text)) return text
  const prefix = kindLabel ? t('未命名{0}', [kindLabel]) : t('未命名')
  return `${prefix} · ${text}`
}

function detailRowKindLabel(targetType) {
  if (targetType === 'attribute') return t('属性')
  if (targetType === 'relationship') return t('关系')
  if (targetType === 'mapping_rule') return t('映射规则')
  return t('对象')
}
function relationshipTodoReason(item, key, fallback) {
  const relation = (item.relationships || []).find(row => String(row.relationship_key || '') === key)
  const reasons = (relation?.dependencies || []).map(dependency => t(relationshipDependencyLabel(dependency)))
  if (relationshipSourceSetupNeeded({ relationship_compilation: relation })) {
    reasons.unshift(t(relationshipSourceSetupSummary))
    reasons.push(t(relationshipSourceSetupAdvice))
  } else if (item.issue_kind === 'relationship_definition_binding_pending') {
    reasons.unshift(t(relationshipDataSetupSummary))
    reasons.push(t(relationshipModelOnlyAdvice))
  } else if (item.issue_kind === 'semantic_only_relationship_not_materialized') {
    return t('这条关系只记录业务含义。只发布模型时可以保持现状。')
  }
  return [...new Set(reasons.filter(Boolean))].join(' ') || String(fallback || '').trim()
}

function detailRows(item = {}) {
  const raw = Array.isArray(item.detail_rows) ? item.detail_rows : []
  if (raw.length) {
    return raw
      .map(row => {
        const targetType = String(row?.target_type || '').trim()
        const key = String(row?.target_key || '').trim()
        return {
          key: JSON.stringify([targetType, row?.entity_key || '', key]),
          targetType,
          targetKey: key,
          entityKey: String(row?.entity_key || '').trim(),
          readOnly: targetType === 'attribute' && row?.read_only === true,
          label: readableTargetName(String(row?.label || key || '').trim() || key, detailRowKindLabel(targetType)),
          reason: targetType === 'relationship'
            ? relationshipTodoReason(item, key, row.reason)
            : sampleCheckText(row?.reason).trim(),
        }
      })
      .filter(row => row.targetKey && ROW_ACTION_BY_TYPE[row.targetType])
  }
  const fallback = []
  for (const row of identityEntities(item)) {
    fallback.push({ key: `object:${row.key}`, targetType: 'object', targetKey: row.key, entityKey: row.key, label: row.name, reason: row.reason })
  }
  for (const row of attributeTargetRows(item)) {
    fallback.push({ key: `attribute:${row.key}`, targetType: 'attribute', targetKey: row.attributeKey, entityKey: row.entityKey, label: row.label, reason: row.reason })
  }
  for (const row of relationshipTargetRows(item)) {
    fallback.push({ key: `relationship:${row.key}`, targetType: 'relationship', targetKey: row.key, entityKey: '', label: row.label, reason: row.statusLabel })
  }
  // 2026-10-15：属性来源引用失效原来只把 targets 平铺成标签（用户报「右侧没有列出每一行 + 行内按钮」）——
  // 现在也走「逐条处理」行 + 行内按钮，和其它检查项形式统一。
  // （关系类不必在这里补：`isRelationshipTodo` 已覆盖 `*relationship*`，早有逐行「编辑关系」。）
  for (const row of attributeSourceRefRows(item, t)) fallback.push(row)
  // 本体「还没落库」的空态项（域/对象/属性）同样给一行 + 按钮，行自带 emit。
  for (const row of ontologyEmptyStateRows(item, t)) fallback.push(row)
  return fallback.filter(row => row.targetKey || row.emit)
}

function detailRowAction(row = {}) {
  if (row.readOnly) return { action: 'edit-attribute', label: t('查看属性') }
  if (row.actionLabel) return { action: row.emit?.action || 'ai', label: row.actionLabel }
  const spec = ROW_ACTION_BY_TYPE[row.targetType] || ROW_ACTION_BY_TYPE.object
  return { action: spec.action, label: spec.label }
}

function detailRowEvent(row = {}) {
  if (row.emit) return { ...row.emit, ...(row.targetKey ? { targetKey: row.targetKey } : {}) }
  const spec = ROW_ACTION_BY_TYPE[row.targetType] || ROW_ACTION_BY_TYPE.object
  if (row.targetType === 'attribute') {
    return { action: spec.action, targetKey: row.entityKey, attributeKey: row.targetKey }
  }
  return { action: spec.action, targetKey: row.targetKey || row.entityKey }
}

// 该问题是否已经给出「逐条处理」结构化明细。有明细时详情区只留「标题 + 逐条处理 + 底部按钮」：
// 同一批对象/属性/关系在标题、问题说明、涉及明细、定位信息、处理建议里各说一遍是冗余
// （用户 2026-10-12：「很多都是没有用的冗余信息，应该全部都可以删掉」）。
// 用户 2026-10-14：**源字段级待办也要「一行一行处理」**。
// 这类问题（来源字段全空 / 字段语义依据不足 / 字段覆盖不完整 / Schema 识别不完整）原来只是把
// `targets` 当标签平铺成「涉及明细」，没有其他条目那样的逐条行 + 行内动作，用户提"形式不统一"。
// 这里把每个来源字段渲染成一行，行内给「查看字段覆盖」（去字段覆盖面板按表逐字段处置）。
const FIELD_LEVEL_ISSUE_KINDS = new Set([
  'mapping_source_field_all_null',
  'source_field_semantic_exception',
  'source_field_coverage_incomplete',
  'source_schema_recognition_incomplete',
])

function fieldTargetRows(item = {}) {
  const kind = String(item?.issue_kind || '').toLowerCase()
  // 2026-10-15（用户：发布检查里有的检查项右侧只平铺标签、没有逐行按钮，形式不统一）：
  // 「本体模型尚未落库字段映射」是**对象级聚合事实**（targets 只是一个计数，如 387），
  // 没有逐字段明细可拆 ⇒ 至少给出一行 + 落点按钮「查看字段覆盖」，而不是只丢一个数字标签。
  // 构造规则抽在 `governanceTodoRowBuilders.js`（纯函数、有单测）。
  if (mappingMissingCoverageRows(item, t).length) return mappingMissingCoverageRows(item, t)
  if (!FIELD_LEVEL_ISSUE_KINDS.has(kind)) return []
  // 2026-10-15（用户附图："需要列出具体是哪个字段，并且每行有操作按钮"）：
  // 「源字段尚未全部完成建模」原来用 `item.targets`（**表级**文本，如「…数据 · 订单快照 · 1 个字段」）渲染，
  // 用户只看到"哪张表少 1 个字段"、看不到**是哪个字段**，行里也没有按钮。
  // item 上已经带**字段级**的 `scope_source_fields`（datasource_id/table_name/field_name，与门禁同源）⇒ 直接逐字段成行，
  // 每行给「去数据来源查看」：关掉弹框并把左栏切到「数据来源」（复用已验证可用的 open-source-identity 同款路径）。
  const scopedFields = Array.isArray(item.scope_source_fields) ? item.scope_source_fields : []
  if (kind === 'source_field_coverage_incomplete' && scopedFields.length) {
    return scopedFields
      .map((raw, index) => {
        const table = String(raw?.table_name || '').trim()
        const field = String(raw?.field_name || '').trim()
        if (!table && !field) return null
        // 中文名优先（用户看「缺陷类型字典 · 主键ID」比看 dict_defect_type.id 直观），没有再用技术名
        const tableLabel = String(raw?.table_comment || '').trim() || table || t('未知表')
        const fieldLabel = String(raw?.field_comment || '').trim() || field
        const label = fieldLabel ? `${tableLabel} · ${fieldLabel}` : tableLabel
        return {
          key: `coverage-field:${index}:${table}.${field}`,
          label,
          // 与后端口径一致：这些字段"还没有建成本体属性"（覆盖率缺口的分子/分母见 ontology_workbench_coverage）
          reason: t('这个源字段还没建成本体属性'),
          tableName: table,
          fieldName: field,
          actionLabel: t('去数据来源查看'),
          emit: { action: 'open-source-tables', targetKey: table,
            sourceLocator: { datasource_id: raw.datasource_id, table_name: table, field_name: field } },
        }
      })
      .filter(Boolean)
  }
  const targets = Array.isArray(item.targets) ? item.targets : []
  return targets
    .map((raw, index) => {
      const label = String(raw || '').trim()
      if (!label) return null
      // 目标文本里通常带 `表.字段`（有时夹在「对象 · 属性：表.字段 全部 N 行为空」里），取第一处。
      const matched = label.match(/([A-Za-z0-9_]+)\.([A-Za-z0-9_]+)/)
      return {
        key: `field:${index}:${label}`,
        label,
        tableName: matched ? matched[1] : '',
        fieldName: matched ? matched[2] : '',
        // 2026-10-15：这条 item 后端只给了**表级** targets（如「… · 缺陷类型字典 · 21 个字段」），
        // 字段级清单还没随接口下发 ⇒ 这里至少保证**每行都有可用的动作按钮**
        // （去「数据来源」看这张表的字段并建成本体属性），字段名等后端补 `scope_source_fields` 后即可逐字段展示。
        actionLabel: t('去数据来源查看'),
        emit: { action: 'open-source-tables', targetKey: matched ? matched[1] : '' },
      }
    })
    .filter(Boolean)
}

// ── 2026-10-15（用户：发布检查里有的检查项右侧只有标签、没有逐行操作按钮）──
// `invalid_attribute_source_field_refs`：本体属性引用的源字段在当前 Schema 里不存在 ⇒ 逐行「编辑属性」；
// `missing_field_mappings`：对象级聚合事实 ⇒ 一行 + 「查看字段覆盖」。
// 构造规则抽到 `governanceTodoRowBuilders.js`（纯函数、有单测），组件只负责渲染与动作分发。
// 关系类不在这里补：`isRelationshipTodo`/`relationshipTargetRows` 已经覆盖 `*relationship*` 形态。

function hasRowDetails(item = {}) {
  return Boolean(
    detailRows(item).length
    || scopeReferenceRows(item).length
    || fieldTargetRows(item).length
  )
}

// 属性类待办逐属性明细行：每条给出「对象 · 属性」，并可直接编辑该属性
// （2026-10-12 用户要求：不要只给一个「打开映射画布」，用户不知道映射画布怎么用）。
function attributeTargetRows(item = {}) {
  const kind = String(item?.issue_kind || '').toLowerCase()
  if (
    kind !== 'source_backed_attribute_without_field_mapping'
    && kind !== 'attribute_mapping_missing'
    && kind !== 'competing_composition_mapping_sources'
  ) return []
  const rows = Array.isArray(item.attribute_targets) ? item.attribute_targets : []
  return rows
    .map(row => {
      const entityKey = String(row?.entity_key || '').trim()
      const attributeKey = String(row?.attribute_key || '').trim()
      const entityName = String(row?.entity_name || entityKey || '').trim()
      const attributeName = String(row?.attribute_name || attributeKey || '').trim()
      const label = entityName && attributeName ? `${entityName} · ${attributeName}` : (attributeName || entityName)
      return {
        key: `${entityKey}.${attributeKey}`,
        entityKey,
        attributeKey,
        entityName,
        attributeName,
        label,
        reason: String(row?.reason || '').trim() || t('还没有绑定来源字段'),
      }
    })
    .filter(row => row.attributeKey || row.entityKey)
}

// 关系类待办逐条处理行：优先使用后端逐条明细（含状态），退化为 targets 技术标识
function relationshipTargetRows(item = {}) {
  if (!isRelationshipTodo(item)) return []
  const details = Array.isArray(item.target_details) ? item.target_details : []
  if (details.length) {
    return details
      .map(detail => {
        const key = String(detail?.key || detail?.relationship_key || '').trim()
        const status = String(detail?.status || detail?.materialization_status || 'pending').trim()
        return {
          key,
          label: String(detail?.label || detail?.predicate_zh || key || '').trim() || key,
          status,
          statusLabel: RELATION_STATUS_LABELS[status] || detail?.statusLabel || status || t('待校验'),
        }
      })
      .filter(row => row.key)
  }
  const targets = Array.isArray(item.rawTargets) && item.rawTargets.length
    ? item.rawTargets
    : (Array.isArray(item.targets) ? item.targets : [])
  return targets
    .map(target => {
      const key = String(target || '').trim()
      return { key, label: key, status: 'pending', statusLabel: t('待校验') }
    })
    .filter(row => row.key)
}
</script>


<style scoped>
.governance-todo-title {
  min-width: 0;
  /* 用户 2026-10-10：标题与顶级 TAB 同处一行 —— 胶囊轨道 36px 高、标题 16px 字，
     用 center 对齐（原来只有文字时是 baseline）。右侧给 antd 关闭按钮留出空间。 */
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 14px;
  padding-right: 36px;
}

.governance-todo-title strong {
  color: #0f172a;
  font-size: 16px;
}
/* 标题右侧那句「本体问题、建模范围冲突…统一处理」已按用户要求去掉（2026-10-10），
   原来的 `.governance-todo-title span` 样式随之删除，别再加回来。 */

.governance-todo-body {
  display: flex;
  flex-direction: column;
  min-height: 0;
  max-height: calc(100dvh - 160px);
  padding: 4px 2px;
}
/* Keep the three panes stable when selecting a short or a long issue. Empty checks stay compact. */
.governance-todo-body:has(.governance-todo-layout:not(.without-items)) {
  height: min(66dvh, 740px);
}
.governance-todo-body > :not(.ant-spin-nested-loading) { flex: none; }
.governance-todo-body :deep(.ant-spin-nested-loading),
.governance-todo-body :deep(.ant-spin-container) {
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  min-height: 0;
}

/* 加载中不再把内容变成不可点（用户 2026-10-16：右栏「AI 处理」点了没反应）。
   antd `<a-spin>` 给内容加 `.ant-spin-blur { pointer-events: none }` —— 大项目刷新一次几十秒，
   期间列表与右栏动作全部失效，用户只会看到"按钮点不了"。这里只把交互放回来，
   变淡的 loading 视觉保留；点击用的是已渲染的那份数据，安全。 */
.governance-todo-body :deep(.ant-spin-blur) {
  pointer-events: auto;
}

.governance-todo-topbar {
  display: flex;
  align-items: center;
  gap: 8px 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.governance-todo-topbar.is-compact {
  padding: 12px;
  border-radius: 8px;
  background: #f8fafc;
}

.governance-todo-check-note {
  display: grid;
  gap: 3px;
  flex: 1 1 220px;
  min-width: 0;
  font-size: 12px;
  color: #64748b;
  overflow-wrap: anywhere;
}

.governance-todo-check-note strong {
  color: #334155;
  font-size: 13px;
  font-weight: 600;
}

.governance-todo-check-note.is-warning strong {
  color: #975a16;
}

.governance-todo-ai-note {
  margin: 0 0 10px;
  font-size: 12px;
  color: #64748b;
}

.governance-todo-check-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 6px;
  margin-inline-start: auto;
}

/* 按成因分组的分门别类 TAB */
.governance-todo-group-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  /* 用户 2026-09-30：这层分类与下方"搜索 + 处置状态"叠成三层，视觉偏重 ⇒ 收紧间距与尺寸做轻。 */
  margin-bottom: 8px;
}

.governance-todo-group-tabs button {
  height: 24px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 0 9px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #fff;
  color: #64748b;
  cursor: pointer;
  font: inherit;
  font-size: 11px;
  line-height: 22px;
}

/* 同上一批风格统一：原来用靛蓝（#c7d2fe/#f8faff/#4f46e5/#eef2ff）偏离系统中性色，改中性。 */
.governance-todo-group-tabs button:hover {
  border-color: #cbd5e1;
  background: #f8fafc;
  color: #475569;
}

.governance-todo-group-tabs button.active {
  border-color: #cbd5e1;
  background: #f1f5f9;
  color: #0f172a;
  font-weight: 600;
}

.governance-todo-group-tabs button i {
  min-width: 16px;
  height: 16px;
  padding: 0 5px;
  border-radius: 999px;
  background: rgba(100, 116, 139, .12);
  color: inherit;
  font-size: 10px;
  font-style: normal;
  font-weight: 700;
  line-height: 16px;
  text-align: center;
}

.governance-todo-group-tabs button.active i {
  background: rgba(79, 70, 229, .14);
}

/* ── 发布进度引导（极简横排步骤条 + 聚焦面板；浅灰表面与弹框区隔，状态只用 Ant 图标色表达） ── */
.governance-guide {
  margin-bottom: 12px;
  padding: 10px 12px 12px;
  border-radius: 8px;
  background: #f7f8fa;
}

.governance-guide-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 10px;
}

.governance-guide-head strong {
  color: #0f172a;
  font-size: 13px;
  font-weight: 600;
}

.governance-guide-summary {
  color: #64748b;
  font-size: 11px;
}

.governance-guide-summary--blocked {
  color: #b45309;
  font-weight: 600;
}

/* 建模健康度分数（用户 2026-09-30 并入发布检查）：中性小胶囊，不抢「还差几步」的主信息。 */
.governance-guide-health {
  display: inline-flex;
  align-items: baseline;
  gap: 3px;
  padding: 1px 8px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #f8fafc;
  color: #64748b;
  font-size: 11px;
  white-space: nowrap;
}

.governance-guide-health strong {
  color: #0f172a;
  font-size: 13px;
  font-weight: 650;
}

.governance-guide-health em {
  color: #94a3b8;
  font-size: 10px;
  font-style: normal;
}

.governance-guide-metrics {
  color: #94a3b8;
  font-size: 11px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.governance-guide-head-actions {
  margin-left: auto;
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.governance-guide-refresh {
  color: #64748b;
}

/* 横排步骤条：五个小节点用细线连接，状态只用图标颜色表达 */
/* 用户 2026-09-30：顶部用**简单胶囊**表达"哪几类还有多少问题"（替代原来的步骤条）。
   只读、不可点；颜色只用系统中性色 + 一个琥珀色表示"有阻断"。 */
/* 用户 2026-09-30：**一个筛选区、一排两组 chips**，都可切换 ——
   左：按问题归属（建模 / 身份 / 关系）筛；右：按处置状态（待处理 / 已忽略 / 全部）筛。 */
.governance-filter-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 10px;
}
.governance-guide-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 0;
}

/* 用户 2026-09-30：**两组筛选 chip 样式统一**（同样高度/圆角/字号/配色），
   一组按维度（对象/属性/关系/源字段）、一组按处置状态（待处理/已忽略/全部）。 */
.governance-guide-pill,
.governance-todo-status-filter button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 24px;
  padding: 0 9px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #fff;
  color: #475569;
  font: inherit;
  font-size: 11px;
  line-height: 22px;
  cursor: pointer;
}

.governance-guide-pill:hover,
.governance-todo-status-filter button:hover {
  border-color: #cbd5e1;
  background: #f8fafc;
  color: #0f172a;
}

.governance-guide-pill.is-active,
.governance-todo-status-filter button.active {
  border-color: #cbd5e1;
  background: #f1f5f9;
  color: #0f172a;
  font-weight: 650;
}

.governance-guide-pill i,
.governance-todo-status-filter button i {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 15px;
  height: 15px;
  padding: 0 4px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 10px;
  font-style: normal;
  font-weight: 650;
}
.governance-guide-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 22px;
  padding: 0 9px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #f8fafc;
  color: #475569;
  font-size: 11px;
  line-height: 20px;
}

.governance-guide-pill:hover {
  border-color: #cbd5e1;
  background: #f8fafc;
  color: #0f172a;
}

.governance-guide-pill.is-active {
  border-color: #cbd5e1;
  background: #f1f5f9;
  color: #0f172a;
  font-weight: 650;
}

.governance-guide-pill i {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 15px;
  height: 15px;
  padding: 0 4px;
  border-radius: 999px;
  background: #fef3c7;
  color: #b45309;
  font-size: 10px;
  font-style: normal;
  font-weight: 650;
}

.governance-guide-pill i.is-hint {
  background: #e2e8f0;
  color: #475569;
}
.governance-guide-steps {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  align-items: center;
  gap: 0;
}

.governance-guide-steps-item {
  flex: 1;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-width: 0;
  padding: 4px 6px;
  border-radius: 6px;
  color: #64748b;
  cursor: pointer;
  font-size: 12px;
}

/* 步骤之间的细分隔线（独立元素，悬停/选中底色不会遮住） */
.governance-guide-steps-sep {
  list-style: none;
  flex: 0 0 auto;
  width: 14px;
  height: 1px;
  margin: 0 2px;
  background: #d8dee8;
}

.governance-guide-steps-item:hover {
  color: #4f46e5;
  background: #f5f6ff;
}

.governance-guide-steps-item.is-done {
  color: #94a3b8;
}

.governance-guide-steps-item.is-blocked {
  color: #b45309;
}

.governance-guide-steps-item.is-hint {
  color: #64748b;
}

/* 选中态：靛蓝实底 + 白字药丸，与未选中的灰字形成明确对比（唯一强调色） */
.governance-guide-steps-item.is-active,
.governance-guide-steps-item.is-active.is-done,
.governance-guide-steps-item.is-active.is-blocked,
.governance-guide-steps-item.is-active.is-hint,
.governance-guide-steps-item.is-active.governance-guide-step--ready,
.governance-guide-steps-item.is-active.governance-guide-step--pending,
.governance-guide-steps-item.is-active.governance-guide-step--published,
.governance-guide-steps-item.is-active.governance-guide-step--blocked {
  background: #4f46e5;
  color: #ffffff;
  font-weight: 600;
}

/* 「全部」视图下选中项所属步骤的轻量提示（不抢选中态） */
.governance-guide-steps-item.is-current {
  box-shadow: inset 0 0 0 1px #c7d2fe;
  background: #f8faff;
  color: #4338ca;
}

.governance-guide-steps-item.is-active .governance-guide-steps-count,
.governance-guide-steps-item.is-active .governance-guide-steps-count--hint,
.governance-guide-steps-item.is-active .governance-guide-steps-count--all {
  background: rgba(255, 255, 255, .22);
  color: #ffffff;
}

.governance-guide-steps-icon {
  flex: none;
  font-size: 13px;
  line-height: 1;
}

.governance-guide-steps-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.governance-guide-steps-count {
  min-width: 14px;
  height: 14px;
  padding: 0 4px;
  border-radius: 999px;
  background: #fef3c7;
  color: #92400e;
  font-size: 10px;
  font-style: normal;
  font-weight: 700;
  line-height: 14px;
  text-align: center;
}

.governance-guide-steps-count--hint {
  background: #e2e8f0;
  color: #475569;
}

.governance-guide-steps-count--all {
  background: #eef2ff;
  color: #4f46e5;
}

.governance-guide-steps-item--final.governance-guide-step--ready {
  color: #4f46e5;
}

.governance-guide-steps-item--final.governance-guide-step--pending {
  color: #64748b;
}

.governance-guide-steps-item--final.governance-guide-step--published {
  color: #16a34a;
}

.governance-guide-steps-item--final.governance-guide-step--blocked {
  color: #94a3b8;
}

/* 概览面板：只给当前选中步骤的结论与指引（一行），问题明细统一在下方联动列表处理；
   白色表面置于浅灰引导卡内，形成两层区隔 */
.governance-guide-panel {
  margin-top: 10px;
  padding: 8px 10px;
  border: 1px solid #eef2f7;
  border-radius: 6px;
  background: #ffffff;
}

.governance-guide-panel-title {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 4px;
  color: #334155;
  font-size: 12px;
  font-weight: 600;
}

.governance-guide-panel-state {
  color: #94a3b8;
  font-size: 11px;
  font-weight: 400;
}

.governance-guide-gaps {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.governance-guide-gap-title {
  flex: 1;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: #475569;
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ── 左右分栏：左问题列表 + 右详情与处理 ── */
.governance-todo-layout {
  display: grid;
  flex: 1 1 auto;
  min-height: 0;
  grid-template-rows: minmax(0, 1fr);
  /* 用户 2026-09-30 拍板：**三栏** —— 概览（分数/率/完成度）| 问题列表 | 选中明细 */
  grid-template-columns: 176px minmax(0, 1fr) minmax(0, 1.05fr);
  align-items: stretch;
  gap: 12px;
}

.governance-todo-layout.without-items {
  grid-template-columns: 176px minmax(0, 1fr);
}

/* 左栏概览卡片（用户 2026-09-30：分数与各率要"显眼"） */
.governance-overview {
  min-height: 0;
  overflow-y: auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

/* `.governance-overview-score*`（大号分数 + 按分数着色）随 2026-10-14「彻底删掉建模质量分数」一并删除：
   元素已经不再渲染，留着就是死样式。进度条 `.governance-overview-bar` 仍在给三个比率用，保留。 */

.governance-overview-list {
  display: grid;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

/* 源侧未定唯一标识（建议级）：与三个比率不同——它有**动作**，所以单独一张卡片，且不进阻断计数。
   2026-10-15 用户："提示样式太粗糙" ⇒ 暖色建议卡（背景+圆角+细边，无任何左侧竖条）、
   计数做胶囊、说明降一级、按钮做成明确可点。 */
.governance-overview-source-identity {
  display: grid;
  gap: 8px;
  padding: 12px 13px;
  border: 1px solid #fde68a;
  border-radius: 10px;
  background: #fffbeb;
}
.governance-overview-source-identity .governance-overview-line { align-items: center; }
.governance-overview-source-identity .governance-overview-line > span { color: #92400e; font-size: 12.5px; font-weight: 500; }
.governance-overview-source-identity .governance-overview-guide { color: #a16207; font-size: 11.5px; line-height: 1.65; font-style: normal; }
.governance-overview-source-identity__count {
  display: inline-flex;
  align-items: baseline;
  gap: 2px;
  padding: 1px 9px;
  border-radius: 999px;
  background: #fef3c7;
  color: #b45309;
  font-size: 12px;
  font-weight: 600;
}
.governance-overview-source-identity__count em { font-style: normal; font-size: 11px; font-weight: 500; opacity: .85; }
.governance-overview-source-identity__entry { justify-self: start; margin-top: 2px; }

.governance-overview-list li {
  display: grid;
  gap: 1px;
}

.governance-overview-list span {
  color: #64748b;
  font-size: 11px;
}

.governance-overview-list strong {
  color: #1e293b;
  font-size: 15px;
  font-weight: 650;
  line-height: 18px;
}

.governance-overview-list em {
  color: #94a3b8;
  font-size: 11px;
  font-style: normal;
  font-weight: 500;
}
.governance-todo-left {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow-y: auto;
}
.governance-todo-left > :not(.governance-todo-list) { flex: none; }

.governance-todo-toolbar {
  margin-bottom: 8px;
  display: grid;
  gap: 8px;
}

.governance-todo-search { width: 100%; }

/* 处置状态筛选（待处理 / 已忽略 / 全部）：与分组 TAB 同款胶囊，仅更紧凑 */
.governance-todo-status-filter {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.governance-todo-status-filter button {
  height: 24px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 0 10px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #fff;
  color: #64748b;
  cursor: pointer;
  font: inherit;
  font-size: 12px;
}

.governance-todo-status-filter button:hover {
  border-color: #c7d2fe;
  background: #f8faff;
  color: #4f46e5;
}

.governance-todo-status-filter button.active {
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4f46e5;
  font-weight: 600;
}

.governance-todo-status-filter button i {
  font-style: normal;
  color: #94a3b8;
  font-variant-numeric: tabular-nums;
}

.governance-todo-status-filter button.active i { color: #4f46e5; }

.governance-todo-list {
  display: grid;
  gap: 6px;
  min-height: 0;
  overflow-y: auto;
  padding-right: 4px;
}

.governance-todo-row {
  display: grid;
  align-items: center;
  padding: 9px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
  cursor: pointer;
  transition: border-color .14s ease, background .14s ease;
}

.governance-todo-row:hover {
  border-color: #c7d2fe;
  background: #f8faff;
}

.governance-todo-row.selected {
  border-color: #818cf8;
  background: #eef2ff;
}

.governance-todo-block-tag {
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 8px;
  border: 1px solid #fecaca;
  border-radius: 999px;
  background: #fff;
  color: #dc2626;
  font-size: 11px;
  font-weight: 600;
  line-height: 16px;
}

/* 用户 2026-09-30：非阻断项也要有标签（原来只有「阻断」有），
   中性灰表达"建议、不阻断"，与红色的阻断标签形成明确区分。 */
/* 维度标签（统一口径：对象 / 属性 / 关系 / 源字段 / 建模完整度）与分组标题 */
.governance-todo-dim-tag {
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 8px;
  border: 1px solid #dbeafe;
  border-radius: 999px;
  background: #f8fafc;
  color: #475569;
  font-size: 11px;
  font-weight: 600;
  line-height: 16px;
  white-space: nowrap;
}

.governance-todo-group-head {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 10px 0 6px;
  padding: 0 2px;
  color: #64748b;
  font-size: 11px;
  font-weight: 600;
}

.governance-todo-group-head:first-child {
  margin-top: 0;
}

.governance-todo-group-head i {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 16px;
  height: 16px;
  padding: 0 5px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 10px;
  font-style: normal;
}
.governance-todo-advice-tag {
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 8px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #f8fafc;
  color: #64748b;
  font-size: 11px;
  font-weight: 600;
  line-height: 16px;
}

/* 已忽略的本体问题：整体置灰、仅保留“重新打开”动作 */
.governance-todo-row.is-ignored {
  background: #f8fafc;
}

.governance-todo-row.is-ignored .governance-todo-head strong,
.governance-todo-row.is-ignored .governance-todo-row-targets {
  color: #94a3b8;
}

.governance-todo-ignored-tag {
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 8px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #f8fafc;
  color: #94a3b8;
  font-size: 11px;
  line-height: 16px;
}

.governance-todo-main {
  min-width: 0;
  display: grid;
  gap: 4px;
}

.governance-todo-head {
  min-width: 0;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.governance-todo-head strong {
  min-width: 0;
  overflow: hidden;
  color: #0f172a;
  font-size: 13px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.governance-todo-row-targets {
  margin: 0;
  color: #64748b;
  font-size: 11px;
  line-height: 16px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ── 右栏详情 ── */
.governance-todo-detail {
  min-width: 0;
  /* 用户 2026-09-30：去掉固定 420px 最小高度（内容少时右侧会留一大片空白） */
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 14px 16px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.governance-todo-detail-head {
  display: grid;
  gap: 6px;
  padding-bottom: 10px;
  border-bottom: 1px solid #eef2f7;
}

.governance-todo-detail-title {
  color: #0f172a;
  font-size: 15px;
  line-height: 22px;
  overflow-wrap: anywhere;
}

.governance-todo-detail-meta {
  color: #94a3b8;
  font-size: 11px;
  line-height: 16px;
}

.governance-todo-detail-section {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 5px;
}

.governance-todo-detail-label {
  color: #94a3b8;
  font-size: 11px;
  font-weight: 600;
  line-height: 16px;
}

.governance-todo-detail-section p {
  margin: 0;
  color: #334155;
  font-size: 12px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.governance-todo-detail-suggestion {
  color: #92400e !important;
}

.governance-todo-target-list {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
}

.governance-todo-target-tag {
  max-width: 420px;
  display: inline-block;
  padding: 1px 8px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #f8fafc;
  color: #334155;
  font-size: 11px;
  line-height: 18px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.governance-todo-target-action-list {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 6px;
}

.governance-todo-target-action-row {
  min-width: 0;
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 10px;
  padding: 7px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.governance-todo-target-action-copy {
  flex: 1 1 155px;
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  justify-items: start;
  gap: 3px;
  overflow-wrap: anywhere;
}
.governance-todo-target-action-copy > * { max-width: 100%; white-space: normal; }
.governance-todo-target-action-copy strong { font-size: 12px; line-height: 20px; }
.governance-todo-target-reason { color: #475569; font-size: 12px; line-height: 1.55; }
.governance-todo-target-action-row > :not(.governance-todo-target-action-copy) {
  flex: 0 0 auto;
  max-width: 100%;
  margin-inline-start: auto;
}

.governance-todo-relation-status {
  flex: none;
  padding: 0 8px;
  border-radius: 999px;
  font-size: 11px;
  line-height: 18px;
}

.governance-todo-relation-status--pending {
  background: #eff6ff;
  color: #1d4ed8;
}

.governance-todo-relation-status--blocked {
  background: #fef2f2;
  color: #b91c1c;
}

.governance-todo-relation-status--stale {
  background: #fff7ed;
  color: #c2410c;
}

/* 建模范围冲突归一化：逐条明细的来源/类型标签（浅底圆角，不用左侧竖条） */
.governance-todo-detail-hint {
  margin: 0 0 8px;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.governance-todo-scope-source {
  flex: none;
  padding: 0 8px;
  border-radius: 999px;
  background: #fef3c7;
  color: #b45309;
  font-size: 11px;
  line-height: 18px;
}

.governance-todo-scope-kind {
  flex: none;
  padding: 0 8px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 11px;
  line-height: 18px;
}

.governance-todo-relation-status--validated {
  background: #f0fdf4;
  color: #15803d;
}

.governance-todo-relation-status--not_required {
  background: #f1f5f9;
  color: #64748b;
}

.governance-todo-detail-locator {
  display: grid;
  gap: 4px;
  margin: 0;
}

.governance-todo-detail-locator > div {
  display: grid;
  grid-template-columns: 64px minmax(0, 1fr);
  gap: 8px;
  align-items: start;
}

.governance-todo-detail-locator dt {
  margin: 0;
  color: #94a3b8;
  font-size: 11px;
  line-height: 18px;
}

.governance-todo-detail-locator dd {
  min-width: 0;
  margin: 0;
  color: #1e293b;
  font-size: 12px;
  line-height: 18px;
  overflow-wrap: anywhere;
}

.governance-todo-detail-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  flex: none;
  padding: 10px 0 2px;
  border-top: 1px solid #eef2f7;
  background: #fff;
}

.governance-todo-detail-empty {
  min-height: 420px;
  display: grid;
  place-items: center;
  color: #94a3b8;
  font-size: 12px;
}

.governance-todo-empty {
  display: grid;
  min-height: 220px;
  place-items: center;
  color: #64748b;
  font-size: 12px;
}

@media (max-width: 860px) {
  /* Stacked panes: let the body scroll between them; keep the modal footer outside. */
  .governance-todo-body { display: block; overflow: auto; }
  .governance-todo-layout { grid-template-columns: minmax(0, 1fr); grid-template-rows: auto; }
  .governance-overview, .governance-todo-left { overflow: visible; }
  .governance-todo-list { max-height: 260px; }
  .governance-todo-detail .governance-detail-content { overflow: visible; }
}
</style>


<style scoped>
/* 用户 2026-09-30：发布检查弹框的底部操作条（替代原来混在说明行里的小按钮）。
   2026-10-10：两个顶级 TAB（发布检查 / 版本与发布）共用这一条；它现在已经不在滚动区内，
   因此不再需要 sticky，位置固定在弹框底部即可。左右分布 = 关闭（次要）/ 发布本体版本（主操作）。 */
.governance-footer-actions {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}
.governance-footer {
  display: flex;
  align-items: center;
  /* 用户 2026-09-30：关闭与发布**挨着靠右**（原来关闭贴在弹框左边缘）。 */
  justify-content: flex-end;
  gap: 12px;
  padding: 10px 4px 2px;
  margin-top: 10px;
  background: #fff;
  border-top: 1px solid #f1f5f9;
}

/* 顶级 TAB 已并入标题行（见 .governance-todo-title），这里不再有独立的 TAB 行容器。
   原来那句 "自写 .xxx-tabs / .xxx-tab 样式" 的禁令仍然有效：样式全部来自共享件 WorkbenchSegmentedTabs。 */

.governance-version-pane {
  min-width: 0;
}
/* 0 待办时空态不再撑出大片空白（原来弹框中部留 ~300px 空）。 */
.governance-empty,
.governance-guide-empty {
  min-height: 0 !important;
  padding: 8px 0 !important;
}
</style>

<style scoped>
/* 用户 2026-09-30（修正上一轮的错误）：上一轮我写的选择器 `.governance-empty / .governance-guide-empty`
   在组件里**并不存在**（实测 bodyEmptyH=null，"压矮空态"根本没生效）。真实类名是
   `.governance-todo-empty`（L154 / L359）与 `.governance-todo-detail-empty`（L356）。
   这里按真实类名收口：0 待办时不再撑出约 300px 的大片空白。 */
.governance-todo-empty,
.governance-todo-detail-empty {
  min-height: 0 !important;
  padding-top: 10px !important;
  padding-bottom: 10px !important;
  margin: 0 !important;
}
/* 用户 2026-09-30：这两组 chip 的统一规则**放在样式块末尾**——
   前面各自还有一条旧规则（高度/字号不同），按"后写生效"这里才是最终值。 */
.governance-guide-pill,
.governance-todo-status-filter button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 24px;
  padding: 0 9px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #fff;
  color: #475569;
  font: inherit;
  font-size: 11px;
  line-height: 22px;
  cursor: pointer;
}

.governance-guide-pill.is-active,
.governance-todo-status-filter button.active {
  border-color: #cbd5e1;
  background: #f1f5f9;
  color: #0f172a;
  font-weight: 650;
}

.governance-guide-pill i,
.governance-todo-status-filter button i {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 15px;
  height: 15px;
  padding: 0 4px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 10px;
  font-style: normal;
  font-weight: 650;
}
/* ═══════════════════════════════════════════════════════════════════════════
   用户 2026-09-30：「太丑了、太乱了」→ 统一色彩 / 布局 / 字号（放在样式块末尾，后写生效）
   设计约定：
   · 字号阶梯：11（辅助）/ 12（正文）/ 13（强调）/ 20（分数）——去掉 10px 与 28px 的突兀值
   · 灰阶三种：#0f172a 主文 / #64748b 次文 / #94a3b8 弱化
   · 卡片：白底 + #eef2f7 发丝线 + 10px 圆角；列表行改为扁平行 + 发丝分隔（不再每行一个描边卡片）
   ═══════════════════════════════════════════════════════════════════════════ */

/* 1) 三栏容器与卡片：统一圆角/边线/内边距 */
.governance-overview,
.governance-todo-detail {
  border: 1px solid #eef2f7;
  border-radius: 10px;
  padding: 14px;
  background: #fff;
}

/* Only the content scrolls. Both action bars occupy real layout space, never overlaying a field. */
.governance-todo-detail { overflow: hidden; gap: 0; }
.governance-detail-content {
  flex: 1 1 auto;
  min-height: 0;
  min-width: 0;
  overflow: auto;
  overscroll-behavior: contain;
  scrollbar-gutter: stable;
  padding: 0 4px 8px 0;
}
.governance-detail-content > * + * { margin-top: 12px; }
.governance-detail-content:focus-visible { outline: 2px solid #818cf8; outline-offset: -2px; }

/* 2) 左栏概览：只留「标签 + 数值」两列节奏（分数已在 2026-10-14 删除） */
.governance-overview {
  gap: 12px;
}

.governance-overview-list {
  gap: 10px;
}

.governance-overview-list span {
  color: #64748b;
  font-size: 11px;
  line-height: 14px;
}

.governance-overview-list strong {
  color: #0f172a;
  font-size: 13px;
  font-weight: 650;
  line-height: 16px;
}

.governance-overview-list em {
  color: #94a3b8;
  font-size: 11px;
  font-style: normal;
  font-weight: 500;
}

/* 3) 筛选区：两组 chip 字号/高度一致，行间距统一 */
.governance-filter-bar {
  gap: 8px;
  margin: 0 0 10px;
}

.governance-guide-pill,
.governance-todo-status-filter button {
  height: 24px;
  padding: 0 10px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #fff;
  color: #64748b;
  font-size: 11px;
  line-height: 22px;
}

.governance-guide-pill.is-active,
.governance-todo-status-filter button.active {
  border-color: #cbd5e1;
  background: #f1f5f9;
  color: #0f172a;
  font-weight: 650;
}

.governance-guide-pill i,
.governance-todo-status-filter button i {
  min-width: 15px;
  height: 15px;
  padding: 0 4px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 10px;
  font-weight: 650;
}

/* 4) 列表：改成「扁平行 + 发丝分隔」，去掉每行的描边卡片（这是"乱"的主要来源） */
.governance-todo-list {
  display: flex;
  flex-direction: column;
  gap: 0;
}

.governance-todo-row {
  border: 0;
  border-bottom: 1px solid #eef2f7;
  border-radius: 0;
  padding: 10px 8px;
  background: transparent;
}

.governance-todo-row:last-child {
  border-bottom: 0;
}

.governance-todo-row:hover {
  background: #f8fafc;
}

.governance-todo-row.selected {
  background: #f1f5f9;
  border-radius: 8px;
}

.governance-todo-group-head {
  margin: 12px 0 4px;
  padding: 0 8px;
  color: #94a3b8;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: .02em;
}

.governance-todo-group-head i {
  min-width: 15px;
  height: 15px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 10px;
}

/* 5) 行内文字：统一字号与灰阶（标题 12/650，副信息 11/次文） */
.governance-todo-head strong,
.governance-todo-detail-title {
  color: #0f172a;
  font-size: 12px;
  font-weight: 650;
  line-height: 16px;
}

.governance-todo-row-targets,
.governance-todo-scope-source {
  color: #94a3b8;
  font-size: 11px;
  line-height: 14px;
}

/* 6) 右栏明细：区标题统一，行改成扁平行 */
.governance-todo-detail-label {
  color: #94a3b8;
  font-size: 11px;
  font-weight: 600;
}

.governance-todo-target-action-row {
  border: 0;
  border-bottom: 1px solid #eef2f7;
  border-radius: 0;
  padding: 10px 4px;
  background: transparent;
}

.governance-todo-target-action-row:last-child {
  border-bottom: 0;
}

.governance-todo-target-action-copy strong {
  color: #0f172a;
  font-size: 12px;
  font-weight: 650;
}

/* 7) 页脚：按钮高度统一，间距 8px */
.governance-footer {
  padding: 12px 2px 0;
  margin-top: 12px;
  border-top: 1px solid #eef2f7;
}

.governance-footer-actions {
  gap: 8px;
}
/* 用户 2026-10-14：①左栏概览「带一点设计」——每个率配细进度条（分数已删除）；
   ②列表取消分组后，每行只留**一个**标签（维度 · 处置），颜色表达处置状态。 */
.governance-overview-bar {
  display: block;
  height: 4px;
  border-radius: 999px;
  background: #f1f5f9;
  overflow: hidden;
}

.governance-overview-bar > b {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: #cbd5e1;
}

.governance-overview-list li .governance-overview-bar > b { background: #94a3b8; }

.governance-overview-list li {
  display: grid;
  gap: 5px;
}

.governance-overview-line {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px;
}

.governance-overview-scale {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
  padding-top: 10px;
  border-top: 1px solid #eef2f7;
}

.governance-overview-scale > span {
  display: grid;
  gap: 1px;
  color: #94a3b8;
  font-size: 11px;
  text-align: center;
}

.governance-overview-scale b {
  color: #0f172a;
  font-size: 13px;
  font-weight: 650;
}

/* 列表行：一个标签说两件事 */
.governance-todo-row-tag {
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 8px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #f8fafc;
  color: #64748b;
  font-size: 11px;
  font-weight: 600;
  line-height: 16px;
  white-space: nowrap;
}

.governance-todo-row-tag.is-blocking {
  border-color: #fecaca;
  background: #fff;
  color: #dc2626;
}

.governance-todo-row-tag.is-advice {
  border-color: #e2e8f0;
  background: #f8fafc;
  color: #64748b;
}

.governance-todo-row-tag.is-ignored {
  border-color: #e2e8f0;
  background: #fff;
  color: #94a3b8;
}
/* 用户 2026-10-14：列表选中态**不用彩色边框**，改本系统中性风格。
   注意：原来的 `.governance-todo-row.selected { border-color:#818cf8; background:#eef2ff }`
   是两个类的选择器，比单类的 `.governance-todo-row` 更具体，**光"写在后面"赢不了**，
   必须同样用两个类（再加一层外层）才能覆盖。 */
.governance-todo-list .governance-todo-row.selected {
  border: 0;
  border-bottom: 1px solid #eef2f7;
  border-radius: 8px;
  background: #f1f5f9;
  box-shadow: none;
}

.governance-todo-list .governance-todo-row.selected .governance-todo-head strong {
  color: #0f172a;
}
/* 用户 2026-10-14：右栏行里的**黄色小标**（「没接数据来源」「来源 X（已排除建模）」）在这套中性配色里很突兀
   ⇒ 改中性（浅灰底 + 次文色）；同理清掉遗留的琥珀计数底色（步骤条计数/胶囊计数）。
   （原注里"分数按区间着色的琥珀保留"已作废：分数本身在 2026-10-14 删掉了。） */
.governance-todo-scope-source {
  background: #f1f5f9;
  color: #64748b;
}

.governance-guide-steps-count,
.governance-guide-steps-count--hint,
.governance-guide-steps-count--all {
  background: #f1f5f9;
  color: #64748b;
}

.governance-guide-pill i,
.governance-guide-pill i.is-hint {
  background: #f1f5f9;
  color: #64748b;
}

/* ── 筛选胶囊的**选中态**（用户 2026-10-14：「选中和不选中的状态其实有点区别？…这个功能不太显眼」）
   真因：左栏第一排（对象/属性/关系/源字段）的**未选中底色是 `#f8fafc`** —— 本文件里 `.governance-guide-pill`
   前后有两处声明，后写的那处把统一的 `#fff` 盖成了 `#f8fafc`，而选中态是 `#f1f5f9`：两种灰几乎一样，
   于是看不出选没选，"再点一下就是反选回全部"也没人知道（旁边因此补了「全部」胶囊）。
   处置：两排筛选胶囊统一成**同一套中性选中语言**（未选中白底 / 选中浅灰底 + 深字 + 深边），
   沿用 2026-10-14 的中性配色口径，不引入第二种强调色；并把「处置状态」选中计数残留的靛蓝一并归中性。
   ⚠️ 这几条必须留在**所有同名声明之后**：本文件里同名选择器有多处声明，后写生效（改样式前先 grep 全部声明）。 */
.governance-guide-pill,
.governance-todo-status-filter button {
  background: #fff;
  color: #64748b;
}
.governance-guide-pill.is-active,
.governance-todo-status-filter button.active {
  border-color: #cbd5e1;
  background: #f1f5f9;
  color: #0f172a;
  font-weight: 600;
}
/* 计数徽标：未选中灰底、选中白底（反过来才不会和所在胶囊的底色糊在一起） */
.governance-guide-pill i,
.governance-todo-status-filter button i {
  background: #f1f5f9;
  color: #64748b;
}
.governance-guide-pill.is-active i,
.governance-todo-status-filter button.active i {
  background: #fff;
  color: #475569;
}
/* 用户 2026-10-14：左栏顶部给**结论**（还要处理几项阻断 / 已可发布），每条率下面给**一句人话指引**。 */
.governance-overview-actions {
  padding-bottom: 10px;
  border-bottom: 1px solid #eef2f7;
}

.governance-overview-todo {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 4px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #f8fafc;
  color: #64748b;
  font-size: 11px;
  line-height: 16px;
}

.governance-overview-todo strong {
  color: #0f172a;
  font-size: 15px;
  font-weight: 700;
}

.governance-overview-todo.is-blocking {
  background: #fef2f2;
  color: #b91c1c;
}

.governance-overview-todo.is-blocking strong {
  color: #b91c1c;
}

.governance-overview-todo.is-ready {
  background: #f0fdf4;
  color: #047857;
}

/* 指标下面那句"该做什么"的说明（用户 2026-10-14：「这两个字体小一点，不要加粗，灰一点」）。
   ⚠️ 必须带 `.governance-overview-list` 前缀：光写 `.governance-overview-guide`（0,1,0）**赢不了**
   上面的 `.governance-overview-list em`（0,1,1）——那条把字号钉在 11px、粗细钉在 500，
   于是这两句一直和旁边的指标名一样重（实测：11px / weight 500），看着又黑又像正文。
   现在：更小（10.5px）、不加粗（400）、更灰（#9ca3af，平台里已在用的弱灰）。 */
.governance-overview-list .governance-overview-guide {
  color: #9ca3af;
  font-size: 10.5px;
  font-weight: 400;
  line-height: 14px;
  /* 2026-10-15 用户："不要斜着，字体不要斜" —— 这些说明用的是 <em>，浏览器默认斜体；这里统一扳正。 */
  font-style: normal;
}
</style>
