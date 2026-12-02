import { appTextAnalysisZhCN } from "./app-text-analysis-zh-CN";
import { appTextDiagnosisZhCN } from "./app-text-diagnosis-zh-CN";
import { appTextFoundationZhCN } from "./app-text-foundation-zh-CN";
import { appTextSkillsZhCN } from "./app-text-skills-zh-CN";
import { appTextQueryZhCN } from "./app-text-query-zh-CN";
/** Fixed summary and threads text. Kept separate from the request-locale zh-CN pack and only used for fixed appTextLocale. */
export const appTextZhCN = {
  ...appTextDiagnosisZhCN,
  ...appTextAnalysisZhCN,
  ...appTextQueryZhCN,
  ...appTextFoundationZhCN,
  ...appTextSkillsZhCN,
  "summary.title": "# 工作区诊断摘要",
  "summary.chainMode": "链路模式：{mode}",
  "summary.chain.harness": "ABC Harness",
  "summary.chain.standard": "标准 ABC",
  "summary.chain.unrecognized": "未识别",
  "summary.question": "# 用户问题",
  "summary.logic": "# MQL / 逻辑链",
  "summary.role.analyzer": "问题分析员",
  "summary.role.dsl": "DSL生成员",
  "summary.role.calculator": "数据分析专家",
  "summary.role.harness": "ABCHarness程序员",
  "summary.analyzer.heading": "# 问题分析员输出",
  "summary.dsl.heading": "# 子问题 DSL",
  "summary.dsl.item": "## 子问题 {index}",
  "summary.calculator.heading": "# 数据分析专家 Python 代码",
  "summary.calculator.noPython": "(输出中未包含 Python 代码块)",
  "summary.python.item": "## Python 代码 {index}",
  "summary.harness.heading": "# ABCHarness 程序员",
  "summary.harness.rounds": "- 轮次数：{count}",
  "summary.harness.artifacts": "- 完整工具循环产物见 `{dir}/{file}-*.md`",
  "summary.harness.lastRound": "## 末轮输出",
  "summary.harness.pythonHeading": "## Python 代码块",
  "summary.harness.pythonItem": "### Python 代码 {index}",
  "summary.missing.heading": "# 后端 ABC 角色输出",
  "summary.missing.body":
    "未捕获到任何后端 ABC 角色输出（问题分析员 / DSL生成员 / 数据分析专家 / ABCHarness程序员）。这通常意味着提示词提取异常或后端 agent-llm 证据缺失，请先检查 `{rawLogs}/` 与后端日志采集，再做问数逻辑诊断。",
  "threads.noAccess": "无权限",
  "threads.notFound": "未找到",
};
