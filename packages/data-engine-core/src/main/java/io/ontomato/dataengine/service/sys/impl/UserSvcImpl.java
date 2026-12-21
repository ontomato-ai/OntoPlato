package io.ontomato.dataengine.service.sys.impl;

import java.util.ArrayList;
import java.util.Collection;
import java.util.Date;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeMap;
import java.util.stream.Collectors;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;
import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.core.utils.UserEncryptUtil;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.service.sys.RoleSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.PasswordPolicy;
import cn.dev33.satoken.stp.StpUtil;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.service.sys.bean.DerivedPermissionAttribute;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeCatalog;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeSource;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeImport;
import io.ontomato.dataengine.service.sys.bean.UserBatchItem;
import io.ontomato.dataengine.service.sys.bean.UserBatchResult;
import io.ontomato.dataengine.service.sys.bean.ApiKeyBatchResult;
import io.ontomato.dataengine.service.sys.bean.UserInfo;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc.DomainOption;
import io.ontomato.dataengine.util.ApiKeyUtil;
import io.ontomato.dataengine.util.SystemUtils;
import lombok.RequiredArgsConstructor;
import io.ontomato.dataengine.util.SaTokenSession;
import io.ontomato.dataengine.service.sys.bean.UserDetailFactory;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;

@Service
@RequiredArgsConstructor
public class UserSvcImpl implements UserSvc {
    final SysUserDao userDao;
    final RoleSvc roleSvc;
    final SysUserPermissionAttrDao permissionAttrDao;
    final OrganizationSvc organizationSvc;
    final DomainMembershipSvc memberships;
    final SysDomainMembershipDao membershipDao;
    final SysApiKeyDao apiKeyDao;
    final TransactionTemplate transactions;
    final JdbcTemplate jdbcTemplate;
    final io.ontomato.dataengine.service.PlatformEvents platformEvents;
    final org.springframework.beans.factory.ObjectProvider<io.ontomato.dataengine.service.agent.KnowledgeGovernanceService> governance;
    final io.ontomato.dataengine.schedules.TaskStore scheduledTasks;
    final PermissionAttributeSources attributeSources;

    @Override
    public Page<UserInfo> getUserInfoPage(Integer pageNum, Integer pageSize, String username, String domainId) {
        SystemUtils.assertParamNotEmpty(domainId, "domainId");
        Map<String, SysDomainMembership> members = membershipDao.queryList(
                CSysDomainMembership.builder().domainIdEqual(domainId).build()).stream()
                .collect(Collectors.toMap(SysDomainMembership::getUserId, m -> m));
        if (members.isEmpty()) return new Page<>(pageNum, pageSize, 0, List.of());
        CSysUser cdt = CSysUser.builder().active(1).ids(members.keySet()).build();
        if (!SystemUtils.isEmpty(username)) cdt.setUserName(username);
        Page<SysUser> page = userDao.queryPage(pageNum, pageSize, cdt);
        Set<String> ids = page.getData().stream().map(SysUser::getId).collect(Collectors.toSet());
        Map<String, List<SysRole>> roles = roleSvc.getUserRoles(ids, domainId);
        Map<String, Map<String, List<String>>> attributes = getPermissionAttributes(ids, domainId);
        Set<String> keyHolders = apiKeyHolders(domainId, ids);
        List<UserInfo> data = page.getData().stream().map(u -> {
            UserInfo info = SystemUtils.copy(u, UserInfo.class);
            info.setLoginPasswd(null);
            info.setDomainId(domainId);
            SysDomainMembership membership = members.get(u.getId());
            info.setIsAdmin(membership.getIsAdmin());
            info.setHasApiKey(keyHolders.contains(u.getId()));
            info.setRoles(roles.getOrDefault(u.getId(), List.of()));
            info.setPermissionAttributes(attributes.getOrDefault(u.getId(), Map.of()));
            return info;
        }).toList();
        return new Page<>(pageNum, pageSize, page.getTotalRows(), data);
    }

    @Override
    public UserDetail getUserDetailByUserId(String id, String domainId) {
        return memberships.identity(id, domainId);
    }

    @Override
    public UserDetail getUserByLoginCodeAndPassword(String loginCode, String pwd) {
        List<SysUser> users = userDao.queryList(1, 2, CSysUser.builder()
                .loginCodeEqual(loginCode).loginPasswds(List.of(pwd, PasswordPolicy.TEMPORARY_PREFIX + pwd))
                .active(1).enable(1).build());
        if (users.isEmpty()) return null;
        SysUser account = users.getFirst();
        UserDetail identity = UserDetailFactory.from(account);
        identity.setPasswordChangeRequired(account.getLoginPasswd() != null
                && account.getLoginPasswd().startsWith(PasswordPolicy.TEMPORARY_PREFIX));
        return identity;
    }

    private SysUser account(String loginCode) {
        if (SystemUtils.isEmpty(loginCode)) return null;
        return userDao.queryList(1, 2, CSysUser.builder().loginCodeEqual(loginCode).active(1).build())
                .stream().findFirst().orElse(null);
    }

