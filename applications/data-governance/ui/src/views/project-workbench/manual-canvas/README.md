# 手动建模画布 · 表级映射版（`manual-canvas/`）

> 2026-10-29 上线，替换原「左 ER 右本体」画布（旧版仍在 `ModelingCanvasPage.vue`，路由 `/modeling-canvas-legacy`）。
> 交互原型来自墨刀稿 `C:\Users\bobo1\Downloads\ontology-modeling-canvas`（只参考布局与手势，数据全部走真实接口）。

## 一句话

**一张表一张表地建模**：左侧逐表队列 → 中间「源表卡 ↔ 处理节点 ↔ 对象卡」逐字段连线 → 右侧本体树（也是拖放目标）→ 底部数据样本。

**只有一个视图**（2026-10-29 第四版定案）：没有「映射规则」TAB，也没有高级编辑图层。

为什么：588 项目 3129 条映射全是 `direct`(2835) / `type_cast`(296)，浮框能把它们全部改完；
规则画布唯一的独占能力是「规则检查（样例试跑）」，而那个接口 `rule-canvas/validate` 只需要 mappingId + 样例行，
不必进规则画布就能调。所以：

- **规则检查做进浮框**：footer 的「规则检查」直接打 `validateMappingRuleCanvas`，
  样例优先用当前表已加载的 8 行（多来源/合并规则也喂得进去），没有就用这个字段的样例值；
  结果就地显示「通过/失败 · 样例 N 行 · 通过 P · 失败 F · 跳过 S」+ 前 4 条逐行 `输入 → 输出`（失败行带原因）。
  没有可执行规则版本时显示「还没有规则版本：保存后会自动编译」。
- **未保存的草稿不能试跑**：按钮置灰，title 写「这条映射还没保存，先保存再试跑」。
- 浮框能改完的映射方式：`direct / type_cast / date_format / enum_map / null_normalize / regex_extract / json_extract / expression / coalesce`
  （含参数、拆分到多目标、合并多来源、删掉处理节点）。
- 浮框还支持 `lookup_map`、`llm_structuring` 和同字段顺序处理。`identity` 从浮框打开对象设置编辑。

## 两处浮框（2026-10-29 第三版，照墨刀原型的交互）

| 点哪儿 | 浮框开在哪 | 里面有什么 |
|---|---|---|
| 源字段行 | 字段行右侧（`GEO.tableX + tableW + 12`） | 输入字段 → 处理节点（可「＋ 插入处理节点」，9 种处理方式，节点可一键移除）→ 输出属性（多目标显示多个 chip）；属性类型与约束；规则检查 / 看样例 / 删除 |
| 本体属性行 | 属性行左侧（`GEO.objectX - 10 - 宽度`） | 来源字段的样例与空值率；映射到属性；映射方式 + 直接/拆分/合并分段；插入处理/拆分/合并；属性类型与约束；规则检查 / 看样例 / 断开 |
| 连线 | 目标属性那一行 | 同「本体属性行」 |

- 浮框位置是 **computed 跟着行坐标算的**（`inspectorAnchor` 依赖 `view` 与实测的 `fieldY/attrY`），平移/缩放时会跟着行走，不会脱节。
- 从圆点开始拖线时 `startWire()` 先收浮框 —— 浮框会盖住字段圆点所在的右边，不收掉就抓不到别的字段。
- 未映射的字段浮框里额外给一个「映射到属性」下拉，不想拖也能直接选。
- 空间不够时浮框会被夹在画布内（x/y 都做 clamp），不会跑到画布外被 `overflow:hidden` 裁掉。

## 属性契约：什么能改、什么只读（2026-10-29 定案）

浮框底部的「属性类型与约束」不是原型那种随便拨的开关，按这套系统的真实结构分成三类：

| 项 | 能不能改 | 为什么 |
|---|---|---|
| 类型 | **只读** | 类型是所有来源字段共用的，改它会让原来"直接写"的字段变成要转换；改类型请到属性编辑 |
| 身份（原型的"主键"） | **只读** | `ontology_attributes` **没有 is_primary_key 列**（588 全项目没有一个属性级主键）；身份是对象 `identity_rule` 的 `source_columns` + `id_expression` 决定的。画布按 `identity_rule` 反推出「身份」标记，点开能看到这条规则原文 |
| 必填 / 可空 | **可改，但立即生效** | 走 `updateAttribute`，是属性契约不是映射草稿；后端会让引用它的规则版本失效 |

⚠️ 改「必填」必须同时对齐 `constraint_spec.null_policy.allowed`：
只发 `{nullable: true}` 会被后端拒 —— `services/ontology_contracts.py:161` 要求 `required` 与 `null_policy.allowed` 一致，
而老的 constraint_spec 里还写着旧值，于是 500「required 与 null_policy.allowed 定义不一致」。
画布的做法是把 `constraint_spec` 一起带上并对齐 `null_policy.allowed`（见 `toggleAttributeRequired`）。

改完只重读本体模型（`reloadModel`，一次 getModel），不重跑整页加载。

## 关联对象怎么读（2026-10-29 第二版）

右侧关联卡不是"挂着"，而是有明确入口和两端口径：

- **连接点**：本对象侧的连接字段那一行，右边会渲染一个**空心靛蓝圆点**（`.mcv-port.is-rel`），
  和左侧"字段→属性"的实心状态点区分开；圆点悬停出解释气泡，点它会跳到对方对象。
  入向关系也锚在本对象的连接字段上（不再是卡头一条线），箭头朝对象卡。
- **两端字段**：卡片副标题写 `本对象字段 → 对方字段`（入向反过来），悬停给完整解释
  `客户.客户编号 → 客服会话.客户编号（发起）`；`detail` 里带关系名与基数（多对一/一对多…）。
- **悬停联动**：悬停卡片或圆点，虚线加粗到 2.2、圆点填充高亮，知道是哪一条。
- 图例补了「关系连接点」。
- 解释气泡必须限宽（`:global(.mcv-rel-tip .ant-tooltip-inner){max-width:260px}`），
  否则中文长句会拉成一条横穿画布。

## 「待定」标记与「只看待定」筛选（2026-10-29）

后端会留一种 `field_unresolved` / `status=unresolved` 的映射记录：**没有目标属性**，是系统生成的待办标记。
588 有 3451 条这样的记录（其中 2235 个字段除了它没有任何真实映射）。

- `rulesFromDefinitions` **跳过**这类记录（库里不动），画布按「未映射」处理；否则同一字段既有 direct 又有 unresolved，
  会被判成「冲突」并报「这条映射还没有目标属性」。
- 统计口径：`unresolvedFields`（Set，数据层算）+ `fieldsWithRealRule`（有任何规则即算已接住）。
  只有「有标记且无真实规则」才算待定。顶栏「未映射」悬停会说明其中多少个是待定。
- 工具栏「只看待定 N」：左栏只列有待定的表（当前表即使清零也保留，显示「已清空」），字段列表只留待定字段；
  切过去时当前表没有就自动跳到第一张有的。
- 筛选状态下多一个「忽略待定 N」：确认后把这些字段批量写成 `mode=field_ignore`（仍是草稿，点保存才落库）。
  这批字段通常不属于该对象（对象上没有同名属性），忽略比硬造属性更合适；之后仍可重新映射。

## 一张表写多个对象 / 一个对象多张表供数（2026-10-30）

用户："现在好像都是一个表或者一个对象，能否在一个画布里面操作多个？一个表里的字段可能到其他对象上？一个对象的属性来自多个表？右侧关联对象是否有 tips 说明含义？"

### 对象卡可以换（一表拆多对象）

- 对象卡右上角 `⇄`：弹出「切换对象卡」面板——可搜索的对象下拉（`domain · 别名 · className` 拍平成一列，
  **不要用分组**：antd 的分组 option 一旦分组头不匹配就会被整组滤掉，搜"客服"会得到空列表）+「这张表写过的对象」快捷按钮 +「回到自动判定的主对象」。
- 默认对象仍是"这张表映射最多的那个"（`objectCard` 原逻辑），`objectOverrideKey` 只是覆盖；
  **按表记住**（`objectOverrideByTable`），切回某张表还是上次那个对象。
- 表没有对象时的空态也给了「选已有对象」：以前只能"按表名新建"，等于堵死了"挑一个已有对象"这条路。
- 换对象会清掉 `focusAttrKey/focusRuleId` 并关浮框——旧属性不在这个对象上了，留着指错行。
- 右侧关联卡里 `kind === 'target'`（同表写入）**点击 = 切换对象卡**（以前点它去"找对方的表"，而对方根本没有自己的表，等于点了没反应）。

### 多表供数在对象卡上可见

- 对象卡头：属性来自 2 张以上表时显示「N 张表供数」，悬停列出 `表：字段…`。
- 属性行的「他表」小标：悬停从"还来自 X、Y"升级成 `表.字段 · 方式`（`attributeExternalDetail`），一眼看出是谁供的、怎么供的。
- 一张表 → 另一个对象的路径：切对象卡 → 拖字段/点「接入」都写这个对象；切回原对象时，那个对象出现在右侧关联卡（同表写入）。

### 关联对象卡片的 tooltip

整张卡包一层 `a-tooltip`（原来只有副标题那行字有），三类各一句话说清"是什么、点了会怎样"：

| kind | 文案口径 |
|---|---|
| 同表写入 | 同一张表（T）的字段也写到「X」（一表拆多对象）。点一下把对象卡切到它 |
| out | 本对象经「属性」指向「X」（关系名，基数）。点一下跳到 X 的来源表 |
| in | 「X」通过关系名指向本对象（基数）。点一下跳到 X 的来源表 |

基数缺失时不再拼"（关系）"这种废话，直接省略括号。

## 查表 / 文本结构化 / AI 建议进浮框（2026-10-30）

这三类以前被 `attributeEditorUnsupportedModes` 挡在浮框外（"需要外部对照表或完整抽取契约"）。现在它们的参数都能在浮框里收齐，于是搬了进来——**做法是补齐参数入口，不是绕过契约**。

### 查表映射（`lookup_map`）

| 项 | 落点 |
|---|---|
| 内联对照 | `semantic_mapping.lookup.mapping`（`{源值: 目标值}`），复用枚举对照编辑器 |
| 项目查找表 | `semantic_mapping.lookup` 保存 `datasource_id/table/match_field/return_field` 和可用的 `schema_name/table_ref` |
| 未命中默认值 | 配置时同时写入 `semantic_mapping.default` 和 `lookup.default`，未配置时返回空值 |

单步表级查表使用一个来源字段和一个目标属性。复合键在同一行多字段映射的「多步处理」首步选择「复合键查表」，按顺序绑定 2 至 8 列与 PostgreSQL 或已导入结构化文件的查找列。每个分量须为非空标量。未命中使用当前步骤的默认值，未配置默认值时返回空值。

保存后用「规则检查」按实际键查询查找表。编辑器使用项目已加载的 Schema，切换数据源或表会清除原列选择。

### 文本结构化（`llm_structuring`）

- 契约在**定义顶层** `semantic_extraction_profile`，不在 `semantic_mapping` 里（后者 `extra="forbid"`，塞进去 422）。
- 浮框只编关键三项：抽取指令（必填）、取值依据（与枚举候选二选一）、字段类型/必填；「为什么适合/为什么不选别的」折叠在 `<details>` 里，留空按默认生成。
- 其余按契约默认补齐：`sample_evidence` 取当前字段典型值（截断 240 字）、`automation_policy` 固定 `auto/mark_row_failed`、`validation_policy.sample_required=true`。
- **硬约束（踩过）**：后端 `field_type_contract` 要求 `llm_structuring` 的源字段是 `varchar/text` **且带真实样本**，否则编译被拒（`llm_structuring_source_not_text`），映射能存但**规则不会生成**——看着成功、实际不执行。所以：
  - 浮框里非文本 / 无样本时直接红字说明，别让人白配；
  - `buildExtractionProfile` 没样本时不造契约（宁可 422，也不要存下一条编译不出规则的映射）；
  - `collectSaveBlockers` 拦一道。
- 契约 `output_contract.fields` **最多 1 个且必须等于当前目标属性**：一段对话要抽三个字段，就三个属性各建一条映射。浮框里写明了这句。

### AI 处理建议（"AI 自动补全/标准化"的真实入口）

