import { randomUUID } from "node:crypto";
import {
  chmod,
  lstat,
  mkdir,
  readdir,
  readFile,
  realpath,
  rename,
  rm,
  writeFile,
} from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";
import {
  ENGINE_PLUGIN_DECLARATION_PATH,
  ENGINE_PLUGIN_ENTRY_PATH,
  ENGINE_PLUGIN_SANDBOX_DIR,
  enginePluginSlotSchema,
  executionEngineAdapterDeclarationSchema,
  executionEngineIdSchema,
  resolveRuntimeArchitecture,
  type EnginePluginIssue,
  type EnginePluginPreflightResult,
  type EnginePluginRuntimeReport,
  type EnginePluginRuntimeStatus,
  type EnginePluginSlot,
  type EnginePluginStageResult,
  type EnginePluginTransferQuery,
  type EnginePluginUninstallPreflightRequest,
  type EnginePluginUninstallPreflightResult,
  type EnginePluginUninstallRequest,
  type EnginePluginUninstallResult,
  type ExecutionEngineAdapterDeclaration,
} from "@ontomato/contracts/execution-engine-plugins";
import {
  MARKET_MANIFEST_NAME,
  type MarketArchitecture,
  type MarketPluginPendingStatus,
} from "@ontomato/contracts/market";
import {
  HARNESS_PLUGIN_API_VERSION,
  NativeSessionMissing,
  NativeSessionRebuildRequired,
  sortToolDeclarations,
  toolSurfaceSignature,
  type ExternalHarnessPluginFactory,
  type HarnessPlugin,
} from "../adapters/contract";
import type { HarnessRegistry, HarnessSandboxMount } from "../adapters/registry";
import { RuntimeError, safeMessage } from "../errors";
import { runtimeLogger } from "../logging";
import type { RuntimeStore } from "../store";
import {
  enginePluginManifestSchema,
  extractEnginePluginZip,
  inspectEnginePluginZip,
  type EnginePluginManifest,
  type VerifiedEnginePluginPackage,
} from "./zip";

export interface EngineStartupSnapshot {
  readonly engineId: string;
  readonly displayName?: string;
  readonly runtimeStatus: "loaded" | "failed";
  readonly loadedMarketId?: string;
  readonly loadedVersion?: string;
  readonly loadedChecksum?: string;
  readonly declaredApiVersion?: string;
  readonly architectures?: MarketArchitecture[];
  readonly activeRevisionId?: string;
  readonly failureReason?: string;
}

export interface LoadExternalHarnessesOptions {
  readonly root: string;
  readonly builtInIds: ReadonlySet<string>;
  readonly arch?: string;
}

export interface LoadedExternalHarnesses {
  readonly loadedPlugins: HarnessPlugin[];
  readonly externalMounts: Map<string, HarnessSandboxMount>;
  readonly startupSnapshots: Map<string, EngineStartupSnapshot>;
}

const pluginsRoot = (root: string) => path.join(root, "engine-plugins");
const slotsDir = (root: string) => path.join(pluginsRoot(root), "slots");
const versionsDir = (root: string) => path.join(pluginsRoot(root), "versions");
const tmpDir = (root: string) => path.join(pluginsRoot(root), ".tmp");
const slotFilePath = (root: string, engineId: string) => path.join(slotsDir(root), `${engineId}.json`);
const versionDirPath = (root: string, engineId: string, revisionId: string) =>
  path.join(versionsDir(root), engineId, revisionId);

function isEnoent(error: unknown): boolean {
  return (error as { code?: string } | null)?.code === "ENOENT";
}

async function assertRegularDirectory(dir: string, label: string): Promise<void> {
  const info = await lstat(dir);
  if (info.isSymbolicLink() || !info.isDirectory()) {
    throw new Error(`${label} must be a non-symlink directory: ${dir}`);
  }
}

async function assertRegularFile(file: string, label: string): Promise<void> {
  const info = await lstat(file);
  if (info.isSymbolicLink() || !info.isFile()) {
    throw new Error(`${label} must be a non-symlink regular file: ${file}`);
  }
}

async function assertInsideVersionsDir(root: string, targetPath: string): Promise<void> {
  const baseReal = await realpath(versionsDir(root));
  const targetReal = await realpath(targetPath);
  if (targetReal !== baseReal && !targetReal.startsWith(`${baseReal}${path.sep}`)) {
    throw new Error(`Engine plugin path escapes versions directory: ${targetPath}`);
  }
}

async function ensureWorkerReadableTree(dir: string): Promise<void> {
  await assertRegularDirectory(dir, "Engine payload directory");
  await chmod(dir, 0o755);
  for (const entry of await readdir(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isSymbolicLink()) {
      throw new Error(`Symbolic link is not allowed inside engine plugin payload: ${full}`);
    }
    if (entry.isDirectory()) {
      await ensureWorkerReadableTree(full);
    } else if (entry.isFile()) {
      const info = await lstat(full);
      await chmod(full, (info.mode & 0o111) !== 0 ? 0o755 : 0o644);
    } else {
      throw new Error(`Unsupported file type inside engine plugin payload: ${full}`);
    }
  }
}

async function ensureTraversalParents(root: string, engineId: string, revisionId: string): Promise<void> {
  for (const dir of [
    pluginsRoot(root),
    versionsDir(root),
    path.join(versionsDir(root), engineId),
    versionDirPath(root, engineId, revisionId),
  ]) {
    await chmod(dir, 0o711);
  }
}

async function writeSlotAtomically(root: string, slot: EnginePluginSlot): Promise<void> {
  await mkdir(slotsDir(root), { recursive: true, mode: 0o700 });
  await mkdir(tmpDir(root), { recursive: true, mode: 0o700 });
  const tempFile = path.join(tmpDir(root), `slot-${slot.engineId}-${randomUUID()}.json`);
  try {
    await writeFile(tempFile, `${JSON.stringify(slot, null, 2)}\n`, { flag: "wx", mode: 0o644 });
    await rename(tempFile, slotFilePath(root, slot.engineId));
  } catch (error) {
    await rm(tempFile, { force: true }).catch(() => {});
    throw error;
  }
}

