---
name: ontoplato-engine-adapter-builder
description: 为 OntoPlato 开发、测试并安装执行引擎适配器（执行引擎插件接口 `adapter.json` 加 `index.mjs` 工厂），把一种还没有适配器的编码 Agent 引擎接进平台，打成市场包、装到部署、在智能体里选用并跑通一轮，需要时提交上架。PI、Codex、DeepSeek Harness、Claude Code 已内置，OpenCode 有官方市场包，直接安装或按文档挂载，无需开发；只给智能体换引擎或改配置用 ontoplato-agent-builder；接入新数据源类型用 ontoplato-adapter-builder；接入外部登录或目录同步用 ontoplato-identity-plugin-builder。
compatibility: 需要 Node.js 24+、pnpm 9 与目标版本的 OntoPlato 源码（读接口源码、运行 market-cli）；装到部署验证需要无域 superAdmin 账号与部署目录的 docker compose 操作权限。
---

# 执行引擎适配器开发

本技能用于把一种新的编码 Agent 引擎接进 OntoPlato：写一个执行引擎适配器，测试后打成市场包，从 **超管控制台 → 市场** 装到部署，重启 `agent-runtime`，在智能体里选用并跑通一轮。适配器只做翻译：把运行时交来的输入、提示词、平台工具和模型租约翻成引擎的原生调用，把引擎做了什么按顺序报成引擎事实。会话记录、平台工具的执行与授权、取消和展示都归运行时，适配器不重做。

分工以拥有者为准，本技能只写开发流程、关键判断、常见错误与完成依据：

- **接口语义、沙箱、打包与安装步骤**：以产品文档《执行引擎适配器开发与安装》（下称“文档”）为准，按需读对应小节。同目录装有 `ontoplato-product-guide` 时读 `<this-skill>/../ontoplato-product-guide/references/docs/capabilities/execution-engine-adapters.md`，否则读目标版本源码的 `docs/zh/capabilities/execution-engine-adapters.md`。
- **打包、校验与提交到市场**：以产品文档《制作与提交市场包》（下称“上架文档”）为准，位置同上，文件名 `capabilities/market-packages.md`。
- **接口签名**：以目标版本源码为准，动手前通读 `packages/agent-runtime/src/adapters/contract.ts`（`HarnessPlugin`、会话、事实 `HarnessFact` 与工厂上下文），`adapter.json` 的校验规则在 `packages/contracts/src/execution-engine-plugins.ts`，交付清单在 `packages/agent-runtime/src/adapters/CAPABILITIES.md`。
- **真实样例**：公开插件仓 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins) 的 `engines/opencode/`：`payload/index.mjs`（工厂与会话）、`launch.mjs`（沙箱内的启动程序，经第 3 号文件描述符与适配器通信）、`events.mjs`（原生事件翻成引擎事实）、`items.mjs`（输入翻成原生输入）、`assemble.sh` 与 `sources.lock`（下载、校验双架构二进制组装载荷）、`test/`（原生线路回放测试），以及该仓 README 的“Execution Engine Adapters”一节。

## 按要求做到哪一步

| 用户目的 | 做法与完成依据 |
| --- | --- |
| 用 PI、Codex、DeepSeek Harness、Claude Code 或 OpenCode | 不写代码。前四个已内置（Claude Code 的程序按文档“前提条件”中的链接由现场挂载），OpenCode 从市场安装官方包后重启 `agent-runtime`；以智能体的执行引擎列表里能选到为完成。 |
| 只给某个智能体换引擎 | 不写代码，转 `ontoplato-agent-builder`，或按文档“在智能体里选用并跑通一轮”操作。 |
| 新引擎：开发适配器 | 按下方第 1 至 4 步完成，交付适配器工程、通过的单元测试和 `market-cli stage` 通过的市场包。 |
| 新引擎：装到现场跑通 | 在上一行基础上按第 5 步安装、重启并选用，以运行态“已加载”、新对话完成一轮回答为完成；真实引擎还要跑完文档“测试”第 3 项的场景。没有 `superAdmin` 或部署目录权限时，交付市场包和安装步骤，说明尚未在现场验证。 |
| 提交到公开或私有市场 | 在开发完成的基础上按第 6 步提交，以拉取请求合入、来源发布后市场目录能搜到为完成。 |

