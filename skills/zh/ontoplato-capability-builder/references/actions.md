# 生成会话之外保存、试跑与发布 Action

使用本技能脚本 `node <this-skill>/scripts/capability.mjs action <command>`，按用户要求执行到相应阶段：

1. **保存草稿**。先用 `action context` 查当前写助手签名，再用 `action save @action.json` 保存。根据当前状态选择 ID。

   - 新建或改写已发布动作的代码时，省略 `id` 和 `function.id`，把保存返回的新动作 ID 用于试跑。已发布动作的代码文件被冻结，即使写入的对象类没变也不能覆盖。
   - 修改已有草稿时使用该草稿的 ID。已发布动作只改名称等允许修改的元数据时可沿用原 ID，核对回执中的状态，不把它当作新草稿。
2. **沙箱试跑**：`action trial <id> --sample @sample.json --parameters '{"org_id":"e2e-org-1","name":"新名称"}'`；`passed` 为 `false` 时命令非零退出。
3. **发布**。需要上线时执行 `action publish <id>`。仅在要求停用时执行 `action retire <id>`，保留历史记录。

## 选择试跑样例

为每个涉及读写的类准备 `sample.objDatas`，用真实技术名。在 `parameters` 给出能命中样例的参数。已有对象要覆盖目标主键、业务前提和应当变更的记录；创建型动作省略 `target`，仍需目标类样例以建立沙箱表结构。时间戳样例格式为 `yyyy-MM-dd HH:mm:ss`。纯计算且不读写数据的动作才可省略样例。

用 `action get <id>` 看解释、试跑和发布状态。写入范围由平台解读，不手填。解释没有覆盖实际写入时，检查代码与 `explanationError`，按需运行 `action re-explain --id <id>`。

## 智能体对话中执行文件型 Action

用户在当前对话附带的文件由运行时放在 `inputs/` 下，并在附件说明中给出确切路径。从 `work/` 目录执行命令时，在路径前加 `../`。执行已发布、当前用户获准调用的 Action 时，将文件路径通过 `--file` 传给 `action execute`；多个文件按 `TYPE_FILE` 参数声明顺序排列。宿主仍执行 Action 授权、文件大小与参数校验，并以当前会话调用者身份处理上传。不要从其他会话、磁盘猜路径，也不要读取或转发调用者凭据。

```bash
node <this-skill>/scripts/capability.mjs action execute <actionId> '{"space_id":"space-1","title":"Uploaded guide","idempotency_key":"upload-1"}' --file ../inputs/guide.md
```

