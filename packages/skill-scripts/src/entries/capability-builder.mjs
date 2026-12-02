import { pathToFileURL } from "node:url";
import { generationCommand } from "../shared/generation.mjs";

export { generationCommand };

export async function metricViewCommand(args, env = process.env, request = fetch) {
  if (!["test", "source"].includes(args[0])) throw new Error("Commands: test, source");
  return generationCommand(args, env, request);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    console.log(JSON.stringify(await generationCommand(process.argv.slice(2)), null, 2));
  } catch (error) {
    console.error(`✗ ${error instanceof Error ? error.message : String(error)}`);
    process.exit(1);
  }
}
