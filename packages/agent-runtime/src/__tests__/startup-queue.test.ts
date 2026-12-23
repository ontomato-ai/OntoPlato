import { expect, it } from "vitest";
import { Semaphore } from "../semaphore";

it("bounds simultaneous startup work and releases capacity after failures", async () => {
  const queue = new Semaphore(2, 20);
  let active = 0;
  let maximum = 0;
  const results = await Promise.allSettled(Array.from({ length: 15 }, (_, index) => queue.run(async () => {
    active++;
    maximum = Math.max(maximum, active);
    await new Promise(resolve => setImmediate(resolve));
    active--;
    if (index === 0) throw new Error("Startup failed");
    return index;
  })));
  expect(maximum).toBe(2);
  expect(results.filter(result => result.status === "fulfilled")).toHaveLength(14);
  await expect(queue.run(async () => "ready")).resolves.toBe("ready");
});

it("cancels a queued startup without launching it and refuses an overflowing queue", async () => {
  const queue = new Semaphore(1, 1);
  let finish!: () => void;
  const active = queue.run(() => new Promise<void>(resolve => { finish = resolve; }));
  const controller = new AbortController();
  let launched = false;
  const cancelled = queue.run(async () => { launched = true; }, controller.signal);
  const rejection = expect(cancelled).rejects.toThrow("Cancelled");
  await expect(queue.run(async () => {})).rejects.toMatchObject({ status: 429, code: "RUNTIME_CAPACITY_BUSY" });
  controller.abort(new Error("Cancelled"));
  await rejection;
  const next = queue.run(async () => "next");
  finish();
  await active;
  await expect(next).resolves.toBe("next");
  expect(launched).toBe(false);
});