复用现有 `POST/GET /v1/ai/quick-tasks/field/modeling-advice`（后台异步生成 + 轮询，缓存按证据指纹）：

- 浮框底部「AI 处理建议」：默认一行"问问 AI"，点完轮询到 `ready` 展开推荐方式 + 理由 + 风险 + 「按建议配置」。
- 采纳只改本地草稿（`ADVICE_MODE` 把 `keep_direct/transform/split/merge/discard` 映射成 direct/type_cast/split/merge/field_ignore）；`llm_structuring` 会顺手把抽取指令/依据/样本证据预填。
- `needs_review` 不给采纳按钮——AI 自己都说要人工确认。
- 换字段会作废上一条建议（`watch(focusFieldKey)` + `resetFieldAdvice`），关浮框停轮询。
- ⚠️ 规则画布里的 `ai_standardize`（AI 自动标准化）节点仍是 `disabled`（"待统一 Harness 契约实现后开放"），浮框里**没有**假装提供它。

### 后端补的一处（`ontology_repository._mapping_definition_payload`）

映射定义回读时，`semantic_mapping` 只重建了 6 个基础键，把 `enum_mappings / lookup / pattern / json_path / expression / separator / default / input_format / output_format / empty_values …` 全丢了——等于**读一次就清空一次参数**（老 bug，浮框回显空白、再一保存就把参数抹掉）。现在按白名单原样带回。

### 验证

- 查表：保存 → 重新加载 → 节点仍是「查表映射」、回读对照表 `["A","有效"]`、默认值 `未知` 都在；规则画布 `input → lookup_map → output`，`execution_readiness.executable=true`。
- 文本结构化：`af_customer_service_session.dialogue`（真实对话）保存 → `has_executable_rule=true`、`rule_canvas_status=ready`、节点 `input → llm_structuring → output`、`executable=true`；`probe_types.long_text`（无样本）被明确拦下。
- AI 建议：`dialogue` 返回 `recommendation=llm_structuring` + 4 条理由 + 风险；点「按建议配置」→ 处理节点变「文本结构化」、指令已预填。
- 三个测试字段（status / dialogue / long_text）验证完全部还原成 `direct`。

## 文本结构化提示 + 「解析」快捷动作（2026-10-30）

用户："左侧数据源是否可以对于可以文本结构化的字段，有一个提示？或者快捷操作方式？"

核心判断：**这段文本里是不是还有结构**。有的话，直接文本映射过去就是错的，应该插一个处理节点。

### 判据（`detectTextStructure(field, samples)`，纯函数，在 `canvasRules.js`）

只认四种能落到现有处理节点上的形态，判不出来就返回 `null`（宁可不提示，也不给假线索）：

| 形态 | 判据 | 建议方式 |
|---|---|---|
| JSON | ≥60% 样本以 `{`/`[` 开头且以 `}`/`]` 收尾 | `json_extract` |
| 日期文本 | ≥60% 样本整体是日期/日期时间（`2024-09-01`、`2024-09-01 10:22:33`） | `date_format` |
| 带单位 | ≥60% 样本是「数字 + 单位」（`12.5kg`、`3件`、`100元`） | `regex_extract` |
| 可拆分 | 用 `\|` `;` `,` `/` 分隔，**段数在 ≥60% 样本里一致**、2~5 段、每段 ≤12 字、结尾不带句号 | `split` |

三条防误报的硬规矩（都是踩过才加的）：

- **中文逗号/顿号不算分隔符**。`已联系，待回访` 这种行文标点会把每句状态都判成"4 段值"。
- **段数要一致、段要短**。`A|B` 与 `A|B|C|D|E|F` 混在一起 → 判不出来；`广东省…一号/二号楼` 每段 15 字 → 判不出来。
- **自由文本字段名直接不看拆分**（summary/desc/remark/note/memo/说明/描述/备注/内容…）。
- 没有样本时才退化成按字段名猜（`ext_info`/`payload`/`raw`…），标签写「可能 JSON」、理由里明说"没有样本可看"。

### 提示出现在哪

- **左栏字段行**：名字/中文名后面一个小标签（`JSON` / `日期` / `可拆分` / `带单位`），悬停给理由（带样本片段）。
- **画布源表卡**：同样的小标签顶替「类型」那一格（类型信息在浮框里有），点标签等于点「解析」。
- **已经带处理节点的字段不提示**（`showStructureTag`）：只对未映射 / 冲突 / 已忽略 / 直接映射、类型转换的字段提示。
- 配色按 kind 分四种（紫=JSON、蓝=日期、绿=可拆分、橙=带单位），左栏与卡片共用一套 class。

### 「解析」快捷动作

- 左栏字段行悬停，标签让位给 `解析` 按钮（和表行的 `接入` 同一个交互位）。
- 走的是 `focusQueueField(table, field, { autoMode: true })`：切表 → 打开该字段浮框 → **处理节点菜单直接展开**，不另开编辑入口。
- 浮框里再加一条紫色建议条（`ci-hint`）：一句"为什么"+ 一个「插一个「JSON 取值」」按钮，点了就是 `pickMode(推荐)`。
- 菜单里推荐项**提到第一项**并标「推荐」；展开菜单时建议条自动隐藏（否则浮框被撑到画布下沿、菜单被切）。
- 还没映射的字段：菜单不展开（`pickMode` 没有规则可用），建议条改成"先在上面选一个目标属性，再插处理节点"。
- 建议条在「当前方式 == 建议方式」时不再出现。

### 顺带

- 左栏展开某张表时会 `ensureSamples(tableKey)`：提示从"按字段名猜"升级成"照样本判"，样例面板也顺带就绪。
- `inspectorAnchor` 的底部预留从 240px 变成 470px（`inspector.autoMode` 时）——菜单一展开浮框高一倍，按原来的预留会被画布下沿切掉。

## 筛选与批量操作（2026-10-29 第十九版）

用户："现在画布上的映射只能一个一个点击删除，能否有一些合适的批量删除或者批量映射功能，以及有一些筛选功能。"

三件事一起做：**点统计数字筛选**、**多选**、**批量动作**。

### 筛选：统计数字本身就是开关

| 卡片 | 可点的数字 | 说明 |
|---|---|---|
| 源表卡 | 已映射 / 未映射 / 冲突 | 点一下只看这一类（`fieldStatusFilter`），再点取消 |
| 对象卡 | 已映射 / 无来源 / 冲突 | 同上（`attrStatusFilter`） |

- 激活项用 `box-shadow: inset 0 -1.5px 0 currentColor` 画一条下划线（不是描边框）。
- 和顶栏「待定字段」、卡内「筛字段」是并列关系，三者同时生效：`visibleFields` 依次过滤。
- 点状态筛选会顺手关掉「待定」筛选（两者互斥，否则交集永远是空）。
- 对象卡的筛选只影响渲染（`visibleAttributes`），`objectAttributes.length` 仍是真实总数，卡头「N 属性」不会被筛小。
- 筛完没结果时给一句人话 + 「取消筛选」，不做静默空列表。

### 多选：一个开关，两种主语

- 入口：源表卡统计行右侧的「多选」；开启后**字段行和属性行**都出现行首方框。
- **Shift / Ctrl / Cmd + 点击**任意行 = 直接进入多选并勾上（不用先点开关）。
- 字段和属性**不同时选中**（混在一起「接到同名属性」没有主语）：选了一边就清空另一边。
- 选中行 `background: #eef2ff` + 名字变靛蓝；对象行的左端口贴在 `left:0`，所以多选时 `padding-left: 24px` 给方框让位，别叠在圆点上。

### 批量动作（底部深色操作条，和「拆分/合并」选择条同一套）

| 选中 | 动作 | 走的是哪条现有实现 |
|---|---|---|
| 字段 | 接到同名属性 | `planWholeTableMapping(createMissing:false)`，把选中字段当一张"小表"传进去 |
| 字段 | 新建属性并接 | 同上 `createMissing:true`，`applyWholeTablePlan` 原有的「要新建 N 个属性」确认框照旧 |
| 字段 | 断开映射 | 和单个「断开」同一语义：标 `removed`；已落库的保存时写成 `field_ignore` |
| 字段 | 忽略 | 逐字段走 `markFieldIgnored`（从 `ignoreField` 提出来的纯本地函数），单个/批量共用 |
| 属性 | 断开这些属性的来源 | 把命中该属性的规则标 `removed`，等于把来源字段标忽略 |
| 两边 | 全选未映射 / 全选无来源 | 只选**当前筛出来的**那批 |

- 批量接入**不重写匹配逻辑**：`planWholeTableMapping` 本来就按 `table.fields` 遍历，传 `{...activeTable, fields: 选中字段}` 即可。
- 选中的字段全都映射过时不再静默：提示"都已经映射过；要改目标就点连线改，或先断开映射"（原来只会说"没有能按名称对上的属性"，误导）。
- 批量动作只改本地草稿，点「保存」才写库；`dirtyCount` 立刻反映。
- 切表、按 Esc 都会清空选择；`Esc` 的优先级：结束 pickMode → 清选择 → 退出多选 → 关浮框。

## 左栏三级树：数据源 → 表 → 字段（2026-10-29）

用户问：「多个数据源的情况下左侧怎么看，需要有收起展开；左侧没有字段展示不合适，是不是应该和右侧本体树对齐？」

左栏原来是**一层平铺的表列表**（数据源只当分组小标题，看不到字段）。现在改成和右侧本体树逐行对齐的三级树：

| 层 | 元素 | 与右树的对应 |
|---|---|---|
| 数据源 | `.mcv-qgroup` 圆角卡片 + `.mcv-qgroup-head` 靛蓝底纹头（chevron + 色点 + 名称 + `N 表`） | `.mcv-domain` / `.mcv-domain-head`（域 + `N 对象 · M 属性`） |
| 表 | `.mcv-queue-row`（chevron + `表` chip + 表名 + 右侧指标） | `.mcv-object-row`（chevron + `对象` chip + 对象名 + `已映射/总数`） |
| 字段 | `.mcv-qfield`（状态圆点 + 字段名 mono + 中文说明两行） | `.mcv-tattr`（状态圆点 + 属性名 + 来源两行） |

实测行高完全一致：分组头 28.4px、表/对象行 26px、字段 36 / 属性 39px；底纹 `rgb(238,242,255)`、字号 11.5/600、内边距 `5px 7px` 逐项相同。
**改一侧的尺寸必须同步另一侧**，否则两棵树一眼就能看出不是一套东西。

- 收起状态：`closedQueueSources`（数据源默认展开，记收起的）+ `openQueueTables`（表默认收起，记展开的）。
  两张 Set 都用**新 Set 覆盖**而不是原地 `add/delete`，否则 `ref` 不触发重渲染。
- 表名右侧指标：默认显示 `<百分比>%` / `N 冲突`；`只看待定` 时换成 `待定 N` / `已清空`；悬停时整格让位给 `接入` 按钮。
- 悬停「接入」= 切到那张表 + 整表接入（`autoMatchTable`），和表卡右上角的按钮同一个实现（`planWholeTableMapping`）。
- 点字段：`focusQueueField` 先 `selectTable` 再 `nextTick` 打开字段浮框 —— 和点画布上的字段走同一条路，不另开入口。
- **同名数据源**（批量导入常见，如两个「AI 生成样例数据」）必须能分开：`queueGroups` 里先按名字计数，
  撞名补类型，类型也撞再补 `#<datasourceId>`；只在撞名时才加后缀，正常情况不污染名字。
- 多数据源时搜索框下面多一行右对齐的「收起全部数据源 / 展开全部数据源」（仅 `queueGroups.length > 1` 时出现）：
  13 个源的 591 项目里，一个源就有 104 张表，不全部收起根本滚不到下面的源。
- `selectTable` 会自动把该表所在的数据源分组展开（从上一张/下一张或右树跳进来时，别让当前表藏在收起的分组里）。
- 分组头右侧**只放 `N 表`**：先试过 `N 表 · M 字段`，191px 可用宽度里把 `auto_scm_sample` 挤成 `auto_scm_s...`。
  字段总数放进 `title`。

## 去掉装饰性描边（2026-10-29 第九版）

用户圈了三处「边」要求全去掉：

