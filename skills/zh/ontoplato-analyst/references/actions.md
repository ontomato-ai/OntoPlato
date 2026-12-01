# 办理单据与执行动作

`run` 执行流程中的一个步骤，`pending` 查看当前轮到自己的待办。两者都严格遵循平台授权边界：被拒绝时会明确指出拒绝层级，帮助调用方决定是联系管理员、等待还是修正单据。

## 执行器校验顺序

| # | 校验层 | 拒绝信息 | 含义 | 处理方式 |
|---|---|---|---|---|
| 1 | 动作执行授权 | `No role grants this action` | 当前角色没有有效的直接授权或生效流程授权 | 检查角色与生效流程版本 |
| 2 | 声明目标对象 | Target not readable or outside granted scope | 声明的目标对象须在行权限可见且位于授权范围内 | 核对对象主键、角色与授权范围 |
| 3 | 业务前置条件 | `Action preconditions are not met: <reasons>` | 单据当前状态不满足动作前置条件 | 阅读动作作者给出的具体原因 |

草稿或未激活流程不授予任何权限；只有激活版本才会写入授权。

## `pending`

只读命令：按已记录来源执行生效流程的已发布待办指标，由服务端匹配当前步骤、步骤授权与调用人的行权限。客户端不自行拼查询，也不接收身份参数。

```bash
node <this-skill>/scripts/ontomato.mjs pending
node <this-skill>/scripts/ontomato.mjs pending --flow 开虚机申请审批 --limit 50
```

返回示例：

```json
{"source":"metric","metric":"我的待办 · 开虚机申请审批","revision":"3","count":1,
 "rows":[{"id":"VM-1","current_node":"部门领导审批","status":"待办"}]}
```

`source` 固定为 `metric`。涉及多条流程时，`items` 按流程 ID 分组。0 行代表合法的空结果；缺少查询定义则会明确报错而非返回空列表。

## `run`

```bash
node <this-skill>/scripts/ontomato.mjs run act_vm_dept_approve @params.json
node <this-skill>/scripts/ontomato.mjs run act_vm_dept_approve '{"run_id":"VM-1","result":"approved"}'
```

成功输出：

```json
{"ok":true,"actionId":"act_vm_dept_approve","result":{"completed":true},"spendTimeMs":812}
```

写动作的程序输出会被替换为 `{"completed":true}`；实际变化以业务单据本身为准，请通过 `pending` 或查询回读确认。

拒绝输出（退出码 1）：

```json
{"ok":false,"actionId":"act_vm_dept_approve",
 "error":"Business precondition failed: 这一步还没轮到",
 "raw":"Action preconditions are not met: 这一步还没轮到"}
```

## 禁止绕过拒绝

- **不要传身份参数**：执行器以已认证主体为准，在业务参数里塞用户 ID 不会改变你的身份。
- **不要因“还没轮到你”反复换参重试**：单据状态已流转或未到该步，换参不会改变事实。
- **不要把拒绝当成空结果**：“无权执行”与“当前无待办”含义截然不同。
- **不要用 `run` 试探步骤是否存在**：请用 `pending` 或查询，`run` 会触发写入。
