/**
 * 本体/关系类「删除」的二次确认与影响分析（**唯一文案源**，2026-09-18）。
 *
 * 用户要求：任何"删除关系"的地方都要先说清"这是真删 + 会带来什么影响"，不要只问一句
 * 「确定删除吗」。各页面（本体图谱、结构治理页、手动建模工作台、数据来源结构图、
 * 行业模型库）都从这里取文案与确认框，避免同一次删除在不同入口有不同说法。
 *
 * 口径依据（与后端一致）：
 * - 本体对象/属性/关系的删除都是**硬删**（行直接删除，无回收站），并会清理依赖的字段映射与
 *   映射规则；已发布版本是不可回改的快照，不受影响，但工作稿差异会新增对应删除意图；
 * - 结构变更走不了增量（没有数据行版本），要落到目标端必须「重新发布 + 全量同步」；
 * - 目标端是否真的删结构由目标策略决定：`ddl_mode=review` 只记录不执行、`block` 阻断，
 *   只有 `ddl_mode=auto` 且目标能力支持时才执行 DROP（数据不可恢复）。
 */
import { defineComponent, h, ref } from 'vue'
import { Checkbox, Modal } from 'ant-design-vue'
import { t } from '@/i18n'


/** 整个本体模型（一键删除）的影响（2026-10-09 与后端 `services.ontology_purge` 对齐） */
export const ONTOLOGY_MODEL_DELETE_IMPACTS = [
  t('真删除、不可撤销：整个本体模型会从数据库删除，对象、属性、业务域、关系、字段映射与映射规则版本一并消失，本体里没有回收站。'),
  t('发布候选、发布校验快照与逐条检查结论、缺陷豁免记录会一并删除 —— 想再发布必须重新建模并重新执行发布检查。'),
  t('字段建模建议缓存、本体质量校验报告、重建模会话会被显式清理（它们原先只是把本体引用置空，会留下指向已删本体的残行）。'),
  t('治理待办 / 质量中心里挂在这个本体上的问题会一并删除，不会再以「阻断项」形式长期挂着。'),
  t('已发布到目标系统（M3 / SmartQA）的数据不会被撤销，在途同步批次也不会自动取消；要让目标端收敛需按目标策略另行处理。'),
  t('建模任务记录作为历史运行保留（其中的本体引用会被清空）。'),
]

/** 数据来源删除的固定影响（动态条数由影响面接口给） */
export const DATASOURCE_DELETE_IMPACTS = [
  t('真删除、不可撤销：数据来源会从数据库删除，它下面的表结构、物化数据行、质量报告、结构变更记录、来源修订与变更批次会随外键级联一起删除。'),
  t('该数据来源上的字段映射会被标记为「来源已删」并停止生效，重新上传同一份文件也不会把它们带回来。'),
  t('从它提取的知识素材会保留，但会标记「来源已删」，检索、词表与建模证据默认不再引用。'),
  t('已发布到目标系统的数据不会被撤销，在途同步批次也不会自动取消。'),
]


/** 本体关系删除的影响（图谱 / 结构治理 / 手动建模工作台等所有本体关系入口共用） */
export const ONTOLOGY_RELATIONSHIP_DELETE_IMPACTS = [
  t('真删除、不可撤销：这条关系会直接从本体数据库删除，本体里没有回收站，删掉后只能重新创建。'),
  t('与它相关的映射规则会随之失效并重新编译；引用该关系的关系级规则需要重新确认（发布检查会刷新）。'),
  t('已发布版本（如 v0.3）不受影响，仍是不可回改的快照；但工作稿会新增「删除关系 1」，必须重新发布才会进入下游数据同步。'),
  t('目标端（M3 / PostgreSQL / MySQL）：下一次同步按目标策略处理——默认 ddl_mode=review 只记录不执行、delete_mode=block 直接拦住；只有目标策略放开（ddl_mode=auto 且目标能力支持）才会真的删除目标端的关系（M3 删除关系数据类型、PG/MySQL 删外键或关系表）与关系数据，不可恢复。'),
  t('如果这条关系已经同步过：不重新同步，目标端会继续保留旧的关系数据（与本体不一致）；要收敛必须重新发布 + 全量同步（结构变更走不了增量）。'),
  t('两端的对象与它们的属性不受影响；只有这条关系用来存放连接键的属性可能变成「孤立属性」，可按需另行清理。'),
]

