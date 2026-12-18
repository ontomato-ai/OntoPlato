package io.ontomato.dataengine.service;

import com.alibaba.fastjson2.JSONObject;
import java.util.List;

/** Created by trusted Java callers, never deserialized from a model or HTTP body. */
@lombok.EqualsAndHashCode
@lombok.ToString
public final class PythonAuthority {
  private final String domainId;
  private final String userId;
  private final String purpose;
  private final String sandboxId;
  private final ExecutionTarget.ClassScopeMode classScopeMode;
  private final List<String> classNames;
  private final List<String> writeClassNames;
  private final String executionId;
  private final ParentGrant parentGrant;
  private final JSONObject identity;
  private final ExecutionTarget target;
  private final String executionUserId;
  private final String initiatorUserId;
  private final ActionRuntimeGrant action;
  @lombok.ToString.Exclude private final ActionCallerCredential callerCredential;
  @lombok.ToString.Exclude private final String originSessionToken;

  public String domainId() { return domainId; }
  public String userId() { return userId; }
  public String purpose() { return purpose; }
  public String sandboxId() { return sandboxId; }
  public ExecutionTarget.ClassScopeMode classScopeMode() { return classScopeMode; }
  public List<String> classNames() { return classNames; }
  public List<String> writeClassNames() { return writeClassNames; }
  public String executionId() { return executionId; }
  public ParentGrant parentGrant() { return parentGrant; }
  public JSONObject identity() { return identity; }
  public ExecutionTarget target() { return target; }
  public String executionUserId() { return executionUserId; }
  public String initiatorUserId() { return initiatorUserId; }
  public ActionRuntimeGrant action() { return action; }
  public ActionCallerCredential callerCredential() { return callerCredential; }
  public String callerToken() { return callerCredential.token(); }
  public String callerApiKey() { return callerCredential.apiKey(); }
  /** Java-internal originating interactive login token; never serialized into sandbox secrets or files. */
  public String originSessionToken() { return originSessionToken; }

  PythonAuthority(String domainId, String userId, String purpose, String sandboxId, List<String> classNames,
      String executionId, ParentGrant parentGrant, JSONObject identity, ExecutionTarget target) {
    this(domainId, userId, purpose, sandboxId, null, classNames, null, executionId, parentGrant, identity, target,
        null, null, null, ActionCallerCredential.none(), null);
  }
  public PythonAuthority withExecution(String executor, String initiator) {
    return new PythonAuthority(domainId, userId, purpose, sandboxId, classScopeMode, classNames, writeClassNames,
        executionId, parentGrant, identity, target, executor, initiator, action, callerCredential,
        samePrincipal(userId, executor, initiator) ? originSessionToken : null);
  }
  public record ParentGrant(String token, String runId, long expiresAt) {}

  /**
   * The identity the runtime is handed as its own copy of this authority.
   *
   * <p>Carried on the authority rather than passed as a parameter because it is what the server
   * established about the caller, and every derived authority below must keep it: a copy that dropped
   * it would silently run with no identity at all.</p>
   */
  PythonAuthority(String domainId, String userId, String purpose, String sandboxId,
      ExecutionTarget.ClassScopeMode classScopeMode, List<String> classNames, List<String> writeClassNames,
      String executionId, ParentGrant parentGrant, JSONObject identity,
      ExecutionTarget target, String executionUserId, String initiatorUserId, ActionRuntimeGrant action,
      ActionCallerCredential callerCredential) {
    this(domainId, userId, purpose, sandboxId, classScopeMode, classNames, writeClassNames,
        executionId, parentGrant, identity, target, executionUserId, initiatorUserId, action,
        callerCredential, null);
  }