| 位置 | 原来 | 现在 |
|---|---|---|
| 表卡「接入」拆分按钮 | `inset 0 0 0 1px #c7d2fe` 外圈 + 中间 1px 分隔线 | **无边框文字按钮**，hover 才有 `#eef2ff` 底色 |
| 处理节点（`.mcv-op`） | `border-left: 3px` 用 kind 颜色（蓝/青/紫竖条） | 统一 1px `#e8eef6` 细边，**左侧色条删除**；类别靠里面的彩色 chip 表达 |
| 关联卡（`.mcv-related`） | 左侧 3px 域颜色条（`.mcv-related-bar`） | **整条删除**，方向箭头 + 关系 chip 保留 |

口径：**颜色只出现在文字/小 chip 上，不再用竖条或描边当装饰**。卡片本身（源表卡/对象卡）的 1px 边框保留——那是容器边界，不是装饰。

## 没有本体也能开画布（2026-10-29 第八版）

用户指出「没有本体却打不开手动建模画布肯定不对」——对，画布本身就是建对象的地方。

- `loadCanvasDataset` 发现项目没有本体时，不再抛错，而是调系统既有的
  `POST /v1/ontology/ensure-workspace`（`ensure_project_template_ontology` → 空 `model_json`，status=draft），
  拿到一个可编辑的空工作副本继续加载；返回值带 `ontologyCreated`，页面弹一句提示。
- 只有 **ensure 也失败**（没有本体编辑权限）才显示 fatal，文案改成
  「还没有可编辑的本体工作副本，创建也没成功（需要本体编辑权限）」。
- 空态文案分两版：一个对象都没有时说「这是第一个对象：按表名新建后，字段就能接到属性上了」，
  右栏空态给下一步「在中间的对象卡上点『按表名新建对象』开始」。
- ⚠️ 顺带修的：`treeDomains` 原来对**没有属性的对象**直接 `continue`，导致刚新建的对象在树里根本不出现，
  还会显示成「0 域 · 1 对象」。现在只有「搜索中且没命中」才跳过。

验证（项目 568，原本无本体）：打开画布 → 自动建 workspace（draft、0 classes）→ 100 张表正常列出、
对象卡显示「这是第一个对象…」→ 点「按表名新建对象」→ 对象卡出现「税码」、header 变 `1 对象 · 0 属性`、
右栏 `1 域（未分域对象）· 1 对象`。测试后已删除该副本，项目恢复原状。

## 映射方式：一律复用现有实现，不另造一套（2026-10-29 第七版）

用户要求「每一个类型的映射都要以我们当前的实现为基础」。之前浮框里的方式清单、标签、占位符、参数键都是我自己写的，
和 `batchFieldMappingBuilder.js` 里的唯一清单对不上。现在全部对齐：

| 项 | 之前（自造） | 现在（复用） |
|---|---|---|
| 方式清单 | 11 项，自拟 label/hint | `fieldMappingModeOptions`（现有唯一清单）+ `fieldMappingModeDescriptions`（现有唯一文案） |
| 写入 payload | 已用 `buildDirectMapping/buildMergeMapping/buildSplitMapping/buildCreatedMapping`（这块本来就是对的） | 不变 |
| 枚举映射 | 一个 textarea，占位符是编的 `1=战略客户`，且写入的是**字符串** | 行编辑器（源值→目标值），写 **`enum_mappings` 对象**；占位符用该字段的真实样本值 |
| 日期格式 | `yyyy-MM-dd` | `%Y-%m-%d`（后端 strftime 口径） |
| JSON 取值 | 只有 `json_path` | `json_path` + `as_json` 开关（现有实现两个参数） |
| 默认值 | 无 | `default`（现有实现支持 regex/json/enum） |
| 目标类型 | 让人以为要填 | 一句说明：取目标属性的类型，不用填（`type_cast`） |
| 必填校验 | 只有表达式/拆分/合并 | 补 `json_path` / `pattern` / `enum_mappings` 非空，免得保存时被后端拒 |

⚠️ 两个坑：
1. `setRuleParam` 里 `enum_mappings` 原来按「多行 `A=有效` 文本」解析，浮框改成传对象后 `String(object)` 会得到
   `[object Object]`，导致枚举表永远为空、保存被自己拦下。现在先判对象、再兼容老文本。
2. `mappingTypeDisplayLabel` 在 `workbenchMappingUtils.js`，不在 `batchFieldMappingBuilder.js`——import 错文件会整个页面白屏。

验证：下拉 10 项文案与现有清单一致；填 A→有效 / B→失效 后保存（请求拦断只看 payload），
`semantic_mapping.enum_mappings = {A:"有效", B:"失效"}`、`mapping_type = enum_map`。

## 浮框收敛：契约只读、方式只剩一个入口（2026-10-29 第六版）

用户问：「类型与约束有必要吗、能和系统闭环吗」，并指出按钮样式/含义看不懂。处理：

- **删掉「属性类型与约束」整块**，包括「必填/可空」这个**可写开关**。原因就是"闭环"：
  它绕过「保存」直接 `updateAttribute` 写属性契约，同一浮框里出现两套保存语义（映射是草稿、契约是立即生效），
  且会让引用它的规则版本失效。现在**属性契约只在属性编辑里改**，画布只读。
- 只读信息并入标题副行：`BOM编码 · 字符串 · 身份 · 必填 · 来自 bom_code` —— 类型、身份、是否必填一眼看到，不能点。
- **映射方式只留一个下拉**（原来同一件事有三个入口：下拉 + 直接映射/拆分/合并分段 + ＋插入处理/拆分/合并一排按钮）：
  删掉分段控件和第二排按钮，下拉项补齐 `拆分到多个属性 / 合并多个字段`，选中后按需进入挑选态。
- 下拉下面加**一句人话说明当前方式在干什么**（`modeHint`）：直接映射＝原样写 1 个属性；拆分＝1 写 N（≥2）；
  合并＝N 写 1；挑选中显示「拆分待确认：再点一个属性…」。
- 底部按钮从无边框文字链改成三档有边界按钮：`规则检查`（实心）/ `看样例`（描边）/ `断开`（危险，靠右），各带 tooltip。

## 入口归位：接入放表卡，对象详情删除（2026-10-29 第五版）

- **「自动接入」从画布右上角挪到数据源表卡头部**（拆分按钮）：
  - 主按钮「接入」= 按名称接，缺的属性批量新建（确认框写明将新建几个）；
  - 小箭头「▾」只开菜单：只接入已有同名属性 / 接入并新建缺失属性。
  - 两个按钮都要 `@click.stop`：否则点主按钮会同时触发动作和下拉（踩过）。
- 工具栏因此只剩：`待定字段 N` / `修复冲突 N`（仅冲突>0）/ `?` / `完成本表`。
- **「对象详情」抽屉整块删除**（用户：不需要了）。它当时还渲染出一大坨 JSON（`drawerObject.attributes` 的数据形状在该项目里不是数组），
  又正好盖住右栏，看起来像"本体树没显示"。现在没有抽屉，右栏只放本体树。
  `focusObject` / `focusRelated` 找不到对应表时改用 `message.info` 提示，不再开抽屉。

## 视觉与流畅度对齐原型（2026-10-29 第四版）

拿原型 `canvas.html` 在 1600×940 下逐项比过，差距主要是**尺度**而不是细节：

| 项 | 改前 | 改后（对齐原型） |
|---|---|---|
| 左/右栏 | 232 / 272 | 208 / 252 → 画布 1140 宽，**缩放 100%**（原 84%，字被压小） |
| 行高 | 32px | **24px**，一屏从 16 行涨到 23 行 |
| 卡片 | 320 / 340 宽、10px 圆角、较重阴影 | 268 / 292、9px 圆角、`0 1px 2px rgba(15,23,42,.04)`、去掉逐行分隔线 |
| 处理节点 | 190×46 大卡片 | **132×38 药丸**，行距 44（原 54） |
| 连线 | 1.5px、`opacity 1` | **1.2px、`opacity .92`**，圆头；选中才 2.2 |
| 关联列 | 距对象卡 14px（虚线短到看不见） | 间距 58px（relX 792 / relW 200） |
| 动效 | 无 | 行/卡片/药丸/连线 120–150ms 过渡 |
| 新手提示 | 无 | 底部深色药丸（可关闭，localStorage 记住） |

**测量重写（这是"卡"的主因）**：以前每个端口两次 `getBoundingClientRect`，111 行就是两百多次布局读/帧。
现在行高固定，按 `容器矩形 + 行序号 × 行高` 算，只扫可见的 ~20 行（`rows[i].querySelector(port)`）。
注意单位：`offsetTop/scrollTop/offsetHeight` 是**布局像素**，`getBoundingClientRect` 是**屏幕像素**（含 transform scale），
混用会在非 100% 缩放下偏最多 12px——统一到世界坐标后才对。

**顺手修的真 bug**：右栏「本体模型」树在移除停靠检查器那次编辑里丢了 `v-else`，
留下一个**裸 `<template>`**（惰性模板，里面一个节点都不渲染）——右栏一直是空的。现在 `<template v-if="dataset">`。

## 工具栏怎么讲得清（2026-10-29 第三版）

原来一排「整表映射 / 按名称匹配 / 只看待定 / 修复冲突 / 完成本表」都是动作名，用户看不出差别。现在：

| 控件 | 行为 | 说清的方式 |
|---|---|---|
| 自动接入 ▾ | 主按钮：按名称接入，缺的属性批量新建（内部有确认讲清新建数量） | 下拉两项把"范围"讲明白：<br>「只接入已有同名属性」= 不新建；「接入并新建缺失属性」= 缺的按字段名建 |
| 待定字段 N | 只看系统留的待定标记字段（= 之前的「只看待定」） | 悬停说明；N=0 时禁用 |
| 批量改用类型转换 | 当前表有冲突时显示 | 仅转换简单直连的类型冲突。点击红色状态标记查看具体规则，重复来源由用户确认取值方式 |
| ? | 帮助气泡，逐条解释上面四个动作 | 一次性把"什么意思"讲全，不占常驻空间 |
| 完成本表 | 标记完成并跳到下一张未完成的表 | 帮助里说明，另配 ‹ › 手动翻 |

- **「按名称匹配」不再单独占按钮**：它就是"只接入已有同名属性"，收进「自动接入」的菜单。
- 「自动接入」在没有目标对象时禁用（`:title` 提示先确定对象），避免点了只弹一句"先确定目标对象"。
- **拆分不再一点就造冲突**：目标不足两个时只进入挑选态、不改 `mode`；凑够两个才切成「字段拆分」。
- 挑选提示条从顶部挪到**底部中间**（`bottom: 46px`），不再和工具栏/提示条打架。
- 翻页：画布左上角「‹ 3 / 23 ›」，范围跟随当前筛选（只看待定时只在待定表之间翻），切表走 `selectTable`（会清掉挑选态、重算视图）。

## 初次加载：骨架屏（2026-10-29）

`loading && !dataset` 时画骨架屏（`.mcv-body.is-skeleton`），而不是把半空的壳子露出来——
以前加载 6~9 秒里会出现「0/0 已确认」「没有符合条件的表」「这张表还没有对应的本体对象」这种错乱状态。

骨架按真实三栏铺：左栏标题+搜索+10 行、中间右上工具条占位 + 两张 13 行卡 + 中间三个虚线处理节点 + 点阵底纹、
底部「数据样本」条、右栏标题+搜索+12 行；中间提示「正在读取数据表与本体模型…」。
微光用一层 `linear-gradient` 扫过（`@keyframes mcv-shimmer`），不额外引组件库骨架。

`刷新` 不画骨架（`dataset` 已存在），保留画布只重读数据。

顶栏左侧的品牌方块（`.mcv-brand-mark`）按用户要求去掉，标题直接贴左。

## 控件口径：不出现浏览器原生控件（2026-10-29）

页面上**没有**原生 `<select>` / `<input>` / `<textarea>`，全部换成 ant-design-vue（`app.use(Antd)` 已全局注册）：

| 位置 | 组件 |
|---|---|
| 浮框「映射到属性」 | `a-select` + `show-search` + `options` 嵌套表达分组（**不要用 `a-select-option-group` 子节点**：实测会把组名当选项、子项全丢，并显示成 `class_name::attr_key` 原始值） |
| 浮框「映射方式」 | `a-select` + 自定义 `#option` 插槽（左方式名、右灰色说明，说明来自 `SELECTABLE_MODES.hint`） |
| 浮框参数（正则/日期/表达式…） | `a-input` / `a-textarea(auto-size)` |
| 左栏/右栏搜索、表卡筛字段 | `a-input size="small" allow-clear` |
| 样本面板表切换 | `a-select show-search`（选项 label 带中文表名，搜"物料"能命中） |
| 按钮提示 | `a-tooltip`；高频行（属性行/端口/关联卡）不再挂 `title`，信息由浮框承担，避免几百个 tooltip 实例 |