type SlotReadResult =
  | { readonly status: "missing" }
  | { readonly status: "ok"; readonly slot: EnginePluginSlot }
  | { readonly status: "corrupt"; readonly reason: string };

type SlotsDirectoryScan =
  | { readonly status: "absent" }
  | { readonly status: "ok"; readonly entries: Map<string, SlotReadResult> }
  | { readonly status: "error"; readonly reason: string };

async function readSlot(root: string, engineId: string): Promise<SlotReadResult> {
  const file = slotFilePath(root, engineId);
  try {
    await assertRegularFile(file, "Engine plugin slot file");
    const parsed = enginePluginSlotSchema.parse(JSON.parse(await readFile(file, "utf8")));
    if (parsed.engineId !== engineId) {
      return { status: "corrupt", reason: `Slot file engineId "${parsed.engineId}" does not match "${engineId}"` };
    }
    return { status: "ok", slot: parsed };
  } catch (error) {
    if (isEnoent(error)) return { status: "missing" };
    return { status: "corrupt", reason: safeMessage(error) };
  }
}

async function scanSlotsDirectory(root: string): Promise<SlotsDirectoryScan> {
  try {
    await assertRegularDirectory(pluginsRoot(root), "Engine plugins directory");
  } catch (error) {
    if (isEnoent(error)) return { status: "absent" };
    return { status: "error", reason: safeMessage(error) };
  }
  try {
    await assertRegularDirectory(slotsDir(root), "Engine plugin slots directory");
  } catch (error) {
    if (isEnoent(error)) return { status: "absent" };
    return { status: "error", reason: safeMessage(error) };
  }
  let dirEntries;
  try {
    dirEntries = await readdir(slotsDir(root), { withFileTypes: true });
  } catch (error) {
    return { status: "error", reason: safeMessage(error) };
  }
  const results = new Map<string, SlotReadResult>();
  const files = dirEntries
    .filter((entry) => entry.name.endsWith(".json"))
    .map((entry) => entry.name)
    .sort((left, right) => left.localeCompare(right));
  for (const name of files) {
    const engineId = name.slice(0, -".json".length);
    if (!executionEngineIdSchema.safeParse(engineId).success) continue;
    results.set(engineId, await readSlot(root, engineId));
  }
  return { status: "ok", entries: results };
}

/**
 * Single source of truth for an on-disk version directory: reads strictly from `<versionDir>/ontoplato-market.json`
 * and `<versionDir>/payload/adapter.json`, never from a slot file copy.
 */
async function readVersionManifestStrict(
  root: string,
  engineId: string,
  revisionId: string,
): Promise<EnginePluginManifest> {
  const versionDir = versionDirPath(root, engineId, revisionId);
  const manifestPath = path.join(versionDir, MARKET_MANIFEST_NAME);
  await assertRegularFile(manifestPath, MARKET_MANIFEST_NAME);
  const manifest = enginePluginManifestSchema.parse(JSON.parse(await readFile(manifestPath, "utf8")));
  if (manifest.provides.length !== 1 || manifest.provides[0] !== engineId) {
    throw new Error(
      `On-disk ${MARKET_MANIFEST_NAME} provides [${manifest.provides.join(", ")}] does not match engineId "${engineId}"`,
    );
  }
  return manifest;
}

async function readVersionDeclarationStrict(
  root: string,
  engineId: string,
  revisionId: string,
): Promise<ExecutionEngineAdapterDeclaration> {
  const versionDir = versionDirPath(root, engineId, revisionId);
  const declarationPath = path.join(versionDir, ENGINE_PLUGIN_DECLARATION_PATH);
  await assertRegularFile(declarationPath, ENGINE_PLUGIN_DECLARATION_PATH);
  const declaration = executionEngineAdapterDeclarationSchema.parse(
    JSON.parse(await readFile(declarationPath, "utf8")),
  );
  if (declaration.engineId !== engineId) {
    throw new Error(`Adapter declaration engineId "${declaration.engineId}" does not match slot "${engineId}"`);
  }
  return declaration;
}

function validateLoadedHarnessPlugin(candidate: unknown, expectedEngineId: string): HarnessPlugin {
  if (!candidate || typeof candidate !== "object") {
    throw new Error("Engine plugin factory did not return an object");
  }
  const plugin = candidate as Record<string, unknown>;
  if (plugin.id !== expectedEngineId) {
    throw new Error(`Engine plugin returned id "${String(plugin.id)}", expected "${expectedEngineId}"`);
  }
  if (typeof plugin.displayName !== "string" || plugin.displayName.trim().length === 0) {
    throw new Error("Engine plugin must provide a non-empty displayName");
  }
  if (typeof plugin.installed !== "function") {
    throw new Error("Engine plugin must provide an installed() method");
  }
  if (typeof plugin.importsHistory !== "boolean") {
    throw new Error("Engine plugin must declare boolean importsHistory");
  }
  if (!Array.isArray(plugin.nativeTools) || !plugin.nativeTools.every((item) => typeof item === "string")) {
    throw new Error("Engine plugin must declare string[] nativeTools");
  }
  if (plugin.skillCatalogDirectory !== undefined && typeof plugin.skillCatalogDirectory !== "function") {
    throw new Error("Engine plugin skillCatalogDirectory must be a function when provided");
  }
  if (typeof plugin.describeTool !== "function") {
    throw new Error("Engine plugin must provide a describeTool() method");
  }
  if (typeof plugin.open !== "function") {
    throw new Error("Engine plugin must provide an open() method");
  }
  return candidate as HarnessPlugin;
}

