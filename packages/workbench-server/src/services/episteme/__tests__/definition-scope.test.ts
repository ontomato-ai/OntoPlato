import { beforeEach, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ readDefinition: vi.fn(), post: vi.fn(), headers: vi.fn() }));
vi.mock("../../business-definitions/definitions", () => ({ readDefinition: mocks.readDefinition }));
vi.mock("../../../utils/backend-client", () => ({ backendPost: mocks.post, buildBackendHeaders: mocks.headers }));
import { resolveKnowledgeDefinitionScope } from "../definition-scope";

const owner = { domainId: "domain1", userId: "reader" };
const credentials = { token: "test-caller-token" };
const definition = { id: "active-pumps", name: "Active pumps", objectType: "Pump", revision: 2,
  status: "PUBLISHED", parameters: [], predicate: { field: "active", operator: "=", value: true } };
const schema = { classes: [{ className: "Pump", attrs: [{ name: "pumpKey", primaryKey: true }] }] };
const page = (ids: string[], truncated = false) => ({ data: [{ answer: ids.map(objectId => ({ objectId })), truncated }] });
const response = (value: unknown) => ({ text: JSON.stringify(value) });

beforeEach(() => {
  vi.resetAllMocks();
  mocks.readDefinition.mockResolvedValue(definition);
  mocks.headers.mockReturnValue({ tk: "test-caller-token" });
  mocks.post.mockResolvedValueOnce(response(schema));
});

it("collects more than one page while preserving the governed predicate and caller credentials", async () => {
  const ids = Array.from({ length: 51 }, (_, i) => `pump-${String(i).padStart(3, "0")}`);
  mocks.post.mockResolvedValueOnce(response(page(ids.slice(0, 50)))).mockResolvedValueOnce(response(page(ids.slice(50))));
  const result = await resolveKnowledgeDefinitionScope(owner, credentials, definition.id, {});
  expect(result.objects.map(object => object.objectId)).toEqual(ids);
  expect(result.objects.every(object => object.domainId === owner.domainId && object.className === "Pump")).toBe(true);
  const step = mocks.post.mock.calls[2][2].dsl.answer.steps[0];
  expect(step.graph.patterns[0].objects[0].conditions.properties).toEqual({ operator: "logic", and: [
    { field: "active", operator: "=", value: true }, { field: "pumpKey", operator: ">", value: "pump-049" },
  ] });
  expect(mocks.post.mock.calls[2][3].headers).toEqual({ tk: "test-caller-token" });
});

it("distinguishes an exactly full scope from overflow using one extra row", async () => {
  mocks.post.mockResolvedValueOnce(response(page(["a", "b"])));
  expect((await resolveKnowledgeDefinitionScope(owner, credentials, definition.id, {}, 2)).objects).toHaveLength(2);
  mocks.post.mockResolvedValueOnce(response(schema)).mockResolvedValueOnce(response(page(["a", "b", "c"])));
  await expect(resolveKnowledgeDefinitionScope(owner, credentials, definition.id, {}, 2))
    .rejects.toMatchObject({ code: "KNOWLEDGE_SCOPE_TOO_LARGE" });
});

it("rejects incomplete responses rather than treating a partial scope as complete", async () => {
  mocks.post.mockResolvedValueOnce(response(page(["a"], true)));
  await expect(resolveKnowledgeDefinitionScope(owner, credentials, definition.id, {}))
    .rejects.toMatchObject({ code: "DEFINITION_INCOMPLETE" });
});

it("rejects a repeated key when a backend does not honor keyset pagination", async () => {
  const ids = Array.from({ length: 50 }, (_, i) => `pump-${i}`);
  mocks.post.mockResolvedValueOnce(response(page(ids))).mockResolvedValueOnce(response(page([ids[0]])));
  await expect(resolveKnowledgeDefinitionScope(owner, credentials, definition.id, {}))
    .rejects.toMatchObject({ code: "INVALID_DEFINITION_RESPONSE" });
});

it("does not broaden the scope when the primary key is hidden", async () => {
  mocks.post.mockReset().mockResolvedValue(response({ classes: [{ className: "Pump", attrs: [] }] }));
  await expect(resolveKnowledgeDefinitionScope(owner, credentials, definition.id, {}))
    .rejects.toMatchObject({ code: "DEFINITION_SCHEMA_CHANGED" });
  expect(mocks.post).toHaveBeenCalledTimes(1);
});

it("rejects caller predicates and platform object definitions", async () => {
  await expect(resolveKnowledgeDefinitionScope(owner, credentials, definition.id, { active: false }))
    .rejects.toMatchObject({ code: "INVALID_DEFINITION_PARAMETER" });
  expect(mocks.post).not.toHaveBeenCalled();
  mocks.readDefinition.mockResolvedValue({ ...definition, objectType: "platform:User" });
  await expect(resolveKnowledgeDefinitionScope(owner, credentials, definition.id, {}))
    .rejects.toMatchObject({ code: "KNOWLEDGE_SCOPE_UNSUPPORTED" });
});
