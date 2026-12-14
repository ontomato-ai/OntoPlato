import { readdirSync, readFileSync } from "node:fs";
import { builtinApplicationSchema } from "@ontomato/contracts/platform-identity";

const directory = new URL("../../../../../data-engine-core/src/main/resources/applications/", import.meta.url);

export function readBuiltinApplication(id: string) {
  return builtinApplicationSchema.parse(JSON.parse(readFileSync(new URL(`${id}.json`, directory), "utf8")));
}

export function readBuiltinApplications() {
  return readdirSync(directory)
    .filter(file => file.endsWith(".json"))
    .map(file => readBuiltinApplication(file.slice(0, -5)));
}