/** 本体对象删除的影响 */
export const ONTOLOGY_OBJECT_DELETE_IMPACTS = [
  t('真删除、不可撤销：对象会直接从本体数据库删除，本体里没有回收站；只能靠已发布版本查看或回滚。'),
  t('以它为一端、或由它存放连接键的本体关系会被一并删除；它的身份规则（主键）也随之消失。'),
  t('已发布版本（如 v0.3）不受影响，仍是不可回改的快照；但工作稿会新增「删除对象 1」，必须重新发布才会进入下游数据同步。'),
  t('目标端（M3 / PostgreSQL / MySQL）：下一次同步按目标策略处理这次删除——默认 ddl_mode=review 只记录不执行、delete_mode=block 直接拦住；只有目标策略放开（ddl_mode=auto 且目标能力支持）才会真的删类/删表，连同其中的数据一起删除，不可恢复。'),
  t('如果这个对象已经同步过：不重新同步，目标端会继续保留旧的类/表与旧数据（与本体不一致）；要收敛必须重新发布 + 全量同步（结构变更走不了增量）。'),
  t('建模报告、质量发现、校验报告、图谱布局等派生产物会一并清理。'),
]

/** 本体属性删除的影响 */
export const ONTOLOGY_ATTRIBUTE_DELETE_IMPACTS = [
  t('真删除、不可撤销：属性会直接从本体数据库删除，本体里没有回收站。'),
  t('它的字段映射与已编译的映射规则会被一并清理。'),
  t('如果它是这个对象的身份（主键）字段，身份规则会缺字段；如果它存放了某条关系的连接键，这条关系就会缺连接键的落点，发布检查会报出来。'),
  t('已发布版本不受影响；但工作稿会新增「删除属性 1」，必须重新发布才会进入下游数据同步。'),
  t('目标端：下一次同步按 ddl_mode 处理——默认 review 只记录不执行、block 阻断；auto 时执行 DROP COLUMN，目标端该列与其数据不可恢复。'),
  t('如果已经同步过：不重新同步则目标端仍保留这一列与数据；要收敛需要重新发布 + 全量同步（结构变更走不了增量）。'),
]

/** 业务域删除的影响 */
export const ONTOLOGY_DOMAIN_DELETE_IMPACTS = [
  t('真删除、不可撤销：域会直接从本体数据库删除；域里还有对象时平台会拦住，需要先把对象移出该域。'),
  t('对象与属性本身不会被删除，只是失去域归属（会回到默认域）。'),
  t('不影响下游同步的目标结构（域只用于本体内部组织与浏览）。'),
]

const ONTOLOGY_DELETE_IMPACTS = {
  model: ONTOLOGY_MODEL_DELETE_IMPACTS,
  relationship: ONTOLOGY_RELATIONSHIP_DELETE_IMPACTS,
  object: ONTOLOGY_OBJECT_DELETE_IMPACTS,
  attribute: ONTOLOGY_ATTRIBUTE_DELETE_IMPACTS,
  domain: ONTOLOGY_DOMAIN_DELETE_IMPACTS,
}

const ONTOLOGY_KIND_LABELS = {
  model: t('本体模型'),
  relationship: t('关系'),
  object: t('对象'),
  attribute: t('属性'),
  domain: t('业务域'),
}

/** 数据来源"关系事实"删除（源结构图）：删的是平台识别/人工录入的关系事实，不动本体与目标端 */
export const SOURCE_RELATIONSHIP_FACT_DELETE_IMPACTS = [
  t('删除后画布、对象关系与建模证据里都不再显示这条关系事实；数据库里声明的真实外键不受影响（DDL 外键不允许删除）。'),
  t('如果这个关系事实曾经参与建模：已生成的本体关系不会被自动删除，需要到本体画布或结构治理页删除本体关系，并重新发布 + 全量同步才能落到目标端。'),
  t('只影响"平台识别出的关系"这一层，不会改动数据来源本身的表结构，也不会直接删除目标端已有的关系数据。'),
]

/** 草稿关系移除（手动建模工作台里尚未落库的关系） */
export const DRAFT_RELATIONSHIP_REMOVE_IMPACTS = [
  t('它还没有写入本体：移除只影响本次草稿/本次配置，不会改动已落库的本体关系，也不会影响目标端。'),
  t('如果这是你需要的业务关系，之后仍可在画布或建模工作台重新创建。'),
]

