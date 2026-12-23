import { afterEach, expect, it, vi } from "vitest";
import { cleanupPiRuns, startPiSession, startPresentationCallback } from "./fixtures/pi-runtime-run";

afterEach(cleanupPiRuns);

// Opt-in runtime baseline with real PI processes and a deterministic local model endpoint.
// It measures runtime coordination, not provider capacity or business-query correctness.
it.each([1, 5, 15])("resumes %i concurrent conversations without extra model calls while waiting", async concurrency => {
  let viewing = false;
  const presentation = await startPresentationCallback(() => viewing
    ? { status: "observed", reason: "current_display", current: { known: true, observedAt: new Date().toISOString(), target: null } }
    : { status: "observed", reason: "view_unavailable", current: { known: false, reason: "view_unavailable" } });
  const sessions = await Promise.all(Array.from({ length: concurrency }, () => startPiSession({
    language: "en", presentationCallback: presentation.callback,
    gateway: (_request, index) => index === 0
      ? { kind: "tool", id: "observe-once", name: "observe_display", args: {} }
      : { kind: "answer", text: "Resumed successfully." },
  })));
  const work = sessions.map(session => session.runTurn("Observe the page and finish."));
  await vi.waitFor(() => expect(presentation.calls.length).toBeGreaterThanOrEqual(concurrency), { timeout: 30000 });
  expect(sessions.every(session => session.finishes.length === 0 && session.requests.length === 1)).toBe(true);
  viewing = true;
  const results = await Promise.all(work);
  expect(sessions.every(session => session.finishes[0]?.reason === "stop" && session.requests.length === 2)).toBe(true);
  const timings = results.map(result => {
    const detail = result.persisted.flatMap(entry => entry.event.type === "run_detail" ? [entry.event.detail] : [])
      .find(detail => detail.category === "performance");
    if (detail?.category !== "performance") throw new Error("Missing persisted timings");
    return detail.timings;
  });
  const durations = timings.map(row => row.elapsedMs).sort((a, b) => a - b);
  console.log("SYNTHETIC_CONCURRENCY", JSON.stringify({
    concurrency, completed: results.length,
    p50Ms: durations[Math.ceil(concurrency * 0.5) - 1],
    p95Ms: durations[Math.ceil(concurrency * 0.95) - 1], timings,
  }));
}, 60000);
