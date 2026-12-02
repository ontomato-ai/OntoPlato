import "./env";

const [{ createWorkbenchApp, startWorkbench }, { config }] = await Promise.all([
  import("@ontomato/workbench-server/http/create-app"),
  import("@ontomato/workbench-server/config/application"),
]);

const app = createWorkbenchApp();
await startWorkbench(app, config.port);
