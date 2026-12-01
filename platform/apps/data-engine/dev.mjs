// The shared JVM launcher synchronizes staged defaults before Spring starts. A root .env is required.
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { mavenWrapper, runDevJava } from "../../../ontomato/scripts/data-engine/dev-java.mjs";
import { describe } from "./build.mjs";

const app = describe();
runDevJava({
  app,
  appDir: dirname(fileURLToPath(import.meta.url)),
  wrapper: mavenWrapper(resolve(app.repoRoot, "../ontomato")),
  profiles: [],
});
