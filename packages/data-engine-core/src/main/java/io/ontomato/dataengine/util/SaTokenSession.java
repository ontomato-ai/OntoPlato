package io.ontomato.dataengine.util;

import java.util.Objects;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.core.utils.CommUtils;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.impl.UserPermissionSvcImpl;

import cn.dev33.satoken.session.SaSession;
import cn.dev33.satoken.session.SaTerminalInfo;
import cn.dev33.satoken.stp.StpUtil;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

public class SaTokenSession {

    public static final String API_KEY_HASH = "API_KEY_HASH";

    /** Discard the current request snapshot when a permission change commits. */
    public static void invalidateAuthorizationCache() {
        if (!TransactionSynchronizationManager.isSynchronizationActive()) {
            UserPermissionSvcImpl.invalidateCurrentAuthorization();
            return;
        }
        TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
            @Override
            public void afterCommit() {
                UserPermissionSvcImpl.invalidateCurrentAuthorization();
            }
        });
    }

    public static User refreshCurUser() {
        return StpUtil.isLogin() ? getUserByToken(StpUtil.getTokenValue(), true) : null;
    }

    public static User getUserByToken(String token) {
        return getUserByToken(token, false);
    }

    /** Whether the given token belongs to an interactive login session (a login token whose session no API Key opened). */
    public static boolean isInteractiveToken(String token) {
        return !CommUtils.isEmpty(token) && !isApiKeySession(token);
    }

    /** Whether the current request rides an interactive login: a login token whose session no API Key opened. */
    public static boolean isInteractiveLogin() {
        return ApiKeyRequest.current() == null && StpUtil.isLogin() && isInteractiveToken(StpUtil.getTokenValue());
    }

    /** Whether the token belongs to a session that an API Key, external or internal, opened rather than a login. */
    public static boolean isApiKeySession(String token) {
        if (CommUtils.isEmpty(token)) return false;
        SaSession session = StpUtil.stpLogic.getTokenSessionByToken(token, false);
        return session != null && session.get(API_KEY_HASH) != null;
    }

    public static void removeExpiredTokens(String userId) {
        SaSession account = StpUtil.getSessionByLoginId(userId, false);
        if (account == null) return;
        for (SaTerminalInfo terminal : account.terminalListCopy()) {
            if (StpUtil.getLoginIdByToken(terminal.getTokenValue()) == null) {
                account.removeTerminal(terminal.getTokenValue());
            }
        }
    }

    public static User getVerifiedCurrentUser() {
        return getUserByToken(StpUtil.getTokenValue());
    }

    private static User getUserByToken(String token, boolean refresh) {
        SaSession session = verifiedSession(token);
        if (session == null) return null;
        if (refresh) UserPermissionSvcImpl.invalidateCurrentAuthorization();
        User resolved = sessionUser(session);
        if (refresh && resolved != null) session.set(SystemUtils.USER_KEY, resolved);
        return resolved;
    }

    private static SaSession verifiedSession(String token) {
        if (CommUtils.isEmpty(token)) return null;
        if (StpUtil.getLoginIdByToken(token) == null) return null;
        SaSession session = StpUtil.stpLogic.getTokenSessionByToken(token, false);
        if (session == null) return null;
        if (session.get(API_KEY_HASH) == null && idleTimeout() > 0
                && StpUtil.stpLogic.getTokenActiveTimeoutByToken(token) < 0) return null;
        return session;
    }

    public static long idleTimeout() {
        return StpUtil.stpLogic.getConfigOrGlobal().getActiveTimeout();
    }

    /** Called only after a foreground activity request has validated the current interactive login. */
    public static void recordForegroundActivity(String token) {
        long timeout = idleTimeout();
        if (timeout <= 0 || StpUtil.stpLogic.getTokenActiveTimeoutByToken(token) < 0) return;
        long last = StpUtil.stpLogic.getTokenLastActiveTime(token);
        long minInterval = Math.max(1, Math.min(60, timeout / 3)) * 1000;
        if (last > 0 && System.currentTimeMillis() - last >= minInterval) {
            StpUtil.stpLogic.updateLastActiveToNow(token);
        }
    }

    private static User sessionUser(SaSession session) {
        User captured = (User) session.get(SystemUtils.USER_KEY);
        if (captured == null) return null;
        var permissions = SpringBeanUtil.getBean(UserPermissionSvc.class);
        String keyHash = (String) session.get(API_KEY_HASH);
        if (keyHash == null) {
            return permissions.restoreLoginUser(captured.getId(), captured.getDomainId());
        }
        var current = SpringBeanUtil.getBean(UserSvc.class).getUserByApiKeyHash(keyHash);
        if (current == null || !Objects.equals(captured.getId(), current.getId())
                || !Objects.equals(captured.getDomainId(), current.getDomainId())) return null;
        return permissions.populateRoles(current);
    }
}