/** 行业模型库里的模板关系删除 */
export const MODEL_LIBRARY_RELATION_DELETE_IMPACTS = [
  t('从这个行业模型模板里删除该关系定义，不可撤销。'),
  t('已经采纳到项目里的本体不受影响（采纳后是本体的独立副本）；如需同步移除，请到对应项目的本体画布删除。'),
]

/**
 * 统一的删除二次确认：标题 + 「真删」字样 + 逐条影响清单。
 *
 * @param {object} options
 * @param {string} options.subject 删除对象描述，如「关系「订单 归属于 客户」」
 * @param {string[]} options.impacts 影响清单（默认按 kind 取本体删除影响）
 * @param {string} [options.kind] relationship | object | attribute | domain
 * @param {string[]} [options.extraImpacts] 追加在清单最前的影响（如"N 个属性会一起删除"）
 * @param {string} [options.title] 自定义标题
 * @param {string} [options.okText] 确认按钮文案，默认「确认真删」
 * @param {Function} options.onOk 确认后的删除动作（抛错则保持弹框打开）
 */
export function confirmOntologyDelete({
  subject,
  impacts,
  kind = 'relationship',
  extraImpacts = [],
  title,
  okText = t('确认真删'),
  onOk,
}) {
  const list = [...extraImpacts, ...(impacts || ONTOLOGY_DELETE_IMPACTS[kind] || [])]
  const label = ONTOLOGY_KIND_LABELS[kind] || t('内容')
  Modal.confirm({
    title: title || t('删除本体{0}（真删）', [label]),
    width: 620,
    okText,
    okType: 'danger',
    cancelText: t('取消'),
    content: h('div', { style: 'max-height: 360px; overflow: auto;' }, [
      h('p', { style: 'margin: 0 0 8px; font-weight: 600; color: #b91c1c;' }, t('{0}将被永久删除，请确认你了解下面的影响：', [subject])),
      h('ul', { style: 'margin: 0; padding-left: 18px;' }, list.map(text => h('li', { style: 'margin: 3px 0; line-height: 18px;' }, text))),
    ]),
    async onOk() {
      await onOk()
    },
  })
}

/** 非本体（源关系事实 / 草稿关系 / 模型库模板）的删除确认：同样逐条讲影响，但不带"本体真删"字样 */
export function confirmImpactDelete({ title, subject, impacts = [], okText = t('删除'), onOk }) {
  Modal.confirm({
    title,
    width: 620,
    okText,
    okType: 'danger',
    cancelText: t('取消'),
    content: h('div', { style: 'max-height: 360px; overflow: auto;' }, [
      h('p', { style: 'margin: 0 0 8px; font-weight: 600;' }, subject),
      h('ul', { style: 'margin: 0; padding-left: 18px;' }, impacts.map(text => h('li', { style: 'margin: 3px 0; line-height: 18px;' }, text))),
    ]),
    async onOk() {
      await onOk()
    },
  })
}

/** 字节数 → 人类可读（影响面提示用） */
export function formatImpactBytes(size) {
  const value = Number(size || 0)
  if (!value) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let index = 0
  let current = value
  while (current >= 1024 && index < units.length - 1) {
    current /= 1024
    index += 1
  }
  return `${index === 0 ? current : current.toFixed(1)} ${units[index]}`
}

/** 后端 `GET /data-access/sources/deletion-impact` 的返回 → 中文影响清单 */
export function buildDatasourceDeletionImpactLines(impact) {
  const counts = impact?.counts || {}
  const lines = []
  if ((impact?.missing_datasource_ids || []).length) {
    lines.push(t('其中 {0} 个数据来源已不存在，会被跳过。', [impact.missing_datasource_ids.length]))
  }
  const fileCount = Number(counts.uploaded_files || 0)
  if (fileCount) {
    lines.push(t('上传原件 {0} 个（约 {1}）会一并删除；要保留请在下面取消勾选。', [fileCount, formatImpactBytes(impact?.total_file_size)]))
  }
  const mappingCount = Number(counts.field_mappings || 0)
  if (mappingCount) {
    lines.push(t('{0} 条字段映射会被标记为「来源已删」并停止生效。', [mappingCount]))
  }
  const knowledgeCount = Number(counts.knowledge_sources || 0)
  if (knowledgeCount) {
    lines.push(t('{0} 条知识素材会保留但标记「来源已删」，检索与建模证据默认不再引用。', [knowledgeCount]))
  }
  const pendingBatches = Number(counts.pending_data_change_batches || 0)
  if (pendingBatches) {
    lines.push(t('{0} 个尚未批准的来源数据变更批次会一并删除。', [pendingBatches]))
  }
  const reviewCount = Number(counts.field_mapping_review_candidates || 0)
  if (reviewCount) {
    lines.push(t('{0} 条待复核的字段映射候选会置为已失效。', [reviewCount]))
  }
  return lines
}

