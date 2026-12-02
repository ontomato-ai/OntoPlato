package io.ontomato.dataengine.service;

import io.ontomato.dataengine.bean.function.Function;
import java.net.http.HttpTimeoutException;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import org.springframework.stereotype.Component;

/**
 * Single owner of live function explanation state: tracks in-flight background/re-explain runs by
 * {@code (domainId, functionId, codeHash)} and derives the display status for any stored Function.
 */
@Component
public class FunctionExplanationStatus {
  public static final String READY = "ready";
  public static final String RUNNING = "running";
  public static final String FAILED = "failed";
  public static final String PENDING = "pending";

  private static final int MAX_ERROR_LENGTH = 500;

  private record Key(String domainId, String functionId, String codeHash) {}

  private final Map<Key, Integer> active = new ConcurrentHashMap<>();

  public void markRunning(String domainId, String functionId, String codeHash) {
    if (domainId == null || functionId == null || codeHash == null) return;
    active.merge(new Key(domainId, functionId, codeHash), 1, Integer::sum);
  }

  public void clearRunning(String domainId, String functionId, String codeHash) {
    if (domainId == null || functionId == null || codeHash == null) return;
    active.computeIfPresent(new Key(domainId, functionId, codeHash), (k, count) -> count <= 1 ? null : count - 1);
  }

  public boolean isRunning(Function function) {
    if (function == null || function.getDomainId() == null || function.getId() == null
        || function.getFiles() == null || function.getFiles().isEmpty()) {
      return false;
    }
    String hash = FunctionPackage.hash(function.getFiles());
    return active.containsKey(new Key(function.getDomainId(), function.getId(), hash));
  }

  public String status(Function function) {
    if (function == null) return PENDING;
    if (Function.OPERATION_PRODUCT.equals(function.getOperation())) return READY;
    if (FunctionPackage.isExplanationReady(function)) return READY;
    if (isRunning(function)) return RUNNING;
    if (hasError(function)) return FAILED;
    return PENDING;
  }

  public static String statusOf(FunctionExplanationStatus tracker, Function function) {
    if (tracker != null) return tracker.status(function);
    if (function == null) return PENDING;
    if (Function.OPERATION_PRODUCT.equals(function.getOperation())) return READY;
    if (FunctionPackage.isExplanationReady(function)) return READY;
    if (hasError(function)) return FAILED;
    return PENDING;
  }

  public static String visibleError(FunctionExplanationStatus tracker, Function function) {
    if (!FAILED.equals(statusOf(tracker, function))) return null;
    return function.getExplanationError().trim();
  }

  public static boolean hasError(Function function) {
    return function != null
        && function.getExplanationError() != null
        && !function.getExplanationError().isBlank();
  }

  public static String summarizeError(Throwable error) {
    if (error == null) return "Code explanation failed";
    Throwable root = error;
    while (root.getCause() != null && root.getCause() != root
        && (root.getMessage() == null || root.getMessage().isBlank())) {
      root = root.getCause();
    }
    String message = root.getMessage();
    if (message == null || message.isBlank()) {
      if (root instanceof HttpTimeoutException) message = "Model request timed out";
      else message = root.getClass().getSimpleName();
    }
    String normalized = message.replaceAll("\\s+", " ").trim();
    return normalized.length() <= MAX_ERROR_LENGTH
        ? normalized
        : normalized.substring(0, MAX_ERROR_LENGTH - 1) + "…";
  }
}
