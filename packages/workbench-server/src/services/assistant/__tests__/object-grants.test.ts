import type { AgentPrepareRequest } from "@ontomato/contracts/agent-channel";
import { HttpError } from "../../../utils/errors";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { en } from "../../../i18n/locales/en";
import { tmpdir } from "node:os";

const mocks = vi.hoisted(() => ({ post: vi.fn(), agent: vi.fn(), session: vi.fn(), builderAccess: vi.fn(), managementAccess: vi.fn() }));
vi.mock("../../../config/application", () => ({ config: { dataQuery: { baseUrl: "http://query" } } }));
vi.mock("../../../utils/backend-client", () => ({ backendPost: mocks.post, buildBackendHeaders: () => ({}) }));
vi.mock("../store", () => ({ assistantStore: { agent: mocks.agent, findAgent: mocks.agent, session: mocks.session } }));

vi.mock("../../app-builder/access", () => ({ assertAppBuilderAccess: mocks.builderAccess }));
vi.mock("../../../identity/management", () => ({
  assertManagement: mocks.managementAccess,
}));

const { assistantService } = await import("../service");

const id = "11111111-1111-4111-8111-111111111111";
const owner = { domainId: "domain", userId: "editor" };
const credentials = { token: "editor", locale: "en" };
const definition = {
  target: { domainId: owner.domainId, kind: "AGENT", id },
  ownerFacts: { ownerId: "author", state: "PUBLISHED" },
};
const decideBatch = "object-authorization-decide-batch";
const forbidden = { status: 403, code: "OBJECT_FORBIDDEN" };
const reply = (data: unknown) => ({ text: JSON.stringify(data) });

beforeEach(() => {
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "workbench-test-token");
  mocks.builderAccess.mockReset().mockResolvedValue(undefined);
  mocks.managementAccess.mockReset().mockResolvedValue(undefined);
  mocks.session.mockReset().mockResolvedValue({ agent_id: id });
  mocks.agent.mockReset().mockResolvedValue({
    id, domain_id: owner.domainId, owner_id: "author", kind: id, name: "Agent", description: "", icon: null, enabled: true,
    engine: "pi", class_names: [], enabled_mcp_service_ids: [], sort_order: 0,
    system_prompt: "Prompt", skills: [], model_selection: { modelId: null }, execution_user_id: null,
  });
  mocks.post.mockReset().mockImplementation(async (operation: string) => {
    if (operation === decideBatch) return reply({ decisions: [{ allowed: true, code: null, reason: null }] });
    throw new Error(`Unexpected authorization operation: ${operation}`);
  });
});

afterEach(() => { vi.unstubAllEnvs(); });

it.each(["app-builder", "ops-diagnosis"])("admits %s with an object use grant alone", async kind => {
  mocks.agent.mockResolvedValue({ id, domain_id: owner.domainId, owner_id: null, kind, enabled: true });
  const gateRefusal = new HttpError(403, "Management denied", "FORBIDDEN");
  mocks.builderAccess.mockRejectedValue(gateRefusal);
  mocks.managementAccess.mockRejectedValue(gateRefusal);
  await expect(assistantService.admitAgent(id, owner, credentials)).resolves.toMatchObject({ agent: { id } });
  expect(mocks.post).toHaveBeenCalledWith(decideBatch, "http://query/authorization/objects/decide-batch", {
    requests: [{ ...definition, ownerFacts: { ownerId: null, state: "PUBLISHED" }, verb: "USE" }],
  }, expect.anything());
  expect(mocks.builderAccess).not.toHaveBeenCalled();
  expect(mocks.managementAccess).not.toHaveBeenCalled();
});

it.each(["app-builder", "ops-diagnosis"])("refuses %s admission, creation, continuation and preparation after use is revoked", async kind => {
  mocks.agent.mockResolvedValue({ id, domain_id: owner.domainId, owner_id: null, kind, enabled: true });
  mocks.post.mockResolvedValue(reply({ decisions: [{ allowed: false, code: forbidden.code, reason: "Use permission required" }] }));
  const run = { agent: { agentId: id } } as AgentPrepareRequest;
  await expect(assistantService.admitAgent(id, owner, credentials)).rejects.toMatchObject(forbidden);
  await expect(assistantService.create(id, owner, { agentId: id }, credentials)).rejects.toMatchObject(forbidden);
  await expect(assistantService.send(id, id, { message: "Continue" }, owner, credentials, "human")).rejects.toMatchObject(forbidden);
  await expect(assistantService.prepare(run, owner, credentials)).rejects.toMatchObject(forbidden);
  expect(mocks.post).toHaveBeenCalledWith(decideBatch, "http://query/authorization/objects/decide-batch", {
    requests: [{ ...definition, ownerFacts: { ownerId: null, state: "PUBLISHED" }, verb: "USE" }],
  }, expect.anything());
  expect(mocks.builderAccess).not.toHaveBeenCalled();
  expect(mocks.managementAccess).not.toHaveBeenCalled();
});
