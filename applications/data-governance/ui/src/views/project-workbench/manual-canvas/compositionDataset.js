import { createCompoundSteps } from './compoundSteps.js'

export function compositionRowRule(rule, targetType) {
  if (!rule || rule.mode === 'direct') return null
  const type = rule.targetType || targetType || 'string'
  const steps = createCompoundSteps(rule, type)
  if (!steps.length) throw Error(`请配置 ${rule.mode} 的处理步骤`)
  return { target_type: type, steps }
}

const structuredTypes = new Set(['csv', 'excel', 'json', 'parquet', 'tsv', 'sql', 'staging', 'mysql', 'polardb', 'postgresql', 'sqlserver', 'oracle', 'dm', 'http_api'])

function inputColumn(field, rule, columnName, targetType) {
  if (!field) return null
  if (!rule || rule.mode === 'direct') return { field }
  if (!['fixed_value', 'default_value'].includes(rule.mode)) {
    return { field, rule: compositionRowRule(rule, targetType) }
  }
  const value = rule.params?.value
  if (!['string', 'number', 'boolean'].includes(typeof value) || !String(value).trim()) {
    throw Error(`请为「${columnName}」填写有效的固定值或默认值`)
  }
  return { field, rule: { mode: rule.mode, value } }
}

export function compositionBody(plan, tables, name, keys) {
  if (!name.trim()) throw Error('请输入数据集名称')
  if (!keys.length) throw Error('请选择至少一个输出列作为稳定键')
  if (plan.sources.length !== tables.length || plan.sources.length < 2 || plan.sources.length > 8) {
    throw Error('数据集支持 2 至 8 张来源表')
  }
  const sources = tables.map((table, index) => {
    if (!table || table.key !== plan.sources[index] || !structuredTypes.has(table.datasourceType)) {
      throw Error('请选择已登记的结构化数据来源')
    }
    return { datasource_id: table.datasourceId, table_name: table.tableName }
  })
  if (!Array.isArray(plan.columns) || !plan.columns.length || plan.columns.length > 128) {
    throw Error('数据集支持 1 至 128 个输出列')
  }
  if (keys.length > 32 || keys.some(key => !plan.columns.some(column => column.name === key))) {
    throw Error('稳定键必须由 1 至 32 个输出列组成')
  }
  const body = { name: name.trim(), key_fields: [...keys], sources, kind: plan.kind || 'union' }
  if (body.kind === 'union') {
    body.columns = plan.columns.map(column => ({
      name: column.name,
      inputs: sources.map((_, index) => inputColumn(column.inputs?.[index], column.inputRules?.[index], column.name, column.type)),
    }))
  } else if (body.kind === 'join') {
    body.joins = (plan.joins || []).map((step, index) => {
      const left = plan.sources.indexOf(step.leftTable)
      if (left < 0 || left > index || !['left', 'inner', 'right'].includes(step.type) || !step.leftField || !step.rightField) {
        throw Error(`请补全第 ${index + 1} 组连接方式与关联字段`)
      }
      function serializeCondition(condition) {
        function ruleFor(side, branch) {
          const reference = condition[`${side}RuleRef`]
          if (!reference) return compositionRowRule(condition[`${side}Rule`], condition.comparisonType)
          const column = plan.columns.find(column => column.name === reference)
          const rule = column?.inputRules?.[branch]
          if (!rule || rule.mode === 'direct' || column.inputs?.[branch] !== condition[`${side}Field`]) {
            throw Error(`连接引用的入线规则「${reference}」已变化，请重新选择`)
          }
          return compositionRowRule(rule, column.type)
        }
        const leftRule = ruleFor('left', left)
        const rightRule = ruleFor('right', index + 1)
        return {
          left_field: condition.leftField, right_field: condition.rightField,
          ...(leftRule ? { left_rule: leftRule } : {}),
          ...(rightRule ? { right_rule: rightRule } : {}),
        }
      }
      return {
        type: step.type, left_source: left, ...serializeCondition(step),
        ...(step.conditions?.length ? { additional_conditions: step.conditions.map(serializeCondition) } : {}),
      }
    })
    if (body.joins.length !== sources.length - 1) throw Error('请为每张加入的表设置连接条件')
    body.columns = plan.columns.map(column => {
      const source = plan.sources.indexOf(column.projection?.table)
      const field = column.inputs ? column.inputs[source] : column.projection?.field
      const input = inputColumn(field, column.inputRules?.[source], column.name, column.type)
      if (source < 0 || !input) throw Error(`请为「${column.name}」连接来源字段`)
      return { name: column.name, source, ...input }
    })
  } else {
    throw Error('当前组合方式暂不支持生成数据集')
  }
  return body
}