定义写法：顶层写 `name`、`description` 与内嵌的 `function`；操作既有对象的动作写 `target: {className, keyParameter}`（`keyParameter` 是 `function.parameters` 里声明为 `TYPE_STRING` 的参数），创建新对象的动作不写 `target`。`function.operation` 为 `OPERATION_WRITE`；函数包按[编写函数包](../SKILL.md#编写函数包)编写，路径不带 `outputs/` 前缀，入参从 `query_runtime.parameters` 读取。编排 Praxis 流程的动作，先读 `ontoplato-workflow-admin` 技能的 `references/praxis-helpers.md`；平台在宿主侧绑定交互登录令牌或后台 API Key，并向沙箱注入当次执行专用的 `ONTOMATO_CALLER_TK` 回调令牌，该令牌和任何原始调用凭据都绝不写入参数、日志、本体对象或返回值。若动作需要访问外部或企业内网 HTTP/HTTPS 服务，必须沿用运行时注入的 `HTTP_PROXY`/`HTTPS_PROXY` 环境变量，严禁在代码中显式关闭代理（例如 `urllib.request.ProxyHandler({})`、`requests` 的 `trust_env=False` 或 `proxies={}`）——沙箱内无直连外网路由且平台不做透明拦截；未限定 HTTP 方法的放行规则按 `CONNECT` 原样转发 HTTPS，代码自带私有 CA（`cafile` / `verify`）校验照常生效。

## 写入知识库

写 Action 可用 `query_runtime.knowledge_upload(...)` 上传 `TYPE_FILE` 暂存文件，用 `query_runtime.knowledge_bind_attribute(...)` 把已有知识文档绑定到单个对象实例属性，或用 `query_runtime.knowledge_append_attribute(...)` 向该已绑定生效文档追加一个 Markdown 章节。宿主保留调用人身份并检查对象、属性、知识空间与文档权限；Action 代码不得读取或转发凭据。知识文档写入与本体写入没有共用事务，重试必须保持幂等。Action 试跑返回模拟知识回执，不会写入真实知识空间。签名与返回语义见[函数包规范](function-package.md#bind-and-append-to-an-object-attributes-knowledge-document)。

## 作为 Interface 动作契约的具体实现

Interface 的动作契约与具体 Action 分开维护：

- Interface 的 `interfaceDefs[].actionDefs` 声明动作名、必填性和参数契约；
- 实现类的 `interfaceImplementations[].actions` 把 `actionDef` 名映射到具体 Action ID；
- Action JSON 本身不包含“实现某个 Interface 方法”的字段。映射属于 ontomap，由建模流程或 Interface 维护页保存。

一个 Action 要被映射为 Interface 动作实现，必须满足：

1. `function.operation` 为 `OPERATION_WRITE`，且在调用目标为正式环境时已发布。
2. 审批模式为自动执行；需要人工审批或双人审批的 Action 不能映射。
3. 不声明 `TYPE_FILE` 参数。
4. `function.parameters` 第一项固定为 `{"name":"objectKey","type":"TYPE_STRING"}`；`objectKey` 允许为 `null` 或 `None`。是否允许空键由实现 Action 的 Python 业务逻辑决定，例如新增对象时可以没有既有主键。
5. 其余参数的名称、类型和顺序与对应 `actionDef.parameters` 完全一致；当前不支持额外参数映射。

外层 Action 需要按 Interface 契约分派到实现类时，在 Python 代码中使用：

```python
from query_runtime import callInterface, parameters

result = callInterface(
    "Facility",
    "ensureAlert",
    "airport",
    object_key=None,
    arguments={"severity": parameters["severity"]},
)
created = result.get("answer")
```

- `interface_key`、`action_key`、`class_name` 必须非空，分别对应 Interface 名、`actionDefs` 名和实现类的技术类名。
- `object_key` 单独传递，类型为字符串或 `None`；`arguments` 只包含除 `objectKey` 之外的契约参数，必须提供全部参数名，不能把 `objectKey` 放进 `arguments`。
- 平台解析出映射的具体 Action 后，通过正常 Action 执行链路运行；内层 Action 保留自己的执行权限、发布状态、前置条件、冻结写入范围、sandbox/trial 目标、超时和审计，外层 Action 不会自动获得内层写入权限。
- 宿主回调桥会在内层 Action 的 Praxis 调用中保留原调用凭据（交互登录令牌或后台 API Key），且不会把原始凭据暴露给 Action 代码；不要从环境变量读取、打印或手工转发 `ONTOMATO_CALLER_TK`/凭据请求头。
- 只允许在 Action 执行上下文中调用，MetricView 与读函数不能调用 `callInterface`。
- 递归调用环会被拒绝，最多允许 8 层嵌套。
- 跨 Action 没有共用事务。某一步失败会让整个 Action 返回失败，但此前已经提交的外层或内层写入不会自动回滚；创建型逻辑需要自己保证幂等。
- 代码解释使用 `CALL_INTERFACE` 段，填写 `interfaceKey`、`actionKey` 和可选 `className`。派生定义的 `affects` / `objects` 不会把内层 Action 的具体写入类并入外层 Action 的写入范围。

调试底层源语时，HTTP 请求体为：

```json
{
  "interfaceKey": "Facility",
  "actionKey": "ensureAlert",
  "className": "airport",
  "objectKey": null,
  "arguments": {
    "severity": "high"
  }
}
```

对应端点为 `POST /writeFunctionOperation/callInterface`。`query_runtime.callInterface` 返回内层执行数据，包含 `result`（原始 JSON 字符串）、`affects` 和 `spendTime`；若 `result` 内是含 `answer` 的 JSON 对象，返回值同时带解析后的 `answer`，例如读取新建对象的 `objectKey`。

完整样例（类名与字段名换成 `schema` 返回的真实名称）：

```json
{
  "name": "update_org_name",
  "description": "按主键更新组织名称",
  "target": {
    "className": "org",
    "keyParameter": "org_id"
  },
  "function": {
    "name": "update_org_name_fn",
    "description": "更新组织名称",
    "operation": "OPERATION_WRITE",
    "parameters": [
      {
        "name": "org_id",
        "type": "TYPE_STRING",
        "description": "组织主键"
      },
      {
        "name": "name",
        "type": "TYPE_STRING",
        "description": "新组织名称"
      }
    ],
    "files": [
      {
        "path": "main.py",
        "content": "# ontomato-python:2\nfrom query_runtime import parameters, update\n\nupdate(\"org\", {\"name\": parameters[\"name\"]}, {\"field\": \"id\", \"operator\": \"=\", \"value\": parameters[\"org_id\"]})\nprint(\"updated\", parameters[\"org_id\"])\n"
      }
    ]
  }
}
```

试跑样本（`--sample`）为沙箱里各类的样例行；向量样本项写 `{className, objectId, attrName, text}`：

```json
{
  "objDatas": [
    {
      "className": "org",
      "rows": [
        {
          "id": "e2e-org-1",
          "name": "Sample org"
        }
      ]
    }
  ],
  "relDatas": [],
  "vectorDatas": []
}
```
