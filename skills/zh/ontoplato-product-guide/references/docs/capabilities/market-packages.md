# 制作与提交市场包

本页面向要把自己做好的应用、组件包、技能、身份插件、数据适配器或执行引擎适配器分享到 OntoPlato 市场的开发者和交付工程师：说明每类成果怎样得到市场包、怎样用 `market-cli` 打包和校验，以及怎样提交到公开来源或私有来源。安装、升级和卸载市场包见[应用与工作台](apps-and-workbench.md)。

## 前提条件

- **目标版本的 OntoPlato 源码**：`market-cli` 随产品仓发布，打包时按检出源码根目录 `pom.xml` 中 `<revision>` 的版本核对平台兼容范围，所以要检出目标实例的发行标签。开发构建没有发行标签时，检出该实例 `GET /api/health` 返回的 `build.sources` 中 `ontoplato` 一项的 `revision` 提交。
- **工具**：Node.js 24 及以上与 pnpm 9。打包应用或组件包时还要构建应用 SDK，因为这两类包要按 SDK 核对组件引用（命令见下文“用 `market-cli` 打包并校验”）。
- **权限**：从应用广场导出应用需要该应用的维护权。在测试实例上试装时，域内成果需要管理操作 `market.change`，身份插件、数据适配器、执行引擎适配器和平台共享组件包需要无域 `superAdmin`。
- **适用范围**：本版本的 `market-cli` 能检查应用、组件包、技能、身份插件、数据适配器和执行引擎适配器六类成果。

## 市场里的成果类型

市场包是一个 ZIP：保留成果原来的格式，另在根目录（或唯一的顶层目录）放一份统一清单 `ontoplato-market.json`。只有技能、身份插件、数据适配器和执行引擎适配器的包可以带唯一的顶层目录；应用包和组件包的统一清单与内容必须直接放在 ZIP 根目录，组件包载荷不要再套一层目录。每类成果的作者交给 `market-cli` 的形式和平台另做的检查如下。

| 类型（`kind`） | 成果 | 安装位置 | 交给 `market-cli` 的形式 | 本类另做的检查 |
| --- | --- | --- | --- | --- |
| `application` | 应用 | 业务域：**应用广场 → 市场** | 只放从应用广场导出的 `package.zip` | 按应用包核对内容，并核对 `provides` 与 `inputs` 和应用实际成员、引用一致 |
| `component-package` | 组件包 | 业务域，或平台共享（**超管控制台 → 市场**） | `market.json` 加 `payload.zip` 或 `payload/` | 载荷 `package.json` 的 `version` 与清单 `version` 相同；`provides` 只能写包内已声明的组件 ID；不能声明 `inputs` |
| `skill` | 技能 | 业务域：**应用广场 → 市场** | `market.json` 加 `payload.zip` 或 `payload/` | 载荷根目录（或唯一子目录）有 `SKILL.md`；`provides` 只能写该技能的名称（`SKILL.md` 的 `name`）；不能声明 `inputs` |
| `identity-plugin` | 身份插件 | 部署：**超管控制台 → 市场** | `market.json` 加 `payload.zip` 或 `payload/` | 包标识的名称段就是插件 ID；`provides` 只能写 `password`、`redirect`、`directory` 或插件 ID；不能声明 `inputs`；插件 JAR 的接口版本清单头与目标版本一致，SPI 恰好声明一个实现类 |
| `data-adapter` | 数据适配器插件 | 部署：**超管控制台 → 市场** | `market.json` 加 `payload.zip` 或 `payload/` | 包标识的名称段就是插件子目录名；`provides` 至少写一个适配器类型，JAR 声明了 `OntoPlato-Adapter-Types` 时两者必须一致；不能声明 `inputs`；接口版本清单头与目标版本一致 |
| `execution-engine-adapter` | 执行引擎适配器 | 部署：**超管控制台 → 市场** | `market.json` 加 `payload.zip` 或 `payload/` | 载荷根目录有 `adapter.json` 与入口 `index.mjs`，打包后位于 `payload/` 下；`adapter.json` 不超过 1 MiB、只含规定字段，`apiVersion` 与目标版本的执行引擎插件接口版本一致；`provides` 恰好一项，等于 `adapter.json` 的 `engineId`；不能声明 `inputs`；不执行包内任何代码 |