async function pruneEngineRevisions(root: string, engineId: string, keepRevisions: ReadonlySet<string>): Promise<void> {
  const engineDir = path.join(versionsDir(root), engineId);
  let entries;
  try {
    entries = await readdir(engineDir, { withFileTypes: true });
  } catch (error) {
    if (isEnoent(error)) return;
    throw error;
  }
  for (const entry of entries) {
    if (!keepRevisions.has(entry.name)) {
      await rm(path.join(engineDir, entry.name), { recursive: true, force: true });
    }
  }
}

async function pruneOrphanVersionDirectories(
  root: string,
  validSlots: ReadonlyMap<string, EnginePluginSlot | null>,
): Promise<void> {
  let entries;
  try {
    entries = await readdir(versionsDir(root), { withFileTypes: true });
  } catch (error) {
    if (isEnoent(error)) return;
    throw error;
  }
  for (const entry of entries) {
    const engineDir = path.join(versionsDir(root), entry.name);
    if (!validSlots.has(entry.name)) {
      await rm(engineDir, { recursive: true, force: true });
      continue;
    }
    const slot = validSlots.get(entry.name);
    if (!slot) continue;
    const keep = new Set<string>();
    if (slot.active) keep.add(slot.active);
    if (slot.next) keep.add(slot.next);
    await pruneEngineRevisions(root, entry.name, keep);
  }
}

/**
 * Promote staged engine plugins, remove pending-removal plugins, validate and load active external adapters,
 * and reclaim orphan version directories. Each slot is isolated so one broken plugin never blocks startup.
 */
export async function loadExternalHarnesses({
  root,
  builtInIds,
  arch = process.arch,
}: LoadExternalHarnessesOptions): Promise<LoadedExternalHarnesses> {
  const loadedPlugins: HarnessPlugin[] = [];
  const externalMounts = new Map<string, HarnessSandboxMount>();
  const startupSnapshots = new Map<string, EngineStartupSnapshot>();
  const runtimeArch = resolveRuntimeArchitecture(arch);

  const scan = await scanSlotsDirectory(root);
  if (scan.status === "error") {
    runtimeLogger.error(
      `Failed to enumerate engine plugin slots directory: ${scan.reason}; preserving versions directory without orphan cleanup`,
    );
    return { loadedPlugins, externalMounts, startupSnapshots };
  }
  if (scan.status === "absent") {
    // Only run global orphan pruning when slots/ exists and was read (`status === "ok"`); preserve versions/ on partial restores.
    await rm(tmpDir(root), { recursive: true, force: true }).catch(() => {});
    return { loadedPlugins, externalMounts, startupSnapshots };
  }

  await rm(tmpDir(root), { recursive: true, force: true }).catch(() => {});

  const slotEntries = scan.entries;
  const validSlots = new Map<string, EnginePluginSlot | null>();

  for (const [engineId, slotRead] of slotEntries) {
    let displayName: string | undefined;
    let loadedMarketId: string | undefined;
    let loadedVersion: string | undefined;
    let loadedChecksum: string | undefined;
    let declaredApiVersion: string | undefined;
    let architectures: MarketArchitecture[] | undefined;
    let activeRevisionId: string | undefined;

    try {
      if (slotRead.status !== "ok") {
        validSlots.set(engineId, null);
        throw new Error(slotRead.status === "corrupt" ? slotRead.reason : "Slot file disappeared during startup");
      }
      let slot = slotRead.slot;

      if (slot.pendingRemove) {
        await rm(slotFilePath(root, engineId), { force: true });
        await rm(path.join(versionsDir(root), engineId), { recursive: true, force: true });
        continue;
      }

      validSlots.set(engineId, slot);

      if (builtInIds.has(engineId)) {
        const refRevision = slot.next ?? slot.active;
        if (refRevision) {
          const refDisk = await readDiskVersionMetadata(root, engineId, refRevision);
          displayName = refDisk.displayName;
        }
        throw new Error(`External execution engine "${engineId}" conflicts with a built-in execution engine`);
      }

      if (slot.next) {
        const promoted: EnginePluginSlot = {
          engineId: slot.engineId,
          active: slot.next,
          next: null,
          pendingRemove: false,
        };
        await writeSlotAtomically(root, promoted);
        slot = promoted;
        validSlots.set(engineId, slot);
        await pruneEngineRevisions(root, engineId, new Set([slot.active!])).catch(() => {});
      }

      const active = slot.active;
      if (!active) {
        throw new Error(`Slot "${engineId}" has no active version`);
      }
      activeRevisionId = active;

      const versionDir = versionDirPath(root, engineId, active);
      const payloadDir = path.join(versionDir, "payload");
      await assertRegularDirectory(pluginsRoot(root), "Engine plugins directory");
      await assertRegularDirectory(versionsDir(root), "Engine versions directory");
      await assertRegularDirectory(path.join(versionsDir(root), engineId), "Engine directory");
      await assertRegularDirectory(versionDir, "Engine version directory");
      await assertRegularDirectory(payloadDir, "Engine payload directory");
      await assertInsideVersionsDir(root, payloadDir);

      // Both on-disk `ontoplato-market.json` and `payload/adapter.json` are mandatory single sources of truth.
      const manifest = await readVersionManifestStrict(root, engineId, active);
      loadedMarketId = manifest.id;
      loadedVersion = manifest.version;
      loadedChecksum = manifest.checksum;

      const declaration = await readVersionDeclarationStrict(root, engineId, active);
      displayName = declaration.displayName;
      declaredApiVersion = String(declaration.apiVersion);
      architectures = declaration.architectures;

      if (declaration.apiVersion !== HARNESS_PLUGIN_API_VERSION) {
        throw new Error(
          `Incompatible execution engine SPI apiVersion ${declaration.apiVersion} (expected ${HARNESS_PLUGIN_API_VERSION})`,
        );
      }
      if (declaration.architectures && (!runtimeArch || !declaration.architectures.includes(runtimeArch))) {
        throw new Error(
          `Incompatible runtime architecture ${runtimeArch ?? arch} (plugin supports ${declaration.architectures.join(", ")})`,
        );
      }

      const entryPath = path.join(versionDir, ENGINE_PLUGIN_ENTRY_PATH);
      await assertRegularFile(entryPath, ENGINE_PLUGIN_ENTRY_PATH);
      await ensureTraversalParents(root, engineId, active);
      await ensureWorkerReadableTree(payloadDir);

      const mod = (await import(pathToFileURL(entryPath).href)) as { default?: unknown };
      if (typeof mod.default !== "function") {
        throw new Error(`${ENGINE_PLUGIN_ENTRY_PATH} must default-export a plugin factory function`);
      }
      const plugin = validateLoadedHarnessPlugin(
        await (mod.default as ExternalHarnessPluginFactory)({
          apiVersion: HARNESS_PLUGIN_API_VERSION,
          hostDir: payloadDir,
          sandboxDir: ENGINE_PLUGIN_SANDBOX_DIR,
          errors: { NativeSessionMissing, NativeSessionRebuildRequired },
          helpers: { sortToolDeclarations, toolSurfaceSignature },
        }),
        engineId,
      );
      const installedResult: unknown = await plugin.installed();
      if (installedResult !== true) {
        throw new Error(
          `Execution engine "${engineId}" installed() check must return boolean true (received ${typeof installedResult})`,
        );
      }

      loadedPlugins.push(plugin);
      externalMounts.set(engineId, { hostDir: payloadDir, sandboxDir: ENGINE_PLUGIN_SANDBOX_DIR });
      startupSnapshots.set(engineId, {
        engineId,
        displayName: plugin.displayName,
        runtimeStatus: "loaded",
        loadedMarketId,
        loadedVersion,
        loadedChecksum,
        declaredApiVersion,
        ...(architectures ? { architectures } : {}),
        activeRevisionId,
      });
    } catch (error) {
      const reason = safeMessage(error);
      runtimeLogger.warn(`External execution engine plugin "${engineId}" failed to load: ${reason}`);
      startupSnapshots.set(engineId, {
        engineId,
        ...(displayName ? { displayName } : {}),
        runtimeStatus: "failed",
        ...(declaredApiVersion ? { declaredApiVersion } : {}),
        ...(architectures ? { architectures } : {}),
        ...(activeRevisionId ? { activeRevisionId } : {}),
        failureReason: reason,
      });
    }
  }

  await pruneOrphanVersionDirectories(root, validSlots).catch((error) => {
    runtimeLogger.warn(`Failed to prune orphan engine plugin directories: ${safeMessage(error)}`);
  });

  return { loadedPlugins, externalMounts, startupSnapshots };
}

