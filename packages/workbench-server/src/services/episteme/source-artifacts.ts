import { createHash } from "node:crypto";
import { execFile } from "node:child_process";
import { mkdtemp, readFile, readdir, rm, stat, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const execute = promisify(execFile);
const renderer = fileURLToPath(new URL("../../../resources/episteme/preview.py", import.meta.url));
export interface SourceArtifactScope { domainId: string; versionId: string; fileHash: string }
interface Artifact {
  directory: string; source: string; pdf?: Promise<string>; pages: Map<number, Promise<string>>;
  users: number; touched: number; bytes: number;
}

/** Immutable derivatives only. Every caller must reauthorize source access before using this cache. */
export class SourceArtifacts {
  private readonly entries = new Map<string, Promise<Artifact>>();
  private readonly cleanup = setInterval(() => { void this.prune().catch(() => {}); }, 60000).unref();
  constructor(private readonly maxBytes = 512 * 1024 * 1024, private readonly maxAge = 60 * 60 * 1000) {}

  private async prune() {
    const entries = await Promise.all([...this.entries].map(async ([key, value]) => ({ key, value, artifact: await value.catch(() => null) })));
    let total = entries.reduce((sum, item) => sum + (item.artifact?.bytes ?? 0), 0);
    for (const { key, value, artifact } of entries.sort((a, b) => (a.artifact?.touched ?? 0) - (b.artifact?.touched ?? 0))) {
      if (!artifact || artifact.users || (total <= this.maxBytes && Date.now() - artifact.touched < this.maxAge && this.entries.size <= 16)) continue;
      if (this.entries.get(key) !== value) continue;
      this.entries.delete(key); total -= artifact.bytes;
      await rm(artifact.directory, { recursive: true, force: true });
    }
  }

  async use<T>(scope: SourceArtifactScope, filename: string, load: () => Promise<Uint8Array>, consume: (artifact: Artifact) => Promise<T>): Promise<T> {
    const key = createHash("sha256").update(JSON.stringify(["source-artifacts/1", scope, filename])).digest("hex");
    let entry = this.entries.get(key);
    if (!entry) {
      entry = (async () => {
        const directory = await mkdtemp(join(tmpdir(), "episteme-artifacts-"));
        try {
          const source = join(directory, "source" + filename.slice(filename.lastIndexOf(".")).toLowerCase());
          const bytes = await load();
          await writeFile(source, bytes, { mode: 0o600 });
          return { directory, source, pages: new Map(), users: 0, touched: Date.now(), bytes: bytes.byteLength };
        } catch (error) { await rm(directory, { recursive: true, force: true }); throw error; }
      })();
      this.entries.set(key, entry);
      void entry.catch(() => { if (this.entries.get(key) === entry) this.entries.delete(key); });
    }
    const artifact = await entry;
    artifact.users++; artifact.touched = Date.now();
    try { return await consume(artifact); }
    finally {
      artifact.bytes = (await Promise.all((await readdir(artifact.directory)).map(name => stat(join(artifact.directory, name))))).reduce((sum, file) => sum + (file.isFile() ? file.size : 0), 0);
      artifact.users--; artifact.touched = Date.now();
      await this.prune();
    }
  }

  async pdf(artifact: Artifact): Promise<string> {
    if (!artifact.pdf) {
      artifact.pdf = (async () => {
        const target = join(artifact.directory, "prepared.pdf");
        await execute(process.env.EPISTEME_PYTHON ?? "python3", [renderer, artifact.source, target, "prepare"], { timeout: 330000, maxBuffer: 1024 * 1024 });
        return target;
      })();
      void artifact.pdf.catch(() => { artifact.pdf = undefined; });
    }
    return artifact.pdf;
  }

  async page(artifact: Artifact, page: number) {
    let result = artifact.pages.get(page);
    if (!result) {
      result = (async () => {
        const target = join(artifact.directory, `page-${page}.png`);
        const source = /\.(pdf|docx?|pptx?|xlsx?)$/i.test(artifact.source) ? await this.pdf(artifact) : artifact.source;
        await execute(process.env.EPISTEME_PYTHON ?? "python3", [renderer, source, target, String(page)], { timeout: 120000, maxBuffer: 1024 * 1024 });
        return target;
      })();
      artifact.pages.set(page, result);
      void result.catch(() => artifact.pages.delete(page));
    }
    // Keep only paths in memory; page bytes remain in the bounded derivative directory.
    return new Uint8Array(await readFile(await result));
  }

  async clear() {
    clearInterval(this.cleanup);
    const entries = [...this.entries.values()]; this.entries.clear();
    await Promise.all(entries.map(async value => { const item = await value.catch(() => null); if (item) await rm(item.directory, { recursive: true, force: true }); }));
  }
}
export const sourceArtifacts = new SourceArtifacts();
