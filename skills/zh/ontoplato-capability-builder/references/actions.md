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

定义写法：顶层写 `name`、`description` 与内嵌的 `function`；操作既有对象的动作写 `target: {className, keyParameter}`（`keyParameter` 是 `function.parameters` 里声明为 `TYPE_STRING` 的参数），创建新对象的动作不写 `target`。`function.operation` 为 `OPERATION_WRITE`；函数包按[编写函数包](../SKILL.md#编写函数包)编写，路径不带 `outputs/` 前缀，入参从 `query_runtime.parameters` 读取。编排 Praxis 流程的动作，先读 `ontoplato-workflow-admin` 技能的 `references/praxis-helpers.md`；平台注入的 `ONTOMATO_CALLER_TK` 绝不写入参数、日志、本体对象或返回值。若动作需要访问外部或企业内网 HTTP/HTTPS 服务，必须沿用运行时注入的 `HTTP_PROXY`/`HTTPS_PROXY` 环境变量，严禁在代码中显式关闭代理（例如 `urllib.request.ProxyHandler({})`、`requests` 的 `trust_env=False` 或 `proxies={}`）——沙箱内无直连外网路由且平台不做透明拦截；未限定 HTTP 方法的放行规则按 `CONNECT` 原样转发 HTTPS，代码自带私有 CA（`cafile` / `verify`）校验照常生效。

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
