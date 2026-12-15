---
name: feishu-requirement-ledger
description: |
  用飞书官方 CLI（lark-cli）把对话里的需求落库到多维表格「需求台账」，维护负责人、状态、进度、优先级、计划完成，并支持查询与汇总。
  触发场景：需求台账 / 需求池 / 需求列表 / 记录需求 / 记一条需求 / 新增需求 / 更新需求状态 / 改负责人 / 推进度 / 这个需求做完了 / 需求卡住了 / 查一下某条需求 / 谁手上有什么 / 需求周报 / 需求盘点；或用户贴出多维表格链接说「以后都记在这里」。
  依赖：lark-cli（首次使用会引导安装，使用本技能即视为同意安装官方 CLI）。不适用：写作飞书文档正文（用 lark-doc 类技能）、读群聊、发文件。
---

# 需求台账

用一张飞书多维表格做唯一事实来源（single source of truth）：需求是什么、谁负责、做到哪、什么状态。传输层交给**飞书官方 `lark-cli`**，凭证由 CLI 存在系统密钥链，本技能不碰 token。

## 铁律

1. **字段名不许改、不许加字段**。表结构见 `references/field-schema.md`。
2. **写库前先干跑**（`--dry-run`），把预览给用户，等确认再落库。用户明确说「记一下 / 记下 / 新增一条」时可直接写，写完给回执。
3. **进度和状态不猜**：用户没说进度保留原值；说「做完了」才置 100% / 已完成。
4. **不删记录、不改需求ID、不批量改状态**。撤销只能靠改字段，不能靠删了重建。
5. **凭证不进对话**：`app_secret` / token 一律不打印、不打包、不随技能分发；授权只走 `setup` 的设备码流程。
6. **写库串行**：同一张表不要并发写，飞书会返回 `1254291`；遇到就退避重试。
7. **默认应用身份**：`config.json` 的 `as` 为 `bot` 时，同事无需任何登录；此时写入人显示为应用，靠「操作人」字段追溯谁写的。
8. **写明操作人**：第一次用先问用户「你叫什么（张三 / 张三的AI）」，登记后每次写入自动带上；没登记不许写。
9. **写后不要立刻断言失败**：飞书表格更新是异步生效的，写完立刻 `get` 可能还是旧值（等 1–3 秒再读）；写入是否成功以 CLI 返回 `ok` 为准。
10. **每个任务前后都要动台账**：开工前登记需求（标题 / 模块 / 描述 / 优先级 / 负责人），收工后改状态、进度，并在「备注」写清改了什么、剩什么、动过哪些文件或提交。
11. **需求要拆成任务**：动手前把这一步拆成任务（类型必填：前端 / 后端 / 数据 / 算法模型 / 测试 / 部署运维 / 文档）并挂到需求上；收工先结任务，再按任务回报需求进度，不要直接手填需求百分比。

> 在本仓库里，技能随代码走：源码在 `scripts/feishu-requirement-ledger/`，`config.json`（表坐标）与 `dist/` 不入库，每台机器各自保留。

## 0. 引导：一条命令，其余自动

```bash
node scripts/feishu_ledger.js --action setup --json
```

它会按顺序自动完成，缺什么补什么：

| 步骤 | 自动行为 |
| --- | --- |
| 安装 CLI | 本机没有 `lark-cli` 就直接 `npm i -g @larksuite/cli` |
| 本机应用 | 本机没有应用配置时，自动发起「创建自己的应用」（浏览器点一次，不需要共享 secret）；已配置则跳过 |
| 用户授权 | 未登录时自动起设备码流程 → 出二维码 → 把 `verification_url` 与 `qr_path` 给用户**扫一次** |
| 自检 | 跑一遍 `doctor`，返回 12 项结果 |

**身份原则**：默认 `as: user`，每个人用自己的飞书身份登录、写入记录显示本人（`created_by` / `updated_by` 只读）。技能不打包、不传递任何 `app_secret`。

返回 `needs_authorization: true` 时，把 `verification_url` 原样发给用户、二维码图片一并展示；用户说扫完了就执行：

```bash
node scripts/feishu_ledger.js --action setup --continue --json
```

### 第一次用先登记「这是谁的 AI」

`setup` 返回 `needs_operator: true` 时，**问用户一句**：

