import { beforeEach, expect, it, vi } from "vitest";
import { platformHomeStore } from "../store";

const { query, connect, release } = vi.hoisted(() => ({
  query: vi.fn(), connect: vi.fn(), release: vi.fn(),
}));
vi.mock("../../../infrastructure/postgres", () => ({
  getPostgresPool: () => ({ query, connect }),
  qualifiedTable: (name: string) => name,
}));

const owner = { domainId: "team", userId: "alice", membershipId: "M2" };
const emptyBoards = { panelIds: [], selectedPanelId: null };
const oldBoards = { panelIds: ["old-board"], selectedPanelId: "old-board" };
const newBoards = { panelIds: ["new-board"], selectedPanelId: "new-board" };

beforeEach(() => {
  vi.resetAllMocks();
  connect.mockResolvedValue({ query, release });
});

it("resets stale preferences under the row lock before adding a board for the new membership", async () => {
  query.mockResolvedValueOnce({}).mockResolvedValueOnce({}).mockResolvedValueOnce({
    rows: [{ membership_id: "M1", personal_boards: oldBoards }],
  });
  const change = vi.fn(() => {
    expect(query.mock.calls[3]).toEqual([
      expect.stringMatching(/SET personal_boards=DEFAULT, favorites=DEFAULT, pinned_objects=DEFAULT,\s+pinned_sessions=DEFAULT, home_panel_id=NULL, membership_id=\$3/u),
      ["team", "alice", "M2"],
    ]);
    return newBoards;
  });
  expect(await platformHomeStore.changePersonalBoards(owner, change)).toEqual(newBoards);
  expect(change).toHaveBeenCalledWith(emptyBoards);
  expect(query.mock.calls[2]).toEqual([
    expect.stringMatching(/SELECT membership_id, personal_boards .* FOR UPDATE/u), ["team", "alice"],
  ]);
  expect(query.mock.calls[4]).toEqual([
    expect.stringContaining("SET personal_boards=$3::jsonb, membership_id=COALESCE($4,membership_id)"),
    ["team", "alice", JSON.stringify(newBoards), "M2"],
  ]);
  expect(query).toHaveBeenLastCalledWith("COMMIT");
});

it("keeps legacy boards readable and stamps them even when the board selection stays the same", async () => {
  const row = { membership_id: null, personal_boards: oldBoards };
  query.mockResolvedValueOnce({ rows: [row] });
  expect(await platformHomeStore.personalBoards(owner)).toEqual(oldBoards);

  query.mockResolvedValueOnce({}).mockResolvedValueOnce({}).mockResolvedValueOnce({ rows: [row] });
  expect(await platformHomeStore.changePersonalBoards(owner, current => current)).toEqual(oldBoards);
  expect(query.mock.calls.slice(4)).toEqual([
    [expect.stringContaining("SET personal_boards=$3::jsonb, membership_id=COALESCE($4,membership_id)"),
      ["team", "alice", JSON.stringify(oldBoards), "M2"]],
    ["COMMIT"],
  ]);
});
