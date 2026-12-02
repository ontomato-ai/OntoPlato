import { randomUUID } from "node:crypto";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DIAGNOSIS_AGENT_ID } from "@ontomato/contracts/ops-diagnosis";
import { RETRIEVAL_AGENT_ID } from "@ontomato/contracts/product-governance";
import { configureI18n } from "../../../i18n";
import { en, enLocaleMeta } from "../../../i18n/locales/en";

const mocks = vi.hoisted(() => ({
  findAgent: vi.fn(),
  opsDiagnosis: vi.fn(),
  decideObjects: vi.fn(),
}));

vi.mock("../store", () => ({
  assistantStore: {
    findAgent: mocks.findAgent,
    opsDiagnosis: mocks.opsDiagnosis,
  },
}));

vi.mock("../../product-governance/authorization", () => ({
  decideObjects: mocks.decideObjects,
  readObjectRanges: vi.fn(),
  retireObject: vi.fn(),
  writeFirstPublication: vi.fn(),
}));

import { checkedDelegationTargets } from "../definitions";
import { AgentDefinitionFieldError } from "../definition-form-schema";

configureI18n({
  defaultLocale: "en",
  appTextLocale: "en",
  languageSwitchEnabled: true,
  packs: {
    en: { messages: en, ...enLocaleMeta },
    "zh-CN": {
      ...enLocaleMeta,
      messages: {
        ...en,
        "panels.agentDefinition.retrievalName": "取数员",
        "panels.agentForm.delegationTargetUseDenied": "您没有{agent}的使用权，无法加入可派活名单",
        "panels.agentForm.delegationTargetUnavailable": "所选可派活目标不存在或不可用",
        "panels.agentForm.delegationTargetFallbackName": "该智能体",
      } as typeof en,
    },
  },
});

describe("checkedDelegationTargets", () => {
  const owner = { userId: "editor-1", domainId: "domain-a" };
  const workbenchTargetId = randomUUID();
  const privateTargetId = randomUUID();

  beforeEach(() => {
    vi.clearAllMocks();
    mocks.findAgent.mockImplementation(async (id: string) => {
      if (id === workbenchTargetId) {
        return { id, domain_id: owner.domainId, kind: "regular", name: "Assistant", owner_id: null };
      }
      if (id === privateTargetId) {
        return { id, domain_id: owner.domainId, kind: id, name: "Secret Private Agent", owner_id: "other-user" };
      }
      return undefined;
    });
    mocks.opsDiagnosis.mockResolvedValue({
      id: randomUUID(),
      domain_id: owner.domainId,
      kind: "ops-diagnosis",
      name: "Operations diagnosis",
      owner_id: null,
    });
  });

  it("allows adding workbench, ontology retriever, and observe diagnosis targets when editor holds USE", async () => {
    mocks.decideObjects.mockImplementation(async (requests: unknown[]) =>
      requests.map(() => ({ allowed: true })),
    );
    await expect(
      checkedDelegationTargets(
        [
          { providerId: "workbench", agentId: workbenchTargetId },
          { providerId: "ontology", agentId: RETRIEVAL_AGENT_ID },
          { providerId: "observe", agentId: DIAGNOSIS_AGENT_ID },
        ],
        null,
        owner,
        { token: "editor-token", locale: "zh-CN" },
      ),
    ).resolves.toBeUndefined();
    expect(mocks.decideObjects).toHaveBeenCalledTimes(1);
    expect(mocks.decideObjects.mock.calls[0]?.[0]).toHaveLength(6);
  });

  it("rejects adding retriever when editor lacks USE permission with field-level 403 error", async () => {
    mocks.decideObjects.mockResolvedValue([
      { allowed: false, code: "OBJECT_FORBIDDEN", reason: "Denied" },
      { allowed: true },
    ]);
    const error = await checkedDelegationTargets(
      [{ providerId: "ontology", agentId: RETRIEVAL_AGENT_ID }],
      [],
      owner,
      { token: "editor-token", locale: "zh-CN" },
    ).catch(e => e);

    expect(error).toBeInstanceOf(AgentDefinitionFieldError);
    expect(error).toMatchObject({
      status: 403,
      code: "DELEGATION_TARGET_FORBIDDEN",
      message: "您没有取数员的使用权，无法加入可派活名单",
      errors: [{ field: "/delegationTargets", code: "invalid_option", message: "您没有取数员的使用权，无法加入可派活名单" }],
    });
  });

  it("does not leak private agent names when editor lacks both USE and VIEW", async () => {
    mocks.decideObjects.mockResolvedValue([
      { allowed: false, code: "OBJECT_FORBIDDEN", reason: "Denied" },
      { allowed: false, code: "OBJECT_FORBIDDEN", reason: "Denied" },
    ]);
    const error = await checkedDelegationTargets(
      [{ providerId: "workbench", agentId: privateTargetId }],
      null,
      owner,
      { token: "editor-token", locale: "zh-CN" },
    ).catch(e => e);

    expect(error).toBeInstanceOf(AgentDefinitionFieldError);
    expect(error).toMatchObject({
      status: 403,
      code: "DELEGATION_TARGET_FORBIDDEN",
      message: "您没有该智能体的使用权，无法加入可派活名单",
    });
    expect(error.message).not.toContain("Secret Private Agent");
  });

  it("rejects unknown providers, invalid UUIDs, missing workbench agents, and non-retriever ontology IDs", async () => {
    for (const target of [
      { providerId: "unknown", agentId: randomUUID() },
      { providerId: "workbench", agentId: "not-a-uuid" },
      { providerId: "workbench", agentId: randomUUID() },
      { providerId: "ontology", agentId: "action-creation" },
      { providerId: "observe", agentId: "wrong-id" },
    ]) {
      await expect(
        checkedDelegationTargets([target], [], owner, { token: "editor-token", locale: "en" }),
      ).rejects.toMatchObject({
        status: 400,
        code: "INVALID_REQUEST",
        errors: [{ field: "/delegationTargets", code: "target_unavailable" }],
      });
    }
    expect(mocks.decideObjects).not.toHaveBeenCalled();
  });

  it("skips authorization checks when unchanged, shrinking, clearing, or switching to empty list", async () => {
    const existing = [
      { providerId: "ontology", agentId: RETRIEVAL_AGENT_ID },
      { providerId: "workbench", agentId: workbenchTargetId },
    ];
    await checkedDelegationTargets(existing, existing, owner, { token: "editor-token" });
    await checkedDelegationTargets([existing[0]], existing, owner, { token: "editor-token" });
    await checkedDelegationTargets([], existing, owner, { token: "editor-token" });
    await checkedDelegationTargets(null, existing, owner, { token: "editor-token" });
    await checkedDelegationTargets(undefined, existing, owner, { token: "editor-token" });
    expect(mocks.decideObjects).not.toHaveBeenCalled();
  });
});
