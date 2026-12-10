import type { KnowledgeBacklink } from "@ontomato/contracts/episteme";
import { useI18n } from "vue-i18n";

export function useKnowledgeLabels() {
  const { locale } = useI18n();
  const text = (zh: string, en: string) => locale.value.startsWith("zh") ? zh : en;
  const typeLabel = (type?: string) => ({
    manual: text("操作手册", "Manual"), policy: text("制度规范", "Policy"),
    report: text("报告", "Report"), contract: text("合同", "Contract"), other: text("其他", "Other"),
  } as Record<string, string>)[type ?? ""] ?? (type || text("未分类", "Uncategorized"));
  const stateLabel = (state: string) => ({ active: text("生效", "Active"), draft: text("草稿", "Draft"), offline: text("已下线", "Offline") } as Record<string, string>)[state] ?? state;
  const locationLabel = (location: unknown) => {
    let value = location as { page?: number; startLine?: number; endLine?: number; sheet?: string; slide?: number };
    if (typeof location === "string") { try { value = JSON.parse(location); } catch { return ""; } }
    if (value?.page) return `${text("页", "Page")} ${value.page}`;
    if (value?.slide) return `${text("幻灯片", "Slide")} ${value.slide}`;
    if (value?.startLine) return `${text("行", "Lines")} ${value.startLine}${value.endLine && value.endLine !== value.startLine ? `–${value.endLine}` : ""}`;
    return value?.sheet ?? "";
  };
  return { text, typeLabel, stateLabel, locationLabel };
}

/** Group by stable document identity; identical titles never merge unrelated sources. */
export function groupBacklinks(links: KnowledgeBacklink[], descending = false) {
  const groups = new Map<string, { id: string; title: string; type?: string; links: KnowledgeBacklink[] }>();
  for (const link of links) {
    const group = groups.get(link.documentId) ?? { id: link.documentId, title: link.documentTitle, type: link.documentType, links: [] };
    group.links.push(link);
    groups.set(link.documentId, group);
  }
  return [...groups.values()].sort((a, b) => (descending ? -1 : 1) * a.title.localeCompare(b.title) || a.id.localeCompare(b.id));
}
