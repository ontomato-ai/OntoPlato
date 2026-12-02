import "./env";

const { runOfflineAgentsAndSkillsCli } = await import(
  "@ontomato/workbench-server/offline-upgrade/agents-and-skills"
);

await runOfflineAgentsAndSkillsCli(process.argv.slice(2));