下拉必须 `:get-popup-container="() => document.body"`：浮框自身 `overflow-y:auto`，挂在面板内会被裁；挂 body 用 fixed 定位算视口坐标，画布平移缩放也不会错位。

## 三条键口径（写错就「画布上映射了、后端当没映射」）

1. **字段键** = `datasourceId::表名小写::字段名小写`（映射定义 `source` 就是这三个值）。
2. **属性键** = `class_name::attr_key`。**不是** `attribute.name` —— 本体里 `name` 常是 `"material code"` 这种带空格的展示名，`attr_key`（`material_code`）才是技术标识。旧画布用 `name` 做键，导致映射大面积显示成「无来源」，这版已纠正。
3. **对象键** = `class_name`（与映射定义 `target.class_name` 同源）。

## 写入语义（后端只提供 upsert，没有单条删除）

- `PUT /v1/ontology/{id}/mapping-definitions` 是**增量 upsert**，按 `id`（= `mapping_key`）匹配：
  - 新增映射：让 `batchFieldMappingBuilder` 按「来源+目标」生成稳定 id；
  - **改目标属性必须复用原 `mappingId`**（`ruleToDefinitions` 里做了），否则会留下一条指向旧属性的僵尸映射；
  - 断开映射没有删除接口：写成 `status: ignored`（画布显示灰色「已忽略」），后端会把该字段原来的正常映射 supersede 掉；
  - 同一字段 mapped↔ignored 互换会被后端自动 supersede，不需要前端手动清理。
- 保存顺序：**先建属性（`createAttribute`）再存映射定义** —— 后端保存时会校验目标属性存在，属性没落地整批 422。
- 后端保存后会**自动编译可执行规则**并让旧规则版本失效，所以画布是「本地攒改动 → 点保存」，不是每拖一次就落库。

## 本地草稿模型

- `rules` 是唯一事实源：既有规则由 `rulesFromDefinitions()` 解析，本地改动标记 `dirty`，删除标记 `removed`。
- 新属性先放 `newAttributes`（对象卡里显示「待新建」），保存时才 `createAttribute`。
- 保存后 `load({keepView:true})` 重新读库，`mergeDraftRules()` 按「模式+来源+目标」指纹把**还没保存成功的草稿**贴回来，避免刷新冲掉用户的改动。
- 「放弃」= 丢掉草稿并整页重读。

## 连线是怎么画准的

- 卡片按固定几何排布（`GEO`：表卡 / 处理节点列 / 对象卡 / 关联对象列），连线用 SVG 三次贝塞尔。
- 端口 y 坐标**实测 DOM**（`getBoundingClientRect` → 世界坐标），所以卡片内部滚动、缩放后都对齐；
  **滚出可视区的行不画线**（`measureNow` 里比对卡片滚动窗口），避免线头乱飞。
- 任何影响布局的动作（换表、缩放、展开样本、筛字段、改映射）都要 `measure()`；节流 16ms。
- 中间表和对象卡的属性可用行内手柄上下拖动，也可聚焦手柄后按 ↑ / ↓。这是当前浏览器的画布布局，按项目、本体、卡片类型和对象分别保存，不改变来源字段、映射、身份或发布顺序。对象卡筛选时只重排可见行，隐藏行保留原位；顺序变化后按稳定字段键重新测量端口。

## 已知取舍

- 一张表只突出一个「主对象」（映射属性最多的那个）。右侧「关联对象」列按关系类型分三种，都带**虚线**连回对象卡（原型的口径）：
  - `out`：本对象经某个属性指向别人 → 虚线锚在**那个属性行**上（如 `BOM编码` → `明细` → BOM行）；
  - `in`：别人指向本对象 → 虚线从关联卡出发，**箭头落在对象卡上**（琥珀色）；
  - `target`：同一张表还写入另一个对象（一表拆多对象），关系名写「同表写入」。
  - 锚点怎么定：用关系的 `source_field_refs`（两端各用哪张表哪个字段连的）找本对象来源表里的那个字段，再按属性的 `source_field_refs` / 同名属性兜底；`join_condition` 只在缺 refs 的老数据上兜底。找不到就锚在对象卡头部。
  - 最多显示 6 张，其余收进「还有 N 个关联对象」（点开对象详情）。关系名同时出现在卡内小标签和卡副标题里。
- 属性行上的「他表」小标：这个属性的来源字段里有**不是当前表**的表（对象属性跨表/跨数据源时能一眼看出来），悬停看具体表名。
- 卡片不自由拖动（原型里能拖，但会让连线重算且容易摆乱），只保留画布平移与缩放；`适应画布` 保证 1366 宽下也有 80% 缩放。
- 「完成本表」只记本机 localStorage（人的进度标记，不是落库数据）。
- 复杂参数（查表、文本结构化、多步节点链）在本画布的浮框里配置（查表内联字典 / 文本结构化契约 / AI 建议）；「本体模型」面板的映射规则画布已于 2026-11-25 删除，不要再在那边找入口。
- 文件型数据源的字段要能保存映射，需要先跑过数据源结构识别拿到 `field_type_evidence`，否则后端会以 `source_type_evidence_missing` 拒绝——画布会把后端 issue 原文弹出来。

## 2026-10-31 全面测试后的四处修复（改这块前先读）

| # | 现象（用户视角） | 根因 | 修法 |
|---|---|---|---|
| 1 | 整表接入后点保存，提示"已保存 16 条映射定义"，但顶栏还挂着「N 项未保存」，已映射数反而变小、部分属性标红冲突；整页刷新后又正常 | 后端 `ontology_repository` 会按类型证据把 `direct` **重写成 `type_cast`**（`recommended_simple_mapping_type`），而 `mergeDraftRules` 的指纹带 `mode` → 刚存成功的草稿被当成"没落库"贴回来 → 同一属性被两条规则写 | `load({ dropDrafts })`：**保存成功后**重新读库时不合并本地草稿（保存是整批原子操作，成功即已落库）；`saveAll` 里同时清空 `newAttributes` |
| 2 | 保存被后端 422 拦住时，弹框只有一句「源字段的语义与实际值域存在类型冲突…」，不知道是哪个表哪个字段 | `saveAll` 只取了 `detail.issues[].message` | 弹框逐条拼「表.字段 → 目标类.属性：原因（错误码）」，标题带问题条数；`content` 用 `white-space: pre-line` 渲染（antd 的 content 是纯文本，`\n` 会被折成一行）|
| 3 | AI/系统生成的**复合身份**（如 `unit_name + board_name → id`）在画布上被判「唯一标识同时被 N 条规则写入」，还给出「改兜底取值」这种会毁掉身份规则的动作 | 后端身份规则是**一个来源字段一条定义**，`rulesFromDefinitions` 一条定义一条规则 | 按目标属性合并成一条多来源身份规则；后端把其中某条改写成 `type_cast` 时也要归进同一组（先扫出"哪些属性被 identity 写过"，再把同目标的 `type_cast` 一起并入）；`kindOfRule` 对 identity 固定返回 `direct`；身份属性的「映射到属性」下拉只读 |
| 4 | 映射"保存成功"，画布显示绿色「直接映射」，实际 `has_executable_rule=false`（`bigint unsigned` 等来源类型编译不出规则），同步时这条映射不会执行 | `has_executable_rule / rule_canvas_status` 解析了但没人用 | 属性行加「规则未生成」小标（琥珀色）+ 浮框 warn 问题「…建议改成类型转换后重存」；`ruleIssues` 新增 `rule_missing`（level=warn，不改状态色，避免和真冲突混淆）|
| 5 | 顶栏「已映射 + 未映射」不等于字段总数（有已忽略字段时永远差一截） | 顶栏只显示 ok/un/cf，`overallStats.ig` 算了没渲染 | 顶栏加「已忽略 N」，可点跳到第一张有忽略字段的表 |
| 6 | 顶栏「冲突 N」是全局值，但「修复冲突」只在当前表有冲突时出现——用户在别的表上看得到数字、找不到入口 | 全局统计 vs 逐表工具条 | 顶栏「冲突 N」可点：跳到第一张有冲突的表并把字段筛选切到「冲突」 |
| 7 | 「＋ 派生」建出来的属性**保存必 422**（`source.datasource_id=0`，裸 Pydantic 报错、属性已先建） | `buildCreatedMapping` 给 created 映射塞占位 `MappingSource{datasource_id:0}`，后端要求 `>0` | ① 把字段拖到派生属性上即设为来源字段（拖完自动重开浮框）；② `ruleToDefinitions` 用真实来源覆盖占位；③ 无来源时 `collectSaveBlockers` 先拦；④ compute/reference_enrich 不再提示"配不全" |
| 8 | 编辑已保存映射后「规则检查」仍可点，跑的是**上次保存版本** | `can-check` 只看 `mappingId` | 加 `&& !rule.dirty` |
| 9 | 保存先建属性、映射 422 后属性已落库但画布不刷新 → 重试可能重复建属性 | 只在整批成功后清 `newAttributes` 并重载 | 每建成一个属性即从待新建队列摘掉；失败时重载库（保留草稿），弹框首行说明「已创建 N 个属性（属性保留），但映射未写入」|

⚠️ 口径提醒：顶栏「冲突 N」与「N 项未保存」在 DOM 里是**相邻 span**，文本拼起来是「冲突 016 项未保存」，测试脚本不要用一条正则同时抠这两个数（已踩过，见 `docs/lessons/bugs.md`）。

## 验证方式（本地）

```bash
cd frontend
VITE_API_PROXY_TARGET=http://localhost:18182 npx vite --port 3009   # 本地栈前端在 18182
# 打开 http://127.0.0.1:3009/project/<项目ID>/modeling-canvas
```

注意：主 `vite.config.js` 关掉了文件监听（`watch: null`），改代码后要重启 dev server；临时验收时可用一个 `watch` 打开的包装配置。
## 2026-10-31 第二轮：建模范围 / 身份规则 / 业务域进画布（复用，不重造）

### 左栏数据源树：建模范围（复用工作台 `WorkbenchModelingScopeQuickEdit` + `modelingScopeState`）

- 数据层 `manualCanvasData.loadCanvasDataset` 与项目/数据源并行拉 `GET /v1/data-access/modeling-scope`，
  用 `buildModelingScopeIndex` 建索引，给数据源挂 `d:<id>`、表挂 `t:<id>:<tableName>`（表名精确匹配，退 `table_ref`）。
- 左栏：数据源分组头与表行各一颗 chip（参与绿 / 排除红 / 继承灰黄 / 部分参与靛蓝，**不用左侧竖条**），
  点开就是工作台那只三态浮层（继承/参与/排除 + 原因 + 预览影响 + 保存，`expected_revision` 乐观锁）。
- 复用边界：**不复制**抽屉组件（它要工作台形状 `treeData` + 冲突/失效规则处理）；冲突处理引导回
  「工作台 → 数据源 → 建模范围」。
- 保存前拦截：`collectSaveBlockers()` 对「表被排除在建模范围外」的 dirty 字段给一条阻断说明——
  画布保存映射这条链路后端**不会**报 `ontology_modeling_scope_conflict`（门禁在规则编译/发布校验），
  不提示的话用户会以为保存成功就等于能发布。

### 对象卡「设置」：业务域 + 身份规则（复用 `ObjectModal` + `objectIdentityShared` + `identityRuleExpression`）

- 对象卡头 `设` 按钮打开 `ontology-modeling/ObjectModal.vue`（零 API 依赖的受控弹框），
  传 `formData`（取 `rawClasses`，含 `source_refs`）、`domains`（`id=domain_key`，过滤前端合成域 `__ungrouped__`）、
  `sourceSchemaTables=dataset.tables`，`identityMode="full"`。
- 保存：`buildClassUpdatePayloadOf` → `PUT /classes/{class}`；**保存前补全可发布形态**：
  - `datasource_id` 从主来源表反查（身份契约要求 >0）；
  - `id_expression` 只在为空时用 `buildIdentityExpression` 生成（已有表达式——含 `hash_v1(...)` 自定义前缀——原样保留，避免一次保存改写对象 ID）；
  - `source_refs[]` 每条都带上同一份 `identity_rule`（后端显式传 refs 会整段替换）；
  - 因补全而失效的历史 `sample_validation` 会被清掉。
