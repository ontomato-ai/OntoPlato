import { describe, expect, it } from "vitest";
import { failedAgentActionOutcome } from "../instance";

describe("agent page action errors", () => {
  it("keeps a structured unsettled-write block distinct from an unknown dispatch outcome", () => {
    const intentId = "22222222-2222-4222-8222-222222222222";
    const blocked = Object.assign(new Error("相同写入尚未结算（原意图 22222222-2222-4222-8222-222222222222）"), {
      code: "GEWU_WRITE_UNSETTLED",
      details: { intentId, state: "unknown", nextStep: "reconcileUnsettledWrite" },
    });
    expect(failedAgentActionOutcome(blocked, "modeling.gewu_writeOntology")).toEqual({
      ok: false,
      reason: "failed",
      operation: "modeling.gewu_writeOntology",
      intentId,
      code: "GEWU_WRITE_UNSETTLED",
      message: blocked.message,
    });
    const unknown = failedAgentActionOutcome(new Error("socket closed after dispatch"), "modeling.gewu_writeOntology");
    expect(unknown).toMatchObject({ ok: false, reason: "failed", operation: "modeling.gewu_writeOntology" });
    expect(unknown).not.toHaveProperty("code");
    expect(unknown).not.toHaveProperty("intentId");
  });
});