interface DiskVersionMetadata {
  readonly diskPresent: boolean;
  readonly diskMarketId?: string;
  readonly diskVersion?: string;
  readonly diskPlatformRange?: string;
  readonly diskSourceLevel?: "public" | "private";
  readonly diskChecksum?: string;
  readonly diskTitle?: string;
  readonly diskDeclaredApiVersion?: string;
  readonly diskArchitectures?: MarketArchitecture[];
  readonly displayName?: string;
  readonly diskProblem?: string;
}

async function readDiskVersionMetadata(
  root: string,
  engineId: string,
  revisionId: string | null,
): Promise<DiskVersionMetadata> {
  if (!revisionId) return { diskPresent: false };
  const versionDir = versionDirPath(root, engineId, revisionId);
  const payloadDir = path.join(versionDir, "payload");
  try {
    await assertRegularDirectory(versionDir, "Engine version directory");
    await assertRegularDirectory(payloadDir, "Engine payload directory");
    await assertInsideVersionsDir(root, payloadDir);
  } catch (error) {
    return { diskPresent: false, diskProblem: safeMessage(error) };
  }

  const problems: string[] = [];
  let diskMarketId: string | undefined;
  let diskVersion: string | undefined;
  let diskPlatformRange: string | undefined;
  let diskSourceLevel: "public" | "private" | undefined;
  let diskChecksum: string | undefined;
  let diskTitle: string | undefined;
  try {
    const manifest = await readVersionManifestStrict(root, engineId, revisionId);
    diskMarketId = manifest.id;
    diskVersion = manifest.version;
    diskPlatformRange = manifest.platformRange;
    diskSourceLevel = manifest.sourceLevel;
    diskChecksum = manifest.checksum;
    diskTitle = manifest.title;
  } catch (error) {
    problems.push(`Invalid or missing ${MARKET_MANIFEST_NAME}: ${safeMessage(error)}`);
  }

  let diskDeclaredApiVersion: string | undefined;
  let diskArchitectures: MarketArchitecture[] | undefined;
  let displayName: string | undefined;
  try {
    const declaration = await readVersionDeclarationStrict(root, engineId, revisionId);
    diskDeclaredApiVersion = String(declaration.apiVersion);
    diskArchitectures = declaration.architectures;
    displayName = declaration.displayName;
  } catch (error) {
    problems.push(`Invalid or missing ${ENGINE_PLUGIN_DECLARATION_PATH}: ${safeMessage(error)}`);
  }

  return {
    diskPresent: true,
    ...(diskMarketId ? { diskMarketId } : {}),
    ...(diskVersion ? { diskVersion } : {}),
    ...(diskPlatformRange ? { diskPlatformRange } : {}),
    ...(diskSourceLevel ? { diskSourceLevel } : {}),
    ...(diskChecksum ? { diskChecksum } : {}),
    ...(diskTitle ? { diskTitle } : {}),
    ...(diskDeclaredApiVersion ? { diskDeclaredApiVersion } : {}),
    ...(diskArchitectures ? { diskArchitectures } : {}),
    ...(displayName ? { displayName } : {}),
    ...(problems.length > 0 ? { diskProblem: problems.join("; ") } : {}),
  };
}

