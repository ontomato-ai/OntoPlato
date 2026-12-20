# 建模草稿契约（声明式草稿 → 编译预览 → 落库）

这份参考说明**建模意图怎么写下来**、**编译器会怎么判**、**报错怎么读**。
事实源：`docs/architecture/2026-10-01-建模草稿与编译器口径.md`；
实现：`backend/services/ontology_modeling_draft.py`（草稿/诊断/diff）、
`backend/services/manual_modeling_canvas.py`（编译器：`_build_plan` / `commit_canvas_modeling`）。

## 为什么要有草稿这一层

本体的写入是**业务事实**：一次工具往返只能写一个对象或一批属性，写错了要反向修。
而"哪些表合成一个对象、叫什么名字、哪些字段拆出去"这类**判断**才值得花模型调用。
草稿层把两者分开：**判断写进草稿（一次一整批、可 diff、可重放、跨轮可增量）**，
搬运与一致性交给确定性编译器。手动建模画布用的是**同一份契约**——
画布上拖出来的东西和草稿是同一个格式，两边可以互相接手。

## 草稿体

> **机械可直映的表不用手写**：前置扫描判为 `mechanical_direct` 的表可以直接**确定性生成**草稿
> （表名 → 对象技术键、表注释 → 对象中文名、字段注释 → 属性中文名、主键 → 身份字段，
> 字段带可回读的来源绑定），按对象键段内合并进同一份草稿。系统字段按本轮业务目标取舍，
> 关掉时被排除的字段会如实回报。你只需要为**需要判断**的表手写草稿。

```jsonc
{
  "objects": [
    {
      "class_name": "purchase_order",     // 对象技术键；缺省用 table_name 推导
      "name_zh": "采购订单",
      "name_en": "purchase_order",        // 缺省取 class_name
      "domain": "procurement_management", // 业务域键（也可只写 domains[]）
      "table_name": "purchase_order",     // 主来源表
      "existing": false,                  // 复用本体已有对象时置 true
      "identity_rule": { },               // 可选；不给则按 is_identity 属性推导
      "source_refs": [ { "datasource_id": 360, "table_name": "purchase_order" } ],
      "attributes": [
        {
          "name_en": "order_no",          // 属性技术键（落库的 attr_key）
          "name_zh": "订单号",
          "is_identity": true,
          "governance_type": "varchar",   // 缺省取来源字段类型
          "existing_attr_key": "",        // 改已有属性时填它原来的技术键（改名不算新增）
          "generation_spec": { },         // 派生态：{strategy:"derived", expression, rule}
          "source_field_refs": {          // 必填：草稿只写有来源的字段
            "datasource_id": 360,
            "table_name": "purchase_order",
            "field_name": "order_no",
            "mapping_type": "direct"
          }
        }
      ]
    }
  ],
  "domains": [ { "domain_key": "procurement_management", "name_zh": "采购管理" } ],
  "include_relationships": true,          // 是否按来源表外键顺带推导关系（默认 true）
  "scope_hash": ""                        // 建模范围哈希；留空按项目当前范围
}
```

- **来源绑定是硬要求**：没有 `source_field_refs` 的属性会在编译期被判错，**不会静默丢掉**。
- **派生属性**：先填来源字段，再在 `generation_spec` 里写 `strategy="derived"` 与表达式；
  落库会被属性契约校验，非法就整批报错，不会写坏。
- **增量补充**：同一份草稿反复保存 = 修订（revision 递增）。默认**段内合并**
  （对象按 `class_name`/`table_name`、域按 `domain_key`），后一轮只带自己那几个对象即可。

## 编译诊断（错误码与处理）

编译预览给出 `errors[]`（阻断）与 `warnings[]`（默认也阻断，除非显式接受裁剪）。
每条都带 `level` / `code` / `path` / `message`，`path` 形如 `objects[2].attributes[5]`。

**结构性错误（`errors`，草稿自己写错了）**

| code | 含义 | 怎么改 |
|---|---|---|
| `E_EMPTY_DRAFT` | 草稿里既没有对象也没有域 | 至少给一个对象桶或一个域 |
| `E_OBJECT_NO_IDENTITY` | 对象既没有 `class_name` 也没有 `table_name` | 补技术键或来源表 |
| `E_DUPLICATE_OBJECT` | 同一对象在草稿里出现两次 | 合并成一个对象桶（消息里给了第一次出现的 path） |
| `E_ATTRIBUTE_NO_NAME_EN` | 属性缺英文技术名 | 补 `name_en` |
| `E_ATTRIBUTE_NO_SOURCE` | 属性没有绑定来源字段 | 补 `source_field_refs`（派生属性也要先有来源） |
| `E_DUPLICATE_ATTRIBUTE` | 同一对象里属性键重复 | 合并 |
| `E_DOMAIN_NO_KEY` / `E_DUPLICATE_DOMAIN` | 域缺键 / 重复 | 补 `domain_key` / 去重 |

**计划派生问题（`warnings`，会被跳过或裁剪）**

| code | 含义 |
|---|---|
| `W_ATTRIBUTE_SKIPPED` | 属性被跳过（来源字段不存在、来源表不在范围、身份字段不在属性里…） |
| `W_TABLE_OUT_OF_SCOPE` | 来源表不在建模范围内 |
| `W_RELATIONSHIP_SKIPPED` | 关系候选被跳过（端点不唯一、方向重复…） |
| `W_OBJECT_WITHOUT_ATTRIBUTE` | 会建出一个没有任何属性的对象 |

**默认不做静默裁剪**：只要有 `warnings`，落库会被拒并把这些项列回来。
确认可接受时才显式接受裁剪；宁可回头改草稿，也不要"报成功但少了几个属性"。

## 差异（diff）

- `new_objects` / `updated_objects`：会新建的对象、会更新（复用）的已有对象；
- `new_attributes` / `updated_attributes`：逐属性区分（用 `existing_attr_key` 判"改名 vs 新增"）；
- `new_relationships` / `existing_relationships`；
- `removed` **恒为空**：草稿只声明新增与更新，**删除对象/属性/关系仍走本体树的确定性入口**，不隐式删除。

## 落库时的门禁

`apply` 复用画布的确定性写入，因此照过这些门禁，一律**整批拒绝**、不会写一半：

- **建模范围**：来源表在范围外的属性会被裁（`W_TABLE_OUT_OF_SCOPE`，默认阻断）；
- **本体锁定**：命中的对象/属性/关系被拒，错误告诉你哪一项、什么原因，**你无权解锁**
  （解锁只能由人在本体树或关系图谱里做）；
- **写后收尾**：属性来源引用物化字段映射 + 规则编译，失败不推翻已写入的对象（会带警告返回）。

## 与手动画布的关系

画布是这套契约的**第一个人工入口**：人在画布上拖出来的 payload 与草稿同构。
差异只有一条：画布上被跳过/被裁掉的项，人看得见灰度提示；你（AI）看不到，
所以编译器对**草稿**默认拒绝静默裁剪。用户在画布上做完的裁决，你也可以 `read` 回草稿继续接手。
