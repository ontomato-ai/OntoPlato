/**
 * 引导中心章节目录（分章学习）。
 *
 * 章节结构：
 *  - key / title / icon / summary：章节元信息
 *  - sections：本章的「节」，按顺序逐步展示
 *    每个 section 是两种形态之一：
 *      { kind: 'content', title, content, points?, terms? }   → 讲解卡片（居中）
 *      { kind: 'spot',   title, content, target, placement, terms? } → 指向页面元素的高亮浮框
 *
 * ## spot 节的字段契约（2026-11 重写）
 *
 * - `target`：**聚光灯目标**的 CSS 选择器，取渲染侧挂好的 `[data-onboarding="..."]` 锚点。
 *   锚点事实源：
 *     · 左栏菜单行 / 左栏开关 / 占满按钮 / 中栏开关 / 用户菜单 → `ProjectLayout.vue`
 *       （菜单行由 `shellMenuAnchor()` 按 item.key 映射，改了菜单 key 必须同步改这里）
 *     · 右栏标签宿主 → `WorkbenchWindowHost.vue`；中栏 AI 面 → `WorkbenchRightPanel.vue`
 *       + 输入框工具条 → `ChatComposer.vue`
 *     · 模块内部动作条 → `WorkbenchResourceSidebar.vue`
 *       （数据来源项目级配置 / 数据来源树操作 / 本体操作条 / 知识资产头部）
 * - `openMenu`：可选。先点左栏这一行（锚点名，如 `menu-data`）把右侧切到对应模块，再定位 `target`。
 *   没有 `openMenu` 的 spot 节只做高亮，不改变当前所在模块。
 * - `placement`：`right` / `left` / `bottom` / `top`，浮框相对目标的优先方位（渲染侧会夹回可视区）。
 * - `optional: true`：目标可能不存在（插件未启用、面板未打开等）。找不到时**降级为居中讲解卡**，
 *   不会留下一个没有指向的聚光灯。
 * - 浮框**不会点击 target 本身**（避免误开弹框）；切模块只通过 `openMenu` 完成。
 */
import { glossaryEntries } from './glossary'
import { t } from '@/i18n'


