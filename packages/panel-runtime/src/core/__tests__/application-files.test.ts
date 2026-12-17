import { describe, expect, it, vi } from "vitest";
import { createApplicationFilesClient } from "../application-files";

const revision = "10000000-0000-4000-8000-000000000001";
const metadata = { path: "scenes/a/scene.json", type: "file", revision, size: 2, mime: "application/json", modifiedAt: "2026-12-15T00:00:00.000Z" };
const use = { applicationId: "app-a", useId: "main" };
describe("personal application files", () => {
  it("transmits transformed binary as a Blob and retains conditional writes and matching read metadata", async () => {
    const request = vi.fn(async (_path: string, init: RequestInit) => init.method === "PUT"
      ? new Response(JSON.stringify(metadata), { headers: { "Content-Type": "application/json" } })
      : new Response("{}", { headers: { "X-File-Metadata": encodeURIComponent(JSON.stringify(metadata)) } }));
    const files = createApplicationFilesClient(use, { request }, () => "alice");
    await files.writeFile(metadata.path, new Uint8Array([0, 255]), { ifMatch: revision });
    const [path, init] = request.mock.calls[0];
    expect(path).toBe("/application-files/app-a/files/scenes/a/scene.json?use=main");
    expect(new Headers(init.headers).get("If-Match")).toBe(`"${revision}"`);
    expect(init.body).toBeInstanceOf(Blob);
    expect(new Uint8Array(await (init.body as Blob).arrayBuffer())).toEqual(new Uint8Array([0, 255]));
    const read = await files.readFile(metadata.path);
    expect(await read.data.text()).toBe("{}");
    expect(read.metadata.revision).toBe(revision);
  });
  it("shares a directory access request and preserves the full path for relative model resources", async () => {
    const request = vi.fn(async (_path: string, _init: RequestInit) => new Response(JSON.stringify({ id: revision,
      baseUrl: "/prefix/api/application-file-resources/ticket/scenes/a/", expiresAt: "2099-01-01T00:00:00.000Z" })));
    const files = createApplicationFilesClient(use, { request }, () => "alice");
    const urls = await Promise.all([files.getResourceUrl("scenes/a/scene.json"), files.getResourceUrl("scenes/a/preview.png")]);
    expect(new URL(urls[0]).pathname).toBe("/prefix/api/application-file-resources/ticket/scenes/a/scene.json");
    expect(new URL("models/a.glb", urls[0]).pathname).toBe("/prefix/api/application-file-resources/ticket/scenes/a/models/a.glb");
    expect(request).toHaveBeenCalledTimes(1);
    files.dispose();
    expect(request.mock.calls[1][1]).toMatchObject({ method: "DELETE" });
    await expect(files.readFile(metadata.path)).rejects.toMatchObject({ code: "FILE_CONTEXT_CHANGED" });
  });
  it("never reuses a capability after changing identity and preserves server conflict codes", async () => {
    let identity = "alice";
    const request = vi.fn(async () => new Response(JSON.stringify({ error: { code: "FILE_REVISION_CONFLICT", message: "Changed" } }), { status: 412 }));
    const files = createApplicationFilesClient(use, { request }, () => identity);
    await expect(files.writeFile(metadata.path, "{}", { ifMatch: revision })).rejects.toMatchObject({ status: 412, code: "FILE_REVISION_CONFLICT" });
    identity = "bob";
    await expect(files.getResourceUrl(metadata.path)).rejects.toMatchObject({ code: "FILE_CONTEXT_CHANGED" });
    expect(request).toHaveBeenCalledTimes(1);
  });
  it("discards directory metadata if the account changes while the response body is being read", async () => {
    let identity = "alice";
    const response = new Response();
    response.json = async () => {
      identity = "bob";
      return { entries: [metadata], nextCursor: null };
    };
    const files = createApplicationFilesClient(use, { request: async () => response }, () => identity);
    await expect(files.listFiles()).rejects.toMatchObject({ code: "FILE_CONTEXT_CHANGED" });
  });
});
