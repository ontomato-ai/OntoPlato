import path from "node:path";
import dotenv from "dotenv";
import { productRoot } from "./root";

// First import of the entrypoint: evaluated before any module reads config. Loads only product-root .env;
// dotenv does not overwrite existing process environment variables.
dotenv.config({ path: path.join(productRoot, ".env") });
