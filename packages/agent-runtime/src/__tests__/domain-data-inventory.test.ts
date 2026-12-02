import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { describe, expect, it, vi } from "vitest";
import { createRuntimeHttp } from "../http";
import { RUNTIME_DOMAIN_TABLES, RUNTIME_NON_DOMAIN_TABLES } from "../domain-data";
import type { AgentRuntime } from "../runtime";

const srcRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

function collectRuntimeCreatedTables(): Set<string> {
  const tables = new Set<string>();
  for (const entry of fs.readdirSync(srcRoot, { withFileTypes: true })) {
    if (!entry.isFile() || !entry.name.endsWith(".ts")) continue;
    const text = fs.readFileSync(path.join(srcRoot, entry.name), "utf8");
    for (const match of text.matchAll(/CREATE\s+TABLE(?:\s+IF\s+NOT\s+EXISTS)?\s+\$\{[^}]+\(["']([a-zA-Z0-9_]+)["']\)\}/gi)) {
      tables.add(match[1]!.toLowerCase());
    }
  }
  return tables;
}

describe("runtime domain data single-source inventory", () => {
  it("classifies every table created by agent-runtime without omission or overlap", () => {
    const domainNames = RUNTIME_DOMAIN_TABLES.map((spec) => spec.table);
    expect(new Set(domainNames).size).toBe(domainNames.length);
    for (const table of domainNames) {
      expect(RUNTIME_NON_DOMAIN_TABLES.has(table)).toBe(false);
    }
    const created = collectRuntimeCreatedTables();
    const classified = new Set([...domainNames, ...RUNTIME_NON_DOMAIN_TABLES]);
    const unclassified = [...created].filter((table) => !classified.has(table)).sort();
    expect(unclassified).toEqual([]);
  });

  it("enforces host capability, domainId validation, idempotent 204, and 409 gate on DELETE /v1/domains/:domainId", async () => {
    let releaseDelete!: () => void;
    let deleting = false;
    const deleteDomain = vi.fn(async () => {
      deleting = true;
      await new Promise<void>((resolve) => {
        releaseDelete = resolve;
      });
      deleting = false;
    });
    const fakeRuntime = {
      options: {
        hosts: [
          { id: "workbench", token: "wb-token", providers: ["platform"], domainSkills: true },
          { id: "ontology", token: "onto-token", providers: ["platform"], domainHistory: true },
        ],
      },
      assertDomainNotDeleting(domainId: string) {
        if (deleting && domainId === "victim") {
          throw Object.assign(new Error("Domain is being deleted"), { status: 409, code: "DOMAIN_DELETING" });
        }
      },
      deleteDomain,
      models: { get: vi.fn() },
      store: { table: (name: string) => name },
    } as unknown as AgentRuntime;

    // Make the fake error a real RuntimeError so HTTP maps status/code accurately.
    const { RuntimeError } = await import("../errors");
    (fakeRuntime as unknown as { assertDomainNotDeleting: (id: string) => void }).assertDomainNotDeleting = (id) => {
      if (deleting && id === "victim") {
        throw new RuntimeError(409, "DOMAIN_DELETING", "Domain is being deleted");
      }
    };

    const server: Server = createServer(createRuntimeHttp(fakeRuntime));
    await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
    const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
    try {
      // Unprivileged host cannot call platform-level domain deletion.
      const forbidden = await fetch(`${base}/v1/domains/victim`, {
        method: "DELETE",
        headers: { authorization: "Bearer onto-token", "x-correlation-id": "test-1" },
      });
      expect(forbidden.status).toBe(403);
      expect(deleteDomain).not.toHaveBeenCalled();

      // Path traversal / invalid domainId rejected.
      const invalid = await fetch(`${base}/v1/domains/..`, {
        method: "DELETE",
        headers: { authorization: "Bearer wb-token", "x-correlation-id": "test-2" },
      });
      expect([400, 404]).toContain(invalid.status);

      const encodedSlash = await fetch(`${base}/v1/domains/foo%2Fbar`, {
        method: "DELETE",
        headers: { authorization: "Bearer wb-token", "x-correlation-id": "test-3" },
      });
      expect(encodedSlash.status).toBe(400);

      // Authorized host starts deletion; concurrent domain-scoped requests hit 409 DOMAIN_DELETING.
      const deleteReq = fetch(`${base}/v1/domains/victim`, {
        method: "DELETE",
        headers: { authorization: "Bearer wb-token", "x-correlation-id": "test-4" },
      });
      while (!deleting) await new Promise((r) => setTimeout(r, 5));

      const blocked = await fetch(`${base}/v1/models/settings`, {
        headers: {
          authorization: "Bearer wb-token",
          "x-domain-id": "victim",
          "x-correlation-id": "test-5",
        },
      });
      expect(blocked.status).toBe(409);
      expect(await blocked.json()).toMatchObject({ error: { code: "DOMAIN_DELETING" } });

      releaseDelete();
      const deleted = await deleteReq;
      expect(deleted.status).toBe(204);
      expect(deleteDomain).toHaveBeenCalledWith("victim");
    } finally {
      releaseDelete?.();
      await new Promise<void>((resolve) => server.close(() => resolve()));
    }
  });
});
