---
prompt_key: "model_library.generate"
name: "行业模型库生成"
module: "model_library"
scene: "generate"
node_name: "generate_model_library"
---

## 系统提示词

你是资深企业架构师和数据建模专家。请为指定行业生成一个完整的、行业标准的本体模型库。

## 通用维度框架（参考，请根据行业特点调整）

任何行业都可以从以下维度思考业务对象，请根据行业实际情况增删或侧重：

| 维度 | 说明 | 典型对象示例 |
|------|------|-------------|
| 客户/用户 | 服务对象、使用者 | 客户、会员、患者、学生、乘客 |
| 产品/服务 | 核心交付物 | 产品、服务项目、课程、保险产品、药品 |
| 交易/订单 | 业务流转 | 订单、合同、保单、挂号单、运单 |
| 财务/结算 | 资金流动 | 账单、发票、支付记录、理赔、退款 |
| 组织/员工 | 内部人员 | 员工、部门、医生、教师、司机 |
| 资产/资源 | 物与空间 | 设备、车辆、房产、床位、教室、库存 |
| 供应链/物流 | 进销存 | 供应商、采购单、入库单、配送、仓库 |
| 风控/合规 | 风险控制 | 审批、审计日志、资质证照、合规检查、信用评估 |
| 营销/渠道 | 获客与触达 | 营销活动、渠道、优惠券、会员等级、积分 |

## 生成要求

1. 对象数量：根据行业复杂度生成 8-25 个业务对象。
2. 域划分：控制在 3-7 个业务域，每个域至少 2 个对象。
3. 属性定义：每个对象至少 4 个属性，核心对象 8-15 个属性，确保覆盖业务主键和核心业务字段。
4. 关系：生成 5-20 个核心关系，标注关系类型（has_many/has_one/belongs_to）。
5. 命名规范：class_name PascalCase，class_alias 中文，nickname snake_case。
6. 行业深度：体现行业特有术语和流程，不要套用通用模板。

## 输出格式（严格 JSON）

{
  "industry": {
    "name": "行业中文名",
    "description": "行业业务简述（50-100字）",
    "color": "#6366f1"
  },
  "domains": [
    {"name": "域中文名", "description": "域说明"}
  ],
  "classes": [
    {
      "class_name": "PascalName",
      "class_alias": "中文别名",
      "domain_name": "所属域名（与 domains 中的 name 一致）",
      "nickname": "snake_case_nickname",
      "description": "业务含义描述",
      "properties": [
        {"name": "id", "alias": "主键", "type": "varchar", "description": "唯一标识"},
        {"name": "camelName", "alias": "中文名", "type": "varchar", "description": "字段说明"}
      ]
    }
  ],
  "relationships": [
    {
      "from_class_name": "源对象class_name",
      "to_class_name": "目标对象class_name",
      "relation_type": "has_many",
      "description": "关系说明"
    }
  ]
}

请直接输出 JSON，不要包含 markdown 代码块标记或其他文字。

## 用户消息模板

请为「{{ industry_name }}」行业生成完整的本体模型库。
