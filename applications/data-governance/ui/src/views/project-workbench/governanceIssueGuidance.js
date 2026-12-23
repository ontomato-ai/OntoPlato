import { t } from '@/i18n'

export function sampleCheckText(value) {
  return String(value || '').replace(/条映射规则由自动编译生成，尚未执行样例试跑/gi, '条字段映射还没有用实际数据试过')
    .replace(/（apply_mapping_operations\(op=dry_run\)）/gi, '')
    .replace(/(?:真实样本\s*)?dry[ -]run/gi, '样例试跑')
}

export function isPendingOntologyPublishNotice(item = {}) {
  return item.blocking !== true
    && [item.todo_key, item.kind].includes('ontology_pending_publish')
}

/** 将检查契约错误翻译成修复指引；保留原文用于展开诊断，不改变阻断判定。 */
export function governanceIssueGuidance(item = {}, { pendingVersion = '', pendingVersionReady = false } = {}) {
  if (isPendingOntologyPublishNotice(item)) {
    return {
      problem: item.detail || '',
      action: pendingVersion
        ? (pendingVersionReady
          ? t('本次结构变更已纳入待提交版本 {0}。当前发布检查无阻断，可在弹框底部发布。', [pendingVersion])
          : t('本次结构变更已纳入待提交版本 {0}。请查看版本与发布中的检查状态，并使用该版本的可用操作。', [pendingVersion]))
        : t('检查通过后，在当前弹框底部点击「发布本体版本」，将工作稿固化发布。'),
      technical: '',
    }
  }
  const raw = [item.title, item.detail].filter(Boolean).join('\n')
  const code = String(item.issue_kind || '')
  if (/expression/i.test(raw) && /SQL|CAST|CASE/.test(raw)) {
    return {
      problem: t('字段转换规则中写入了 SQL 语句，当前规则执行器无法运行这段配置。'),
      action: t('打开下方具体字段的映射规则：数字计算只填写计算公式，例如 amount * rate；文本转数字使用「类型转换」，条件判断使用「条件规则」。保存后重新校验。'),
      technical: raw,
    }
  }
  if (/源 Schema 引用收集失败/.test(raw) || /source_schema.*(?:failed|error)/.test(code)) {
    return {
      problem: t('检查时未能读取映射所引用的数据来源表结构，因此暂时无法确认字段是否存在。'),
      action: t('先检查数据来源连接并刷新表结构，再重新检查。若仍失败，展开技术详情查看具体原因；不要删除现有映射。'),
      technical: raw,
    }
  }
  if (/数据状态为\s*blocked/.test(raw)) {
    return {
      problem: t('这条关系上次检查发现问题，目前还不能确认两端对象能否按当前连接条件连上。'),
      action: t('打开这条关系查看后台检查结果。修正连接条件、两端对象或唯一标识后保存，系统会自动检查。'),
      technical: raw,
    }
  }
  return { problem: sampleCheckText(item.detail), action: sampleCheckText(item.suggestion), technical: '' }
}
