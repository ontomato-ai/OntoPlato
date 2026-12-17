import { afterEach, expect, it, vi } from "vitest";
import { copyFile, readFile, writeFile } from "node:fs/promises";

const mocks = vi.hoisted(() => ({ execute: vi.fn() }));
vi.mock("node:child_process", () => ({ execFile: Object.assign(vi.fn(), { [Symbol.for("nodejs.util.promisify.custom")]: mocks.execute }) }));
import { SourceArtifacts } from "../source-artifacts";
const caches: SourceArtifacts[] = [];
afterEach(async () => { await Promise.all(caches.map(cache => cache.clear())); caches.length = 0; vi.resetAllMocks(); });
const scope = { domainId: "domain", versionId: "version", fileHash: "hash" };

it("shares a conversion between concurrent reads and keeps source versions and domains isolated", async () => {
  mocks.execute.mockImplementation(async (_python, args: string[]) => {
    await copyFile(args[1], args[2]);
    return { stdout: "" };
  });
  const cache = new SourceArtifacts(); caches.push(cache);
  const load = vi.fn(async () => new Uint8Array([1, 2, 3]));
  const read = (key = scope) => cache.use(key, "guide.docx", load, async artifact => readFile(await cache.pdf(artifact)));
  expect(await Promise.all([read(), read()])).toEqual([Buffer.from([1, 2, 3]), Buffer.from([1, 2, 3])]);
  await read();
  expect(load).toHaveBeenCalledTimes(1); expect(mocks.execute).toHaveBeenCalledTimes(1);
  await read({ ...scope, domainId: "other" });
  await read({ ...scope, fileHash: "changed" });
  expect(load).toHaveBeenCalledTimes(3); expect(mocks.execute).toHaveBeenCalledTimes(3);
});

it("does not retain failed conversions and evicts derivatives above the disk budget", async () => {
  mocks.execute.mockRejectedValueOnce(new Error("failed")).mockImplementation(async (_python, args: string[]) => {
    await writeFile(args[2], "pdf"); return { stdout: "" };
  });
  const cache = new SourceArtifacts(1); caches.push(cache);
  const load = vi.fn(async () => new Uint8Array([1, 2, 3]));
  const read = () => cache.use(scope, "guide.docx", load, artifact => cache.pdf(artifact));
  await expect(read()).rejects.toThrow("failed");
  await read(); await read();
  expect(mocks.execute).toHaveBeenCalledTimes(3); expect(load).toHaveBeenCalledTimes(3);
});
