<script setup>
import { computed, onMounted, ref } from 'vue'
import { t } from '@/i18n'
import api from '@/api'

/**
 * 用户 2026-09-30：表格上方显示「审计日志只追加」的提示 —— 但**只在策略里确实开启时**才显示，
 * 避免开关被关掉后仍在页面上做不实声明（读一次安全策略即可，失败时按不显示处理）。
 */
const appendOnly = ref(false)
onMounted(async () => {
  try {
    const res = await api.securityPolicy.get()
    appendOnly.value = res?.data?.policy?.audit_append_only !== false
  } catch {
    appendOnly.value = false
  }
})

const props = defineProps({
  auditLogs: {
    type: Array,
    default: () => [],
  },
  auditTotal: {
    type: Number,
    default: 0,
  },
  auditPage: {
    type: Number,
    default: 1,
  },
  auditPageSize: {
    type: Number,
    default: 20,
  },
  auditFilters: {
    type: Object,
    required: true,
  },
  dateRange: {
    type: Array,
    default: null,
  },
  loading: {
    type: Boolean,
    default: false,
  },
  formatDate: {
    type: Function,
    required: true,
  },
})

const emit = defineEmits([
  'update:date-range',
  'update:module',
  'update:action',
  'open-detail',
  'change-page',
])

const moduleValue = computed({
  get: () => props.auditFilters.module,
  set: (value) => emit('update:module', value),
})

const actionValue = computed({
  get: () => props.auditFilters.action,
  set: (value) => emit('update:action', value),
})

const rangeValue = computed({
  get: () => props.dateRange,
  set: (value) => emit('update:date-range', value),
})

const pageStart = computed(() => {
  if (props.auditTotal === 0) return 0
  return (props.auditPage - 1) * props.auditPageSize + 1
})

const pageEnd = computed(() => {
  if (props.auditTotal === 0) return 0
  return Math.min(props.auditPage * props.auditPageSize, props.auditTotal)
})

/* 用户 2026-09-30：审计动作是**带命名空间的点号键** —— 实测 1845 条日志里形如
   `ontology_modeling_scope.schema_reconciled`、`ontology_modeling_scope.datasource_created`，
   直接铺到界面上用户看不懂（原来就是这样）。
   这里按 **最后一个点** 拆出"动作词"、按 **第一个点** 拆出"主体"，各自查小表 →
   可显示成「结构对账完成 · 本体建模范围 #325」。
   查不到的一律给中性中文，**绝不再漏原始技术键**（完整原始值仍可在详情弹窗里看到）。 */
const ACTION_VERB_LABELS = {
  create: t('创建'), created: t('创建'),
  update: t('更新'), updated: t('更新'),
  delete: t('删除'), deleted: t('删除'),
  reconcile: t('结构对账'), reconciled: t('结构对账完成'),
  publish: t('发布'), published: t('已发布'),
  confirm: t('确认'), confirmed: t('已确认'),
  login: t('登录'), logout: t('登出'),
  approve: t('确认'), reject: t('退回'), submit: t('提交'),
  import: t('导入'), imported: t('已导入'),
  export: t('导出'), execute: t('执行'), run: t('运行'),
  activate: t('激活'), deactivate: t('停用'),
}

const SUBJECT_LABELS = {
  ontology_modeling_scope: t('本体建模范围'),
  ontology_model: t('本体模型'),
  ontology: t('本体'),
  datasource: t('数据来源'),
  release_batch: t('发布批次'),
  release_target: t('发布目标'),
  project: t('项目'),
  user: t('用户'),
  role: t('角色'),
  permission: t('权限'),
  department: t('部门'),
  knowledge: t('知识资产'),
}

/** 把 `a.b.c` 形式拆成主体（去掉最后一段）与动作词（最后一段）。 */
function splitNamespacedAction(action) {
  const text = String(action || '').trim()
  const dot = text.lastIndexOf('.')
  if (dot <= 0) return { subject: '', verb: text }
  return { subject: text.slice(0, dot), verb: text.slice(dot + 1) }
}

