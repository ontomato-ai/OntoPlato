package io.ontomato.dataengine.service.agent;

import java.util.HashMap;
import java.util.Map;
import java.util.function.LongSupplier;

/**
 * In-memory retry pacing and missing-resource helpers shared by cleanup and cancellation
 * reconciliation. Each run backs off independently after a failure, and a confirmed cleanup drops
 * its state so a later run failure starts fresh.
 */
final class CleanupRetry {
  static final long BASE_DELAY_MS = 1_000;
  static final long MAX_DELAY_MS = 300_000;
  private final LongSupplier clock;
  private final Map<String, Attempt> attempts = new HashMap<>();

  @FunctionalInterface
  interface Step {
    void run() throws Exception;
  }

  CleanupRetry() {
    this(System::currentTimeMillis);
  }

  CleanupRetry(LongSupplier clock) {
    this.clock = clock;
  }

  /** A missing remote resource already has the end state cleanup wants, so it is not a failure. */
  static void tolerateMissing(Step step) throws Exception {
    try {
      step.run();
    } catch (Exception error) {
      if (!notFound(error)) throw error;
    }
  }

  static boolean notFound(Throwable error) {
    for (Throwable cause = error; cause != null; cause = cause.getCause()) {
      if (cause instanceof AgentHttpException http && http.status() == 404) return true;
      if (cause.getCause() == cause) break;
    }
    return false;
  }

  /** A stable key for the failure, so an unchanged cause does not warn again on every retry. */
  static String failureReason(Throwable error) {
    Throwable cause = error;
    while (cause.getCause() != null && cause.getCause() != cause) cause = cause.getCause();
    if (cause instanceof AgentHttpException http)
      return "HTTP " + http.status() + " " + http.code() + ": " + http.getMessage();
    String message = cause.getMessage();
    return cause.getClass().getSimpleName() + (message == null ? "" : ": " + message);
  }

  /** Whether the run may be attempted now; an unknown run is always due. */
  synchronized boolean due(String run) {
    Attempt attempt = attempts.get(run);
    return attempt == null || clock.getAsLong() >= attempt.nextAttemptAt();
  }

  /**
   * Records a failure and returns whether it is the first failure or a different reason from the
   * previous one, which is when the caller should warn.
   */
  synchronized boolean failed(String run, String reason) {
    Attempt previous = attempts.get(run);
    int failures = previous == null ? 1 : previous.failures() + 1;
    attempts.put(
        run, new Attempt(failures, clock.getAsLong() + delayMillis(failures), reason));
    return previous == null || !previous.reason().equals(reason);
  }

  /** A confirmed cleanup clears both the backoff and the remembered failure reason. */
  synchronized void succeeded(String run) {
    attempts.remove(run);
  }

  static long delayMillis(int failures) {
    int shift = Math.min(Math.max(failures - 1, 0), 9);
    return Math.min(MAX_DELAY_MS, BASE_DELAY_MS << shift);
  }

  private record Attempt(int failures, long nextAttemptAt, String reason) {}
}