function issueHttpStatus(issues: readonly EnginePluginIssue[]): number {
  const conflictCodes = new Set([
    "ENGINE_PLUGIN_SLOT_CONFLICT",
    "ENGINE_PLUGIN_PENDING_REMOVE",
    "ENGINE_PLUGIN_ALREADY_INSTALLED",
    "ENGINE_PLUGIN_NOT_INSTALLED",
    "ENGINE_PLUGIN_ENGINE_ID_CHANGED",
    "ENGINE_PLUGIN_MARKET_ID_MISMATCH",
    "ENGINE_PLUGIN_VERSION_MISMATCH",
    "ENGINE_PLUGIN_CHECKSUM_MISMATCH",
    "ENGINE_PLUGIN_ENGINE_ID_MISMATCH",
    "ENGINE_PLUGIN_SLOT_CORRUPT",
  ]);
  return issues.some((issue) => conflictCodes.has(issue.code)) ? 409 : 422;
}

export class EnginePluginManager {
  private readonly builtInIds: ReadonlySet<string>;
  private readonly locks = new Map<string, Promise<unknown>>();

  constructor(
    private readonly root: string,
    private readonly store: RuntimeStore,
    private readonly registry: HarnessRegistry,
    private readonly startupSnapshots: ReadonlyMap<string, EngineStartupSnapshot> = new Map(),
    private readonly arch: string = process.arch,
  ) {
    this.builtInIds = new Set(registry.builtInEngineIds());
  }

  private async withEngineLock<T>(engineId: string, fn: () => Promise<T>): Promise<T> {
    const previous = this.locks.get(engineId) ?? Promise.resolve();
    const next = previous.catch(() => {}).then(fn);
    this.locks.set(engineId, next);
    try {
      return await next;
    } finally {
      if (this.locks.get(engineId) === next) this.locks.delete(engineId);
    }
  }

  private async requireSlotsMap(): Promise<Map<string, SlotReadResult>> {
    const scan = await scanSlotsDirectory(this.root);
    if (scan.status === "error") {
      throw new RuntimeError(
        500,
        "ENGINE_PLUGINS_STORAGE_ERROR",
        `Cannot read engine plugin slots directory: ${scan.reason}`,
      );
    }
    return scan.status === "ok" ? scan.entries : new Map();
  }

  async runtimeReport(): Promise<EnginePluginRuntimeReport> {
    const diskSlots = await this.requireSlotsMap();
    const engineIds = [...new Set([...this.startupSnapshots.keys(), ...diskSlots.keys()])].sort((left, right) =>
      left.localeCompare(right),
    );

    const plugins: EnginePluginRuntimeStatus[] = [];
    for (const engineId of engineIds) {
      const snapshot = this.startupSnapshots.get(engineId);
      const slotRead = diskSlots.get(engineId);
      const slot = slotRead?.status === "ok" ? slotRead.slot : null;

      if (!slotRead && snapshot && snapshot.runtimeStatus !== "loaded") {
        continue;
      }

      const diskRevisionId = slot && !slot.pendingRemove ? (slot.next ?? slot.active) : null;
      const disk = await readDiskVersionMetadata(this.root, engineId, diskRevisionId);

      let diskProblem: string | undefined = disk.diskProblem;
      if (slotRead?.status === "corrupt") {
        diskProblem = slotRead.reason;
      } else if (!slotRead && snapshot?.runtimeStatus === "loaded") {
        diskProblem = `Engine plugin slot file for "${engineId}" is missing on disk`;
      } else if (slot && !slot.pendingRemove && !diskRevisionId) {
        diskProblem = `Slot "${engineId}" has neither an active nor a staged revision`;
      }

      let pendingStatus: MarketPluginPendingStatus | null;
      let restartRequired: boolean;
      if (snapshot?.runtimeStatus === "loaded") {
        if (slot?.pendingRemove) {
          pendingStatus = "pending_remove";
          restartRequired = true;
        } else if (!slot || !disk.diskPresent || diskProblem) {
          // Never fold a corrupt slot or missing/corrupt on-disk metadata into normal pending_remove.
          pendingStatus = null;
          restartRequired = false;
        } else if (
          slot.next !== null ||
          (slot.active !== null && snapshot.activeRevisionId !== undefined && slot.active !== snapshot.activeRevisionId)
        ) {
          pendingStatus = "pending_replace";
          restartRequired = true;
        } else {
          pendingStatus = "active";
          restartRequired = false;
        }
      } else if (snapshot?.runtimeStatus === "failed") {
        if (!slot || slot.pendingRemove || !disk.diskPresent) {
          pendingStatus = null;
          restartRequired = false;
        } else if (slot.next !== null) {
          pendingStatus = "pending_replace";
          restartRequired = true;
        } else {
          pendingStatus = "active";
          restartRequired = false;
        }
      } else {
        if (!slot || slot.pendingRemove || !disk.diskPresent || diskProblem) {
          pendingStatus = null;
          restartRequired = false;
        } else {
          pendingStatus = "pending_enable";
          restartRequired = true;
        }
      }

      const displayName = snapshot?.displayName ?? disk.displayName;
      const isLoaded = snapshot?.runtimeStatus === "loaded";
      plugins.push({
        kind: "execution-engine-adapter",
        engineId,
        ...(displayName ? { displayName } : {}),
        runtimeStatus: snapshot?.runtimeStatus ?? "not_found",
        ...(isLoaded && snapshot.loadedMarketId ? { loadedMarketId: snapshot.loadedMarketId } : {}),
        ...(isLoaded && snapshot.loadedVersion ? { loadedVersion: snapshot.loadedVersion } : {}),
        ...(isLoaded && snapshot.loadedChecksum ? { loadedChecksum: snapshot.loadedChecksum } : {}),
        ...(snapshot?.declaredApiVersion ? { declaredApiVersion: snapshot.declaredApiVersion } : {}),
        expectedApiVersion: HARNESS_PLUGIN_API_VERSION,
        ...(snapshot?.architectures ? { architectures: snapshot.architectures } : {}),
        ...(snapshot?.failureReason ? { failureReason: snapshot.failureReason } : {}),
        pendingStatus,
        diskPresent: disk.diskPresent,
        ...(disk.diskMarketId ? { diskMarketId: disk.diskMarketId } : {}),
        ...(disk.diskVersion ? { diskVersion: disk.diskVersion } : {}),
        ...(disk.diskPlatformRange ? { diskPlatformRange: disk.diskPlatformRange } : {}),
        ...(disk.diskSourceLevel ? { diskSourceLevel: disk.diskSourceLevel } : {}),
        ...(disk.diskChecksum ? { diskChecksum: disk.diskChecksum } : {}),
        ...(disk.diskTitle ? { diskTitle: disk.diskTitle } : {}),
        ...(disk.diskDeclaredApiVersion ? { diskDeclaredApiVersion: disk.diskDeclaredApiVersion } : {}),
        ...(disk.diskArchitectures ? { diskArchitectures: disk.diskArchitectures } : {}),
        ...(diskProblem ? { diskProblem } : {}),
        restartRequired,
        restartService: "agent-runtime",
      });
    }

    return {
      expectedApiVersion: HARNESS_PLUGIN_API_VERSION,
      runtimeArchitecture: resolveRuntimeArchitecture(this.arch),
      builtInEngines: this.registry.builtInEngineIds(),
      plugins,
    };
  }