单个市场包 ZIP 不超过 512 MiB，解压后的内容总大小不超过 768 MiB；其中在业务域应用广场面板中从文件上传受通用面板上传上限约束（合计不超过 256 MiB），Java 身份插件与数据适配器的展开载荷仍受 `data-engine` 256 MiB multipart 上限约束。

## 统一清单的字段

统一清单 `ontoplato-market.json` 描述包的身份、兼容范围和对外提供的内容。作者写的 `market.json` 就是统一清单去掉 `sourceLevel` 与 `checksum` 两项，这两项由 `market-cli stage` 写入。

| 字段 | 必填 | 含义 |
| --- | --- | --- |
| `id` | 是 | 包标识，格式为 `发布者:类型:名称`，每段由小写字母、数字和单个 `-`、`_`、`.` 连接组成。不含来源级别，同一个包从私有转为公开时标识不变。发布者段标识发布这个包的组织或个人，用自己在各部署之间都不变的稳定写法（如 `acme`），不要用某个业务域或部署的名称：来源仓按完整包标识评审归属，后续版本要沿用同一个包标识，换了就是另一个包。 |
| `kind` | 是 | 成果类型，必须与 `id` 的类型段相同。 |
| `version` | 是 | 规范的 SemVer 版本，如 `1.0.0`。同一个 `id@version` 只能发布一次，发布后不可覆写。 |
| `platformRange` | 是 | 兼容的平台版本范围，使用 SemVer 范围写法，如 `~5.1.0`。只比较平台版本的主、次、修订号，`5.1.0-dev`、`5.1.0-rc.1` 都按 `5.1.0` 判断；这只是粗筛，插件能否加载仍由接口版本裁决。 |
| `title` | 是 | 在市场目录里显示的名称，首尾不能有空白。 |
| `description` | 是 | 在市场目录里显示的说明，首尾不能有空白。 |
| `provides` | 是 | 包对外提供的成员，各类型的写法见上表；应用由导出时生成。 |
| `inputs` | 是 | 安装时要对应的依赖包与现场输入。只有应用包可以非空，导出时按应用实际引用生成，作者只确认每项是必需还是可选；可选输入必须在 `disableWhenMissing` 中写明缺失时停用哪些使用点。其他类型写 `[]`。 |
| `maintainer` | 是 | 维护人，`{ "name": "…", "contact": "…" }`，两项都不能为空。`name` 写负责这个包的人或团队，`contact` 写安装者能找到维护方的渠道，如项目主页、问题跟踪地址或团队邮箱。来源目录展示这一项，提交到公开来源时会写进公开索引，只写可以公开的名称和联系方式。变更维护人在来源仓里改，不需要发新版本。 |
| `sourceLevel` | 由 `market-cli` 写入 | 来源级别 `public` 或 `private`，按 `stage --source` 写入，作者写的值会被覆盖。 |
| `checksum` | 由 `market-cli` 写入 | 载荷校验和 `sha256:…`，按载荷全部文件计算。 |

## 得到应用的市场包

应用的市场包从应用广场导出，导出的 ZIP 已经带有统一清单，不需要另写 `market.json`。

