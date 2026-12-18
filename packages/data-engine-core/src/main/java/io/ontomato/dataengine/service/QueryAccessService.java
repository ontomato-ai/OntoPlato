package io.ontomato.dataengine.service;

import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter.Feature;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.applications.ApplicationShareContext;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import jakarta.servlet.http.HttpServletRequest;
import java.util.concurrent.Callable;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

/** HTTP query authorization composes identity/permissions above the grant lifecycle. */
@Service
public class QueryAccessService {
  private final SaTokenIdentityService identity;
  private final UserPermissionSvc permissions;
  private final QueryGrantService grants;

  public QueryAccessService(
      SaTokenIdentityService identity, UserPermissionSvc permissions, QueryGrantService grants) {
    this.identity = identity;
    this.permissions = permissions;
    this.grants = grants;
  }

  public String issueExploration(Access access, JSONObject body) {
    long expiresAt = java.time.Instant.parse(body.getString("expiresAt")).toEpochMilli();
    Long userExpiry = access.expiresAt();
    if (userExpiry != null) expiresAt = Math.min(expiresAt, userExpiry);
    if (access.grant() != null)
      throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "CREDENTIAL_SCOPE", "Exploration requires an authenticated caller");
    var scoped = new Access(access.user(), access.permission(), null, null, access.expiresAt(),
        QueryGrantService.intersectClasses(access.classNames(),
            classScope(access.permission(), body.getList("classNames", String.class))), access.target(),
        access.executionUserId(), access.initiatorUserId(), access.credentialLimit(), access.originSessionToken());
    return grants.issueForTarget(
        "retrieval-exploration", body.getString("runtimeRunId"), expiresAt, scoped,
        JSONObject.of(
            "servicePrincipal",
            "ontology",
            "retrievalId",
            body.getString("retrievalId"),
            "sessionId",
            body.getString("runtimeSessionId"), "executionUserId", access.executionUserId(), "initiatorUserId", access.initiatorUserId()));
  }

  @org.springframework.beans.factory.annotation.Autowired private io.ontomato.dataengine.episteme.EpistemeSpaceAccess knowledgeSpaces;
  @org.springframework.beans.factory.annotation.Autowired(required = false) private DomainMembershipSvc memberships;

  public Access access(HttpServletRequest request) {
    JSONObject grant = (JSONObject) request.getAttribute(QueryGrantService.ATTRIBUTE);
    if (grant != null) {
      String userId = grant.getString("userId"), domain = grant.getString("domainId");
      if ("retrieval-exploration".equals(grant.getString("purpose")))
        identity.requireQueryAccess(userId, domain);
      User resolved = memberships == null ? null : memberships.identity(userId, domain);
      User user = resolved != null ? resolved : new GrantUser(userId, domain);
      var permission = permissions.getDataPermission(userId, domain);
      if (knowledgeSpaces != null) knowledgeSpaces.constrainToScopes(permission, userId, domain, grant.getList("knowledgeSpaceIds", String.class));
      return new Access(
          user,
          permission,
          grant,
          request.getHeader("tk"),
          grant.getLong("expiresAt")).withExecution(grant.getString("executionUserId"), grant.getString("initiatorUserId"));
    }
    return userAccess(request, true);
  }

  public Access personalAccess(HttpServletRequest request) {
    User user = identity.getCurrentUser();
    if (!identity.interactiveLogin(request, user))
      throw new ResponseStatusException(HttpStatus.FORBIDDEN, "An interactive domain member is required.");
    return userAccess(user, true);
  }

  public Access forRetrievalAdmission(HttpServletRequest request) {
    if (request.getAttribute(QueryGrantService.ATTRIBUTE) != null)
      throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "CREDENTIAL_SCOPE", "A current user credential is required");
    return userAccess(request, false);
  }

  private Access userAccess(HttpServletRequest request, boolean query) {
    User user = identity.getCurrentUser();
    if (user == null || !user.isEnable())
      throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "Authentication is required");
    if (query) identity.requireQueryAccess();
    return userAccess(user, identity.interactiveLogin(request, user));
  }

  private Access userAccess(User user, boolean interactiveLogin) {
    return new Access(
        user, identity.getCurrentUserDataPermission(), null, null,
        identity.getCurrentCredentialExpiresAt())
        .withOriginSessionToken(identity.getCurrentInteractiveSessionToken(user.getId(), user.getDomainId()))
        .withInteractiveLogin(interactiveLogin);
  }

  /** Load the ordinary query facts for a verified viewer within the originating request's authorization scope. */
  public Access captureLivePanelAccess(User viewer, boolean interactiveLogin,
      Callable<UserDataPermission> livePermission) throws Exception {
    identity.requireQueryAccess(viewer.getId(), viewer.getDomainId());
    var permission = livePermission.call();
    return new Access(viewer, permission, null, null, identity.getCurrentCredentialExpiresAt())
        .withOriginSessionToken(identity.getCurrentInteractiveSessionToken(viewer.getId(), viewer.getDomainId()))
        .withInteractiveLogin(interactiveLogin);
  }

  public Access captureSharedPanelAccess(ApplicationShareContext share, Callable<UserDataPermission> livePermission) throws Exception {
    return new Access(share.user(), livePermission.call(), null, null, share.expiresAt(),
        java.util.List.of(), ExecutionTarget.LIVE, null, null, share.subject().identity().limit(), null);
  }

  public static java.util.List<String> classScope(UserDataPermission permission, java.util.List<String> requested) {
    java.util.List<String> selected = requested == null ? java.util.List.of() : requested;
    if (permission.isFullData()) return java.util.List.copyOf(selected);
    var available = permission.getFieldPermissions().stream().filter(p -> !p.isEmpty())
        .map(p -> p.getClassName()).distinct().filter(name -> selected.isEmpty() || selected.contains(name)).toList();
    if (available.isEmpty()) throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "CLASS_FORBIDDEN", "No authorized classes in the requested scope");
    return available;
  }

  /** Request authority is captured once; neither source beans nor accessor results can mutate it. */
  public record Access(
      User user, UserDataPermission permission, JSONObject grant, String credential, Long expiresAt,
      java.util.List<String> classNames, ExecutionTarget target, String executionUserId, String initiatorUserId,
      AuthorizationService.CredentialLimit credentialLimit, String originSessionToken, boolean interactiveLogin,
      boolean personalMetricAllowed) {
    public Access(User user, UserDataPermission permission, JSONObject grant, String credential, Long expiresAt,
        java.util.List<String> classNames, ExecutionTarget target, String executionUserId, String initiatorUserId,
        AuthorizationService.CredentialLimit credentialLimit, String originSessionToken, boolean interactiveLogin) {
      this(user, permission, grant, credential, expiresAt, classNames, target, executionUserId, initiatorUserId,
          credentialLimit, originSessionToken, interactiveLogin, false);
    }

    public Access withPersonalMetricAllowed(boolean allowed) {
      return new Access(user, permission, grant, credential, expiresAt, classNames, target,
          executionUserId, initiatorUserId, credentialLimit, originSessionToken, interactiveLogin, allowed);
    }

    public Access(User user, UserDataPermission permission, JSONObject grant, String credential, Long expiresAt,
        java.util.List<String> classNames, ExecutionTarget target, String executionUserId, String initiatorUserId,
        AuthorizationService.CredentialLimit credentialLimit, String originSessionToken) {
      this(user, permission, grant, credential, expiresAt, classNames, target, executionUserId, initiatorUserId,
          credentialLimit, originSessionToken, false);
    }

    private Access withInteractiveLogin(boolean interactive) {
      return new Access(user, permission, grant, credential, expiresAt, classNames, target,
          executionUserId, initiatorUserId, credentialLimit, originSessionToken, interactive);
    }
    public Access(User user, UserDataPermission permission, JSONObject grant, String credential, Long expiresAt,
        java.util.List<String> classNames, ExecutionTarget target, String executionUserId, String initiatorUserId) {
      this(user, permission, grant, credential, expiresAt, classNames, target, executionUserId, initiatorUserId, null, null);
    }
    public Access(User user, UserDataPermission permission, JSONObject grant, String credential, Long expiresAt,
        java.util.List<String> classNames, ExecutionTarget target, String executionUserId, String initiatorUserId,
        AuthorizationService.CredentialLimit credentialLimit) {
      this(user, permission, grant, credential, expiresAt, classNames, target, executionUserId, initiatorUserId, credentialLimit, null);
    }
    public Access(User user, UserDataPermission permission, JSONObject grant, String credential, Long expiresAt,
        java.util.List<String> classNames, ExecutionTarget target, String executionUserId, String initiatorUserId,
        String originSessionToken) {
      this(user, permission, grant, credential, expiresAt, classNames, target, executionUserId, initiatorUserId, null, originSessionToken);
    }
    public Access(User user, UserDataPermission permission, JSONObject grant, String credential, Long expiresAt, java.util.List<String> classNames, ExecutionTarget target) {
      this(user,permission,grant,credential,expiresAt,classNames,target,grant==null?null:grant.getString("executionUserId"),grant==null?null:grant.getString("initiatorUserId"), null, null);
    }
    public AuthorizationService.VerifiedIdentity verifiedIdentity() {
      return new AuthorizationService.VerifiedIdentity(
          user.getDomainId(), user.getId(), effectiveLimit(credentialLimit, grant), interactiveLogin);
    }

    private static AuthorizationService.CredentialLimit effectiveLimit(
        AuthorizationService.CredentialLimit credentialLimit, JSONObject grant) {
      return credentialLimit == null ? QueryGrantService.limit(grant) : credentialLimit;
    }

    public boolean ownsPersonalResource(String domain, String owner) {
      var subject = verifiedIdentity();
      return subject.interactiveLogin() && subject.limit() == AuthorizationService.CredentialLimit.UNRESTRICTED
          && subject.domainId().equals(domain) && subject.userId().equals(owner);
    }

    public boolean canPropagateUpstreamCredentials() {
      return PythonAuthority.samePrincipal(user == null ? null : user.getId(), executionUserId, initiatorUserId);
    }

    public Access withClassNames(java.util.List<String> classes) {
      return new Access(user, permission, grant, credential, expiresAt, classes, target,
          executionUserId, initiatorUserId, credentialLimit, originSessionToken, interactiveLogin, personalMetricAllowed);
    }

    public Access withOriginSessionToken(String token) {
      return new Access(user, permission, grant, credential, expiresAt, classNames, target,
          executionUserId, initiatorUserId, credentialLimit, canPropagateUpstreamCredentials() ? token : null, interactiveLogin, personalMetricAllowed);
    }

    public Access withExecution(String userId, String initiator) {
      return new Access(user,permission,grant,credential,expiresAt,classNames,target,userId,initiator,credentialLimit,
          PythonAuthority.samePrincipal(user == null ? null : user.getId(), userId, initiator) ? originSessionToken : null);
    }
    public Access(User user, UserDataPermission permission, JSONObject grant, String credential, Long expiresAt, java.util.List<String> classNames) {
      this(user,permission,grant,credential,expiresAt,classNames,ExecutionTarget.LIVE);
    }
    public Access withTarget(ExecutionTarget value) {
      String nextExecutor = value.initiatorUserId()!=null?value.executionUserId():executionUserId;
      String nextInitiator = value.initiatorUserId()!=null?value.initiatorUserId():initiatorUserId;
      return new Access(user,permission,grant,credential,expiresAt,value.restricted()?value.classNames():classNames,value,
          nextExecutor, nextInitiator, credentialLimit,
          PythonAuthority.samePrincipal(user == null ? null : user.getId(), nextExecutor, nextInitiator) ? originSessionToken : null,
          interactiveLogin && !value.restricted(), personalMetricAllowed && nextExecutor == null && nextInitiator == null);
    }
    public Access(User user, UserDataPermission permission, JSONObject grant, String credential, Long expiresAt) {
      this(user, permission, grant, credential, expiresAt,
          grant == null ? java.util.List.of() : grant.getList("classNames", String.class),
          grant == null ? ExecutionTarget.LIVE : QueryGrantService.target(grant));
    }
    public Access {
      boolean synthetic = user instanceof GrantUser
          || (user instanceof CapturedUser captured && captured.syntheticLoginCode());
      user = new CapturedUser(
          user.getId(), user.getLoginCode(), user.getUserName(), user.isEnable(), user.getDomainId(), synthetic);
      personalMetricAllowed = personalMetricAllowed && interactiveLogin && !target.restricted()
          && effectiveLimit(credentialLimit, grant) == AuthorizationService.CredentialLimit.UNRESTRICTED;
      permission = copyPermission(permission);
      grant = copyGrant(grant);
      classNames = classNames == null ? java.util.List.of() : java.util.List.copyOf(classNames);
      originSessionToken = PythonAuthority.samePrincipal(user.getId(), executionUserId, initiatorUserId)
          ? originSessionToken
          : null;
    }

    public boolean hasSyntheticLoginCode() {
      return user instanceof CapturedUser captured && captured.syntheticLoginCode();
    }

    @Override
    public UserDataPermission permission() {
      return copyPermission(permission);
    }

    @Override
    public JSONObject grant() {
      return copyGrant(grant);
    }

    @Override
    public String toString() {
      return "Access[userId=" + (user == null ? null : user.getId())
          + ", domainId=" + (user == null ? null : user.getDomainId())
          + ", hasGrant=" + (grant != null)
          + ", hasOriginSession=" + (originSessionToken != null)
          + ", executionUserId=" + executionUserId
          + ", initiatorUserId=" + initiatorUserId + "]";
    }

    private static UserDataPermission copyPermission(UserDataPermission value) {
      return value == null ? null : JSON.parseObject(
          JSON.toJSONString(value, Feature.WriteMapNullValue), UserDataPermission.class);
    }

    private static JSONObject copyGrant(JSONObject value) {
      return value == null ? null : JSON.parseObject(JSON.toJSONString(value, Feature.WriteMapNullValue));
    }
  }

  private record CapturedUser(
      String id, String loginCode, String userName, boolean enable, String domainId,
      boolean syntheticLoginCode) implements User {
    public String getId() { return id; }
    public String getLoginCode() { return loginCode; }
    public String getUserName() { return userName; }
    public boolean isEnable() { return enable; }
    public String getDomainId() { return domainId; }
  }

  public record GrantUser(String id, String domainId) implements User {
    public String getId() {
      return id;
    }

    public String getDomainId() {
      return domainId;
    }

    public String getLoginCode() {
      return id;
    }

    public String getUserName() {
      return id;
    }

    public boolean isEnable() {
      return true;
    }
  }
}
