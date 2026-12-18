package io.ontomato.dataengine.service;

import io.ontomato.dataengine.config.PlatformRefusalException;
import com.alibaba.fastjson2.JSONObject;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;
import java.util.List;

/** Resolved by Java at the HTTP boundary; never bind this type from request data. */
public record ExecutionTarget(String contextId, String sandboxId, List<String> classNames, Long expiresAt,
    String executionUserId, String initiatorUserId, boolean actionTrial, ClassScopeMode classScopeMode) {
  /**
   * Explicit read-class scope mode so an empty {@code classNames} list is never overloaded between
   * "follow caller's own data permissions" and "deny all classes (e.g., empty trial sample)".
   */
  public enum ClassScopeMode { CALLER, RESTRICTED }

  public ExecutionTarget(String contextId, String sandboxId, List<String> classNames, Long expiresAt,
      String executionUserId, String initiatorUserId, boolean actionTrial) {
    this(contextId, sandboxId, classNames, expiresAt, executionUserId, initiatorUserId, actionTrial, null);
  }
  public ExecutionTarget(String contextId, String sandboxId, List<String> classNames, Long expiresAt,
      String executionUserId, String initiatorUserId) {
    this(contextId, sandboxId, classNames, expiresAt, executionUserId, initiatorUserId, false, null);
  }
  public static ExecutionTarget actionTrial(String sandboxId, List<String> classNames, long expiresAt) {
    return new ExecutionTarget(sandboxId, sandboxId, classNames, expiresAt, null, null, true, ClassScopeMode.RESTRICTED);
  }
  public ExecutionTarget(String contextId, String sandboxId, List<String> classNames, Long expiresAt) {
    this(contextId, sandboxId, classNames, expiresAt, null, null, false, null);
  }
  public static final ExecutionTarget LIVE = new ExecutionTarget(null, null, List.of(), null, null, null, false, ClassScopeMode.CALLER);
  public ExecutionTarget {
    classNames = classNames == null ? List.of() : List.copyOf(classNames);
    if (classScopeMode == null) {
      classScopeMode = (contextId != null || actionTrial || !classNames.isEmpty())
          ? ClassScopeMode.RESTRICTED : ClassScopeMode.CALLER;
    }
    if (classScopeMode == ClassScopeMode.CALLER && (contextId != null || actionTrial || !classNames.isEmpty())) {
      throw new IllegalArgumentException("Caller class scope cannot carry a sandbox context or explicit class list");
    }
  }
  public static void failure(JSONObject response, Exception error) {
    if(error instanceof ResponseStatusException failure && failure.getReason()!=null && failure.getReason().startsWith("SANDBOX_"))
      response.put("code",failure.getReason().split(":",2)[0]);
  }
  public enum Mode { LIVE, SANDBOX }
  public Mode mode() { return sandboxId == null ? Mode.LIVE : Mode.SANDBOX; }
  public boolean testing() { return contextId != null; }
  public boolean restricted() { return classScopeMode == ClassScopeMode.RESTRICTED; }
  public boolean allowsClasses(List<String> names) {
    if (classScopeMode == ClassScopeMode.CALLER) return true;
    return names != null && !names.isEmpty() && classNames.containsAll(names);
  }
  public List<String> missingClasses(List<String> names) {
    if (classScopeMode == ClassScopeMode.CALLER || names == null) return List.of();
    return names.stream().filter(name -> name != null && !name.isBlank() && !classNames.contains(name)).distinct().toList();
  }
  public void requireClasses(List<String> names) {
    if (!allowsClasses(names)) {
      if (testing()) {
        throw new SandboxException(HttpStatus.FORBIDDEN,
            "SANDBOX_FORBIDDEN: empty or out-of-context class declaration", missingClasses(names));
      }
      throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "QUERY_RUN_SCOPE", "Execution exceeds the caller class scope");
    }
  }
}
