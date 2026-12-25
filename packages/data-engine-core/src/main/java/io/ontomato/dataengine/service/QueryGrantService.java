package io.ontomato.dataengine.service;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import jakarta.annotation.PostConstruct;
import jakarta.servlet.http.HttpServletRequest;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.Base64;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Objects;
import java.util.Set;
import com.alibaba.fastjson2.JSONException;
import io.ontomato.dataengine.config.ServiceConst;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.identityplugin.UpstreamCredentialStore;
import io.ontomato.dataengine.util.SaTokenSession;
import java.util.UUID;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.DependsOn;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

/**
 * Grant signing, verification and revocation. Independent of request identity and permission
 * services.
 */
@Service
@DependsOn("jdbcInitDb")
public class QueryGrantService {
  // Split read classScopeMode from action writeClassNames; retire v4 credentials.
  private static final int VERSION = 5;
  private static final String ACTION_EXECUTION = "action-execution";
  public static final String SCOPE_CALLER = "caller";
  public static final String SCOPE_RESTRICTED = "restricted";
  public static final String ATTRIBUTE = QueryGrantService.class.getName();
  private final JdbcTemplate jdbc;
  private final String signingKey;
  private final WorkbenchServiceAuthentication serviceAuthentication;
  private final UpstreamCredentialStore upstreamCredentials;

  private record IssuedGrant(String id, String token, long expiresAt) {}

  public QueryGrantService(
      JdbcTemplate jdbc,
      @Value("${ONTOMATO_QUERY_SIGNING_KEY:}") String signingKey,
      WorkbenchServiceAuthentication serviceAuthentication) {
    this(jdbc, signingKey, serviceAuthentication, null);
  }

  @Autowired
  public QueryGrantService(
      JdbcTemplate jdbc,
      @Value("${ONTOMATO_QUERY_SIGNING_KEY:}") String signingKey,
      WorkbenchServiceAuthentication serviceAuthentication,
      @Autowired(required = false) UpstreamCredentialStore upstreamCredentials) {
    this.jdbc = jdbc;
    this.signingKey = signingKey;
    this.serviceAuthentication = serviceAuthentication;
    this.upstreamCredentials = upstreamCredentials;
  }

  @PostConstruct
  public void initialize() {
    jdbc.execute(
        "CREATE TABLE IF NOT EXISTS query_runtime_grants (id varchar(64) PRIMARY KEY, run_id"
            + " varchar(128) NOT NULL, domain_id varchar(128) NOT NULL, expires_at bigint NOT NULL,"
            + " revoked boolean NOT NULL DEFAULT false, query_error text)");
    jdbc.execute("ALTER TABLE query_runtime_grants ADD COLUMN IF NOT EXISTS context_id text");
    jdbc.execute("ALTER TABLE query_runtime_grants DROP COLUMN IF EXISTS package_input, DROP COLUMN IF EXISTS package_partial");
  }

  @org.springframework.beans.factory.annotation.Autowired @org.springframework.context.annotation.Lazy
  private DataSandboxService contexts;

  public java.util.List<String> revokeContext(String contextId) {
    var executions=jdbc.queryForList("SELECT run_id FROM query_runtime_grants WHERE context_id=?",String.class,contextId);
    var ids = upstreamCredentials == null ? List.<String>of()
        : jdbc.queryForList("SELECT id FROM query_runtime_grants WHERE context_id=?", String.class, contextId);
    jdbc.update("UPDATE query_runtime_grants SET revoked=true WHERE context_id=?",contextId);
    if (upstreamCredentials != null) upstreamCredentials.revokeGrants(ids);
    return executions;
  }
  public String issueExecution(PythonAuthority authority, String execution, long expiresAt) {
    return issueDerived(authority, execution, expiresAt, executionBinding(authority));
  }

  private JSONObject executionBinding(PythonAuthority authority) {
    var target = authority.target();
    var binding = JSONObject.of("executionUserId", authority.executionUserId(),
        "initiatorUserId", authority.initiatorUserId());
    if (target.contextId() != null) {
      binding.put("contextId", target.contextId());
      binding.put("executionKind", "action-trial");
      binding.put("contextSandboxId", target.sandboxId());
    }
    return binding;
  }

