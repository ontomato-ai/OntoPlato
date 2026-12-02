# 快速入门

手里已经有一套运行中的 OntoPlato 实例，想确认 Agent 能连上平台、读到本体结构并查出业务数据时，按本页跑通一次只读验证。

<a name="before-you-start"></a>

## 准备技能包与访问凭据

1. **找部署或实施人员确认三件事**：带部署路径前缀的网关访问地址、要访问的目标域（域里需已配好本体和数据源），以及当前 OntoPlato 的版本标签或提交号。如果还没有实例，先按[安装](deployment/install.md)部署一套。
2. **获取配对版本的 `ontoplato-query` 技能包**：可直接通过 `npx skills add https://github.com/ontomato-ai/OntoPlato/tree/main/skills/zh --skill ontoplato-query` 安装中文版（英文版用 `.../skills/en`），也可以在运行实例的 **本体管理器 → 能力层 → 技能** 导出 `ontoplato-query` 完整技能 ZIP，或从本仓检出对应版本的 [`skills/zh/ontoplato-query/`](../../skills/zh/ontoplato-query/SKILL.md) 完整目录（不要只拷单个脚本）。把技能目录的绝对路径设为环境变量 `ONTOPLATO_QUERY_SKILL_DIR`。本机需要 **Node.js 24 或更高版本**，下面的命令都在 Agent 的工作区根目录执行。
3. **准备目标域凭据和网关地址**：请目标域的域管理员打开 **权限管理 → 成员**，找一个对目标类和字段有读取权限的成员。如果该成员还没有 API Key，点进成员详情，在 **更多 → 生成 API 密钥** 里签发一个，把密钥存入 Agent 环境的 `ONTOMATO_API_KEY`。如果手里已经有这个域的有效登录令牌，也可以改用 `ONTOMATO_TK`。接着把含部署路径前缀的完整网关地址设为 `ONTOMATO_URL`（须包含完整协议、端口以及 `.env` 中的 `PUBLIC_BASE_PATH` 部署前缀，例如 `http://<服务器地址>:3000`）。需要绕过网关单独指定本体服务地址时，见 [`ontoplato-query` 技能说明](../../skills/zh/ontoplato-query/SKILL.md)。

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

返回结果包含 `classes`（类与属性定义）和 `relationships`（关系定义）。从该类的 `attrs` 列表里，看 `type` 挑一个当前账号有权读取的标量属性，把它的 `name` 设为环境变量 `FIELD_NAME`，读取最多 5 个不重复的样例值：

```sh
node "$ONTOPLATO_QUERY_SKILL_DIR/scripts/ontomato.mjs" distinct-values "$CLASS_NAME" "$FIELD_NAME" --limit 5
```

## 确认结果与排错

- **正常结果**：三条命令的退出码都是 `0`。最后一步会返回 `values`（样例值列表，可以为空，说明在当前权限范围内暂无匹配记录）、`displayedCount`（返回条数）和 `truncation`（是否被截断）。对外交付结果时，要明确说明这是采样值，并保留响应里的截断标记，不要把样例当全量。
- **报错排查**：先看命令的错误输出。连不上或认证失败，检查 `ONTOMATO_URL` 是否漏了部署前缀、凭据是否过期以及是否属于目标域；提示找不到类或字段，核对当前域是否选对、本体结构是否已配置好，以及所用成员有没有对应类和字段的读取权限。

验证跑通后，要写条件查询、自然语言问数或复用已发布指标，继续看[查询与指标](capabilities/query-and-metrics.md)。
