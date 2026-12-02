import { afterEach, expect, it, vi } from "vitest";
import { enterpriseIdentity } from "../identity";

afterEach(() => { vi.unstubAllGlobals(); });
it("restores a scheduled test actor from its internal API Key and checks the persisted domain", async () => {
  const fetch = vi.fn(async () => Response.json({ success:true, data:{id:"alice",domainId:"sales"} }));
  vi.stubGlobal("fetch",fetch);
  await expect(enterpriseIdentity.resolveAutotestActor({apiKey:"internal-test-key",domainId:"sales"})).resolves.toEqual({userId:"alice",domainId:"sales"});
  expect(fetch).toHaveBeenCalledWith(expect.stringMatching(/\/sso\/verifyByApiKey$/),expect.objectContaining({body:JSON.stringify({tk:"internal-test-key"})}));
  await expect(enterpriseIdentity.resolveAutotestActor({apiKey:"internal-test-key",domainId:"another-domain"})).rejects.toThrow("does not match");
});
it("does not derive a test actor from a declared user or domain without a credential", async () => {
  await expect(enterpriseIdentity.resolveAutotestActor({domainId:"sales"})).rejects.toThrow("credential");
});
