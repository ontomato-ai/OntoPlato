import { tForLocale } from "../../i18n";

export const sessionText = (locale: string | undefined, key: string) => tForLocale(locale, `panels.agentSession.${key}`);

/** Strip legacy JSON prompt prefixes from older session titles so lists show the business label cleanly. */
export function cleanSessionDisplayTitle(rawTitle: string, fallback: string): string {
  const title = rawTitle ?? "";
  const resourceTitle = title.match(/"(?:resource|kind)"[\s\S]*?"title"\s*:\s*"((?:[^"\\]|\\.)*)"/);
  if (resourceTitle) {
    try {
      const parsed = JSON.parse(`"${resourceTitle[1]}"`);
      if (typeof parsed === "string" && parsed.trim()) return parsed.trim();
    } catch {
      // Fall through to readable cleanup.
    }
  }
  const readable = title
    .replace(/\s*[（(][^()（）]*(?:dashboardId|cardId|sessionId|taskId|runId)\s*[:：][^()（）]*[）)]/gi, "")
    .split(/\n|\{\s*"|(?:dashboardId|cardId|sessionId|taskId|runId)\s*[:：]/i)[0]!
    .replace(/(?:个人工作台协作请求|分析上下文)\s*[:：]\s*/g, "")
    .replace(/(?:请先读取当前信息|对象引用)\s*[:：]?[\s\S]*$/, "")
    .replace(/^请分析对象[「“]([^」”]+)[」”][。.]?$/, "$1 · 对象分析")
    .replace(/[\s，,；;：:]+$/, "")
    .trim();
  return readable || fallback;
}

export function sessionOpenPath(agentId: string, sessionId: string): string {
  return `/agents/chat?agentId=${encodeURIComponent(agentId)}&sessionId=${encodeURIComponent(sessionId)}`;
}

/** Format an ISO timestamp into a compact locale-aware date/time label for workspace list subtitles. */
export function formatShortDateTime(iso: string | undefined, locale: string): string {
  if (!iso) return "";
  const ms = Date.parse(iso);
  if (Number.isNaN(ms)) return "";
  return new Intl.DateTimeFormat(locale, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(ms));
}