/** 动作文案：先查动作词表；再查"动词尾巴"（如 schema_reconciled → reconciled）；都没有则中性「操作」。 */
function formatAction(action) {
  const { verb } = splitNamespacedAction(action)
  if (verb && ACTION_VERB_LABELS[verb]) return ACTION_VERB_LABELS[verb]
  if (ACTION_VERB_LABELS[action]) return ACTION_VERB_LABELS[action]
  // 实测动词常带前缀（schema_reconciled / datasource_created）→ 再按最后一个下划线取词。
  const tail = String(verb || '').split('_').pop()
  if (tail && ACTION_VERB_LABELS[tail]) return ACTION_VERB_LABELS[tail]
  return t('操作')
}

function formatModule(module) {
  const map = {
    users: t('用户管理'),
    users_manage: t('用户管理'),
    roles: '角色管理',
    permissions: '权限管理',
    departments: t('组织架构'),
    projects: t('项目管理'),
    ontology: '本体建模',
    knowledge: t('知识提取'),
    application: t('数据同步'),
    notifications: t('通知中心'),
    audit: t('审计管理'),
    auth: t('认证登录'),
  }
  // 兜底给中性中文，不把模块原始键丢到界面上。
  return map[module] || t('其他')
}

/** 资源/主体文案：支持命名空间键（取第一个点前的主体），未命中返回空串。 */
function formatResourceType(resourceType) {
  const text = String(resourceType || '').trim()
  if (!text) return ''
  if (SUBJECT_LABELS[text]) return SUBJECT_LABELS[text]
  const head = text.split('.')[0]
  if (SUBJECT_LABELS[head]) return SUBJECT_LABELS[head]
  return ''
}

function buildDetailText(log) {
  const actionText = formatAction(log.action)
  const resourceText = formatResourceType(log.resource_type)
  // 用户 2026-09-30：**不重复动作词** —— 「动作」列已经显示它了，这里只给"对象 + 编号"，
  // 原来写成「结构对账完成 · 本体建模范围 #325」既冗余又让行更宽/更高。
  const subjectFallback = resourceText || formatResourceType(splitNamespacedAction(log.action).subject)
  if (subjectFallback && log.resource_id) {
    return `${subjectFallback} #${log.resource_id}`
  }
  if (subjectFallback) {
    return subjectFallback
  }
  // 都没有：用模块名补上下文（例如「本体建模」），再退回到动作词本身。
  const moduleText = formatModule(log.module)
  if (moduleText && moduleText !== t('其他')) {
    return moduleText
  }
  return actionText
}
</script>

