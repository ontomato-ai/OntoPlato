// 本体管理器“使用说明”模块的内容资产。
import { t } from '@/i18n'

// 这是面向用户的静态文档数据，不是模型 Prompt；内容与模块内真实入口保持一致。

export const ONTOLOGY_MANAGER_GUIDE_INTRO = {
  title: t('本体管理器使用说明'),
  subtitle: t('本体是什么、由哪些部分组成、每一步在哪个页签完成，以及对外服务与应用消费如何落地。'),
}

export const ONTOLOGY_MANAGER_GUIDE_SECTIONS = [
  {
    key: 'quick-start',
    title: t('快速上手'),
    intro: t('按顺序完成下面六步，本体就能从“模型”变成“可被应用消费的数据服务”。'),
    blocks: [
      {
        type: 'steps',
        items: [
          {
            title: t('建模与结构'),
            text: t('在“对象与关系 / 结构治理”中确认业务域、对象、属性、关系。对象是本体最小的业务单元。'),
            action: { label: t('查看对象与关系'), target: 'objects' },
          },
          {
            title: t('数据映射'),
            text: t('在映射画布中把源字段映射到本体属性并生成映射规则；这是数据能按本体口径流动的前提。'),
            action: { label: t('打开映射画布'), target: 'mapping' },
          },
          {
            title: t('能力定义（可选）'),
            text: t('需要写操作或计算能力时，在“结构治理 → Action / Function”中定义；不需要能力也可以直接对外提供数据。'),
            action: { label: t('定义 Action / Function'), target: 'capabilities' },
          },
          {
            title: t('发布固化'),
            text: t('在“版本与变更”中创建发布候选：冻结内容 → 自动校验 → 确认（必要时记录风险豁免）→ 固化版本。'),
            action: { label: t('版本与变更'), target: 'versions' },
          },
          {
            title: t('查看对外服务'),
            text: t('在“服务目录”中查看该版本对外提供的服务：本体语义版本包、MCP 数据接入，以及已发布的能力。'),
            action: { label: t('打开服务目录'), target: 'services' },
          },
          {
            title: t('应用与消费'),
            text: t('在“应用与消费”中把应用（API Client）绑定到已固化版本，签发服务密钥，先试运行再投产。'),
            action: { label: t('绑定应用'), target: 'applications' },
          },
        ],
      },
      {
        type: 'tip',
        tone: 'info',
        title: t('顶栏状态怎么看'),
        text: t('标题旁徽章显示当前工作稿状态：草稿（尚未固化）、工作稿（固化后有新修改）、已固化（工作稿与最新固化版本一致）。左上角“对外服务”按钮显示当前固化版本的对外能力数量，点击直达服务目录。'),
      },
    ],
  },
  {
    key: 'what-is',
    title: t('本体管理器是什么'),
    intro: t('本体管理器是项目本体的“控制面”，与“本体工作台”分工不同。'),
    blocks: [
      {
        type: 'table',
        columns: [t('对比项'), t('本体工作台'), t('本体管理器')],
        rows: [
          [t('定位'), t('建模执行：AI 对话、建模画布、结构生成与调整'), t('治理与发布：结构化资产管理、版本生命周期、对外服务与消费治理')],
          [t('内容'), t('数据来源、依据、AI 会话、建模任务'), t('业务域、对象、属性、关系、映射、版本、能力、应用绑定')],
          [t('典型操作'), t('“帮我建立订单域的对象和关系”'), t('确认结构 → 固化版本 → 绑定应用 → 签发密钥')],
          [t('数据可见性'), t('工作稿实时变化'), t('工作稿与历史固化版本并存，固化版本不可变')],
        ],
      },
      {
        type: 'h3',
        text: t('本体由什么组成'),
      },
      {
        type: 'terms',
        items: [
          { term: t('业务域（Domain）'), en: 'Domain', meaning: t('对象的分组层级，例如“销售域 / 订单子域”。') },
          { term: t('对象（Entity）'), en: 'Entity / Class', meaning: t('业务实体，例如“订单”“客户”。对象的英文标识全局唯一。') },
          { term: t('属性（Attribute）'), en: 'Attribute', meaning: t('对象的字段；身份属性用于识别唯一记录（相当于主键）。') },
          { term: t('关系（Relationship）'), en: 'Relationship', meaning: t('对象之间的语义连接，用短谓语命名并带方向和基数。') },
          { term: t('字段映射（Field Mapping）'), en: 'Field Mapping', meaning: t('源表字段与本体属性之间的对应关系。') },
          { term: t('映射规则（Mapping Rule）'), en: 'Mapping Rule', meaning: t('把源数据转换为本体口径的可执行规则，随版本一起固化。') },
        ],
      },
      {
        type: 'tip',
        tone: 'success',
        title: t('本体的价值闭环'),
        text: t('本体本身不是终点：固化后，语义版本包（对象/属性/关系/映射契约）、MCP 接入和已发布能力共同构成“对外服务”，应用按固定版本消费，这就是本体对外提供数据服务的方式。'),
      },
    ],
  },
  {
    key: 'concepts',
    title: t('核心术语表'),
    intro: t('按“结构 → 版本 → 能力 → 服务 → 消费”的链路排列，术语后标注了它出现在哪个页签。'),
    blocks: [
      {
        type: 'h3',
        text: t('结构与版本'),
      },
      {
        type: 'terms',
        items: [
          { term: t('工作稿'), en: 'Working Copy', meaning: t('当前可编辑的本体；每次修改后状态回到“草稿”，不影响已固化版本。'), where: t('资产总览 / 对象与关系') },
          { term: t('主本体'), en: 'Primary Ontology', meaning: t('项目默认管理的本体；存在多个本体时可在顶栏切换。'), where: t('顶栏') },
          { term: t('草稿留档'), en: 'Revision', meaning: t('工作稿的存档快照，用于核对与对比，也可恢复为新工作稿。'), where: t('版本与变更') },
          { term: t('发布候选'), en: 'Release Candidate', meaning: t('冻结的工作稿内容 + 自动校验结果，是固化的前置步骤。'), where: t('版本与变更') },
          { term: t('固化版本'), en: 'Published Version', meaning: t('通过校验并确认发布的不可变快照，编号如 v1.1；应用只绑定这种版本。'), where: t('版本与变更 / 服务目录') },
          { term: t('恢复记录'), en: 'Checkpoint', meaning: t('把工作稿恢复为某固化版本时产生的追溯记录。'), where: t('版本与变更') },
          { term: t('风险豁免'), en: 'Waiver', meaning: t('对校验中可豁免的阻断问题记录接受风险，允许继续发布。'), where: t('版本与变更') },
        ],
      },
      {
        type: 'h3',
        text: t('能力（Action / Function）'),
      },
      {
        type: 'terms',
        items: [
          { term: 'Action', en: 'Action', meaning: t('写操作类能力，会改变业务数据；调用需要确认和幂等键。'), where: t('结构治理 → Action') },
          { term: 'Function', en: 'Function', meaning: t('查询 / 计算类能力，只读或纯计算；平台内由受限代码执行。'), where: t('结构治理 → Function') },
          { term: t('能力锚点'), en: 'Capability Anchor', meaning: t('能力的四类依据：业务问题、本体对象、业务材料、实现和验证；未完成只能保存为草稿。'), where: t('能力编辑表单') },
          { term: t('执行绑定'), en: 'Execution Binding', meaning: t('能力如何执行：绑定已有 http_api 数据来源接口，或使用平台沙箱代码。'), where: t('能力编辑表单') },
          { term: t('契约漂移'), en: 'Contract Drift', meaning: t('当前能力实现与已发布契约不一致，服务目录会把它标记为不可调用。'), where: t('服务目录') },
        ],
      },
      {
        type: 'h3',
        text: t('服务与消费'),
      },
      {
        type: 'terms',
        items: [
          { term: t('服务目录'), en: 'Service Catalog', meaning: t('某个固化版本对外可调用的完整清单：数据服务 + Action/Function。'), where: t('服务目录') },
          { term: t('数据服务'), en: 'Data Service', meaning: t('本体语义版本包与 MCP 数据接入；即使没有 Action/Function 也始终可用。'), where: t('服务目录') },
          { term: t('本体语义版本包'), en: 'Registry Package', meaning: t('该版本的业务域、对象、属性、关系与映射契约的只读快照。'), where: t('服务目录 / 服务与集成') },
          { term: 'Registry', en: 'Registry', meaning: t('已发布版本对外暴露的契约视图，应用和外部系统读取的边界。'), where: t('应用与消费') },
          { term: 'MCP', en: 'Model Context Protocol', meaning: t('AI 应用接入的标准协议：本体作为 Resources（资源）与 Tools（工具）提供。'), where: t('服务与集成') },
          { term: t('应用绑定'), en: 'Application Binding', meaning: t('API Client（以 tenant_id 为消费方标识）与固化版本的绑定，可按环境区分。'), where: t('应用与消费') },
          { term: t('服务密钥'), en: 'Service Key', meaning: t('一次性显示的服务凭据，按 Scope 限定可访问范围。'), where: t('应用与消费 → 应用绑定') },
          { term: 'Scope', en: 'Scope', meaning: t('权限范围：读版本包 / 读服务目录 / 调用能力 / 确认执行 Action。'), where: t('生成服务密钥') },
          { term: t('应用蓝图'), en: 'App Blueprint', meaning: t('页面级声明（对象 + 能力 + 视图），与本体版本解耦，逐版本发布。'), where: t('应用与消费 → 应用蓝图') },
          { term: t('能力试运行'), en: 'Trial Run', meaning: t('在平台内按发布契约先验证一遍能力，不写真实业务数据。'), where: t('应用与消费 → 能力试运行') },
          { term: t('语义包分发'), en: 'Distribution', meaning: t('把固化语义包通过 Webhook 投递到允许的外部平台。'), where: t('服务目录 → 服务与集成') },
        ],
      },
    ],
  },
  {
    key: 'lifecycle',
    title: t('版本生命周期'),
    intro: t('固化是“发布”的唯一入口，应用永远绑定明确版本号，不跟随 latest。'),
    blocks: [
      {
        type: 'flow',
        items: [
          t('编辑工作稿'),
          t('草稿留档'),
          t('创建发布候选（冻结）'),
          t('自动校验'),
          t('确认 / 记录豁免'),
          t('固化版本'),
          t('恢复生成新工作稿'),
        ],
      },
      {
        type: 'steps',
        items: [
          {
            title: t('修改结构后，工作稿与已固化版本自动分离'),
            text: t('顶栏会显示“工作稿 vX · 已固化 vY”；已固化版本不受影响，应用继续使用旧版本。'),
          },
          {
            title: t('创建发布候选'),
            text: t('在“版本与变更 → 待提交版本”中指定新版本号；平台冻结当前结构并生成不可变映射包。'),
          },
          {
            title: t('校验与确认'),
            text: t('校验任务自动运行；致命问题必须修复，可豁免问题可记录风险豁免后再确认发布。'),
          },
          {
            title: t('固化'),
            text: t('确认后发布为固化版本，服务目录立即以新版本口径对外提供服务。'),
          },
          {
            title: t('恢复'),
            text: t('把工作稿替换为某个历史固化版本的内容，产生恢复记录，不删除任何历史版本；恢复后需重新检查映射并重新发布。'),
          },
        ],
      },
      {
        type: 'tip',
        tone: 'warning',
        title: t('注意'),
        text: t('“草稿留档”不是发布；“待提交版本”不是发布；只有状态为“已固化”的版本才会进入服务目录。'),
      },
    ],
  },
  {
    key: 'sections',
    title: t('各区块功能说明'),
    intro: t('本体管理器左侧按“资产 / 生命周期 / 帮助”分组，每个区块的分工如下。'),
    blocks: [
      {
        type: 'table',
        columns: [t('区块'), t('子页签'), t('做什么'), t('常见操作')],
        rows: [
          [t('资产总览'), '-', t('治理状态、版本生命周期、最近对象，以及全链路分阶段引导'), t('从引导条直达当前阶段')],
          [t('对象与关系'), t('对象详情'), t('查看对象的属性、关系、能力、字段映射与数据预览'), t('从左侧对象树选择对象')],
          [t('结构治理'), t('业务域 / 对象 / 属性 / 关系'), t('分治地维护结构资产'), t('新建或调整业务域、对象、属性、关系')],
          [t('结构治理'), 'Action / Function', t('能力契约、代码版本与执行绑定'), t('定义能力并绑定实现')],
          [t('版本与变更'), t('草稿留档 / 待提交版本 / 已固化版本 / 恢复记录'), t('版本全生命周期管理'), t('留档、创建候选、确认发布、对比、恢复')],
          [t('服务目录'), t('服务能力 / 服务与集成'), t('查看某固化版本对外服务与消费端点'), t('按版本、类型、调用状态筛选')],
          [t('应用与消费'), t('应用绑定 / 版本影响 / 应用蓝图 / 能力试运行 / 调用审计'), t('治理谁在用、怎么用、用得如何'), t('绑定应用、签发密钥、试运行、审计')],
        ],
      },
    ],
  },
  {
    key: 'services',
    title: t('对外服务与消费'),
    intro: t('一个固化版本对外提供三类东西：数据服务（始终有）、Action、Function。'),
    blocks: [
      {
        type: 'table',
        columns: [t('服务'), t('类型'), t('入口'), t('需要的权限（Scope）')],
        rows: [
          [t('本体语义版本包'), t('数据服务（REST 只读）'), t('GET …/services/versions/{版本}/package'), 'ontology.registry.read'],
          [t('REST 服务目录'), t('数据服务（REST 只读）'), t('GET …/services/versions/{版本}/catalog'), 'ontology.services.read'],
          [t('MCP 数据接入'), t('数据服务（MCP）'), t('POST …/services/versions/{版本}/mcp'), 'ontology.services.read / ontology.services.invoke'],
          [t('Action 调用'), t('能力（写操作）'), 'POST …/actions/{key}:invoke', t('ontology.services.invoke（确认还需 action.confirm）')],
          [t('Function 调用'), t('能力（查询/计算）'), 'POST …/functions/{key}:run', 'ontology.services.invoke'],
        ],
      },
      {
        type: 'steps',
        items: [
          {
            title: t('让应用能访问：创建 API Client 并绑定版本'),
            text: t('应用先在“系统管理 → 平台管理”注册为 API Client；在“应用与消费 → 应用绑定”中把它绑定到具体固化版本和环境。'),
            action: { label: t('应用与消费'), target: 'applications' },
          },
          {
            title: t('签发服务密钥'),
            text: t('为激活的绑定生成服务密钥，勾选允许的 Scope；密钥明文只显示一次。'),
          },
          {
            title: t('先试运行再投产'),
            text: t('在“能力试运行”中按发布契约验证能力；Action 需要确认，Function 只读。'),
          },
          {
            title: t('监控调用'),
            text: t('“调用审计”记录每次调用的状态、耗时与脱敏结果；“版本影响”汇总某个版本的消费方、蓝图与调用。'),
          },
        ],
      },
      {
        type: 'tip',
        tone: 'info',
        title: t('没有 Action / Function 也能对外服务'),
        text: t('本体语义版本包和 MCP 接入不依赖能力定义。需要写操作或计算时再补充能力并重新固化版本，数据服务始终可用。'),
      },
      {
        type: 'tip',
        tone: 'success',
        title: t('想知道具体怎么调用？'),
        text: t('完整的认证方式、请求头和 REST / MCP 示例见下一章“如何接入（REST 与 MCP）”；可复制的端点地址就在本页“服务目录”的“数据服务接入”面板和页面底部“服务与集成”中。'),
      },
    ],
  },
  {
    key: 'how-to-connect',
    title: t('如何接入（REST 与 MCP）'),
    intro: t('本体的对外服务统一采用“固定版本号 + API Key 认证”。端点地址可在“服务目录 → 数据服务接入”面板或“服务与集成”区块直接复制。'),
    blocks: [
      {
        type: 'steps',
        items: [
          {
            title: t('注册调用方（API Client）'),
            text: t('在“系统管理 → 平台管理”中创建 API Client；其 tenant_id 就是调用方身份标识。'),
          },
          {
            title: t('绑定固化版本'),
            text: t('在“应用与消费 → 应用绑定”中把该应用绑定到目标固化版本（可按环境建立多条绑定）。'),
            action: { label: t('打开应用与消费'), target: 'applications' },
          },
          {
            title: t('生成服务密钥'),
            text: t('为激活的绑定生成服务密钥，按需勾选 Scope；密钥明文只显示一次，请立即保存。'),
          },
          {
            title: t('按端点调用'),
            text: t('地址在“服务目录”中复制：REST 服务目录、本体语义版本包、MCP 数据接入，以及各 Action/Function 的调用端点。'),
            action: { label: t('打开服务目录'), target: 'services' },
          },
          {
            title: t('需要字段级说明时查看接口文档'),
            text: t('“帮助 → 接口文档”包含每个端点的参数、请求头、请求体、响应字段与错误码，并可下载 Markdown 版本交给第三方。'),
            action: { label: t('打开接口文档'), target: 'api' },
          },
        ],
      },
      {
        type: 'table',
        columns: [t('要素'), t('说明')],
        rows: [
          [t('认证请求头'), t('X-API-Key-ID、X-API-Key-Secret（来自服务密钥）')],
          [t('项目范围'), t('project_id 查询参数，必须与 API Client 所属项目一致')],
          [t('环境'), t('environment_key 参数（默认 default），必须与绑定环境一致')],
          [t('版本固定'), t('URL 中始终携带版本 ID，不存在 latest；工作稿变化不影响已绑定版本')],
          ['Scope', t('读目录=ontology.services.read；读版本包=ontology.registry.read；调用能力=ontology.services.invoke；确认 Action=ontology.services.action.confirm')],
        ],
      },
      {
        type: 'h3',
        text: t('REST 接入示例（平台地址以实际部署为准，路径以 /api 开头）'),
      },
      {
        type: 'code',
        text: t('# 读取服务目录（Scope：ontology.services.read）\ncurl -X GET "https://<平台地址>/api/v1/ontology/<本体ID>/services/versions/<版本ID>/catalog?project_id=<项目ID>" \\\n  -H "X-API-Key-ID: <密钥ID>" \\\n  -H "X-API-Key-Secret: <密钥Secret>"\n\n# 读取本体语义版本包（Scope：ontology.registry.read）\ncurl -X GET "https://<平台地址>/api/v1/ontology/<本体ID>/services/versions/<版本ID>/package?project_id=<项目ID>" \\\n  -H "X-API-Key-ID: <密钥ID>" \\\n  -H "X-API-Key-Secret: <密钥Secret>"\n\n# 调用 Function（Scope：ontology.services.invoke）\ncurl -X POST "https://<平台地址>/api/v1/ontology/<本体ID>/services/versions/<版本ID>/functions/<function_key>:run?project_id=<项目ID>" \\\n  -H "Content-Type: application/json" \\\n  -H "X-API-Key-ID: <密钥ID>" \\\n  -H "X-API-Key-Secret: <密钥Secret>" \\\n  -d \'{"inputs": { }}\'\n\n# 调用 Action（必须带幂等键；确认执行还需 ontology.services.action.confirm）\ncurl -X POST "https://<平台地址>/api/v1/ontology/<本体ID>/services/versions/<版本ID>/actions/<action_key>:invoke?project_id=<项目ID>" \\\n  -H "Content-Type: application/json" \\\n  -H "X-API-Key-ID: <密钥ID>" \\\n  -H "X-API-Key-Secret: <密钥Secret>" \\\n  -d \'{"inputs": { }, "idempotency_key": "<本次操作唯一标识>", "confirmed": true}\''),
      },
      {
        type: 'h3',
        text: t('MCP 接入示例（JSON-RPC 2.0）'),
      },
      {
        type: 'code',
        text: t('# 初始化会话\ncurl -X POST "https://<平台地址>/api/v1/ontology/<本体ID>/services/versions/<版本ID>/mcp?project_id=<项目ID>&environment_key=default" \\\n  -H "Content-Type: application/json" \\\n  -H "X-API-Key-ID: <密钥ID>" \\\n  -H "X-API-Key-Secret: <密钥Secret>" \\\n  -d \'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"my-app","version":"1.0"}}}\'\n\n# 列出本体资源（返回 ontology://<命名空间>/<版本>/package 与 /catalog 两个资源）\n... -d \'{"jsonrpc":"2.0","id":2,"method":"resources/list"}\'\n\n# 读取某个资源（拿到该版本的对象、属性、关系与映射契约）\n... -d \'{"jsonrpc":"2.0","id":3,"method":"resources/read","params":{"uri":"ontology://<命名空间>/<版本>/package"}}\'\n\n# 列出可调用工具（已发布的 Action / Function）\n... -d \'{"jsonrpc":"2.0","id":4,"method":"tools/list"}\'\n\n# 调用工具（工具名形如 ontology.function.<key> / ontology.action.<key>）\n... -d \'{"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"ontology.function.<function_key>","arguments":{"inputs": { }}}}\''),
      },
      {
        type: 'tip',
        tone: 'warning',
        title: t('常见报错排查'),
        text: t('401：密钥缺失或错误（检查 X-API-Key-ID / X-API-Key-Secret 请求头）；403：Scope 不足（重新生成包含所需 Scope 的密钥）；“消费方没有激活的版本绑定”：先在“应用与消费”中绑定该版本；“Action 对外服务调用必须提供 idempotency_key”：补上幂等键。'),
      },
    ],
  },
  {
    key: 'capabilities',
    title: t('Action 与 Function'),
    intro: t('能力归属于具体本体对象，必须完成锚点与实现绑定才能生效。'),
    blocks: [
      {
        type: 'table',
        columns: [t('维度'), 'Action', 'Function'],
        rows: [
          [t('用途'), t('写操作：审批、更新、提交等'), t('查询 / 计算：统计、金额计算等')],
          [t('数据影响'), t('改变业务数据'), t('只读或纯计算，不写数据')],
          [t('调用约束'), t('需要幂等键；可能要求人工确认'), t('按输入 Schema 直接执行')],
          [t('执行方式'), t('绑定 http_api 数据来源接口'), t('平台沙箱代码（发布代码版本）或外部接口')],
        ],
      },
      {
        type: 'steps',
        items: [
          {
            title: t('选择对象并新建能力'),
            text: t('在“结构治理 → Action / Function”选择归属对象，填写中文名、技术标识、业务说明。'),
          },
          {
            title: t('补齐四类依据（锚点）'),
            text: t('业务问题、本体对象、业务材料、实现和验证；未完成时只能保存为草稿，不能生效。作用对象由系统自动绑定当前对象，只需按需添加关联属性依据。'),
          },
          {
            title: t('绑定执行方式'),
            text: t('Action 绑定已通过连接验证的 http_api 数据来源；Function 可用平台代码（先发布代码版本）或外部接口。'),
          },
          {
            title: t('Function 代码：保存后在“代码与版本”生成'),
            text: t('纯计算与只读上下文 Function 不手写外部接口：保存后回到能力列表，点击该 Function 的「代码与版本」按钮（编辑页底部也有“保存并去生成代码”），AI 按输入/输出契约生成 Python 代码，审核、校验后发布代码版本，编辑页再次保存时自动关联版本。'),
          },
          {
            title: t('生效与发布'),
            text: t('能力生效后，重新创建发布候选并固化，新版本的服务目录才会包含该能力。'),
          },
        ],
      },
      {
        type: 'tip',
        tone: 'info',
        title: t('查看能力的完整处理链路'),
        text: t('在能力列表或详情中点击「查看执行链路」（编辑页底部“预览执行链路”），会以流程图展示：调用入口 → 作用对象 → 权限门禁 →（人工确认）→ 前置条件 → 执行 → 状态变化/返回结果 → 审计与结束；未就绪环节会以红色标出。'),
      },
      {
        type: 'tip',
        tone: 'warning',
        title: t('服务目录里能力不可调用的常见原因'),
        text: t('能力未生效、未绑定本体对象、执行绑定缺失或数据来源未验证、与已发布契约不一致（契约漂移）、尚未在本版本下成功试运行。点开服务详情可见具体阻断原因。'),
      },
    ],
  },
  {
    key: 'rules',
    title: t('建模与命名要点'),
    intro: t('平台内置的建模原则摘要，帮助对象、属性和关系保持高质量。'),
    blocks: [
      {
        type: 'terms',
        items: [
          { term: t('业务实体优先'), en: '-', meaning: t('以业务实体建模，多表合并最多一次。') },
          { term: t('奥卡姆剃刀'), en: '-', meaning: t('字段重叠率低于 30% 才拆分为新对象。') },
          { term: t('无双向关系'), en: '-', meaning: t('禁止 A→B 与 B→A 同时存在。') },
          { term: t('关系语义优先'), en: '-', meaning: t('关系用短谓语动词命名，如“审批”“包含”。') },
          { term: t('外键显式化'), en: '-', meaning: t('外键推断的外键关系必须显式建出来。') },
          { term: t('属性归并'), en: '-', meaning: t('孤立码表内嵌为属性。') },
          { term: t('与上游一致'), en: '-', meaning: t('字段命名与源保持一致。') },
          { term: t('源字段处置（治理提示）'), en: '-', meaning: t('按业务范围盘点字段去向，不要求每列成为属性，不计入建模得分。') },
          { term: t('nickname 唯一'), en: '-', meaning: t('对象英文标识（class_name）全局唯一。') },
          { term: t('状态与类型分离'), en: '-', meaning: t('状态作为属性，而不是子类。') },
        ],
      },
      {
        type: 'tip',
        tone: 'info',
        title: t('命名规范'),
        text: t('对象与能力的技术标识建议使用小写字母、数字和下划线（如 order、approve_order）；显示名称用中文；关系别名保持短谓语，不要用长句描述。'),
      },
    ],
  },
  {
    key: 'faq',
    title: t('常见问题'),
    intro: '',
    blocks: [
      {
        type: 'faq',
        items: [
          {
            q: t('顶栏显示“工作稿 v1.1 · 已固化 v1.0”是什么意思？'),
            a: t('说明固化 v1.0 之后工作稿又有修改。已固化版本不受影响；确认新内容后创建新发布候选并固化，即可得到新版本。'),
          },
          {
            q: t('为什么服务目录里只有 2 项“数据服务”？'),
            a: t('当前固化版本没有已发布的 Action/Function。本体语义版本包与 MCP 数据接入始终可用；需要写操作或计算能力时，在“结构治理 → Action / Function”中定义并重新固化版本。'),
          },
          {
            q: t('我修改了对象，已发布版本会变吗？'),
            a: t('不会。固化版本是不可变快照，应用继续使用它。修改只影响工作稿，重新固化后产生新版本号，再由各应用评估升级。'),
          },
          {
            q: t('外部系统如何开始使用本体？'),
            a: t('三步：① 注册 API Client 并在“应用与消费”绑定固化版本；② 生成带 Scope 的服务密钥；③ 按“如何接入（REST 与 MCP）”章节的示例调用（REST 或 MCP）。端点地址可在“服务目录”中直接复制。'),
          },
          {
            q: t('“草稿留档”和“固化版本”有什么区别？'),
            a: t('草稿留档只是工作稿存档，可用于对比和恢复；固化版本通过候选校验与确认，是应用绑定和对外服务的唯一依据。'),
          },
          {
            q: t('恢复历史版本会删除旧版本吗？'),
            a: t('不会。恢复只是把工作稿替换为历史内容并生成恢复记录；所有历史版本保持不变，恢复后需重新检查映射并重新固化。'),
          },
          {
            q: t('服务密钥丢了怎么办？'),
            a: t('密钥明文只显示一次。丢失后在“应用绑定”中重新生成一个新密钥即可。'),
          },
          {
            q: t('应用蓝图必须创建吗？'),
            a: t('不是必须。只有当需要页面级声明（对象 + 能力 + 视图）时才创建蓝图；蓝图逐版本发布且不可修改。'),
          },
          {
            q: t('语义包分发与 MCP 有什么区别？'),
            a: t('语义包分发是平台把固化语义包主动投递（Webhook）给外部系统；MCP 是外部 AI 应用按协议主动访问本体资源与能力。'),
          },
          {
            q: t('Function 的代码在哪里生成、怎么看？'),
            a: t('在“结构治理 → Function”列表中点击该 Function 的「代码与版本」按钮进入代码工作区（编辑页底部也有“保存并去生成代码”）。AI 按输入/输出契约生成纯 Python 草稿代码，可在源码编辑器中查看和修改；校验通过后发布为代码版本，历史代码版本不可变。'),
          },
          {
            q: t('Action 的作用对象（本体语义依据）是什么？'),
            a: t('作用对象是该能力所归属的本体对象，由系统按当前对象自动绑定；关联属性依据只需挑选这项能力真正读写的属性（可留空）。完整链路可以在「查看执行链路」流程图中查看。'),
          },
          {
            q: t('能力的“锚点”是什么？为什么保存不了？'),
            a: t('锚点是能力的四类依据：业务问题、本体对象、业务材料、实现和验证。依据未完成时能力只能保存为草稿，不能生效。'),
          },
        ],
      },
    ],
  },
]
