import { fileURLToPath } from "node:url";

/** 企业包携带的只读默认资源根：prompts/、skills/、data/{echart,knowledge,skills}/。 */
export const enterpriseResourceRoot = fileURLToPath(new URL("../resources/", import.meta.url));
