package io.ontomato.dataengine.service.identityplugin;

import java.util.List;
import java.util.Objects;

import org.springframework.stereotype.Service;

import io.ontomato.dataengine.dao.sys.CSysDomainMembership;
import io.ontomato.dataengine.dao.sys.CSysUser;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.AuthPolicy;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.VerifiedExternalIdentity;
import io.ontomato.dataengine.service.sys.RoleSvc;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.service.sys.bean.UserDetailFactory;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import io.ontomato.dataengine.util.SystemUtils;
import lombok.RequiredArgsConstructor;

/**
 * 外部已验真身份到本地账号的唯一落地入口（账密插件与跳转插件共用）。
 *
 * <p>核心不变量：
 * <ul>
 *   <li>superAdmin 与域内置管理员（is_admin=1）永远只走本地登录，绝不通过外部插件认证或建号；</li>
 *   <li>同部署内所有插件对同一 loginCode 指代同一自然人，已有在用账号直接复用，绝不覆写资料、密码、角色或域；</li>
 *   <li>已停用或已删除账号一律拒绝，绝不复活；</li>
 *   <li>仅当平台策略 autoProvision=true 且本地无此账号时首次创建无密码账号并套用平台侧初始域与初始角色（永不重放）。</li>
 * </ul>
 */
@Service
@RequiredArgsConstructor
public class ExternalIdentityResolver {

    private final SysUserDao userDao;
    private final SysDomainMembershipDao membershipDao;
    private final DomainMembershipSvc memberships;
    private final RoleSvc roleSvc;

    /** 判断某 loginCode 是否对应 superAdmin 或任一域的内置管理员（用于账密登录前拦截，防口令发往插件）。 */
    public boolean isBuiltinLoginCode(String loginCode) {
        if (SystemUtils.isEmpty(loginCode)) {
            return false;
        }
        List<SysUser> rows = userDao.queryList(CSysUser.builder().loginCodeEqual(loginCode.trim()).build());
        for (SysUser user : rows) {
            if (isBuiltinUserId(user.getId())) {
                return true;
            }
        }
        return false;
    }

    public boolean isBuiltinUserId(String userId) {
        if (SystemUtils.isEmpty(userId)) {
            return false;
        }
        if (SystemUtils.SUPER_ADMIN.equals(userId)) {
            return true;
        }
        return !membershipDao.queryList(CSysDomainMembership.builder()
                .userIdEqual(userId).isAdmin(1).build()).isEmpty();
    }

    /**
     * 将已验真的外部身份落到本地有效普通账号；不合法时抛出携带规范错误码的 {@link IdentityPluginException}。
     */
    public UserDetail resolve(String pluginId, VerifiedExternalIdentity identity, AuthPolicy policy) {
        if (identity == null || identity.loginCode() == null || identity.loginCode().isBlank()) {
            throw new IdentityPluginException(400, "INVALID_REQUEST",
                    GovernanceRefusals.currentCopy().get("auth.error.invalidLoginRequest"),
                    "identity.loginCode is required");
        }
        String loginCode = identity.loginCode().trim();

        UserDetail existing = lookupExistingOrReject(loginCode);
        if (existing != null) {
            return existing;
        }
        if (!policy.autoProvision()) {
            throw new IdentityPluginException(403, "ACCOUNT_NOT_FOUND",
                    GovernanceRefusals.currentCopy().get("auth.error.accountNotFound"),
                    "Local account [" + loginCode + "] does not exist");
        }

        synchronized (userDao) {
            UserDetail doubleChecked = lookupExistingOrReject(loginCode);
            if (doubleChecked != null) {
                return doubleChecked;
            }
            SysUser sysUser = new SysUser();
            sysUser.setLoginCode(loginCode);
            sysUser.setUserName(nonBlank(identity.userName(), loginCode));
            sysUser.setEmail(identity.email());
            sysUser.setMobileNumber(identity.mobileNumber());
            sysUser.setImsAdress(identity.imsAddress());
            sysUser.setNotes(identity.notes());
            // 外部开户账号不设本地口令，避免被空密码匹配
            sysUser.setLoginPasswd("");
            sysUser.setUserOrigin("plugin:" + pluginId);
            sysUser.setActive(1);
            sysUser.setEnable(1);
            String userId = userDao.insert(sysUser);
            sysUser.setId(userId);

            for (String domainId : policy.provisionDomainIds()) {
                memberships.add(userId, domainId, false);
                if (!policy.provisionRoleNames().isEmpty()) {
                    List<String> roleIds = roleSvc.getRolesByName(policy.provisionRoleNames(), domainId)
                            .stream().map(SysRole::getId).toList();
                    if (!roleIds.isEmpty()) {
                        roleSvc.addUserRolesRlt(userId, roleIds, domainId);
                    }
                }
            }
            return UserDetailFactory.from(sysUser);
        }
    }

    private UserDetail lookupExistingOrReject(String loginCode) {
        List<SysUser> rows = userDao.queryList(CSysUser.builder().loginCodeEqual(loginCode).build());
        if (rows.isEmpty()) {
            return null;
        }
        if (rows.size() > 1) {
            throw new IdentityPluginException(403, "ACCOUNT_AMBIGUOUS",
                    GovernanceRefusals.currentCopy().get("auth.error.accountAmbiguous"),
                    "Multiple local accounts share loginCode [" + loginCode + "]");
        }
        SysUser user = rows.getFirst();
        if (isBuiltinUserId(user.getId())) {
            throw new IdentityPluginException(403, "BUILTIN_ACCOUNT_FORBIDDEN",
                    GovernanceRefusals.currentCopy().get("auth.error.builtinAccountForbidden"),
                    "Built-in administrator accounts must sign in locally");
        }
        if (!Objects.equals(1, user.getActive()) || !Objects.equals(1, user.getEnable())) {
            throw new IdentityPluginException(403, "ACCOUNT_DISABLED",
                    GovernanceRefusals.currentCopy().get("auth.error.accountDisabled"),
                    "Local account [" + loginCode + "] is disabled or deleted");
        }
        return UserDetailFactory.from(user);
    }

    private static String nonBlank(String value, String fallback) {
        return value == null || value.isBlank() ? fallback : value.trim();
    }
}
