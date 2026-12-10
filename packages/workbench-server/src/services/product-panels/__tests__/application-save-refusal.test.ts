import { APPLICATION } from "@ontomato/contracts/platform-object-types";
import { afterAll, beforeAll, beforeEach, expect, it, vi } from "vitest";

const request = vi.fn();
const { panelServerOperation } = await import("../server-operations");
const save = panelServerOperation(`${APPLICATION}.save`);
if (save.effect !== "write" || save.kind !== "form.save") throw new Error("Expected an application form save");
const target = { kind: "object" as const, objectType: APPLICATION, primaryKey: "app-one" };
const run = () => save.execute({ request } as never, target as never,
  { values: { icon: "folder" }, submittedFields: ["/icon"] }, "intent-one");

beforeAll(() => {
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "test-service-token");
});

afterAll(() => {
  vi.unstubAllEnvs();
});

beforeEach(() => {
  vi.resetAllMocks();
});

it("keeps the fields a Java owner's refusal names, at the paths the panel form addresses", async () => {
  const unavailable = (field: string) => ({ field, code: "target_unavailable", message: "Not offered here." });
  request.mockResolvedValueOnce(Response.json({
    kind: "refusal", message: "Entry 'one' default agent is disabled.", code: "PAGE_DEFAULT_AGENT_UNAVAILABLE",
    errors: [unavailable("/panelUses/1/defaultAgent"), unavailable("/icon")],
  }, { status: 409 }));
  expect(await run()).toEqual({
    kind: "refusal", code: "PAGE_DEFAULT_AGENT_UNAVAILABLE", message: "Entry 'one' default agent is disabled.",
    errors: [unavailable("/panelUses/1/defaultAgent"), unavailable("/icon")],
  });
});

it("keeps any other owner refusal as its code and message", async () => {
  request.mockResolvedValueOnce(Response.json({ kind: "refusal", message: "Someone else changed it", code: "APPLICATION_REVISION_CONFLICT" }, { status: 409 }));
  expect(await run()).toEqual({ kind: "refusal", code: "APPLICATION_REVISION_CONFLICT", message: "Someone else changed it" });
});

it.each([
  ["a body that is not JSON", "<html>Bad gateway</html>"],
  ["field errors it cannot read", JSON.stringify({ message: "Refused", code: "APPLICATION_ENTRY_INVALID", errors: [{ field: "icon" }] })],
])("says so when the owner's refusal is %s, rather than passing it for an ordinary one", async (_case, body) => {
  request.mockResolvedValueOnce(new Response(body, { status: 409 }));
  expect(await run()).toEqual({ kind: "refusal", code: "OWNER_REFUSAL_UNREADABLE",
    message: "The owner refused this, but the reason it gave could not be read." });
});
