# 执行引擎适配器开发与安装

本页面向要把一种新的编码 Agent 引擎接入 OntoPlato 的开发者和交付工程师：说明怎样按执行引擎插件接口写一个执行引擎适配器、测试并打成市场包，从市场安装到部署，在智能体里选用，以及怎样升级和卸载。

执行引擎负责跑“模型—工具循环”，并在自己的原生会话里保存模型上下文；会话记录、平台工具的执行与授权、产物、委派、取消和界面上的展示仍由 Agent 运行时（`agent-runtime`）负责。执行引擎适配器在两者之间做翻译：把运行时交来的输入、提示词、平台工具和模型租约翻成引擎的原生调用，再把引擎做了什么按顺序报成“引擎事实”，由运行时整理成公共事件。外置适配器以市场包安装，`agent-runtime` 启动时加载，同一套接口也用于平台内置的引擎。

由 Agent 开发执行引擎适配器时，读 `ontoplato-engine-adapter-builder` 技能：在 OntoPlato 源码仓中是 `skills/zh/ontoplato-engine-adapter-builder/SKILL.md`，在下载的外部 Agent 技能包中是包根下的 `ontoplato-engine-adapter-builder/SKILL.md`。

## 前提条件

- **适用范围**：只在要接入的引擎还没有适配器时才写。`agent-runtime` 镜像已内置 PI（默认引擎）、Codex 和 DeepSeek Harness 的适配器；Claude Code 的适配器也已内置，程序由现场按[配置 OntoPlato](../deployment/configuration.md#site-provided-execution-engines)挂载；OpenCode 以官方市场包 `ontoplato:execution-engine-adapter:opencode` 发布在公开插件仓 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins)，从 **超管控制台 → 市场** 安装即可。这些引擎不需要再写适配器。
- **目标版本的 OntoPlato 源码**：接口以目标版本源码为准。接口定义在 `packages/agent-runtime/src/adapters/contract.ts`，包格式常量与 `adapter.json` 的校验规则在 `packages/contracts/src/execution-engine-plugins.ts`，适配器交付时逐项回答的检查清单在 `packages/agent-runtime/src/adapters/CAPABILITIES.md`。检出目标实例的发行标签；开发构建没有发行标签时，检出该实例 `GET /api/health` 返回的 `build.sources` 中 `ontoplato` 一项的 `revision` 提交。
- **工具**：Node.js 24 及以上（`agent-runtime` 用 Node.js 24 加载适配器）与 pnpm 9（运行 `market-cli`）。
- **权限**：从市场安装、升级和卸载执行引擎适配器需要无域 `superAdmin`；让安装生效要能在部署目录执行 `docker compose restart agent-runtime`；在智能体里选用要有该智能体的编辑权限。
- **安全边界**：安装适配器等于允许它的 `payload/index.mjs` 以 `agent-runtime` 进程的权限运行，只有它在会话沙箱里启动的引擎程序受沙箱隔离。部署方只应安装来自可信来源的适配器。

## 操作步骤

### 1. 建适配器目录

一个适配器就是一个载荷目录 `payload/`，打进市场包后原样安装，并只读挂进每个使用该引擎的会话沙箱。建议的工程布局（公开插件仓的 `engines/opencode/` 即如此）：

```text
<engine>/
├── payload/
│   ├── adapter.json     # 静态声明，必需
│   ├── index.mjs        # 固定入口，默认导出工厂函数，必需
│   ├── ...              # 其余模块、在沙箱内运行的程序、引擎二进制、许可证
└── test/                # 单元测试，不进载荷
```

- `payload/index.mjs` 由 `agent-runtime` 按文件路径直接导入，只能引用 Node.js 内置模块和载荷内的相对路径。不要导入 OntoPlato 的包；需要第三方代码时把它一起放进载荷。
- 载荷里只能有普通文件和目录，不能有符号链接。可执行位会随市场包保留，安装后平台把可执行文件设为 `0755`、其他文件设为 `0644`。
- 容量上限：单个市场包 ZIP 不超过 512 MiB，解压后总大小不超过 768 MiB，`payload/adapter.json` 不超过 1 MiB。

### 2. 写 `adapter.json` 声明

`payload/adapter.json` 是运行时和市场在不执行任何代码时读取的静态声明，只能有下表四个字段，多写字段会被拒绝。

| 字段 | 必填 | 含义 |
| --- | --- | --- |
| `apiVersion` | 是 | 执行引擎插件接口版本，正整数，必须等于目标版本的 `HARNESS_PLUGIN_API_VERSION`（来自 `EXECUTION_ENGINE_ADAPTER_API_VERSION`，当前为 `1`）。 |
| `engineId` | 是 | 引擎标识，格式为 `^[a-z0-9][a-z0-9-]{0,62}$`。会话第一次运行时记下它，之后不变，所以发布后不要改；不能与内置引擎 `pi`、`codex`、`dsh`、`claude-code` 重名。 |
| `displayName` | 是 | 引擎名称，不超过 120 个字符，首尾不能有空白。市场预检和运行态在适配器加载前显示它。 |
| `architectures` | 否 | 载荷支持的运行架构，取值 `amd64`、`arm64`，至少一项且不重复。不写表示不限架构。 |

示例：

```json
{
  "apiVersion": 1,
  "engineId": "echo",
  "displayName": "Echo",
  "architectures": ["amd64", "arm64"]
}
```

**接口版本与兼容**：插件能否加载只看 `apiVersion` 是否等于运行时的接口版本，不看平台的修订号。接口版本不变时，已发布的适配器在平台升级后继续可用；版本不一致时，市场预检提示接口版本不兼容并拒绝安装，已安装的适配器在 `agent-runtime` 启动时加载失败。市场包清单的 `platformRange` 只是粗筛。

### 3. 实现 `index.mjs` 工厂

`payload/index.mjs` 默认导出一个工厂函数。`agent-runtime` 启动时调用它一次，传入下面的上下文，工厂返回（或以 Promise 返回）一个插件对象。

| 上下文字段 | 含义 |
| --- | --- |
| `apiVersion` | 运行时的接口版本。与适配器实现的版本不一致时，工厂应抛出异常。 |
| `hostDir` | 本次启动加载的载荷目录在 `agent-runtime` 容器里的绝对路径，只读，用于探测引擎程序。 |
| `sandboxDir` | 同一载荷在会话沙箱里的固定只读路径 `/opt/ontoplato-engine`，用于启动引擎程序。 |
| `errors` | 运行时自己的错误类 `NativeSessionMissing`、`NativeSessionRebuildRequired`。会话错误必须用这里的类构造，运行时按 `instanceof` 识别，适配器自己定义的同名类不会被识别。 |
| `helpers` | `sortToolDeclarations`（按名称稳定排序平台工具声明）与 `toolSurfaceSignature`（由平台工具声明和 `engineTools` 算出确定的签名，用来判断工具面是否变化）。 |

插件对象的成员如下，完整类型与语义以 `contract.ts` 中的 `HarnessPlugin` 为准：

| 成员 | 要求 |
| --- | --- |
| `id` | 必须等于 `adapter.json` 的 `engineId`。 |
| `displayName` | 非空字符串，是智能体里选择引擎时显示的名称。 |
| `installed()` | 本部署能否启动这个引擎。启动时调用一次，必须返回 `true`，返回其他值或抛出异常都按加载失败处理。通常检查 `hostDir` 下的引擎程序是否存在且可执行（纯脚本引擎见第 4 步）。缺东西时抛出写明缺什么的 `Error`，运行态的失败原因原样显示它的消息；返回 `false` 时只显示通用原因 `installed() check must return boolean true (received boolean)`，看不出缺什么。 |
| `importsHistory` | 布尔值。为 `true` 时，新建原生会话时运行时把已有历史通过 `previousContext` 交给 `open`；为 `false` 时运行时把历史整理成文字随第一轮交给引擎。 |
| `nativeTools` | 引擎自带工具中模型可见的名称数组，平台工具不能与它们重名。 |
| `describeTool(name, args)` | 纯函数，把引擎自带工具的一次调用归类：`{ kind: "command", command }`（命令行）、`{ kind: "file_change", paths }`（改动的全部路径）或 `{ kind: "other" }`。平台工具不经过它。 |
| `skillCatalogDirectory` | 可选。引擎的技能目录里展示一个技能的位置与挂载位置不同时提供。 |
| `open(request)` | 新建或续接原生会话，返回会话对象，见第 5 步。 |

加载失败按插件隔离：工厂抛出异常、返回的对象缺少成员或 `id` 不符、`installed()` 没有返回 `true`，都只让这一个适配器在运行态中显示为失败并记录原因，`agent-runtime` 照常启动，其他引擎不受影响。`agent-runtime` 运行期间不会重新加载适配器，改了载荷要重启才生效。

### 4. 在沙箱里启动引擎程序

引擎程序只能在会话沙箱里运行。`open` 收到的 `request.sandbox.spawn(command, args, env)` 在本会话的沙箱里启动一个程序，每个沙箱只能启动一次，返回的进程对象有 `stdin`、`stdout`、`stderr`、`channel`、`exited` 和 `kill()`：

- `channel` 是适配器与程序之间的私有双向通道，在沙箱里是第 3 号文件描述符，传什么由适配器自己定。
- `exited` 在进程树结束后给出退出码，被信号结束时为 `null`。
- `command` 写沙箱里的路径，例如 `/usr/local/bin/node` 加 `/opt/ontoplato-engine/<程序>`。

沙箱里程序能看到的内容：

| 沙箱内路径 | 内容 |
| --- | --- |
| `/opt/ontoplato-engine` | 本适配器的载荷，只读。 |
| `request.directories.workspace`（`/workspace`） | 本会话的工作区，可写。写进 `outputs/` 的文件成为产物；`work/` 是项目源码目录；`home/`、`tmp/` 分别是 `HOME` 与 `TMPDIR`。 |
| `request.directories.state`（`/native`） | 本会话的原生会话目录，可写，跨轮保留。原生会话文件放在这里。新建原生会话（`engineRef` 为 `null`）前运行时会清空它。 |
| `request.directories.skills` | 本次选中的技能目录，只读，按技能名挂在 `/skills/<名称>`。 |
| `/usr`、`/bin`、`/lib` 等 | `agent-runtime` 镜像的系统目录，只读，含 `/usr/local/bin/node`（Node.js 24）与 `/usr/local/bin/python3`。 |

- **环境变量**：沙箱默认设置 `PATH=/usr/local/bin:/usr/bin:/bin`、`HOME=/workspace/home`、`TMPDIR=/workspace/tmp`、`LANG=C.UTF-8`。`spawn` 传入的变量与这些合并；平台另外为技能脚本设置的 `ONTOMATO_*` 等变量以平台的值为准。
- **网络**：沙箱只有回环网络，看不到宿主机的凭据。模型只能经本会话的网关租约访问：地址是 `request.model.baseUrl`（形如 `http://127.0.0.1:<端口>/v1`），请求头带 `Authorization: Bearer <request.model.token>`，请求里的模型名用 `request.model.model`。网关提供 OpenAI Chat Completions（`/chat/completions`）、OpenAI Responses（`/responses`）与 Anthropic Messages（`/messages`）三种协议，引擎的全部模型请求（包括压缩、生成标题等辅助调用）都要发到这里。部署按[沙箱出网策略](../deployment/configuration.md)允许外部访问时，出网经环境变量 `HTTP_PROXY`、`HTTPS_PROXY` 给出的代理。
- **纯脚本引擎**：引擎是由沙箱里的 `/usr/local/bin/node` 运行的脚本、载荷里不带二进制时，`spawn` 的 `command` 写 `/usr/local/bin/node`，参数写 `sandboxDir` 下的脚本路径。`installed()` 只需探测 `hostDir` 下这个脚本是普通文件；脚本由 node 读取，不需要可执行位，node 来自 `agent-runtime` 镜像，也不需要探测。`adapter.json` 省略 `architectures`，表示不限架构：市场预检和 `agent-runtime` 启动加载都不做架构检查，任何架构的部署都能安装。
- **双架构**：运行时不把架构传给工厂。载荷带多个架构的引擎二进制时（如 `bin/linux-amd64/`、`bin/linux-arm64/`），在工厂里按 `process.arch`（`x64` 对应 `amd64`，`arm64` 对应 `arm64`）选择：`installed()` 用 `hostDir` 下的路径探测，`spawn` 用 `sandboxDir` 下的同一路径启动。`architectures` 只写载荷真正带了的架构，运行架构不在其中时，市场预检提示架构不兼容并拒绝安装。

### 5. 建立、续接与关闭会话

运行时每次需要引擎时调用 `open(request)`，适配器启动程序、建立或续接原生会话，返回会话对象。运行时先保存会话对象的 `engineRef`，再开始一轮。

- **新建**：`request.engineRef` 为 `null` 时创建新的原生会话，原生文件放在 `request.directories.state`，返回的 `engineRef` 是引擎自己的会话标识。`importsHistory` 为 `true` 且有历史时，`request.previousContext` 带着历史消息，适配器在返回前把它写进新会话，不运行模型、不执行其中的工具。
- **续接**：`request.engineRef` 不为 `null` 时续接这一个原生会话，包括关闭后、取消后和适配器升级后的续接。原生会话不存在时抛 `new context.errors.NativeSessionMissing()`；平台工具声明或 `engineTools` 变了而引擎不能原地更新时，抛 `new context.errors.NativeSessionRebuildRequired("tools-changed")`。运行时收到这两种错误时改为新建原生会话，并按 `importsHistory` 交回历史。其他失败照原样抛出，本次运行以出错结束，不要用这两种错误掩盖别的失败。
- **平台提示词与工具**：`request.prompt.system` 是平台的系统提示词，按引擎支持的方式追加在引擎自己的说明之后，不整个替换。`request.tools` 是本次运行的平台工具声明，`request.engineTools` 为 `false` 时（产品会话）引擎自带的文件和命令工具要关闭。
- **一轮**：会话对象的 `startTurn(turn)` 每次运行调用一次，不会并发。适配器把 `turn.context`（本轮的宿主上下文）与 `turn.input` 交给引擎，按发生顺序以 `await turn.host.emit(fact)` 报引擎事实，最后返回 `{ stopReason, errorMessage }`。开头那条输入也要报 `input_consumed`，否则这次运行以出错结束，并提示 `The engine did not confirm receipt of the opening input. You can send it again.`。引擎无法恢复的失败（包括引擎进程结束）返回 `stopReason: "error"` 和一句可读的说明，不抛异常；返回之后不再报这一轮的事实。
- **引擎事实**：模型调用的开始与结束（`model_call_start`、`model_call_end`），文字与思考（`text_delta`、`text_end`、`thinking_delta`、`thinking_end`），工具的请求、开始、进度与结果（`tool_call`、`tool_start`、`tool_update`、`tool_end`），输入进入模型上下文的位置（`input_consumed`），用量（`usage`）和其他过程细节（`detail`）。每种事实的字段和上报顺序见 `contract.ts` 中 `HarnessFact` 的注释；运行时据此生成消息、逻辑步和工具记录，适配器不报消息 ID、步号或工具结论。
- **最少要报的事实**：不调模型、没有工具的最小引擎，一轮只需报开头输入的 `input_consumed`，再以 `text_end`（`item` 自定，`text` 为完整回答；流式时先报若干 `text_delta`）报出回答，返回 `{ stopReason: "stop", errorMessage: null }`。运行时把最后一条不含工具调用、有非空文字的助手消息定为本轮回答，没有文字时这一轮没有回答。其余事实都可以省：
  - `model_call_start` 与 `model_call_end` 可以都不报，运行时在第一条输出时开始消息、在一轮结束时结束它，并自己推断逻辑步。
  - 报 `model_call_end` 时 `meta` 可以是 `{}`：`provider` 取引擎标识，`model` 取本会话的模型名，`api` 与 `usage` 为 `null`，`stopReason` 按消息里有没有工具调用取 `toolUse` 或 `stop`。
  - 没有用量时不报 `usage`。用量只用于记录与展示，不影响运行结果。`thinking_*` 与 `detail` 同样按需报。
- **平台工具**：模型调用平台工具时，适配器调用 `turn.host.invokeTool({ toolCallId, toolName, args, signal, onUpdate })`，运行时检查当前定义和权限后执行，再把结果交回引擎。上报的工具名用平台原名，引擎改过名的按自己的注册关系还原。`invokeTool` 因本轮取消而拒绝时，不为这次调用报 `tool_end`。
- **可选能力**：`steer(input)`（运行中插话，每条输入回答收或不收）、`interrupt()`（按引擎自己的方式停下当前一轮）。不提供插话时，后来的输入留到下一轮；不提供中断时，取消由运行时结束引擎进程，下一轮续接原生会话。
- **取消**：何时取消由运行时决定。运行时一旦发出取消，这一轮一律记为 `aborted`（运行时因自身原因停止时记为它指定的原因），失败说明也由运行时给出，`startTurn` 返回的 `stopReason` 与 `errorMessage` 被忽略。适配器只需尽快停下、返回，不再报事实；取消前已开始而没有结果的工具不报 `tool_end`。
- **关闭**：`close()` 只释放进程和通信资源，原生会话文件留在 `request.directories.state`。

关闭引擎自带的子智能体、联网搜索、向用户提问、自带插件市场等功能，不留跨轮的后台工作，审批设为不询问等交付要求，按 `CAPABILITIES.md` 的清单逐项落实。

### 6. 测试

先用单元测试证明接口翻译正确，再装到测试实例上跑真实会话。

1. **单元测试**：用 Node.js 自带的 `node:test` 在本机直接导入 `payload/index.mjs`，传入自己构造的上下文（`apiVersion: 1`、指向源码 `payload/` 的 `hostDir`、`sandboxDir: "/opt/ontoplato-engine"`、测试用的两个错误类与两个辅助函数），再用一个替身 `sandbox.spawn` 在本机启动程序（把沙箱路径换成本机路径，第 3 号文件描述符用管道）。至少覆盖：工厂对其他 `apiVersion` 抛异常；`installed()` 返回 `true`；新建会话跑一轮后事实顺序正确且开头输入报了 `input_consumed`；关闭后用同一个 `engineRef` 续接；不存在的 `engineRef` 抛 `NativeSessionMissing`；引擎进程结束时返回 `stopReason: "error"`；一轮进行中取消（替身程序先不作答，测试调用 `interrupt()`，不提供中断时结束替身进程）后 `startTurn` 及时返回、不再报事实。替身 `sandbox.spawn` 记下启动的每个子进程，在 `afterEach` 里统一 `kill()`：断言失败时测试提前结束，没结束的子进程和它的管道会让 `node --test` 一直挂起。
2. **录制原生线路**：接真实引擎时，用固定版本的引擎程序录下普通回答、调用平台工具、工具执行中插话、工具执行中取消、关闭后续接几组原生协议数据，在单元测试里回放。公开插件仓的 `engines/opencode/test/` 是完整样例。
3. **在测试实例上验证**：按第 8 至 9 步安装并选用后，跑普通回答、平台工具、运行中插话、工具执行中取消、停止后续接和图片输入。适配器不提供的可选能力按第 5 步所述的运行时兜底行为验证。现场的取消场景只对真实引擎要求：几百毫秒就答完、没有工具的最小引擎，页面上的取消到达时这一轮已经结束，取消由第 1 项的单元测试覆盖。

本机测试不经过真实沙箱，沙箱里的路径、只读挂载和网络限制只有装到 `agent-runtime` 后才能验证。

### 7. 打成市场包并校验

执行引擎适配器按“`market.json` 加载荷”的形式提交，打包、校验和提交到来源的通用步骤见[制作与提交市场包](market-packages.md)。

1. **建包目录**：每个版本一个目录，如 `execution-engine-adapter/<发布者>/<名称>/<版本>/`，里面只放 `market.json` 和 `payload/`（或 `payload.zip`）。`payload/` 就是第 1 步的载荷目录，`adapter.json` 与 `index.mjs` 在它的根下。
2. **写 `market.json`**：`kind` 为 `execution-engine-adapter`；`provides` 恰好一项，等于 `engineId`；`inputs` 写 `[]`；`platformRange` 只覆盖有执行引擎插件接口的平台版本（该接口从 5.1.0 起才有，不能含 5.0），写法同上架文档。包标识的名称段建议与 `engineId` 相同（官方 OpenCode 包即如此）。示例：

   ```json
   {
     "id": "example:execution-engine-adapter:echo",
     "kind": "execution-engine-adapter",
     "version": "1.0.0",
     "platformRange": "~5.1.0",
     "title": "Echo",
     "description": "Minimal execution engine adapter that echoes each input.",
     "provides": ["echo"],
     "inputs": [],
     "maintainer": { "name": "Example Maintainer", "contact": "https://example.com/contact" }
   }
   ```

3. **执行 `market-cli stage`**：命令见[制作与提交市场包](market-packages.md)的“用 `market-cli` 打包并校验”，只为从文件安装时 `--source` 的选法也在那里。退出码为 `0` 时，`artifacts/<制品路径>` 就是可安装的市场包，ZIP 里是 `ontoplato-market.json` 和 `payload/`。

### 8. 安装到部署并重启

执行引擎适配器是部署级插件，在 **超管控制台 → 市场** 安装，重启 `agent-runtime` 后生效。

1. **安装**：用无域 `superAdmin` 打开 **超管控制台 → 市场**，从来源目录安装已发布的版本，或点 **从文件安装** 上传第 7 步生成的 `package.zip`。预检会列出阻止安装的问题，例如接口版本或架构不兼容、与内置引擎重名、该引擎标识已被别的市场包占用、已经安装过（改用升级）、正在等待移除。
2. **确认待生效**：安装后载荷写入部署目录的 `agent_runtime_data/engine-plugins/`（容器内 `/data/engine-plugins/`），**已安装** 列表中该包的“磁盘待生效变更”为“待启用”。不要手工修改这个目录。
3. **重启**：在部署目录执行：

   ```bash
   docker compose restart agent-runtime
   ```

4. **核对运行态**：回到 **超管控制台 → 市场 → 已安装**，该包的“本次启动运行态”应为“已加载”，版本是刚安装的版本。显示“失败”时，原因写在同一行，也可以在 `agent-runtime` 日志中搜索 `External execution engine plugin`。

### 9. 在智能体里选用并跑通一轮

1. 在目标域从侧栏打开 **智能体构建**，打开要使用该引擎的智能体，在 **模型** 分区先选 **执行引擎**，再选模型，保存。下拉列表只列本次启动已加载的引擎；智能体原来选的引擎没有加载时，该项显示为不可用。
2. 会话第一次运行时记下所用的引擎，之后不再改变。改了智能体的执行引擎后，新开一个与该智能体的对话才会用新引擎，已有对话继续用原来的引擎。
3. 在新对话里发一条消息，确认收到引擎的回复。

## 验证

1. `market-cli stage` 退出码为 `0`，标准输出的 `artifacts` 列出该包的 `id` 与 `version`。
2. 重启 `agent-runtime` 后，**超管控制台 → 市场 → 已安装** 中该包的“本次启动运行态”为“已加载”，已加载的版本与安装的版本一致。
3. 智能体的 **执行引擎** 下拉列表里有该引擎，用它新开的对话完成一轮回答；真实引擎还要按第 6 步第 3 项跑完其余场景。

## 回滚与排错

- **升级**：在 **超管控制台 → 市场** 安装同一包标识的新版本，“磁盘待生效变更”显示为“待替换”。重启前，正在运行的 `agent-runtime` 继续使用已加载的版本；重启后，已有会话用原来的 `engineRef` 在新版本上续接，所以新版本必须能续接旧版本建的原生会话，做不到时按第 5 步报 `NativeSessionMissing` 或 `NativeSessionRebuildRequired`。同一个市场包标识不能换成另一个 `engineId`。
- **卸载**：在 **超管控制台 → 市场 → 已安装** 卸载。还有智能体选用该引擎时会拒绝卸载，先到 **智能体构建** 把这些智能体改用其他引擎；该引擎还有运行中或排队中的任务时也会拒绝，等任务结束或取消后再卸载。已加载的引擎卸载后立即从目录中隐藏、标为“待移除”，下次重启 `agent-runtime` 时删除；只暂存、尚未加载的版本卸载时立即删除，不需要重启。用过该引擎的历史会话仍可查看，但不能再发起新的运行，也不会改用 PI。
- **排错**：
  - **运行态“失败”，原因含 `Incompatible execution engine SPI apiVersion`**：`adapter.json` 的 `apiVersion` 与运行时的接口版本不一致，按目标版本的接口改写后发布新版本。
  - **运行态“失败”，原因含 `Incompatible runtime architecture`**：`architectures` 不含部署的运行架构。
  - **运行态“失败”，原因含 `must default-export a plugin factory function`、`Engine plugin returned id` 或以 `Engine plugin must` 开头**：`index.mjs` 没有默认导出工厂函数，或工厂返回的对象 `id` 与 `engineId` 不符、缺少第 3 步表中的成员。
  - **运行态“失败”，原因含 `installed() check must return boolean true`**：`installed()` 返回了 `true` 以外的值。在 `agent-runtime` 容器里核对 `hostDir` 下引擎程序的路径和可执行位，并把 `installed()` 改为缺东西时抛出写明缺什么的错误，下次失败时原因直接显示出来。
  - **运行态“失败”，原因含 `conflicts with a built-in execution engine`**：`engineId` 与内置引擎重名，换一个引擎标识。
  - **对话报 `The engine did not confirm receipt of the opening input`**：这一轮没有为开头的输入报 `input_consumed`。
  - **对话报 `Execution engine <engineId> is not installed in this deployment`**：智能体选用的引擎在本次启动没有加载，或已被卸载。到 **超管控制台 → 市场** 查看运行态，或给智能体换一个引擎。
  - **`market-cli stage` 报错**：见[制作与提交市场包](market-packages.md)的“撤回与排错”。

## 相关文档

- [制作与提交市场包](market-packages.md) — 打包、校验并提交到公开或私有来源。
- [应用与工作台](apps-and-workbench.md) — 部署级插件在市场中的安装、升级、卸载与运行态展示。
- [配置 OntoPlato](../deployment/configuration.md) — 沙箱出网策略与现场自备执行引擎的挂载。
- [智能体与技能](agents-and-skills.md) — 配置智能体、技能与 MCP。
