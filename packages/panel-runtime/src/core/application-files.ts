import {
  APPLICATION_FILES_PATH, APPLICATION_FILE_MAX_BYTES, APPLICATION_FILE_JSON_MAX_BYTES,
  applicationFilePathSchema, applicationFilePrefixSchema, applicationFileWriteOptionsSchema,
  applicationFileMetadataSchema, applicationFileListSchema, applicationFileSourceSchema, applicationResourceAccessSchema,
  type ApplicationFilesClient, type ApplicationResourceAccess,
} from "@ontomato/contracts/application-files";
import type { PanelUseRef } from "@ontomato/contracts/panel-agent";
import type { PlatformRequests } from "./platform-objects";
import { usePanelContext } from "./context";
import { currentAuthScopeKey } from "./auth-scope";

/** Creates a client bound to one host-admitted application and one authenticated reader. */
export function createApplicationFilesClient(
  use: PanelUseRef, requests: PlatformRequests, authScope: () => string = currentAuthScopeKey,
): ApplicationFilesClient & { dispose(): void } {
  const identity = authScope();
  const base = `${APPLICATION_FILES_PATH.replace(/^\/api/, "")}/${encodeURIComponent(use.applicationId)}`;
  const query = new URLSearchParams({ use: use.useId });
  const accesses = new Map<string, ApplicationResourceAccess>();
  const pending = new Map<string, Promise<ApplicationResourceAccess>>();
  let closed = false;
  const check = () => {
    if (closed || authScope() !== identity) throw Object.assign(new Error("Application file context is no longer active"), { code: "FILE_CONTEXT_CHANGED" });
  };
  const pathUrl = (path: string) => applicationFilePathSchema.parse(path).split("/").map(encodeURIComponent).join("/");
  const url = (suffix: string, extra?: URLSearchParams) => `${base}${suffix}?${extra ?? query}`;
  const request = async (suffix: string, init: RequestInit = {}, extra?: URLSearchParams) => {
    check();
    const response = await requests.request(url(suffix, extra), init, "");
    check();
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw Object.assign(new Error(body.error?.message ?? "Application file request failed"), { status: response.status, code: body.error?.code ?? "FILE_WRITE_FAILED" });
    }
    return response;
  };
  const json = (body: unknown): RequestInit => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const readJson = async (response: Promise<Response>) => {
    const body = await (await response).json();
    check();
    return body;
  };
  const revoke = async (id: string) => { await request(`/resource-access/${encodeURIComponent(id)}`, { method: "DELETE" }); };
  const client: ApplicationFilesClient & { dispose(): void } = {
    async writeFile(path, data, options) {
      const { mime, ...condition } = options;
      const parsed = applicationFileWriteOptionsSchema.parse(condition);
      const body = data instanceof Blob ? data : new Blob([data as BlobPart], { type: mime ?? "application/octet-stream" });
      if (body.size > (path.toLowerCase().endsWith(".json") ? APPLICATION_FILE_JSON_MAX_BYTES : APPLICATION_FILE_MAX_BYTES))
        throw Object.assign(new Error("File exceeds the upload limit"), { code: "FILE_TOO_LARGE" });
      const headers = { "Content-Type": "application/octet-stream", ...("ifMatch" in parsed ? { "If-Match": `"${parsed.ifMatch}"` } : { "If-None-Match": "*" }) };
      return applicationFileMetadataSchema.parse(await readJson(request(`/files/${pathUrl(path)}`, { method: "PUT", headers, body })));
    },
    async readFile(path) {
      const response = await request(`/files/${pathUrl(path)}`);
      const metadata = applicationFileMetadataSchema.parse(JSON.parse(decodeURIComponent(response.headers.get("X-File-Metadata") ?? "")));
      const data = await response.blob();
      check();
      return { data, metadata };
    },
    async statFile(path) { return applicationFileMetadataSchema.parse(await readJson(request(`/stat/${pathUrl(path)}`))); },
    async listFiles(options = {}) {
      const params = new URLSearchParams(query);
      params.set("prefix", applicationFilePrefixSchema.parse(options.prefix ?? ""));
      if (options.cursor) params.set("cursor", options.cursor);
      if (options.limit !== undefined) params.set("limit", String(options.limit));
      return applicationFileListSchema.parse(await readJson(request("", {}, params)));
    },
    async readSource(source) {
      const data = await (await request("/source", json(applicationFileSourceSchema.parse(source)))).blob();
      check();
      return data;
    },
    async openResourceAccess(root) {
      check();
      root = applicationFilePrefixSchema.parse(root);
      const held = accesses.get(root);
      if (held && Date.parse(held.expiresAt) > Date.now() + 30_000) return held;
      const inFlight = pending.get(root);
      if (inFlight) return inFlight;
      const loading = (async () => {
        if (held) { await revoke(held.id); accesses.delete(root); }
        const response = await requests.request(url("/resource-access"), json({ root }), "");
        if (!response.ok) {
          const body = await response.json().catch(() => ({}));
          throw Object.assign(new Error(body.error?.message ?? "Resource access failed"), { code: body.error?.code, status: response.status });
        }
        const access = applicationResourceAccessSchema.parse(await response.json());
        if (closed || authScope() !== identity) {
          if (authScope() === identity) await requests.request(url(`/resource-access/${access.id}`), { method: "DELETE" }, "");
          check();
        }
        accesses.set(root, access);
        return access;
      })();
      pending.set(root, loading);
      try { return await loading; } finally { pending.delete(root); }
    },
    async getResourceUrl(path) {
      applicationFilePathSchema.parse(path);
      const slash = path.lastIndexOf("/");
      const access = await client.openResourceAccess(slash < 0 ? "" : path.slice(0, slash + 1));
      return new URL(encodeURIComponent(path.slice(slash + 1)), new URL(access.baseUrl, window.location.href)).href;
    },
    async revokeResourceAccess(id) {
      await revoke(id);
      for (const [root, access] of accesses) if (access.id === id) accesses.delete(root);
    },
    async copy(source, destination) { await request("/copy", json({ source, destination })); },
    async move(source, destination) { await request("/move", json({ source, destination })); },
    async remove(path, options = {}) { await request("/remove", json({ path, ...options })); },
    dispose() {
      if (closed) return;
      closed = true;
      if (authScope() === identity) for (const access of accesses.values())
        void requests.request(url(`/resource-access/${access.id}`), { method: "DELETE", keepalive: true }, "").catch(() => {});
      accesses.clear();
    },
  };
  return client;
}

/** Only the host's registered application placement can open a personal file space. */
export function useApplicationFiles(): ApplicationFilesClient {
  const files = usePanelContext().applicationFiles;
  if (!files) throw new Error("Application files require a registered application; previews cannot write personal files");
  return files;
}
