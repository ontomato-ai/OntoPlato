import { config } from "../config/application";
import { environment } from "../config/environment";

export type HttpRequestLocation = {
  protocol?: string;
  headers?: Record<string, unknown>;
};

function firstHeaderValue(value: unknown): string {
  return String(value ?? "").split(",")[0]?.trim() ?? "";
}

/**
 * Resolve the external mount path prefix for this instance from `X-Forwarded-Prefix`,
 * `API_BASE` (`/<prefix>/api`), or a relative `PUBLIC_BASE_PATH`.
 */
export function resolveRequestMountBase(location?: HttpRequestLocation): string {
  const headers = location?.headers ?? {};
  const forwardedPrefix = firstHeaderValue(headers["x-forwarded-prefix"]).replace(/^\/+|\/+$/g, "");
  if (forwardedPrefix) return `/${forwardedPrefix}`;
  const apiBase = config.apiBase || "/api";
  if (apiBase.endsWith("/api") && apiBase.length > 4) return apiBase.slice(0, -4);
  const envBase = environment.publicBasePath().trim();
  if (envBase && !/^https?:\/\//i.test(envBase)) {
    const trimmed = envBase.replace(/^\/+|\/+$/g, "");
    if (trimmed) return `/${trimmed}`;
  }
  return "";
}

/**
 * Resolve the external public service root (`proto://host[/mountBase]`) for this instance.
 * Falls back to `PUBLIC_BASE_PATH` when it is configured as an absolute URL and no request host is present.
 * Returns `""` when no origin can be determined.
 */
export function resolveRequestPublicOrigin(location?: HttpRequestLocation): string {
  const headers = location?.headers ?? {};
  const host = firstHeaderValue(headers["x-forwarded-host"]) || firstHeaderValue(headers.host);
  if (host) {
    const proto = firstHeaderValue(headers["x-forwarded-proto"]) || location?.protocol || "http";
    return `${proto}://${host}${resolveRequestMountBase(location)}`;
  }
  const envBase = environment.publicBasePath().trim().replace(/\/+$/g, "");
  if (/^https?:\/\//i.test(envBase)) return envBase;
  return "";
}
