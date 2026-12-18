import { beforeEach, describe, expect, it, vi } from "vitest";
import { backendPost } from "../../../utils/backend-client";
import { currentDefinitionAccess } from "../access";

vi.mock("../../../utils/backend-client", () => ({
  backendPost: vi.fn(),
  buildBackendHeaders: vi.fn(),
}));
vi.mock("../../../config/application", () => ({ config: { dataQuery: { baseUrl: "http://java" } } }));
vi.mock("../../../config/environment", () => ({ environment: { agentRuntime: () => ({ queryServiceToken: "workbench" }) } }));

const ownerDomain = "domain";
const credentials = { token: "member" };

beforeEach(() => {
  vi.resetAllMocks();
});

describe("current definition access", () => {
  it("checks a built-in row for USE and does not request EDIT", async () => {
    const builtin = { id: "builtin-product-example", domainId: null, ownerId: null };
    const denied = { allowed: false, code: "OBJECT_FORBIDDEN", reason: "No permission" };
    vi.mocked(backendPost).mockResolvedValue({ text: JSON.stringify({ decisions: [denied] }) } as Awaited<ReturnType<typeof backendPost>>);
    const access = await currentDefinitionAccess("panel", [builtin], ownerDomain, credentials);
    expect(access).toEqual({ decisions: [denied], editable: new Set() });
    expect(backendPost).toHaveBeenCalledWith("object-authorization-decide-batch", expect.any(String), {
      requests: [{ target: { id: builtin.id, domainId: ownerDomain, kind: "PANEL" },
        ownerFacts: { ownerId: null, state: "PUBLISHED" }, verb: "USE" }],
    }, expect.anything());
  });

  it("does not infer fixed admission from a domain object's ID", async () => {
    const denied = { allowed: false, code: "OBJECT_FORBIDDEN", reason: "No permission" };
    vi.mocked(backendPost).mockResolvedValue({ text: JSON.stringify({ decisions: [{ allowed: true }, denied, { allowed: true }] }) } as Awaited<ReturnType<typeof backendPost>>);
    const fixed = { id: "builtin-product-fixed", domainId: null, ownerId: null };
    const domain = { id: "builtin-product-domain", domainId: ownerDomain, ownerId: "author" };
    const access = await currentDefinitionAccess("projection", [fixed, domain], ownerDomain, credentials);
    expect(access).toEqual({ decisions: [{ allowed: true }, denied], editable: new Set([domain.id]) });
    const target = { id: domain.id, domainId: ownerDomain, kind: "PROJECTION" };
    const ownerFacts = { ownerId: "author", state: "PUBLISHED" };
    expect(backendPost).toHaveBeenCalledTimes(1);
    expect(backendPost).toHaveBeenCalledWith("object-authorization-decide-batch", expect.any(String), {
      requests: [
        { target: { id: fixed.id, kind: "PROJECTION", domainId: ownerDomain },
          ownerFacts: { ownerId: null, state: "PUBLISHED" }, verb: "USE" },
        { target, ownerFacts, verb: "USE" },
        { target, ownerFacts, verb: "EDIT" },
      ],
    }, expect.anything());
  });

  it("does not turn a query runtime grant into ordinary builtin use", async () => {
    const builtin = { id: "builtin-product-example", domainId: null, ownerId: null };
    await expect(currentDefinitionAccess("panel", [builtin], ownerDomain, { token: "oq.runtime.grant" }))
      .rejects.toMatchObject({ status: 401 });
    expect(backendPost).not.toHaveBeenCalled();
  });

  it("forwards real DRAFT status instead of hardcoding PUBLISHED", async () => {
    vi.mocked(backendPost).mockResolvedValue({
      text: JSON.stringify({ decisions: [{ allowed: true }, { allowed: true }] }),
    } as Awaited<ReturnType<typeof backendPost>>);
    const draft = { id: "panel-draft", domainId: ownerDomain, ownerId: "author", status: "DRAFT", coauthorIds: ["co-1"] };
    await currentDefinitionAccess("panel", [draft], ownerDomain, credentials);
    expect(backendPost).toHaveBeenCalledWith("object-authorization-decide-batch", expect.any(String), {
      requests: [
        {
          target: { id: "panel-draft", domainId: ownerDomain, kind: "PANEL" },
          ownerFacts: { ownerId: "author", state: "DRAFT", coauthorIds: ["co-1"] },
          verb: "USE",
        },
        {
          target: { id: "panel-draft", domainId: ownerDomain, kind: "PANEL" },
          ownerFacts: { ownerId: "author", state: "DRAFT", coauthorIds: ["co-1"] },
          verb: "EDIT",
        },
      ],
    }, expect.anything());
  });
});