## 不可让步的规则

1. **`index.mjs` 跑在 `agent-runtime` 进程里，引擎只能跑在沙箱里。** 工厂和会话对象只做启动与翻译；引擎程序、模型请求、文件改动和命令都经 `request.sandbox.spawn` 在沙箱里进行。`index.mjs` 只引用 Node.js 内置模块和载荷内的相对路径，不导入 OntoPlato 的包：运行时从安装目录按路径导入它，平台包在那里解析不到。
2. **会话错误只用上下文给的类，语义不混用。** 原生会话不存在才抛 `context.errors.NativeSessionMissing`，工具面变了而引擎不能原地更新才抛 `context.errors.NativeSessionRebuildRequired("tools-changed")`，其他失败照原样抛出。自己定义的同名类不会被运行时识别；把别的失败包装成这两种，会让运行时丢掉原生会话重建，用户的上下文就丢了。
3. **每条输入都要按引擎的确认报 `input_consumed`，开头那条也一样。** 开头输入没报时，这次运行以出错结束；按文字匹配猜位置会把插话记错位置。引擎没有这类确认时，以引擎确实把这条输入交给模型的那个原生事件为准。
4. **一轮的失败用返回值表达，取消的工具不报结束。** 引擎无法恢复的失败（包括进程退出）返回 `stopReason: "error"` 和可读说明，不抛异常；返回后不再报这一轮的事实。只有开始执行的工具才报 `tool_end`，且只在拿到真实结果时报；因取消而没有结果的保持未结束，由运行时记为结果未知，不替它报失败。取消由运行时决定和记录：一旦取消，这一轮一律记为取消，`startTurn` 的返回值被忽略，适配器只需尽快返回（见文档“建立、续接与关闭会话”的“取消”）。
5. **模型只走本会话的网关租约。** 全部模型请求（包括压缩、标题等辅助调用）发到 `request.model.baseUrl`，带租约令牌和 `request.model.model`。不读宿主机的凭据、不配置上游地址或密钥。引擎自带的子智能体、联网搜索、向用户提问、插件市场等按 `CAPABILITIES.md` 关闭，审批在启动配置里设为不询问，不由适配器代用户点同意。
6. **`engineId` 一经发布不改。** 会话第一次运行时记下引擎标识，市场包标识也绑定到它；换标识等于换了一个引擎，用过旧标识的会话不能再运行。

## 开发流程

### 1. 先定引擎的接法

跟用户确认以下几件事，缺了就问，其余自己查：

- **目标版本**：现场 OntoPlato 的发行标签，决定读哪一版接口与文档，以及 `adapter.json` 的 `apiVersion`（等于该版本 `HARNESS_PLUGIN_API_VERSION`）。开发构建没有发行标签时，用实例 `GET /api/health` 返回的 `build.sources` 中 `ontoplato` 的 `revision` 提交。
- **引擎的程序化接口**：读引擎官方文档和源码，选它正式支持的接口，例如标准输入输出上的 JSON 协议、本机 `serve` 加 SSE、官方 SDK。需要连接程序时（OpenCode 的 `launch.mjs`）与引擎一起在沙箱里启动，经第 3 号文件描述符与适配器通信，不为引擎开端口到沙箱外。公开接口缺的能力，引擎支持进程内插件时可随包带一个桥插件补上（OpenCode 的 `bridge-plugin/` 用它把平台工具接进引擎）。
- **模型协议**：引擎能用网关提供的哪一种（OpenAI Chat Completions、OpenAI Responses、Anthropic Messages）。三种都不支持的引擎接不进来，如实告诉用户，不自己转协议。
- **能力取舍**：插话（`steer`）、中断（`interrupt`）、导入历史（`importsHistory`）三项引擎原生能做到才提供；做不到的不提供，运行时有兜底，不为凑齐另造接法。把每一项的结论与依据写进适配器 README。
- **分发与来源**：引擎程序要随载荷分发，先查它的许可是否允许再分发，收齐许可证文件。只服务某个客户、或许可不允许公开分发的，只进私有来源；拿不准时问用户。

### 2. 建目录、写声明与工厂

