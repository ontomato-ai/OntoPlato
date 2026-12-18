import { describe, expect, it, vi } from "vitest";
import type { PlatformEventPage } from "@ontomato/contracts/platform-identity";
import { consumePlatformEvents, startPlatformEventConsumer } from "../platform-event-consumer";

vi.mock("../../../logging/logger", () => ({ createLogger: () => ({ error: vi.fn() }) }));

const accountEvent = (sequence: string) => ({
  sequence,
  type: "account.deleted" as const,
  userId: `user-${sequence}`,
  occurredAt: "2026-12-02T00:00:00Z",
});

const domainEvent = (sequence: string, domainId = `domain-${sequence}`) => ({
  sequence,
  type: "domain.deleted" as const,
  domainId,
  domainName: `Domain ${sequence}`,
  actorId: "superAdmin",
  actorLoginCode: "superAdmin",
  occurredAt: "2026-12-02T00:00:00Z",
});

describe("platform event consumer delivery", () => {
  it("stops at failure and replays only unacknowledged account and domain events after restart", async () => {
    let cursor = "0";
    const cleanupUsers = vi.fn(async (users: readonly string[]) => {
      if (users[0] === "user-2") throw new Error("runtime unavailable");
    });
    const cleanupDomain = vi.fn(async (domainId: string) => {
      if (domainId === "domain-3") throw new Error("runtime domain delete unavailable");
    });
    const events = [accountEvent("1"), accountEvent("2"), domainEvent("3"), domainEvent("4")];
    const deps = {
      readCursor: async () => cursor,
      saveCursor: async (value: string) => { cursor = value; },
      readEvents: async (after: string): Promise<PlatformEventPage> => ({
        events: events.filter((e) => BigInt(e.sequence) > BigInt(after)),
        nextCursor: "4",
        hasMore: false,
      }),
      cleanupUsers,
      cleanupDomain,
      cleanupDomainMember: vi.fn(),
    };

    await expect(consumePlatformEvents(deps)).rejects.toThrow("runtime unavailable");
    expect(cursor).toBe("1");
    expect(cleanupUsers.mock.calls.map(([users]) => users)).toEqual([["user-1"], ["user-2"]]);
    expect(cleanupDomain).not.toHaveBeenCalled();

    cleanupUsers.mockImplementation(async () => {});
    await expect(consumePlatformEvents(deps)).rejects.toThrow("runtime domain delete unavailable");
    expect(cursor).toBe("2");
    expect(cleanupDomain.mock.calls).toEqual([["domain-3"]]);

    cleanupDomain.mockImplementation(async () => {});
    await consumePlatformEvents(deps);
    expect(cursor).toBe("4");
    expect(cleanupDomain.mock.calls).toEqual([["domain-3"], ["domain-3"], ["domain-4"]]);
  });

  it("repeats completed cleanup if cursor persistence failed", async () => {
    const cleanupDomain = vi.fn(async () => {});
    const saveCursor = vi.fn().mockRejectedValueOnce(new Error("database unavailable")).mockResolvedValue(undefined);
    const deps = {
      readCursor: async () => "0",
      saveCursor,
      cleanupUsers: vi.fn(async () => {}),
      cleanupDomain,
      cleanupDomainMember: vi.fn(),
      readEvents: async (): Promise<PlatformEventPage> => ({
        events: [domainEvent("9007199254740993", "d-big")],
        nextCursor: "9007199254740993",
        hasMore: false,
      }),
    };
    await expect(consumePlatformEvents(deps)).rejects.toThrow("database unavailable");
    await consumePlatformEvents(deps);
    expect(cleanupDomain).toHaveBeenCalledTimes(2);
    expect(saveCursor).toHaveBeenLastCalledWith("9007199254740993");
  });

  it("drains pages immediately and rejects a page that could skip an event", async () => {
    const readEvents = vi.fn()
      .mockResolvedValueOnce({ events: [accountEvent("2")], nextCursor: "2", hasMore: true })
      .mockResolvedValueOnce({ events: [domainEvent("4")], nextCursor: "4", hasMore: false });
    const saveCursor = vi.fn();
    const cleanupUsers = vi.fn();
    const cleanupDomain = vi.fn();
    const deps = { readCursor: async () => "0", readEvents, saveCursor, cleanupUsers, cleanupDomain, cleanupDomainMember: vi.fn() };
    await consumePlatformEvents(deps);
    expect(readEvents.mock.calls.map(([after]) => after)).toEqual(["0", "2"]);
    expect(cleanupUsers).toHaveBeenCalledWith(["user-2"]);
    expect(cleanupDomain).toHaveBeenCalledWith("domain-4");

    readEvents.mockResolvedValue({ events: [accountEvent("2")], nextCursor: "9", hasMore: false });
    cleanupUsers.mockClear();
    await expect(consumePlatformEvents(deps)).rejects.toThrow("cursor");
    expect(cleanupUsers).not.toHaveBeenCalled();
  });

  it("does not overlap polls and resumes after fetch failure", async () => {
    vi.useFakeTimers();
    let release!: (page: PlatformEventPage) => void;
    const readEvents = vi.fn().mockRejectedValueOnce(new Error("offline"))
      .mockImplementationOnce(() => new Promise<PlatformEventPage>((resolve) => { release = resolve; }));
    const stop = startPlatformEventConsumer({
      readCursor: async () => "0",
      saveCursor: vi.fn(),
      cleanupUsers: vi.fn(),
      cleanupDomain: vi.fn(),
      cleanupDomainMember: vi.fn(),
      readEvents,
    });
    try {
      await vi.advanceTimersByTimeAsync(30_000);
      expect(readEvents).toHaveBeenCalledTimes(2);
      await vi.advanceTimersByTimeAsync(60_000);
      expect(readEvents).toHaveBeenCalledTimes(2);
      release({ events: [], nextCursor: "0", hasMore: false });
      await stop();
      await vi.advanceTimersByTimeAsync(60_000);
      expect(readEvents).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });
});

it("acknowledges member removal only after scoped cleanup succeeds", async () => {
  const event = { sequence: "1", type: "member.removed" as const, domainId: "team", userId: "alice", membershipId: "M1", membershipSeq: 17,
    occurredAt: "2026-12-02T00:00:00Z" };
  const cleanupDomainMember = vi.fn().mockRejectedValueOnce(new Error("database unavailable")).mockResolvedValue(undefined);
  const saveCursor = vi.fn((_cursor: string) => expect(cleanupDomainMember).toHaveBeenCalledTimes(2));
  const deps = { readCursor: async () => "0", saveCursor: async (cursor: string) => { saveCursor(cursor); },
    readEvents: async () => ({ events: [event], nextCursor: "1", hasMore: false }),
    cleanupUsers: vi.fn(), cleanupDomain: vi.fn(), cleanupDomainMember };
  await expect(consumePlatformEvents(deps)).rejects.toThrow("database unavailable");
  expect(saveCursor).not.toHaveBeenCalled();
  await consumePlatformEvents(deps);
  expect(cleanupDomainMember.mock.calls).toEqual([["team", "alice", "M1", 17], ["team", "alice", "M1", 17]]);
  expect(saveCursor).toHaveBeenCalledWith("1");
  expect(deps.cleanupUsers).not.toHaveBeenCalled();
  expect(deps.cleanupDomain).not.toHaveBeenCalled();
});


it("replays the exact removed membership when cursor persistence fails after cleanup", async () => {
  const event = { sequence: "1", type: "member.removed" as const, domainId: "team", userId: "alice", membershipId: "M1", membershipSeq: 17,
    occurredAt: "2026-12-02T00:00:00Z" };
  const cleanupDomainMember = vi.fn().mockResolvedValue(undefined);
  const saveCursor = vi.fn().mockRejectedValueOnce(new Error("cursor unavailable")).mockResolvedValue(undefined);
  const deps = { readCursor: async () => "0", saveCursor,
    readEvents: async () => ({ events: [event], nextCursor: "1", hasMore: false }),
    cleanupUsers: vi.fn(), cleanupDomain: vi.fn(), cleanupDomainMember };
  await expect(consumePlatformEvents(deps)).rejects.toThrow("cursor unavailable");
  expect(cleanupDomainMember.mock.calls).toEqual([["team", "alice", "M1", 17]]);
  expect(cleanupDomainMember.mock.invocationCallOrder[0]).toBeLessThan(saveCursor.mock.invocationCallOrder[0]);
  await consumePlatformEvents(deps);
  expect(cleanupDomainMember.mock.calls).toEqual([["team", "alice", "M1", 17], ["team", "alice", "M1", 17]]);
  expect(saveCursor.mock.calls).toEqual([["1"], ["1"]]);
});
