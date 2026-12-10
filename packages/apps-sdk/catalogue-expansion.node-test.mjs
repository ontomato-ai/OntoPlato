import assert from "node:assert/strict";
import test from "node:test";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

const require = createRequire(import.meta.url);
const { tsImport } = await import(pathToFileURL(require.resolve("tsx/esm/api")).href);

test("AgentChat catalogue entry declares the required data bindings checked by authoring expansion", async () => {
  const [{ components }, { appsSdkComponentCatalogEntrySchema }, { expandPanelAuthoringMember }, { panelAuthoringMemberSchema }] =
    await Promise.all([
      tsImport("./src/catalogue.ts", import.meta.url),
      tsImport("@ontomato/contracts/apps-sdk", import.meta.url),
      tsImport("@ontomato/contracts/panel-authoring-expansion", import.meta.url),
      tsImport("@ontomato/contracts/panel-authoring", import.meta.url),
    ]);
  const chat = components.find((component) => component.componentId === "AgentChat");
  assert.ok(chat);
  const incomplete = panelAuthoringMemberSchema.parse({ component: "AgentChat", operations: { send: "agentSessions.send" } });
  assert.throws(
    () =>
      expandPanelAuthoringMember("chat", incomplete, {
        state: {},
        components: [appsSdkComponentCatalogEntrySchema.parse({ ...chat, ports: { props: [], events: [], slots: [] } })],
        typeTable: { objectTypes: {}, resultSchemas: {} },
      }),
    (error) => {
      for (const name of ["candidates", "history", "reply", "taskSnapshot", "taskProcess", "runArtifacts"]) {
        assert.ok(error.message.includes(name), error.message);
      }
      return error.message.includes("explicit projection");
    },
  );
});
