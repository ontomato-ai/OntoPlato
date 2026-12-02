import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it, vi } from "vitest";
import {
  WORKBENCH_DOMAIN_TABLES,
  WORKBENCH_NON_DOMAIN_TABLES,
  assertValidDomainId,
  cleanupDeletedDomain,
} from "../workbench-domain-data";

const migrationsRoot = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "../../../infrastructure/postgres-migrations",
);

function walkTsFiles(dir: string, out: string[] = []): string[] {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) walkTsFiles(full, out);
    else if (entry.isFile() && entry.name.endsWith(".ts") && !entry.name.endsWith(".test.ts")) out.push(full);
  }
  return out;
}

function collectWorkbenchMigrationTables(): Set<string> {
  const created = new Set<string>();
  const dropped = new Set<string>();
  for (const file of walkTsFiles(migrationsRoot)) {
    const text = fs.readFileSync(file, "utf8");
    for (const m of text.matchAll(/CREATE\s+TABLE(?:\s+IF\s+NOT\s+EXISTS)?\s+\$\{[^}]+\(["']([a-zA-Z0-9_]+)["']\)\}/gi)) {
      created.add(m[1]!.toLowerCase());
    }
    for (const m of text.matchAll(/DROP\s+TABLE(?:\s+IF\s+EXISTS)?\s+\$\{[^}]+\(["']([a-zA-Z0-9_]+)["']\)\}/gi)) {
      dropped.add(m[1]!.toLowerCase());
    }
    // Handle dynamic template loops like `for (const name of ["product_projections", "product_panels"])`.
    if (file.endsWith(path.join("20261118-product-panels", "schema.ts"))) {
      for (const name of ["product_projections", "product_panels"]) {
        created.add(name);
        created.add(`builtin_${name}`);
      }
    }
  }
  for (const name of dropped) created.delete(name);
  return created;
}

describe("workbench domain data single-source inventory", () => {
  it("classifies every table created by workbench migrations without omission or overlap", () => {
    const domainTables = WORKBENCH_DOMAIN_TABLES.map((spec) => spec.table);
    expect(new Set(domainTables).size).toBe(domainTables.length);
    for (const table of domainTables) {
      expect(WORKBENCH_NON_DOMAIN_TABLES.has(table)).toBe(false);
    }
    const migrated = collectWorkbenchMigrationTables();
    const classified = new Set([...domainTables, ...WORKBENCH_NON_DOMAIN_TABLES]);
    const unclassified = [...migrated].filter((table) => !classified.has(table)).sort();
    expect(unclassified).toEqual([]);
  });

  it("rejects empty or path-traversing domainIds before touching data or files", () => {
    for (const bad of ["", " ", ".", "..", "a/b", "a\\b", "a\0b", " d1"]) {
      expect(() => assertValidDomainId(bad)).toThrow();
    }
    expect(assertValidDomainId("629919384650167")).toBe("629919384650167");
  });

  it("stops runtime first, then cleans workbench DB, then deletes disk skills directory", async () => {
    const order: string[] = [];
    await cleanupDeletedDomain("domain-x", {
      deleteRuntimeDomain: vi.fn(async (id) => { order.push(`runtime:${id}`); }),
      deleteWorkbenchDatabase: vi.fn(async (id) => { order.push(`db:${id}`); }),
      deleteWorkbenchFiles: vi.fn(async (id) => { order.push(`files:${id}`); }),
    });
    expect(order).toEqual(["runtime:domain-x", "db:domain-x", "files:domain-x"]);
  });
});
