import { startIdentityPluginServer } from "@ontomato/identity-plugin-sdk";
import { createStandardLdapPlugin } from "./plugin.mjs";

const plugin = createStandardLdapPlugin(process.env);
await startIdentityPluginServer(plugin);