- 「校验身份样本」复用 `POST /v1/ontology/identity-rule/validate`（项目级），先补 `datasource_id/id_expression` 再送校验。
- 「+ 新建域」复用 `POST /domains`，建完自动选中并随对象一起保存。
- 新建对象仍走「按表名新建对象」（建完可立刻在「设置」里补域/身份）；`createObjectForTable` 的 `domain`
  已从「`domains[0].name`（可能是合成域）」改成过滤合成域后的 `domain_key`。

### 同轮修掉的遗留项

| 项 | 做法 |
|---|---|
| 首屏串行 | `tables` 与「listModels→getModel+mappings」两路并行；`getModel`/`mappings` 再并行。409 首屏 7.4–8.9s → 5.6s，588 5.4–5.9s → 3.6s |
| 切表卡顿 | ① `context` 改用只依赖 `value_profile` 的 `profileSampleIndex`（`samplesState` 每次切表变 loading→loaded 会把 8070 字段状态全部重算）；② `rulesByTableKey` 把 objectCard/tableTargetClasses/relatedObjects 的「每次切表全量扫 8121 条规则」变成 O(1)；③ `structureHints` 改表级懒算+缓存；④ 右树只自动展开当前对象，换表收起上次自动展开的。409 切表 long task 1042–1113ms → **145–232ms**，DOM 不再无限增长 |
| `bigint unsigned` 假成功 | 新增 `canvasTypeRules.js`：`governanceTypeOf`（照抄后端类型别名）+ `directWriteCompatibility`（照抄后端数值单向放宽表）；`attributeTypeFromField` 保留 bigint 宽度（不再收窄成 int）；有 `field_type_evidence/v1` 时直接采信 `direct_mapping_safe`/`suggested_transform_types`；`typeCompatibility`/`modeForMatch` 全部走同一口径；页面里那份类型函数已删，只留一处 |
| 草稿静默丢失 | `beforeunload` + `onBeforeRouteLeave` + 「返回工作台」确认（有未保存改动时） |
| 浮框压住属性行 | 进入挑选态（拆分第二目标/合并来源）先 `closeInspector()`，由底部 pickbar 接管；`＋派生` 拖字段设来源后自动重开浮框填表达式 |
| 刷新/重试无反馈 | 刷新按钮 loading 时给 title；fatal 态「重试」按钮加「重试中…」禁用态；顶栏错误文案改「数据读取失败」 |
| 保存无进度 | >5 个属性逐条创建时 `message.loading` 显示 `i/N`；>20 条映射写入时显示条数 |
| 系统字段被建成业务属性 | `planWholeTableMapping` 对 `__datagov_*` 直接生成 `field_ignore` |
| 规则检查跑旧版本 | 草稿态（dirty）一律置灰 |

### 后端口径修复（需重建后端镜像才在正式环境生效）

| 缺陷 | 修法 | 验证 |
|---|---|---|
| 属性映射率 108.3% | 分子与分母同作用域：`mapped_count` 取 `mapped_ids` 与 `scope_ids` 的交集（平台合成属性被分母排除、却曾计入分子） | 630 `mapping_rate: 100`；单测 `test_mapping_rate_stays_within_scope_when_platform_synthetic_attribute_is_mapped` |
| 发布后「未发布结构变更」自相矛盾 | ① `source_schema_changed` 不再单独把 `changed_since_published` 抬成 true；② `build_working_copy_diff_summary(intents=...)` 用 `build_structure_change_intents` 计入属性增删/类型变更；③ 草稿侧 schema 指纹改为优先 accepted `SchemaSnapshot.fingerprint`（与发布侧同口径，`version.py` 同步）；④ 待办 `change_total` 用同一计数函数；⑤ 前端「变更内容」补「属性」一行 | 630：`source_schema_changed=false`、`diff.total=2`、待办「2 项」完全一致；`tests/unit/test_lifecycle_unpublished_change_summary.py` 3 条 + 既有 26 条通过 |
## 2026-11-01 第三轮：映射浮框交互闭环（用户 5 条反馈）

### ① 主键 / 身份规则在浮框里可配置（不再"无法配置"）

- 根因有两层：
  1. 身份属性在画布上是**只读**的（映射方式下拉禁用、`modeNeedsAdvanced` 只给一句"去对象编辑"），没有可点的入口；
  2. 身份识别依赖 `mapping_definitions` 里 `mode=identity` 的行，但后端会按类型证据把**唯一那条** identity 行
     改写成 `type_cast`（268 service_order.id 就是），于是画布把它当普通类型转换；
     另外历史数据只有 `identity_rule.source_key_fields`、没有 `source_columns`，`normalizeClass` 也认不出身份。
- 修法（复用，不重造）：
  - `normalizeClass`：身份字段取 `source_columns || source_key_fields`；
  - `rulesFromDefinitions(definitions, { identityTargets })`：页面把「对象 identity_rule 涉及的属性键」传进来，
    **目标命中身份属性的 `identity`/`type_cast` 行统一按身份规则展示**；
  - 浮框（字段/属性两种）都加「身份规则」块：显示 `源字段 → 目标属性（由对象身份规则生成）`，
    以及「配置身份规则」按钮 → 复用 `ObjectModal` 对象设置弹框（业务域+身份+别名一起改，保存走 `PUT class`）；
  - 身份规则下「插入处理节点」禁用并说明原因（身份不是普通映射）。

### ② 切换属性后规则检查结果不残留

- 根因：`ruleCheck` 是全局 reactive，切换字段/属性后不清空。
- 修法：`ruleCheck` 增加 `ruleId`，渲染时只有 `ruleCheck.ruleId === focusRule.id` 才显示；
  同时 `watch([focusFieldKey, focusRuleId, focusAttrKey])` 清空结果/错误并中断 running 标记。
- 实测：试跑首条显示「通过 样例 8 行…」，切到另一属性后结果消失（`stale=false`）。

### ③ 浮框「开环」→ 闭环（明确保存/取消语义）

- 浮框底部新增草稿条：`改动已记到画布草稿，点「保存」才写入本体（画布共 N 项未保存）`；
  - 「撤销本条」：只回滚当前这条规则（已落库的从 `dataset.definitions` 重建；本地新建的直接丢弃并清掉待建属性），不冲掉别处草稿；
  - 「关闭」：收浮框、草稿保留；
  - 「保存」：直接触发画布保存（与顶栏保存同一实现），保存期间显示「保存中…」。
- 实测：改映射方式 → 草稿条变黄、顶栏 1 项未保存 → 点浮框「保存」1.5s 内 dirty 归零。

### ④ 插入处理节点的下拉改为浮层，不再占弹框空间

- 原来 `.ci-menu` 在浮框文档流里，展开会把浮框整体撑高、下方内容被推走。
- 现在用 `a-popover`（`get-popup-container=body`、`placement=bottomLeft`）浮出，宽 288、最高 320px 可滚；
  浮框高度保持不变（实测 351px 不变），菜单项 14 个全可见。

### ⑤ 输出属性 chip 与「＋」可点

- 输出属性 chip 改成真按钮（带 hover / tooltip）：点一下跳到该属性的浮框（看其它来源、改属性契约）；
- 「＋」加 tooltip，点击进入挑选态：**先收浮框**（避免挡住对象卡/源表卡），底部 pickbar 提示，点「结束」回到编辑；
- 同时把浮框整体停靠位从「盖住源表卡/对象卡」改为**贴在对象卡右侧（关联对象列上方）**，
  源表卡和对象卡的字段/属性、chip 都能正常点（这是 ⑤ 点不动的另一半原因）。

### ⚠️ 并发编辑踩坑（已修复并留档）

`enterPickMode()` 的定义在本轮开始时**已被另一会话的编辑删掉，只剩 12 处调用** → 点「＋」/拆分/合并时
`ReferenceError: enterPickMode is not defined`，浮框不收起、pickbar 不出现。已补回函数（并加注释）。
教训：`manual-canvas/` 目录是 untracked 且多会话可写，合并时先 `grep` 一遍所有 `enterPickMode(` / 关键 helper 的调用-定义是否成对。
### 2026-11-01 第四轮：浮框「显示不全」与位置语义（用户反馈 2 条）

**A. 长内容显示不全（问题清单/参数很多时）**
- 根因：`.ci` 整块 `overflow-y:auto`，问题清单长时把「草稿保存条 / 规则检查按钮」滚出视野；且高度上限按父容器算、不跟当前 y 联动，y 偏低时底部会被画布下沿裁掉。
- 修法：
  1. 结构改成 `header(固定) + .ci-body(滚动) + 草稿条/按钮(固定)`，`.ci` 高度上限由 `inspectorAnchor` 按画布高度算出（`--ci-max-height`，≤720px），并把 y 夹到 `画布高 - 面板高 - 8`；
  2. 问题文本 `overflow-wrap:anywhere`，长字段名/错误码不再横向溢出；
  3. 实测（注入 20 条超长问题）：面板 720px、bottom 951 < 画布底 959，草稿条与底部按钮始终可见，`.ci-body` 可滚动（1941/563），滚到底可到 563→1941，无横向溢出。

**B. 属性弹框位置**
- 用户反馈"属性弹框位置不太对，和关系弹框是不是有区别"。上一轮为避开"点不动"把两种浮框都停到对象卡右侧，压住了关联对象列（关系卡所在区），语义也反了（原型约定：点属性浮框往左开）。
- 现在按类型区分：
  - **属性浮框** → 贴在对象卡**左侧**（右边缘停在对象卡前，不挡属性行 / 输出属性 chip）；
  - **字段浮框** → 贴在对象卡**右侧**（不挡属性行，方便点 chip / 另一条属性）；
  - 关联对象卡本身是画布内的只读卡片（tooltip 在左），不是浮框。
- 副作用与补位：属性浮框在左侧会盖住源表卡（几何上左侧空隙只有约 160px，浮框 318px 必然压到一侧）。为此把属性浮框里的「来源字段」行做成可点入口——点一下直接打开该源字段的浮框（改映射方式/插处理节点），不需要先关浮框再找字段。
### 2026-11-01 第五轮：术语统一 + 「把表映射为本体对象」做成一个动作（用户反馈）

用户原话：*"什么整表、什么接入，都让人看不懂，请优化措辞，以及评估这两个功能的合理性。我想要的其实就是可以把数据源的某个表直接映射为对象，就是原来数据源页面表的右键「整体映射为本体对象」。"*

**术语对照（旧 → 新）**

| 旧 | 新 | 位置 |
|---|---|---|
| 接入 | 映射整表 / 映射为本体对象 / 映射 | 表卡主按钮、左栏表行 hover、提示文案 |
| 整表 | 已移除右树的「映射本表」（2026-11-24） | 从来源表发起映射 |
| 只接入已有同名属性 | 只映射同名属性（不新建属性） | 表卡小箭头菜单（**高级选项**，对象无属性时禁用） |
| 接入并新建缺失属性 | 整表映射（缺的属性自动新建） | 表卡小箭头菜单（默认主按钮已覆盖） |

**行为归并**

- 主按钮只有一个动作：**把当前数据表整表映射到当前对象**。
  - 还没有对应对象 → 文案变「映射为本体对象」，一次确认（说明会按表名新建对象、映射 N 个字段、缺的属性自动新建），确认后**自动建对象 + 整表映射**，不再二次弹「要不要新建属性」；
  - 已有对象 → 文案「映射整表」，只有真的会新建属性时才弹一次确认。
- 「只映射同名属性」保留为小箭头里的高级选项：它只是"对象已经建好、只补增量映射"的场景；对象还没有属性时禁用（那时选它必然 0 条结果，纯噪音）。

**功能合理性评估（结论）**

- 两个范围本身都合理：`只映射同名`=增量补接（AI/人工已建好对象时用）；`整表并新建`=首次建模整体映射（等价数据源页右键「整体映射为本体对象」）。
- 不合理的是**把它们做成并列入口、用内部术语让用户先理解差异**：新表第一次建模根本不会选"只映射同名"。归并后：默认动作 = 用户想要的那个；高级选项才暴露范围差异。
- 实测（626）：无对象表 `slcl_component` 点「映射为本体对象」→ 1 个确认 → 自动建对象 + 15 字段映射（dirty 30，objects 10→11），无二次弹窗；已有对象 `slcl_cable` 点「映射整表」→ 1 个确认 → 13 字段映射；小箭头菜单文案已换成新术语。

