import { z } from "zod";

export const RETRIEVAL_AGENT_ID = "dd3b91b9-9214-4aa6-9937-fb07fd37b232";
export const TAXIS_PROJECT_AGENT_ID = "dbbe24d1-f22b-4c37-ae5e-0ef281a59bd4";

export const changeProductDomainGrantRequestSchema = z.object({ shared: z.boolean() }).strict();
export const productGrantChangeResponseSchema = z.object({ success: z.literal(true) }).strict();