export const GUIDE_CHAPTERS = [
  {
    key: 'overview',
    title: t('总体流程'),
    icon: 'compass',
    summary: t('先建立整体认知：界面三栏怎么分工，一个项目从接入到发布经过哪些环节'),
    sections: [
      {
        key: 'overview-shell',
        kind: 'content',
        title: t('项目页由三栏组成'),
        content: t('进入项目后看到的是一个三栏工作台：左栏管「去哪」，中栏管「问 AI」，右栏是各模块的工作台。'),
        points: [
          t('左栏：项目名（可切换 / 新建 / 导入）、模块菜单、会话列表、左下角用户菜单。'),
          t('中栏：AI 工作台。用人话描述任务即可，它会读当前项目的资料、数据来源与本体。'),
          t('右栏：工作台。一个模块开一个标签，标签可关闭、可右键刷新、可「占满页面」。'),
        ],
        terms: [t('AI 工作台'), t('工作台面板')],
      },
      {
        key: 'overview-flow',
        kind: 'content',
        title: t('数据治理的完整链路'),
        content: t('一个项目从无到有，通常按下面五步走，每一步都有对应的左侧入口。'),
        points: [
          t('① 建模素材：先准备「资料库」「知识资产」和「数据来源」，这是建模的原材料。'),
          t('② 本体模型：让 AI 建模或手动建模，产出对象、属性、关系，并按「业务域」组织。'),
          t('③ 验证模型：用真实业务问题验证本体是否覆盖了答案路径（业务问题在「知识资产」里）。'),
          t('④ 问数准备：把验证过的问题沉淀成「问数语义」——业务术语、业务规则与指标口径。'),
          t('⑤ 数据同步：通过「发布批次」把本体与映射发布到 M3、SmartQA 等目标系统。'),
        ],
        terms: [t('本体建模'), t('知识资产'), t('数据来源'), t('业务问题'), t('问数语义'), t('数据同步')],
      },
      {
        key: 'overview-library',
        kind: 'spot',
        openMenu: 'menu-library',
        target: '[data-onboarding="menu-library"]',
        placement: 'right',
        title: t('第一步：资料库'),
        content: t('这里放本项目上传的资料和 AI 生成的产物，分「用户上传」与「生成的产物」两类查看。'),
        terms: [t('资料库')],
      },
      {
        key: 'overview-knowledge',
        kind: 'spot',
        openMenu: 'menu-knowledge',
        target: '[data-onboarding="menu-knowledge"]',
        placement: 'right',
        title: t('第二步：知识资产'),
        content: t('这里收集文档、数据来源和 AI 访谈里提取出的对象、关系、术语、规则与业务流程，业务问题也归在这里。'),
        terms: [t('知识资产'), t('业务对象'), t('业务问题')],
      },
      {
        key: 'overview-data',
        kind: 'spot',
        openMenu: 'menu-data',
        target: '[data-onboarding="menu-data"]',
        placement: 'right',
        title: t('第三步：数据来源'),
        content: t('上传文件、模板导入或连接数据库，AI 完成结构识别后，就能查看表和字段。'),
        terms: [t('数据接入'), t('结构识别')],
      },
      {
        key: 'overview-ontology',
        kind: 'spot',
        openMenu: 'menu-ontology',
        target: '[data-onboarding="menu-ontology"]',
        placement: 'right',
        title: t('第四步：本体模型'),
        content: t('AI 建模或手动建模产出对象、属性、关系，并按业务域组织——这是整个平台的核心产物。这一行右侧的「发布检查」是发布入口。'),
        terms: [t('本体模型'), t('业务域'), t('发布检查')],
      },
      {
        key: 'overview-analytics',
        kind: 'spot',
        openMenu: 'menu-analytics',
        target: '[data-onboarding="menu-analytics"]',
        placement: 'right',
        title: t('第五步：问数语义'),
        content: t('把已验证的业务问题沉淀成业务术语、业务规则与指标卡片，让问数系统能听懂业务话。'),
        terms: [t('问数语义')],
      },
      {
        key: 'overview-sync',
        kind: 'spot',
        openMenu: 'menu-sync',
        target: '[data-onboarding="menu-sync"]',
        placement: 'right',
        optional: true,
        title: t('第六步：数据同步'),
        content: t('创建发布批次，把已确认的本体与映射发布到 M3、SmartQA 等目标系统，并在这里看同步结果。'),
        terms: [t('数据同步'), t('发布批次'), t('目标系统')],
      },
      {
        key: 'overview-ai',
        kind: 'spot',
        target: '[data-onboarding="ai-panel"]',
        placement: 'left',
        title: t('任何环节都可以问 AI'),
        content: t('中栏就是 AI 工作台：卡在哪一步都可以直接把现状丢给它，它会读当前项目的资料、数据来源与本体，必要时直接执行治理动作。'),
        terms: [t('AI 工作台'), t('Skill（技能）'), t('Tool（工具）')],
      },
    ],
  },

  {
    key: 'library',
    title: t('资料库'),
    icon: 'book',
    summary: t('本项目的资料总账：上传的资料与 AI 生成的产物'),
    sections: [
      {
        key: 'library-what',
        kind: 'content',
        title: t('资料库放什么'),
        content: t('资料库是本项目的资料总账：你上传的文件，以及 AI 在会话里生成的文档与附件，都在这里统一查看。'),
        points: [
          t('用户上传：本地上传的文档 / 文件，以及数据来源接入过程中产生的资料。'),
          t('生成的产物：AI 对话里生成的访谈纪要、需求文档、流程文档等，会标出属于哪个会话。'),
          t('右上角「上传文档」可以继续补充资料；列表支持搜索与分页。'),
        ],
        terms: [t('资料库')],
      },
      {
        key: 'library-spot',
        kind: 'spot',
        openMenu: 'menu-library',
        target: '[data-onboarding="library-panel"]',
        placement: 'left',
        title: t('从左侧「资料库」进入'),
        content: t('左栏第一项就是资料库。这里的资料同时是知识提取、建模证据与映射的输入，不需要另外存一份。'),
        terms: [t('资料库'), t('知识提取')],
      },
      {
        key: 'library-vs-files',
        kind: 'content',
        title: t('和「文件与回收站」的区别'),
        content: t('用户菜单里的「文件与回收站」是跨项目的文件总表与回收站；资料库只服务当前项目，两者不要混用。'),
        terms: [],
      },
    ],
  },

  {
    key: 'knowledge',
    title: t('知识资产'),
    icon: 'object',
    summary: t('知识资产是什么、从哪来、业务流程 / 知识素材 / 业务问题怎么看'),
    sections: [
      {
        key: 'knowledge-what',
        kind: 'content',
        title: t('什么是知识资产'),
        content: t('知识资产是从文档、数据来源和 AI 访谈里提取出来的业务对象、关系、术语、规则与业务流程，是建模前的原材料；刚提取出来时状态是「候选」，被本体引用后才算「已采纳」。'),
        points: [
          t('对象：可能是本体对象的业务实体。'),
          t('关系：对象之间可能的业务关联。'),
          t('术语 / 规则：业务口径与业务规则。'),
          t('业务流程：业务流转的过程描述，可在流程画布上编辑并沉淀成知识资产。'),
          t('业务问题：需要本体能回答的真实问题，单独一个视图管理。'),
        ],
        terms: [t('知识资产'), t('业务对象'), t('业务流程'), t('业务问题'), t('知识提取')],
      },
      {
        key: 'knowledge-views',
        kind: 'spot',
        openMenu: 'menu-knowledge',
        target: '[data-onboarding="knowledge-workspace"]',
        placement: 'left',
        // 新项目（还没有任何知识资产）走的是整幅空态能力页，没有"三个视图"可看 → 降级为居中讲解。
        optional: true,
        title: t('画布区有三个视图'),
        content: t('顶部切换「业务流程 / 知识素材 / 业务问题」：流程看业务怎么流转，素材看提取到什么，业务问题看本体要回答什么。'),
        terms: [t('业务流程'), t('业务问题')],
      },
      {
        key: 'knowledge-how',
        kind: 'spot',
        openMenu: 'menu-knowledge',
        target: ['[data-onboarding="knowledge-pane-actions"]', '[data-onboarding="empty-guide-knowledge"]'],
        placement: 'right',
        title: t('怎么获取知识资产'),
        content: t('三条入口：上传文档提取知识、从已接入的数据来源提取、让 AI 访谈梳理业务背景。每条都会落成可回溯的候选资产。'),
        terms: [t('知识提取'), t('数据来源')],
      },
      {
        key: 'knowledge-questions',
        kind: 'content',
        title: t('业务问题：验证本体的依据'),
        content: t('业务问题是判断本体「够不够用」的依据，归在知识资产里管理。'),
        points: [
          t('提取问题：让 AI 从知识资产、数据来源和当前本体里补充业务问题。'),
          t('导入问题 / 手动新增：已经有问题清单时用这两条入口。'),
          t('一键验证：逐条判定问题能否被本体回答，答不上来的会反馈成本体缺口。'),
        ],
        terms: [t('业务问题'), t('问答验证')],
      },
      {
        key: 'knowledge-use',
        kind: 'content',
        title: t('知识资产怎么参与建模'),
        content: t('知识资产本身不是正式本体，它是建模依据。AI 建模时会引用这些语义，引用之后该资产即为「已采纳」；正式对象、属性、关系仍由项目依据支撑，需要人工确认。'),
        terms: [t('本体建模')],
      },
    ],
  },

  {
    key: 'datasource',
    title: t('数据来源'),
    icon: 'database',
    summary: t('有几种接入方式、接入后能做什么、变更与质量在哪管'),
    sections: [
      {
        key: 'datasource-ways',
        kind: 'content',
        title: t('几种接入方式'),
        content: t('平台支持多种接入方式。在线数据来源只读取表结构与受控采样用于分析，不搬走全部数据；文件型数据来源按项目隔离解析入库。'),
        points: [
          t('上传文件：Excel / CSV / JSON / Parquet 等，解析入库后可直接参与建模、映射与发布。'),
          t('模板导入：上传 Excel / CSV 时自己声明表头行与主键列，后台确定性解析，不靠 AI 猜结构。'),
          t('连接型数据库：MySQL、PolarDB、PostgreSQL、Oracle、SQL Server、MongoDB、Redis，只读结构与采样。'),
          t('API 接口：按契约文件 / OAuth 等方式自助接入外部 API，走「草稿 → 凭据 → 探测 → 提交」。'),
        ],
        terms: [t('数据接入'), t('模板导入'), t('采样'), t('数据来源'), t('表结构'), t('API 接口'), t('结构识别')],
      },
      {
        key: 'datasource-spot',
        kind: 'spot',
        openMenu: 'menu-data',
        target: ['[data-onboarding="data-tree-actions"]', '[data-onboarding="empty-guide-source"]'],
        placement: 'right',
        title: t('从这里接入'),
        content: t('数据来源树底部是「上传文件」与「新增连接型数据来源」。接入后 AI 会自动做结构识别，树里就能看到表、字段与主外键。'),
        terms: [t('结构识别'), t('表结构')],
      },
      {
        key: 'datasource-config',
        kind: 'spot',
        openMenu: 'menu-data',
        target: ['[data-onboarding="data-config-bar"]', '[data-onboarding="empty-guide-source"]'],
        placement: 'right',
        title: t('三项目级配置'),
        content: t('树底这一行是项目级设置：变更策略决定「怎么发现结构与数据变化」，建模范围决定「哪些表字段参与建模」，质量评估按六个维度体检数据来源。'),
        terms: [t('变更策略'), t('建模范围'), t('数据质量')],
      },
      {
        key: 'datasource-ops',
        kind: 'content',
        title: t('接入后能做什么'),
        content: t('数据来源接入后不是只能看，还能做一系列治理操作。'),
        points: [
          t('建模范围：排除无关或敏感的表 / 字段，避免干扰建模。'),
          t('质量评估：按完整性、准确性、一致性、唯一性、有效性、时效性六个维度评估。'),
          t('结构识别：查看表、字段、主外键和字段语义，并预览采样数据。'),
          t('变更策略：配置结构与数据变更的监测方式与触发后的同步策略。'),
        ],
        terms: [t('建模范围'), t('建模范围冲突'), t('数据质量'), t('变更策略')],
      },
      {
        key: 'datasource-change',
        kind: 'content',
        title: t('变更待办怎么处理'),
        content: t('数据来源的结构或数据变化会被监测到，并按类型分流。注意：源结构变更不会自动改本体，需要你确认后才融合。'),
        points: [
          t('结构变更（DDL）：增删表 / 字段先形成提案，进入「变更待办」（数据来源行右侧的胶囊），确认后再融合进本体并刷新映射。'),
          t('数据变更（DML）：按变更策略走轮询或原生 CDC，触发增量同步，不需要人工介入。'),
          t('两条边界：源结构变更不会自动改本体；本体侧的编辑也不会产生变更待办条目。'),
        ],
        terms: [t('变更待办'), t('变更策略'), 'CDC', t('增量同步')],
      },
      {
        key: 'datasource-ops-spot',
        kind: 'spot',
        openMenu: 'menu-data',
        target: ['[data-onboarding="data-config-bar"]', '[data-onboarding="empty-guide-source"]'],
        placement: 'right',
        title: t('质量评估入口'),
        content: t('「质量评估」按数据来源给出六维评分与问题明细，未处理的问题会进「发布检查」作为阻断项处理。'),
        terms: [t('数据质量'), t('发布检查')],
      },
    ],
  },

  {
    key: 'ontology',
    title: t('本体建模'),
    icon: 'thunderbolt',
    summary: t('本体是什么、怎么建、字段映射与规则怎么来、什么条件下能发布'),
    sections: [
      {
        key: 'ontology-principle',
        kind: 'content',
        title: t('什么是本体建模'),
        content: t('本体建模就是把业务里的「实体」和「关系」整理成机器可读的模型。它由三类东西组成：'),
        points: [
          t('业务域：把对象按业务主题分组（如客户域、订单域）。'),
          t('对象 & 属性：对象是业务实体，属性是实体的特征字段。'),
          t('关系：对象之间的业务关联（如「客户下单订单」）。'),
        ],
        terms: [t('本体建模'), t('业务域'), t('本体对象'), t('属性'), t('关系')],
      },
      {
        key: 'ontology-modes',
        kind: 'spot',
        openMenu: 'menu-ontology',
        target: ['[data-onboarding="ontology-action-bar"]', '[data-onboarding="empty-guide-relation"]'],
        placement: 'right',
        title: t('两条建模路径'),
        content: t('新建项目时这里就是两张能力卡：「AI 建模」与「手动建模」；本体树底部有同一个主入口，鼠标悬停还会浮出「AI 直映建模 / 无数据建模」。'),
        points: [
          t('AI 建模：AI 盘点证据、形成方案，需要业务拍板的取舍会用提问确认，确认后才写入本体。'),
          t('AI 直映建模：AI 对话式，按 1:1 直映快速铺出模型。'),
          t('无数据建模：还没有数据来源时，先按业务知识建出可验证的本体。'),
          t('手动建模：零 AI 参与的确定性工作台，底稿就是当前本体，可「从数据来源预填」按 Schema 铺表→对象、列→属性、外键→关系。'),
        ],
        terms: [t('AI 建模'), t('手动建模'), t('直接映射'), t('身份规则')],
      },
      {
        key: 'ontology-objects',
        kind: 'content',
        title: t('对象 & 属性'),
        content: t('对象对应业务实体（如客户、订单、产品），属性是对象的字段（如客户的姓名、订单的金额）。'),
        points: [
          t('每个对象需要稳定的身份规则，才能唯一识别一条记录。'),
          t('属性需要对应到数据来源的字段（字段映射），才能拿到数据。'),
        ],
        terms: [t('本体对象'), t('属性'), t('身份规则'), t('字段映射')],
      },
      {
        key: 'ontology-domain',
        kind: 'content',
        title: t('业务域：给对象分组'),
        content: t('业务域是对象的分类方式。每个对象都应归属一个业务域，否则无法按域组织与发布。'),
        points: [t('一个项目可以有多个业务域，如「客户域」「订单域」。'), t('对象归属业务域后，发布和同步才按域组织。')],
        terms: [t('业务域')],
      },
      {
        key: 'ontology-mapping',
        kind: 'content',
        title: t('字段映射 & 数据映射规则'),
        content: t('光有对象属性还不够，还必须把属性「接到」真实数据上。'),
        points: [
          t('字段映射：把源字段对应到属性（如「客户表.姓名 → 客户.姓名」）。'),
          t('自动编译：字段映射保存后，平台自动编译「可执行映射规则」——直连、类型转换、日期/布尔规范化等简单规则由确定性代码直接生成，无需手动点生成按钮。'),
          t('复杂规则走画布：枚举映射、拆分合并、文本结构化等复杂规则，在手动建模画布的属性浮框里补齐后同样自动编译。'),
          t('中高风险规则编译后自动执行样例试跑，同步才能读取。'),
        ],
        terms: [t('字段映射'), t('数据映射规则'), t('可执行映射规则'), t('直接映射'), t('智能结构化映射'), t('文本结构化'), t('目标类型漂移'), '样例试跑'],
      },
      {
        key: 'ontology-complete',
        kind: 'content',
        title: t('怎样才是「完整」的本体'),
        content: t('一个完整的本体，要同时满足两点：覆盖完整 + 问题可达。'),
        points: [
          t('覆盖完整：来源字段 100% 映射或明确处置，没有漏掉字段。'),
          t('问题可达：真实业务问题都能通过本体找到答案路径。'),
          t('结构健康：对象有身份规则、归属业务域、关系通过验证、孤立对象给出结论。'),
        ],
        terms: [t('映射覆盖率'), t('孤立对象'), t('语义关系'), t('同表拆分'), t('双向关系'), t('问答验证'), t('治理待办')],
      },
      {
        key: 'ontology-governance',
        kind: 'spot',
        openMenu: 'menu-ontology',
        target: '[data-onboarding="menu-ontology"]',
        placement: 'right',
        title: t('在哪看发布问题'),
        content: t('「本体模型」行右侧的「发布检查」汇总所有阻断项与建议：有阻断时显示数量，全部通过时显示「可发布」。点进去逐条处理。'),
        terms: [t('发布检查'), t('治理待办')],
      },
      {
        key: 'ontology-publish',
        kind: 'content',
        title: t('什么情况下可以发布？'),
        content: t('发布前平台会做「发布检查」，四步全过才允许发布本体版本：'),
        points: [
          t('① 建模基础：对象、属性、业务域、字段映射齐备。'),
          t('② 对象身份与结构：身份规则有效、对象归属业务域、属性不重复、枚举说明完整。'),
          t('③ 关系与关系数据：关系通过数据验证、孤立对象给出处理结论、语义关系有依据。'),
          t('④ 映射规则就绪：可执行映射规则由确定性代码自动生成，中高风险规则自动样例试跑通过、目标类型不漂移。'),
          t('通过后在「发布」里创建待提交版本并固化，即可发布；数据同步以已发布版本为准。'),
        ],
        terms: [t('发布检查'), t('发布门禁'), t('物化'), '样例试跑', t('发布版本')],
      },
      {
        key: 'ontology-version',
        kind: 'content',
        title: t('本体版本与回退'),
        content: t('每次发布都会形成一个「版本」快照，同步以发布版本为准。'),
        points: [
          t('版本与发布：在「发布」弹框里与「发布检查」并列的顶级标签，看待提交版本与历史版本。'),
          t('版本历史：查看历史版本与变更差异。'),
          t('回退：把本体恢复到之前的已发布版本，修正错误的建模变更。'),
        ],
        terms: [t('发布版本'), t('版本回退'), t('变更集')],
      },
      {
        key: 'ontology-manual',
        kind: 'content',
        title: t('手动建模怎么用'),
        content: t('手动建模是 AI 链路之外的手工操作台，零 AI 参与：'),
        points: [
          t('手动建模画布（主入口）：散点框选与拖拽的空间裁决视图，管对象边界、身份、属性、关系与业务域；AI 会给拆分/合并/忽略建议。'),
          t('按数据来源铺本体：零 AI、确定性一次铺好 —— 表→对象、列→属性、外键→关系，复核后一次写入；适合新数据来源第一次建本体。'),
          t('批量字段映射：字段→属性的批量精修（拆分/查表/表达式/多目标），从属性弹框或画布「补映射」进。'),
          t('三处共用同一份草稿：画布改完自动保存，另两个入口写的是同一份本体。'),
        ],
        terms: [t('手动建模'), t('业务域'), t('身份规则')],
      },
    ],
  },

  {
    key: 'analytics',
    title: t('问数语义'),
    icon: 'semantic',
    summary: t('把业务问题沉淀成问数术语、规则与指标口径'),
    sections: [
      {
        key: 'analytics-what',
        kind: 'content',
        title: t('什么是问数语义'),
        content: t('问数语义是「业务怎么问」与「数据怎么算」之间的翻译层：让问数系统听懂业务话，并知道每个口径怎么落到本体上。'),
        points: [
          t('业务术语：业务概念的规范叫法。'),
          t('业务规则：业务口径与约束。'),
          t('指标卡片：指标的计算口径与口径来源。'),
        ],
        terms: [t('问数语义')],
      },
      {
        key: 'analytics-spot',
        kind: 'spot',
        openMenu: 'menu-analytics',
        target: ['[data-onboarding="analytics-workspace"]', '[data-onboarding="empty-guide-analytics-semantics"]'],
        placement: 'left',
        title: t('在「问数语义」里沉淀'),
        content: t('「一键提取」让 AI 从业务问题、知识资产和源结构里提取术语与规则；口径已经明确时，也可以手动新增一条。'),
        terms: [t('问数语义'), t('业务问题')],
      },
      {
        key: 'analytics-when',
        kind: 'content',
        title: t('什么时候做这一步'),
        content: t('最好在业务问题验证通过之后做：问题验证的是「本体答不答得上」，问数语义沉淀的是「以后怎么问、怎么算」；两者都完成，本体才算能对外服务。'),
        terms: [t('问答验证'), t('问数语义')],
      },
    ],
  },

  {
    key: 'sync',
    title: t('数据同步'),
    icon: 'sync',
    summary: t('怎么发布到目标系统、全量与增量怎么选'),
    sections: [
      {
        key: 'sync-what',
        kind: 'content',
        title: t('数据同步做什么'),
        content: t('数据同步把确认后的本体 + 映射，通过「发布批次 / 发布任务」管道，写入 M3、SmartQA 等目标系统。'),
        points: [
          t('发布批次：一次同步的作业单元，记录目标、范围与触发方式。'),
          t('发布任务：批次里的具体执行任务，对应某一次实际同步动作。'),
          t('支持全量与增量同步；同步结果、失败原因都在批次里可查。'),
        ],
        terms: [t('数据同步'), t('全量同步'), t('增量同步'), t('发布批次'), t('发布任务'), t('目标系统')],
      },
      {
        key: 'sync-before',
        kind: 'content',
        title: t('同步前的两个前提'),
        content: t('同步不是从数据来源直接搬数据，它对上游有明确依赖。'),
        points: [
          t('本体要先通过「发布检查」并发布版本，同步以已发布版本为准。'),
          t('目标系统要先接入，并配置好同步通道；没有目标系统时先完成接入引导。'),
        ],
        terms: [t('发布检查'), t('发布版本'), t('目标系统')],
      },
      {
        key: 'sync-incremental',
        kind: 'content',
        title: t('增量同步与 CDC'),
        content: t('增量同步只同步变化的部分，避免每次全量。'),
        points: [
          t('手动增量：用户手动创建增量发布批次；也可以「立即同步」跳过缓冲窗口。'),
          t('CDC 自动增量：监听数据库变更日志自动触发，需要数据来源类型支持原生 CDC。'),
          t('结构变更后：本体融合完成并发布新版本后，按项目策略自动或手动触发同步。'),
        ],
        terms: [t('增量同步'), 'CDC', t('变更策略'), t('发布批次')],
      },
      {
        key: 'sync-spot',
        kind: 'spot',
        openMenu: 'menu-sync',
        target: '[data-onboarding="menu-sync"]',
        placement: 'right',
        optional: true,
        title: t('从左侧「数据同步」进入'),
        content: t('点这一行会在右栏打开「数据同步」标签，在那里接入目标系统、创建发布批次并监控同步结果；进行中或刚失败的批次会在这一行右侧出现「同步任务」胶囊。'),
        terms: [t('数据同步'), t('发布批次')],
      },
    ],
  },

  {
    key: 'ai',
    title: t('AI 工作台'),
    icon: 'question',
    summary: t('开放式 AI 能力：对话、技能、工具、@ 引用、文件处理、定时任务'),
    sections: [
      {
        key: 'ai-what',
        kind: 'content',
        title: t('AI 工作台能做什么'),
        content: t('AI 工作台是平台统一的 AI 交互入口，除了引导式的建模，还能做任何开放式任务——只要能用对话描述清楚的事，都可以交给它。'),
        points: [
          t('本体建模、知识提取、数据映射、质量评估等治理任务。'),
          t('写脚本、写代码、分析数据，并下载结果。'),
          t('上传文件让它处理（解析、清洗、抽取、生成），处理完可下载。'),
          t('输入 @ 引用当前项目的资源（数据来源、Skill、本体对象），让 AI 基于这些资源处理。'),
          t('调用「技能（Skill）」获得方法论，调用「工具（Tool）」完成具体动作；也可以自己创建新技能。'),
          t('把稳定的任务保存成定时任务，按周期自动执行。'),
        ],
        terms: [t('AI 工作台'), t('Skill（技能）'), t('Tool（工具）'), t('@ 资源'), t('定时任务')],
      },
      {
        key: 'ai-composer',
        kind: 'spot',
        target: '[data-onboarding="ai-composer-tools"]',
        placement: 'top',
        title: t('输入框下的三个入口'),
        content: t('底行从左到右：上传文件、选择技能、@ 引用项目资源；右侧是模型切换（当前会话生效）与发送。点「大模型配置」可在右栏打开完整配置。'),
        terms: [t('@ 资源'), t('Skill（技能）'), t('大模型配置')],
      },
      {
        key: 'ai-skill',
        kind: 'content',
        title: t('技能（Skill）：内置 + 自己创建'),
        content: t('Skill 是给 AI 的「怎么做」说明书，告诉 AI 在特定任务上的方法论。平台内置多种技能，也支持自己创建。'),
        points: [
          t('内置技能覆盖本体建模、知识提取、数据质量、映射规则设计、Skill 创建、工具创建等。'),
          t('自己创建：在「技能与工具」里写一份 Skill 说明，AI 就能在对话里按需加载它。'),
          t('对话时 AI 会根据任务自主选择加载哪些技能，不必手动指定。'),
        ],
        terms: [t('Skill（技能）'), t('AI 工作台')],
      },
      {
        key: 'ai-mention',
        kind: 'content',
        title: t('用 @ 引用资源'),
        content: t('在输入框输入 @，可以把当前项目的资源带进对话，让 AI 基于这些资源处理任务。'),
        points: [
          t('@ 数据来源：让 AI 读取该数据来源的表结构、采样做建模或分析。'),
          t('@ Skill：指定某个技能的方法论参与本轮任务。'),
          t('@ 本体对象：让 AI 聚焦某个对象做修复或补充。'),
          t('@ 知识资产 / 业务问题 / 文件：把具体条目作为本轮的处理对象。'),
        ],
        terms: [t('@ 资源'), t('AI 工作台'), t('数据来源'), t('Skill（技能）')],
      },
      {
        key: 'ai-files',
        kind: 'content',
        title: t('上传、下载、处理任何文件'),
        content: t('AI 工作台可以接收和处理文件，处理完的结果也能下载带走。'),
        points: [
          t('上传：Excel/CSV/JSON/Parquet/文档/图片等，作为任务输入或附件（入口在输入框底行的「+」）。'),
          t('处理：解析结构、清洗数据、抽取知识、生成脚本或报告等。'),
          t('下载：AI 生成的文件（脚本、报告、处理后数据）可从对话结果直接下载，也会进「资料库」的产物分类。'),
        ],
        terms: [t('AI 工作台'), t('资料库'), t('知识提取')],
      },
      {
        key: 'ai-trace',
        kind: 'content',
        title: t('执行链与定时任务'),
        content: t('AI 做过的每一步都可回查，重复性的活也可以交给它自动跑。'),
        points: [
          t('执行链：每轮对话都留执行链，可看到每一步调用了什么技能与工具、结果是什么。'),
          t('定时任务：把稳定的任务保存为定时任务，按周期自动执行。'),
          t('任务中心：在右栏「任务中心」查看运行记录与定时任务，失败可以重试。'),
        ],
        terms: [t('执行链'), t('定时任务'), t('任务中心')],
      },
      {
        key: 'ai-spot',
        kind: 'spot',
        target: '[data-onboarding="ai-panel"]',
        placement: 'left',
        title: t('中栏就是 AI 工作台'),
        content: t('项目页中间那一栏就是 AI 工作台。左边会话列表切换会话，右上角按钮可以收起 / 展开右栏工作台，也可以「占满页面」把工作台铺满整屏。'),
        terms: [t('AI 工作台'), t('工作台面板')],
      },
    ],
  },

  {
    key: 'platform',
    title: t('平台与账号'),
    icon: 'tool',
    summary: t('用户菜单里的平台管理入口，以及引导怎么重新打开'),
    sections: [
      {
        key: 'platform-menu',
        kind: 'spot',
        target: '[data-onboarding="shell-user-menu"]',
        placement: 'top',
        title: t('左下角用户菜单'),
        content: t('AI 能力（技能、技能与工具、AI 工具、大模型配置）、项目（项目管理、资产中心、监测中心）、用户与组织（邀请用户、组织与权限）、系统设置（审计 / 插件 / 参数 / 集成密钥 / 产品授权 / 安全与合规）、我的（账户、新手引导、帮助中心）都在这里。'),
        terms: [],
      },
      {
        key: 'platform-panels',
        kind: 'content',
        title: t('这些入口都开在右栏'),
        content: t('点开这些入口不会跳出当前项目，而是作为右栏的一个标签打开；用完直接关掉标签即可，工作台状态不丢。'),
        terms: [t('工作台面板')],
      },
      {
        key: 'platform-help',
        kind: 'content',
        title: t('引导随时可以重开'),
        content: t('引导只会在首次进入平台时自动出现一次。想再看：点左下角用户名 →「新手引导」；要看平台使用文档则点「帮助中心」。'),
        terms: [],
      },
    ],
  },
]

export function buildChapterView(chapter = {}) {
  return {
    ...chapter,
    sections: (chapter.sections || []).map(section => ({
      ...section,
      glossary: glossaryEntries(section.terms || []),
    })),
  }
}

export const ONBOARDING_ALL_SKIP_KEY = 'datagov_onboarding_all_skipped'
/** 旧版按项目存储的引导状态：只读，仅用于首次读取时迁移到用户级状态（不再写入）。 */
export const ONBOARDING_PROJECTS_KEY = 'datagov_onboarding_projects'
/** 用户级引导状态：{ status: 'progress'|'skipped'|'completed', chapter, section }。 */
export const ONBOARDING_STATE_KEY = 'datagov_onboarding_state'
