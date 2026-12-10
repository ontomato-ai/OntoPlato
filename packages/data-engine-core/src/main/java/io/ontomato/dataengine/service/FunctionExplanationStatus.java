package io.ontomato.dataengine.service;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONWriter;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.service.FunctionCodeExplanationService.ExplainedFunction;
import java.net.http.HttpTimeoutException;
import java.util.Map;
import java.util.concurrent.Callable;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutionException;
import org.springframework.stereotype.Component;

/**
 * Single owner of live function explanation state: owns the in-flight explanation runs, one per
 * {@code (domainId, functionId, codeHash)}, and derives the display status for any stored Function.
 */
@Component
public class FunctionExplanationStatus {
  public static final String READY = "ready";
  public static final String RUNNING = "running";
  public static final String FAILED = "failed";
  public static final String PENDING = "pending";

  private static final int MAX_ERROR_LENGTH = 500;

  private record Key(String domainId, String functionId, String codeHash) {}

  private final Map<Key, CompletableFuture<ExplainedFunction>> runs = new ConcurrentHashMap<>();

  /**
   * Explains the function's current files on a virtual thread, or returns the run already in flight for
   * them, so every caller waiting for the same files shares one model call.
   */
  public CompletableFuture<ExplainedFunction> run(Function function, Callable<ExplainedFunction> explain) {
    Key key = new Key(function.getDomainId(), function.getId(), FunctionPackage.hash(function.getFiles()));
    var started = new CompletableFuture<ExplainedFunction>();
    var running = runs.putIfAbsent(key, started);
    if (running != null) return running;
    Thread.startVirtualThread(() -> {
      ExplainedFunction result = null;
      Throwable failure = null;
      try {
        result = explain.call();
      } catch (Throwable error) {
        failure = error;
      }
      // Leave before completing, so whoever sees the outcome and asks again starts a fresh run.
      runs.remove(key, started);
      if (failure == null) started.complete(result);
      else started.completeExceptionally(failure);
    });
    return started;
  }

  /** Waits for a run and returns the caller's own copy of its result, or throws what the run threw. */
  public static ExplainedFunction await(CompletableFuture<ExplainedFunction> run) throws Exception {
    ExplainedFunction shared;
    try {
      shared = run.get();
    } catch (ExecutionException failed) {
      if (failed.getCause() instanceof Exception cause) throw cause;
      throw failed;
    }
    return new ExplainedFunction(shared.explanationRef(),
        JSON.parseArray(JSON.toJSONString(shared.codeSegments(), JSONWriter.Feature.WriteMapNullValue)),
        shared.businessMeaning(),
        JSON.parseObject(JSON.toJSONString(shared.sourceAnalysis(), JSONWriter.Feature.WriteMapNullValue)),
        shared.codeHash(), shared.explanationVersion());
  }

  public boolean isRunning(Function function) {
    if (function == null || function.getDomainId() == null || function.getId() == null
        || function.getFiles() == null || function.getFiles().isEmpty()) {
      return false;
    }
    String hash = FunctionPackage.hash(function.getFiles());
    return runs.containsKey(new Key(function.getDomainId(), function.getId(), hash));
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
