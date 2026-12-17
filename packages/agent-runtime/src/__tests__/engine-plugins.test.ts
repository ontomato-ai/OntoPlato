import { createHash } from "node:crypto";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { existsSync } from "node:fs";
import { mkdir, mkdtemp, readdir, readFile, rm, stat, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { crc32, deflateRawSync } from "node:zlib";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ENGINE_PLUGIN_DECLARATION_PATH,
  ENGINE_PLUGIN_ENTRY_PATH,
  ENGINE_PLUGIN_SANDBOX_DIR,
  RUNTIME_ENGINE_PLUGIN_PATHS,
  enginePluginPreflightResultSchema,
  enginePluginRuntimeReportSchema,
  enginePluginStageResultSchema,
  enginePluginUninstallPreflightResultSchema,
  enginePluginUninstallResultSchema,
} from "@ontomato/contracts/execution-engine-plugins";
import { MARKET_MANIFEST_NAME } from "@ontomato/contracts/market";
import {
  HARNESS_PLUGIN_API_VERSION,
  NativeSessionMissing,
  NativeSessionRebuildRequired,
  type HarnessPlugin,
} from "../adapters/contract";
import { discoverHarnessesWithPlugins } from "../adapters/installed";
import { HarnessRegistry } from "../adapters/registry";
import { EnginePluginManager } from "../engine-plugins/manager";
import {
  extractEnginePluginZip,
  inspectEnginePluginZip,
  isCanonicalSemver,
  isValidSemverRange,
} from "../engine-plugins/zip";
import { createRuntimeHttp } from "../http";
import type { AgentRuntime } from "../runtime";
import { prepareCodeSandboxMounts, resolveEngineSandboxMountLine } from "../sandbox/mounts";
import type { EngineUsageSummary, RuntimeStore } from "../store";

interface ZipInputEntry {
  name: string;
  content?: Buffer | string;
  mode?: number;
  compress?: boolean;
  overrideCrc?: number;
}

function buildZip(entries: readonly ZipInputEntry[]): Buffer {
  const localParts: Buffer[] = [];
  const centralParts: Buffer[] = [];
  let offset = 0;

  for (const entry of entries) {
    const nameBuf = Buffer.from(entry.name, "utf8");
    const isDir = entry.name.endsWith("/");
    const raw = isDir
      ? Buffer.alloc(0)
      : Buffer.isBuffer(entry.content)
        ? entry.content
        : Buffer.from(entry.content ?? "", "utf8");
    const method = !isDir && entry.compress !== false ? 8 : 0;
    const compressed = method === 8 ? deflateRawSync(raw) : raw;
    const checksum = (entry.overrideCrc ?? crc32(raw)) >>> 0;
    const mode = entry.mode ?? (isDir ? 0o040755 : 0o100644);
    const externalAttrs = (mode & 0xffff) << 16;

    const local = Buffer.alloc(30 + nameBuf.length);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(0, 6);
    local.writeUInt16LE(method, 8);
    local.writeUInt32LE(checksum, 14);
    local.writeUInt32LE(compressed.length, 18);
    local.writeUInt32LE(raw.length, 22);
    local.writeUInt16LE(nameBuf.length, 26);
    local.writeUInt16LE(0, 28);
    nameBuf.copy(local, 30);
    localParts.push(local, compressed);

    const central = Buffer.alloc(46 + nameBuf.length);
    central.writeUInt32LE(0x02014b50, 0);
    central.writeUInt16LE(0x0314, 4); // Unix made-by
    central.writeUInt16LE(20, 6);
    central.writeUInt16LE(0, 8);
    central.writeUInt16LE(method, 10);
    central.writeUInt32LE(checksum, 16);
    central.writeUInt32LE(compressed.length, 20);
    central.writeUInt32LE(raw.length, 24);
    central.writeUInt16LE(nameBuf.length, 28);
    central.writeUInt16LE(0, 30);
    central.writeUInt16LE(0, 32);
    central.writeUInt16LE(0, 34);
    central.writeUInt16LE(0, 36);
    central.writeUInt32LE(externalAttrs >>> 0, 38);
    central.writeUInt32LE(offset, 42);
    nameBuf.copy(central, 46);
    centralParts.push(central);

    offset += local.length + compressed.length;
  }

  const centralBuffer = Buffer.concat(centralParts);
  const eocd = Buffer.alloc(22);
  eocd.writeUInt32LE(0x06054b50, 0);
  eocd.writeUInt16LE(0, 4);
  eocd.writeUInt16LE(0, 6);
  eocd.writeUInt16LE(entries.length, 8);
  eocd.writeUInt16LE(entries.length, 10);
  eocd.writeUInt32LE(centralBuffer.length, 12);
  eocd.writeUInt32LE(offset, 16);
  eocd.writeUInt16LE(0, 20);

  return Buffer.concat([...localParts, centralBuffer, eocd]);
}