  private async evaluatePreflight(
    verified: VerifiedEnginePluginPackage,
    query: EnginePluginTransferQuery,
  ): Promise<EnginePluginPreflightResult> {
    const { manifest, declaration } = verified;
    const { engineId } = declaration;
    const runtimeArch = resolveRuntimeArchitecture(this.arch);
    const issues: EnginePluginIssue[] = [];
    const impacts: EnginePluginIssue[] = [];

    if (declaration.apiVersion !== HARNESS_PLUGIN_API_VERSION) {
      issues.push({
        code: "ENGINE_PLUGIN_API_VERSION_INCOMPATIBLE",
        message: `Execution engine plugin declares SPI apiVersion ${declaration.apiVersion}, but this runtime expects ${HARNESS_PLUGIN_API_VERSION}`,
        params: {
          engineId,
          declaredApiVersion: String(declaration.apiVersion),
          expectedApiVersion: String(HARNESS_PLUGIN_API_VERSION),
        },
      });
    }

    if (declaration.architectures && (!runtimeArch || !declaration.architectures.includes(runtimeArch))) {
      issues.push({
        code: "ENGINE_PLUGIN_ARCHITECTURE_INCOMPATIBLE",
        message: `Execution engine plugin supports architectures [${declaration.architectures.join(", ")}], which does not match runtime architecture ${runtimeArch ?? this.arch}`,
        params: {
          engineId,
          runtimeArchitecture: runtimeArch ?? this.arch,
          supportedArchitectures: declaration.architectures.join(","),
        },
      });
    }

    if (this.builtInIds.has(engineId)) {
      issues.push({
        code: "ENGINE_PLUGIN_BUILTIN_CONFLICT",
        message: `Execution engine id "${engineId}" is reserved by a built-in execution engine`,
        params: { engineId },
      });
    }

    if (query.expectedMarketId && query.expectedMarketId !== manifest.id) {
      issues.push({
        code: "ENGINE_PLUGIN_MARKET_ID_MISMATCH",
        message: `Package market id "${manifest.id}" does not match expected "${query.expectedMarketId}"`,
        params: { engineId, marketId: manifest.id, expectedMarketId: query.expectedMarketId },
      });
    }
    if (query.expectedVersion && query.expectedVersion !== manifest.version) {
      issues.push({
        code: "ENGINE_PLUGIN_VERSION_MISMATCH",
        message: `Package version "${manifest.version}" does not match expected "${query.expectedVersion}"`,
        params: { engineId, version: manifest.version, expectedVersion: query.expectedVersion },
      });
    }
    if (query.expectedChecksum && query.expectedChecksum !== manifest.checksum) {
      issues.push({
        code: "ENGINE_PLUGIN_CHECKSUM_MISMATCH",
        message: `Package checksum "${manifest.checksum}" does not match expected "${query.expectedChecksum}"`,
        params: { engineId },
      });
    }
    if (query.expectedEngineId && query.expectedEngineId !== engineId) {
      issues.push({
        code: "ENGINE_PLUGIN_ENGINE_ID_MISMATCH",
        message: `Package engine id "${engineId}" does not match expected "${query.expectedEngineId}"`,
        params: { engineId, expectedEngineId: query.expectedEngineId },
      });
    }

    const allSlots = await this.requireSlotsMap();
    const existingRead = allSlots.get(engineId);
    if (existingRead?.status === "corrupt") {
      issues.push({
        code: "ENGINE_PLUGIN_SLOT_CORRUPT",
        message: `Existing slot for execution engine "${engineId}" is corrupt: ${existingRead.reason}`,
        params: { engineId },
      });
    } else if (existingRead?.status === "ok") {
      const existingSlot = existingRead.slot;
      if (existingSlot.pendingRemove) {
        issues.push({
          code: "ENGINE_PLUGIN_PENDING_REMOVE",
          message: `Execution engine "${engineId}" is pending removal; restart agent-runtime to finish removal before installing again`,
          resolution: "Restart agent-runtime and retry after the removal completes.",
          params: { engineId },
        });
      } else {
        const ownerRevision = existingSlot.next ?? existingSlot.active;
        const ownerMeta = await readDiskVersionMetadata(this.root, engineId, ownerRevision);
        if (!ownerMeta.diskPresent || !ownerMeta.diskMarketId) {
          issues.push({
            code: "ENGINE_PLUGIN_SLOT_CORRUPT",
            message: `Existing slot for execution engine "${engineId}" is missing a valid on-disk ${MARKET_MANIFEST_NAME}`,
            params: { engineId },
          });
        } else if (ownerMeta.diskMarketId !== manifest.id) {
          issues.push({
            code: "ENGINE_PLUGIN_SLOT_CONFLICT",
            message: `Execution engine "${engineId}" is already occupied by market package ${ownerMeta.diskMarketId}`,
            params: { engineId, existingMarketId: ownerMeta.diskMarketId, marketId: manifest.id },
          });
        } else if (query.operation === "install") {
          issues.push({
            code: "ENGINE_PLUGIN_ALREADY_INSTALLED",
            message: `Execution engine "${engineId}" is already installed; use upgrade to replace it`,
            params: { engineId, existingMarketId: ownerMeta.diskMarketId },
          });
        }
      }
    } else if (query.operation === "upgrade") {
      issues.push({
        code: "ENGINE_PLUGIN_NOT_INSTALLED",
        message: `Execution engine "${engineId}" is not installed and cannot be upgraded`,
        params: { engineId },
      });
    }

    for (const [otherEngineId, otherRead] of allSlots) {
      if (otherEngineId === engineId || otherRead.status !== "ok") continue;
      const otherSlot = otherRead.slot;
      if (otherSlot.pendingRemove) continue;
      const otherMeta = await readDiskVersionMetadata(this.root, otherEngineId, otherSlot.next ?? otherSlot.active);
      if (otherMeta.diskMarketId === manifest.id) {
        issues.push({
          code: "ENGINE_PLUGIN_ENGINE_ID_CHANGED",
          message: `Market package ${manifest.id} is already bound to execution engine "${otherEngineId}" and cannot switch to "${engineId}"`,
          params: { engineId, existingEngineId: otherEngineId, marketId: manifest.id },
        });
      }
    }

    impacts.push({
      code: "ENGINE_PLUGIN_RESTART_REQUIRED",
      message:
        query.operation === "upgrade"
          ? `Restart agent-runtime to activate execution engine "${engineId}" (${manifest.version}). Running sessions keep the previously loaded version until restart.`
          : `Restart agent-runtime to enable execution engine "${engineId}" (${manifest.version}).`,
      params: { engineId, version: manifest.version, restartService: "agent-runtime" },
    });

    return {
      engineId,
      displayName: declaration.displayName,
      marketId: manifest.id,
      version: manifest.version,
      platformRange: manifest.platformRange,
      sourceLevel: manifest.sourceLevel,
      checksum: manifest.checksum,
      title: manifest.title,
      declaredApiVersion: declaration.apiVersion,
      expectedApiVersion: HARNESS_PLUGIN_API_VERSION,
      ...(declaration.architectures ? { architectures: declaration.architectures } : {}),
      runtimeArchitecture: runtimeArch,
      issues,
      impacts,
    };
  }

