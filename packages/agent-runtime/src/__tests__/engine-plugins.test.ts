import { createHash } from "node:crypto";
import { createServer, request as httpRequest, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { existsSync } from "node:fs";
import { mkdir, mkdtemp, readdir, readFile, rm, stat, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { crc32, deflateRawSync } from "node:zlib";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ENGINE_PLUGIN_ADAPTER_JSON_MAX_BYTES,
  ENGINE_PLUGIN_DECLARATION_PATH,
  ENGINE_PLUGIN_ENTRY_PATH,
  ENGINE_PLUGIN_MAX_EXTRACTED_BYTES,
  ENGINE_PLUGIN_MAX_PACKAGE_BYTES,
  ENGINE_PLUGIN_SANDBOX_DIR,
  RUNTIME_ENGINE_PLUGIN_PATHS,
  enginePluginPreflightResultSchema,
  enginePluginRuntimeReportSchema,
  enginePluginSlotSchema,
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
import { discoverHarnessesWithPlugins, loadCompiledHarnesses } from "../adapters/installed";
import { HarnessRegistry } from "../adapters/registry";
import { EnginePluginManager } from "../engine-plugins/manager";
import { extractEnginePluginZip, inspectEnginePluginZip } from "../engine-plugins/zip";
import { createRuntimeHttp } from "../http";
import type { AgentRuntime } from "../runtime";
import { prepareCodeSandboxMounts, resolveEngineSandboxMountLine } from "../sandbox/mounts";
import { RuntimeStore, type EngineUsageSummary } from "../store";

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

  it("stream-validates and extracts ZIP packages via yauzl while preserving +x bits and rejecting malformed archives", async () => {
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
    const writtenManifest = JSON.parse(await readFile(path.join(extracted, MARKET_MANIFEST_NAME), "utf8")) as {
      checksum: string;
      sourceLevel: string;
    };
    expect(writtenManifest.checksum).toBe(pkg.checksum);
    expect(writtenManifest.sourceLevel).toBe("public");

    // Rejects path traversal, symlinks, AppleDouble, backslashes, duplicate entries, and CRC32 mismatch
    const malformedCases: Array<[string, ZipInputEntry[]]> = [
      ["traversal.zip", [{ name: "../escape.txt", content: "bad" }]],
      ["backslash.zip", [{ name: "payload\\index.mjs", content: "bad" }]],
      ["symlink.zip", [{ name: "payload/link", content: "/etc/passwd", mode: 0o120777 }]],
      [
        "appledouble.zip",
        [
          { name: MARKET_MANIFEST_NAME, content: "{}" },
          { name: "__MACOSX/._ontoplato-market.json", content: "meta" },
        ],
      ],
      [
        "appledouble-dotunderscore.zip",
        [
          { name: MARKET_MANIFEST_NAME, content: "{}" },
          { name: "payload/._adapter.json", content: "meta" },
        ],
      ],
      [
        "duplicate.zip",
        [
          { name: MARKET_MANIFEST_NAME, content: "{}" },
          { name: MARKET_MANIFEST_NAME, content: "{}" },
        ],
      ],
      [
        "badcrc.zip",
        [
          { name: MARKET_MANIFEST_NAME, content: "{}", overrideCrc: 0xdeadbeef },
          { name: ENGINE_PLUGIN_DECLARATION_PATH, content: "{}" },
          { name: ENGINE_PLUGIN_ENTRY_PATH, content: "" },
        ],
      ],
    ];
    for (const [fileName, entries] of malformedCases) {
      const badZipPath = path.join(work, fileName);
      await writeFile(badZipPath, buildZip(entries));
      await expect(inspectEnginePluginZip(badZipPath)).rejects.toMatchObject({ status: 400 });
    }

    // Rejects tampered checksum, non-empty inputs, provides mismatch, and invalid SemVer / SemVer range
    for (const broken of [
      buildEnginePluginZip({ tamperChecksum: `sha256:${"0".repeat(64)}` }),
      buildEnginePluginZip({ inputs: [{ key: "k" }] }),
      buildEnginePluginZip({ provides: ["wrong-engine"] }),
      buildEnginePluginZip({ version: "v1.0.0" }),
      buildEnginePluginZip({ platformRange: "not-a-semver-range" }),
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

  it("runs full HTTP lifecycle: auth, preflight, stage, pure-pointer slots, startup load, upgrade, conflict guards, and uninstall", async () => {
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
    expect(typeof stageBody.slot.next).toBe("string");

    // Slot file on disk stores pure revision pointers only (no duplicated market metadata)
    const rawSlotOnDisk = JSON.parse(
      await readFile(path.join(root, "engine-plugins/slots/kimi-cli.json"), "utf8"),
    ) as Record<string, unknown>;
    expect(Object.keys(rawSlotOnDisk).sort()).toEqual(["active", "engineId", "next", "pendingRemove"]);
    expect(enginePluginSlotSchema.parse(rawSlotOnDisk)).toEqual(stageBody.slot);

    // Temp upload files must be cleaned up
    const tmpLeft = await readdir(path.join(root, "engine-plugins/.tmp")).catch(() => []);
    expect(tmpLeft).toEqual([]);

    // Runtime report before restart exposes full disk metadata read directly from `<versionDir>/ontoplato-market.json`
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

    // Uninstalling a pending_enable plugin removes it immediately with restartRequired: false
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

    // Leave an orphan directory to verify startup cleanup when slots/ is a valid directory
    await mkdir(path.join(root, "engine-plugins/versions/orphan-engine/rev-old"), { recursive: true });

    // Boot #2 (simulated restart): v1 promoted to active, loaded into registry, orphan pruned
    booted = await bootServer("arm64");
    expect(existsSync(path.join(root, "engine-plugins/versions/orphan-engine"))).toBe(false);
    expect(booted.registry.ids()).toEqual(["pi", "kimi-cli"]);
    expect(booted.registry.sandboxMount("kimi-cli")?.sandboxDir).toBe(ENGINE_PLUGIN_SANDBOX_DIR);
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

  it("isolates failing plugins and rejects non-boolean truthy installed() return values at startup", async () => {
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
    const stringFalseInstalled = buildEnginePluginZip({
      engineId: "string-false",
      version: "1.0.0",
      indexSource: `export default function () { return { id: "string-false", displayName: "String False", installed: async () => "false", importsHistory: true, nativeTools: [], describeTool: () => ({ kind: "other" }), open: async () => { throw new Error("unused"); } }; }\n`,
    });
    const numberTruthyInstalled = buildEnginePluginZip({
      engineId: "num-truthy",
      version: "1.0.0",
      indexSource: `export default function () { return { id: "num-truthy", displayName: "Num Truthy", installed: async () => 1, importsHistory: true, nativeTools: [], describeTool: () => ({ kind: "other" }), open: async () => { throw new Error("unused"); } }; }\n`,
    });

    for (const pkg of [healthy, throwing, notInstalled, stringFalseInstalled, numberTruthyInstalled]) {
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
    // Failed startup probes must never report loadedMarketId/loadedVersion/loadedChecksum.
    for (const failedId of ["broken-engine", "absent-bin", "string-false", "num-truthy"]) {
      const snap = discovered.startupSnapshots.get(failedId);
      expect(snap?.loadedMarketId).toBeUndefined();
      expect(snap?.loadedVersion).toBeUndefined();
      expect(snap?.loadedChecksum).toBeUndefined();
    }
    const failedManager = new EnginePluginManager(root, fakeStore, discovered.registry, discovered.startupSnapshots, "arm64");
    const failedReport = await failedManager.runtimeReport();
    const brokenRow = failedReport.plugins.find((item) => item.engineId === "broken-engine");
    expect(brokenRow).toMatchObject({
      runtimeStatus: "failed",
      failureReason: "boom at startup",
      diskMarketId: throwing.marketId,
      diskVersion: "1.0.0",
      diskChecksum: throwing.checksum,
    });
    expect(brokenRow?.loadedMarketId).toBeUndefined();
    expect(brokenRow?.loadedVersion).toBeUndefined();
    expect(brokenRow?.loadedChecksum).toBeUndefined();
    expect(discovered.startupSnapshots.get("absent-bin")).toMatchObject({
      runtimeStatus: "failed",
      failureReason: expect.stringContaining("installed() check must return boolean true"),
    });
    expect(discovered.startupSnapshots.get("string-false")).toMatchObject({
      runtimeStatus: "failed",
      failureReason: expect.stringContaining("received string"),
    });
    expect(discovered.startupSnapshots.get("num-truthy")).toMatchObject({
      runtimeStatus: "failed",
      failureReason: expect.stringContaining("received number"),
    });
  });

  it("refuses to load, report ownership, or match expectedMarketId when <versionDir>/ontoplato-market.json is missing", async () => {
    const root = await makeTempDir();
    const fakeStore = { engineUsage: vi.fn(async () => ({ blockingRunCount: 0, historicalSessionCount: 0 })) } as unknown as RuntimeStore;
    const builtIns = [stubBuiltIn("pi", "PI", true)];
    const initialRegistry = new HarnessRegistry(builtIns, builtIns);
    const initialManager = new EnginePluginManager(root, fakeStore, initialRegistry, new Map(), "arm64");

    const pkgV1 = buildEnginePluginZip({ engineId: "kimi-cli", version: "1.0.0" });
    const zipV1 = path.join(root, "v1.zip");
    await writeFile(zipV1, pkgV1.zip);
    const staged = await initialManager.stage(zipV1, { operation: "install" });
    const rev1 = staged.slot.next!;

    // First boot loads cleanly
    const firstBoot = await discoverHarnessesWithPlugins({ plugins: builtIns, root, arch: "arm64" });
    expect(firstBoot.registry.ids()).toEqual(["pi", "kimi-cli"]);

    // Simulate broken backup restore that drops `<versionDir>/ontoplato-market.json`
    await rm(path.join(root, "engine-plugins/versions/kimi-cli", rev1, MARKET_MANIFEST_NAME));

    // Restart must isolate and FAIL this slot (never load from a slot metadata copy)
    const secondBoot = await discoverHarnessesWithPlugins({ plugins: builtIns, root, arch: "arm64" });
    expect(secondBoot.registry.ids()).toEqual(["pi"]);
    expect(secondBoot.startupSnapshots.get("kimi-cli")).toMatchObject({
      runtimeStatus: "failed",
      failureReason: expect.stringContaining(MARKET_MANIFEST_NAME),
    });

    const managerAfterBrokenRestore = new EnginePluginManager(
      root,
      fakeStore,
      secondBoot.registry,
      secondBoot.startupSnapshots,
      "arm64",
    );
    const report = await managerAfterBrokenRestore.runtimeReport();
    expect(report.plugins).toHaveLength(1);
    expect(report.plugins[0]).toMatchObject({
      engineId: "kimi-cli",
      runtimeStatus: "failed",
      diskPresent: true,
      pendingStatus: "active",
      restartRequired: false,
    });
    expect(report.plugins[0]!.diskMarketId).toBeUndefined();
    expect(report.plugins[0]!.loadedMarketId).toBeUndefined();

    // Upgrade preflight must report corrupt slot rather than guessing owner from slot JSON
    const pkgV2 = buildEnginePluginZip({ engineId: "kimi-cli", version: "2.0.0" });
    const zipV2 = path.join(root, "v2.zip");
    await writeFile(zipV2, pkgV2.zip);
    const preflightV2 = await managerAfterBrokenRestore.preflight(zipV2, { operation: "upgrade" });
    expect(preflightV2.issues.map((item) => item.code)).toContain("ENGINE_PLUGIN_SLOT_CORRUPT");

    // Uninstall with expectedMarketId must fail 409 because on-disk ownership is missing (no slot fallback)
    await expect(
      managerAfterBrokenRestore.uninstall({ engineId: "kimi-cli", expectedMarketId: pkgV1.marketId }),
    ).rejects.toMatchObject({ status: 409, code: "ENGINE_PLUGIN_MARKET_ID_MISMATCH" });

    // Uninstall without expectedMarketId removes the broken unloaded slot immediately
    const removed = await managerAfterBrokenRestore.uninstall({ engineId: "kimi-cli" });
    expect(removed.slot).toBeNull();
    expect(removed.restartRequired).toBe(false);
    expect(existsSync(path.join(root, "engine-plugins/versions/kimi-cli"))).toBe(false);
  });

  it("preserves versions/ and surfaces storage error when slots/ path is a regular file instead of a directory", async () => {
    const root = await makeTempDir();
    const fakeStore = { engineUsage: vi.fn(async () => ({ blockingRunCount: 0, historicalSessionCount: 0 })) } as unknown as RuntimeStore;
    const builtIns = [stubBuiltIn("pi", "PI", true)];
    const initialRegistry = new HarnessRegistry(builtIns, builtIns);
    const initialManager = new EnginePluginManager(root, fakeStore, initialRegistry, new Map(), "arm64");

    const pkg = buildEnginePluginZip({ engineId: "kimi-cli", version: "1.0.0" });
    const zipFile = path.join(root, "kimi.zip");
    await writeFile(zipFile, pkg.zip);
    const staged = await initialManager.stage(zipFile, { operation: "install" });
    const rev = staged.slot.next!;
    const preservedEntry = path.join(root, "engine-plugins/versions/kimi-cli", rev, ENGINE_PLUGIN_ENTRY_PATH);
    expect(existsSync(preservedEntry)).toBe(true);

    // Replace `slots/` directory with a regular file (triggers non-directory / ENOTDIR on scan)
    await rm(path.join(root, "engine-plugins/slots"), { recursive: true, force: true });
    await writeFile(path.join(root, "engine-plugins/slots"), "not-a-directory");

    const discovered = await discoverHarnessesWithPlugins({ plugins: builtIns, root, arch: "arm64" });
    expect(discovered.registry.ids()).toEqual(["pi"]);
    expect(existsSync(preservedEntry)).toBe(true);

    const manager = new EnginePluginManager(root, fakeStore, discovered.registry, discovered.startupSnapshots, "arm64");
    await expect(manager.runtimeReport()).rejects.toMatchObject({
      status: 500,
      code: "ENGINE_PLUGINS_STORAGE_ERROR",
    });

    // Also verify symlinked `slots` preserves `versions/`
    await rm(path.join(root, "engine-plugins/slots"), { force: true });
    const outsideDir = await makeTempDir("outside-slots-");
    await symlink(outsideDir, path.join(root, "engine-plugins/slots"));
    await discoverHarnessesWithPlugins({ plugins: builtIns, root, arch: "arm64" });
    expect(existsSync(preservedEntry)).toBe(true);
    await expect(manager.runtimeReport()).rejects.toMatchObject({
      status: 500,
      code: "ENGINE_PLUGINS_STORAGE_ERROR",
    });
  });

  it("does not block uninstall or hide historical sessions when runs.status is stopped and admissions.intent remains running after crash recovery", async () => {
    const queries: Array<{ sql: string; params: unknown[] }> = [];
    const sessionsTable = [
      {
        host_id: "workbench",
        domain_id: "d1",
        id: "s-recovered",
        engine: "kimi-cli",
        active_run_id: null,
        preparing_run_id: null,
        latest_run_id: "r-recovered",
      },
      {
        host_id: "workbench",
        domain_id: "d1",
        id: "s-starting",
        engine: "other-engine",
        active_run_id: null,
        preparing_run_id: "r-starting",
        latest_run_id: null,
      },
    ];
    const runsTable = [
      {
        host_id: "workbench",
        domain_id: "d1",
        id: "r-recovered",
        session_id: "s-recovered",
        status: "stopped",
        definition_engine: "kimi-cli",
      },
    ];
    const admissionsTable = [
      // Left behind by crash recovery: run is stopped, but channel intent stayed `running`.
      {
        host_id: "workbench",
        domain_id: "d1",
        key: "r-recovered",
        session_id: "s-recovered",
        deleted: false,
        intent_status: "running",
        intent_cancelled: false,
      },
      // Active preparing intent on a different engine must still block that engine.
      {
        host_id: "workbench",
        domain_id: "d1",
        key: "r-starting",
        session_id: "s-starting",
        deleted: false,
        intent_status: "starting",
        intent_cancelled: false,
      },
    ];

    const extractAdmissionStatuses = (sql: string): Set<string> => {
      const inMatch = /a\.intent->>'status'\s+IN\s*\(([^)]+)\)/i.exec(sql);
      if (inMatch) {
        return new Set([...inMatch[1]!.matchAll(/'([^']+)'/g)].map((m) => m[1]!));
      }
      const eqMatch = /a\.intent->>'status'\s*=\s*'([^']+)'/i.exec(sql);
      if (eqMatch) return new Set([eqMatch[1]!]);
      throw new Error(`Unexpected admissions status predicate in SQL: ${sql}`);
    };

    const store = Object.assign(Object.create(RuntimeStore.prototype) as RuntimeStore, {
      schema: "agent_runtime",
      pool: {
        async query(sql: string, params: unknown[] = []) {
          queries.push({ sql, params });
          const [targetEngine, defaultEngine] = params as [string, string];
          const admissionStatuses = extractAdmissionStatuses(sql);
          if (sql.includes("UNION")) {
            const ids = new Set<string>();
            for (const r of runsTable) {
              const s = sessionsTable.find((item) => item.id === r.session_id);
              const engine = s?.engine ?? r.definition_engine ?? defaultEngine;
              if (r.status !== "stopped" && engine === targetEngine) ids.add(r.id);
            }
            for (const a of admissionsTable) {
              const s = sessionsTable.find((item) => item.id === a.session_id);
              const engine = s?.engine ?? (s?.latest_run_id ? defaultEngine : null);
              if (!a.deleted && !a.intent_cancelled && admissionStatuses.has(a.intent_status) && engine === targetEngine) {
                ids.add(a.key);
              }
            }
            return { rows: [{ count: ids.size }] };
          }
          let historical = 0;
          for (const s of sessionsTable) {
            const engine = s.engine ?? (s.latest_run_id ? defaultEngine : null);
            if (engine !== targetEngine || s.active_run_id !== null || s.preparing_run_id !== null) continue;
            const hasRunningRun = runsTable.some((r) => r.session_id === s.id && r.status !== "stopped");
            const hasActiveAdmission = admissionsTable.some(
              (a) =>
                a.session_id === s.id &&
                !a.deleted &&
                !a.intent_cancelled &&
                admissionStatuses.has(a.intent_status),
            );
            if (!hasRunningRun && !hasActiveAdmission) historical += 1;
          }
          return { rows: [{ count: historical }] };
        },
      },
    });

    const recoveredUsage = await store.engineUsage("kimi-cli");
    expect(recoveredUsage).toEqual({ blockingRunCount: 0, historicalSessionCount: 1 });
    // Verify emitted SQL only checks `starting` admissions (never `running`) in both queries
    expect(queries).toHaveLength(2);
    for (const q of queries) {
      expect(q.sql).toContain("a.intent->>'status' = 'starting'");
      expect(q.sql).not.toContain("'running'");
    }

    // Starting intent on `other-engine` still blocks uninstall
    const startingUsage = await store.engineUsage("other-engine");
    expect(startingUsage).toEqual({ blockingRunCount: 1, historicalSessionCount: 0 });

    // Confirm uninstallPreflight + uninstall proceed cleanly on the crash-recovered engine
    const root = await makeTempDir();
    const builtIns = [stubBuiltIn("pi", "PI", true)];
    const initialRegistry = new HarnessRegistry(builtIns, builtIns);
    const stageManager = new EnginePluginManager(root, store, initialRegistry, new Map(), "arm64");
    const pkg = buildEnginePluginZip({ engineId: "kimi-cli", version: "1.0.0" });
    const zipPath = path.join(root, "kimi.zip");
    await writeFile(zipPath, pkg.zip);
    await stageManager.stage(zipPath, { operation: "install" });
    const booted = await discoverHarnessesWithPlugins({ plugins: builtIns, root, arch: "arm64" });
    const loadedManager = new EnginePluginManager(root, store, booted.registry, booted.startupSnapshots, "arm64");

    const preflight = await loadedManager.uninstallPreflight({ engineId: "kimi-cli", expectedMarketId: pkg.marketId });
    expect(preflight.blockingRunCount).toBe(0);
    expect(preflight.historicalSessionCount).toBe(1);
    expect(preflight.issues).toEqual([]);

    const uninstalled = await loadedManager.uninstall({ engineId: "kimi-cli", expectedMarketId: pkg.marketId });
    expect(uninstalled.pendingStatus).toBe("pending_remove");
    expect(uninstalled.restartRequired).toBe(true);
  });

  it("reports diskProblem instead of folding corrupt runtime slots or manifests into pending_remove", async () => {
    const root = await makeTempDir();
    const fakeStore = { engineUsage: vi.fn(async () => ({ blockingRunCount: 0, historicalSessionCount: 0 })) } as unknown as RuntimeStore;
    const builtIns = [stubBuiltIn("pi", "PI", true)];
    const initialRegistry = new HarnessRegistry(builtIns, builtIns);
    const stageManager = new EnginePluginManager(root, fakeStore, initialRegistry, new Map(), "arm64");

    const pkg = buildEnginePluginZip({ engineId: "kimi-cli", version: "1.0.0" });
    const zipPath = path.join(root, "kimi.zip");
    await writeFile(zipPath, pkg.zip);
    const staged = await stageManager.stage(zipPath, { operation: "install" });
    const rev = staged.slot.next!;

    const booted = await discoverHarnessesWithPlugins({ plugins: builtIns, root, arch: "arm64" });
    expect(booted.registry.ids()).toEqual(["pi", "kimi-cli"]);
    const loadedManager = new EnginePluginManager(root, fakeStore, booted.registry, booted.startupSnapshots, "arm64");

    // 1. Corrupt payload/adapter.json on disk while engine is loaded
    const adapterJsonPath = path.join(root, "engine-plugins/versions/kimi-cli", rev, ENGINE_PLUGIN_DECLARATION_PATH);
    const origAdapterJson = await readFile(adapterJsonPath, "utf8");
    await writeFile(adapterJsonPath, "{broken-json");
    const corruptAdapterReport = enginePluginRuntimeReportSchema.parse(await loadedManager.runtimeReport());
    expect(corruptAdapterReport.plugins[0]?.pendingStatus).toBeNull();
    expect(corruptAdapterReport.plugins[0]?.restartRequired).toBe(false);
    expect(corruptAdapterReport.plugins[0]?.diskProblem).toContain(ENGINE_PLUGIN_DECLARATION_PATH);

    // 2. Restore adapter.json, delete ontoplato-market.json while engine is loaded
    await writeFile(adapterJsonPath, origAdapterJson);
    const manifestPath = path.join(root, "engine-plugins/versions/kimi-cli", rev, MARKET_MANIFEST_NAME);
    const origManifest = await readFile(manifestPath, "utf8");
    await rm(manifestPath);
    const missingManifestReport = enginePluginRuntimeReportSchema.parse(await loadedManager.runtimeReport());
    expect(missingManifestReport.plugins[0]?.pendingStatus).toBeNull();
    expect(missingManifestReport.plugins[0]?.diskProblem).toContain(MARKET_MANIFEST_NAME);

    // 3. Restore manifest, corrupt slot JSON while engine is loaded
    await writeFile(manifestPath, origManifest);
    const slotPath = path.join(root, "engine-plugins/slots/kimi-cli.json");
    await writeFile(slotPath, "{not-valid-slot");
    const corruptSlotReport = enginePluginRuntimeReportSchema.parse(await loadedManager.runtimeReport());
    expect(corruptSlotReport.plugins[0]?.pendingStatus).toBeNull();
    expect(corruptSlotReport.plugins[0]?.restartRequired).toBe(false);
    expect(corruptSlotReport.plugins[0]?.diskProblem).toBeTruthy();

    // 4. Delete slot JSON while engine is loaded -> uninstall MUST NOT fall back to startup snapshot or write pendingRemove
    await rm(slotPath);
    const missingSlotReport = enginePluginRuntimeReportSchema.parse(await loadedManager.runtimeReport());
    expect(missingSlotReport.plugins[0]?.pendingStatus).toBeNull();
    expect(missingSlotReport.plugins[0]?.diskProblem).toContain("missing on disk");
    await expect(
      loadedManager.uninstallPreflight({ engineId: "kimi-cli", expectedMarketId: pkg.marketId }),
    ).rejects.toMatchObject({ status: 409, code: "ENGINE_PLUGIN_SLOT_CORRUPT" });
    await expect(
      loadedManager.uninstall({ engineId: "kimi-cli", expectedMarketId: pkg.marketId }),
    ).rejects.toMatchObject({ status: 409, code: "ENGINE_PLUGIN_SLOT_CORRUPT" });
    await expect(
      loadedManager.uninstall({ engineId: "kimi-cli" }),
    ).rejects.toMatchObject({ status: 409, code: "ENGINE_PLUGIN_SLOT_CORRUPT" });
    expect(existsSync(slotPath)).toBe(false);
  });

  it("preserves versions/ without global orphan pruning when slots/ directory is absent", async () => {
    const root = await makeTempDir();
    const builtIns = [stubBuiltIn("pi", "PI", true)];
    const restoredEntry = path.join(root, "engine-plugins/versions/recovered-engine/rev-1", ENGINE_PLUGIN_ENTRY_PATH);
    await mkdir(path.dirname(restoredEntry), { recursive: true });
    await writeFile(restoredEntry, "export default () => ({});\n");

    const discovered = await discoverHarnessesWithPlugins({ plugins: builtIns, root, arch: "arm64" });
    expect(discovered.registry.ids()).toEqual(["pi"]);
    expect(existsSync(restoredEntry)).toBe(true);
  });

  it("enforces ENGINE_PLUGIN_ADAPTER_JSON_MAX_BYTES only on payload/adapter.json and accepts >1 MiB ontoplato-market.json", async () => {
    const work = await makeTempDir();
    // Valid JSON exceeding 1 MiB using harmless whitespace padding.
    const baseDecl = JSON.stringify({
      apiVersion: HARNESS_PLUGIN_API_VERSION,
      engineId: "oversized-json",
      displayName: "Oversized JSON",
    });
    const oversizedAdapterJson = `${" ".repeat(ENGINE_PLUGIN_ADAPTER_JSON_MAX_BYTES + 16)}${baseDecl}`;
    const pkg = buildEnginePluginZip({
      engineId: "oversized-json",
      extraFiles: [{ path: ENGINE_PLUGIN_DECLARATION_PATH, content: oversizedAdapterJson }],
    });
    const zipPath = path.join(work, "oversized-adapter.zip");
    await writeFile(zipPath, pkg.zip);
    await expect(inspectEnginePluginZip(zipPath)).rejects.toMatchObject({
      status: 400,
      code: "INVALID_ENGINE_PLUGIN_PACKAGE",
    });

    // A valid ontoplato-market.json larger than 1 MiB (bounded by the 768 MiB extracted cap) must be accepted cleanly.
    const largeManifestTitle = `Engine ${"x".repeat(ENGINE_PLUGIN_ADAPTER_JSON_MAX_BYTES + 32)}`;
    const largeManifestPkg = buildEnginePluginZip({
      engineId: "large-manifest",
      title: largeManifestTitle,
    });
    const largeManifestZip = path.join(work, "large-manifest.zip");
    await writeFile(largeManifestZip, largeManifestPkg.zip);
    const inspected = await inspectEnginePluginZip(largeManifestZip);
    expect(inspected.manifest.id).toBe(largeManifestPkg.marketId);
    expect(inspected.manifest.title.length).toBeGreaterThan(ENGINE_PLUGIN_ADAPTER_JSON_MAX_BYTES);
  });

  it("enforces compressed package size (512 MiB) and extracted total size (768 MiB) independently", async () => {
    expect(ENGINE_PLUGIN_MAX_PACKAGE_BYTES).toBe(512 * 1024 * 1024);
    expect(ENGINE_PLUGIN_MAX_EXTRACTED_BYTES).toBe(768 * 1024 * 1024);

    const work = await makeTempDir();
    // Highly compressible 64 KiB payload compresses to a few KiB so compressed size < maxPackageBytes < extracted size <= maxExtractedBytes.
    const pkg = buildEnginePluginZip({
      engineId: "dual-limit-engine",
      extraFiles: [{ path: "payload/bin/engine-bin", content: Buffer.alloc(64 * 1024, 0x41), mode: 0o100755 }],
    });
    const zipPath = path.join(work, "dual-limit.zip");
    await writeFile(zipPath, pkg.zip);
    const compressedBytes = pkg.zip.byteLength;
    expect(compressedBytes).toBeLessThan(8 * 1024);

    // Succeeds when compressed <= maxPackageBytes (16 KiB) and extracted (~65 KiB) > maxPackageBytes but <= maxExtractedBytes (128 KiB).
    const inspected = await inspectEnginePluginZip(zipPath, 16 * 1024, 128 * 1024);
    expect(inspected.totalExpandedBytes).toBeGreaterThan(64 * 1024);

    const extractedDir = path.join(work, "extracted");
    const extracted = await extractEnginePluginZip(zipPath, extractedDir, 16 * 1024, 128 * 1024);
    expect(extracted.totalExpandedBytes).toBe(inspected.totalExpandedBytes);

    // Fails with 413 when extracted bytes exceed maxExtractedBytes (even when compressed bytes fit inside maxPackageBytes).
    await expect(inspectEnginePluginZip(zipPath, 16 * 1024, 32 * 1024)).rejects.toMatchObject({
      status: 413,
      code: "ENGINE_PLUGIN_TOO_LARGE",
    });

    // Fails with 413 when compressed bytes exceed maxPackageBytes (even when extracted bytes fit inside maxExtractedBytes).
    await expect(inspectEnginePluginZip(zipPath, compressedBytes - 1, 128 * 1024)).rejects.toMatchObject({
      status: 413,
      code: "ENGINE_PLUGIN_TOO_LARGE",
    });

    // HTTP upload boundary enforces ENGINE_PLUGIN_MAX_PACKAGE_BYTES (512 MiB) via Content-Length.
    const fakeStore = { engineUsage: vi.fn(async () => ({ blockingRunCount: 0, historicalSessionCount: 0 })) } as unknown as RuntimeStore;
    const builtIns = [stubBuiltIn("pi", "PI", true)];
    const registry = new HarnessRegistry(builtIns, builtIns);
    const manager = new EnginePluginManager(work, fakeStore, registry, new Map(), "arm64");
    const fakeRuntime = {
      options: {
        root: work,
        hosts: [{ id: "workbench", token: "wb-token", providers: ["platform"], enginePlugins: true }],
      },
      enginePlugins: manager,
    } as unknown as AgentRuntime;
    const server = createServer(createRuntimeHttp(fakeRuntime));
    await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
    const port = (server.address() as AddressInfo).port;
    try {
      const response = await new Promise<{ status: number; body: string }>((resolve, reject) => {
        const req = httpRequest(
          {
            host: "127.0.0.1",
            port,
            method: "POST",
            path: `${RUNTIME_ENGINE_PLUGIN_PATHS.preflight}?operation=install`,
            headers: {
              authorization: "Bearer wb-token",
              "x-correlation-id": "test-corr",
              "content-type": "application/zip",
              "content-length": String(ENGINE_PLUGIN_MAX_PACKAGE_BYTES + 1),
            },
          },
          (res) => {
            const chunks: Buffer[] = [];
            res.on("data", (chunk: Buffer) => chunks.push(chunk));
            res.on("end", () => {
              req.destroy();
              resolve({ status: res.statusCode ?? 0, body: Buffer.concat(chunks).toString("utf8") });
            });
          },
        );
        req.on("error", reject);
        req.flushHeaders();
      });
      expect(response.status).toBe(413);
      expect(JSON.parse(response.body)).toMatchObject({
        error: { code: "ENGINE_PLUGIN_TOO_LARGE", message: expect.stringContaining("512 MiB") },
      });
    } finally {
      await new Promise<void>((resolve) => server.close(() => resolve()));
    }
  });

  it("allows external ontoplato:execution-engine-adapter:opencode to stage, load after restart, and join the catalog while rejecting built-in engine overrides", async () => {
    const root = await makeTempDir();
    const fakeStore = {
      engineUsage: vi.fn(async () => ({ blockingRunCount: 0, historicalSessionCount: 0 })),
    } as unknown as RuntimeStore;

    // Discover real compiled built-in adapters from packages/agent-runtime/src/adapters/.
    const compiledBuiltIns = await loadCompiledHarnesses();
    expect(compiledBuiltIns.map((plugin) => plugin.id)).toEqual(["pi", "claude-code", "codex", "dsh"]);
    const compiledPlugins = compiledBuiltIns.map((plugin) =>
      plugin.id === "pi" ? { ...plugin, installed: async () => true } : plugin,
    );

    // Boot #1: default assembly contains pi/codex/dsh/claude-code as built-ins, without opencode.
    const boot1 = await discoverHarnessesWithPlugins({ plugins: compiledPlugins, root, arch: "arm64" });
    expect(boot1.registry.builtInEngineIds()).toEqual(["claude-code", "codex", "dsh", "pi"]);
    expect(boot1.registry.ids()).not.toContain("opencode");
    const manager1 = new EnginePluginManager(root, fakeStore, boot1.registry, boot1.startupSnapshots, "arm64");

    // Built-in engines (pi, codex, dsh, claude-code) remain protected from external overrides.
    for (const builtInId of ["pi", "codex", "dsh", "claude-code"] as const) {
      const collidingPkg = buildEnginePluginZip({
        engineId: builtInId,
        marketId: `ontoplato:execution-engine-adapter:${builtInId}`,
        version: "1.0.0",
        title: `Colliding ${builtInId}`,
        displayName: builtInId,
        architectures: ["amd64", "arm64"],
      });
      const collidingZip = path.join(root, `collide-${builtInId}.zip`);
      await writeFile(collidingZip, collidingPkg.zip);

      const collidingPreflight = await manager1.preflight(collidingZip, { operation: "install" });
      expect(collidingPreflight.issues.map((issue) => issue.code)).toContain("ENGINE_PLUGIN_BUILTIN_CONFLICT");
      await expect(manager1.stage(collidingZip, { operation: "install" })).rejects.toMatchObject({
        status: 422,
        code: "ENGINE_PLUGIN_BUILTIN_CONFLICT",
      });
    }

    // External official OpenCode market package passes preflight and stages cleanly onto disk.
    const opencodePkg = buildEnginePluginZip({
      engineId: "opencode",
      marketId: "ontoplato:execution-engine-adapter:opencode",
      version: "2.5.1",
      title: "OpenCode Execution Engine Adapter",
      displayName: "OpenCode",
      architectures: ["amd64", "arm64"],
    });
    const opencodeZip = path.join(root, "opencode-2.5.1.zip");
    await writeFile(opencodeZip, opencodePkg.zip);

    const preflight = await manager1.preflight(opencodeZip, { operation: "install" });
    expect(preflight.issues).toEqual([]);
    expect(preflight.engineId).toBe("opencode");
    expect(preflight.marketId).toBe("ontoplato:execution-engine-adapter:opencode");

    const staged = await manager1.stage(opencodeZip, { operation: "install" });
    expect(staged.engineId).toBe("opencode");
    expect(staged.marketId).toBe("ontoplato:execution-engine-adapter:opencode");
    expect(staged.pendingStatus).toBe("pending_enable");
    expect(staged.restartRequired).toBe(true);
    expect(staged.slot.active).toBeNull();
    expect(staged.slot.next).toBeTruthy();
    expect(existsSync(path.join(root, "engine-plugins/slots/opencode.json"))).toBe(true);
    expect(
      existsSync(path.join(root, "engine-plugins/versions/opencode", staged.slot.next!, ENGINE_PLUGIN_ENTRY_PATH)),
    ).toBe(true);

    // Boot #2 (simulated restart): opencode is promoted, loaded, mounted, and visible in the catalog.
    const boot2 = await discoverHarnessesWithPlugins({ plugins: compiledPlugins, root, arch: "arm64" });
    expect(boot2.registry.builtInEngineIds()).toEqual(["claude-code", "codex", "dsh", "pi"]);
    expect(boot2.registry.ids()).toContain("opencode");
    expect(boot2.registry.catalog().engines).toContainEqual({ id: "opencode", displayName: "OpenCode" });
    expect(boot2.registry.sandboxMount("opencode")?.sandboxDir).toBe(ENGINE_PLUGIN_SANDBOX_DIR);
    expect(boot2.startupSnapshots.get("opencode")).toMatchObject({
      engineId: "opencode",
      displayName: "OpenCode",
      runtimeStatus: "loaded",
      loadedMarketId: "ontoplato:execution-engine-adapter:opencode",
      loadedVersion: "2.5.1",
    });

    const manager2 = new EnginePluginManager(root, fakeStore, boot2.registry, boot2.startupSnapshots, "arm64");
    const report = enginePluginRuntimeReportSchema.parse(await manager2.runtimeReport());
    expect(report.builtInEngines).toEqual(["claude-code", "codex", "dsh", "pi"]);
    expect(report.plugins).toEqual([
      expect.objectContaining({
        engineId: "opencode",
        displayName: "OpenCode",
        runtimeStatus: "loaded",
        loadedMarketId: "ontoplato:execution-engine-adapter:opencode",
        loadedVersion: "2.5.1",
        pendingStatus: "active",
        diskPresent: true,
        restartRequired: false,
      }),
    ]);
  });
});
