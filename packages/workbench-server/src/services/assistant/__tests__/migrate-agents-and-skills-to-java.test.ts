import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PoolClient } from "pg";
import type { ProductStorageMigrateItem } from "@ontomato/contracts/java-product-storage";
import { DOMAIN_SKILL_MAX_PACKAGE_BYTES } from "@ontomato/contracts/skills";

const loggerMocks = vi.hoisted(() => ({
  info: vi.fn(),
  warn: vi.fn(),
  debug: vi.fn(),
  error: vi.fn(),
}));

vi.mock("../../../logging/logger", () => ({
  createLogger: () => loggerMocks,
}));
vi.mock("../../../infrastructure/postgres", () => ({
  getPostgresPool: () => { throw new Error("Pool should be injected via deps"); },
  getSchemaName: () => "public",
  qualifiedTable: (name: string) => `"public"."${name}"`,
}));

import {
  AGENTS_AND_SKILLS_MIGRATION_VERSION,
  migrateAgentsAndSkillsToJavaStorage,
} from "../migrate-agents-and-skills-to-java";

interface ParsedTarEntry {
  name: string;
  typeflag: string;
  linkname: string;
  content: Buffer;
}

/** Minimal POSIX ustar + PAX reader to verify the pure-Node backup archive format without external binaries. */
function parsePosixTar(archivePath: string): ParsedTarEntry[] {
  const buf = fs.readFileSync(archivePath);
  const entries: ParsedTarEntry[] = [];
  let offset = 0;
  let pendingPax: Record<string, string> = {};

  while (offset + 512 <= buf.length) {
    const header = buf.subarray(offset, offset + 512);
    if (header.every(byte => byte === 0)) break;

    // Verify ustar magic and header checksum.
    expect(header.subarray(257, 263).toString("ascii")).toBe("ustar\0");
    const storedChecksum = Number.parseInt(header.subarray(148, 156).toString("ascii").replace(/\0.*/, "").trim(), 8);
    let computedChecksum = 0;
    for (let i = 0; i < 512; i++) {
      computedChecksum += i >= 148 && i < 156 ? 0x20 : header[i]!;
    }
    expect(computedChecksum).toBe(storedChecksum);

    const rawName = header.subarray(0, 100).toString("ascii").replace(/\0.*$/, "");
    const rawLinkname = header.subarray(157, 257).toString("ascii").replace(/\0.*$/, "");
    const typeflag = header.subarray(156, 157).toString("ascii");
    const rawSize = Number.parseInt(header.subarray(124, 136).toString("ascii").replace(/\0.*$/, "").trim() || "0", 8);
    const size = pendingPax.size ? Number(pendingPax.size) : rawSize;
    offset += 512;

    const content = buf.subarray(offset, offset + size);
    const paddedSize = Math.ceil(size / 512) * 512;
    offset += paddedSize;

    if (typeflag === "x") {
      const paxText = content.toString("utf8");
      for (const line of paxText.split("\n")) {
        if (!line) continue;
        const space = line.indexOf(" ");
        const eq = line.indexOf("=", space + 1);
        if (space !== -1 && eq !== -1) {
          pendingPax[line.slice(space + 1, eq)] = line.slice(eq + 1);
        }
      }
      continue;
    }

    entries.push({
      name: pendingPax.path ?? rawName,
      typeflag,
      linkname: pendingPax.linkpath ?? rawLinkname,
      content: Buffer.from(content),
    });
    pendingPax = {};
  }

  return entries;
}