    @Override
    public List<DomainOption> getDomainsByLoginCode(String loginCode) {
        SysUser user = account(loginCode);
        return user == null ? List.of() : memberships.domains(user.getId());
    }

    @Override
    public AccountSummary findEnabledAccount(String loginCode) {
        if (SystemUtils.isEmpty(loginCode)) return null;
        List<SysUser> users = userDao.queryList(1, 2, CSysUser.builder()
                .loginCodeEqual(loginCode).active(1).enable(1).build());
        if (users.isEmpty()) return null;
        if (users.size() > 1) {
            throw GovernanceRefusals.authAccountAmbiguous();
        }
        SysUser user = users.getFirst();
        return new AccountSummary(user.getId(), user.getLoginCode(), user.getUserName());
    }

    @Override
    public AccountSummary findAccount(String loginCode) {
        SysUser user = account(loginCode);
        if (user == null || SystemUtils.SUPER_ADMIN.equals(user.getId())) return null;
        return new AccountSummary(user.getId(), user.getLoginCode(), user.getUserName());
    }

    @Override
    public synchronized String addMember(String userId, Set<String> roleIds, String domainId) {
        roleIds = roleIds == null ? Set.of() : roleIds;
        roleSvc.validateRoleIds(roleIds, domainId);
        joinDomain(userId, domainId);
        roleSvc.addUserRolesRlt(userId, roleIds, domainId);
        return userId;
    }

    private void joinDomain(String userId, String domainId) {
        if (memberships.get(userId, domainId) != null) throw GovernanceRefusals.userAlreadyDomainMember();
        memberships.add(userId, domainId, false);
    }

    @Override
    public String restoreDomainMember(String loginCode, String userName, String domainId) {
        SystemUtils.assertParamNotEmpty(loginCode, "loginCode");
        if (userName != null) SystemUtils.assertParamNotEmpty(userName, "userName");
        synchronized (userDao) {
            var account = findAccount(loginCode);
            if (account == null) {
                var item = new UserBatchItem(loginCode, userName, null, null, null, null);
                return applyUserWrite(resolveUserWrite(item), domainId).userId();
            }
            if (memberships.get(account.id(), domainId) == null) memberships.add(account.id(), domainId, false);
            return account.id();
        }
    }