  private String issueDerived(PythonAuthority authority, String run, long expiresAt, JSONObject binding) {
    var sandbox = sandboxId(authority.sandboxId());
    var readMode = authority.classScopeMode();
    var classes = authority.classNames();
    var writeClasses = authority.writeClassNames();
    var target = authority.target();
    var action = authority.action();
    String purpose = action == null ? authority.purpose() : ACTION_EXECUTION;
    var operations = operations(purpose, binding);
    if (action != null) {
      if (!"sandbox-write".equals(authority.purpose()) || authority.parentGrant() != null
          || !authority.userId().equals(action.userId()) || !authority.domainId().equals(action.domainId())
          || !Objects.equals(sandbox, target.sandboxId()) || (sandbox != null && !target.testing())
          || (action.workflowStep() != null && (target.mode() != ExecutionTarget.Mode.LIVE
              || (action.target() != null && !action.target().equals(action.workflowStep().target())))))
        throw forbidden();
      binding.put("actionExecution", action);
      binding.put("writeClassNames", writeClasses == null ? List.of() : List.copyOf(writeClasses));
    } else if (writeClasses != null) {
      binding.put("writeClassNames", List.copyOf(writeClasses));
    }
    if (target.expiresAt() != null) expiresAt = Math.min(expiresAt, target.expiresAt());
    if (target.contextId() != null) {
      if (readMode != ExecutionTarget.ClassScopeMode.RESTRICTED) throw forbidden();
      expiresAt = Math.min(expiresAt, requireContext(binding, authority.userId(), authority.domainId(), classes).expiresAt());
    }
    String parentJti = null;
    if (authority.parentGrant() != null) {
      var reference = authority.parentGrant();
      var parent = verify(reference.token(), reference.runId());
      if (!allowsDelegation(parent, authority.purpose())
          || !authority.userId().equals(parent.getString("userId"))
          || !authority.domainId().equals(parent.getString("domainId"))
          || !Objects.equals(authority.executionUserId(), parent.getString("executionUserId"))
          || !Objects.equals(authority.initiatorUserId(), parent.getString("initiatorUserId"))
          || !Objects.equals(sandbox, parent.getString("sandboxId"))
          || !Objects.equals(binding.getString("contextId"), parent.getString("contextId")))
        throw forbidden();
      parentJti = parent.getString("jti");
      var parentMode = classScopeMode(parent);
      var parentClasses = parent.getList("classNames", String.class);
      if (parentMode == ExecutionTarget.ClassScopeMode.RESTRICTED) {
        if (readMode == ExecutionTarget.ClassScopeMode.CALLER) {
          readMode = ExecutionTarget.ClassScopeMode.RESTRICTED;
          classes = parentClasses;
        } else {
          if (parentClasses.isEmpty() || classes.isEmpty()) throw forbidden();
          classes = intersectClasses(parentClasses, classes);
        }
      }
      operations.retainAll(operationKeys(parent));
      if (operations.isEmpty()) throw forbidden();
      expiresAt = Math.min(expiresAt, parent.getLongValue("expiresAt"));
      var ancestors = new ArrayList<>(parent.getList("ancestors", String.class));
      ancestors.add(parentJti);
      binding.put("ancestors", ancestors);
      binding.put("requiresQueryAccess", parent.getBooleanValue("requiresQueryAccess"));
    }
    // Only a derived Python execution can read bytes. The parent retains its query-only surface.
    if (("user-read".equals(purpose) || ACTION_EXECUTION.equals(purpose) || "sandbox-write".equals(purpose))
        && operations.contains(QueryGrantOperation.DATA_QUERY))
      operations.add(QueryGrantOperation.DATA_VECTOR_READ);
    IssuedGrant issued = issueGrant(authority.userId(), authority.domainId(), purpose, run, expiresAt,
        readMode, classes, sandbox, binding, operations, true);
    bindDerivedUpstreamOrigin(authority, parentJti, issued);
    return issued.token();
  }

  static List<String> intersectClasses(List<String> ceiling, List<String> requested) {
    if (ceiling.isEmpty()) return requested;
    if (requested.isEmpty()) return ceiling;
    var intersection = requested.stream().filter(ceiling::contains).toList();
    if (intersection.isEmpty()) throw forbidden();
    return intersection;
  }

