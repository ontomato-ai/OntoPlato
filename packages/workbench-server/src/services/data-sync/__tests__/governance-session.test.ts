import { createHmac } from "node:crypto";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const engine = vi.hoisted(() => ({ query: vi.fn() }));
vi.mock("../../../infrastructure/data-engine-postgres", () => ({
  getDataEnginePool: () => engine,
}));

import {
  clearGovernanceSessionCache,
  governanceSession,
  platformAssertion,
  platformDomainAdmin,
} from "../governance-session";

const SECRET = "unit-test-domain-admin-secret";

function decodePayload(assertion: string): Record<string, unknown> {
  const [payload] = assertion.split(".");
  return JSON.parse(Buffer.from(payload!, "base64url").toString("utf8")) as Record<string, unknown>;
}

beforeEach(() => {
  engine.query.mockReset();
  process.env.DATAGOV_API_URL = "http://governance.example";
  process.env.DATAGOV_ASSERTION_SECRET = SECRET;
  clearGovernanceSessionCache();
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete process.env.DATAGOV_API_URL;
  delete process.env.DATAGOV_ASSERTION_SECRET;
  delete process.env.DATA_ENGINE_DATABASE_URL;
  clearGovernanceSessionCache();
});

describe("platform domain-admin governance assertions", () => {
  it("signs an explicit domain-admin fact without claiming global platform admin", () => {
    const owner = { domainId: "734690161450000", userId: "734690161450006" };
    const assertion = platformAssertion(owner, true);
    const [payload, expires, signature] = assertion.split(".");
    expect(createHmac("sha256", SECRET).update(`${payload}.${expires}`).digest("hex")).toBe(signature);
    expect(decodePayload(assertion)).toMatchObject({
      sub: `${owner.domainId}:${owner.userId}`,
      domainId: owner.domainId,
      platformAdmin: false,
      domainAdmin: true,
    });
    expect(decodePayload(platformAssertion(owner)).domainAdmin).toBe(false);
  });

  it("reads the active domain-admin fact from platform membership and fails closed on lookup errors", async () => {
    const owner = { domainId: "domain-1", userId: "user-1" };
    engine.query.mockResolvedValueOnce({ rows: [{ admin: 1 }] });
    await expect(platformDomainAdmin(owner)).resolves.toBe(true);
    expect(engine.query.mock.calls[0]?.[1]).toEqual(["domain-1", "user-1"]);

    engine.query.mockResolvedValueOnce({ rows: [] });
    await expect(platformDomainAdmin(owner)).resolves.toBe(false);
    engine.query.mockRejectedValueOnce(new Error("database unavailable"));
    await expect(platformDomainAdmin(owner)).resolves.toBe(false);
  });

  it("sends the domain-admin claim to the governance platform session exchange", async () => {
    engine.query.mockResolvedValue({ rows: [{ admin: 1 }] });
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ access_token: "token-1", project_id: 2 }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ access_token: "token-2", project_id: 2 }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const session = await governanceSession({ domainId: "734690161450000", userId: "734690161450006" });
    expect(session.projectId).toBe(2);
    const assertion = JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body)).assertion as string;
    expect(decodePayload(assertion)).toMatchObject({
      sub: "734690161450000:734690161450006",
      platformAdmin: false,
      domainAdmin: true,
    });
  });
});
