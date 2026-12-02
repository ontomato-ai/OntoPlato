import { fileURLToPath } from "node:url";

/** Product root: the repository root (or /app inside the image), where .env and runtime data live. */
export const productRoot = fileURLToPath(new URL("../../../", import.meta.url));
