import { describe, expect, it } from "vitest";
import { RuntimeMcpServices } from "../mcp";
import type { RuntimeStore } from "../store";

interface StoredMcpRow {
  host_id: string;
  domain_id: string;
  id: string;
  name: string;
  url: string;
  headers: Record<string, string>;
}

function createFakeStore(rows: StoredMcpRow[]): RuntimeStore {
  return {
    table: (name: string) => `agent_runtime.${name}`,
    pool: {
      query: async (sql: string, params: unknown[]) => {
        if (sql.includes("WHERE domain_id=$1 AND id=ANY($2::uuid[])")) {
          const domainId = String(params[0]);
          const ids = new Set((params[1] as string[]) ?? []);
          return {
            rows: rows
              .filter((r) => r.domain_id === domainId && ids.has(r.id))
              .sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id))
              .map(({ id, name, url, headers }) => ({ id, name, url, headers })),
          };
        }
        throw new Error(`Unexpected SQL: ${sql}`);
      },
    },
  } as unknown as RuntimeStore;
}

describe("RuntimeMcpServices run-time resolution across hosts", () => {
  it("resolves workbench-registered domain MCP services for ontology runs while enforcing domain isolation", async () => {
    const idA = "11111111-1111-4111-8111-111111111111";
    const idOtherDomain = "22222222-2222-4222-8222-222222222222";
    const mcp = new RuntimeMcpServices(createFakeStore([
      { host_id: "workbench", domain_id: "domain-a", id: idA, name: "ERP", url: "https://erp.example/mcp", headers: { authorization: "secret" } },
      { host_id: "workbench", domain_id: "domain-b", id: idOtherDomain, name: "Other", url: "https://other.example/mcp", headers: {} },
    ]));

    const resolvedForOntology = await mcp.resolve({ hostId: "ontology", domainId: "domain-a" }, [idA, idOtherDomain]);
    expect(resolvedForOntology).toEqual([
      { id: idA, name: "ERP", url: "https://erp.example/mcp", headers: { authorization: "secret" } },
    ]);

    const resolvedInOtherDomain = await mcp.resolve({ hostId: "ontology", domainId: "domain-b" }, [idA]);
    expect(resolvedInOtherDomain).toEqual([]);
  });
});
