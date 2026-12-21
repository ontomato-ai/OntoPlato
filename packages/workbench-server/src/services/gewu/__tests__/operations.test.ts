import { afterEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { clearGovernanceSessionCache } from "../../data-sync/governance-session";
import type { PanelOperationHost } from "../../product-panels/server-operations";
import { gewuOperations, invokeGeWu } from "../operations";
import { modelingMethods, reads, writes } from "../methods.mjs";

const actor = { owner: { domainId: "fixture", userId: "reader" }, credentials: {} };
const host = { initiator: actor, executor: actor } as PanelOperationHost;
const folder = new URL("../../../../../builtin-panels/governance/datagov-workbench/", import.meta.url);
const source = (name: string) => readFileSync(new URL(name, folder), "utf8");

afterEach(() => {
  clearGovernanceSessionCache();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe("native GeWu product bindings", () => {
  it("declares only registered GeWu operations and has no embedded browser transport", () => {
    const { operations } = JSON.parse(source("projections.json"))[0].input;
    expect(operations.testSource).toBeUndefined();
    expect(source("panel.mjs")).not.toMatch(/fetch\s*\(|localStorage|datagov-session/);
    expect(source("panel.html")).not.toMatch(/iframe/i);
    const names = [...reads, ...writes];
    const methods = modelingMethods({ projectId: 7 }, vi.fn(), vi.fn());
    expect(Object.keys(methods).sort()).toEqual(names.sort());
    expect(gewuOperations.map(op => op.handlerRef).sort()).toEqual(names.map(n => "gewu." + n));
    for (const name of names) {
      expect(operations["gewu_" + name].operation.id).toBe("gewu." + name);
    }
  });

  it("projects table counts without forwarding connection or source configuration", async () => {
    const methods = modelingMethods({ projectId: 7 }, async path => {
      if (path.includes("ontology/")) return [{ id: 12 }];
      if (path.includes("/tables")) return { tables: [{ table_name: "orders" }] };
      if (path.includes("/modeling-scope")) return {};
      return { sources: [{ id: 2, name: "sales", config: { unrelated: true } }] };
    }, vi.fn());
    expect(await methods.sourceOverview!()).toEqual({
      projectId: 7, ontologyId: 12, sources: [
        { name: "sales", sourceId: 2, tableCount: 1, tables: [{ name: "orders", schema: null }] },
      ],
    });
  });

  it("uses the executor's project and never forwards a cross-project draft", async () => {
    vi.stubEnv("DATAGOV_ASSERTION_SECRET", "unit-test-only");
    vi.stubEnv("DATAGOV_API_URL", "http://fixture.invalid");
    const call = vi.fn(async (url: URL | string) => Response.json(String(url).endsWith("/platform/session")
      ? { access_token: "mock", project_id: 7 } : { data: [] }));
    vi.stubGlobal("fetch", call);
    await invokeGeWu(host, "readVersions", { args: [1, { project_id: 99 }] });
    expect(new URL(call.mock.calls[2]![0]).searchParams.getAll("project_id")).toEqual(["7"]);
    await expect(invokeGeWu(host, "manualCanvasCommit", { args: [{ project_id: 99 }] })).rejects.toMatchObject({
      code: "GEWU_SCOPE_INVALID",
    });
    expect(call).toHaveBeenCalledTimes(3);
  });

  it("refuses preview writes and requires impact review for formal actions", async () => {
    const preview = { ...host, executor: { ...actor, credentials: { executionKind: "preview" } } } as PanelOperationHost;
    await expect(invokeGeWu(preview, "publishOntology", { args: [1] })).rejects.toMatchObject({
      code: "GEWU_PREVIEW_READ_ONLY",
    });
    for (const name of ["publishOntology", "rollbackOntology", "saveMapping", "lockTargets", "createDomain"]) {
      const op = gewuOperations.find(o => o.handlerRef === "gewu." + name);
      expect(op?.effect === "write" && op.inspectImpact).toBeTruthy();
    }
  });
});