按文档“建适配器目录”“写 `adapter.json` 声明”“实现 `index.mjs` 工厂”三节写。判断要点：

- **工厂里先核对版本**：`context.apiVersion` 与适配器实现的版本不一致时抛异常，比带着不匹配的接口加载更早暴露问题。
- **`installed()` 只探测，失败用抛出表达**：用 `context.hostDir` 下的路径检查引擎程序存在且可执行。缺东西时抛出写明缺什么的错误，市场运行态原样显示这条消息；返回 `false` 只得到通用原因，现场看不出缺什么。只带脚本、由沙箱里的 node 运行的引擎，探测什么、`architectures` 怎么写见文档“在沙箱里启动引擎程序”的“纯脚本引擎”。
- **双架构按 `process.arch` 选**：运行时不传架构。载荷带 `bin/linux-amd64/`、`bin/linux-arm64/` 时，工厂按 `process.arch` 选同一相对路径，探测用 `hostDir`，启动用 `sandboxDir`。`adapter.json` 的 `architectures` 只写载荷真正带了的架构。
- **`describeTool` 只给引擎自带的命令和文件改动工具分类**，读文件、检索等一律 `other`，平台工具不经过它。

### 3. 实现会话

按文档“在沙箱里启动引擎程序”“建立、续接与关闭会话”两节写，事实的字段与顺序以 `contract.ts` 中 `HarnessFact` 的注释为准。判断要点：

- **原生会话文件只放 `request.directories.state`**，引擎的配置和桥插件目录每次启动时生成，不放在工具可写、跨轮保留的位置。
- **续接要验证到底**：关闭后、取消后、适配器升级后都要能用同一个 `engineRef` 续接，续接不重放历史里的工具。需要判断工具面是否变化时，用 `context.helpers.toolSurfaceSignature(request.tools, request.engineTools)` 算签名并存在原生状态里比较。
- **按发生顺序 `await` 每条事实**：引擎的事件并发到达时，排成一条队列依次上报（OpenCode 的会话用一条 Promise 链做到），不让后面的事实越过前面的。
- **工具的请求、开始与结果是不同的事实**：`tool_start` 会结束当前这条助手消息。引擎在模型输出还没结束时就开始或执行完了工具，把这次调用的 `tool_start` 和 `tool_end` 先暂存，等本次模型输出结束再依次上报，否则后面的文字会被拆成另一条消息。
- **一轮结束不留活着的子进程**；`close()` 只结束进程，原生文件留在磁盘上。
- **先按最少的事实跑通**：哪些事实必须报、哪些可以省（`model_call_*`、`meta`、`usage`），见文档“最少要报的事实”，不为凑齐另造数据。

### 4. 测试

按文档“测试”一节做。最少用 `node:test` 写替身上下文和替身沙箱（在本机启动程序，第 3 号文件描述符用管道），覆盖该节列出的各项。接真实引擎时，用固定版本的引擎录下普通回答、平台工具、工具执行中插话、工具执行中取消、关闭后续接几组原生线路并回放，做法见 OpenCode 的 `test/`。本机测试证明的是翻译，沙箱里的路径、只读挂载和网络限制要装到 `agent-runtime` 后才算验证过。

### 5. 打包、安装与选用

1. **组装载荷**：引擎二进制不进 git。按 OpenCode 的 `assemble.sh` 与 `sources.lock` 的做法，记下每个架构的下载地址和 SHA-256，组装时下载、校验、核对 ELF 架构，再与适配器文件一起放进载荷。载荷里不能有符号链接，容量上限见文档“建适配器目录”。
2. **打市场包**：按文档“打成市场包并校验”建包目录、写 `market.json`，再按上架文档执行 `market-cli stage`，退出码为 `0` 才往下走。只为从文件安装时 `--source` 按上架文档选 `private`。
3. **安装**：按文档“安装到部署并重启”从文件安装、执行 `docker compose restart agent-runtime`，在 **超管控制台 → 市场 → 已安装** 确认“本次启动运行态”为“已加载”。显示“失败”时按文档“回滚与排错”对照原因修正，发新版本号重新打包安装。
4. **选用并跑通**：按文档“在智能体里选用并跑通一轮”在智能体的 **模型** 分区选这个 **执行引擎**，新开一个对话发消息。已有对话不会换引擎，验证必须用新对话。

