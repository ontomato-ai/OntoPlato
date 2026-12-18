package io.ontomato.dataengine.service.identity;

import io.ontomato.dataengine.config.PlatformRefusalException;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import io.ontomato.dataengine.util.ApiKeyRequest;
import io.ontomato.dataengine.util.SystemUtils;

import cn.dev33.satoken.stp.StpUtil;
import lombok.RequiredArgsConstructor;
import io.ontomato.dataengine.util.SaTokenSession;

/** Resolves request identities and their effective data permissions. */
@Component
@RequiredArgsConstructor
public class SaTokenIdentityService {
    public void requireQueryAccess(String userId, String domainId) {
        if (!hasQueryAccess(userId, domainId)) {
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "DOMAIN_MEMBER_REQUIRED",
                    GovernanceRefusals.currentCopy().get("auth.error.domainMemberRequired"));
        }
    }

    public void requireQueryAccess() {
        User user = getCurrentUser();
        if (user == null) {
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED,
                    GovernanceRefusals.currentCopy().get("auth.error.credentialExpired"));
        }
        getCurrentCredentialExpiresAt();
        requireQueryAccess(user.getId(), user.getDomainId());
    }

    public Long getCurrentCredentialExpiresAt() {
        ApiKeyRequest apiKey = ApiKeyRequest.current();
        if (apiKey != null) {
            Long expiresAt = apiKey.expiresAt();
            if (expiresAt != null && expiresAt <= System.currentTimeMillis())
                throw new ResponseStatusException(HttpStatus.UNAUTHORIZED,
                        GovernanceRefusals.currentCopy().get("auth.error.credentialExpired"));
            return expiresAt;
        }
        long seconds = StpUtil.getTokenTimeout();
        if (seconds == -1) return null;
        if (seconds <= 0) {
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED,
                    GovernanceRefusals.currentCopy().get("auth.error.credentialExpired"));
        }
        return System.currentTimeMillis() + seconds * 1000L;
    }

    private final UserPermissionSvc userPermissionSvc;
    private final DomainMembershipSvc memberships;

    public User getCurrentUser() {
        ApiKeyRequest apiKey = ApiKeyRequest.current();
        if (apiKey != null) return userPermissionSvc.populateRoles(apiKey.user());
        return StpUtil.isLogin() ? SaTokenSession.getUserByToken(StpUtil.getTokenValue()) : null;
    }

    public User verifyWorkbenchPanelViewer() {
        ApiKeyRequest apiKey = ApiKeyRequest.current();
        if (apiKey != null)
            return apiKey.expiresAt() == null || apiKey.expiresAt() > System.currentTimeMillis() ? apiKey.user() : null;
        return SaTokenSession.getVerifiedCurrentUser();
    }

    public boolean isInteractiveLogin() {
        return SaTokenSession.isInteractiveLogin();
    }

    /**
     * Returns the interactive login session token authenticating the current servlet request when
     * it belongs to the exact {@code (userId, domainId)}, or {@code null} for non-interactive,
     * API-key, query-grant, service, or mismatched calls.
     */
    public String getCurrentInteractiveSessionToken(String userId, String domainId) {
        return SaTokenSession.currentInteractiveTokenFor(userId, domainId);
    }

    public boolean interactiveLogin(jakarta.servlet.http.HttpServletRequest request, User user) {
        if (user == null || ApiKeyRequest.from(request) != null || !isInteractiveLogin()
                || request.getAttribute(io.ontomato.dataengine.service.QueryGrantService.ATTRIBUTE) != null
                || request.getHeader(io.ontomato.dataengine.applications.ApplicationShareLinks.HEADER) != null
                || request.getHeader(io.ontomato.dataengine.service.agent.OntologyAgentAccess.AGENT_EXECUTION_HEADER) != null
                || request.getHeader(io.ontomato.dataengine.service.agent.AgentExecutionScope.CALLER_HEADER) != null
                || request.getHeader("X-Ontomato-Caller") != null
                || io.ontomato.dataengine.service.PreviewExecution.hasExecutionContext(request)
                || getCurrentInteractiveSessionToken(user.getId(), user.getDomainId()) == null) return false;
        return hasQueryAccess(user.getId(), user.getDomainId());
    }

    private boolean hasQueryAccess(String userId, String domainId) {
        return domainId != null && (userPermissionSvc.hasResolvedDomainMember(userId, domainId)
                || memberships.identity(userId, domainId) != null);
    }

    public String getCurrentUserId() {
        User user = getCurrentUser();
        return user == null ? null : user.getId();
    }

    public UserDataPermission getCurrentUserDataPermission() {
        User user = getCurrentUser();
        SystemUtils.assertNotEmpty(user, GovernanceRefusals.currentCopy().get("auth.error.credentialExpired"));
        return userPermissionSvc.getDataPermission(user.getId(), user.getDomainId());
    }

    /** The Workbench uses the authenticated user's id. */
    public String workbenchSubjectId(User user) {
        return user.getId();
    }
}
