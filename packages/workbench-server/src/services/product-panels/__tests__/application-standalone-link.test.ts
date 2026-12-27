import { APPLICATION } from "@ontomato/contracts/platform-object-types";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { applicationStandaloneLink, toApplicationPanelRecord } from "../application-catalogue";

import { panelServerOperation } from "../server-operations";

describe("application standalone link owner read and save routing", () => {
  beforeAll(() => {
    vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "test-service-token");
  });

  afterAll(() => {
    vi.unstubAllEnvs();
  });

  const baseRecord = {
    id: "app-sales",
    names: { en: "Sales" },
    descriptions: { en: "Sales pipeline" },
    icon: "pages",
    source: "domain" as const,
    canMaintain: true,
    canEditEntries: true,
    canCopy: true,
    entryCount: 1,
    allowStandalone: true,
    allowSharing: false,
    entry: { path: "/applications/app-sales", renderer: "panels" },
    panelUses: [],
    groups: [],
  };

  it("emits standalone and sharing flags and keeps the standalone link tied to its own flag", () => {
    const enabled = toApplicationPanelRecord(baseRecord, "en");
    expect(enabled.fields.allowStandalone).toBe(true);
    expect(enabled.fieldLabels?.allowStandalone).toBe("Allow standalone open");
    expect(enabled.fields.externalLink).toBe("#/applications/app-sales?standalone=1");
    expect(enabled.fieldLabels?.externalLink).toBe("External link");
    expect(enabled.fields.allowSharing).toBe(false);

    const disabled = toApplicationPanelRecord({ ...baseRecord, allowStandalone: false }, "en");
    expect(disabled.fields.allowStandalone).toBe(false);
    expect(disabled.fields.externalLink).toBeUndefined();
    expect(disabled.fieldLabels?.externalLink).toBeUndefined();
  });

  it("derives standalone hash links for native home, product query, hosted app, and skips external jump apps", () => {
    expect(applicationStandaloneLink({
      id: "agents", entry: { path: "/agents", home: "/agents/chat", renderer: "agents" }, allowStandalone: true,
    })).toBe("#/agents/chat?standalone=1");

    expect(applicationStandaloneLink({
      id: "app-report", entry: { path: "/products/app-report?applicationId=app-report" }, allowStandalone: true,
    })).toBe("#/products/app-report?applicationId=app-report&standalone=1");

    expect(applicationStandaloneLink({
      id: "app-hosted", entry: { path: "/apps/app-hosted/" }, allowStandalone: true,
    })).toBe("#/applications/app-hosted?standalone=1");

    expect(applicationStandaloneLink({
      id: "data-governance", entry: { path: "/__external/data-governance", renderer: "data-governance" }, allowStandalone: true,
    })).toBeUndefined();

    expect(applicationStandaloneLink({
      id: "settings", entry: { path: "/settings", renderer: "settings" }, allowStandalone: false,
    })).toBeUndefined();
  });

  it("passes the standalone toggle and submitted pointer to the application owner", async () => {
    const save = panelServerOperation(`${APPLICATION}.save`);
    if (save.effect !== "write" || save.kind !== "form.save") throw new Error("Expected a form save");
    const request = vi.fn(async (_path: string, _init: RequestInit) => Response.json({
      kind: "completed",
      receipt: { kind: "success", data: { id: "app-sales" } },
    }));
    const target = { kind: "object" as const, objectType: APPLICATION, primaryKey: "app-sales" };
    const input = { values: { allowStandalone: false, allowSharing: true }, submittedFields: ["/allowStandalone", "/allowSharing"] };
    const outcome = await save.execute({ request } as never, target, input, "intent-standalone-toggle");
    expect(outcome).toMatchObject({ kind: "success", data: { id: "app-sales" } });
    expect(request).toHaveBeenCalledWith(expect.stringContaining("/internal/platform/applications/panel-operation/save/prepare"),
      expect.objectContaining({ body: JSON.stringify({ target, input }) }));
  });
});