function createFakePgClient(options: {
  applied?: boolean;
  hasAgentsTable?: boolean;
  agentRows?: Record<string, unknown>[];
}) {
  const queries: { sql: string; params?: unknown[] }[] = [];
  let applied = options.applied ?? false;
  let tableDropped = false;
  const released = vi.fn();

  const client = {
    query: vi.fn(async (sql: string, params?: unknown[]) => {
      queries.push({ sql, params });
      if (sql.includes("FROM \"public\".\"schema_migrations\" WHERE version = $1")) {
        return { rows: applied ? [{ "?column?": 1 }] : [], rowCount: applied ? 1 : 0 };
      }
      if (sql.includes("FROM information_schema.tables")) {
        const exists = (options.hasAgentsTable ?? true) && !tableDropped;
        return { rows: exists ? [{ table_name: "assistant_agents" }] : [], rowCount: exists ? 1 : 0 };
      }
      if (sql.includes("SELECT * FROM \"public\".\"assistant_agents\"")) {
        return { rows: options.agentRows ?? [], rowCount: (options.agentRows ?? []).length };
      }
      if (sql.includes("DROP TABLE IF EXISTS \"public\".\"assistant_agents\"")) {
        tableDropped = true;
        return { rows: [], rowCount: 0 };
      }
      if (sql.includes("INSERT INTO \"public\".\"schema_migrations\"")) {
        applied = true;
        return { rows: [], rowCount: 1 };
      }
      return { rows: [], rowCount: 0 };
    }),
    release: released,
  };

  return {
    client: client as unknown as Pick<PoolClient, "query" | "release">,
    queries,
    isApplied: () => applied,
    isTableDropped: () => tableDropped,
    released,
  };
}

let tempDir: string;

beforeEach(() => {
  vi.clearAllMocks();
  tempDir = fs.mkdtempSync(path.join(os.tmpdir(), "migrate-agents-skills-"));
});

afterEach(() => {
  fs.rmSync(tempDir, { recursive: true, force: true });
});