1. **打开导出表单**：用有该应用维护权的账号打开 **应用广场 → 广场**，打开 **我维护的** 开关，在列出的表格里具备可编辑源码的目标应用那一行点 **导出**（无应用构建可编辑源码的应用不显示该按钮）。
2. **确认清单内容**：表单默认给出包标识 `<发布者>:application:<名称>`（发布者段取当前业务域的名称）、版本 `1.0.0`、平台兼容范围 `~<当前平台版本>`，维护人默认是操作者，维护人联系方式没有默认值、必须填写。要提交到来源时，按上文“统一清单的字段”中 `id` 与 `maintainer` 两行改写发布者段和维护人。再逐项确认应用引用的外部输入是必需还是可选，可选输入写明缺失时会停用什么。来源级别默认为私有，提交到公开来源时 `market-cli` 会改写为公开，不需要在这里改。
3. **导出**：点 **导出安装包**，得到的 ZIP 就是要提交的 `package.zip`。

## 得到组件包、技能、身份插件、数据适配器和执行引擎适配器的市场包

这五类成果的原格式不带统一清单，作者为每个版本准备一个包目录，里面只放 `market.json` 和载荷，由 `market-cli stage` 生成带统一清单的市场包。

1. **建包目录**：每个版本一个目录，建议按 `<类型>/<发布者>/<名称>/<版本>/` 组织。目录里只能有 `market.json` 和 `payload.zip`、`payload/` 二者之一；载荷里不能自带 `ontoplato-market.json`。
2. **放入载荷**：
   - **组件包**：组件包根目录的全部文件（`package.json`、组件声明文件和入口文件）。放入前先用面板校验命令的 `--component-package` 或 `--domain-component-package` 参数核对，做法见[应用与工作台](apps-and-workbench.md)。
   - **技能**：技能目录，`SKILL.md` 在载荷根目录或唯一的子目录里。
   - **身份插件**：构建出的插件目录 `<插件 ID>/` 里的文件（插件主 JAR 与运行依赖 JAR），构建方法见[身份插件开发与安装](../identity-plugins/development-and-install.md)。可以再放一份 `identity-plugins.example.yaml`，安装后超管控制台会把它作为登记示例展示，其中 `${大写变量名}` 会列为需要设置的环境变量；带变量的示例怎样试装见该文档的“从市场安装与卸载”。
   - **数据适配器**：构建出的插件子目录里的文件（插件 JAR 与未重打包的驱动 JAR），见[数据适配器插件](data-adapter-plugins.md)。
   - **执行引擎适配器**：适配器的载荷目录，`adapter.json` 与 `index.mjs` 在载荷根下，其余模块、引擎程序和许可证一并放入，不能有符号链接，见[执行引擎适配器开发与安装](execution-engine-adapters.md)。`market-cli` 打包时把载荷放进市场包的 `payload/` 目录并保留文件的可执行位。
   - 身份插件和数据适配器的 JAR 放在载荷根目录，或整体放在唯一的顶层目录里（如 `standard-ldap/`）。用顶层目录时，载荷的全部文件都要在这个目录里，`identity-plugins.example.yaml` 也放进去、与 JAR 同层：平台去掉这一层后只在根目录读取示例，放在其他层的示例不会展示。`market-cli` 生成的市场包保留这一层，把统一清单写在这一层里（`<目录>/ontoplato-market.json`），校验和按层内相对路径计算；平台读取和安装时再去掉这一层。
3. **写 `market.json`**：按上文“统一清单的字段”填写，不写 `sourceLevel` 与 `checksum`。身份插件示例：

   ```json
   {
     "id": "example:identity-plugin:standard-ldap",
     "kind": "identity-plugin",
     "version": "1.0.0",
     "platformRange": "~5.1.0",
     "title": "Standard LDAP",
     "description": "Password sign-in against an LDAP or LDAPS directory.",
     "provides": ["password"],
     "inputs": [],
     "maintainer": { "name": "Example Maintainer", "contact": "https://example.com/contact" }
   }
   ```

应用包也按包目录提交：目录里只放导出的 `package.zip`，不写 `market.json`。

## 用 `market-cli` 打包并校验