## 两种视图：投影 / 血缘（2026-11-02 立，2026-11-25 改名）

中间顶部一个模式条，**默认进投影**：

| 模式 | 看什么 |
|---|---|
| 投影（默认） | 2.5D 双层面板：上层本体对象、下层数据源表，层间连线＝映射；拖拽旋转 / Shift 平移 / 滚轮缩放 |
| 血缘（原名「按表」） | 逐表接线：表卡｜处理节点｜对象卡（对象卡本身就是这张表对应的本体）。用户 2026-11-25 要求把 TAB 上的「按表」改成「血缘」——它读起来就是字段到属性的血缘链路，「按表」三个字说明不了这件事 |

- **没有单独的对象 TAB**：血缘视图里「以 本体对象为主体」就是对象视图（`mappingFocus='object'`，一个对象 + 全部供数表），单独再做一页是重复的（用户 2026-11-02 拍板砍掉）。
- 下钻：双击表 → 血缘并选中它；双击对象 → 血缘 + 对象为主体。**点左/右树里任何表、对象、字段也一律进血缘**（2026-11-25，见文末「点树即进血缘」一节）。
- **对象层布局＝关系图谱画布当前的语义布局**（`relationLayoutMode="semantic"`）：
  直接调 `@/utils/semanticRelationGraphLayout` 的 `buildSemanticInitialPositions`——每个域一个核心对象、
  其余按内部关系跳数分环（一级环 130 / 环间距 94 / 弧长 92），域间按 prominence 排布再按跨域边整体旋转。
  **不是 dagre**：dagre 是旧画布留下的旁路，现在只有 `applyDagreRelationLayout` 还用，默认路径早已切到 semantic。
  孤立对象拿不到坐标时在本组件兜底沿环均分。
  表层没有关系元数据，仍按业务域网格排；两层底板分开算（`plateTab / plateObj`）。
- 投影是**真 2.5D**：`rawProj` 透视投影（yaw/pitch/D），两张平行层面（上层对象、下层表）；域块尺寸按节点数算（`STEP=112`），底板跟着内容走，`fitView()` 只框节点不框固定底板——否则几十张表会缩成一撮。
- 边的口径用 **已保存的映射事实** `attributeSources`（className::attr → sources[].tableName），不从草稿 rules 反推；`table.key` 本身含 `::`，拼复合键要用别的分隔符（踩过：用 `::` 会让 split 截断，边全丢）。

## 画布不是「一表一对象」

## 2026-11-02 第四版：投影改成「左 2D · 右 2.5D」双窗（取代单画布的双层叠加）

用户画了草图：**左边是展平的普通 2D 图谱，右边是竖着压扁的 2.5D 梯形**，拖拽从左到右。清单模式（表清单/对象清单）被明确否掉。

- 布局：`panes.left`（占 `SPLIT=0.68`）+ `panes.right`；左窗正交（1 单位＝1 像素，只缩放平移），右窗 `ISO_SQUASH=0.3` + `ISO_PITCH=36°` + `ISO_D=1400` 透视，形成竖梯形。
- 哪层在左：`focus`（默认 `tab`），左下角 `⇄` 切换；切换后两个窗各自重新拟合（`fitView` 分左右两段算）。
- 层间映射线横跨两窗（贝塞尔，0.9px + 浅辉光）；层内关系在各窗内画虚线。跨窗只出现映射线，关系线不跨窗。
- 对象层平面坐标仍用关系图谱的语义布局（`buildSemanticInitialPositions`）+ 最小间距分离；表层按域网格。
- 交互：滚轮缩放 / 拖拽平移按鼠标所在窗生效；双击下钻、右键菜单不变。

## 2026-11-02 第五版：默认双层 2.5D（本体在下）+ 展平是可选状态 + 全息投射动效

用户澄清：左右分屏**不是默认态**，是「选中某层 → 展平」后的状态；且 **本体默认在下层**（本体是数据源在业务世界的投影），
线要有"雨点"式的全息投影动效。

- 默认：两层 2.5D 叠着，**数据源层 y=+PH（上）、本体层 y=-PH（下）**；底板按各自内容包围盒算（`buildPlates`），不再写死尺寸。
- 展平是状态：面板每层一行（透明度滑杆 + `展平` 按钮），`flattened = '' | 'tab' | 'obj'`。
  展平后：**数据源恒在左、本体恒在右**；被展平的那层走正交平面（`flatPoint`），另一层走梯形（`trapPoint`，`ISO_SQUASH=0.3 / ISO_PITCH=36°`）。
  相机/拖动/缩放按「这一边放的是不是展平层」选相机（`camForPane`），**不要按左右写死**——本体展平时左窗放的是梯形，写死会把两边投错。
- 选择模型：`sel = { scope: 'layer'|'domain'|'source'|'node' }`；透明度 = 层透明度 ×（未选中时 × `dimAlpha`）。
  单击空白 = 选层，单击域框 = 选业务域，单击数据源 chip = 选数据源，单击节点 = 选节点；面板可清除。
- 动效：映射线 0.7px + 沿线流动光点（每个边 2~4 个点，相位错开），每帧重绘（几十个节点，代价可控）。

## 2026-11-03 第七版：域框贴层倾斜 + 层可选中 + 层透明度指"层底"

用户三点：① 域框没有跟着层倾斜（画成了屏幕矩形）；② 层选不中；③ 透明度说的"是层本身的底"，不是内容。

- **域框**：改成在世界平面上取包围盒的四个角，再用 `projectOnPlane(layer, x, z)` 投影 → 四边形跟着层倾斜；
  命中用 `pointInPoly`。之前是 `screenOf` 的屏幕包围盒（轴对齐矩形），看起来是浮在层上的方框。
- **选层**：层标题做成可点 chip（`layerChips`），点 chip → 选层；点底板空白 → 选层；面板层名也能选。
  顺序：chip → 域 → 底板 → 清空。之所以要做 chip：一个域铺满整层时，底板被域框盖住，点不到。
- **层透明度语义改了**：`layerAlpha` 只控制**底板**的透明度（默认 0.72 / 0.66），内容默认全亮；
  选中某层 → 该层底色 +0.28 并加粗边框，其它层按 `dimAlpha` 压暗。`alphaOf()` 不再乘层透明度。
- 坑：`projectOnPlane` 里别把局部变量命名成 `cam`（外层有同名 cam，会 TDZ 报 `Cannot access 'cam' before initialization`）。

## 2026-11-03 第八版：两页真分区 + 点表展开字段 + 拖单个字段到对象

用户四条：① 两块看板「形成了交集，中间没有操作空间」；② 点一张表要能放大、把字段全部列出来；
③ 拖其中某几个字段到右侧完成映射；④ 要"两个全息看板自由放大、局部/全局"的科幻交互。

**分区（先解决交集）**
- 展平时每页是**固定的梯形**（`paneQuad`：贴接缝那侧满高、外侧 0.68 高），内容按**页内归一化坐标**铺进去；
  两页等宽、中间留 **72px 通道**（`computePanes` 里的 `gap`）。以前两页各自按内容包围盒取景，天然会互相压过去。
- **每页按自己的梯形 quad 裁剪**（`clipToPane` + `drawLayerContent(layer)`）：放大某张表时，邻居不会溢到对面那一页。
  映射线也按页裁（两页各画一遍，中间通道留空）——不裁的话缩放后线会横穿整个画布。
- 命中也要跟着裁：`pick` / `pickLayerNode` 里对 `pointInPoly(p, panePoly(layer))` 不成立的节点直接跳过，
  否则点在空白处会选中"已经溢出到页外"的节点。
- 表层布局从"一字排开的长条"改成**域块网格**（`layoutTables` 按目标长宽比 1.1 试每种列数取最接近的）：
  长条铺到竖页面上会被竖向拉伸得很厉害。随之把层间距 `PH` 从 210 提到 350，双层视图里上下两板才分得开。
- 域框在展平态改用**页内像素口径**的 padding（`24 / box.w`、`30 / box.h`）。世界单位的 padding 会被归一化拉伸，
  域框会变成通天的竖带——那是最早那版"域框像长条"的根因。

**点表 → 字段卡 → 拖字段**
- 单击表 = 展开（再点一次收起），`emit('expand', { tableKey })`；父级把它落成 `projectionExpandedKey`，
  并按需算 `projectionFields`（状态用同一个 `fieldStatus`，映射目标读已保存映射）。
  **字段明细不进 `projectionModel`**：100 张表 × 20 字段放进投影模型，每次保存都要重算两千多条。
- 卡片是 **DOM 浮层**（`.mcv-fcard`），不是画布画的：滚动、hover、文字清晰度都省事。位置让开左上控制面板（`panelRef.offsetHeight`）。
- 取景只做"轻放大 + 不挪位"（`focusExpanded`）：k=1.15，把表推到卡片右侧即可。
  最初写的是"把表顶到页面某个位置"，表在页面左端时其余表会被整片推出页外——整页看起来空了。
- 同层其它表在展开时压暗到 0.52（`alphaOf`），域框 0.72：让视线落在这一张表上，比几何放大更有效。
- 拖字段走 `pointerdown`（不用 HTML5 drag，画布上拿不到 drop 坐标）：`link.fromField` + `link.fromX/fromY`，
  目标用 `pickLayerNode(point, 'obj')`；落在对象上 → `emit('map-field', { fieldKey, className })`。
- 父级 `onProjectionMapField`：**有同名/同别名属性就直接映射，没有就新建属性再接**（`createAttributeForClass`，
  由 `createAttributeForField` 抽出来的，两者共用同一套命名与类型口径）。之后 `closeInspector()`——投影不挂浮框，
  映射完浮框会悬在投影图上。
- 相机只 **首次** `fitView`：保存/映射后 `projectionModel` 会重建，如果每次都 fit，正在放大的表会被打回全景。

**顺手修的两个老坑**
- `pointInPoly` **之前根本没有定义**：`pick` / `hitPlate` / `hitDomain` 一调就 `ReferenceError`，
  表现是「悬停没提示、点什么都不中」。已在 `quad()` 旁边补上（射线法）。
- 边复合键的 `\u0001` 是**裸控制符**写在源码里的（eslint 报 `control-character-in-input-stream`），
  已改成 `const EDGE_SEP = '\u0001'` 转义常量。

**本地取点脚本**（`.codex-tmp/`，不进提交）：`proj-shot.mjs`（四态截图）、`proj-fields.mjs`（展开→拖字段→落映射全流程）、
`proj-dual.mjs`（双层模式展开）、`proj-crud.mjs`（六种右键目标）、`proj-object-crud.mjs`（建对象→删除闭环）、
`proj-domain-edit.mjs` / `proj-attach.mjs`（编辑域、接入数据源弹框）。组件在 `import.meta.env.DEV` 下挂
`window.__projCanvas`（`nodes()/layout()/state()/relations()/frames()`）供脚本取点，生产构建整段会被摇掉。

## 2026-11-03 第九版：投影里也能"搭骨架"——对象 / 关系 / 业务域 / 数据源 的增删改

用户原话：「投影画布里面还要可以新增对象、新增关系、新增业务域……甚至接入数据源、删除数据源、删除对象，
总之所有的增删改查，类似按表那个视图的功能，同样要复用」。

**分工：画布只认"点到了什么"，业务全在父级复用既有实现。**
- `ProjectionCanvas` 新增 `commands` prop：`[{ id, label, kinds: ['blank'|'table'|'object'|'domain'|'relation'|'source'], danger }]`。
  画布按右键命中的目标类型过滤出菜单项，点中只 `emit('command', { id, target })`；
  `target` 带全身份（`tableKey / className / domainKey / from,to / datasourceId / label`）。**画布不碰任何接口。**
- 父级 `ManualCanvasPage` 里一张 `projectionCommands` 表 + 一个 `onProjectionCommand` switch，
  每一项都落到已有实现上（下表）。要加命令＝加一行 + 一个 case，不用改画布。

