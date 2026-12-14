package io.ontomato.dataengine.service.sys;

import cn.dev33.satoken.stp.StpInterface;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.sys.bean.EffectivePermissionView;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.List;
import java.util.Objects;
import java.util.Set;
import java.util.function.Supplier;

public interface UserPermissionSvc extends StpInterface {
    User refreshCurUserPermission();

    /** Restore the local identity and roles for a verified login session. */
    User restoreLoginUser(String userId, String domainId);

    User populateRoles(User user);

    /** Whether this request has already resolved this active domain member. */
    boolean hasResolvedDomainMember(String userId, String domainId);

    /** Reuse subject facts during a synchronous read. */
    default <T> T withReadAuthorization(String userId, String domainId, Supplier<T> read) {
        return read.get();
    }

    List<String> getRoleList(String userId, String domainId);

    Set<String> getEffectiveRoleIds(String userId, String domainId);

    RoleResolution resolveRoles(String userId, String domainId);

    Set<String> getRoleOrganizationRoots(String userId, String domainId, String roleId);

    UserDataPermission getDataPermission(String userId, String domainId);

    EffectivePermissionView getEffectivePermissionView(String userId, String domainId);

    private User credentialUser(Object loginId) {
        User current = SystemUtils.getCurUser();
        SystemUtils.assertTrue(current != null && Objects.equals(loginId, current.getId()),
                GovernanceRefusals.currentCopy().get("auth.error.credentialExpired"));
        return current;
    }

    @Override
    default List<String> getPermissionList(Object loginId, String loginType) {
        return List.of();
    }

    @Override
    default List<String> getRoleList(Object loginId, String loginType) {
        return ((UserDetail) credentialUser(loginId)).getRoles();
    }
}