function computePayloadChecksum(files: ReadonlyMap<string, Buffer>): string {
  const sorted = [...files.entries()]
    .filter(([name]) => name !== MARKET_MANIFEST_NAME)
    .map(([name, bytes]) => ({ path: Buffer.from(name, "utf8"), bytes }))
    .sort((a, b) => Buffer.compare(a.path, b.path));
  const hash = createHash("sha256");
  const len = Buffer.alloc(8);
  for (const item of sorted) {
    len.writeBigUInt64BE(BigInt(item.path.byteLength));
    hash.update(len).update(item.path);
    len.writeBigUInt64BE(BigInt(item.bytes.byteLength));
    hash.update(len).update(item.bytes);
  }
  return `sha256:${hash.digest("hex")}`;
}

function stubBuiltIn(id: string, displayName: string, installed: boolean): HarnessPlugin {
  return {
    id,
    displayName,
    installed: async () => installed,
    importsHistory: true,
    nativeTools: [],
    describeTool: () => ({ kind: "other" }),
    async open() {
      throw new Error("stub open");
    },
  };
}

interface BuildEngineZipOptions {
  engineId?: string;
  marketId?: string;
  version?: string;
  platformRange?: string;
  title?: string;
  displayName?: string;
  apiVersion?: number;
  architectures?: ("amd64" | "arm64")[];
  sourceLevel?: "public" | "private";
  provides?: string[];
  inputs?: unknown[];
  prefix?: string;
  indexSource?: string;
  extraFiles?: Array<{ path: string; content: Buffer | string; mode?: number; compress?: boolean }>;
  tamperChecksum?: string;
}

function buildEnginePluginZip(options: BuildEngineZipOptions = {}): {
  zip: Buffer;
  checksum: string;
  marketId: string;
  engineId: string;
  version: string;
} {
  const engineId = options.engineId ?? "kimi-cli";
  const marketId = options.marketId ?? `acme:execution-engine-adapter:${engineId}`;
  const version = options.version ?? "1.0.0";
  const displayName = options.displayName ?? "Kimi CLI";
  const prefix = options.prefix ?? "";

  const declaration = {
    apiVersion: options.apiVersion ?? HARNESS_PLUGIN_API_VERSION,
    engineId,
    displayName,
    ...(options.architectures ? { architectures: options.architectures } : {}),
  };
  const indexSource =
    options.indexSource ??
    `export default function createPlugin(ctx) {
  return {
    id: ${JSON.stringify(engineId)},
    displayName: ${JSON.stringify(displayName)},
    installed: async () => true,
    importsHistory: true,
    nativeTools: ["run_cli"],
    describeTool: (name, args) => name === "run_cli" ? { kind: "command", command: String(args.cmd ?? "") } : { kind: "other" },
    open: async () => {
      if (ctx.sandboxDir !== ${JSON.stringify(ENGINE_PLUGIN_SANDBOX_DIR)}) throw new Error("bad sandboxDir");
      throw new ctx.errors.NativeSessionMissing();
    },
  };
}
`;

  const payloadFiles = new Map<string, Buffer>([
    [ENGINE_PLUGIN_DECLARATION_PATH, Buffer.from(JSON.stringify(declaration, null, 2))],
    [ENGINE_PLUGIN_ENTRY_PATH, Buffer.from(indexSource, "utf8")],
    ["payload/bin/runner", Buffer.from("#!/bin/sh\necho ok\n", "utf8")],
  ]);
  const modes = new Map<string, number>([["payload/bin/runner", 0o100755]]);
  const compressMap = new Map<string, boolean>();
  for (const extra of options.extraFiles ?? []) {
    payloadFiles.set(extra.path, Buffer.isBuffer(extra.content) ? extra.content : Buffer.from(extra.content, "utf8"));
    if (extra.mode !== undefined) modes.set(extra.path, extra.mode);
    if (extra.compress !== undefined) compressMap.set(extra.path, extra.compress);
  }

  const checksum = options.tamperChecksum ?? computePayloadChecksum(payloadFiles);
  const manifest = {
    id: marketId,
    kind: "execution-engine-adapter",
    version,
    platformRange: options.platformRange ?? ">=5.0.0 <6.0.0",
    title: options.title ?? "Kimi CLI Engine",
    description: "External execution engine adapter fixture",
    provides: options.provides ?? [engineId],
    inputs: options.inputs ?? [],
    maintainer: { name: "Acme", contact: "ops@example.com" },
    checksum,
    sourceLevel: options.sourceLevel ?? "public",
  };

  const zipEntries: ZipInputEntry[] = [
    { name: `${prefix}${MARKET_MANIFEST_NAME}`, content: Buffer.from(JSON.stringify(manifest, null, 2)) },
  ];
  for (const [relPath, content] of payloadFiles) {
    zipEntries.push({
      name: `${prefix}${relPath}`,
      content,
      mode: modes.get(relPath) ?? 0o100644,
      compress: compressMap.get(relPath),
    });
  }

  return { zip: buildZip(zipEntries), checksum, marketId, engineId, version };
}