| 右键目标 | 命令 | 复用的既有实现 |
|---|---|---|
| 空白 | 新建对象 / 新建关系 / 新建业务域 / 接入数据源 | `ObjectModal` / `RelationModal` / `DomainModal` / `WorkbenchDatasourceModal` |
| 表 | 进入按表、展开字段、居中、按此表新建对象并接入、建模范围 | `drillFromProjection` / `focusExpanded` / `onProjectionCreate` / `WorkbenchModelingScopeQuickEdit` |
| 对象 | 在按表查看、居中、新建关系（以此为源）、对象设置、**删除对象** | `openObjectSettingsOf` / `api.ontology.deleteClass` + `confirmOntologyDelete` |
| 业务域 | 在域里新建对象、编辑域、**删除域** | `api.ontology.updateDomain / deleteDomain` + 同一个确认框 |
| 关系线 | 编辑关系、**删除关系** | `RelationModal` 预填 + `api.ontology.updateRelation / deleteRelation` |
| 数据源 chip | 数据源建模范围、**删除数据源** | `openScopeForSource` / `dataAccessStore.deleteDataSource` + `confirmImpactDelete` |

**几个必须知道的细节**
- **右键命中顺序**：节点 → 关系线（线段距离 8px）→ 业务域框 → 空白。关系线也能点中，否则"编辑/删除关系"没有入口。
- **关系必须带 key**：`projectionModel.relations` 里补了 `key: rel.key`（`relationship_key`），
  没有它就只能按 from/to 猜，编辑/删除都落不了地。
- **空业务域要画出来**：以前域框只从"有节点的域"生成，新建的业务域在画布上等于不存在（既看不见也删不掉）。
  现在 `buildDomainFrames` 末尾给"没有成员的域"补一个虚线框（标签写「空域」），放在本体层底板下沿。
- **对象弹框两种态**：`objectSettingsEditing` 控制 `is-editing`；新建走 `createClass`、编辑走 `updateClass`。
  两条路径的名字校验都对齐 `ObjectModal` 里那条 `^[A-Za-z][A-Za-z0-9]{0,63}$`——**别自己另立一套**
  （后端会把 `projTmpObject` 落成 `proj_tmp_object`，别名保留原样，所以按别名找对象、按 class_name 调接口）。
- 数据源 chip 是 DOM 不是画布：右键事件要先 `hostRef.getBoundingClientRect()` 换算到画布坐标，
  模板里必须写 `$event`（写 `event` 是 undefined，会报 `Cannot read properties of undefined (reading 'clientX')`）。
- 「接入数据源」直接复用 `WorkbenchDatasourceModal` + `dataAccessStore.createDataSource` + `recognizeConnectionStructure`，
  没有另写一套表单；工作台那边的"建完跳右栏"等联动不跟过来（画布上只需要数据源出现在清单里）。

**这一版的验证口径**：建域→画布出现空域框→右键删除（13→12 个域框）；建对象→节点 44→45→右键删除→44；
关系/域的编辑弹框能带出真实数据（源对象、目标对象、英文名、基数、域名称都在）；删除确认框逐条列影响（复用同一套文案）。
`删除数据源` / `接入数据源` 只验证到弹框与菜单，没有在真实项目里建/删数据源。

## 2026-11-03 第十版：拖拽带意图（换域 / 域里新建对象）+ 整表忽略 + 大项目底板退成轮廓

上一版把"增删改"做成了右键命令；这一版把**拖动**也变成有意图的动作，并补掉两处压在清单上的欠账。

**拖拽落点三类，按"节点 → 域框 → 空白"的顺序判**
| 拖什么 | 落在哪 | 结果 | 复用的实现 |
|---|---|---|---|
| 表 | 对象节点 | 整表映射到该对象 | `onProjectionMap` → `mapWholeTableTo` |
| 表 | **业务域框** | 在这个域里按表新建对象并整表接入（先弹确认） | `createObjectForTable` + `runWholeTable`，目标域走 `createTargetDomainKey` |
| 表 | 空白（本体侧） | 新建对象并接入（旧行为） | `onProjectionCreate` |
| 对象 | **业务域框** | 换域 | `assignObjectDomain` → `buildClassUpdatePayloadOf` + `updateClass` |
| 对象 | 空白 | 新建业务域，建完自动挂进去 | `openCreateDomain` + `pendingDomainObject` |

- 落点判定：`pickOpposite`（对面层节点，34px）→ `hitObjectDomain`（本体层真实域框，合成域 `__*` 不算）→ 空白。
  拖动中把命中的域框整框高亮并标「→ 移到业务域 · X」/「→ 在「X」新建对象」，**先讲清会发生什么再松手**。
- **坐标要用多边形算，不能用 bbox 角点**：域框是斜面上的四边形，bbox 的角常常落在框外。
  自动化脚本取落点要用 `poly` 的重心，否则会"看着在框里、实际判成空白"（这一版踩过，结果把对象拖成了新建域）。
- `pickOpposite` 的优先级高于域框：域框里挤着对象时，落在对象上就是映射、落空处才是进域。
  这是有意的——映射是最常用的动作，不能因为域框盖住就点不中。

**整表忽略**：表菜单新增「整表字段标成忽略」，循环调左侧队列同一个 `markFieldIgnored`，
只改草稿、点保存才落库（`field_ignore` 规则），没有另写一套忽略逻辑。

**大项目底板**：一层的节点数 > 60 时，底板只画轮廓不填色（`layerNodeCount`）。
100 张表时整块灰底会把节点压住，也让"板子比内容重"；展平页同样退成 `rgba(255,255,255,.55)`。

**这一版的验证口径**：拖对象进另一个域框 → 接口回读 `domain` 确实变了（验证后自动还原）；
拖表进域框 → 弹出「在「报价与合同」里新建对象「商机阶段」并接入……7 个字段」；拖对象到空白 → 打开「创建域」弹框。

## 2026-11-03 第十一版：修「每层的方框位置不对」（域框与节点用了两套坐标）

用户："每一层上面的比如数据源的方框、业务域的方框的位置不对"。现象是**双层 2.5D 里所有域框都飘到画布右半边、
互相叠在一起，跟节点完全不沾边**；展平态却是好的。

**根因**：`projectOnPlane(layer, x, z)` 的语义是"层平面上一点投到屏幕"，但它在第八版被改成了**展平页口径**
（`pageUV` + `pageToScreen`，用 `panes`/`flatCam`/`isoCam`）。而双层模式下节点走的是 `dualPoint`（`rawIso` + `cam` 透视）。
两套坐标系一起用，框自然画在"展平页"该在的位置上——也就是画布右半边。

**修法**：让 `projectOnPlane` 自己分模式（它本来就该是"层平面 → 屏幕"的唯一入口）：

```js
function projectOnPlane(layer, x, z) {
  if (flattened.value) {               // 展平：页内归一化 + 梯形双线性
    const { u, v } = pageUV(layer, x, z)
    return pageToScreen(layer, u, v)
  }
  const r = rawIso([x, layer === 'tab' ? PH : -PH, z])   // 双层：与节点同一套透视
  return { x: W / 2 + cam.px + r.x * cam.k, y: H / 2 + cam.py + r.y * cam.k, f: r.f }
}
```

**教训（写进这里的规矩）**：画布上凡是"世界坐标 → 屏幕"的地方，只能有一个入口函数，并且它必须**按模式分支**。
多写一个 `projectOnPlane`、`screenOf`、`pageToScreen` 各自算一套，迟早会出现"同一条数据两种位置"。
当时的疏漏是：第八版改展平排版只验证了展平态，没回头看双层态的框。

**怎么验的**（`proj-align.mjs`）：拿 `frames()` 和 `nodes()` 做数值体检——每个域框算两个重心
（框的多边形中心 / 它成员节点的屏幕中心），差值 ≤ 24px 且成员全在框内才算过。修前双层态全飘，修后：
两层各 8 个域框，`在框内 N/N` 全部命中，重心偏差最大 21px（展平态同样通过）。

## 2026-11-03 第十二版：表层按**数据源**分组，本体层按**业务域**（两层不再互为镜像）

用户问"表现在是按什么分的组"，确认旧口径是**借对象的业务域**（一张表归到"它供数最多的那个域"）。
问题是两层长得一模一样，表层等于本体层的复刻，"从数据源投射成本体"在图上读不出来。

**新口径**
- 表层：一个数据源一个框，框内按「这张表主要给哪个域供数」聚成几簇（**簇只写标签、不画框**）。
- 本体层：不变，业务域框。

**为什么簇只写标签不画框**：一个数据源里再套六七个虚线小框，框会盖过表、也让人以为它们和"数据源框"同级。
现在表层只有一个主框（数据源），簇用"色点 + 域名的 9.5px 小字"标在表簇上沿——"这批表归哪个域"照样读得出来。
新增 `clusterKey / clusterLabel / clusterColor`（`projectionModel`），排布按 `${ds}|${cluster}` 分块（`layoutTables`）。

**连带改掉的四处**
1. **空域过滤 `ds:`**：数据源分组也进了 `model.domains`，没过滤时本体层会冒出一个叫数据源名字的「空域」框。
2. **表层大框不参与右键**：它铺满整页，让它吃掉右键等于"在表层永远点不出新建对象/新建域"。
   数据源的动作（建模范围 / 删除）走左上角同名同色的 chip。点它＝聚焦该数据源（其余按未选中透明度退后）。
3. **关系线命中 8px → 3.5px，且只有对象层关系可点**：域框中心经常被连线穿过，8px 时"点域框空白"大半会变成"点关系"
   （实测 9 个采样点里 4 个被偷）。表之间的线本来是"两端对象的主表"近似出来的，不可编辑，不参与命中。
   收紧后同样 9 点：5 个域框、3 条真关系、1 个对象——关系的入口还在，域框不再被抢。
4. **框标签避开左上角面板**：面板是 DOM 覆盖层，标签落进去就被挡；现在检测相交后往下让。
   单数据源时干脆不写框名（页标题 + chip 已经说明），长数据源名会把框边挡花。

**已知边界**：这两个本地项目（267 / 590）都只有 1 个数据源，所以表层是"一个大框 + 若干域簇"；
多数据源的项目才会出现多个框。这也是为什么保留簇标签——单源时它是表层唯一的结构信息。

## 2026-11-03 第十三版：展平页的角度可调（页角度 = 外侧/内侧高度比 + 向内/向外）

用户问"能否手动调整展平状态下层的角度，自由度是否更高"。回答：**能调，但做成参数而不是拖页角**。

- 面板在展平时多一行「页角度」：滑杆 25%–100%（外侧边高度 ÷ 内侧边高度，默认 68%＝原来的固定梯形）+
  一个「向外 / 向内」开关。100% = 两页变回矩形（最好读），35% = 强透视（最像"立起来的两页"）。
- `PAGE_VIEW_KEY = 'manual-canvas-page-view'` 存 localStorage，下次展开还是上次的角度（`loadPageView` 带范围钳制）。
- 实现在 `paneQuad`：把原来的 `halfOuter = span * 0.34` 换成
  `innerHalf / outerHalf = span/2 或 span*tilt/2`（`dir` 决定哪边是满高），
  投影、命中、裁剪、字段卡定位全部走 `paneQuad`，所以一处改完处处跟着变。

**为什么不给"自由拖页角"**（这是本节最该记住的判断）
1. 页里全是节点，拖角必然和"拖节点做映射"抢手势——这是这张画布唯一的核心交互；
2. 两页是镜像关系，各自自由旋转很快就会撞在一起、或者转出可视区（`clipToPane` 一裁就只剩一块白）；
3. 真正想调的其实只有两件事：**斜多少**（tilt）、**往里还是往外**（dir）。两个参数覆盖了绝大部分诉求，
   而且永远保持"两页分离 + 内容在页内"这两个硬约束。

**代价（实测看到的）**：tilt 调到 35% 这种强透视时，靠近外侧边的节点标签会被页边裁掉一截（`clipToPane` 的必然结果）。
需要看全的话把 tilt 往回拉，或者直接滚轮放大那一页。

## 2026-11-04 第十四版：层间距改成跟板子大小走 + 一次把组件改坏又还原的事故

### 1. 层间距（用户："双层之间的高度好像有点太高了"）

`PH` 原来写死 350（世界单位）。6 张表的小项目，板子本身才 ~460 深，两层离得比板子还远，
中间空一大片、层的标题 chip 孤零零飘在真空里。

