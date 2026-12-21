import { z } from "zod";
import { config } from "../config/application";
import { backendPost } from "../utils/backend-client";

const identityData = z.object({
  id: z.string().trim().min(1),
  loginCode: z.string().nullish(),
  userName: z.string().nullish(),
  roles: z.array(z.string()).nullish(),
  domainId: z.string().trim().min(1).nullish(),
  domainName: z.string().nullish(),
  membershipId: z.string().min(1).nullish().transform(value => value ?? undefined),
  membershipSeq: z.number().int().positive().nullish().transform(value => value ?? undefined),
  interactiveLogin: z.boolean().optional(),
});
const verifiedIdentity = z.object({ success: z.literal(true), data: identityData });
const verifiedApiKeyResponseSchema = verifiedIdentity.extend({
  data: identityData.extend({ domainId: z.string().trim().min(1) }),
});

/** DataRAG owns both online and saved-credential identity; no identity cache. */
export async function verifyCredentialIdentity(
  credential: string,
  kind: "token" | "apiKey",
  signal?: AbortSignal
) {
  signal?.throwIfAborted();
  const path = kind === "token" ? "/sso/verify" : "/sso/verifyByApiKey";
  const response = await backendPost(
    path,
    `${config.dataQuery.baseUrl}${path}`,
    { tk: credential },
    {
      signal,
      headers: { "Content-Type": "application/json", "X-Requested-With": "XMLHttpRequest" },
    }
  );
  const schema = kind === "token" ? verifiedIdentity : verifiedApiKeyResponseSchema;
  return schema.parse(JSON.parse(response.text)).data;
}
