import { beforeEach, expect, it, vi } from "vitest";
import { platformHomeStore } from "../store";

const { query, connect, release } = vi.hoisted(() => ({
  query: vi.fn(), connect: vi.fn(), release: vi.fn(),
}));
vi.mock("../../../infrastructure/postgres", () => ({
  getPostgresPool: () => ({ query, connect }),
  qualifiedTable: (name: string) => name,
}));

const owner = { domainId: "team", userId: "alice", membershipId: "M2", membershipSeq: 2 };
const emptyBoards = { panelIds: [], selectedPanelId: null };
const oldBoards = { panelIds: ["old-board"], selectedPanelId: "old-board" };
const newBoards = { panelIds: ["new-board"], selectedPanelId: "new-board" };

beforeEach(() => {
  vi.resetAllMocks();
  connect.mockResolvedValue({ query, release });
  query.mockImplementation(async (sql: string) => sql.includes("AS stale") ? { rows: [{ stale: false }] } : {});
});

it("resets stale favorites, pins and the Home panel when a newer member changes boards", async () => {
  query.mockImplementation(async (sql: string) => {
    if (sql.includes("AS stale")) return { rows: [{ stale: false }] };
    if (sql.includes("FOR UPDATE")) return { rows: [{ matches: false, value: oldBoards }] };
    return {};
  });
  const change = vi.fn(() => newBoards);
  expect(await platformHomeStore.changePersonalBoards(owner, change)).toEqual(newBoards);
  expect(change).toHaveBeenCalledWith(emptyBoards);
  expect(query).toHaveBeenCalledWith(
    expect.stringMatching(/UPDATE platform_home_preferences SET .*favorites=.*pinned_objects=.*pinned_sessions=.*home_panel_id=NULL/u),
    ["team", "alice", "M2", 2, JSON.stringify(newBoards)],
  );
});

it("stamps matched legacy boards even when the selection stays the same", async () => {
  query.mockImplementation(async (sql: string) => {
    if (sql.includes("AS stale")) return { rows: [{ stale: false }] };
    if (sql.includes("FOR UPDATE")) return { rows: [{ matches: true, needs_stamp: true, value: oldBoards }] };
    return {};
  });
  expect(await platformHomeStore.changePersonalBoards(owner, current => current)).toEqual(oldBoards);
  expect(query).toHaveBeenCalledWith(
    expect.stringContaining("membership_seq=COALESCE($4,membership_seq)"),
    ["team", "alice", "M2", 2, JSON.stringify(oldBoards)],
  );
});

it("rejects all Home writes when the membership fence fails, before invoking a board mutation", async () => {
  query.mockResolvedValue({ rows: [{ stale: true }] });
  const departed = { ...owner, membershipId: "M1", membershipSeq: 1 };
  const change = vi.fn();
  for (const write of [
    () => platformHomeStore.changePersonalBoards(departed, change),
    () => platformHomeStore.saveFavorites(departed, []),
    () => platformHomeStore.recordApplicationOpen(departed, "home"),
  ]) {
    await expect(write()).rejects.toMatchObject({ status: 403, code: "DOMAIN_MEMBER_REQUIRED" });
  }
  expect(change).not.toHaveBeenCalled();
  expect(query.mock.calls.some(([sql]) => /^(INSERT|UPDATE|DELETE)/u.test(sql))).toBe(false);
});

it.each([undefined, 0, -1, 1.5])("rejects every Home write with membership sequence %s", async membershipSeq => {
  const member = { domainId: owner.domainId, userId: owner.userId, membershipId: owner.membershipId };
  const unsequenced = membershipSeq === undefined ? member : { ...member, membershipSeq };
  const change = vi.fn();
  for (const write of [
    () => platformHomeStore.changePersonalBoards(unsequenced, change),
    () => platformHomeStore.saveFavorites(unsequenced, []),
    () => platformHomeStore.savePinnedObjects(unsequenced, []),
    () => platformHomeStore.savePinnedSessions(unsequenced, []),
    () => platformHomeStore.recordApplicationOpen(unsequenced, "home"),
  ]) {
    await expect(write()).rejects.toMatchObject({ status: 403, code: "DOMAIN_MEMBER_REQUIRED" });
  }
  expect(change).not.toHaveBeenCalled();
  expect(connect).not.toHaveBeenCalled();
});
