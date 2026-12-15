# 快速入门

手里已经有一套运行中的 OntoPlato 实例，想确认 Agent 能连上平台、读到本体结构并查出业务数据时，按本页跑通一次只读验证。

希望先通过完整业务问题理解本体、证据追溯、能力复用与权限治理，请阅读[入门体验](manufacturing-demo.md)；示例数据可由管理员预先准备。

<a name="before-you-start"></a>

## 准备技能包与访问凭据

1. **找部署或实施人员确认两件事**：带部署路径前缀的网关访问地址，以及要访问的目标域（域里需已配好本体和数据源）。如果还没有实例，先按[安装 OntoPlato](deployment/install.md)部署一套。
2. **安装 OntoPlato 技能（含 `ontoplato-query`）**：登录运行中的 OntoPlato 实例，打开 **本体管理器 → 能力层 → 技能**，点击页面头部的 **下载外部 Agent 技能包**（按需切换中文或英文，也可按需勾选同时生成本人 API Key）下载当前实例全套内置 `ontoplato-*` 技能压缩包，解压到外部 Agent 的技能目录（如 Claude Code 的 `.claude/skills/` / `~/.claude/skills/`，或 Codex 的 `.agents/skills/` / `~/.agents/skills/`），保持每个技能目录以技能 ID 命名（如 `ontoplato-query`，不要只拷单个脚本）；包根目录已附带一份预填好本实例地址的 `application.yml`，解压后该目录下所有内置技能共用这一份配置。也可在该页单独导出 `ontoplato-query` 技能 ZIP。在可联网环境下，也可用备用命令 `npx skills add https://github.com/ontomato-ai/OntoPlato/tree/main/skills/zh --skill ontoplato-query` 安装（英文版用 `.../skills/en`；该方式装到的是 `main` 分支上的版本，首次连接实例后会自动同步）。脚本每次带凭据连接实例时，会把本机已装、与实例上版本不一致的 OntoPlato 内置技能整包换成实例上的版本，技能目录里自己填写的 `application.yml` 保留不动；当前命令所用的技能被换掉时，命令会停下并提示重读该技能的 `SKILL.md` 后重新执行。把 `ontoplato-query` 技能目录的绝对路径设为环境变量 `ONTOPLATO_QUERY_SKILL_DIR`。本机需要 **Node.js 24 或更高版本**，下面的命令都在 Agent 的工作区根目录执行。
3. **准备目标域凭据和网关地址**：若第 2 步下载技能包时已勾选同时生成本人 API Key，解压出的 `application.yml` 里已填好 `envUrl` 和 `apiKey`，可直接跳到下一步运行命令；若下载时未勾选，或通过 `npx skills add` 安装，请把凭据补充到 `application.yml` 或环境变量中。获取 API Key 的方式：用一个对目标类和字段有读取权限的成员账号登录目标域，点左下角头像打开账号菜单，选 **API Key → 新建 API Key**，填写用途名称后创建（明文只在创建时显示一次），填入 `application.yml` 的 `apiKey` 或存入 Agent 环境的 `ONTOMATO_API_KEY`。该成员无法自己登录时，可请目标域的**域管理员**在 **权限管理 → 成员** 勾选该成员，用 **批量生成并导出 API Key** 为他签发。如果手里已经有这个域的有效登录令牌，也可以改用 `ONTOMATO_TK`。未通过平台下载技能包时，还需把含部署路径前缀的完整网关地址设为 `ONTOMATO_URL`（须包含完整协议、端口以及 `.env` 中的 `PUBLIC_BASE_PATH` 部署前缀，例如 `http://<服务器地址>:3000`，脚本会自动推导 `<ONTOMATO_URL>/api/data-query`）。需要单独指定本体服务地址（`ONTOMATO_ONTOLOGY_URL`）时，见本仓 `skills/zh/ontoplato-query/SKILL.md`。

<a name="discover-a-class-and-read-a-value"></a>

## 查出对象类并读取样例值

先列出当前身份在目标域里有权查询的对象类：

```sh
node "$ONTOPLATO_QUERY_SKILL_DIR/scripts/ontomato.mjs" classes
```

命令会返回一个 JSON 数组，每一项对应一个对象类。从中挑一个你想查的类，把它的 `name` 设为环境变量 `CLASS_NAME`，再查这个类的结构：

```sh
node "$ONTOPLATO_QUERY_SKILL_DIR/scripts/ontomato.mjs" schema "$CLASS_NAME"
```

返回结果包含 `classes`（类与属性定义）和 `relationships`（关系定义）。从该类的 `attrs` 列表里，挑一个**已启用、类型为 `varchar` 或 `text`、且当前账号具备明细或统计分组权限**的属性（日期、数值等非文本列，以及未授权的文本列会被 `distinct-values` 拒绝），把它的 `name` 设为环境变量 `FIELD_NAME`，读取最多 5 个不重复的样例值：

```sh
node "$ONTOPLATO_QUERY_SKILL_DIR/scripts/ontomato.mjs" distinct-values "$CLASS_NAME" "$FIELD_NAME" --limit 5
```

## 确认结果与排错

- **正常结果**：三条命令的退出码都是 `0`。最后一步会返回 `values`（样例值列表）、`displayedCount`（返回条数）和 `truncation`（截断信息）。只有当 `values` 为空且 `truncation` 为空时，才说明当前权限范围内没有匹配值；若 `truncation` 非空，即使 `values` 为空也属于截断结果，不能据此断言无数据。对外交付结果时，要明确说明这是采样值，并保留响应里的截断标记，不要把样例当全量。
- **报错排查**：先看命令的错误输出。连不上或认证失败，检查 `ONTOMATO_URL` 是否漏了部署前缀、凭据是否过期以及是否属于目标域；提示找不到类、字段或属性不支持枚举，核对当前域是否选对、本体结构是否已配置好、所选字段是否为已启用的 `varchar`/`text` 类型，以及所用成员有没有对应类的访问权限和该字段的明细或统计分组权限。

验证跑通后，要写条件查询、自然语言问数或复用已发布指标，继续看[查询与指标](capabilities/query-and-metrics.md)。
