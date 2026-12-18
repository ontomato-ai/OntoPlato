import { beforeEach, expect, it, vi } from "vitest";
const stages = vi.hoisted(() => ({ sessions: vi.fn(), dashboards: vi.fn(), homeQueries: vi.fn(), home: vi.fn(), state: vi.fn() }));
vi.mock("../../assistant/cleanup", () => ({ deleteUserAssistantSessions: stages.sessions }));
vi.mock("../../assistant/user-state", () => ({ deleteUserState: stages.state }));
vi.mock("../../../infrastructure/postgres", () => ({
  getPostgresPool: () => ({ query: stages.dashboards }), qualifiedTable: (table: string) => table,
}));
vi.mock("../../platform-home/store", async original => ({
  ...await original<typeof import("../../platform-home/store")>(), deleteUserHomeData: stages.home,
}));
vi.mock("../../../infrastructure/postgres-transaction", () => ({
  transaction: (cleanup: (client: { query: typeof stages.homeQueries }) => Promise<void>) =>
    cleanup({ query: stages.homeQueries }),
}));
vi.mock("../../../logging/logger", () => ({ createLogger: () => ({ error: vi.fn() }) }));
import { cleanupDeletedUsers, cleanupRemovedDomainMember } from "../user-resource-cleanup";
import { withScheduledUserActivity } from "../../assistant/scheduled-activity";
beforeEach(() => { for (const fn of Object.values(stages)) fn.mockReset().mockResolvedValue(undefined);
  stages.dashboards.mockResolvedValueOnce({ rows: [{ present: false }] });
});

it("reports the failed stage and can repeat earlier successful stages", async () => {
  stages.sessions.mockRejectedValueOnce(new Error("runtime unavailable"));
  await expect(cleanupDeletedUsers(["alice"])).rejects.toThrow("runtime unavailable");
  expect(stages.dashboards).not.toHaveBeenCalled();
  await cleanupDeletedUsers(["alice"]);
  expect(stages.sessions).toHaveBeenCalledTimes(2);
  expect(stages.home).toHaveBeenCalledWith("alice");
});

it("waits for already-admitted task creation and holds later admission until cleanup finishes", async () => {
  let release!: () => void;
  const active = withScheduledUserActivity("alice", () => new Promise<void>((resolve) => { release = resolve; }));
  await Promise.resolve();
  const deletion = cleanupDeletedUsers(["alice"]);
  const later = vi.fn(async () => { expect(stages.state).toHaveBeenCalled(); });
  const admission = withScheduledUserActivity("alice", later);
  expect(stages.sessions).not.toHaveBeenCalled();
  release();
  await Promise.all([active, deletion, admission]);
  expect(later).toHaveBeenCalledOnce();
});

it("scopes home cleanup to the removed membership and legacy rows", async () => {
  stages.dashboards.mockReset().mockResolvedValueOnce({ rows: [{ present: true }] });
  await cleanupRemovedDomainMember("team-a", "alice", "M1", 1);
  expect(stages.homeQueries).toHaveBeenCalledWith(
    expect.stringMatching(/INSERT INTO platform_home_removed_memberships[\s\S]+GREATEST/u), ["team-a", "alice", 1],
  );
  for (const table of ["platform_home_preferences", "platform_application_usage"]) {
    expect(stages.homeQueries).toHaveBeenCalledWith(
      expect.stringMatching(new RegExp(`DELETE FROM ${table}[^\n]+membership_seq <= \\$3[\\s\\S]+membership_id=\\$4`, "u")),
      ["team-a", "alice", 1, "M1"],
    );
  }
  expect(stages.dashboards).toHaveBeenLastCalledWith("DELETE FROM dashboards WHERE owner_id=$1 AND domain_id=$2", ["alice", "team-a"]);
  expect(stages.home).not.toHaveBeenCalled();
  expect(stages.sessions).not.toHaveBeenCalled();
  expect(stages.state).not.toHaveBeenCalled();
});