describe("slim execution engine plugins", () => {
  const dirs: string[] = [];
  const servers: Server[] = [];

  async function makeTempDir(prefix = "engine-plugin-test-"): Promise<string> {
    const dir = await mkdtemp(path.join(tmpdir(), prefix));
    dirs.push(dir);
    return dir;
  }

  afterEach(async () => {
    vi.restoreAllMocks();
    for (const server of servers.splice(0)) {
      await new Promise<void>((resolve) => server.close(() => resolve()));
    }
    for (const dir of dirs.splice(0)) {
      await rm(dir, { recursive: true, force: true });
    }
  });

  it("validates canonical SemVer versions and SemVer ranges", () => {
    expect(isCanonicalSemver("1.2.3")).toBe(true);
    expect(isCanonicalSemver("1.2.3-rc.1+build.4")).toBe(true);
    expect(isCanonicalSemver("v1.2.3")).toBe(false);
    expect(isCanonicalSemver("01.2.3")).toBe(false);

    expect(isValidSemverRange(">=5.0.0 <6.0.0")).toBe(true);
    expect(isValidSemverRange("^5.1.0 || ~6.0.0")).toBe(true);
    expect(isValidSemverRange("5.0.0 - 6.0.0")).toBe(true);
    expect(isValidSemverRange("5.x")).toBe(true);
    expect(isValidSemverRange("*")).toBe(true);
    expect(isValidSemverRange("")).toBe(false);
    expect(isValidSemverRange("not-a-range")).toBe(false);
    expect(isValidSemverRange(">=5.0.0 ||")).toBe(false);
    expect(isValidSemverRange("1.2.3.4")).toBe(false);
  });

  it("stream-validates and extracts ZIP packages while preserving +x bits and rejecting malformed archives", async () => {
    const work = await makeTempDir();
    const markerFile = path.join(work, "should-not-execute.txt");
    const pkg = buildEnginePluginZip({
      prefix: "kimi-pkg/",
      indexSource: `import { writeFileSync } from "node:fs"; writeFileSync(${JSON.stringify(markerFile)}, "ran"); export default () => ({});`,
      extraFiles: [{ path: "payload/stored.txt", content: "plain-stored", compress: false }],
    });
    const zipPath = path.join(work, "valid.zip");
    await writeFile(zipPath, pkg.zip);

    const inspected = await inspectEnginePluginZip(zipPath);
    expect(inspected.manifest.id).toBe(pkg.marketId);
    expect(inspected.declaration.engineId).toBe("kimi-cli");
    expect(existsSync(markerFile)).toBe(false);

    const extracted = path.join(work, "out");
    await extractEnginePluginZip(zipPath, extracted);
    expect(existsSync(markerFile)).toBe(false);
    expect((await stat(path.join(extracted, "payload/bin/runner"))).mode & 0o111).not.toBe(0);
    expect(await readFile(path.join(extracted, "payload/stored.txt"), "utf8")).toBe("plain-stored");
    expect(existsSync(path.join(extracted, MARKET_MANIFEST_NAME))).toBe(true);

    // Rejects path traversal
    const traversalZip = path.join(work, "traversal.zip");
    await writeFile(traversalZip, buildZip([{ name: "../escape.txt", content: "bad" }]));
    await expect(inspectEnginePluginZip(traversalZip)).rejects.toMatchObject({ status: 400 });

    // Rejects symlinks
    const symlinkZip = path.join(work, "symlink.zip");
    await writeFile(
      symlinkZip,
      buildZip([{ name: "payload/link", content: "/etc/passwd", mode: 0o120777 }]),
    );
    await expect(inspectEnginePluginZip(symlinkZip)).rejects.toMatchObject({ status: 400 });

    // Rejects CRC32 mismatch
    const badCrcZip = path.join(work, "badcrc.zip");
    await writeFile(
      badCrcZip,
      buildZip([
        { name: MARKET_MANIFEST_NAME, content: "{}", overrideCrc: 0xdeadbeef },
        { name: ENGINE_PLUGIN_DECLARATION_PATH, content: "{}" },
        { name: ENGINE_PLUGIN_ENTRY_PATH, content: "" },
      ]),
    );
    await expect(inspectEnginePluginZip(badCrcZip)).rejects.toMatchObject({ status: 400 });

    // Rejects tampered payload checksum, non-empty inputs, and provides mismatch
    for (const broken of [
      buildEnginePluginZip({ tamperChecksum: `sha256:${"0".repeat(64)}` }),
      buildEnginePluginZip({ inputs: [{ key: "k" }] }),
      buildEnginePluginZip({ provides: ["wrong-engine"] }),
    ]) {
      const brokenPath = path.join(work, `broken-${Math.random().toString(16).slice(2)}.zip`);
      await writeFile(brokenPath, broken.zip);
      await expect(inspectEnginePluginZip(brokenPath)).rejects.toMatchObject({ status: 400 });
    }
  });

  it("mounts only the selected external engine payload read-only to /opt/ontoplato-engine and never in code sandboxes", async () => {
    const work = await makeTempDir();
    const payloadDir = path.join(work, "payload");
    await mkdir(payloadDir, { recursive: true });
    const mountLine = await resolveEngineSandboxMountLine({
      hostDir: payloadDir,
      sandboxDir: ENGINE_PLUGIN_SANDBOX_DIR,
    });
    expect(mountLine).toContain(`src: ${JSON.stringify(payloadDir)}`);
    expect(mountLine).toContain(`dst: ${JSON.stringify(ENGINE_PLUGIN_SANDBOX_DIR)}`);
    expect(mountLine).toContain("rw: false");

    await expect(
      resolveEngineSandboxMountLine({ hostDir: payloadDir, sandboxDir: "/etc/override" }),
    ).rejects.toThrow(/must be \/opt\/ontoplato-engine/);

    const linkPath = path.join(work, "link-payload");
    await symlink(payloadDir, linkPath);
    await expect(
      resolveEngineSandboxMountLine({ hostDir: linkPath, sandboxDir: ENGINE_PLUGIN_SANDBOX_DIR }),
    ).rejects.toThrow(/non-symlink directory/);

    const codeTemp = path.join(work, "code-temp");
    await mkdir(codeTemp, { recursive: true });
    const codePrepared = await prepareCodeSandboxMounts(
      { directory: work, libraries: [] },
      codeTemp,
      20001,
    );
    expect(codePrepared.mounts.join("\n")).not.toContain(ENGINE_PLUGIN_SANDBOX_DIR);
  });

  it("runs full HTTP lifecycle: auth, preflight, stage, startup load, upgrade, conflict guards, and uninstall", async () => {
    const root = await makeTempDir();
    let usage: EngineUsageSummary = { blockingRunCount: 0, historicalSessionCount: 0 };
    const fakeStore = {
      engineUsage: vi.fn(async () => usage),
    } as unknown as RuntimeStore;

    const builtIns = [stubBuiltIn("pi", "PI", true), stubBuiltIn("codex", "Codex", false)];

    async function bootServer(arch = "arm64") {
      const discovered = await discoverHarnessesWithPlugins({ plugins: builtIns, root, arch });
      const manager = new EnginePluginManager(root, fakeStore, discovered.registry, discovered.startupSnapshots, arch);
      const app = createRuntimeHttp({
        options: {
          root,
          hosts: [
            { id: "workbench", token: "wb-secret", providers: ["platform"], enginePlugins: true },
            { id: "ontology", token: "onto-secret", providers: ["platform"] },
          ],
          engineRegistry: discovered.registry,
        },
        enginePlugins: manager,
      } as unknown as AgentRuntime);
      const server = createServer(app);
      servers.push(server);
      await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
      const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
      return { base, registry: discovered.registry, manager, server };
    }

    const wbHeaders = (extra: Record<string, string> = {}) => ({
      authorization: "Bearer wb-secret",
      "x-correlation-id": "test-corr",
      ...extra,
    });

    // Boot #1: empty deployment
    let booted = await bootServer("arm64");

    // Host capability enforcement
    expect((await fetch(`${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.runtime}`)).status).toBe(401);
    expect(
      (
        await fetch(`${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.runtime}`, {
          headers: { authorization: "Bearer onto-secret", "x-correlation-id": "test-corr" },
        })
      ).status,
    ).toBe(403);

    // Content-type and empty-body checks
    const pkgV1 = buildEnginePluginZip({ version: "1.0.0", architectures: ["arm64"] });
    expect(
      (
        await fetch(`${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.preflight}`, {
          method: "POST",
          headers: wbHeaders({ "content-type": "application/json" }),
          body: "{}",
        })
      ).status,
    ).toBe(415);
    expect(
      (
        await fetch(`${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.preflight}`, {
          method: "POST",
          headers: wbHeaders({ "content-type": "application/zip" }),
          body: Buffer.alloc(0),
        })
      ).status,
    ).toBe(400);

    // Preflight + stage v1
    const preflightRes = await fetch(
      `${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.preflight}?operation=install`,
      {
        method: "POST",
        headers: wbHeaders({ "content-type": "application/zip" }),
        body: new Uint8Array(pkgV1.zip),
      },
    );
    expect(preflightRes.status).toBe(200);
    const preflightBody = enginePluginPreflightResultSchema.parse(await preflightRes.json());
    expect(preflightBody.issues).toEqual([]);
    expect(preflightBody.engineId).toBe("kimi-cli");
    expect(preflightBody.runtimeArchitecture).toBe("arm64");

    const stageRes = await fetch(
      `${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.stage}?operation=install`,
      {
        method: "POST",
        headers: wbHeaders({ "content-type": "application/octet-stream" }),
        body: new Uint8Array(pkgV1.zip),
      },
    );
    expect(stageRes.status).toBe(201);
    const stageBody = enginePluginStageResultSchema.parse(await stageRes.json());
    expect(stageBody.pendingStatus).toBe("pending_enable");
    expect(stageBody.restartRequired).toBe(true);
    expect(stageBody.slot.active).toBeNull();
    expect(stageBody.slot.next?.version).toBe("1.0.0");

    // Temp upload files must be cleaned up
    const tmpLeft = await readdir(path.join(root, "engine-plugins/.tmp")).catch(() => []);
    expect(tmpLeft).toEqual([]);

    // Runtime report before restart exposes full disk metadata for Workbench MarketInstallation synthesis
    const beforeRestartReport = enginePluginRuntimeReportSchema.parse(
      await (await fetch(`${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.runtime}`, { headers: wbHeaders() })).json(),
    );
    expect(beforeRestartReport.builtInEngines).toEqual(["codex", "pi"]);
    expect(beforeRestartReport.plugins).toHaveLength(1);
    expect(beforeRestartReport.plugins[0]).toMatchObject({
      engineId: "kimi-cli",
      runtimeStatus: "not_found",
      pendingStatus: "pending_enable",
      diskPresent: true,
      diskMarketId: pkgV1.marketId,
      diskVersion: "1.0.0",
      diskPlatformRange: ">=5.0.0 <6.0.0",
      diskSourceLevel: "public",
      diskChecksum: pkgV1.checksum,
      diskTitle: "Kimi CLI Engine",
      diskDeclaredApiVersion: "1",
      diskArchitectures: ["arm64"],
      restartRequired: true,
      restartService: "agent-runtime",
    });

    // Rejects shadowing even an uninstalled compiled built-in ("codex"), wrong API version, wrong arch, and slot conflict
    for (const [candidate, expectedCode, expectedStatus] of [
      [buildEnginePluginZip({ engineId: "codex" }), "ENGINE_PLUGIN_BUILTIN_CONFLICT", 422],
      [buildEnginePluginZip({ engineId: "other-api", apiVersion: 2 }), "ENGINE_PLUGIN_API_VERSION_INCOMPATIBLE", 422],
      [buildEnginePluginZip({ engineId: "amd-only", architectures: ["amd64"] }), "ENGINE_PLUGIN_ARCHITECTURE_INCOMPATIBLE", 422],
      [buildEnginePluginZip({ engineId: "kimi-cli", marketId: "other:execution-engine-adapter:kimi-cli" }), "ENGINE_PLUGIN_SLOT_CONFLICT", 409],
      [buildEnginePluginZip({ engineId: "kimi-renamed", marketId: pkgV1.marketId }), "ENGINE_PLUGIN_ENGINE_ID_CHANGED", 409],
    ] as const) {
      const checkRes = await fetch(
        `${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.stage}?operation=install`,
        {
          method: "POST",
          headers: wbHeaders({ "content-type": "application/zip" }),
          body: new Uint8Array(candidate.zip),
        },
      );
      expect(checkRes.status).toBe(expectedStatus);
      const errJson = (await checkRes.json()) as { error: { code: string } };
      expect(errJson.error.code).toBe(expectedCode);
    }

    // Also verify uninstalling a pending_enable plugin removes it immediately with restartRequired: false
    const immediatePkg = buildEnginePluginZip({ engineId: "temp-engine", version: "0.1.0" });
    expect(
      (
        await fetch(`${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.stage}?operation=install`, {
          method: "POST",
          headers: wbHeaders({ "content-type": "application/zip" }),
          body: new Uint8Array(immediatePkg.zip),
        })
      ).status,
    ).toBe(201);
    const immediateUninstallRes = await fetch(`${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.uninstall}`, {
      method: "POST",
      headers: wbHeaders({ "content-type": "application/json" }),
      body: JSON.stringify({ engineId: "temp-engine", expectedMarketId: immediatePkg.marketId }),
    });
    expect(immediateUninstallRes.status).toBe(200);
    const immediateUninstall = enginePluginUninstallResultSchema.parse(await immediateUninstallRes.json());
    expect(immediateUninstall.pendingStatus).toBeNull();
    expect(immediateUninstall.restartRequired).toBe(false);
    expect(existsSync(path.join(root, "engine-plugins/slots/temp-engine.json"))).toBe(false);
    expect(existsSync(path.join(root, "engine-plugins/versions/temp-engine"))).toBe(false);

    // Leave an orphan directory to verify startup cleanup
    await mkdir(path.join(root, "engine-plugins/versions/orphan-engine/rev-old"), { recursive: true });

    // Boot #2 (simulated restart): v1 promoted to active, loaded into registry, orphan pruned
    booted = await bootServer("arm64");
    expect(existsSync(path.join(root, "engine-plugins/versions/orphan-engine"))).toBe(false);
    expect(booted.registry.ids()).toEqual(["pi", "kimi-cli"]);
    expect(booted.registry.sandboxMount("kimi-cli")?.sandboxDir).toBe(ENGINE_PLUGIN_SANDBOX_DIR);
    // Verify shared error classes preserve instanceof across external plugin boundary
    await expect(booted.registry.get("kimi-cli").open({} as never)).rejects.toBeInstanceOf(NativeSessionMissing);
    expect(NativeSessionRebuildRequired).toBeDefined();

    const activeReport = enginePluginRuntimeReportSchema.parse(
      await (await fetch(`${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.runtime}`, { headers: wbHeaders() })).json(),
    );
    expect(activeReport.plugins[0]).toMatchObject({
      engineId: "kimi-cli",
      runtimeStatus: "loaded",
      loadedMarketId: pkgV1.marketId,
      loadedVersion: "1.0.0",
      pendingStatus: "active",
      diskVersion: "1.0.0",
      restartRequired: false,
    });

    // Stage upgrade v2 while v1 stays active and intact on disk
    const activeHostDir = booted.registry.sandboxMount("kimi-cli")!.hostDir;
    const pkgV2 = buildEnginePluginZip({ version: "2.0.0", architectures: ["amd64", "arm64"] });
    const upgradeRes = await fetch(
      `${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.stage}?operation=upgrade&expectedEngineId=kimi-cli&expectedMarketId=${encodeURIComponent(pkgV1.marketId)}`,
      {
        method: "POST",
        headers: wbHeaders({ "content-type": "application/zip" }),
        body: new Uint8Array(pkgV2.zip),
      },
    );
    expect(upgradeRes.status).toBe(201);
    const upgradeBody = enginePluginStageResultSchema.parse(await upgradeRes.json());
    expect(upgradeBody.pendingStatus).toBe("pending_replace");
    expect(existsSync(activeHostDir)).toBe(true);

    const replaceReport = enginePluginRuntimeReportSchema.parse(
      await (await fetch(`${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.runtime}`, { headers: wbHeaders() })).json(),
    );
    expect(replaceReport.plugins[0]).toMatchObject({
      runtimeStatus: "loaded",
      loadedVersion: "1.0.0",
      diskVersion: "2.0.0",
      diskArchitectures: ["amd64", "arm64"],
      pendingStatus: "pending_replace",
      restartRequired: true,
    });

    // Uninstall guards: built-in 422, wrong expectedMarketId 409, active runs 409
    expect(
      (
        await fetch(`${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.uninstall}`, {
          method: "POST",
          headers: wbHeaders({ "content-type": "application/json" }),
          body: JSON.stringify({ engineId: "pi" }),
        })
      ).status,
    ).toBe(422);
    expect(
      (
        await fetch(`${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.uninstall}`, {
          method: "POST",
          headers: wbHeaders({ "content-type": "application/json" }),
          body: JSON.stringify({ engineId: "kimi-cli", expectedMarketId: "other:execution-engine-adapter:kimi-cli" }),
        })
      ).status,
    ).toBe(409);

    usage = { blockingRunCount: 2, historicalSessionCount: 4 };
    const blockedPreflight = enginePluginUninstallPreflightResultSchema.parse(
      await (
        await fetch(`${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.uninstallPreflight}`, {
          method: "POST",
          headers: wbHeaders({ "content-type": "application/json" }),
          body: JSON.stringify({ engineId: "kimi-cli", expectedMarketId: pkgV1.marketId }),
        })
      ).json(),
    );
    expect(blockedPreflight.blockingRunCount).toBe(2);
    expect(blockedPreflight.issues.map((item) => item.code)).toEqual(["ENGINE_PLUGIN_IN_USE"]);
    expect(
      (
        await fetch(`${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.uninstall}`, {
          method: "POST",
          headers: wbHeaders({ "content-type": "application/json" }),
          body: JSON.stringify({ engineId: "kimi-cli", expectedMarketId: pkgV1.marketId }),
        })
      ).status,
    ).toBe(409);

    // Clear active runs -> uninstall marks pendingRemove, immediately withdraws from registry/catalog while keeping active dir and describe()
    usage = { blockingRunCount: 0, historicalSessionCount: 4 };
    const uninstallRes = await fetch(`${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.uninstall}`, {
      method: "POST",
      headers: wbHeaders({ "content-type": "application/json" }),
      body: JSON.stringify({ engineId: "kimi-cli", expectedMarketId: pkgV1.marketId }),
    });
    expect(uninstallRes.status).toBe(200);
    const uninstallBody = enginePluginUninstallResultSchema.parse(await uninstallRes.json());
    expect(uninstallBody.pendingStatus).toBe("pending_remove");
    expect(uninstallBody.restartRequired).toBe(true);
    expect(existsSync(activeHostDir)).toBe(true);
    expect(booted.registry.ids()).toEqual(["pi"]);
    expect(() => booted.registry.get("kimi-cli")).toThrowError(/Execution engine kimi-cli is not installed/);
    expect(booted.registry.describe("kimi-cli").id).toBe("kimi-cli");

    // Re-installing into a pending_remove slot is blocked until restart
    const reinstallRes = await fetch(
      `${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.stage}?operation=install`,
      {
        method: "POST",
        headers: wbHeaders({ "content-type": "application/zip" }),
        body: new Uint8Array(pkgV1.zip),
      },
    );
    expect(reinstallRes.status).toBe(409);
    expect(((await reinstallRes.json()) as { error: { code: string } }).error.code).toBe("ENGINE_PLUGIN_PENDING_REMOVE");

    // Boot #3 (simulated restart): pendingRemove completes, slot and versions deleted
    booted = await bootServer("arm64");
    expect(booted.registry.ids()).toEqual(["pi"]);
    expect(existsSync(path.join(root, "engine-plugins/slots/kimi-cli.json"))).toBe(false);
    expect(existsSync(path.join(root, "engine-plugins/versions/kimi-cli"))).toBe(false);
    const afterRemoveReport = enginePluginRuntimeReportSchema.parse(
      await (await fetch(`${booted.base}${RUNTIME_ENGINE_PLUGIN_PATHS.runtime}`, { headers: wbHeaders() })).json(),
    );
    expect(afterRemoveReport.plugins).toEqual([]);
  });

  it("isolates failing external plugins at startup so PI and healthy external plugins still start", async () => {
    const root = await makeTempDir();
    const fakeStore = { engineUsage: vi.fn(async () => ({ blockingRunCount: 0, historicalSessionCount: 0 })) } as unknown as RuntimeStore;
    const builtIns = [stubBuiltIn("pi", "PI", true)];
    const initialRegistry = new HarnessRegistry(builtIns, builtIns);
    const manager = new EnginePluginManager(root, fakeStore, initialRegistry, new Map(), "arm64");

    const healthy = buildEnginePluginZip({ engineId: "healthy-engine", version: "1.0.0" });
    const throwing = buildEnginePluginZip({
      engineId: "broken-engine",
      version: "1.0.0",
      indexSource: `export default function () { throw new Error("boom at startup"); }\n`,
    });
    const notInstalled = buildEnginePluginZip({
      engineId: "absent-bin",
      version: "1.0.0",
      indexSource: `export default function () { return { id: "absent-bin", displayName: "Absent", installed: async () => false, importsHistory: true, nativeTools: [], describeTool: () => ({ kind: "other" }), open: async () => { throw new Error("unused"); } }; }\n`,
    });

    for (const pkg of [healthy, throwing, notInstalled]) {
      const zipFile = path.join(root, `${pkg.engineId}.zip`);
      await writeFile(zipFile, pkg.zip);
      await manager.stage(zipFile, { operation: "install" });
    }

    const discovered = await discoverHarnessesWithPlugins({ plugins: builtIns, root, arch: "arm64" });
    expect(discovered.registry.ids()).toEqual(["pi", "healthy-engine"]);
    expect(discovered.startupSnapshots.get("healthy-engine")?.runtimeStatus).toBe("loaded");
    expect(discovered.startupSnapshots.get("broken-engine")).toMatchObject({
      runtimeStatus: "failed",
      failureReason: "boom at startup",
    });
    expect(discovered.startupSnapshots.get("absent-bin")).toMatchObject({
      runtimeStatus: "failed",
      failureReason: expect.stringContaining("installed() check returned false"),
    });
  });
});
