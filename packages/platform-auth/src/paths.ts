import { managerDestination } from "@ontomato/platform-shell/legacy-manager";
/*
 * 平台页面地址契约：统一文档在 P/，旧 Manager 地址只在接收外部回跳时转换。
 * 两页都从自己的 API 根推出同一个部署根，不另设页面地址配置。
 */

/** 管理器承载的平台页面（hash 路由）；其余 hash 都是管理器业务视图。 */
export type StandalonePage = "login" | "callback" | "super-admin";

const STANDALONE_PAGES: Record<string, StandalonePage> = {
  "/login": "login",
  "/auth/callback": "callback",
  "/super-admin": "super-admin",
};

function hashRoute(hash: string): string {
  return hash.replace(/^#/, "").split("?")[0].replace(/\/+$/, "").toLowerCase();
}

/** 管理器 hash 对应的平台页面；业务视图返回 null。 */
export function standalonePage(hash: string): StandalonePage | null {
  return STANDALONE_PAGES[hashRoute(hash)] ?? null;
}

/** hash 中 `?` 之后的参数（管理器与工作台都用 hash 路由）。 */
export function hashQuery(hash: string): URLSearchParams {
  const raw = hash.replace(/^#/, "");
  const index = raw.indexOf("?");
  return new URLSearchParams(index < 0 ? "" : raw.slice(index + 1));
}

export interface PlatformPages {
  /** 部署根，带尾斜杠，例 `/` 或 `/wenshu/`。 */
  root: string;
  legacyManager: string;
}

/** 由任一页面的 API 根（路径或绝对地址，末段为 /api）推出两页入口。 */
export function platformPages(apiBase: string, base: string = window.location.href): PlatformPages {
  const apiPath = new URL(apiBase, base).pathname.replace(/\/+$/, "");
  const root = `${apiPath.replace(/\/api$/, "")}/`;
  return { root, legacyManager: `${root}ontology-manager/` };
}

// 回跳值里不允许出现的控制字符（含换行与 DEL）。
// eslint-disable-next-line no-control-regex
const CONTROL_CHARACTERS = /[\u0000-\u001f\u007f]/;

/**
 * 校验登录回跳：只接受单个以 `/` 开始的同源绝对路径，拒绝 `//`、反斜杠、控制字符与外部 scheme；
 * 解析后核对 origin，并要求原样路径正是两页入口之一（编码、点段等写法与解析结果不一致即拒绝，
 * API、资源路径也因此不能作为回跳）；登录页与 SSO 回调页不作回跳。通过时返回规范化的路径＋查询＋hash。
 */
export function safeRedirect(
  value: unknown,
  pages: PlatformPages,
  origin: string = window.location.origin
): string | null {
  if (typeof value !== "string") return null;
  if (!value.startsWith("/") || value.startsWith("//")) return null;
  if (value.includes("\\") || CONTROL_CHARACTERS.test(value)) return null;
  let url: URL;
  try {
    url = new URL(value, origin);
  } catch {
    return null;
  }
  if (url.origin !== origin) return null;
  const rawPath = value.split(/[?#]/, 1)[0];
  if (rawPath !== url.pathname) return null;
  if (url.pathname !== pages.legacyManager && url.pathname !== pages.root) return null;
  const kind = standalonePage(url.hash);
  if (kind === "login" || kind === "callback") return null;
  if (url.pathname === pages.legacyManager) {
    // Preserve the legacy document's view selection during conversion at the gateway.
    url.searchParams.delete("tk");
    url.searchParams.delete("apiKey");
    if (!url.hash || url.hash === "#/") {
      url.searchParams.set("__manager", "1");
      return pages.root + url.search;
    }
    return pages.root + "#" + managerDestination(url.hash.slice(1));
  }
  return url.pathname + url.search + url.hash;
}

/** 平台登录页；回跳先经 safeRedirect，由 URLSearchParams 编码一次。 */
export function loginLocation(pages: PlatformPages, redirect?: string | null): string {
  const query = new URLSearchParams();
  if (redirect) query.set("redirect", redirect);
  const text = query.toString();
  return `${pages.root}#/login${text ? `?${text}` : ""}`;
}

/** 当前页面的完整同源路径（含 P、查询与 hash）。 */
export function currentPath(): string {
  const { pathname, search, hash } = window.location;
  return `${pathname}${search}${hash}`;
}

/**
 * 整页进入目标地址（替换当前历史项）。目标与当前文档只差 hash 时浏览器不会重新加载，
 * 这里先改地址再 reload，保证新身份下所有 store、请求与订阅都随整页重建。
 */
export function replaceDocument(target: string): void {
  const next = new URL(target, window.location.href);
  if (next.pathname === window.location.pathname && next.search === window.location.search) {
    window.history.replaceState(null, "", `${next.pathname}${next.search}${next.hash}`);
    window.location.reload();
    return;
  }
  window.location.replace(next.href);
}
