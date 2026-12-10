import fs from "node:fs";
import path from "node:path";
import type {
  ProductStorageMigrateItem,
  ProductStorageSkippedDomainItem,
} from "@ontomato/contracts/java-product-storage";
import { extractAgentReferenceEdges } from "@ontomato/contracts/product-reference-edges";
import {
  DOMAIN_SKILL_MAX_PACKAGE_BYTES,
  domainSkillDefinitionSchema,
  type DomainSkillFile,
} from "@ontomato/contracts/skills";
import { runtimeSkillSelectionSchema } from "@ontomato/contracts/agent-runtime-skills";
import type { PoolClient } from "pg";
import { domainSkillsRoot, runtimeDataDir } from "../../content/layout";
import {
  extractSkillHeading,
  normalizeSkillPackagePath,
  ONTOPLATO_SKILL_CONFIG_FILE,
  parseOntoplatoConfig,
  parseSkillMarkdown,
  SkillIdSchema,
} from "../../core/skills/manifest";
import { parseSkillPackage } from "../../core/skills/package";
import { getPostgresPool, getSchemaName, qualifiedTable } from "../../infrastructure/postgres";
import { migrateStoredProducts } from "../../infrastructure/product-storage-client";
import { createLogger } from "../../logging/logger";
import { toErrorMessage } from "../../utils/errors";

export const AGENTS_AND_SKILLS_MIGRATION_VERSION = "20261211-migrate-agents-and-skills-to-java";
const AGENTS_AND_SKILLS_MIGRATION_NAME = "migrate assistant agents and domain skills to Java unified storage";
const AGENTS_AND_SKILLS_MIGRATION_LOCK_KEY = "data-agent:migrate-agents-and-skills-to-java";
const MIGRATION_BATCH_SIZE = 200;
const MIGRATION_BATCH_MAX_BYTES = 16 * 1024 * 1024;

const logger = createLogger("migrate-agents-and-skills-to-java");

export interface CorruptedAgentMigrationItem {
  domainId: string;
  kind: "AGENT";
  id: string;
  reason: string;
}

export interface UnreadableSkillMigrationItem {
  domainId: string;
  skillId: string;
  reason: string;
}

export interface AgentsAndSkillsMigrationSummary {
  skipped: boolean;
  total: number;
  countsByKind: Record<"AGENT" | "SKILL", number>;
  inserted: number;
  skippedExisting: number;
  skippedMissingDomains: ProductStorageSkippedDomainItem[];
  corruptedAgents: CorruptedAgentMigrationItem[];
  unreadableSkills: UnreadableSkillMigrationItem[];
  backupArchivePath: string | null;
}

interface LegacyAgentRow {
  id: string;
  domain_id: string;
  owner_id?: string | null;
  kind: unknown;
  name: unknown;
  description?: unknown;
  icon?: unknown;
  enabled?: unknown;
  system_prompt?: unknown;
  engine?: unknown;
  model_selection?: unknown;
  skills?: unknown;
  class_names?: unknown;
  enabled_mcp_service_ids?: unknown;
  delegation_targets?: unknown;
  sort_order?: unknown;
  application_id?: unknown;
  execution_user_id?: unknown;
  model_reference_migrated?: unknown;
  created_at?: Date | string | null;
  updated_at?: Date | string | null;
}

interface UnreadableSkillCandidate extends UnreadableSkillMigrationItem {
  sourcePath: string;
  archivePrefix: string;
}

function toIsoTimestamp(value: Date | string | null | undefined, fallbackIso: string): string {
  if (value instanceof Date) return value.toISOString();
  if (typeof value === "string" && value.trim().length > 0) {
    const parsed = new Date(value);
    if (!Number.isNaN(parsed.getTime())) return parsed.toISOString();
  }
  return fallbackIso;
}

