// 企业开发入口：把企业产品根交给公共 helper。
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { runCli } from "../../ontomato/scripts/dev-command.mjs";

void runCli({
  runtimeDatabase: "data_agent",
  root: resolve(dirname(fileURLToPath(import.meta.url)), ".."),
});