`market-cli stage` 一次完成打包和全部校验：扫描包目录，跳过上一版索引里已有的版本，为每个新版本写入来源级别与校验和并按确定性的条目顺序和固定时间戳打成市场包（相同输入在不同时间和时区下产出一致字节与 `sha256`），交给该类型的属主检查原格式，合并出新的来源索引，再按检出源码的平台版本规划依赖。命令在目标版本源码根目录执行。

1. **准备工具**：

   ```bash
   pnpm install --frozen-lockfile
   # 打包应用或组件包时需要
   APPS_SDK_BUILD='{"product":"ontoplato","release":false}' pnpm --filter @ontomato/workbench build:sdk
   ```

2. **准备上一版索引**：本地校验时可以用空索引 `{"source":"public","entries":[]}`（私有来源写 `"private"`）。包声明了依赖其他市场包时，改用该来源当前的正式索引，依赖才能解析；公开来源的正式索引在 `https://raw.githubusercontent.com/ontomato-ai/ontoplato-plugins/market-index/index.json`。必需的依赖包要已在索引里或与本包同批提交；公开来源的包只能依赖公开来源的包，私有来源的包还可以依赖公开来源的包。
3. **执行打包与校验**：`--packages` 指向放包目录的根目录，`--out-dir` 指向输出目录：

   ```bash
   node --import ./packages/contracts/node_modules/tsx/dist/loader.mjs \
     packages/workbench-server/src/services/market/market-cli.ts stage \
     --source public \
     --packages /path/to/market/packages \
     --previous /path/to/previous-index.json \
     --out-dir /path/to/staged
   ```

   私有来源改为 `--source private`，并且必须再加 `--public-index <公开索引>`：同一个完整包标识不能同时在两个来源有未归档版本，`id@version` 也不能和公开来源撞号。来源仓用 `--changes <changes.json>` 一并应用维护人变更和版本归档。
4. **查看结果**：退出码为 `0` 时，标准输出列出本次生成的每个包（`id`、`version`、制品路径 `path` 与 `sha256`），输出目录里有新的 `index.json`、`artifacts/<制品路径>`（即 `market-<key>/package.zip`，私有来源为 `market-<key>/1.0.0/package.zip`）和逐行列出包标识、版本、制品路径的 `artifacts.tsv`。

只为 **从文件安装** 打包、不提交到任何来源时，用 `--source private`，`--public-index` 给公开来源的正式索引；离线时可以给空的公开索引 `{"source":"public","entries":[]}`，但这样不会核对与公开来源撞号。来源级别随包写进清单，从文件安装时不检查它；装上后它只影响两处：**已安装** 列表的“来源”列显示“公开”或“私有”；平台升级预检找兼容的新版本时，公开级别的包只在公开来源里找，私有级别的包在私有和公开来源里都找。用 `--source public` 打的包从文件装上后显示为“公开”，与它的实际来历不符。

同一个市场包要确认在另一个平台版本上能否安装，可对输出的索引执行 `plan`：

```bash
node --import ./packages/contracts/node_modules/tsx/dist/loader.mjs \
  packages/workbench-server/src/services/market/market-cli.ts plan \
  --source public --index /path/to/staged/index.json \
  --id example:identity-plugin:standard-ldap --version 1.0.0 \
  --platform 5.1.0 --scope deployment
```

`--platform` 填目标实例的平台版本：取该实例 `GET /api/health` 返回的 `build.version`，或目标版本源码根目录 `pom.xml` 的 `<revision>`。必须是 SemVer 版本，只比较主、次、修订号，`5.1.0-dev`、`5.1.0-rc.1` 与 `5.1.0` 结果相同。`--scope` 填 `deployment`（身份插件、数据适配器、执行引擎适配器、平台共享组件包）或 `domain`（应用、技能、域组件包）；传入该包类型不支持的 `--scope` 时命令会报错并列出允许的作用域。私有来源的包依赖公开来源的包时，以 `--source private` 执行并再加 `--public-index <公开索引>`。输出给出需要一起安装的依赖包和现场输入；平台版本不在兼容范围内时报错。`market-cli verify-download` 用于发布流水线核对上传后下载回来的制品与索引一致。