<template>
  <div class="settings-panel audit-panel">
    <div class="panel-body audit-panel-body">
      <div class="panel-header">
        <h2 class="panel-title"> {{ $t('审计管理') }} </h2>
        <p class="panel-desc"> {{ $t('记录系统关键操作，支持按时间、模块、动作筛选，便于排查与审计。') }} </p>
      </div>

      <div class="audit-toolbar">
        <a-range-picker
          v-model:value="rangeValue"
          style="width: 260px"
        />
        <a-select
          v-model:value="moduleValue"
          :placeholder="$t('全部模块')"
          style="width: 160px"
          allow-clear
        >
          <a-select-option value="用户管理"> {{ $t('用户管理') }} </a-select-option>
          <a-select-option value="角色管理"> {{ $t('角色管理') }} </a-select-option>
          <a-select-option value="项目管理"> {{ $t('项目管理') }} </a-select-option>
          <a-select-option value="本体建模"> {{ $t('本体建模') }} </a-select-option>
          <a-select-option value="本体融合"> {{ $t('数据映射') }} </a-select-option>
        </a-select>
        <a-select
          v-model:value="actionValue"
          :placeholder="$t('全部动作')"
          style="width: 160px"
          allow-clear
        >
          <a-select-option value="create"> {{ $t('创建') }} </a-select-option>
          <a-select-option value="update"> {{ $t('更新') }} </a-select-option>
          <a-select-option value="delete"> {{ $t('删除') }} </a-select-option>
          <a-select-option value="login"> {{ $t('登录') }} </a-select-option>
        </a-select>
      </div>

      <!-- 用户 2026-09-30：只追加提示（仅在安全策略里确实开启时显示）。 -->
      <p
        v-if="appendOnly"
        class="append-only-note"
      >
        {{ $t('审计日志只追加：记录不可修改或删除，可通过上方筛选与行内详情追溯。') }}
      </p>

      <div class="audit-table-card">
        <table class="data-table">
          <thead>
            <tr>
              <th class="col-time">{{ $t('时间') }}</th>
              <th class="col-user">{{ $t('操作人') }}</th>
              <th class="col-action">{{ $t('动作') }}</th>
              <th class="col-detail">{{ $t('内容') }}</th>
              <th class="col-module">{{ $t('模块') }}</th>
            </tr>
          </thead>
          <tbody>
            <!-- 用户 2026-09-30：右栏只有 ~720px，原来 7 列每列约 100px、全被挤扁。
                 现在收成 5 列（定宽），并把「IP 地址」并入详情弹窗、去掉单独的「详情」按钮列
                 —— 改成**整行可点**打开详情。 -->
            <tr
              v-for="log in auditLogs"
              :key="log.id"
              class="is-clickable"
              :title="$t('点击查看完整审计详情（含 IP 地址）')"
              @click="emit('open-detail', log)"
            >
              <td class="col-time">{{ formatDate(log.created_at) }}</td>
              <td class="col-user">
                <div class="user-cell">
                  <span class="avatar">{{ (log.user_full_name || log.user_username || 'U').charAt(0).toUpperCase() }}</span>
                  <span class="user-name">{{ log.user_full_name || log.user_username || $t('系统') }}</span>
                </div>
              </td>
              <td class="col-action"><span class="tag">{{ formatAction(log.action) }}</span></td>
              <td class="col-detail log-detail">
                <span>{{ buildDetailText(log) }}</span>
              </td>
              <td class="col-module"><span class="tag tag-neutral">{{ formatModule(log.module) }}</span></td>
            </tr>
            <tr v-if="auditLogs.length === 0 && !loading">
              <td
                colspan="5"
                class="empty-cell"
              > {{ $t('暂无审计记录') }} </td>
            </tr>
            <tr v-if="loading">
              <td
                colspan="7"
                class="empty-cell"
              >
                <a-spin />
              </td>
            </tr>
          </tbody>
        </table>

        <div
          v-if="auditTotal > 0"
          class="pagination-wrapper"
        >
          <div class="page-info"> {{ $t('显示 \u007b0\u007d - \u007b1\u007d，共 \u007b2\u007d 条', [pageStart, pageEnd, auditTotal]) }} </div>
          <a-pagination
            :current="auditPage"
            :page-size="auditPageSize"
            :total="auditTotal"
            size="small"
            show-quick-jumper
            :show-size-changer="true"
            :page-size-options="['10', '20', '50', '100']"
            @change="emit('change-page', $event)"
          />
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.settings-panel {
  height: auto !important;
  overflow: visible !important;
  background: #fff;
}

.audit-panel {
  height: 100%;
  background: #fff;
}

.audit-panel-body {
  padding: 24px;
  min-height: 100%;
  overflow-y: auto;
  background: #fff;
}

.panel-header {
  margin-bottom: 24px;
}

.panel-title {
  margin: 0 0 8px 0;
  font-size: 18px;
  font-weight: 600;
  color: #1f2937;
}

.panel-desc {
  margin: 0;
  font-size: 14px;
  color: #6b7280;
  line-height: 1.6;
}

.audit-toolbar {
  display: flex;
  gap: 12px;
  margin-bottom: 16px;
  align-items: center;
  flex-wrap: wrap;
}

.audit-table-card {
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  overflow: hidden;
  background: #fff;
}

.data-table {
  width: 100%;
  border-collapse: collapse;
}

.data-table th,
.data-table td {
  padding: 12px 16px;
  border-bottom: 1px solid #eef2f7;
  text-align: left;
  font-size: 13px;
}

.data-table th {
  background: #f8fafc;
  color: #475569;
  font-weight: 600;
}

.user-cell {
  display: flex;
  align-items: center;
  gap: 8px;
}

.avatar {
  display: inline-flex;
  justify-content: center;
  align-items: center;
  width: 24px;
  height: 24px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 12px;
}

