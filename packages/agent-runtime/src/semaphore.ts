import { RuntimeError } from "./errors";

type Waiter = { start(): void; signal?: AbortSignal; abort(): void };

/** A cancellable FIFO semaphore with a bounded waiting list. */
export class Semaphore {
  private active = 0;
  private readonly waiting: Waiter[] = [];

  constructor(private readonly concurrency = 4, private readonly capacity = 64) {
    if (!Number.isInteger(concurrency) || concurrency < 1 || !Number.isInteger(capacity) || capacity < 0)
      throw new Error("Startup concurrency and queue capacity must be nonnegative integers with concurrency above zero");
  }

  get busy() { return this.active >= this.concurrency; }

  get pending() { return this.waiting.length > 0; }

  async acquire(signal?: AbortSignal): Promise<() => void> {
    signal?.throwIfAborted();
    if (this.busy) {
      if (this.waiting.length >= this.capacity)
        throw new RuntimeError(429, "RUNTIME_CAPACITY_BUSY", "Runtime execution capacity is full. Please try again later.");
      await new Promise<void>((resolve, reject) => {
        const waiter: Waiter = {
          signal,
          start: resolve,
          abort: () => {
            this.waiting.splice(this.waiting.indexOf(waiter), 1);
            reject(signal!.reason);
          },
        };
        this.waiting.push(waiter);
        signal?.addEventListener("abort", waiter.abort, { once: true });
      });
    } else {
      this.active++;
    }
    let released = false;
    return () => {
      if (released) return;
      released = true;
      const next = this.waiting.shift();
      if (next) {
        next.signal?.removeEventListener("abort", next.abort);
        next.start();
      } else {
        this.active--;
      }
    };
  }

  async run<T>(operation: () => Promise<T>, signal?: AbortSignal): Promise<T> {
    const release = await this.acquire(signal);
    try {
      signal?.throwIfAborted();
      return await operation();
    } finally {
      release();
    }
  }
}
