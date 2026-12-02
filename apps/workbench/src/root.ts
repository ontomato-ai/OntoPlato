import { fileURLToPath } from "node:url";

/** Product root: the repository root locally, and /app inside the container image. .env and runtime data/ live here. */
export const productRoot = fileURLToPath(new URL("../../../", import.meta.url));