/** 后端 `GET /ontology/{id}/deletion-impact` 的返回 → 中文影响清单 */
export function buildOntologyDeletionImpactLines(impact) {
  const cascade = impact?.cascade_counts || {}
  const explicit = impact?.explicit_counts || {}
  const lines = []
  lines.push(t('随本体级联删除：字段映射 {0} · 映射规则版本 {1} · 发布候选 {2} · 发布校验快照 {3} · 豁免决定 {4} · 对象 {5} / 属性 {6} / 关系 {7}。', [
    Number(cascade.field_mappings || 0),
    Number(cascade.mapping_rule_versions || 0),
    Number(cascade.release_candidates || 0),
    Number(cascade.release_validation_snapshots || 0),
    Number(cascade.release_waiver_decisions || 0),
    Number(cascade.entities || 0),
    Number(cascade.attributes || 0),
    Number(cascade.relationships || 0),
  ]))
  lines.push(t('显式清理（原先只置空引用、会留下残行）：字段建模建议 {0} · 本体质量校验报告 {1} · 建模会话 {2} · 治理质量问题 {3}。', [
    Number(explicit.field_modeling_advice || 0),
    Number(explicit.ontology_validation_reports || 0),
    Number(explicit.ontology_modeling_sessions || 0),
    Number(explicit.governance_quality_findings || 0),
  ]))
  const keptTasks = Number(impact?.kept?.modeling_tasks || 0)
  if (keptTasks) {
    lines.push(t('保留 {0} 条建模任务历史记录（其中的本体引用会被清空）。', [keptTasks]))
  }
  return lines
}

/**
 * 数据来源删除确认：逐条讲影响 + 可勾选「同时删除上传原件」。
 *
 * @param {object} options
 * @param {string} options.subject 数据来源描述（单个名字或「N 个数据来源」）
 * @param {string[]} [options.impacts] 影响清单（默认 DATASOURCE_DELETE_IMPACTS）
 * @param {{count:number,sizeText:string,defaultChecked?:boolean}} [options.purgeFilesOption] 勾选项事实
 * @param {(ctx:{purgeFiles:boolean}) => Promise<void>} options.onOk
 */
export function confirmDatasourceDelete({
  subject,
  impacts = DATASOURCE_DELETE_IMPACTS,
  purgeFilesOption = null,
  onOk,
}) {
  const purgeFiles = ref(purgeFilesOption ? purgeFilesOption.defaultChecked !== false : true)
  const Content = defineComponent({
    name: 'DatasourceDeleteImpactContent',
    setup() {
      return () => h('div', { style: 'max-height: 420px; overflow: auto;' }, [
        h('p', { style: 'margin: 0 0 8px; font-weight: 600; color: #b91c1c;' }, t('{0} 将被永久删除，请确认你了解下面的影响：', [subject])),
        h('ul', { style: 'margin: 0; padding-left: 18px;' }, (impacts || []).map(text => h('li', { style: 'margin: 3px 0; line-height: 18px;' }, text))),
        purgeFilesOption
          ? h('div', { style: 'margin-top: 10px; padding: 8px 10px; border-radius: 8px; background: #f8fafc;' }, [
              h(
                Checkbox,
                {
                  checked: purgeFiles.value,
                  'onUpdate:checked': (value) => { purgeFiles.value = value },
                },
                () => t('同时删除上传原件（{0} 个，约 {1}）', [purgeFilesOption.count, purgeFilesOption.sizeText]),
              ),
              h('div', { style: 'margin: 4px 0 0 24px; color: #64748b; font-size: 12px;' }, t('取消勾选则把原件留在「资料库」，可自行按需清理。')),
            ])
          : null,
      ])
    },
  })
  Modal.confirm({
    title: t('删除数据来源'),
    width: 640,
    okText: t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    content: h(Content),
    async onOk() {
      await onOk({ purgeFiles: purgeFiles.value })
    },
  })
}


