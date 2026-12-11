import { panelFormDescriptionSchema } from "@ontomato/contracts/panel-projection";
import { APPLICATION } from "@ontomato/contracts/platform-object-types";
import { afterAll, beforeAll, beforeEach, expect, it, vi } from "vitest";

const request = vi.fn();
const agents = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock("../../assistant/default-agents", () => ({ listDefaultAgentOptions: agents.list }));
const { applicationCatalogueDataReadRegistrations } = await import("../application-catalogue");
const { panelServerOperation } = await import("../server-operations");
const save = panelServerOperation(`${APPLICATION}.save`);
if (save.effect !== "write" || save.kind !== "form.save") throw new Error("Expected an application form save");

const owner = { domainId: "domain", userId: "reader" };
const analyst = { kind: "id", id: "agent-analyst" };
const entry = (defaultAgent?: unknown) => ({
  id: "use-one", names: { en: "use-one" }, pageKey: "one", panelId: "panel-one", path: "/one",
  ...(defaultAgent === undefined ? {} : { defaultAgent }),
});
const values = (defaultAgent?: unknown) => ({ entry: { path: "/applications/app-one", renderer: "panels" }, panelUses: [entry(defaultAgent)] });
const field = (path: string, control: unknown) => ({ path, label: path, valueSchema: {}, required: false, readOnly: false, control });
const description = (agentControl: unknown) => ({
  fields: [field("/panelUses", { kind: "object-array", itemFields: [field("/pageKey", { kind: "text" }), field("/defaultAgent", agentControl)] })],
  values: values(), errors: [], save: { method: "PUT", path: "/platform/applications/app-one/panel-uses", bodySchema: {} },
});
const saveEntries = (defaultAgent?: unknown) => save.execute(
  { request } as never,
  { kind: "object", objectType: APPLICATION, primaryKey: "app-one" } as never,
  { values: values(defaultAgent) }, "intent-one");

async function readForm(payload: unknown) {
  const context = {
    owner, credentials: { locale: "en" },
    selection: { kind: "platform", typeId: APPLICATION, method: "form", primaryKey: "app-one" },
    params: { section: "entries" },
  } as never;
  const registration = applicationCatalogueDataReadRegistrations.find(item => item.method === "form")!;
  const plan = await registration.plan(context);
  return panelFormDescriptionSchema.parse(await plan.present([{ status: "ready", payload }], context));
}

beforeAll(() => {
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "test-service-token");
});

afterAll(() => {
  vi.unstubAllEnvs();
});

beforeEach(() => {
  vi.resetAllMocks();
  agents.list.mockResolvedValue([{ value: analyst, label: "Analyst" }]);
});

it("offers the agent owner's default agents in each entry's select", async () => {
  const form = await readForm(description({ kind: "select", options: [] }));
  const rows = form.fields[0]!.control as { itemFields: { path: string; control: unknown }[] };
  expect(rows.itemFields).toEqual([
    expect.objectContaining({ path: "/pageKey", control: { kind: "text" } }),
    expect.objectContaining({ path: "/defaultAgent", control: { kind: "select", options: [
      { value: analyst, label: "Analyst", description: null, disabled: false, disabledReason: null },
    ] } }),
  ]);
  expect(agents.list).toHaveBeenCalledWith("domain", "en");
});

it("leaves a default agent the owner does not declare as a select as it is", async () => {
  await readForm(description({ kind: "code", language: "json" }));
  expect(agents.list).not.toHaveBeenCalled();
});

it.each([
  ["a value that is not a default agent object", "agent-analyst"],
  ["an object of another shape", { kind: "id" }],
])("reports the Java refusal of %s at its field", async (_case, defaultAgent) => {
  const refusal = { kind: "refusal", code: "APPLICATION_ENTRY_INVALID", message: "Invalid default agent",
    errors: [{ field: "/panelUses/0/defaultAgent", code: "invalid_object", message: JSON.stringify(defaultAgent) }] };
  request.mockResolvedValueOnce(Response.json(refusal, { status: 400 }));
  expect(await saveEntries(defaultAgent)).toEqual(refusal);
  expect(agents.list).not.toHaveBeenCalled();
});

it.each([
  ["an offered agent", analyst],
  ["an agent the current list no longer offers, which the owners judge", { kind: "id", id: "agent-disabled" }],
  ["no default agent", undefined],
])("hands %s to the owner without reading the list", async (_case, defaultAgent) => {
  request.mockResolvedValueOnce(Response.json({ kind: "completed", receipt: { kind: "success", data: { id: "app-one" } } }));
  expect(await saveEntries(defaultAgent)).toMatchObject({ kind: "success" });
  expect(request).toHaveBeenCalledWith(expect.stringContaining("/internal/platform/applications/panel-operation/save/prepare"),
    expect.objectContaining({ body: expect.stringContaining(JSON.stringify(values(defaultAgent))) }));
  expect(agents.list).not.toHaveBeenCalled();
});

it("names a malformed entry value at its field in the reader's words, never as the parser's text", async () => {
  request.mockResolvedValueOnce(Response.json({
    kind: "refusal", code: "INVALID_REQUEST", message: "Enter an object.",
    errors: [{ field: "/panelUses/0/inputs", code: "invalid_object", message: "Enter an object." }],
  }, { status: 400 }));
  const outcome = await save.execute(
    { locale: "en", request } as never,
    { kind: "object", objectType: APPLICATION, primaryKey: "app-one" } as never,
    { values: { ...values(), panelUses: [{ ...entry(), inputs: { term: 1 } }] } }, "intent-one");
  expect(outcome).toMatchObject({ kind: "refusal", code: "INVALID_REQUEST",
    errors: [{ field: "/panelUses/0/inputs", code: "invalid_object", message: "Enter an object." }] });
  expect(JSON.stringify(outcome)).not.toContain("invalid_union");
});