### 6. 上架到市场

只在用户要把适配器放进公开或私有市场，或要让其他部署从来源目录安装时做；只装一个现场时，第 5 步从文件安装即可。打包、校验与提交的步骤按上架文档，这里只写执行引擎适配器特有的判断：

- **选来源**：载荷里的引擎二进制会随市场包分发，按第 1 步查过的许可决定能否进公开来源；只服务某个客户的适配器只进私有来源。拿不准时问用户，不要默认公开。
- **包标识与版本**：包标识用 `<发布者>:execution-engine-adapter:<名称>`，名称段建议与 `engineId` 相同；`provides` 恰好写 `[engineId]`，`inputs` 写 `[]`。同一个包标识之后不能换 `engineId`。改动后发新版本号，已发布的版本不能覆写；新版本必须能续接旧版本建的原生会话，做不到时按规则 2 报错让运行时重建。
- **公开来源的提交形式**：公开插件仓收静态包目录，也收用组装脚本按需组装的包（OpenCode 走后者，登记在该仓 `market/assemblies.json`），以该仓 README 的“Public Market”一节为准。
- **完成依据**：`market-cli stage` 退出码为 `0` 并列出该包；在测试实例用生成的包 **从文件安装**、重启后运行态为“已加载”，新对话跑通一轮。提交到来源的，交付拉取请求链接，并说明合入、发布之前市场目录里还看不到。

## 常见错误

| 现象 | 原因与处理 |
| --- | --- |
| `market-cli stage` 报 `Missing required payload/adapter.json` 或 `Missing required payload/index.mjs` | 包目录的 `payload/` 根下缺少这两个文件，或多套了一层目录。`adapter.json` 与 `index.mjs` 要直接在 `payload/` 下。 |
| `market-cli stage` 报 `Incompatible execution engine API version` | `adapter.json` 的 `apiVersion` 与运行 `market-cli` 的源码版本不一致，核对检出的是目标版本。 |
| `market-cli stage` 报 `Manifest provides [...] must strictly equal [...]` | `market.json` 的 `provides` 不是恰好一项 `engineId`。 |
| 运行态“失败”，原因含 `Cannot find package` 或 `Cannot find module` | `index.mjs` 导入了载荷外的包。改用 Node.js 内置模块，或把依赖放进载荷用相对路径导入。 |
| 运行态“失败”，原因含 `installed() check must return boolean true` | `installed()` 没有返回 `true`。常见是按 `sandboxDir` 探测了文件，或二进制没有可执行位、架构目录与 `process.arch` 对不上。把它改为缺东西时抛出写明缺什么的错误，原因就会直接显示。 |
| 对话报 `The engine did not confirm receipt of the opening input` | 开头输入没有报 `input_consumed`，见规则 3。 |
| 续接时每次都新建了原生会话、上下文丢失 | `open` 把别的失败包装成了 `NativeSessionMissing`，或原生文件没写在 `request.directories.state`。 |
| 取消后工具显示为失败 | 适配器为没有结果的工具报了 `tool_end`，见规则 4。 |
| 智能体的执行引擎列表里没有新引擎 | 安装后还没重启 `agent-runtime`，或运行态为“失败”。 |

## 交付前核对

- [ ] 引擎接口、模型协议、三项可选能力的取舍和许可结论已与用户确认，并写进适配器 README。
- [ ] 单元测试覆盖文档“测试”第 1 项列出的各项并全部通过；接真实引擎的，原生线路回放测试也通过。
- [ ] `CAPABILITIES.md` 的交付清单逐项落实，做不到的如实写明。
- [ ] `market-cli stage` 退出码为 `0`；载荷没有符号链接，`architectures` 与载荷里的二进制一致。
- [ ] 代码、测试、README 和示例只用 `*.example.com`、`192.0.2.x` 等占位地址和 `change-me` 等假凭据，没有真实地址、客户名和凭据。
- [ ] 装到现场的，运行态为“已加载”，新对话跑通一轮，真实引擎跑完文档“测试”第 3 项的场景；没装的，明确说明未做现场验证。
- [ ] 要上架的，来源已与用户确认，并交付拉取请求链接。
