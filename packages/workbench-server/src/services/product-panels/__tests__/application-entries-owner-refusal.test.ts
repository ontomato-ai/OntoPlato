import { APPLICATION } from "@ontomato/contracts/platform-object-types";
import { afterAll, beforeAll, expect, it, vi } from "vitest";

beforeAll(() => {
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "test-service-token");
});

afterAll(() => {
  vi.unstubAllEnvs();
});

const { panelServerOperation } = await import("../server-operations");
const save = panelServerOperation(`${APPLICATION}.save`);
if (save.effect !== "write" || save.kind !== "form.save") throw new Error("Expected an application form save");

// The owner's refusal as Java sends it, longer than a backend call keeps by default.
const reason = "Entry 'entry-two' default agent '869d0f4e-9cc1-4176-9d12-496e1f0ad7cf' is disabled.";
const refusal = {
  message: reason, code: "PAGE_DEFAULT_AGENT_UNAVAILABLE", kind: "refusal",
  errors: [{ field: "/panelUses/1/defaultAgent", code: "target_unavailable", message: reason }],
};
const use = (id: string, agentId: string) => ({
  id, names: { en: String(id) }, pageKey: id, panelId: `panel-${id}`, path: `/applications/app-one/${id}`,
  defaultAgent: { kind: "id", id: agentId },
});

it("shows the owner's refusal of an entry's default agent at that entry's row", async () => {
  expect(JSON.stringify(refusal).length).toBeGreaterThan(200);
  const fetch = vi.fn(async () => new Response(JSON.stringify(refusal), { status: 409, headers: { "Content-Type": "application/json" } }));

  const outcome = await save.execute(
    { request: fetch } as never,
    { kind: "object", objectType: APPLICATION, primaryKey: "app-one" } as never,
    { values: {
      entry: { path: "/applications/app-one", renderer: "panels" },
      panelUses: [use("entry-one", "8e617d7e-36ab-4a76-8f5b-c816c37decee"), use("entry-two", "869d0f4e-9cc1-4176-9d12-496e1f0ad7cf")],
    } }, "intent-one");

  expect(fetch).toHaveBeenCalledOnce();
  expect(outcome).toEqual({
    kind: "refusal", code: "PAGE_DEFAULT_AGENT_UNAVAILABLE", message: reason,
    errors: [{ field: "/panelUses/1/defaultAgent", code: "target_unavailable", message: reason }],
  });
});
