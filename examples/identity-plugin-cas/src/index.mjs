import { startIdentityPluginServer } from "@ontomato/identity-plugin-sdk";
import { createCasExamplePlugin } from "./plugin.mjs";

const plugin = createCasExamplePlugin(process.env);
await startIdentityPluginServer(plugin);