function formatUtcCompactTimestamp(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getUTCFullYear()}${pad(date.getUTCMonth() + 1)}${pad(date.getUTCDate())}T${pad(date.getUTCHours())}${pad(date.getUTCMinutes())}${pad(date.getUTCSeconds())}Z`;
}

function normalizeNullableOwnerId(ownerId: string | null | undefined): string | null {
  if (typeof ownerId !== "string") return null;
  const trimmed = ownerId.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function validateLegacyAgentRow(row: LegacyAgentRow): string | undefined {
  if (typeof row.kind !== "string" || !row.kind.trim()) return "Missing or non-string agent kind.";
  if (typeof row.name !== "string") return "Non-string agent name.";
  if (row.enabled !== undefined && typeof row.enabled !== "boolean") return "Non-boolean enabled flag.";
  if (
    row.model_selection !== undefined
    && (row.model_selection === null || typeof row.model_selection !== "object" || Array.isArray(row.model_selection))
  ) {
    return "Invalid model_selection JSON object.";
  }
  if (row.skills !== undefined) {
    if (!Array.isArray(row.skills)) return "Stored skills is not an array.";
    for (const entry of row.skills) {
      if (!runtimeSkillSelectionSchema.safeParse(entry).success) {
        return "Stored skills contains an invalid skill reference.";
      }
    }
  }
  if (row.class_names !== undefined && !Array.isArray(row.class_names)) return "Stored class_names is not an array.";
  if (row.enabled_mcp_service_ids !== undefined && !Array.isArray(row.enabled_mcp_service_ids)) {
    return "Stored enabled_mcp_service_ids is not an array.";
  }
  return undefined;
}

function buildAgentMigrationItem(
  row: LegacyAgentRow,
  fallbackIso: string,
  corruptedAgents: CorruptedAgentMigrationItem[],
): ProductStorageMigrateItem {
  const reason = validateLegacyAgentRow(row);
  if (reason !== undefined) {
    const entry: CorruptedAgentMigrationItem = {
      domainId: row.domain_id,
      kind: "AGENT",
      id: String(row.id),
      reason,
    };
    corruptedAgents.push(entry);
    logger.warn("Preserving damaged assistant_agents record verbatim during migration to Java storage", entry);
  }

  const definition: Record<string, unknown> = {
    kind: row.kind,
    name: row.name,
    description: row.description ?? "",
    icon: row.icon ?? null,
    enabled: row.enabled ?? true,
    systemPrompt: row.system_prompt ?? null,
    engine: row.engine ?? "pi",
    modelSelection: row.model_selection ?? { modelId: null },
    skills: row.skills ?? [],
    classNames: row.class_names ?? [],
    enabledMcpServiceIds: row.enabled_mcp_service_ids ?? [],
    delegationTargets: row.delegation_targets ?? null,
    sortOrder: row.sort_order ?? 0,
    applicationId: row.application_id ?? "agents",
    executionUserId: row.execution_user_id ?? null,
    modelReferenceMigrated: row.model_reference_migrated ?? false,
  };

  return {
    domainId: row.domain_id,
    kind: "AGENT",
    id: String(row.id),
    ownerId: normalizeNullableOwnerId(row.owner_id),
    name: typeof row.name === "string" ? row.name : "",
    status: row.enabled === false ? "DISABLED" : "ACTIVE",
    revision: 1,
    definition,
    createdAt: toIsoTimestamp(row.created_at, fallbackIso),
    updatedAt: toIsoTimestamp(row.updated_at, fallbackIso),
    references: extractAgentReferenceEdges(definition),
  };
}

function readValidDomainSkillPackage(
  domainId: string,
  skillId: string,
  skillPath: string,
  fallbackIso: string,
): { ok: true; item: ProductStorageMigrateItem } | { ok: false; reason: string } {
  const rootStat = fs.lstatSync(skillPath);
  if (rootStat.isSymbolicLink()) return { ok: false, reason: "Skill directory is a symbolic link." };
  if (!rootStat.isDirectory()) return { ok: false, reason: "Skill entry is not a directory." };
  if (!SkillIdSchema.safeParse(skillId).success) {
    return { ok: false, reason: `Invalid skill identifier '${skillId}'.` };
  }

  const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
  const files: DomainSkillFile[] = [];
  let totalBytes = 0;

  const walk = (directory: string, prefix = ""): string | undefined => {
    const entries = fs.readdirSync(directory, { withFileTypes: true })
      .sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
    for (const entry of entries) {
      const relative = prefix + entry.name;
      const fullPath = path.join(directory, entry.name);
      const stat = fs.lstatSync(fullPath);
      if (stat.isSymbolicLink()) return `Contains symbolic link: ${relative}`;
      if (stat.isDirectory()) {
        const nestedError = walk(fullPath, `${relative}/`);
        if (nestedError) return nestedError;
        continue;
      }
      if (!stat.isFile()) return `Contains non-regular file: ${relative}`;
      const normalized = normalizeSkillPackagePath(relative);
      if (!normalized) return `Invalid relative file path: ${relative}`;
      let raw: Buffer;
      try {
        raw = fs.readFileSync(fullPath);
      } catch (error) {
        return `Cannot read file ${relative}: ${toErrorMessage(error)}`;
      }
      totalBytes += raw.byteLength;
      if (totalBytes > DOMAIN_SKILL_MAX_PACKAGE_BYTES) {
        return `Skill package exceeds maximum size of ${DOMAIN_SKILL_MAX_PACKAGE_BYTES} bytes`;
      }
      let content: string;
      try {
        content = decoder.decode(raw);
      } catch (error) {
        return `Non-UTF-8 file ${relative}: ${toErrorMessage(error)}`;
      }
      files.push({ path: normalized, content });
    }
    return undefined;
  };

  const walkError = walk(skillPath);
  if (walkError) return { ok: false, reason: walkError };

  files.sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));

  const validatedDef = domainSkillDefinitionSchema.safeParse({ files });
  if (!validatedDef.success) {
    return { ok: false, reason: validatedDef.error.issues[0]?.message ?? "Invalid domain skill definition." };
  }

  const skillMd = files.find(file => file.path === "SKILL.md")!;
  let parsedMd;
  try {
    parsedMd = parseSkillMarkdown(skillMd.content);
  } catch (error) {
    return { ok: false, reason: toErrorMessage(error) };
  }
  if (!parsedMd) return { ok: false, reason: "Missing standard SKILL.md frontmatter." };
  if (parsedMd.manifest.name !== skillId) {
    return { ok: false, reason: `SKILL.md name '${parsedMd.manifest.name}' does not match directory '${skillId}'.` };
  }

  const configFile = files.find(file => file.path === ONTOPLATO_SKILL_CONFIG_FILE);
  if (configFile) {
    try {
      const config = parseOntoplatoConfig(configFile.content);
      if (config.selectionScope === "system-only") {
        return { ok: false, reason: "Domain skill packages cannot declare selectionScope: system-only." };
      }
    } catch (error) {
      return { ok: false, reason: toErrorMessage(error) };
    }
  }

  try {
    parseSkillPackage(files, { namespace: { kind: "domain", domainId }, name: skillId });
  } catch (error) {
    return { ok: false, reason: toErrorMessage(error) };
  }

  const displayTitle = extractSkillHeading(parsedMd.content);
  const timestamp = toIsoTimestamp(rootStat.mtime, fallbackIso);
  return {
    ok: true,
    item: {
      domainId,
      kind: "SKILL",
      id: skillId,
      ownerId: null,
      name: displayTitle ?? skillId,
      status: "ACTIVE",
      revision: 1,
      definition: { files: validatedDef.data.files },
      createdAt: timestamp,
      updatedAt: timestamp,
      references: [],
    },
  };
}

// --- Pure-Node POSIX ustar + PAX tar archive writer (no external tar binary) ---

function writeOctalField(header: Buffer, offset: number, length: number, value: number): void {
  const digits = Math.max(0, Math.floor(value)).toString(8).padStart(length - 1, "0");
  header.write(digits.slice(-(length - 1)), offset, length - 1, "ascii");
  header[offset + length - 1] = 0;
}

function needsPaxHeader(value: string, maxBytes: number): boolean {
  const bytes = Buffer.from(value, "utf8");
  if (bytes.length > maxBytes) return true;
  for (const byte of bytes) {
    if (byte >= 0x80) return true;
  }
  return false;
}

function asciiFallback(value: string, maxBytes: number): string {
  const cleaned = value.replace(/[^\x20-\x7e]/g, "_");
  return cleaned.length <= maxBytes ? cleaned : cleaned.slice(0, maxBytes);
}

function buildPaxRecord(key: string, value: string): Buffer {
  const body = ` ${key}=${value}\n`;
  const bodyBytes = Buffer.byteLength(body, "utf8");
  let total = bodyBytes + String(bodyBytes).length;
  while (String(total).length + bodyBytes !== total) {
    total = String(total).length + bodyBytes;
  }
  return Buffer.from(`${total}${body}`, "utf8");
}

function buildUstarHeader(entry: {
  name: string;
  mode: number;
  size: number;
  mtimeSeconds: number;
  typeflag: "0" | "2" | "5" | "x";
  linkname?: string;
}): Buffer {
  const header = Buffer.alloc(512, 0);
  header.write(asciiFallback(entry.name, 100), 0, 100, "ascii");
  writeOctalField(header, 100, 8, entry.mode & 0o7777);
  writeOctalField(header, 108, 8, 0);
  writeOctalField(header, 116, 8, 0);
  writeOctalField(header, 124, 12, entry.size <= 0o77777777777 ? entry.size : 0);
  writeOctalField(header, 136, 12, entry.mtimeSeconds);
  header.fill(0x20, 148, 156);
  header.write(entry.typeflag, 156, 1, "ascii");
  if (entry.linkname) {
    header.write(asciiFallback(entry.linkname, 100), 157, 100, "ascii");
  }
  header.write("ustar\0", 257, 6, "ascii");
  header.write("00", 263, 2, "ascii");

  let checksum = 0;
  for (let i = 0; i < 512; i++) checksum += header[i]!;
  const chksumText = checksum.toString(8).padStart(6, "0");
  header.write(chksumText, 148, 6, "ascii");
  header[154] = 0;
  header[155] = 0x20;
  return header;
}

function writePaddedBuffer(fd: number, payload: Buffer): void {
  if (payload.length === 0) return;
  fs.writeSync(fd, payload);
  const remainder = payload.length % 512;
  if (remainder !== 0) {
    fs.writeSync(fd, Buffer.alloc(512 - remainder, 0));
  }
}

function writeTarEntry(
  fd: number,
  entry: {
    name: string;
    mode: number;
    size: number;
    mtimeSeconds: number;
    typeflag: "0" | "2" | "5";
    linkname?: string;
    content?: Buffer;
  },
): void {
  const paxRecords: Buffer[] = [];
  if (needsPaxHeader(entry.name, 100)) paxRecords.push(buildPaxRecord("path", entry.name));
  if (entry.linkname && needsPaxHeader(entry.linkname, 100)) paxRecords.push(buildPaxRecord("linkpath", entry.linkname));
  if (entry.size > 0o77777777777) paxRecords.push(buildPaxRecord("size", String(entry.size)));

  if (paxRecords.length > 0) {
    const paxPayload = Buffer.concat(paxRecords);
    const paxHeader = buildUstarHeader({
      name: `PaxHeaders/${asciiFallback(path.basename(entry.name), 80)}`,
      mode: 0o644,
      size: paxPayload.length,
      mtimeSeconds: entry.mtimeSeconds,
      typeflag: "x",
    });
    fs.writeSync(fd, paxHeader);
    writePaddedBuffer(fd, paxPayload);
  }

  const header = buildUstarHeader(entry);
  fs.writeSync(fd, header);
  if (entry.typeflag === "0" && entry.content) {
    writePaddedBuffer(fd, entry.content);
  }
}

function archivePathIntoTar(fd: number, sourcePath: string, archiveName: string): void {
  const stat = fs.lstatSync(sourcePath);
  const mtimeSeconds = Math.floor(stat.mtimeMs / 1000);
  if (stat.isSymbolicLink()) {
    writeTarEntry(fd, {
      name: archiveName,
      mode: stat.mode & 0o7777 || 0o777,
      size: 0,
      mtimeSeconds,
      typeflag: "2",
      linkname: fs.readlinkSync(sourcePath),
    });
    return;
  }
  if (stat.isDirectory()) {
    const dirName = archiveName.endsWith("/") ? archiveName : `${archiveName}/`;
    writeTarEntry(fd, {
      name: dirName,
      mode: stat.mode & 0o7777 || 0o755,
      size: 0,
      mtimeSeconds,
      typeflag: "5",
    });
    const children = fs.readdirSync(sourcePath).sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
    for (const child of children) {
      archivePathIntoTar(fd, path.join(sourcePath, child), `${dirName}${child}`);
    }
    return;
  }
  if (stat.isFile()) {
    const content = fs.readFileSync(sourcePath);
    writeTarEntry(fd, {
      name: archiveName,
      mode: stat.mode & 0o7777 || 0o644,
      size: content.length,
      mtimeSeconds,
      typeflag: "0",
      content,
    });
  }
}

function writeBackupTarArchive(archivePath: string, candidates: readonly UnreadableSkillCandidate[]): void {
  fs.mkdirSync(path.dirname(archivePath), { recursive: true });
  const fd = fs.openSync(archivePath, "w");
  try {
    for (const candidate of candidates) {
      archivePathIntoTar(fd, candidate.sourcePath, candidate.archivePrefix);
    }
    // Standard POSIX tar end-of-archive marker: two 512-byte zero blocks.
    fs.writeSync(fd, Buffer.alloc(1024, 0));
  } finally {
    fs.closeSync(fd);
  }
}

function estimateItemBytes(item: ProductStorageMigrateItem): number {
  return Buffer.byteLength(JSON.stringify(item), "utf8");
}

function buildMigrationBatches(items: readonly ProductStorageMigrateItem[]): ProductStorageMigrateItem[][] {
  const batches: ProductStorageMigrateItem[][] = [];
  let current: ProductStorageMigrateItem[] = [];
  let currentBytes = 0;
  for (const item of items) {
    const itemBytes = estimateItemBytes(item);
    if (
      current.length > 0
      && (current.length >= MIGRATION_BATCH_SIZE || currentBytes + itemBytes > MIGRATION_BATCH_MAX_BYTES)
    ) {
      batches.push(current);
      current = [];
      currentBytes = 0;
    }
    current.push(item);
    currentBytes += itemBytes;
  }
  if (current.length > 0) batches.push(current);
  return batches;
}

async function isMigrationApplied(client: Pick<PoolClient, "query">): Promise<boolean> {
  const result = await client.query(
    `SELECT 1 FROM ${qualifiedTable("schema_migrations")} WHERE version = $1 LIMIT 1`,
    [AGENTS_AND_SKILLS_MIGRATION_VERSION],
  );
  return (result.rowCount ?? result.rows.length) > 0;
}

async function assistantAgentsTableExists(client: Pick<PoolClient, "query">): Promise<boolean> {
  const { rows } = await client.query<{ table_name: string }>(
    `SELECT table_name FROM information_schema.tables
     WHERE table_schema = $1 AND table_name = 'assistant_agents'`,
    [getSchemaName()],
  );
  return rows.length > 0;
}

export interface MigrateAgentsAndSkillsDependencies {
  connect(): Promise<Pick<PoolClient, "query" | "release">>;
  migrateBatch(items: ProductStorageMigrateItem[]): ReturnType<typeof migrateStoredProducts>;
  domainSkillsDir?: string;
  backupsDir?: string;
  now?: () => Date;
}

const defaultDependencies: MigrateAgentsAndSkillsDependencies = {
  connect: () => getPostgresPool().connect(),
  migrateBatch: items => migrateStoredProducts({ items }),
};

/**
 * One-time startup migration moving legacy `assistant_agents` rows and disk `domain-skills/` packages
 * into Java unified storage, backing up unreadable/invalid skill packages to a POSIX tar archive,
 * dropping `assistant_agents` with a `schema_migrations` marker in one transaction, and removing `domain-skills/`.
 */
export async function migrateAgentsAndSkillsToJavaStorage(
  deps: MigrateAgentsAndSkillsDependencies = defaultDependencies,
): Promise<AgentsAndSkillsMigrationSummary> {
  const client = await deps.connect();
  const countsByKind: AgentsAndSkillsMigrationSummary["countsByKind"] = { AGENT: 0, SKILL: 0 };
  const corruptedAgents: CorruptedAgentMigrationItem[] = [];
  const unreadableCandidates: UnreadableSkillCandidate[] = [];
  const skippedMissingDomains: ProductStorageSkippedDomainItem[] = [];
  let inserted = 0;
  let skippedExisting = 0;
  let backupArchivePath: string | null = null;

  await client.query("SELECT pg_advisory_lock(hashtext($1::text))", [AGENTS_AND_SKILLS_MIGRATION_LOCK_KEY]);
  try {
    if (await isMigrationApplied(client)) {
      logger.debug("Agents and domain skills migration to Java storage already applied; skipping", {
        version: AGENTS_AND_SKILLS_MIGRATION_VERSION,
      });
      return {
        skipped: true,
        total: 0,
        countsByKind,
        inserted: 0,
        skippedExisting: 0,
        skippedMissingDomains,
        corruptedAgents,
        unreadableSkills: [],
        backupArchivePath: null,
      };
    }

    const now = (deps.now ?? (() => new Date()))();
    const nowIso = now.toISOString();
    const items: ProductStorageMigrateItem[] = [];

    if (await assistantAgentsTableExists(client)) {
      const { rows } = await client.query<LegacyAgentRow>(
        `SELECT * FROM ${qualifiedTable("assistant_agents")} ORDER BY domain_id, sort_order, id`,
      );
      for (const row of rows) {
        items.push(buildAgentMigrationItem(row, nowIso, corruptedAgents));
        countsByKind.AGENT += 1;
      }
    }

    const skillsDir = deps.domainSkillsDir ?? domainSkillsRoot();
    const skillsDirStat = fs.lstatSync(skillsDir, { throwIfNoEntry: false });
    const domainSkillsExisted = Boolean(skillsDirStat?.isDirectory());

    if (domainSkillsExisted) {
      const domainEntries = fs.readdirSync(skillsDir, { withFileTypes: true })
        .sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
      for (const domainEntry of domainEntries) {
        if (domainEntry.name.startsWith(".")) continue;
        const domainDir = path.join(skillsDir, domainEntry.name);
        if (!fs.lstatSync(domainDir).isDirectory()) continue;
        let domainId: string;
        try {
          domainId = decodeURIComponent(domainEntry.name);
        } catch {
          domainId = domainEntry.name;
        }
        const skillEntries = fs.readdirSync(domainDir, { withFileTypes: true })
          .sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
        for (const skillEntry of skillEntries) {
          if (skillEntry.name.startsWith(".")) continue;
          const skillId = skillEntry.name;
          const skillPath = path.join(domainDir, skillEntry.name);
          const result = readValidDomainSkillPackage(domainId, skillId, skillPath, nowIso);
          if (result.ok) {
            items.push(result.item);
            countsByKind.SKILL += 1;
          } else {
            unreadableCandidates.push({
              domainId,
              skillId,
              reason: result.reason,
              sourcePath: skillPath,
              archivePrefix: `${domainEntry.name}/${skillEntry.name}`,
            });
          }
        }
      }
    }

    if (unreadableCandidates.length > 0) {
      const backupsDir = deps.backupsDir ?? runtimeDataDir("backups");
      backupArchivePath = path.join(backupsDir, `domain-skills-${formatUtcCompactTimestamp(now)}.tar`);
      writeBackupTarArchive(backupArchivePath, unreadableCandidates);
    }

    for (const batch of buildMigrationBatches(items)) {
      const response = await deps.migrateBatch(batch);
      inserted += response.inserted;
      skippedExisting += response.skippedExisting;
      skippedMissingDomains.push(...response.skippedMissingDomains);
    }

    await client.query("BEGIN");
    try {
      await client.query(`DROP TABLE IF EXISTS ${qualifiedTable("assistant_agents")}`);
      await client.query(
        `INSERT INTO ${qualifiedTable("schema_migrations")} (version, name, applied_at)
         VALUES ($1, $2, NOW()) ON CONFLICT (version) DO NOTHING`,
        [AGENTS_AND_SKILLS_MIGRATION_VERSION, AGENTS_AND_SKILLS_MIGRATION_NAME],
      );
      await client.query("COMMIT");
    } catch (error) {
      await client.query("ROLLBACK");
      throw error;
    }

    if (domainSkillsExisted) {
      fs.rmSync(skillsDir, { recursive: true, force: true });
    }

    const unreadableSkills: UnreadableSkillMigrationItem[] = unreadableCandidates.map(
      ({ domainId, skillId, reason }) => ({ domainId, skillId, reason }),
    );
    const summary: AgentsAndSkillsMigrationSummary = {
      skipped: false,
      total: items.length,
      countsByKind,
      inserted,
      skippedExisting,
      skippedMissingDomains,
      corruptedAgents,
      unreadableSkills,
      backupArchivePath,
    };

    const logPayload = {
      version: AGENTS_AND_SKILLS_MIGRATION_VERSION,
      total: summary.total,
      countsByKind: summary.countsByKind,
      inserted: summary.inserted,
      skippedExisting: summary.skippedExisting,
      skippedMissingDomainsCount: summary.skippedMissingDomains.length,
      skippedMissingDomains: summary.skippedMissingDomains,
      corruptedAgentsCount: summary.corruptedAgents.length,
      corruptedAgents: summary.corruptedAgents,
      unreadableSkillsCount: summary.unreadableSkills.length,
      unreadableSkills: summary.unreadableSkills,
      backupArchivePath: summary.backupArchivePath,
    };
    if (summary.corruptedAgents.length > 0 || summary.unreadableSkills.length > 0) {
      logger.warn(
        "Migrated assistant agents and domain skills to Java unified storage with warnings",
        logPayload,
      );
    } else {
      logger.info("Migrated assistant agents and domain skills to Java unified storage", logPayload);
    }
    return summary;
  } finally {
    await client.query("SELECT pg_advisory_unlock(hashtext($1::text))", [AGENTS_AND_SKILLS_MIGRATION_LOCK_KEY]).catch(() => {});
    client.release();
  }
}