  async preflight(zipPath: string, query: EnginePluginTransferQuery): Promise<EnginePluginPreflightResult> {
    const verified = await inspectEnginePluginZip(zipPath);
    return this.withEngineLock(verified.declaration.engineId, () => this.evaluatePreflight(verified, query));
  }

  async stage(zipPath: string, query: EnginePluginTransferQuery): Promise<EnginePluginStageResult> {
    await mkdir(tmpDir(this.root), { recursive: true, mode: 0o700 });
    const stagedTempDir = path.join(tmpDir(this.root), `stage-${randomUUID()}`);
    let targetDir: string | undefined;
    let committed = false;
    try {
      const verified = await extractEnginePluginZip(zipPath, stagedTempDir);
      const { manifest, declaration } = verified;
      const { engineId } = declaration;

      return await this.withEngineLock(engineId, async () => {
        const check = await this.evaluatePreflight(verified, query);
        if (check.issues.length > 0) {
          throw new RuntimeError(
            issueHttpStatus(check.issues),
            check.issues[0]!.code,
            check.issues[0]!.message,
            { issues: check.issues },
          );
        }

        const existingRead = await readSlot(this.root, engineId);
        const existingSlot = existingRead.status === "ok" ? existingRead.slot : null;
        const revisionId = `${Date.now()}-${randomUUID().slice(0, 8)}`;
        const destination = versionDirPath(this.root, engineId, revisionId);

        await mkdir(path.dirname(destination), { recursive: true, mode: 0o711 });
        await rename(stagedTempDir, destination);
        targetDir = destination;

        await ensureTraversalParents(this.root, engineId, revisionId);
        await ensureWorkerReadableTree(path.join(destination, "payload"));

        const nextSlot: EnginePluginSlot = {
          engineId,
          active: existingSlot?.active ?? null,
          next: revisionId,
          pendingRemove: false,
        };
        await writeSlotAtomically(this.root, nextSlot);
        committed = true;

        const supersededNext = existingSlot?.next;
        if (supersededNext && supersededNext !== existingSlot?.active) {
          await rm(versionDirPath(this.root, engineId, supersededNext), {
            recursive: true,
            force: true,
          }).catch(() => {});
        }

        const loadedAtStartup = this.startupSnapshots.get(engineId)?.runtimeStatus === "loaded";
        const pendingStatus: MarketPluginPendingStatus =
          loadedAtStartup || (existingSlot?.active !== null && existingSlot?.active !== undefined)
            ? "pending_replace"
            : "pending_enable";

        return {
          engineId,
          displayName: declaration.displayName,
          marketId: manifest.id,
          version: manifest.version,
          checksum: manifest.checksum,
          slot: nextSlot,
          pendingStatus,
          restartRequired: true,
          restartService: "agent-runtime",
        };
      });
    } finally {
      if (!committed) {
        await rm(targetDir ?? stagedTempDir, { recursive: true, force: true }).catch(() => {});
      }
    }
  }