> 你在需求台账里怎么显示？比如「张三的AI」——每次写入都会记在「操作人」字段，方便追溯是谁的人、哪个 AI 改的。

拿到名字后回填（只做一次）：

```bash
node scripts/feishu_ledger.js --action setup --operator "张三的AI"
```

- 传「张三」会自动补成「张三的AI」；传「张三的AI」原样保存。
- 保存位置：`config.json` 的 `operator`；每台机器各自一份，互不覆盖。
- 之后所有 `add` / `update` 自动把「操作人」写成这个名字；临时换人可用 `--operator "李四的AI"` 覆盖单次。
- 没登记就写库时，`doctor` 会一直报「登记操作人 ✗」，`setup` 也不会放行。

`--scope all` 会一次性申请全部范围（表格所有者机器上做一次即可，之后不再补授权）。

### 分发：包里不带任何凭据

```bash
node scripts/feishu_ledger.js --action package            # 生成 dist/feishu-requirement-ledger.zip
node scripts/feishu_ledger.js --action package --out D:\share\ledger.zip
```

包里只有代码、文档和 `config.json`（`base_token` / `table_id`，保证所有人指向同一张表）。**不含 app_secret**，也不含上一个人的 `operator`（会被清空）。

同事解压到自己的技能目录（如 `%USERPROFILE%\.agents\skills\feishu-requirement-ledger`），让 AI 跑 `setup`，会经历两次扫码：

1. **创建本机应用**——CLI 在他自己的租户/账号下建一个属于他的应用（不需要任何人共享密钥）
2. **登录授权**——扫自己的飞书，拿到 `user_access_token`，之后所有写入都显示他本人

然后登记操作人（`张三的AI`），`doctor` 通过即可用。

> 想让同事跳过第一次扫码：所有者把 `app_id` + `app_secret` 单独发给他，他跑 `setup --app-id X --app-secret Y`（不放进包，不随文件流转）。这就是 `--with-credentials` 打包的场景，默认不用。

### 批量把同事加成编辑者

```bash
node scripts/feishu_ledger.js --action grant --email zhangsan@corp.com,lisi@corp.com
```

需要所有者身份 + `docs:permission.member:create`（`setup --scope all` 可一次拿到）。拿不到权限时，也可直接把表格链接发给同事，让他在飞书里「申请权限」，你点通过。

## 1. 绑定表格（一次）

还没有多维表格时，让技能自己建一张（13 个字段按契约建好）：

```bash
node scripts/feishu_ledger.js --action create --name "产品需求台账"
```

已有表格时绑定它：

```bash
node scripts/feishu_ledger.js --action init --url "https://<租户>.feishu.cn/base/BascnXXXX?table=tblYYYY"
```

- 链接带 `?table=` 时直接绑那张表；不带就按表名找，找不到就按契约建一张「需求」表。
- 绑定结果写进技能目录的 `config.json`（只有 base_token / table_id / base_url / as，没有凭证）。
- 已经绑过、只想补字段：`--force`。
- 绑完把视图按模块分组（仓库规则要求）：`--action view --group-by 模块`。

## 2. 任务登记（开工 / 收工）

需求是「一件事」，任务是一条需求拆出来的「一步」。开工前先登记需求，再把这一步拆成任务；收工先结任务，再回报需求。

```bash
# 开工：登记需求
node scripts/feishu_ledger.js --action add \
  --title "把需求台账接进仓库规则" \
  --module "工程流程" --priority P2 --owner 待定 \
  --desc "现状 + 目标 + 完成标准" --dry-run --json

# 拆任务（每条任务挂一条需求）
node scripts/feishu_ledger.js --action task --op add --req R-20261210-0001 \
  --title "接口加域归属校验" --kind 后端 --status 进行中 --progress 40 \
  --owner 张三 --desc "改 A 接口并补拒绝路径测试" --change "packages/x/a.ts"

# 收工：先结任务，再改需求
node scripts/feishu_ledger.js --action task --op update --id T-20261210-0002 \
  --status 已完成 --progress 100 --note "已合入，见 commit abc123"
node scripts/feishu_ledger.js --action update --id R-20261210-0001 \
  --status 已完成 --progress 100 --note "改了 A/B/C，任务 T-...0002 完结"
```