describe("migrateAgentsAndSkillsToJavaStorage", () => {
  it("migrates legacy agents and valid disk skills, drops assistant_agents with marker, and removes domain-skills dir", async () => {
    const domainSkillsDir = path.join(tempDir, "domain-skills");
    const backupsDir = path.join(tempDir, "backups");
    const validSkillDir = path.join(domainSkillsDir, "dom%2E1", "custom-analyst");
    fs.mkdirSync(path.join(validSkillDir, "scripts"), { recursive: true });
    fs.writeFileSync(
      path.join(validSkillDir, "SKILL.md"),
      "---\nname: custom-analyst\ndescription: Custom analyst skill\n---\n# Custom Analyst\n\nBody.\n",
      "utf8",
    );
    fs.writeFileSync(path.join(validSkillDir, "scripts", "run.mjs"), "export const ok = true;\n", "utf8");

    const pg = createFakePgClient({
      agentRows: [
        {
          id: "11111111-1111-4111-8111-111111111111",
          domain_id: "dom.1",
          owner_id: null,
          kind: "regular",
          name: "Assistant",
          description: "Preset assistant",
          icon: null,
          enabled: true,
          system_prompt: null,
          engine: "pi",
          model_selection: { modelId: null },
          skills: [{ namespace: { kind: "provider", provider: "platform" }, name: "ontoplato-analyst", preload: true }],
          class_names: [],
          enabled_mcp_service_ids: [],
          delegation_targets: [{ providerId: "ontology", agentId: "dd3b91b9-9214-4aa6-9937-fb07fd37b232" }],
          sort_order: 0,
          application_id: "agents",
          execution_user_id: null,
          model_reference_migrated: true,
        },
        {
          id: "22222222-2222-4222-8222-222222222222",
          domain_id: "dom.1",
          owner_id: "user-42",
          kind: "22222222-2222-4222-8222-222222222222",
          name: "Custom Bot",
          description: "Custom description",
          icon: "bot",
          enabled: false,
          system_prompt: "Be helpful",
          engine: "pi",
          model_selection: { modelId: "gpt-5" },
          skills: [
            { namespace: { kind: "domain", domainId: "dom.1" }, name: "custom-analyst" },
          ],
          class_names: ["Order"],
          enabled_mcp_service_ids: ["mcp-1"],
          delegation_targets: [{ providerId: "workbench", agentId: "11111111-1111-4111-8111-111111111111" }],
          sort_order: 10,
          application_id: "agents",
          execution_user_id: "exec-user",
          model_reference_migrated: false,
        },
      ],
    });

    const migratedItems: ProductStorageMigrateItem[] = [];
    const summary = await migrateAgentsAndSkillsToJavaStorage({
      connect: async () => pg.client,
      migrateBatch: async (items) => {
        migratedItems.push(...items);
        return { inserted: items.length, skippedExisting: 0, skippedMissingDomains: [] };
      },
      domainSkillsDir,
      backupsDir,
      now: () => new Date("2026-12-11T04:05:06.000Z"),
    });

    expect(summary).toEqual({
      skipped: false,
      total: 3,
      countsByKind: { AGENT: 2, SKILL: 1 },
      inserted: 3,
      skippedExisting: 0,
      skippedMissingDomains: [],
      corruptedAgents: [],
      unreadableSkills: [],
      backupArchivePath: null,
    });

    const preset = migratedItems.find(item => item.id === "11111111-1111-4111-8111-111111111111")!;
    expect(preset.kind).toBe("AGENT");
    expect(preset.ownerId).toBeNull();
    expect(preset.status).toBe("ACTIVE");
    expect(preset.references).toEqual([]);

    const custom = migratedItems.find(item => item.id === "22222222-2222-4222-8222-222222222222")!;
    expect(custom.kind).toBe("AGENT");
    expect(custom.ownerId).toBe("user-42");
    expect(custom.status).toBe("DISABLED");
    expect(custom.references).toEqual([{ targetKind: "SKILL", targetId: "custom-analyst", usage: "agent.skill" }]);
    expect(custom.definition.executionUserId).toBe("exec-user");
    expect(custom.definition.modelReferenceMigrated).toBe(false);

    const skill = migratedItems.find(item => item.kind === "SKILL")!;
    expect(skill.domainId).toBe("dom.1");
    expect(skill.id).toBe("custom-analyst");
    expect(skill.ownerId).toBeNull();
    expect(skill.name).toBe("Custom Analyst");
    expect(skill.status).toBe("ACTIVE");
    expect(skill.references).toEqual([]);
    expect(skill.definition).toEqual({
      files: [
        {
          path: "SKILL.md",
          content: Buffer.from("---\nname: custom-analyst\ndescription: Custom analyst skill\n---\n# Custom Analyst\n\nBody.\n", "utf8").toString("base64"),
        },
        {
          path: "scripts/run.mjs",
          content: Buffer.from("export const ok = true;\n", "utf8").toString("base64"),
        },
      ],
    });

    expect(pg.isTableDropped()).toBe(true);
    expect(pg.isApplied()).toBe(true);
    expect(fs.existsSync(domainSkillsDir)).toBe(false);
    expect(fs.existsSync(backupsDir)).toBe(false);

    // Verify BEGIN -> DROP TABLE -> INSERT schema_migrations -> COMMIT transaction ordering.
    const sqls = pg.queries.map(q => q.sql);
    const beginIdx = sqls.indexOf("BEGIN");
    const dropIdx = sqls.findIndex(s => s.includes("DROP TABLE IF EXISTS"));
    const markIdx = sqls.findIndex(s => s.includes("INSERT INTO \"public\".\"schema_migrations\""));
    const commitIdx = sqls.indexOf("COMMIT");
    expect(beginIdx).toBeGreaterThan(-1);
    expect(dropIdx).toBeGreaterThan(beginIdx);
    expect(markIdx).toBeGreaterThan(dropIdx);
    expect(commitIdx).toBeGreaterThan(markIdx);
  });

  it("skips idempotently when schema_migrations already records the migration version", async () => {
    const pg = createFakePgClient({ applied: true });
    const migrateBatch = vi.fn();

    const summary = await migrateAgentsAndSkillsToJavaStorage({
      connect: async () => pg.client,
      migrateBatch,
      domainSkillsDir: path.join(tempDir, "domain-skills"),
      backupsDir: path.join(tempDir, "backups"),
    });

    expect(summary.skipped).toBe(true);
    expect(migrateBatch).not.toHaveBeenCalled();
    expect(pg.isTableDropped()).toBe(false);
    expect(pg.queries.some(q => q.params?.[0] === AGENTS_AND_SKILLS_MIGRATION_VERSION)).toBe(true);
  });

  it("preserves damaged agent rows verbatim, migrates binary-asset skills as base64, and archives non-UTF-8 SKILL.md/symlink/missing-md/oversized skills to tar", async () => {
    const domainSkillsDir = path.join(tempDir, "domain-skills");
    const backupsDir = path.join(tempDir, "backups");
    const domDir = path.join(domainSkillsDir, "dom-a");
    fs.mkdirSync(domDir, { recursive: true });

    // 1. Valid skill with binary asset (must migrate verbatim as base64).
    const goodDir = path.join(domDir, "good-skill");
    fs.mkdirSync(goodDir, { recursive: true });
    fs.writeFileSync(
      path.join(goodDir, "SKILL.md"),
      "---\nname: good-skill\ndescription: Valid skill\n---\n# Good Skill\n",
      "utf8",
    );
    const assetBytes = Buffer.from([0x50, 0x4b, 0x03, 0x04, 0xff, 0xfe, 0x00]);
    fs.writeFileSync(path.join(goodDir, "template.docx"), assetBytes);

    // 2. Non-UTF-8 SKILL.md (must NOT migrate, MUST archive verbatim).
    const badUtf8MdDir = path.join(domDir, "bad-utf8-md");
    fs.mkdirSync(badUtf8MdDir, { recursive: true });
    const badBytes = Buffer.from([0xff, 0xfe, 0x00, 0x80, 0xc3, 0x28]);
    fs.writeFileSync(path.join(badUtf8MdDir, "SKILL.md"), badBytes);

    // 3. Symlink inside skill (must NOT migrate, MUST archive symlink without following).
    const symlinkDir = path.join(domDir, "symlink-skill");
    fs.mkdirSync(symlinkDir, { recursive: true });
    fs.writeFileSync(
      path.join(symlinkDir, "SKILL.md"),
      "---\nname: symlink-skill\ndescription: Symlink skill\n---\n# Symlink\n",
      "utf8",
    );
    fs.symlinkSync("/etc/hosts", path.join(symlinkDir, "escape.txt"));

    // 4. Missing SKILL.md (must NOT migrate, MUST archive).
    const missingMdDir = path.join(domDir, "missing-md");
    fs.mkdirSync(missingMdDir, { recursive: true });
    fs.writeFileSync(path.join(missingMdDir, "README.md"), "No SKILL.md here\n", "utf8");

    // 5. Oversized skill > 20 MiB (must NOT migrate, MUST archive).
    const oversizedDir = path.join(domDir, "oversized-skill");
    fs.mkdirSync(oversizedDir, { recursive: true });
    fs.writeFileSync(
      path.join(oversizedDir, "SKILL.md"),
      "---\nname: oversized-skill\ndescription: Too large\n---\n# Oversized\n",
      "utf8",
    );
    fs.writeFileSync(
      path.join(oversizedDir, "huge.txt"),
      Buffer.alloc(DOMAIN_SKILL_MAX_PACKAGE_BYTES + 1024, 0x61),
    );

    // Damaged agent row (skills is a string instead of array).
    const pg = createFakePgClient({
      agentRows: [
        {
          id: "33333333-3333-4333-8333-333333333333",
          domain_id: "dom-a",
          owner_id: "u1",
          kind: "custom",
          name: "Damaged Agent",
          enabled: true,
          skills: "not-an-array",
          model_selection: "bad-selection",
        },
      ],
    });

    const migratedItems: ProductStorageMigrateItem[] = [];
    const summary = await migrateAgentsAndSkillsToJavaStorage({
      connect: async () => pg.client,
      migrateBatch: async (items) => {
        migratedItems.push(...items);
        return { inserted: items.length, skippedExisting: 0, skippedMissingDomains: [] };
      },
      domainSkillsDir,
      backupsDir,
      now: () => new Date("2026-12-11T09:08:07.000Z"),
    });

    expect(summary.skipped).toBe(false);
    expect(summary.countsByKind).toEqual({ AGENT: 1, SKILL: 1 });
    expect(migratedItems.map(i => `${i.kind}:${i.id}`)).toEqual([
      "AGENT:33333333-3333-4333-8333-333333333333",
      "SKILL:good-skill",
    ]);

    // Damaged agent preserved verbatim.
    expect(migratedItems[0]!.definition.skills).toBe("not-an-array");
    expect(summary.corruptedAgents).toEqual([
      expect.objectContaining({ domainId: "dom-a", kind: "AGENT", id: "33333333-3333-4333-8333-333333333333" }),
    ]);

    // Verify good-skill binary asset migrated as exact base64.
    const goodSkill = migratedItems.find(item => item.kind === "SKILL" && item.id === "good-skill")!;
    const goodFiles = goodSkill.definition.files as { path: string; content: string }[];
    expect(goodFiles.find(file => file.path === "template.docx")?.content).toBe(assetBytes.toString("base64"));

    // All 4 invalid skills excluded from Java and backed up to tar before domain-skills/ deletion.
    expect(summary.unreadableSkills.map(s => s.skillId)).toEqual([
      "bad-utf8-md",
      "missing-md",
      "oversized-skill",
      "symlink-skill",
    ]);
    expect(summary.backupArchivePath).toBe(path.join(backupsDir, "domain-skills-20261211T090807Z.tar"));
    expect(fs.existsSync(summary.backupArchivePath!)).toBe(true);
    expect(fs.existsSync(domainSkillsDir)).toBe(false);

    const tarEntries = parsePosixTar(summary.backupArchivePath!);
    const byName = new Map(tarEntries.map(entry => [entry.name, entry]));
    expect(byName.get("dom-a/bad-utf8-md/SKILL.md")?.content.equals(badBytes)).toBe(true);
    expect(byName.get("dom-a/symlink-skill/escape.txt")?.typeflag).toBe("2");
    expect(byName.get("dom-a/symlink-skill/escape.txt")?.linkname).toBe("/etc/hosts");
    expect(byName.get("dom-a/missing-md/README.md")?.content.toString("utf8")).toBe("No SKILL.md here\n");
    expect(byName.get("dom-a/oversized-skill/huge.txt")?.content.length).toBe(DOMAIN_SKILL_MAX_PACKAGE_BYTES + 1024);

    // Summary warn log lists counts and the backup archive path in message.
    expect(loggerMocks.warn).toHaveBeenCalledWith(
      expect.stringContaining(
        `corruptedAgents=1 unreadableSkills=4 backupArchivePath=${summary.backupArchivePath}`,
      ),
    );
  });

  it("leaves legacy table and domain-skills directory untouched if Java migrateBatch fails", async () => {
    const domainSkillsDir = path.join(tempDir, "domain-skills");
    const validSkillDir = path.join(domainSkillsDir, "dom-a", "keep-me");
    fs.mkdirSync(validSkillDir, { recursive: true });
    fs.writeFileSync(
      path.join(validSkillDir, "SKILL.md"),
      "---\nname: keep-me\ndescription: Keep me\n---\n# Keep\n",
      "utf8",
    );

    const pg = createFakePgClient({ agentRows: [] });

    await expect(
      migrateAgentsAndSkillsToJavaStorage({
        connect: async () => pg.client,
        migrateBatch: async () => { throw new Error("Java storage unavailable"); },
        domainSkillsDir,
        backupsDir: path.join(tempDir, "backups"),
      }),
    ).rejects.toThrow("Java storage unavailable");

    expect(pg.isTableDropped()).toBe(false);
    expect(pg.isApplied()).toBe(false);
    expect(fs.existsSync(validSkillDir)).toBe(true);
  });
});