  private async resolveUninstallTarget(
    engineId: string,
    expectedMarketId?: string,
  ): Promise<{ slot: EnginePluginSlot; snapshot: EngineStartupSnapshot | undefined }> {
    if (this.builtInIds.has(engineId)) {
      throw new RuntimeError(
        422,
        "ENGINE_PLUGIN_BUILTIN_PROTECTED",
        `Built-in execution engine "${engineId}" cannot be uninstalled`,
      );
    }
    const allSlots = await this.requireSlotsMap();
    const slotRead = allSlots.get(engineId) ?? { status: "missing" as const };
    const snapshot = this.startupSnapshots.get(engineId);
    if (slotRead.status === "corrupt") {
      throw new RuntimeError(
        409,
        "ENGINE_PLUGIN_SLOT_CORRUPT",
        `Execution engine slot "${engineId}" is corrupt: ${slotRead.reason}`,
      );
    }
    if (slotRead.status !== "ok") {
      if (snapshot?.runtimeStatus === "loaded") {
        throw new RuntimeError(
          409,
          "ENGINE_PLUGIN_SLOT_CORRUPT",
          `Execution engine slot "${engineId}" is missing on disk while the engine is still loaded`,
        );
      }
      throw new RuntimeError(404, "ENGINE_PLUGIN_NOT_FOUND", `External execution engine "${engineId}" is not installed`);
    }
    const slot = slotRead.slot;

    // Ownership comes strictly from the on-disk slot and `<versionDir>/ontoplato-market.json` (never from startup snapshots).
    const revisionId = slot.pendingRemove ? slot.active : (slot.next ?? slot.active);
    const diskMeta = revisionId ? await readDiskVersionMetadata(this.root, engineId, revisionId) : undefined;
    const currentMarketId = diskMeta?.diskMarketId;
    if (expectedMarketId && currentMarketId !== expectedMarketId) {
      throw new RuntimeError(
        409,
        "ENGINE_PLUGIN_MARKET_ID_MISMATCH",
        `Execution engine "${engineId}" belongs to ${currentMarketId ?? "unknown"}, not ${expectedMarketId}`,
      );
    }
    return { slot, snapshot };
  }

  async uninstallPreflight(
    request: EnginePluginUninstallPreflightRequest,
  ): Promise<EnginePluginUninstallPreflightResult> {
    return this.withEngineLock(request.engineId, async () => {
      const { snapshot } = await this.resolveUninstallTarget(request.engineId, request.expectedMarketId);
      const usage = await this.store.engineUsage(request.engineId);
      const issues: EnginePluginIssue[] = [];
      const impacts: EnginePluginIssue[] = [];

      if (usage.blockingRunCount > 0) {
        issues.push({
          code: "ENGINE_PLUGIN_IN_USE",
          message: `Execution engine "${request.engineId}" has ${usage.blockingRunCount} active or queued run(s)`,
          resolution: "Wait for active runs to finish or cancel them before uninstalling.",
          params: { engineId: request.engineId, blockingRunCount: String(usage.blockingRunCount) },
        });
      }

      if (usage.historicalSessionCount > 0) {
        impacts.push({
          code: "ENGINE_PLUGIN_HISTORICAL_SESSIONS",
          message: `${usage.historicalSessionCount} historical session(s) used execution engine "${request.engineId}"; history stays readable, but those sessions cannot start new runs after removal.`,
          params: { engineId: request.engineId, historicalSessionCount: String(usage.historicalSessionCount) },
        });
      }

      if (snapshot?.runtimeStatus === "loaded") {
        impacts.push({
          code: "ENGINE_PLUGIN_RESTART_REQUIRED",
          message: `Execution engine "${request.engineId}" will be hidden immediately and removed on the next agent-runtime restart.`,
          params: { engineId: request.engineId, restartService: "agent-runtime" },
        });
      } else {
        impacts.push({
          code: "ENGINE_PLUGIN_IMMEDIATE_REMOVE",
          message: `Staged execution engine "${request.engineId}" is not loaded in this process and will be removed immediately without restarting agent-runtime.`,
          params: { engineId: request.engineId },
        });
      }

      return {
        engineId: request.engineId,
        blockingRunCount: usage.blockingRunCount,
        historicalSessionCount: usage.historicalSessionCount,
        issues,
        impacts,
      };
    });
  }

  async uninstall(request: EnginePluginUninstallRequest): Promise<EnginePluginUninstallResult> {
    return this.withEngineLock(request.engineId, async () => {
      const { slot, snapshot } = await this.resolveUninstallTarget(request.engineId, request.expectedMarketId);
      const usage = await this.store.engineUsage(request.engineId);
      if (usage.blockingRunCount > 0) {
        const issue: EnginePluginIssue = {
          code: "ENGINE_PLUGIN_IN_USE",
          message: `Execution engine "${request.engineId}" has ${usage.blockingRunCount} active or queued run(s)`,
          resolution: "Wait for active runs to finish or cancel them before uninstalling.",
          params: { engineId: request.engineId, blockingRunCount: String(usage.blockingRunCount) },
        };
        throw new RuntimeError(409, issue.code, issue.message, { issues: [issue] });
      }

      if (snapshot?.runtimeStatus === "loaded") {
        const nextSlot: EnginePluginSlot = {
          engineId: request.engineId,
          active: slot.active,
          next: null,
          pendingRemove: true,
        };
        await writeSlotAtomically(this.root, nextSlot);
        if (slot.next && slot.next !== slot.active) {
          await rm(versionDirPath(this.root, request.engineId, slot.next), {
            recursive: true,
            force: true,
          }).catch(() => {});
        }
        this.registry.markPendingRemove(request.engineId);
        return {
          engineId: request.engineId,
          slot: nextSlot,
          pendingStatus: "pending_remove",
          restartRequired: true,
          restartService: "agent-runtime",
        };
      }

      await rm(slotFilePath(this.root, request.engineId), { force: true });
      await rm(path.join(versionsDir(this.root), request.engineId), { recursive: true, force: true });
      return {
        engineId: request.engineId,
        slot: null,
        pendingStatus: null,
        restartRequired: false,
        restartService: "agent-runtime",
      };
    });
  }
}