## 提交到公开来源

公开来源是公开插件仓 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins)，客户部署默认只连这一个来源。提交方式是向该仓的 `market/packages/` 加一个包目录（应用只放 `package.zip`，其他类型放 `market.json` 与载荷）并发起拉取请求；评审合入后由该仓的发布流水线运行 `market-cli stage`、发布制品并更新索引。

- 目录约定、评审要求、发布流水线、维护人变更、版本归档以及私有转公开的步骤，以该仓 README 的「Public Market」一节为准。
- 该仓用 `market/product-ref` 固定的产品版本运行 `market-cli`：包的 `platformRange` 要覆盖这个版本，该版本还不能检查的成果类型会被拒绝。提交前用同一个产品版本在本地执行一次 `stage`。

## 提交到私有来源

私有来源用于只在自己组织内部分发的包。它由一个受评审保护的来源仓和一个只读的制品存储组成，平台只从固定地址读取索引和制品。

1. **准备制品存储**：存储要能在固定地址提供 `index.json`，在 `<制品基址>/<制品路径>` 提供每个 `package.zip`（制品路径即索引里的 `artifact.path`，形如 `market-<key>/1.0.0/package.zip`），并接受请求头 `DEPLOY-TOKEN` 中的只读令牌。索引地址与制品基址必须同源；平台跟随跳转到其他来源时不携带令牌。GitLab 的通用软件包仓库（Generic Package Registry）可以直接满足：软件包名为 `market-<key>`，版本为 `1.0.0`，文件名为 `package.zip`。已发布的版本不可覆写，存储要设置为拒绝同名重复上传。
2. **在来源仓里提交包**：来源仓沿用与公开插件仓相同的 `market/packages/` 包目录与 `market/changes.json` 写法，每次提交经评审合入。
3. **发布**：合入后由来源仓流水线依次执行：取当前私有索引与公开索引，运行 `market-cli stage --source private --public-index <公开索引> --changes market/changes.json --out-dir <输出目录>`；按 `artifacts.tsv` 把每个制品上传到它的制品路径；下载回来用 `market-cli verify-download --source private` 核对；全部通过后再用新的 `index.json` 替换索引。
4. **让部署读取私有来源**：给 `workbench` 服务设置以下环境变量，令牌只以只读文件挂载进 `workbench` 容器，不写进 `.env`、日志或镜像：

   | 环境变量 | 含义 |
   | --- | --- |
   | `ONTOPLATO_MARKET_PRIVATE_INDEX_URL` | 私有索引 `index.json` 的地址 |
   | `ONTOPLATO_MARKET_PRIVATE_ARTIFACT_BASE_URL` | 制品基址，与索引地址同源 |
   | `ONTOPLATO_MARKET_PRIVATE_TOKEN_FILE` | 容器内只读令牌文件的路径 |

   三项要一起配置，缺任何一项或地址不同源时，市场目录会把私有来源标为配置无效，公开来源和已安装的包不受影响。例如在部署目录新建只给 `workbench` 用的编排覆盖文件，并在 `.env` 的 `COMPOSE_FILE` 中叠加它：

   ```yaml
   services:
     workbench:
       environment:
         ONTOPLATO_MARKET_PRIVATE_INDEX_URL: https://git.example.com/api/v4/projects/1/packages/generic/market-index/1.0.0/index.json
         ONTOPLATO_MARKET_PRIVATE_ARTIFACT_BASE_URL: https://git.example.com/api/v4/projects/1/packages/generic/
         ONTOPLATO_MARKET_PRIVATE_TOKEN_FILE: /run/secrets/market-private-token
       volumes:
         - ./secrets/market-private-token:/run/secrets/market-private-token:ro
   ```

   修改后执行 `docker compose up -d --wait workbench` 重建 `workbench` 容器。