    @Override
    public String saveOrUpdate(UserInfo info) {
        try {
            SystemUtils.assertParamNotEmpty(info, "userinfo");
            SystemUtils.assertParamNotEmpty(info.getUserName(), "userName");
            SystemUtils.assertParamNotEmpty(info.getLoginCode(), "loginCode");
            SystemUtils.assertParamNotEmpty(info.getDomainId(), "domainId");
            if (memberships.domainDao.getById(info.getDomainId()) == null) throw GovernanceRefusals.domainNotFound();
            Set<String> roleIds = info.getRoles() == null ? Set.of() : info.getRoles().stream()
                    .map(SysRole::getId).filter(Objects::nonNull).collect(Collectors.toSet());
            roleSvc.validateRoleIds(roleIds, info.getDomainId());
            String id = info.getId();
            synchronized (userDao) {
                SysUser duplicate = account(info.getLoginCode());
                if (duplicate != null && !Objects.equals(id, duplicate.getId())) throw GovernanceRefusals.userLoginCodeExists();
                if (SystemUtils.isEmpty(id)) {
                    SystemUtils.assertParamNotEmpty(info.getLoginPasswd(), "loginPasswd");
                    SysUser user = SystemUtils.copy(info, SysUser.class);
                    user.setId(null);
                    user.setLoginPasswd(pwd(info.getLoginPasswd(), info.getLoginCode()));
                    user.setActive(1);
                    user.setEnable(1);
                    id = userDao.insert(user);
                    memberships.add(id, info.getDomainId(), false);
                } else {
                    memberships.require(id, info.getDomainId());
                    SysUser user = userDao.getById(id);
                    if (!Objects.equals(user.getLoginCode(), info.getLoginCode())) {
                        if (builtIn(id)) throw GovernanceRefusals.userBuiltinLoginCodeProtected();
                    }
                    user.setLoginCode(info.getLoginCode());
                    user.setUserName(info.getUserName());
                    user.setEmail(info.getEmail());
                    user.setMobileNumber(info.getMobileNumber());
                    user.setNotes(info.getNotes());
                    user.setImsAdress(info.getImsAdress());
                    userDao.update(id, user);
                    roleSvc.deleteUserRoleByUserIds(Set.of(id), info.getDomainId());
                }
            }
            roleSvc.addUserRolesRlt(id, roleIds, info.getDomainId());
            if (info.getPermissionAttributes() != null) {
                replacePermissionAttributes(id, info.getPermissionAttributes(), info.getDomainId());
            }
            return id;
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    @Override
    public List<UserBatchResult> importUserBatch(List<UserBatchItem> items, String domainId) {
        try {
            SystemUtils.assertParamNotEmpty(domainId, "domainId");
            SystemUtils.assertTrue(items != null && !items.isEmpty(), "No users to import!");
            if (memberships.domainDao.getById(domainId) == null) throw GovernanceRefusals.domainNotFound();
            Set<String> seen = new LinkedHashSet<>();
            for (int i = 0; i < items.size(); i++) {
                UserBatchItem item = items.get(i);
                SystemUtils.assertTrue(item != null, "User item at index " + i + " must not be null!");
                SystemUtils.assertTrue(!SystemUtils.isEmpty(item.loginCode()),
                        "loginCode must not be empty at index " + i + "!");
                SystemUtils.assertTrue(!seen.contains(item.loginCode()),
                        "Duplicate loginCode in import: " + item.loginCode() + " at index " + i + "!");
                seen.add(item.loginCode());
                if (item.userName() != null) {
                    SystemUtils.assertTrue(!SystemUtils.isEmpty(item.userName()),
                            "userName must not be blank for loginCode: " + item.loginCode() + "!");
                }
            }
            List<UserBatchResult> results = new ArrayList<>();
            synchronized (userDao) {
                transactions.executeWithoutResult(status -> {
                    // Validate every target before writing so an invalid item leaves nothing behind.
                    List<PendingUserWrite> pending = new ArrayList<>();
                    for (UserBatchItem item : items) {
                        pending.add(resolveUserWrite(item));
                    }
                    for (PendingUserWrite write : pending) {
                        results.add(applyUserWrite(write, domainId));
                    }
                });
            }
            return results;
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    private record PendingUserWrite(UserBatchItem item, SysUser existing, boolean create) {}

    private PendingUserWrite resolveUserWrite(UserBatchItem item) {
        List<SysUser> rows = userDao.queryList(CSysUser.builder().loginCodeEqual(item.loginCode()).build());
        if (rows.size() > 1) {
            throw new ServiceException("Local account [" + item.loginCode() + "] has multiple records; no import can be applied!");
        }
        if (rows.isEmpty()) {
            return new PendingUserWrite(item, null, true);
        }
        SysUser existing = rows.getFirst();
        if (SystemUtils.SUPER_ADMIN.equals(existing.getId())) {
            throw GovernanceRefusals.userBuiltinImportForbidden(item.loginCode());
        }
        if (!Objects.equals(1, existing.getActive())) {
            throw GovernanceRefusals.userDeletedImportForbidden(item.loginCode());
        }
        if (!Objects.equals(1, existing.getEnable())) {
            throw GovernanceRefusals.userDisabledImportForbidden(item.loginCode());
        }
        return new PendingUserWrite(item, existing, false);
    }

    private UserBatchResult applyUserWrite(PendingUserWrite write, String domainId) {
        UserBatchItem item = write.item();
        if (write.create()) {
            SysUser user = new SysUser();
            user.setLoginCode(item.loginCode());
            user.setUserName(item.userName() == null ? item.loginCode() : item.userName());
            user.setMobileNumber(item.mobileNumber());
            user.setEmail(item.email());
            user.setImsAdress(item.imsAdress());
            user.setNotes(item.notes());
            // Reuse the external account password representation: no local password until explicitly reset.
            user.setLoginPasswd("");
            user.setActive(1);
            user.setEnable(1);
            String id = userDao.insert(user);
            memberships.add(id, domainId, false);
            return new UserBatchResult(item.loginCode(), id, true, true);
        }
        // Only explicitly provided profile columns are written, so a concurrent password or
        // enable change on the same row is never replayed by this import.
        SysUser patch = new SysUser();
        if (item.userName() != null) patch.setUserName(item.userName());
        if (item.mobileNumber() != null) patch.setMobileNumber(item.mobileNumber());
        if (item.email() != null) patch.setEmail(item.email());
        if (item.imsAdress() != null) patch.setImsAdress(item.imsAdress());
        if (item.notes() != null) patch.setNotes(item.notes());
        String userId = write.existing().getId();
        if (patch.getUserName() != null || patch.getMobileNumber() != null || patch.getEmail() != null
                || patch.getImsAdress() != null || patch.getNotes() != null) {
            userDao.updateSelective(userId, patch);
        }
        boolean joined;
        if (memberships.get(userId, domainId) != null) {
            joined = false;
        } else {
            memberships.add(userId, domainId, false);
            joined = true;
        }
        return new UserBatchResult(item.loginCode(), userId, false, joined);
    }

    @Override
    public List<ApiKeyBatchResult> issueApiKeyBatch(List<String> userIds, boolean regenerate, String domainId) {
        // Every Key an administrator issues carries the same name, in the language of the request.
        String keyName = GovernancePanelCopy.of(LocaleContextHolder.getLocale().toLanguageTag()).get("user.apiKey.adminIssuedName");
        try {
            SystemUtils.assertParamNotEmpty(domainId, "domainId");
            SystemUtils.assertTrue(userIds != null && !userIds.isEmpty(), "No members to issue API Keys for!");
            if (memberships.domainDao.getById(domainId) == null) throw GovernanceRefusals.domainNotFound();
            Set<String> seen = new LinkedHashSet<>();
            for (int i = 0; i < userIds.size(); i++) {
                String userId = userIds.get(i);
                SystemUtils.assertTrue(!SystemUtils.isEmpty(userId),
                        "userId must not be empty at index " + i + "!");
                SystemUtils.assertTrue(!seen.contains(userId),
                        "Duplicate user in API Key batch: " + userId + " at index " + i + "!");
                seen.add(userId);
            }
            List<ApiKeyBatchResult> results = new ArrayList<>();
            transactions.executeWithoutResult(status -> {
                DomainMembershipSvc.lockMembers(jdbcTemplate, userIds, domainId);
                // Validate every member before writing so an invalid target leaves nothing behind.
                for (String userId : userIds) {
                    memberships.require(userId, domainId);
                }
                Set<String> holders = apiKeyHolders(domainId, userIds);
                for (String userId : userIds) {
                    if (!regenerate && holders.contains(userId)) {
                        results.add(new ApiKeyBatchResult(userId, loginCodeOf(userId), false, null));
                        continue;
                    }
                    if (regenerate) deleteKeys(userId, domainId);
                    String key = insertKey(userId, domainId, keyName).apiKey();
                    results.add(new ApiKeyBatchResult(userId, loginCodeOf(userId), true, key));
                }
            });
            return results;
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    private String loginCodeOf(String userId) {
        SysUser user = userDao.getById(userId);
        return user == null ? null : user.getLoginCode();
    }

    @Override
    public void setGlobalUserEnabled(String userId, boolean enabled) {
        try {
            UserSvc.requireSuperAdmin();
            SystemUtils.assertTrue(!SystemUtils.isEmpty(userId), "userId must not be empty!");
            SysUser target = userDao.getById(userId);
            if (target == null || !Objects.equals(1, target.getActive())) throw GovernanceRefusals.userNotFound();
            if (!enabled && builtIn(userId)) throw GovernanceRefusals.userBuiltinDisableProtected();
            if (enabled && accountLifecycle != null) accountLifecycle.requireCurrent(userId);
            SysUser update = new SysUser();
            update.setEnable(enabled ? 1 : 0);
            userDao.updateSelective(userId, update);
            if (!enabled) StpUtil.logout(userId);
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    @Autowired(required = false)
    private LoginProtection loginProtection;
    @Autowired(required = false)
    private AccountLifecycle accountLifecycle;
    @org.springframework.beans.factory.annotation.Value("${ONTOMATO_TEMPORARY_PASSWORDS_ENABLED:false}")
    private boolean markTemporaryPasswords;

    @Override
    public void unlockGlobalAccount(String userId) {
        SysUser account = requireGlobalSecurityTarget(userId);
        if (loginProtection != null) loginProtection.clear(account.getLoginCode());
    }

    @Override
    public void revokeGlobalAccountSessions(String userId) {
        requireGlobalSecurityTarget(userId);
        StpUtil.logout(userId);
    }

    @Override
    public void configureGlobalAccountLifecycle(String userId, java.time.Instant expiresAt, Integer idleDays) {
        SysUser target = requireGlobalSecurityTarget(userId);
        if (builtIn(userId) || (target.getUserOrigin() != null && target.getUserOrigin().startsWith("plugin:"))) {
            throw new org.springframework.web.server.ResponseStatusException(org.springframework.http.HttpStatus.FORBIDDEN,
                    "This account is managed outside the account lifecycle policy");
        }
        accountLifecycle.configure(userId, expiresAt, idleDays);
    }

    private SysUser requireGlobalSecurityTarget(String userId) {
        UserSvc.requireSuperAdmin();
        SysUser target = SystemUtils.isEmpty(userId) ? null : userDao.getById(userId);
        if (target == null || !Objects.equals(1, target.getActive())) throw GovernanceRefusals.userNotFound();
        return target;
    }

    @Override
    public void deleteByIds(Set<String> userIds, String domainId) {
        try {
            if (SystemUtils.isEmpty(userIds)) return;
            transactions.executeWithoutResult(status -> {
                DomainMembershipSvc.lockMembers(jdbcTemplate, userIds, domainId);
                for (String id : userIds) {
                    SysDomainMembership member = memberships.require(id, domainId);
                    if (Objects.equals(1, member.getIsAdmin())) throw GovernanceRefusals.userBuiltinAdminProtected();
                }
                removeFromDomain(userIds, domainId);
            });
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    private void removeFromDomain(Set<String> userIds, String domainId) {
        // Revoke admission first so that subsequent requests cannot keep accessing during cleanup.
        membershipDao.deleteByCdt(CSysDomainMembership.builder().domainIdEqual(domainId).userIds(userIds).build());
        // A member who rejoins later starts without Keys, as a new membership always has.
        apiKeyDao.deleteByCdt(CSysApiKey.builder().domainIdEqual(domainId).userIds(userIds).build());
        organizationSvc.deleteUserRelations(userIds, domainId);
        roleSvc.deleteUserRoleByUserIds(userIds, domainId);
    }

    private boolean builtIn(String userId) {
        return SystemUtils.SUPER_ADMIN.equals(userId) || !membershipDao.queryList(
                CSysDomainMembership.builder().userIdEqual(userId).isAdmin(1).build()).isEmpty();
    }


    @Override
    public Page<GlobalAccount> searchGlobalAccounts(String keyword, Integer pageNum, Integer pageSize) {
        UserSvc.requireSuperAdmin();
        // loginCode / userName conditions are LIKE matches; the DAO only ANDs conditions, so the two matches are unioned here.
        List<CSysUser> filters = SystemUtils.isEmpty(keyword) ? List.of(CSysUser.builder().active(1).build())
                : List.of(CSysUser.builder().active(1).loginCode(keyword).build(),
                        CSysUser.builder().active(1).userName(keyword).build());
        Set<String> ids = filters.stream().flatMap(cdt -> userDao.queryList(cdt).stream()).map(SysUser::getId)
                .filter(id -> !SystemUtils.SUPER_ADMIN.equals(id)).collect(Collectors.toSet());
        // An empty id condition would match every row.
        if (ids.isEmpty()) return new Page<>(pageNum, pageSize, 0, List.of());
        Page<SysUser> page = userDao.queryPage(pageNum, pageSize, CSysUser.builder().ids(ids).build(), "login_code asc");
        List<String> pageIds = page.getData().stream().map(SysUser::getId).toList();
        List<SysDomainMembership> rows = pageIds.isEmpty() ? List.of()
                : membershipDao.queryList(CSysDomainMembership.builder().userIds(pageIds).build());
        Map<String, String> domainNames = memberships.domainDao.getByIds(
                rows.stream().map(SysDomainMembership::getDomainId).collect(Collectors.toSet())).stream()
                .collect(Collectors.toMap(SysDomain::getId, SysDomain::getName));
        Map<String, List<DomainOption>> userDomains = rows.stream().collect(Collectors.groupingBy(
                SysDomainMembership::getUserId, Collectors.mapping(
                        row -> new DomainOption(row.getDomainId(), domainNames.get(row.getDomainId())), Collectors.toList())));
        List<GlobalAccount> data = page.getData().stream().map(u -> new GlobalAccount(u.getId(), u.getLoginCode(),
                u.getUserName(), Objects.equals(1, u.getEnable()), userDomains.getOrDefault(u.getId(), List.of()))).toList();
        return new Page<>(pageNum, pageSize, page.getTotalRows(), data);
    }

    @Override
    public void deleteGlobalByIds(Set<String> userIds) {
        UserSvc.requireSuperAdmin();
        deleteGlobalAccounts(userIds);
    }

    @Override
    public void deleteGlobalAccounts(Set<String> userIds) {
        try {
            if (SystemUtils.isEmpty(userIds)) return;
            // One transaction: the account and its durable deletion event commit together.
            transactions.executeWithoutResult(status -> {
                platformEvents.lockStream();
                for (String id : userIds) {
                    if (userDao.getById(id) == null) throw GovernanceRefusals.userNotFound();
                    if (builtIn(id)) throw GovernanceRefusals.userBuiltinDeleteProtected();
                }
                // Disabled accounts are deleted too, so cleanup does not go through the enabled-member check.
                List<SysDomainMembership> rows = membershipDao.queryList(
                        CSysDomainMembership.builder().userIds(userIds).build());
                Map<String, Set<String>> usersByDomain = new TreeMap<>();
                for (SysDomainMembership row : rows) {
                    usersByDomain.computeIfAbsent(row.getDomainId(), ignored -> new LinkedHashSet<>())
                            .add(row.getUserId());
                }
                // Lock domain memberships in deterministic (domain_id, user_id) order before deleting to avoid deadlocks
                // with concurrent directory sync or organization membership writes.
                for (Map.Entry<String, Set<String>> entry : usersByDomain.entrySet()) {
                    DomainMembershipSvc.lockMembers(jdbcTemplate, entry.getValue(), entry.getKey());
                }
                for (Map.Entry<String, Set<String>> entry : usersByDomain.entrySet()) {
                    removeFromDomain(entry.getValue(), entry.getKey());
                }
                userDao.deleteByIds(userIds);
                userIds.forEach(scheduledTasks::deleteUser);
                platformEvents.appendAccountDeleted(userIds);
            });
            for (String userId : userIds) {
                try { governance.getObject().deleteByUser(userId); }
                catch (Exception error) {
                    org.slf4j.LoggerFactory.getLogger(UserSvcImpl.class).error("Failed to delete governance records for account {}", userId, error);
                }
            }
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    @Override
    public void resetUserPasswdByAdmin(String userId, String newPasswd, String domainId) {
        if (domainId == null) {
            UserSvc.requireSuperAdmin();
            SysUser target = userDao.getById(userId);
            if (target == null || !Objects.equals(1, target.getActive())) throw GovernanceRefusals.userNotFound();
        } else {
            memberships.require(userId, domainId);
        }
        SysUser update = new SysUser();
        update.setLoginPasswd(pwd(newPasswd, loginCodeOf(userId)));
        userDao.updateSelective(userId, update);
        if (markTemporaryPasswords) StpUtil.logout(userId);
    }

    @Override
    public void replaceTemporaryPassword(String userId, String loginCode, String currentPassword, String newPassword) {
        PasswordPolicy.requireValid(newPassword, loginCode);
        String oldHash = UserEncryptUtil.dbPasswdEnc(currentPassword);
        String newHash = UserEncryptUtil.dbPasswdEnc(newPassword);
        if (oldHash.equals(newHash)) throw GovernanceRefusals.of("USER_PASSWORD_WEAK", "user.error.passwordWeak");
        int updated = jdbcTemplate.update("""
                UPDATE sys_user SET login_passwd = ?, modify_time = now()
                WHERE id = ? AND login_passwd = ? AND active = 1 AND enable = 1
                """, newHash, userId, PasswordPolicy.TEMPORARY_PREFIX + oldHash);
        if (updated != 1) throw GovernanceRefusals.authInvalidCredentials();
        StpUtil.logout(userId);
    }

    @Override
    public UserDetail getUserByApiKeyHash(String hash) {
        if (SystemUtils.isEmpty(hash)) return null;
        // External and internal Keys authenticate alike; a hash must name exactly one of them.
        List<SysApiKey> external = apiKeyDao.queryList(1, 2, CSysApiKey.builder().keyHashEqual(hash).build());
        List<SysDomainMembership> internal = membershipDao.queryList(1, 2,
                CSysDomainMembership.builder().internalApiKeyHashEqual(hash).build());
        if (external.size() + internal.size() != 1) return null;
        if (internal.size() == 1) return memberships.identity(internal.getFirst().getUserId(), internal.getFirst().getDomainId());
        SysApiKey key = external.getFirst();
        if (accountLifecycle != null && !accountLifecycle.allowsServiceKey(key.getId())) return null;
        UserDetail member = memberships.identity(key.getUserId(), key.getDomainId());
        if (member != null) recordUse(key);
        return member;
    }

    @Override
    public List<ApiKeyView> listApiKeys(String userId, String domainId) {
        return apiKeyDao.queryList(CSysApiKey.builder().userIdEqual(userId).domainIdEqual(domainId).build(),
                        "create_time DESC").stream()
                .map(key -> new ApiKeyView(key.getId(), key.getName(), key.getCreateTime().getTime(),
                        key.getLastUsedTime() == null ? null : key.getLastUsedTime().getTime()))
                .toList();
    }

    @Override
    public CreatedApiKey createApiKey(String userId, String domainId, String name) {
        String keyName = apiKeyName(name);
        // The member row lock orders this after a concurrent removal, so a removed member never keeps a fresh Key.
        return transactions.execute(status -> {
            DomainMembershipSvc.lockMembers(jdbcTemplate, List.of(userId), domainId);
            memberships.require(userId, domainId);
            return insertKey(userId, domainId, keyName);
        });
    }

    @Override
    public void deleteApiKey(String userId, String domainId, String keyId) {
        SysApiKey key = SystemUtils.isEmpty(keyId) ? null : apiKeyDao.getById(keyId);
        if (key == null || !key.getUserId().equals(userId) || !key.getDomainId().equals(domainId)) {
            throw GovernanceRefusals.userApiKeyNotFound();
        }
        apiKeyDao.deleteById(keyId);
    }

    @Override
    public void revokeApiKeys(String userId, String domainId) {
        memberships.require(userId, domainId);
        deleteKeys(userId, domainId);
    }

    @Override
    public Set<String> apiKeyHolders(String domainId, Collection<String> userIds) {
        if (userIds.isEmpty()) return Set.of();
        return apiKeyDao.queryList(CSysApiKey.builder().domainIdEqual(domainId).userIds(userIds).build()).stream()
                .map(SysApiKey::getUserId).collect(Collectors.toSet());
    }

    /** Records the use at most once a minute, so authenticating a request rarely writes. */
    private void recordUse(SysApiKey key) {
        Date now = new Date();
        if (key.getLastUsedTime() != null && now.getTime() - key.getLastUsedTime().getTime() < 60_000) return;
        apiKeyDao.updateSelective(key.getId(), SysApiKey.builder().lastUsedTime(now).build());
    }

    private static String apiKeyName(String name) {
        String trimmed = name == null ? "" : name.trim();
        if (trimmed.isEmpty() || trimmed.length() > 64) throw GovernanceRefusals.userApiKeyNameInvalid();
        return trimmed;
    }

    private CreatedApiKey insertKey(String userId, String domainId, String name) {
        String raw = ApiKeyUtil.generateRawKey();
        SysApiKey key = SysApiKey.builder().userId(userId).domainId(domainId).name(name)
                .keyHash(ApiKeyUtil.hashApiKey(raw)).createTime(new Date()).build();
        apiKeyDao.insert(key);
        return new CreatedApiKey(key.getId(), name, key.getCreateTime().getTime(), null, raw);
    }

    private void deleteKeys(String userId, String domainId) {
        apiKeyDao.deleteByCdt(CSysApiKey.builder().userIdEqual(userId).domainIdEqual(domainId).build());
    }

    @Override
    public String issueInternalApiKey(String userId, String domainId) {
        try {
            SysDomainMembership row = memberships.require(userId, domainId);
            String key = ApiKeyUtil.generateRawKey();
            membershipDao.updateSelective(row.getId(),
                    SysDomainMembership.builder().internalApiKeyHash(ApiKeyUtil.hashApiKey(key)).build());
            return key;
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    @Override
    public Map<String, Map<String, List<String>>> getPermissionAttributes(Collection<String> userIds, String domainId) {
        if (SystemUtils.isEmpty(userIds) || SystemUtils.isEmpty(domainId)) return Map.of();
        List<SysUserPermissionAttr> rows = permissionAttrDao.queryList(CSysUserPermissionAttr.builder()
                .domainIdEqual(domainId).userIds(new LinkedHashSet<>(userIds)).build());
        Map<String, Map<String, LinkedHashSet<String>>> grouped = new LinkedHashMap<>();
        for (SysUserPermissionAttr row : rows) {
            grouped.computeIfAbsent(row.getUserId(), ignored -> new LinkedHashMap<>())
                    .computeIfAbsent(row.getAttrName(), ignored -> new LinkedHashSet<>())
                    .add(row.getAttrValue());
        }
        Map<String, Map<String, List<String>>> result = new LinkedHashMap<>();
        grouped.forEach((userId, attributes) -> {
            Map<String, List<String>> values = new LinkedHashMap<>();
            attributes.forEach((name, set) -> values.put(name, List.copyOf(set)));
            result.put(userId, values);
        });
        return result;
    }

    @Override
    public void replacePermissionAttributes(String userId, Map<String, List<String>> attributes, String domainId) {
        Map<String, LinkedHashSet<String>> normalized = normalizedAttributes(attributes == null ? Map.of() : attributes);
        attributeSources.requireNotDerived(normalized.keySet(), domainId);
        writeAttributes(Set.of(userId), domainId, () -> {
            permissionAttrDao.deleteByCdt(CSysUserPermissionAttr.builder()
                    .domainIdEqual(domainId).userIdEqual(userId).build());
            insertAttributes(userId, normalized, domainId);
        });
    }

    @Override
    public int importPermissionAttributes(List<PermissionAttributeImport> items, String domainId) {
        SystemUtils.assertParamNotEmpty(domainId, "domainId");
        SystemUtils.assertTrue(items != null && !items.isEmpty(), "No users to import permission attributes for!");
        Map<String, Map<String, LinkedHashSet<String>>> byUser = new LinkedHashMap<>();
        for (PermissionAttributeImport item : items) {
            SystemUtils.assertTrue(item != null && !SystemUtils.isEmpty(item.userId()), "userId must not be empty!");
            SystemUtils.assertTrue(item.attributes() != null && !item.attributes().isEmpty(),
                    "No permission attributes given for user: " + item.userId());
            SystemUtils.assertTrue(!byUser.containsKey(item.userId()), "Duplicate user in import: " + item.userId());
            byUser.put(item.userId(), normalizedAttributes(item.attributes()));
        }
        attributeSources.requireNotDerived(byUser.values().stream().flatMap(attributes -> attributes.keySet().stream())
                .collect(Collectors.toCollection(LinkedHashSet::new)), domainId);
        writeAttributes(byUser.keySet(), domainId, () -> byUser.forEach((userId, attributes) -> {
            // Only the given keys are replaced; an empty value list clears its key, other keys stay.
            permissionAttrDao.deleteByCdt(CSysUserPermissionAttr.builder().domainIdEqual(domainId)
                    .userIdEqual(userId).attrNames(attributes.keySet()).build());
            insertAttributes(userId, attributes, domainId);
        }));
        return byUser.size();
    }

    /**
     * Writes custom attributes of the given members in one transaction while their membership rows are locked,
     * so concurrent writes of one member's attributes are serialized and a failure leaves nothing behind.
     */
    private void writeAttributes(Set<String> userIds, String domainId, Runnable write) {
        try {
            transactions.executeWithoutResult(status -> {
                DomainMembershipSvc.lockMembers(jdbcTemplate, userIds, domainId);
                userIds.forEach(userId -> memberships.require(userId, domainId));
                write.run();
            });
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    private void insertAttributes(String userId, Map<String, LinkedHashSet<String>> attributes, String domainId) {
        List<SysUserPermissionAttr> rows = new ArrayList<>();
        attributes.forEach((name, values) -> values.forEach(value -> rows.add(SysUserPermissionAttr.builder()
                .domainId(domainId).userId(userId).attrName(name).attrValue(value).build())));
        if (!rows.isEmpty()) permissionAttrDao.insertBatch(rows);
    }

    @Override
    public String restorePermissionAttributeSource(SysPermissionAttrSource source, String domainId) {
        return attributeSources.restore(source, domainId);
    }

    @Override
    public String restorePermissionAttribute(SysUserPermissionAttr attribute, String domainId) {
        SystemUtils.assertParamNotEmpty(attribute.getId(), "id");
        String userId = attribute.getUserId();
        SystemUtils.assertTrue(domainId.equals(attribute.getDomainId()), "Invalid domain_id for attribute " + attribute.getId());
        SystemUtils.assertTrue(memberships.get(userId, domainId) != null, "Invalid user_id for attribute "
                + attribute.getId() + ": " + userId);
        String name = attributeName(attribute.getAttrName());
        String value = attributeValue(attribute.getAttrValue());
        SystemUtils.assertTrue(name.equals(attribute.getAttrName()), "attr_name must be trimmed for attribute " + attribute.getId());
        SystemUtils.assertTrue(!value.isEmpty() && value.equals(attribute.getAttrValue()),
                "attr_value must be non-empty and trimmed for attribute " + attribute.getId());
        var rows = permissionAttrDao.queryList(CSysUserPermissionAttr.builder().domainIdEqual(domainId)
                .userIdEqual(userId).attrNames(Set.of(name)).build());
        SystemUtils.assertTrue(rows.stream().noneMatch(row -> value.equals(row.getAttrValue())),
                "Duplicate user_id/attr_name/attr_value for attribute " + attribute.getId() + ": " + userId + "/" + name);
        SystemUtils.assertTrue(permissionAttrDao.getById(attribute.getId()) == null,
                "Permission attribute id already exists: " + attribute.getId());
        return permissionAttrDao.insertStoredRow(attribute);
    }

    /** A trimmed, non-empty, non-reserved user attribute name. */
    static String attributeName(String raw) {
        String name = attributeValue(raw);
        if (name.isEmpty()) throw GovernanceRefusals.userAttrNameRequired();
        if (ParameterizedRowPermissionSvc.reservedCustomName(name)) throw GovernanceRefusals.userAttrNameReserved();
        return name;
    }

    private static String attributeValue(String raw) {
        return raw == null ? "" : raw.trim();
    }

    /** Attribute name -> distinct trimmed non-empty values; names are trimmed, unique and not reserved. */
    private static Map<String, LinkedHashSet<String>> normalizedAttributes(Map<String, List<String>> attributes) {
        Map<String, LinkedHashSet<String>> result = new LinkedHashMap<>();
        for (Map.Entry<String, List<String>> entry : attributes.entrySet()) {
            String name = attributeName(entry.getKey());
            SystemUtils.assertTrue(entry.getValue() != null, "Permission attribute values must be a list: " + name);
            if (result.containsKey(name)) throw GovernanceRefusals.userAttrNameDuplicate(name);
            result.put(name, entry.getValue().stream().map(UserSvcImpl::attributeValue)
                    .filter(value -> !value.isEmpty()).collect(Collectors.toCollection(LinkedHashSet::new)));
        }
        return result;
    }

    @Override
    public List<DerivedPermissionAttribute> getDerivedPermissionAttributes(
            String userId, String domainId, java.util.function.Predicate<PermissionAttributeSource> valueReadable) {
        List<PermissionAttributeSource> sources = attributeSources.list(domainId);
        if (sources.isEmpty()) return List.of();
        SysUser user = userDao.getById(userId);
        if (user == null) throw GovernanceRefusals.userNotFound();
        List<String> readable = sources.stream().filter(valueReadable).map(PermissionAttributeSource::attrName).toList();
        Map<String, List<String>> values = attributeSources.values(List.of(user), domainId, readable, new DerivedAttributeReads())
                .getOrDefault(userId, Map.of());
        return sources.stream()
                .map(source -> new DerivedPermissionAttribute(source, readable.contains(source.attrName())
                        ? values.getOrDefault(source.attrName(), List.of()) : null))
                .toList();
    }

    @Override
    public void requireStorablePermissionAttributes(Collection<String> attrNames, String domainId) {
        attributeSources.requireNotDerived(attrNames, domainId);
    }

    @Override
    public PermissionAttributeCatalog getPermissionAttributeCatalog(String domainId) {
        List<PermissionAttributeCatalog.Parameter> custom = permissionAttrDao.queryList(
                        CSysUserPermissionAttr.builder().domainIdEqual(domainId).build())
                .stream().map(SysUserPermissionAttr::getAttrName).filter(Objects::nonNull).distinct()
                .map(name -> ParameterizedRowPermissionSvc.parameter(ParameterizedRowPermissionSvc.CUSTOM_SOURCE, name))
                .toList();
        List<PermissionAttributeCatalog.Parameter> derived = attributeSources.list(domainId).stream()
                .map(source -> ParameterizedRowPermissionSvc.parameter(ParameterizedRowPermissionSvc.CUSTOM_SOURCE,
                        source.attrName(), source))
                .toList();
        return new PermissionAttributeCatalog(ParameterizedRowPermissionSvc.ACCOUNT_FIELD_NAMES.stream()
                .map(name -> ParameterizedRowPermissionSvc.parameter(ParameterizedRowPermissionSvc.ACCOUNT_SOURCE, name))
                .toList(), custom, java.util.Arrays.stream(io.ontomato.dataengine.service.OrganizationScope.values())
                    .map(scope -> ParameterizedRowPermissionSvc.parameter(io.ontomato.dataengine.service.sys.impl.MemberSubjectAttributeLookup.ORG, scope.attribute()))
                    .toList(), derived);
    }


    private String pwd(String password, String loginCode) {
        String plain = UserEncryptUtil.decrypt(password);
        PasswordPolicy.requireValid(plain, loginCode);
        String hash = UserEncryptUtil.dbPasswdEnc(plain);
        return markTemporaryPasswords ? PasswordPolicy.TEMPORARY_PREFIX + hash : hash;
    }
}
