import {
  registerDslResultSectionProvider,
  type DslResultSectionProvider,
} from "@ontomato/workbench-server";
import { tForLocale } from "@ontomato/workbench-server/i18n/index";

/**
 * 从 `/dsl/executeV1` 标准化响应中提取企业版 MQL 语句文本，与原 EnterpriseDslTestPage 语义一致。
 */
export function extractDslMqlText(payload: unknown): string {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    return "";
  }
  const data = (payload as Record<string, unknown>).data;
  if (!Array.isArray(data) || data.length === 0) return "";
  const first = data[0];
  if (!first || typeof first !== "object" || Array.isArray(first)) return "";
  const mqls = (first as Record<string, unknown>).mqls;
  return Array.isArray(mqls) ? mqls.join("\n\n") : "";
}

/**
 * 企业版 DSL 执行结果段提供者：在数据表与原始响应之间补回企业专属 MQL 页签；
 * 无 MQL 时保持页签可见并展示空提示文案。
 */
function describeMqlSection(locale?: string) {
  return {
    id: "mql",
    label: tForLocale(locale, "panels.ops.dsl.mqlStatement"),
    kind: "code",
    language: "javascript",
    emptyText: tForLocale(locale, "panels.ops.dsl.noMql"),
  } as const;
}

export const enterpriseDslMqlSectionProvider: DslResultSectionProvider = {
  describe: describeMqlSection,
  build({ payload, locale }) {
    return { ...describeMqlSection(locale), content: extractDslMqlText(payload) };
  },
};

/**
 * 向公共 workbench-server 注册企业版 MQL 结果段提供者，返回注销回调。
 */
export function registerEnterpriseDslMqlSection(): () => void {
  return registerDslResultSectionProvider(enterpriseDslMqlSectionProvider);
}
