import {
  APPLICATION_SHARE_API,
  APPLICATION_SHARE_CREATE_PATH,
  APPLICATION_SHARE_DOCUMENT,
  APPLICATION_SHARE_HEADER,
  APPLICATION_SHARE_OPTIONS_PATH,
  applicationShareCreateSchema,
  applicationShareCreatedSchema,
  applicationShareOpenSchema,
  applicationShareOptionsSchema,
  applicationShareReadPaths,
  type ApplicationSharedPanel,
} from "@ontomato/contracts/application-share-links";
import { componentPackageResponseSchema } from "@ontomato/contracts/component-packages";
import { domainPackageResolveResponseSchema } from "@ontomato/contracts/domain-component-packages";
import {
  platformErrorBodyFromPayload,
  platformErrorBodyFromText,
} from "@ontomato/contracts/error-body";
import {
  productPanelNestedReadResponseSchema,
  productPanelReadBatchResponseSchema,
  productPanelReadResponseSchema,
  type ProductPanelNestedReadRequest,
  type ProductPanelReadRequest,
} from "@ontomato/contracts/panel-host";
import type { ApplicationShareOpen, SharePanelTransport } from "@ontomato/panel-runtime";
import { API_BASE, ApiRequestError, nodeApiRequest } from "@ontomato/platform-core";
import type { z } from "zod";

export type ShareLinkCreateInput = z.infer<typeof applicationShareCreateSchema>;
export type ShareLinkCreated = z.infer<typeof applicationShareCreatedSchema>;
export type ShareLinkOptions = z.infer<typeof applicationShareOptionsSchema>;
export type ShareFatalKind = "unavailable" | "rate-limited";

export interface ShareClientTransport extends SharePanelTransport {
  openAddress(address?: string): Promise<ApplicationShareOpen>;
}

/** Whether the browser document path targets the dedicated guest share entrypoint (`/share`). */
export function isShareDocumentPath(pathname: string = window.location.pathname): boolean {
  const normalized = pathname.replace(/\/+$/u, "");
  return normalized === APPLICATION_SHARE_DOCUMENT || normalized.endsWith(APPLICATION_SHARE_DOCUMENT);
}

/** Extracts the raw share token from the document fragment (`#<token>`). */
export function readShareToken(hash: string = window.location.hash): string {
  return hash.replace(/^#/u, "").trim();
}

/** Builds a guest share URL under the current deployment prefix with the token strictly in the fragment. */
export function shareLinkUrl(
  token: string,
  location: Pick<Location, "origin" | "pathname"> = window.location,
): string {
  const prefix = location.pathname.replace(/\/index\.html$/u, "").replace(/\/+$/u, "");
  return `${location.origin}${prefix}${APPLICATION_SHARE_DOCUMENT}#${token}`;
}

function shareBaseUrl(apiBase: string): string {
  const suffix = APPLICATION_SHARE_API.replace(/^\/api/u, "");
  return `${apiBase.replace(/\/+$/u, "")}${suffix}`;
}

async function toShareError(res: Response): Promise<ApiRequestError> {
  const contentType = (res.headers.get("content-type") ?? "").toLowerCase();
  const text = (await res.text()).trim();
  const correlationId = res.headers.get("x-correlation-id") ?? res.headers.get("x-request-id") ?? undefined;
  if (contentType.includes("json") || text.startsWith("{")) {
    try {
      const parsed = JSON.parse(text) as Record<string, unknown>;
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        const problem = platformErrorBodyFromPayload(parsed, { status: res.status, correlationId });
        return new ApiRequestError(problem.message ?? `HTTP ${res.status}`, res.status, parsed, problem);
      }
    } catch {
      // Fall through to text error normalization.
    }
  }
  const problem = platformErrorBodyFromText(text || `HTTP ${res.status}`, {
    status: res.status,
    correlationId,
    treatAsTechnical: !text || text.startsWith("<"),
  });
  return new ApiRequestError(problem.message ?? `HTTP ${res.status}`, res.status, { success: false }, problem);
}

/**
 * Isolated guest transport for `/api/shared/*`: sends only `X-Ontomato-Share`, omits browser cookies, never reads
 * ambient login credentials, and never places the share token in URLs, storage, logs, or error objects.
 */
