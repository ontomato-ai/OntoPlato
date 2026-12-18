package io.ontomato.dataengine.service;

import java.util.Map;
import java.util.concurrent.atomic.AtomicReference;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

/**
 * Single owner of Action {@code TYPE_FILE} upload size limits.
 *
 * <p>Reads deployment environment variables {@code ACTION_FILE_MAX_MIB} (default {@code 500}) and
 * optional {@code ACTION_FILES_TOTAL_MAX_MIB} (defaults to {@code ACTION_FILE_MAX_MIB} when unset).
 * Both values are positive integers in MiB up to the current implementation ceiling ({@code 4096}
 * MiB). Fails fast at startup on invalid values or when total is smaller than single-file limit.
 */
@Component
public final class ActionFileLimits {
  public static final String ENV_MAX_FILE_MIB = "ACTION_FILE_MAX_MIB";
  public static final String ENV_MAX_TOTAL_MIB = "ACTION_FILES_TOTAL_MAX_MIB";

  public static final long BYTES_PER_MIB = 1024L * 1024L;
  public static final int DEFAULT_MAX_FILE_MIB = 500;
  public static final int MAX_SUPPORTED_MIB = 4096;

  private static final AtomicReference<ActionFileLimits> CURRENT =
      new AtomicReference<>(fromEnvironment(System.getenv()));

  private final int maxFileMiB;
  private final int maxTotalMiB;
  private final long maxFileBytes;
  private final long maxTotalBytes;

  @Autowired
  public ActionFileLimits() {
    this(System.getenv());
    CURRENT.set(this);
  }

  private ActionFileLimits(Map<String, String> env) {
    this(parseLimits(env));
  }

  private ActionFileLimits(int[] parsed) {
    this(parsed[0], parsed[1]);
  }

  public ActionFileLimits(int maxFileMiB, int maxTotalMiB) {
    if (maxFileMiB < 1 || maxFileMiB > MAX_SUPPORTED_MIB) {
      throw new IllegalStateException(
          ENV_MAX_FILE_MIB + " must be an integer between 1 and " + MAX_SUPPORTED_MIB + " MiB");
    }
    if (maxTotalMiB < 1 || maxTotalMiB > MAX_SUPPORTED_MIB) {
      throw new IllegalStateException(
          ENV_MAX_TOTAL_MIB + " must be an integer between 1 and " + MAX_SUPPORTED_MIB + " MiB");
    }
    if (maxTotalMiB < maxFileMiB) {
      throw new IllegalStateException(
          ENV_MAX_TOTAL_MIB + " (" + maxTotalMiB + ") must be greater than or equal to "
              + ENV_MAX_FILE_MIB + " (" + maxFileMiB + ")");
    }
    this.maxFileMiB = maxFileMiB;
    this.maxTotalMiB = maxTotalMiB;
    this.maxFileBytes = maxFileMiB * BYTES_PER_MIB;
    this.maxTotalBytes = maxTotalMiB * BYTES_PER_MIB;
  }

  public static ActionFileLimits fromEnvironment(Map<String, String> env) {
    return new ActionFileLimits(parseLimits(env));
  }

  public static ActionFileLimits current() {
    return CURRENT.get();
  }

  /** Overrides the active process limits for unit tests and returns the previous instance. */
  public static ActionFileLimits setCurrentForTest(ActionFileLimits next) {
    if (next == null) {
      throw new IllegalArgumentException("ActionFileLimits cannot be null");
    }
    return CURRENT.getAndSet(next);
  }

  public int maxFileMiB() {
    return maxFileMiB;
  }

  public int maxTotalMiB() {
    return maxTotalMiB;
  }

  public long maxFileBytes() {
    return maxFileBytes;
  }

  public long maxTotalBytes() {
    return maxTotalBytes;
  }

  private static int[] parseLimits(Map<String, String> env) {
    int single = parsePositiveMiB(env == null ? null : env.get(ENV_MAX_FILE_MIB), ENV_MAX_FILE_MIB, DEFAULT_MAX_FILE_MIB);
    int total = parsePositiveMiB(env == null ? null : env.get(ENV_MAX_TOTAL_MIB), ENV_MAX_TOTAL_MIB, single);
    if (total < single) {
      throw new IllegalStateException(
          ENV_MAX_TOTAL_MIB + " (" + total + ") must be greater than or equal to "
              + ENV_MAX_FILE_MIB + " (" + single + ")");
    }
    return new int[] {single, total};
  }

  private static int parsePositiveMiB(String raw, String envName, int defaultValue) {
    if (raw == null || raw.isBlank()) {
      return defaultValue;
    }
    String trimmed = raw.trim();
    int parsed;
    try {
      parsed = Integer.parseInt(trimmed);
    } catch (NumberFormatException error) {
      throw new IllegalStateException(
          envName + " must be a positive integer in MiB (1.." + MAX_SUPPORTED_MIB + "), got: " + trimmed,
          error);
    }
    if (parsed < 1 || parsed > MAX_SUPPORTED_MIB) {
      throw new IllegalStateException(
          envName + " must be a positive integer in MiB (1.." + MAX_SUPPORTED_MIB + "), got: " + parsed);
    }
    return parsed;
  }
}
