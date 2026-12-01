package io.ontomato.dataengine.service.sys.impl;

import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.IdentityService;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.ApiKeyRequest;
import io.ontomato.dataengine.util.SystemUtils;

import cn.dev33.satoken.stp.StpUtil;
import lombok.RequiredArgsConstructor;
import io.ontomato.dataengine.util.SaTokenSession;

/**
 * Enterprise edition (user/permission) identity implementation: resolves the current user from the sa-token session, and resolves data permissions by role/position.
 */
@Component
@RequiredArgsConstructor
public class SaTokenIdentityService implements IdentityService {
    @Override public void requireQueryAccess(String userId, String domainId) {
        if (domainId == null || (!userPermissionSvc.hasResolvedDomainMember(userId, domainId)
                && memberships.identity(userId, domainId) == null)) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "An active domain member is required");
        }
    }

    @Override public void requireQueryAccess() {
        User user = getCurrentUser();
        if (user == null) throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "The user credential expired");
        getCurrentCredentialExpiresAt();
        requireQueryAccess(user.getId(), user.getDomainId());
    }

    @Override public Long getCurrentCredentialExpiresAt() {
        ApiKeyRequest apiKey = ApiKeyRequest.current();
        if (apiKey != null) {
            Long expiresAt = apiKey.expiresAt();
            if (expiresAt != null && expiresAt <= System.currentTimeMillis())
                throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "The user credential expired");
            return expiresAt;
        }
        long seconds = StpUtil.getTokenTimeout();
        if (seconds == -1) return null;
        if (seconds <= 0) throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "The user credential expired");
        return System.currentTimeMillis() + seconds * 1000L;
    }

    private final UserPermissionSvc userPermissionSvc;
    private final DomainMembershipSvc memberships;

    @Override
    public User getCurrentUser() {
        ApiKeyRequest apiKey = ApiKeyRequest.current();
        if (apiKey != null) return userPermissionSvc.populateRoles(apiKey.user());
        return StpUtil.isLogin() ? SaTokenSession.getUserByToken(StpUtil.getTokenValue()) : null;
    }

    @Override
    public User verifyWorkbenchPanelViewer() {
        ApiKeyRequest apiKey = ApiKeyRequest.current();
        if (apiKey != null)
            return apiKey.expiresAt() == null || apiKey.expiresAt() > System.currentTimeMillis() ? apiKey.user() : null;
        return SaTokenSession.getVerifiedCurrentUser();
    }

    @Override
    public String getCurrentUserId() {
        User user = getCurrentUser();
        return user == null ? null : user.getId();
    }

    @Override
    public UserDataPermission getCurrentUserDataPermission() {
        User user = getCurrentUser();
        SystemUtils.assertNotEmpty(user, "Credentials have expired!");
        return userPermissionSvc.getDataPermission(user.getId(), user.getDomainId());
    }
}