  public void requireWorkbench(HttpServletRequest request) {
    serviceAuthentication.authenticate(request);
  }

  private static boolean equal(String a, String b) {
    return MessageDigest.isEqual(
        a.getBytes(StandardCharsets.UTF_8), b.getBytes(StandardCharsets.UTF_8));
  }

  private String sign(String encoded) {
    if (signingKey.isBlank())
      throw new ResponseStatusException(
          HttpStatus.SERVICE_UNAVAILABLE, "Ontology query signing key is not configured");
    try {
      Mac mac = Mac.getInstance("HmacSHA256");
      mac.init(new SecretKeySpec(signingKey.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
      return Base64.getUrlEncoder()
          .withoutPadding()
          .encodeToString(mac.doFinal(encoded.getBytes(StandardCharsets.UTF_8)));
    } catch (java.security.GeneralSecurityException e) {
      throw new IllegalStateException("Cannot sign query grant", e);
    }
  }

  public String issue(
      String userId,
      String domainId,
      String purpose,
      String runId,
      long expiresAt,
      List<String> classNames,
      String sandboxId) {
    return issue(userId, domainId, purpose, runId, expiresAt, classNames, sandboxId, null);
  }

  public String issue(
      String userId,
      String domainId,
      String purpose,
      String runId,
      long expiresAt,
      List<String> classNames,
      String sandboxId,
      JSONObject binding) {
    if (ACTION_EXECUTION.equals(purpose)) throw forbidden();
    var claims = binding == null ? new JSONObject() : binding;
    List<String> safeClasses = classNames == null ? List.of() : List.copyOf(classNames);
    var mode = (!safeClasses.isEmpty() || claims.getString("contextId") != null
        || "action-trial".equals(claims.getString("executionKind")))
        ? ExecutionTarget.ClassScopeMode.RESTRICTED : ExecutionTarget.ClassScopeMode.CALLER;
    return issue(userId, domainId, purpose, runId, expiresAt, mode, safeClasses, sandboxId(sandboxId),
        claims, operations(purpose, claims), true);
  }

  public String issueForTarget(String purpose, String runId, long expiresAt,
      QueryAccessService.Access access, JSONObject binding) {
    if (ACTION_EXECUTION.equals(purpose)) throw forbidden();
    if (access.permission() != null && access.permission().getKnowledgeSpaceIds() != null)
      binding.put("knowledgeSpaceIds", access.permission().getKnowledgeSpaceIds());
    var target = access.target();
    if (target.expiresAt() != null) expiresAt = Math.min(expiresAt, target.expiresAt());
    if (target.contextId() != null) {
      binding.put("contextId", target.contextId());
      binding.put("contextSandboxId", target.sandboxId());
      binding.put("executionKind", "action-trial");
      expiresAt = Math.min(expiresAt, requireContext(
          binding, access.user().getId(), access.user().getDomainId(), access.classNames()).expiresAt());
    }
    var mode = (target.restricted() || !access.classNames().isEmpty())
        ? ExecutionTarget.ClassScopeMode.RESTRICTED : ExecutionTarget.ClassScopeMode.CALLER;
    IssuedGrant issued = issueGrant(access.user().getId(), access.user().getDomainId(), purpose, runId,
        expiresAt, mode, access.classNames(), target.sandboxId(), binding, operations(purpose, binding), false);
    if (upstreamCredentials != null && access.canPropagateUpstreamCredentials()) {
      Instant grantDeadline = Instant.ofEpochMilli(issued.expiresAt());
      if (access.originSessionToken() != null) {
        upstreamCredentials.bindGrant(
            issued.id(),
            access.originSessionToken(),
            access.user().getId(),
            access.user().getDomainId(),
            grantDeadline);
      } else if (access.grant() != null) {
        upstreamCredentials.inheritGrant(
            issued.id(),
            access.grant().getString("jti"),
            access.user().getId(),
            access.user().getDomainId(),
            grantDeadline);
      }
    }
    return issued.token();
  }

  /** The authoring owner binds the child to its actual write sandbox before issuing the parent. */
  public String issueAuthoringParent(PythonAuthority authority, String runId, long expiresAt) {
    return issueAuthoringParent(authority, runId, expiresAt, null);
  }

  /** The authoring owner binds the child to its actual write sandbox before issuing the parent. */
  public String issueAuthoringParent(PythonAuthority authority, String runId, long expiresAt, String parentJti) {
    if (authority.action() != null) throw forbidden();
    var binding = executionBinding(authority);
    var target = authority.target();
    if (target.contextId() != null)
      expiresAt = Math.min(expiresAt, Math.min(target.expiresAt(),
          requireContext(binding, authority.userId(), authority.domainId(), authority.classNames()).expiresAt()));
    binding.put("delegatedPurpose", authority.purpose());
    var mode = (authority.classScopeMode() == ExecutionTarget.ClassScopeMode.RESTRICTED || target.restricted())
        ? ExecutionTarget.ClassScopeMode.RESTRICTED : ExecutionTarget.ClassScopeMode.CALLER;
    IssuedGrant issued = issueGrant(authority.userId(), authority.domainId(), "authoring-test", runId, expiresAt,
        mode, authority.classNames(), sandboxId(authority.sandboxId()), binding,
        operations(authority.purpose(), binding), false);
    String effectiveParentJti = parentJti;
    if (effectiveParentJti == null
        && authority.parentGrant() != null
        && authority.parentGrant().token() != null
        && authority.parentGrant().runId() != null) {
      effectiveParentJti = verify(authority.parentGrant().token(), authority.parentGrant().runId()).getString("jti");
    }
    bindDerivedUpstreamOrigin(authority, effectiveParentJti, issued);
    return issued.token();
  }

  private void bindDerivedUpstreamOrigin(PythonAuthority authority, String parentJti, IssuedGrant issued) {
    if (upstreamCredentials == null
        || (authority.action() != null && authority.action().workflowStep() != null)
        || !PythonAuthority.samePrincipal(authority.userId(), authority.executionUserId(), authority.initiatorUserId())) {
      return;
    }
    Instant deadline = Instant.ofEpochMilli(issued.expiresAt());
    if (parentJti != null) {
      upstreamCredentials.inheritGrant(issued.id(), parentJti, authority.userId(), authority.domainId(), deadline);
      return;
    }
    if (authority.originSessionToken() != null) {
      upstreamCredentials.bindGrant(
          issued.id(), authority.originSessionToken(), authority.userId(), authority.domainId(), deadline);
      return;
    }
    if (authority.callerToken() != null && authority.callerApiKey() == null
        && SaTokenSession.isInteractiveToken(authority.callerToken())) {
      upstreamCredentials.bindGrant(
          issued.id(), authority.callerToken(), authority.userId(), authority.domainId(), deadline);
    }
  }

  private String issue(String userId, String domainId, String purpose, String runId,
      long expiresAt, ExecutionTarget.ClassScopeMode classScopeMode, List<String> classNames,
      String sandboxId, JSONObject binding, Set<QueryGrantOperation> operations, boolean codeExecution) {
    return issueGrant(userId, domainId, purpose, runId, expiresAt, classScopeMode, classNames,
        sandboxId, binding, operations, codeExecution).token();
  }

  private IssuedGrant issueGrant(String userId, String domainId, String purpose, String runId,
      long expiresAt, ExecutionTarget.ClassScopeMode classScopeMode, List<String> classNames,
      String sandboxId, JSONObject binding, Set<QueryGrantOperation> operations, boolean codeExecution) {
    if (userId == null || domainId == null || runId == null || expiresAt <= System.currentTimeMillis())
      throw new IllegalArgumentException("Query grant requires a valid subject, domain, run and deadline");
    List<String> safeClasses = classNames == null ? List.of() : List.copyOf(classNames);
    if (classScopeMode == null)
      throw new IllegalArgumentException("Query grant requires an explicit classScopeMode");
    if (classScopeMode == ExecutionTarget.ClassScopeMode.CALLER
        && (!safeClasses.isEmpty() || binding.getString("contextId") != null
            || "action-trial".equals(binding.getString("executionKind"))))
      throw forbidden();
    String id = UUID.randomUUID().toString();
    JSONObject claims = new JSONObject(binding);
    claims.put("version", VERSION);
    claims.put("iss", "ontology");
    claims.put("aud", "ontology-query");
    claims.put("jti", id);
    claims.put("userId", userId);
    claims.put("domainId", domainId);
    claims.put("purpose", purpose);
    claims.put("runId", runId);
    claims.put("issuedAt", System.currentTimeMillis());
    claims.put("expiresAt", expiresAt);
    if (sandboxId != null) operations.retainAll(QueryGrantOperation.SANDBOX);
    claims.put("operations", operations.stream().map(Enum::name).sorted().toList());
    if ("retrieval-exploration".equals(purpose))
      claims.put("requiresQueryAccess", true);
    claims.putIfAbsent("ancestors", List.of());
    claims.put("target", sandboxId == null ? "live" : "sandbox");
    claims.put("classScopeMode", classScopeMode == ExecutionTarget.ClassScopeMode.CALLER ? SCOPE_CALLER : SCOPE_RESTRICTED);
    claims.put("classNames", safeClasses);
    if (ACTION_EXECUTION.equals(purpose) && !claims.containsKey("writeClassNames")) {
      claims.put("writeClassNames", List.of());
    }
    claims.put("sandboxId", sandboxId);
    String encoded =
        Base64.getUrlEncoder().withoutPadding().encodeToString(JSON.toJSONBytes(claims));
    String token = "oq." + encoded + "." + sign(encoded);
    jdbc.update(
        "DELETE FROM query_runtime_grants WHERE expires_at < ?",
        System.currentTimeMillis() - 86400000L);
    jdbc.update(
        "INSERT INTO query_runtime_grants(id,run_id,domain_id,expires_at) VALUES (?,?,?,?)",
        id,
        runId,
        domainId,
        expiresAt);
    if (codeExecution && binding.getString("contextId") != null)
      jdbc.update("UPDATE query_runtime_grants SET context_id=? WHERE id=?",binding.getString("contextId"),id);
    return new IssuedGrant(id, token, expiresAt);
  }

  public JSONObject verifyRequest(String token, String runId, String method, String path) {
    return verifyRequest(token, runId, QueryGrantOperation.resolve(method, path));
  }

  /** Resolve an admitted HTTP operation before publishing a grant to downstream handlers. */
  public JSONObject verifyRequest(String token, String runId, QueryGrantOperation.Call call) {
    var claims = verify(token, runId);
    if (call == null || "authoring-test".equals(claims.getString("purpose"))
        || !operationKeys(claims).contains(call.operation()) || !call.matches(claims))
      throw forbidden();
    if (classScopeMode(claims) == ExecutionTarget.ClassScopeMode.RESTRICTED
        && claims.getList("classNames", String.class).isEmpty())
      throw forbidden();
    return claims;
  }

  /** Check a parent internally without giving it an HTTP capability. */
  public JSONObject verify(String token, String runId) {
    var claims = decode(token);
    long now = System.currentTimeMillis();
    if (!Integer.valueOf(VERSION).equals(claims.getInteger("version"))
        || !"ontology".equals(claims.getString("iss")) || !"ontology-query".equals(claims.getString("aud"))
        || !runIdMatches(runId, claims) || claims.getLongValue("expiresAt") <= now)
      throw invalid();
    String scopeMode = claims.getString("classScopeMode");
    boolean callerScope = SCOPE_CALLER.equals(scopeMode);
    boolean restrictedScope = SCOPE_RESTRICTED.equals(scopeMode);
    List<String> readClasses = claims.getList("classNames", String.class);
    if ((!callerScope && !restrictedScope) || readClasses == null) throw invalid();
    if (callerScope && (!readClasses.isEmpty() || claims.getString("contextId") != null
        || claims.getString("executionKind") != null))
      throw invalid();
    if (ACTION_EXECUTION.equals(claims.getString("purpose"))
        && claims.getList("writeClassNames", String.class) == null)
      throw invalid();
    String domain = claims.getString("domainId");
    Integer count = jdbc.queryForObject(
        "SELECT count(*) FROM query_runtime_grants WHERE id=? AND run_id=? AND domain_id=?"
            + " AND expires_at>? AND revoked=false",
        Integer.class, claims.getString("jti"), runId, domain, now);
    if (count == null || count != 1) throw invalid();
    for (String id : claims.getList("ancestors", String.class)) {
      Integer active = jdbc.queryForObject(
          "SELECT count(*) FROM query_runtime_grants WHERE id=? AND domain_id=? AND expires_at>? AND revoked=false",
          Integer.class, id, domain, now);
      if (active == null || active != 1) throw invalid();
    }

    if (claims.getString("executionKind") != null && (claims.getString("contextId") == null
        || !"sandbox".equals(claims.getString("target")))) throw invalid();
    if (claims.getString("contextId") != null)
      requireContext(claims, claims.getString("userId"), domain, readClasses);
    return claims;
  }

  private JSONObject decode(String token) {
    String[] parts = token.split("\\.");
    if (parts.length != 3 || !parts[0].equals("oq") || !equal(sign(parts[1]), parts[2])) throw invalid();
    try {
      return JSON.parseObject(Base64.getUrlDecoder().decode(parts[1]));
    } catch (IllegalArgumentException | JSONException error) {
      throw invalid();
    }
  }

  private static boolean runIdMatches(String runId, JSONObject claims) {
    return runId != null && runId.equals(claims.getString("runId"));
  }

  private ExecutionTarget requireContext(JSONObject binding, String user, String domain, List<String> classes) {
    String context = binding.getString("contextId");
    boolean trial = "action-trial".equals(binding.getString("executionKind"));
    if (!trial) throw forbidden();
    var initiator = binding.getString("initiatorUserId");
    var target = contexts.requireActionTrial(context, initiator == null ? user : initiator, domain);
    if (!classes.isEmpty()) target.requireClasses(classes);
    if (!target.sandboxId().equals(binding.getString("contextSandboxId"))) throw forbidden();
    return target;
  }

  private static String sandboxId(String sandbox) {
    return ServiceConst.NOT_SANDBOX.equals(sandbox) ? null : sandbox;
  }

  private static Set<QueryGrantOperation> operationKeys(JSONObject claims) {
    var keys = new HashSet<QueryGrantOperation>();
    for (String key : claims.getList("operations", String.class)) keys.add(QueryGrantOperation.valueOf(key));
    return keys;
  }

  private static boolean allowsDelegation(JSONObject parent, String childPurpose) {
    return switch (parent.getString("purpose")) {
      case "user-read", "knowledge-governance", ACTION_EXECUTION -> false;
      case "authoring-test" -> childPurpose.equals(parent.getString("delegatedPurpose"));
      case "retrieval-exploration", "ontology-generation", "sandbox-write" ->
          "user-read".equals(childPurpose);
      default -> false;
    };
  }

  private static Set<QueryGrantOperation> operations(String purpose, JSONObject binding) {
    var operations = new HashSet<QueryGrantOperation>();
    switch (purpose) {
      case "retrieval-exploration" -> {
        operations.addAll(QueryGrantOperation.QUERY);
        operations.addAll(QueryGrantOperation.RETRIEVAL);
      }
      case "user-read" -> {
        operations.add(QueryGrantOperation.DATA_QUERY);
        operations.add(QueryGrantOperation.DATA_DISTINCT);
      }
      case ACTION_EXECUTION -> {
        operations.addAll(QueryGrantOperation.WRITE);
        operations.add(QueryGrantOperation.OPPORTUNITY_ARCHIVE_HISTORY);
        operations.add(QueryGrantOperation.ATTACH_VECTOR_RESOURCE);
        operations.add(QueryGrantOperation.DETACH_VECTOR_RESOURCE);
        operations.add(QueryGrantOperation.DATA_QUERY);
        operations.add(QueryGrantOperation.DATA_DISTINCT);
      }
      case "sandbox-write" -> {
        operations.addAll(QueryGrantOperation.WRITE);
        if ("action-trial".equals(binding.getString("executionKind"))) {
          operations.add(QueryGrantOperation.DATA_QUERY);
          operations.add(QueryGrantOperation.DATA_DISTINCT);
        } else operations.addAll(QueryGrantOperation.QUERY);
      }
      case "ontology-generation" -> {
        operations.addAll(QueryGrantOperation.QUERY);
        operations.addAll(QueryGrantOperation.GENERATION);
      }
      case "knowledge-governance" -> operations.add(QueryGrantOperation.GOVERNANCE_ACTION);
      default -> throw new IllegalArgumentException("Invalid grant purpose");
    }
    return operations;
  }

  public static boolean isActionExecution(JSONObject claims) {
    return ACTION_EXECUTION.equals(claims.getString("purpose"));
  }

  public static boolean hasWriteClassScope(JSONObject claims) {
    return claims != null && (isActionExecution(claims) || claims.containsKey("writeClassNames"));
  }

  public static List<String> writeClassNames(JSONObject claims) {
    if (claims == null) return List.of();
    List<String> classes = claims.getList("writeClassNames", String.class);
    return classes == null ? List.of() : List.copyOf(classes);
  }

  public static ExecutionTarget.ClassScopeMode classScopeMode(JSONObject claims) {
    if (claims == null) return ExecutionTarget.ClassScopeMode.CALLER;
    String mode = claims.getString("classScopeMode");
    if (SCOPE_CALLER.equals(mode)) return ExecutionTarget.ClassScopeMode.CALLER;
    if (SCOPE_RESTRICTED.equals(mode)) return ExecutionTarget.ClassScopeMode.RESTRICTED;
    List<String> classes = claims.getList("classNames", String.class);
    boolean restricted = claims.getString("contextId") != null
        || "action-trial".equals(claims.getString("executionKind"))
        || (classes != null && !classes.isEmpty());
    return restricted ? ExecutionTarget.ClassScopeMode.RESTRICTED : ExecutionTarget.ClassScopeMode.CALLER;
  }

  /**
   * Single write-class authorization gate shared by write-function and vector-resource endpoints.
   * Action executions (both live and sandbox trial) and any grant carrying explicit writeClassNames
   * require every written class to be listed in {@code writeClassNames} and within any restricted
   * caller/sandbox class ceiling.
   */
  public static void requireWriteClasses(JSONObject claims, String... names) {
    requireWriteClasses(claims, null, null, names);
  }

  public static void requireWriteClasses(JSONObject claims, String lang, LangService langService, String... names) {
    if (claims == null)
      throw new ResponseStatusException(HttpStatus.FORBIDDEN, "A scoped write grant is required");
    if (names == null || names.length == 0)
      throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Class is outside this operation");
    List<String> requested = List.of(names);
    if (hasWriteClassScope(claims)) {
      List<String> writeScope = writeClassNames(claims);
      List<String> unlisted = requested.stream().filter(name -> !writeScope.contains(name)).distinct().toList();
      if (!unlisted.isEmpty()) {
        String joined = String.join(", ", unlisted);
        throw new ResponseStatusException(HttpStatus.FORBIDDEN,
            writeClassUnlistedMessage(joined, lang, langService));
      }
    }
    var target = target(claims);
    if (target.restricted() && !target.allowsClasses(requested)) {
      throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Class is outside this operation");
    }
  }

  /**
   * Enforces write-class scope and records the host-owned refusal message on the active runtime
   * grant so {@code PythonExecuteServiceImpl} surfaces it through {@code ErrorText.pythonError}
   * instead of collapsing the Python failure into a bare {@code RuntimeError} frame.
   */
  public void enforceWriteClasses(JSONObject claims, String lang, LangService langService, String... names) {
    try {
      requireWriteClasses(claims, lang, langService, names);
    } catch (ResponseStatusException denied) {
      if (claims != null && denied.getReason() != null && !denied.getReason().isBlank()) {
        recordQueryError(claims, denied.getReason());
      }
      throw denied;
    }
  }

  private static String writeClassUnlistedMessage(String classes, String lang, LangService langService) {
    if (langService != null) {
      String template = langService.get(lang == null || lang.isBlank() ? "en" : lang, "Action.writeClassNotInExplanation");
      if (template != null && !template.isBlank() && !"Action.writeClassNotInExplanation".equals(template)) {
        return template.contains("{0}") ? template.replace("{0}", classes) : template + ": " + classes;
      }
    }
    if (lang != null && lang.toLowerCase(java.util.Locale.ROOT).startsWith("zh")) {
      return "解读没有列出这次写入：" + classes + "。请重新解读后重试；若反复解读仍无法识别动态写入类，请在代码中写明要写入的类。";
    }
    return "Code explanation did not list this write: " + classes
        + ". Re-explain the action and retry; if dynamic write classes are still missed, make the written class explicit in code.";
  }

  /** Invoked after verifyRequest and edition-specific restoration of the credential's current caller. */
  public void requireActionOwner(JSONObject claims, User user, ActionRuntimeGrant.Owner owner) throws Exception {
    var action = claims.getJSONObject("actionExecution").toJavaObject(ActionRuntimeGrant.class);
    if (!action.domainId().equals(user.getDomainId()) || !action.userId().equals(user.getId()))
      throw new OwnerRefusal("ACTION_SUBJECT_MISMATCH", "The current user does not match the action execution.");
    if (owner instanceof ActionRuntimeGrant.GrantAwareOwner grantAware) {
      grantAware.requireCurrent(user, action, target(claims), claims);
    } else {
      owner.requireCurrent(user, action, target(claims));
    }
  }

  public static ExecutionTarget target(JSONObject claims) {
    List<String> classes = claims.getList("classNames", String.class);
    return new ExecutionTarget(claims.getString("contextId"), claims.getString("sandboxId"),
        classes == null ? List.of() : classes, claims.getLong("expiresAt"),
        claims.getString("executionUserId"), claims.getString("initiatorUserId"),
        "action-trial".equals(claims.getString("executionKind")), classScopeMode(claims));
  }

  /** Adapt scope at a trusted request boundary; ordinary identities are still resolved by their owner. */
  public static AuthorizationService.CredentialLimit limit(HttpServletRequest request) {
    return limit((JSONObject) request.getAttribute(ATTRIBUTE));
  }

  static AuthorizationService.CredentialLimit limit(JSONObject claims) {
    if (claims == null) return AuthorizationService.CredentialLimit.UNRESTRICTED;
    var target = target(claims);
    var operations = operationKeys(claims);
    return operation -> operation instanceof AuthorizationService.Data data
        && (operations.stream().anyMatch(QueryGrantOperation.QUERY::contains)
            || operations.stream().anyMatch(QueryGrantOperation.WRITE::contains))
        && target.expiresAt() > System.currentTimeMillis()
        && target.allowsClasses(data.classes());
  }

  private static ResponseStatusException invalid() {
    return new ResponseStatusException(HttpStatus.UNAUTHORIZED, "Invalid, expired or revoked query grant");
  }

  private static ResponseStatusException forbidden() {
    return new ResponseStatusException(HttpStatus.FORBIDDEN, "This grant cannot call this operation");
  }

  public void revoke(String domainId, String runId) {
    var ids = upstreamCredentials == null ? List.<String>of()
        : jdbc.queryForList("SELECT id FROM query_runtime_grants WHERE domain_id=? AND run_id=?",
            String.class, domainId, runId);
    jdbc.update(
        "UPDATE query_runtime_grants SET revoked=true WHERE domain_id=? AND run_id=?",
        domainId,
        runId);
    if (upstreamCredentials != null) upstreamCredentials.revokeGrants(ids);
  }

  /** Only the query executor writes this already classified error, never the Python process. */
  public void recordQueryError(JSONObject grant, String message) {
    jdbc.update("UPDATE query_runtime_grants SET query_error=? WHERE id=? AND run_id=? AND domain_id=? AND revoked=false AND expires_at>?",
        message, grant.getString("jti"), grant.getString("runId"), grant.getString("domainId"), System.currentTimeMillis());
  }

  public String queryError(String domainId, String runId) {
    var errors = jdbc.queryForList("SELECT query_error FROM query_runtime_grants WHERE domain_id=? AND run_id=? AND query_error IS NOT NULL ORDER BY expires_at DESC LIMIT 1",
        String.class, domainId, runId);
    return errors.isEmpty() ? null : errors.get(0);
  }
}