## 验证

1. `market-cli stage` 退出码为 `0`，标准输出的 `artifacts` 列出本次要发布的每个 `id` 与 `version`。
2. 在测试实例上用生成的 `artifacts/<制品路径>` 试装：业务域成果在 **应用广场** 页头点 **从文件安装**；身份插件、数据适配器、执行引擎适配器和平台共享组件包在 **超管控制台 → 市场** 点 **从文件安装**。身份插件按[身份插件开发与安装](../identity-plugins/development-and-install.md)的“从市场安装与卸载”登记、重启并核对状态，要试卸载的也按那里的步骤；数据适配器安装后按页面提示重启 `data-engine`；执行引擎适配器安装后重启 `agent-runtime`，按[执行引擎适配器开发与安装](execution-engine-adapters.md)核对运行态并在智能体里选用。以运行态显示为刚装的版本为准。
3. 来源发布后，在已连接该来源的实例上打开 **应用广场 → 市场 → 可安装** 或 **超管控制台 → 市场**，能搜到该包标识和新版本。

## 撤回与排错

- **撤回**：已发布的版本不能删除或覆写。版本有问题时，在来源仓的 `market/changes.json` 中把它加入 `archive` 归档，再用新版本号发布修正版；归档版本对已安装的部署仍可下载，但不再被默认选中。
- **排错**：
  - **`The package does not support this platform version`**：`platformRange` 不包含运行 `market-cli` 的源码版本。核对检出的是目标版本，或调整兼容范围。
  - **`Original format check for <kind> is not registered`**：运行 `market-cli` 的产品版本还不能检查这一类成果，通常是检出的源码或来源仓固定的产品版本较旧。
  - **`Market version is already published: <id>@<version>`**：该版本已在本来源或公开来源发布，改用新的版本号。
  - **`Market package <id> has unarchived versions in both market sources`**：同一个完整包标识在两个来源都有未归档版本。转换来源前先归档原来源的全部版本，步骤见公开插件仓 README。
  - **`Package kind application in <目录> must be submitted as package.zip without market.json`** 或 **`Package kind <kind> in <目录> must use market.json with payload.zip or payload/`**：提交形式与类型不符，应用只放 `package.zip`，其他类型放 `market.json` 与载荷。
  - **`Package directory <目录> must contain only market.json and either payload.zip or payload/`**：包目录里有多余文件，或同时放了 `payload.zip` 和 `payload/`。
  - **`Private market staging requires the public index`**：私有来源打包缺少 `--public-index`。
  - **身份插件或数据适配器的接口版本、SPI 报错**：插件 JAR 的清单头或 SPI 文件不符合目标版本，按[身份插件开发与安装](../identity-plugins/development-and-install.md)或[数据适配器插件](data-adapter-plugins.md)重新构建。
  - **执行引擎适配器报 `Incompatible execution engine API version`、`Missing required payload/adapter.json`、`Missing required payload/index.mjs` 或 `Manifest provides [...] must strictly equal [...]`**：`adapter.json` 的接口版本不是目标版本的、载荷根下缺少声明或入口，或 `provides` 与 `engineId` 不一致，按[执行引擎适配器开发与安装](execution-engine-adapters.md)修正。

## 相关文档

- [应用与工作台](apps-and-workbench.md) — 从目录或文件安装、升级、卸载市场包，以及市场来源的读取方式。
- [身份插件开发与安装](../identity-plugins/development-and-install.md) — 身份插件的开发、构建与登记。
- [数据适配器插件](data-adapter-plugins.md) — 数据适配器插件的目录布局与接口版本。
- [执行引擎适配器开发与安装](execution-engine-adapters.md) — 执行引擎适配器的接口、测试、安装与选用。