  PythonAuthority(String domainId, String userId, String purpose, String sandboxId,
      ExecutionTarget.ClassScopeMode classScopeMode, List<String> classNames, List<String> writeClassNames,
      String executionId, ParentGrant parentGrant, JSONObject identity,
      ExecutionTarget target, String executionUserId, String initiatorUserId, ActionRuntimeGrant action,
      ActionCallerCredential callerCredential, String originSessionToken) {
    this.domainId = domainId;
    this.userId = userId;
    this.purpose = purpose;
    this.sandboxId = sandboxId;
    this.classNames = classNames == null ? List.of() : List.copyOf(classNames);
    this.classScopeMode = classScopeMode != null
        ? classScopeMode
        : (!this.classNames.isEmpty() || (target != null && target.restricted())
            ? ExecutionTarget.ClassScopeMode.RESTRICTED
            : ExecutionTarget.ClassScopeMode.CALLER);
    if (this.classScopeMode == ExecutionTarget.ClassScopeMode.CALLER && !this.classNames.isEmpty()) {
      throw new IllegalArgumentException("Caller class scope cannot carry explicit classNames");
    }
    this.writeClassNames = writeClassNames == null ? null : List.copyOf(writeClassNames);
    this.executionId = executionId;
    this.parentGrant = parentGrant;
    this.identity = identity == null ? null : new JSONObject(identity);
    this.target = target;
    this.executionUserId = executionUserId;
    this.initiatorUserId = initiatorUserId;
    this.action = action;
    this.callerCredential = callerCredential == null ? ActionCallerCredential.none() : callerCredential;
    this.originSessionToken = samePrincipal(userId, executionUserId, initiatorUserId) ? originSessionToken : null;
  }

  /** An authority for a run whose identity the server did not establish. */
  PythonAuthority(String domainId, String userId, String purpose, String sandboxId,
      List<String> classNames, String executionId, ParentGrant parentGrant) {
    this(domainId, userId, purpose, sandboxId, null, classNames, null, executionId, parentGrant, null,
        ExecutionTarget.LIVE, null, null, null, ActionCallerCredential.none(), null);
  }

  /**
   * The identity snapshot for a run, as JSON, or null when there is none to give.
   *
   * <p>Kept out of {@code parameters.json} on purpose: parameters are the caller's values and may say
   * anything, while this file is written by the runtime host and cannot be overridden by an input file.
   * Authorization never reads it — the token decides that — so a program using it is making a business
   * decision, not granting itself anything.</p>
   */
  public PythonAuthority withIdentity(JSONObject snapshot) {
    return new PythonAuthority(domainId, userId, purpose, sandboxId, classScopeMode, classNames, writeClassNames,
        executionId, parentGrant, snapshot, target, executionUserId, initiatorUserId, action, callerCredential,
        originSessionToken);
  }

  public PythonAuthority withTarget(ExecutionTarget value) {
    if (classScopeMode == ExecutionTarget.ClassScopeMode.RESTRICTED && !classNames.isEmpty()) {
      value.requireClasses(classNames);
    }
    ExecutionTarget.ClassScopeMode resolvedMode =
        classScopeMode == ExecutionTarget.ClassScopeMode.RESTRICTED || value.restricted()
            ? ExecutionTarget.ClassScopeMode.RESTRICTED
            : ExecutionTarget.ClassScopeMode.CALLER;
    List<String> resolvedClasses =
        classScopeMode == ExecutionTarget.ClassScopeMode.RESTRICTED ? classNames : value.classNames();
    String nextExecutor = value.initiatorUserId() != null ? value.executionUserId() : executionUserId;
    String nextInitiator = value.initiatorUserId() != null ? value.initiatorUserId() : initiatorUserId;
    return new PythonAuthority(domainId, userId, purpose, value.testing() ? value.sandboxId() : sandboxId,
        resolvedMode, resolvedClasses, writeClassNames, executionId,
        parentGrant, identity, value, nextExecutor, nextInitiator, action, callerCredential,
        samePrincipal(userId, nextExecutor, nextInitiator) ? originSessionToken : null);
  }