- 需求状态先给「待排期」或「进行中」，不要一登记就写完成。
- 需求进度按任务算：全部任务完成才把需求拉到 100，别手填一个漂亮数字。
- 任务类型只能选：前端 / 后端 / 数据 / 算法模型 / 测试 / 部署运维 / 文档。
- 任务的「备注」写阻塞与依赖；收工写动了什么、验证过什么（含 commit）。
- 收工备注写三件事：动了什么、验证过什么、还剩什么。
- 同一件事只留一条需求；发现重复先 `update` 那条，不要再 `add`。

## 3. 任务表（首次一次性）

```bash
node scripts/feishu_ledger.js --action task-init            # 建表 + 双向关联 + 三个视图，写 config.json
node scripts/feishu_ledger.js --action task --op list       # 任务清单
node scripts/feishu_ledger.js --action task --op list --req R-20261210-0001
node scripts/feishu_ledger.js --action task --op report     # 需求×任务汇总、没派人的任务、没挂需求的任务
```

- 任务表默认名「任务」，字段契约见 `references/field-schema.md`；`task-init` 是幂等的，缺表建表、缺字段补字段、缺视图建视图。
- 「所属需求」是双向关联：任务表填了需求，需求表的「任务」列会自动出现这条任务；点该列即可看到这条需求下的所有任务。
- 三个视图：`任务总表`（按状态分组）、`按需求`（按所属需求分组，相当于展开需求看任务）、`看板`（按状态分栏）。
- 需求表仍按模块分组；`doctor` 会同时校验两张表、双向关联和模块分组。

## 4. 新增需求

```bash
node scripts/feishu_ledger.js --action add \
  --title "修复导出 CSV 中文乱码" \
  --desc "GBK 导出在 Excel 打开乱码；改 UTF-8 BOM 并补回归用例" \
  --owner 张三 --requester 李四 \
  --status 进行中 --progress 30% --priority P1 --due 2026-12-20 \
  --dry-run --json
```

流程：干跑 → 看 `preview` 和 `duplicate_candidates` → 用户确认 → 去掉 `--dry-run` → 回执：

```
新增 R-20261209-0008 ｜ 负责人：张三 ｜ 状态：进行中 ｜ 进度：30%
链接：https://.../base/Bascn...?table=tbl...&record=rec...
```

- `duplicate_candidates` 非空：先问「和 R-... 是同一件事吗？要不要改成更新它」，不要直接新增。
- 一次超过 10 条：先列清单让用户挑。
- 编号由飞书按「日期 + 递增序号」生成（`R-20261209-0001`），回执里的编号是写入后回读的。

## 5. 更新需求

```bash
node scripts/feishu_ledger.js --action update --id R-20261209-0003 \
  --status 已完成 --progress 100 --note "12/18 上线" --dry-run --json
```

预览形如 `状态：进行中 → 已完成`。确认后去掉 `--dry-run`。用户只说「推进到 60%」就只改进度。

## 6. 视图按模块分组

```bash
node scripts/feishu_ledger.js --action view --group-by 模块 --dry-run
node scripts/feishu_ledger.js --action view --group-by 模块          # 默认改第一个 grid 视图
node scripts/feishu_ledger.js --action view --view-id "表格" --clear # 清除分组
```

`doctor` 的「视图按模块分组」一项会检查这件事；分组只影响展示，不改数据。

## 7. 查询与汇报

```bash
node scripts/feishu_ledger.js --action list --owner 张三 --json
node scripts/feishu_ledger.js --action list --overdue --json
node scripts/feishu_ledger.js --action list --stale-days 7 --json
node scripts/feishu_ledger.js --action get --id R-20261209-0003 --json
node scripts/feishu_ledger.js --action report --stale-days 7
```

汇报时给 Markdown 表，先说结论（几条逾期、谁最堵、哪件事没动），别复述全部字段。

## 8. 多人多 AI 协作