改成 `layerGap = clamp(170, 350, 板深 × 0.5)`（`updateLayerGap`，`buildPlates` 末尾调用）：
- 小项目（西游记 6 表）：350 → **231**，两层收紧、构图居中，chip 正好落在下层上沿；
- 267（22 表）：板深 1286 → 仍取上限 **350**，和原来一致；
- 100 表项目同理维持 350。

底板 padding 也顺手跟着内容走（`max(112, min(150, spanX × 0.34))`），小项目不再像"空盘子"；
下限压在域框 padding（96/78）之上，否则域框会顶出底板。

**试过但撤掉的方案**：按"两块底板投影到屏幕上不重叠"扫最小间距。它会把 267 从 350 顶到 460
（因为本体层的 z 跨度比表层大 1000+，投影后往上顶），用户没抱怨过大项目的间距，不该替它改，所以回到纯比例公式。

### 2. 事故：一次块替换删掉了组件中段约 600 行

改 padding 时我用 python 做 `s[:start] + new + s[end:]` 的**索引拼接**，两个锚点取错位，
把 `layoutObjects / screenOf / pageUV / pageToScreen / computePanes / fitView / rebuild /
buildDomainFrames / drawDomainFrames / drawSplitPanes / drawDualPlates / drawRelations /
drawProjections / hitPlate / hitDomain / pickOpposite / toggleFlat / setAlpha / setDim /
selectLayer / selectSource` 等一整套几何与绘制函数连根删掉，页面直接白屏（`rebuild is not defined`）。

**怎么还原的（两条路，都跑通了）**
1. 先不知道它有 git 版本，从 `dist/assets/ManualCanvasPage-*.js`（上一次 `vite build` 的产物）里
   按压缩名反查逐个函数重写（`Fe`=world、`ze`=domainFrames、`_n`=layerGap、`he`=layerOf、
   `Pn`=inSelection、`Qt`=alphaOf、`Ca`=framePolyOf、`Ma`=layerNodeCount…），
   四态截图与生产产物像素对比差 0.03%/0.21%/0.23%——还原是准的，但**结构被我合并过**（`dualPoint`、
   `pagePoint` 被我并进 `screenOf`），不如原版干净。
2. 随后发现文件其实已在 HEAD 里（`??` 是之前缓存的旧状态），于是
   `git checkout HEAD -- ProjectionCanvas.vue` 拿回真正原版，再重新贴那三处改动（`PH→layerGap`、
   自适应 padding、`updateLayerGap`）。最终 diff 是干净的 31 增 11 删。

**教训（写进规矩）**
1. 改大段代码**不许用索引拼接**，一律用带上下文的 `Edit`（`old_string` 必须唯一且带足够上下文）；
2. 改完立刻加载页面跑一次——这次是先改完继续往下做，等发现时已经隔了两步；
3. 判断"文件有没有版本"要**以 `git show HEAD:<path>` 为准**，别只信 `git status` 里的 `??`；
4. 未提交的新组件，动结构前先复制到 `tmp/` 备份。

## 2026-11-04 第十五版：节点名称默认常显

用户："不要自动隐藏每一层上的表或者对象的名称，让他们始终显示。"

原来 `drawNode` 里有一道 `showLabel = isHover || isActive || scale > 0.7`，再加 `labelAlpha > 0.3`：
缩远（22 表在默认取景下 scale 就掉到 0.7 以下）或节点被压暗（选中别的域/层时 alpha 0.3）名字就整片消失。

**改法**
- `labelMode`（`manual-canvas-label-mode`，默认 `always`）：`always` = 一律画名字，`auto` = 旧行为。
  面板「非聚焦」下面加一行「名称 · 常显/自动」，大项目嫌挤可以切回去，选择记在 localStorage。
- 两个**保可读的补偿**（不是隐藏）：字号随缩放收到 8–11px；缩得越小截得越短（10→6→4 字，带省略号）；
  文字先 `strokeText` 一圈白描边再填，压在虚线/节点上也能读。
- 被压暗的节点，名称透明度保底 0.5，不会跟着节点一起淡到看不见。

**代价（要说在前面）**：100 张表那种密度，默认取景下 100 个名字会互相压住，读起来是噪点——
这是"始终显示"的必然结果，不是 bug。真要看清单张表的名字，滚轮放大一档就行；或者切到「自动」。






### 2026-11-04 投影面板「名称」行显示不全（用户反馈）

**现象**：投影视图左上控制面板里，`名称 | 每层的表/对象… | 常` —— 说明文字被截断，右侧开关只露出一个「常」字，行尾还空一截。

**根因**：`.mcv-proj-layerrow` 是 4 列网格 `52px 1fr 30px 42px`（名称 / 滑杆 / 百分比 / 展平按钮）；
后加的「名称」行只有 3 个子元素（名称 / 说明 / 开关），CSS Grid 自动排布把开关塞进了**第 3 列（30px，本来是百分比列）**，开关被裁成「常」；第 4 列（42px）空着，说明文字只能挤在 1fr 里被 ellipsis 截断。

**修法**：
- 该行改用独立类 `.mcv-proj-layerrow.is-labelmode`，3 列网格 `52px minmax(0,1fr) 58px`（开关固定 58px 完整可见）；
- `.mcv-proj-labelhint { min-width: 0 }` 允许说明列正常压缩省略；
- 说明文案从「每层的表/对象名始终显示 / 缩得太小或悬停时才显示」收短为「表·对象名」，完整解释移入 `title`（悬停可见）；
- `.mcv-proj-flat { white-space: nowrap }`，按钮文字不再折行/被裁。

**验证**（Playwright 实测，项目 268）：
- 修复前：说明 72px 且 `scrollWidth > clientWidth`（截断），开关 30px 被裁；
- 修复后：说明 92px 不截断，开关 58px 完整显示「常显 / 自动」两种状态；整行 `scrollWidth === clientWidth === 214`，无横向溢出；
- 展平后（多出「页角度」行）5 行全部无横向溢出；268 / 626 / 61 三个项目投影视图均正常，console error 0。

## 2026-11-25：点树即进血缘 + 「按表」改名 + 冲突不许被悬停藏掉 + 字号统一

用户三条反馈：① 左/右树点表、对象、字段必须切到逐表视图，不能停在投影；② TAB 上的「按表」改成「血缘」；③ 悬停时冲突被藏起来了，而冲突在哪是关键信息；④ 整页字号不协调。

### 点树即进血缘（`enterCanvasMode`）

四个入口各接一次，**都不塞进 `selectTable`**：

| 点哪儿 | 走哪个函数 | 结果 |
|---|---|---|
| 左树表行 | `openTableInCanvas` | 切血缘 + 选中这张表 + 主体回到「数据表」 |
| 左树字段行 | `focusQueueField` | 切血缘 + 切表 + 打开字段浮框（`measureNow()` 先量一次再定位） |
| 右树对象行 | `focusObject` | 切血缘 + 主体切「本体对象」（它的来源表会一起摆出来） |
| 右树属性行 | `focusTreeAttribute` | 切血缘 + 对象卡切到它所属对象 + 走 `onAttributeClick`（挑选态 / 快捷映射 / 打开浮框，和画布属性行同一套，不另写） |

**为什么不能塞进 `selectTable`**：投影里拖表映射（`onProjectionMap` / `onProjectionCreate`）也调 `selectTable`，写进去会把人从投影里踢出来。所以只让「树」的点击走 `enterCanvasMode()`。

- 右树点属性必须先切对象卡：浮框是按 `attrY[focusAttrKey]` 定位的，对象卡不对就会指到别的对象的同名行上。
- 从投影第一次切进来要补一次 `fitView()`：投影下画布是 `display:none`，`load()` 时 `clientWidth=0` 直接跳过取景，不补的话卡片停在默认平移位置、可能半截在画外。判据是 `canvasFitted`（`fitView` 成功才置 true），只补第一次，之后切来切去不打断用户已经调好的视图。
- 深链 `?table=&field=` 以前 `selectTable` + `openInspector`，在投影下会挂一个悬在投影图上的浮框；现在走 `openTableInCanvas` + `focusQueueField`，和点树同一条路。

### 「按表」→「血缘」

只改 `MODE_META.table.label` 与提示语（`逐表查看字段 → 处理节点 → 本体属性的完整链路`），视图键仍是 `'table'`，不动任何逻辑。顺手把文案里的「在按表视图里保存」等表述改成「血缘视图」；`ProjectionCanvas.vue` 里四处用户可见的「双击进入按表 / 进入按表建模 / 在按表里查看该对象」也跟着改（只改文案，`builtin.drill` 事件名不动）。

### 冲突：悬停不许把它顶掉，还要说清在哪

原来 CSS 一条 `.mcv-queue-row:hover .mcv-queue-value { display: none }`，把行尾的「N 冲突」整格让给「映射」按钮——鼠标一上去，唯一的冲突信号就没了（用户截图点名）。

- 改成只让**非冲突**数字让位：`.mcv-queue-value:not(.is-cf)`。**有冲突的行干脆不出「映射」快捷**（`.has-conflict` 时 `.mcv-queue-action` 不显示）——表卡上还有「映射整表」，而左边这个只是快捷方式。这样冲突数字、建模范围 chip 都不用挪位置。
  - 试过让 scope chip 让位，**不能这么做**：它是可点元素，一悬停就被 `display:none` 等于永远点不到（改完立刻发现，已回退）。
- 「N 冲突」本身变成入口：点它 = 进血缘 + 选中这张表 + 只留冲突字段 + 打开第一个冲突字段的浮框（`focusTableConflict`），比在旁边再挤一个按钮有用。
- 「N 冲突」和字段/属性行的红点都挂 `mcv-conflict-tip` 气泡，内容是 `ruleIssues` 里的 **error 原文**（谁不能写进哪个属性、为什么），一条一行：`bit_flag（bit）不能直接写入「位标记」（text）`。
- 明细按需算：模板里 `v-if="status === 'cf'"` 先拦住，只有真冲突的行才建 tooltip、才算 `ruleIssues`；不为全库字段重算（409 是 8070 字段，全量扫会拖慢切表）。
- 气泡样式 `:global(.mcv-conflict-tip .ant-tooltip-inner){ max-width:340px; white-space:pre-line }`——antd 默认把 `\n` 折成一行。

### 字号：五档阶梯（写在 `<style>` 顶部）

```
15 页面标题 ｜ 14 栏目标题·分组头 ｜ 13 表/对象/字段/属性名·卡片标题·顶栏统计
12 副行（英文名·来源·说明）·指标·按钮 ｜ 11 chip·角标
```

实测出来的四处毛刺（都是「同档用了两个号」）：

| 现象 | 根因 | 修法 |
|---|---|---|
| 数据源名/域名比页面标题还重 | `<strong>` 在 `font-weight:600` 的父级里按 `bolder` 算成 **900** | `.mcv-qgroup-name / .mcv-domain-name` 显式 `600` |
| 字段行两行字一样大，读不出主次 | `.mcv-qfield-alias / .mcv-tattr-sub` 也是 13px | 副行降到 **12px**，主名保持 13px |
| 建模范围 chip 比表名还抢眼 | chip 用了 12px / 22px 行高 | 降到 **11px / 20px**（和 `.mcv-tag` 同档） |
| 顶栏「处理冲突」比周围统计大一头 | antd `a-button size="small"` 默认 14px | `.mcv-stats :deep(.ant-btn-sm)` 压到 12px/22px |

顺手：处理节点副行 12→11；顶栏统计加 `font-variant-numeric: tabular-nums`（数字跳动时不抖）；`.mcv-mode-hint` 加 `min-width:0`（1366 下让提示语省略而不是把「回投影」挤出去）。

### 验证

`npx vite --port 3102`（代理 `18182`）+ Playwright，项目 580（24 表 / 403 字段）：

- 模式条：`["投影","血缘"]`；点左树表 → 血缘；点右树对象 → 血缘 + `本体对象为主体`；点右树属性 → 血缘 + 浮框开在对象卡左侧（x=443，宽 318）。
- 冲突悬停：`.mcv-queue-value.is-cf` 仍可见，气泡文本 `bit_flag（bit）不能直接写入「位标记」（text）` / `tiny_text（tinytext）不能直接写入「短文本类型」（text）` 分两行。
- 字号实测：分组头 strong 600（原 900）、字段副行 12（原 13）、scope chip 11（原 12）、《表名 13/600、代码 12》。
- 1366 宽：模式条 `clientWidth === scrollWidth === 820`，无横向溢出；console error 0。