.tag {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
  background: #eef2ff;
  color: #4338ca;
}

.tag-neutral {
  background: #f1f5f9;
  color: #475569;
}

.log-detail {
  max-width: 320px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.pagination-wrapper {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 12px 16px;
  border-top: 1px solid #e2e8f0;
  background: #fff;
}

.page-info,
.empty-cell {
  color: #64748b;
  font-size: 13px;
}

.empty-cell {
  text-align: center;
}
</style>


<style scoped>
/* 用户 2026-09-30：审计表格在右栏（~720px）按列定宽，避免 7 列各 ~100px 被挤扁。
   现在 5 列：时间 132 / 操作人 116 / 动作 96 / 内容 自适应（最小 160）/ 模块 104。 */
.data-table th,
.data-table td { padding: 10px 12px; }
.data-table th.col-time, .data-table td.col-time { width: 132px; white-space: nowrap; }
.data-table th.col-user, .data-table td.col-user { width: 116px; }
.data-table th.col-action, .data-table td.col-action { width: 96px; }
.data-table th.col-detail, .data-table td.col-detail { width: auto; min-width: 160px; }
.data-table th.col-module, .data-table td.col-module { width: 104px; }
.data-table td.col-user .user-cell { min-width: 0; }
.data-table td.col-user .user-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
/* 整行可点（原来的「查看」按钮列已去掉，IP 地址并入详情弹窗） */
.data-table tbody tr.is-clickable { cursor: pointer; transition: background-color .14s ease; }
.data-table tbody tr.is-clickable:hover { background: #f8fafc; }
</style>

<style scoped>
/* 「审计日志只追加」提示：一行说明，用浅底圆角（平台规范：不用左侧竖条）。 */
.append-only-note {
  margin: 0 0 10px;
  padding: 8px 12px;
  border-radius: 8px;
  background: #f8fafc;
  border: 1px solid #eef2f7;
  font-size: 12px;
  line-height: 18px;
  color: #475569;
}
</style>

<style scoped>
/* 用户 2026-09-30（第二轮修正）：上一版只声明了列宽，但表格是 auto 布局，
   长串内容（如 ontology_model）与 .log-detail 的 nowrap 把**表的最小宽度**撑到 879px（面板只有 720px），
   于是浏览器把多余宽度都分给"动作/内容"两列，反而把"模块"压到 54px 并裁切。
   改用 table-layout: fixed 让声明的列宽成为**权威**，并让长文本换行/省略而不是撑宽表格。 */
.data-table { table-layout: fixed; }
.data-table th.col-time, .data-table td.col-time { width: 130px; }
.data-table th.col-user, .data-table td.col-user { width: 116px; }
.data-table th.col-action, .data-table td.col-action { width: 104px; }
.data-table th.col-module, .data-table td.col-module { width: 96px; }
.data-table th.col-detail, .data-table td.col-detail { width: auto; }
/* 单元格统一不撑宽：过长就省略（详情里能看到完整值） */
.data-table td { overflow: hidden; text-overflow: ellipsis; }
.data-table td.col-detail { white-space: normal; word-break: break-word; }
.data-table td.col-action .tag,
.data-table td.col-module .tag { max-width: 100%; overflow: hidden; text-overflow: ellipsis; }
</style>

<style scoped>
/* 用户 2026-09-30：**「动作」列不再换行变胖** ——
   实测原来列宽 104px，而「结构对账完成」这类标签要 80px+ 文本宽度，
   于是被折成两行（tag 高 25 → 44），整行从 46px 撑到 65px。
   这里把动作列加宽到能容下最长标签，并让标签**永不换行**（内容列是弹性列，让宽度给它即可）。 */
.data-table th.col-action,
.data-table td.col-action { width: 132px; }
.data-table td.col-action .tag {
  max-width: none;
  overflow: visible;
  text-overflow: clip;
  white-space: nowrap;
}
/* 内容列现在只放"对象 + 编号"，去掉重复的动作词后可以更紧凑。 */
.data-table th.col-detail,
.data-table td.col-detail { min-width: 120px; }
</style>

<style scoped>
/* 用户 2026-09-30（第二轮）：动作列加宽后把"内容"列挤到 98px，内容折行 → 行高仍 63px。
   按各列**实际需要**收窄时间/模块，把宽度让给"内容"列（它现在只放"对象 + 编号"）。 */
.data-table th.col-time, .data-table td.col-time { width: 112px; }
.data-table th.col-module, .data-table td.col-module { width: 88px; }
.data-table th.col-detail, .data-table td.col-detail { min-width: 150px; }
</style>

<style scoped>
/* 用户 2026-09-30（第三轮，真正的元凶）：把行撑到 65px 的是**「模块」列的标签**
   （实测该 tag innerH = 44 = 两行，其它单元格都是单行）：88px 列里「用户管理」放不下就折行。
   与动作列同样的处理：标签**永不换行**，并把列宽给到 104px（宽度从弹性列"内容"里让）。 */
.data-table th.col-module,
.data-table td.col-module { width: 104px; }
.data-table td.col-module .tag {
  max-width: none;
  overflow: visible;
  text-overflow: clip;
  white-space: nowrap;
}
.data-table th.col-detail,
.data-table td.col-detail { min-width: 130px; }
</style>

<style scoped>
/* 用户 2026-09-30（第四轮）：内容较长的行仍折成两行（63px）—— 因为**表格总宽只有 571px**（面板 720px），
   列宽被 declared width 占满后，弹性列"内容"只剩 ~124px。让表格真正铺满容器，
   多出来的宽度自然归给"内容"列，长文本就能单行显示。 */
.audit-table-card { width: 100%; }
.audit-table-card .data-table { width: 100%; table-layout: fixed; }
.data-table th.col-detail,
.data-table td.col-detail { min-width: 0; }
</style>

<style scoped>
/* 用户 2026-09-30（第五轮，宽度根因）：三层 padding 叠加 ——
   .settings-content(24+24) → .audit-panel(24+24) → .panel-body(24+24) = 吃掉 144px，
   于是表格只有 572px（面板 720），弹性列"内容"只剩 108px → 长文本折行、行高 63。
   在嵌入式（右栏标签）场景下只保留最外层留白，去掉内层两层（用 !important 覆盖同组件内的既有 padding）。 */
.audit-panel { padding-left: 0 !important; padding-right: 0 !important; }
.audit-panel .panel-body.audit-panel-body { padding-left: 0 !important; padding-right: 0 !important; }
.audit-table-card { width: 100%; }
.audit-table-card .data-table { width: 100%; }
</style>

<style scoped>
/* 用户 2026-09-30：审计表格在项目右栏（720px 面板）里的**占满 + 列宽重分配 + 不换行**。
   实测（截图+量测）：卡片内容区约 623px，而表格只到 **557px**，且「内容」列被挤到约 90px 必截。 */
.audit-table-card {
  width: 100%;
  min-width: 0;
  overflow-x: auto;
}
.audit-table-card .data-table {
  width: 100% !important;
  min-width: 0;
}
/* 窄栏下重分配：时间/操作人/模块收窄，「内容」吃掉剩余宽度。
   用户 2026-09-30：**动作列不能压到 84px** —— 实测「结构对账完成」这类标签会被裁掉（tdClipped=true）。
   表格此时有约 300px 富余，把宽度还给动作列与操作人即可，无需牺牲内容列。 */
.audit-table-card .data-table th.col-time,
.audit-table-card .data-table td.col-time { width: 112px !important; }
.audit-table-card .data-table th.col-user,
.audit-table-card .data-table td.col-user { width: 104px !important; }
.audit-table-card .data-table th.col-action,
.audit-table-card .data-table td.col-action { width: 132px !important; }
.audit-table-card .data-table th.col-module,
.audit-table-card .data-table td.col-module { width: 104px !important; }
.audit-table-card .data-table th.col-detail,
.audit-table-card .data-table td.col-detail { width: auto !important; min-width: 120px !important; }
/* 单元格一律不换行（宁横滚/截断，不竖排）；表头与单元格内容超出即省略号 */
.audit-table-card .data-table th,
.audit-table-card .data-table td {
  white-space: nowrap !important;
  overflow: hidden;
  text-overflow: ellipsis;
}
</style>