| 场景 | 做法 |
| --- | --- |
| 一个团队共用一个台账 | 一张表格，成员各自 `lark-cli auth login`；表格里把成员加成协作者（`--as user` 走本人权限，**不需要**把应用加成协作者） |
| 无人值守 / 机器人身份 | 加 `--as bot`，此时才需要把应用加成「可编辑」协作者 |
| 写入可追溯 | `created_by` / `updated_by` 是系统只读字段，谁写的一目了然；不要在备注里手写「XX 改的」 |
| 并发写 | 串行执行；`1254291` 表示撞并发，退避 1–2 秒重试一次，仍失败就告诉用户 |
| 重复录入 | 走 `duplicate_candidates` 与 `--query` 先查重 |
| 编号相撞 | 已不适用：`需求ID` 是飞书自动编号（`R-` + 创建日期 + 4 位递增序号，如 `R-20261209-0001`），多人并发也不会撞号。老表若还是文本编号，按 field-schema.md 的「编号」一节换掉 |
| 新人加入 | 装 CLI → `config init`（绑定共享应用）→ `auth login` → `--action init --url` 绑同一张表 → `doctor` |

## 9. 判定规则（AI 侧口径，脚本只做兜底）

| 字段 | 规则 |
| --- | --- |
| 标题 | 动宾短语，去掉「帮我/麻烦/请」，不带日期和情绪词 |
| 需求ID | 飞书自动编号，不要手填、不要传 `--id`；新增后回执里的编号由脚本回读 |
| 描述 | 现状问题 + 期望结果 + 怎么算做完；一句话能说清就不凑字数 |
| 负责人 | 对话里明确指派的人；「我们/大家/后端组」→ 待定，组名写备注 |
| 状态 | 未排期未派人=待排期；有人在改=进行中；交付等确认=待验收；验收通过或上线=已完成；明确不做/挂起=已搁置 |
| 进度 | 用户给了照用；「刚开始」→5~10；「一半」→50；「联调完」→80；「做完了」→100 且状态=已完成；没提→保留原值 |
| 优先级 | 「急/今天/卡住别人/线上事故」→P0；「这周要」→P1；默认 P2；「有空再说」→P3 |
| 计划完成 | 用户给日期就用；「这周」→本周五；「下周」→下周五；没提→留空，别编 |
| 最近更新 | 脚本自动写当天，禁止手填 |
| 备注 | 阻塞点、依赖方、链接；没有就不写 |
| 任务类型 | 前端=页面/交互/样式；后端=接口/服务/权限校验；数据=取数/同步/迁移脚本；算法模型=提示词/模型调用/评测；测试=用例与验收；部署运维=镜像/编排/环境；文档=说明与 SOP |
| 任务粒度 | 一条任务一个能独立验收的改动；跨前后端就拆两条；预计超过一人日再往下拆一层 |

不确定的字段宁可留空（负责人写「待定」），也不要编造后写入。

## 10. 失败处理

| 现象 | 处理 |
| --- | --- |
| `not_configured` | 没配置应用：`lark-cli config init` 或 `config init --new` |
| `auth` / 401 | 登录过期：`lark-cli auth login --recommend`，再 `auth status` |
| 权限错误（forbidden / 91403 / 1254001） | 当前身份对表没权限：请表主把该成员加成协作者；或换 `--as bot`（需把应用加成协作者） |
| `1254291` | 并发写冲突：等 1–2 秒重试，别并行 |
| 字段名不存在 | 字段被改名：`init --url "<链接>" --force` 补缺失字段，或按 field-schema 改回 |
| 退出码 10 / high-risk-write | CLI 认为这是高风险写：把要改的内容告诉用户，拿到明确同意后按 CLI 提示追加确认参数重试 |
| 写入后内容不对 | `--action get --id R-xxxxxxxx-xxxx` 核对，用 `update` 改正 |
| 视图分组失败（field not supported） | 换一个 grid 视图再试：`--action view --view-id "<视图名>" --group-by 模块`；分栏/画册视图对分组字段有限制 |

## 11. 文件

- `scripts/feishu_ledger.js` — 台账 CLI（零依赖，Node 18+）
- `scripts/lib/lark.js` — lark-cli 适配（找 CLI、解析 JSON 信封、分页/分批、视图分组、错误翻译）
- `scripts/lib/schema.js` — 字段契约与 CellValue 归一
- `scripts/lib/report.js` — 逾期/停滞/负载计算与报表渲染
- `references/setup.md` — lark-cli 安装登录、团队授权模型、错误对照
- `references/field-schema.md` — 字段契约细节与变更策略
- `README.md` — 为什么放在 `scripts/`、本机配置与仓库规则的关系
- `config.example.json` — 台账坐标模板（`init` 自动生成 `config.json`，`config.json` 不入库）