  /** The execution target remains active while the author's writes go to the run's own sandbox. */
  public PythonAuthority withAuthorSandbox(String sandbox) {
    return new PythonAuthority(domainId, userId, purpose, sandbox, classScopeMode, classNames, writeClassNames,
        executionId, parentGrant, identity, target, executionUserId, initiatorUserId, action, callerCredential,
        originSessionToken);
  }

  public PythonAuthority forExecution(String id) {
    return new PythonAuthority(domainId, userId, purpose, sandboxId, classScopeMode, classNames, writeClassNames,
        id, parentGrant, identity, target, executionUserId, initiatorUserId, action, callerCredential,
        originSessionToken);
  }
  public PythonAuthority withParent(ParentGrant grant) {
    return new PythonAuthority(domainId, userId, purpose, sandboxId, classScopeMode, classNames, writeClassNames,
        executionId, grant, identity, target, executionUserId, initiatorUserId, action, callerCredential,
        originSessionToken);
  }
  public PythonAuthority withClasses(List<String> classes) {
    List<String> normalized = classes == null ? List.of() : List.copyOf(classes);
    ExecutionTarget.ClassScopeMode mode = normalized.isEmpty()
        ? ExecutionTarget.ClassScopeMode.CALLER
        : ExecutionTarget.ClassScopeMode.RESTRICTED;
    return new PythonAuthority(domainId, userId, purpose, sandboxId, mode, normalized, writeClassNames,
        executionId, parentGrant, identity, target, executionUserId, initiatorUserId, action, callerCredential,
        originSessionToken);
  }
  public PythonAuthority withWriteClasses(List<String> classes) {
    return new PythonAuthority(domainId, userId, purpose, sandboxId, classScopeMode, classNames,
        classes == null ? List.of() : List.copyOf(classes), executionId, parentGrant, identity, target,
        executionUserId, initiatorUserId, action, callerCredential, originSessionToken);
  }
  public PythonAuthority withAction(ActionRuntimeGrant grant) {
    return new PythonAuthority(domainId, userId, purpose, sandboxId, classScopeMode, classNames, writeClassNames,
        executionId, parentGrant, identity, target, executionUserId, initiatorUserId, grant, callerCredential,
        originSessionToken);
  }
  public PythonAuthority withCallerToken(String token) {
    return withCallerCredential(ActionCallerCredential.ofToken(token));
  }
  public PythonAuthority withCallerCredential(ActionCallerCredential credential) {
    return new PythonAuthority(domainId, userId, purpose, sandboxId, classScopeMode, classNames, writeClassNames,
        executionId, parentGrant, identity, target, executionUserId, initiatorUserId, action,
        credential == null ? ActionCallerCredential.none() : credential, originSessionToken);
  }
  public PythonAuthority withOriginSessionToken(String token) {
    return new PythonAuthority(domainId, userId, purpose, sandboxId, classScopeMode, classNames, writeClassNames,
        executionId, parentGrant, identity, target, executionUserId, initiatorUserId, action, callerCredential,
        samePrincipal(userId, executionUserId, initiatorUserId) ? token : null);
  }

  static boolean samePrincipal(String userId, String executionUserId, String initiatorUserId) {
    if (userId == null || userId.isBlank()) return false;
    if (executionUserId != null && !executionUserId.equals(userId)) return false;
    return initiatorUserId == null || initiatorUserId.equals(userId);
  }

  static PythonAuthority read(String user, String domain) {
    return new PythonAuthority(domain, user, "user-read", null, List.of(), null, null);
  }
  public static PythonAuthority exploration(String user, String domain) {
    return new PythonAuthority(domain, user, "retrieval-exploration", null, List.of(), null, null);
  }
  public static PythonAuthority write(String user, String domain, String sandbox) {
    return new PythonAuthority(domain, user, "sandbox-write", sandbox, List.of(), null, null);
  }
  public static PythonAuthority calculation(String domain) {
    return new PythonAuthority(domain, "ontology-service", null, null, List.of(), null, null);
  }
}