export function createShareTransport(options: {
  token: string;
  locale: () => string;
  apiBase?: string;
  onFatal: (kind: ShareFatalKind) => void;
}): ShareClientTransport {
  const base = shareBaseUrl(options.apiBase ?? API_BASE);

  async function send(path: string, init: RequestInit = {}): Promise<Response> {
    const headers = new Headers(init.headers);
    headers.set("X-Requested-With", "XMLHttpRequest");
    headers.set("Accept-Language", options.locale());
    headers.set(APPLICATION_SHARE_HEADER, options.token);
    if (init.body !== undefined && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    const response = await fetch(`${base}${path}`, {
      ...init,
      credentials: "omit",
      cache: "no-store",
      headers,
    });
    if (!response.ok) {
      if (response.status === 401) options.onFatal("unavailable");
      else if (response.status === 429) options.onFatal("rate-limited");
      throw await toShareError(response);
    }
    return response;
  }

  async function readJson(path: string, init: RequestInit = {}): Promise<unknown> {
    const response = await send(path, init);
    return response.json();
  }

  return {
    async openAddress(address?: string) {
      const search = address ? `?${new URLSearchParams({ address })}` : "";
      const body = await readJson(`${applicationShareReadPaths.open}${search}`, { method: "GET" });
      return applicationShareOpenSchema.parse(body);
    },
    async open(query: { applicationId: string; useId: string }) {
      const search = new URLSearchParams(query);
      const body = await readJson(`${applicationShareReadPaths.open}?${search}`, { method: "GET" });
      return applicationShareOpenSchema.parse(body);
    },
    async read(request: ProductPanelReadRequest) {
      const body = await readJson(applicationShareReadPaths.read, {
        method: "POST",
        body: JSON.stringify(request),
      });
      return productPanelReadResponseSchema.parse(body);
    },
    async readBatch(reads: readonly ProductPanelReadRequest[]) {
      const body = await readJson(applicationShareReadPaths.batch, {
        method: "POST",
        body: JSON.stringify({ reads }),
      });
      return productPanelReadBatchResponseSchema.parse(body);
    },
    async nested(request: ProductPanelNestedReadRequest) {
      const body = await readJson(applicationShareReadPaths.nested, {
        method: "POST",
        body: JSON.stringify(request),
      });
      return productPanelNestedReadResponseSchema.parse(body);
    },
    liveReads(path: string, init: RequestInit) {
      return send(path, init);
    },
    async asset(request: { panel: ApplicationSharedPanel; path: string; digest: string }) {
      const response = await send(applicationShareReadPaths.asset, {
        method: "POST",
        body: JSON.stringify(request),
      });
      return response.blob();
    },
    async readPlatformPackage(request: { panel: ApplicationSharedPanel; name: string; componentIds: readonly string[] }) {
      const body = await readJson(applicationShareReadPaths.platformPackage, {
        method: "POST",
        body: JSON.stringify(request),
      });
      return componentPackageResponseSchema.parse(body);
    },
    async resolvePackage(request: { panel: ApplicationSharedPanel; componentIds: string[] }) {
      const body = await readJson(applicationShareReadPaths.resolvePackage, {
        method: "POST",
        body: JSON.stringify(request),
      });
      return domainPackageResolveResponseSchema.parse(body);
    },
    async packageAsset(request: { panel: ApplicationSharedPanel; componentId: string; digest: string; path: string }) {
      const response = await send(applicationShareReadPaths.packageAsset, {
        method: "POST",
        body: JSON.stringify(request),
      });
      return response.blob();
    },
  };
}

/** Reads whether the signed-in caller may pick another member and searches eligible domain members. */
export async function fetchShareLinkOptions(params: {
  applicationId: string;
  address: string;
  keyword?: string;
  page?: number;
  size?: number;
}): Promise<ShareLinkOptions> {
  const query = new URLSearchParams({
    applicationId: params.applicationId,
    address: params.address,
    keyword: params.keyword ?? "",
    page: String(params.page ?? 1),
    size: String(params.size ?? 20),
  });
  const response = await nodeApiRequest(`${APPLICATION_SHARE_OPTIONS_PATH}?${query}`, { method: "GET" });
  return applicationShareOptionsSchema.parse(await response.json());
}

/** Creates a new application share link and returns its record together with the one-time plaintext token. */
export async function createShareLink(input: ShareLinkCreateInput): Promise<ShareLinkCreated> {
  const payload = applicationShareCreateSchema.parse(input);
  const response = await nodeApiRequest(APPLICATION_SHARE_CREATE_PATH, {
    method: "POST",
    body: JSON.stringify(payload),
  });
  return applicationShareCreatedSchema.parse(await response.json());
}
