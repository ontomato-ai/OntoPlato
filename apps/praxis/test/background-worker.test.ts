import { describe, expect, it, vi } from "vitest";
import { BackgroundWorker } from "../src/background-worker.js";
import { sealJson } from "../src/secret-box.js";

const secret = "test-background-encryption-key";
const actor = { principal: "reader", credential: { kind: "token", value: "test-session" } };
function setup(credential = sealJson(actor, secret)) {
  const ledger = {
    claimBackground: vi.fn().mockResolvedValueOnce({ id: "run-1", credential }).mockResolvedValue(null),
    renewBackground: vi.fn(), failRun: vi.fn().mockResolvedValue(undefined), finishBackground: vi.fn().mockResolvedValue(undefined),
  };
  const engine = { tick: vi.fn().mockResolvedValue({ status: "completed" }) };
  return { ledger, engine, worker: new BackgroundWorker(ledger as never, engine as never, "domain-1", secret) };
}
describe("background workflow execution", () => {
  it("runs with the submitted identity and clears delegation after settlement", async () => {
    const { ledger, engine, worker } = setup();
    await worker.drain();
    expect(engine.tick).toHaveBeenCalledWith("run-1", actor);
    expect(ledger.finishBackground).toHaveBeenCalledWith("run-1", expect.any(String));
    expect(ledger.failRun).not.toHaveBeenCalled();
  });
  it("does not execute with tampered credentials and records failure", async () => {
    const { ledger, engine, worker } = setup("invalid-ciphertext");
    await worker.drain();
    expect(engine.tick).not.toHaveBeenCalled();
    expect(ledger.failRun).toHaveBeenCalledWith("run-1", expect.any(String));
    expect(ledger.finishBackground).toHaveBeenCalledWith("run-1", expect.any(String));
  });
  it("does not overlap drains while the current run is executing", async () => {
    const { ledger, engine, worker } = setup();
    let finish!: () => void;
    engine.tick.mockImplementation(() => new Promise(resolve => { finish = () => resolve({ status: "completed" }); }));
    const first = worker.drain();
    await vi.waitFor(() => expect(engine.tick).toHaveBeenCalled());
    await worker.drain();
    expect(ledger.claimBackground).toHaveBeenCalledTimes(1);
    finish(); await first;
  });
});
