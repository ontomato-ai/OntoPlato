package io.ontomato.dataengine.service.sys;

import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.Set;
import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.service.sys.bean.DerivedPermissionAttribute;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeCatalog;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeSource;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeImport;
import io.ontomato.dataengine.service.sys.bean.UserBatchItem;
import io.ontomato.dataengine.service.sys.bean.UserBatchResult;
import io.ontomato.dataengine.service.sys.bean.ApiKeyBatchResult;
import io.ontomato.dataengine.service.sys.bean.UserInfo;
import io.ontomato.dataengine.dao.sys.SysUserPermissionAttr;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc.DomainOption;
import io.ontomato.dataengine.util.SystemUtils;

public interface UserSvc {
    record AccountSummary(String id, String loginCode, String userName) {}
    record GlobalAccount(String id, String loginCode, String userName, boolean enabled, List<DomainOption> domains) {}
    Page<UserInfo> getUserInfoPage(Integer pageNum, Integer pageSize, String username, String domainId);
    UserDetail getUserDetailByUserId(String id, String domainId);
    UserDetail getUserByLoginCodeAndPassword(String loginCode, String pwd);
    List<DomainOption> getDomainsByLoginCode(String loginCode);
    AccountSummary findAccount(String loginCode);
    /**
     * Looks up the unique, undeleted and enabled local account by loginCode (active=1 and enable=1),
     * for mapping a verified external identity; identity eligibility is still decided by the local membership service.
     * Returns null when it does not exist; multiple valid matches raise an error rather than letting the first one through.
     *
     * @param loginCode the local account
     * @return the account summary, or null when it does not qualify
     */
    AccountSummary findEnabledAccount(String loginCode);
    String addMember(String userId, Set<String> roleIds, String domainId);
    String saveOrUpdate(UserInfo userInfo);
    /** Creates or updates accounts by loginCode and joins them to the domain in one transaction; returns per-item outcomes. */
    List<UserBatchResult> importUserBatch(List<UserBatchItem> items, String domainId);
    /**
     * Issues one Key, named as issued by an administrator, to each explicit domain member. Without regenerate only
     * members holding no Key get one; with regenerate every Key a member holds is revoked first. Callers verify the
     * administrator's own interactive login.
     */
    List<ApiKeyBatchResult> issueApiKeyBatch(List<String> userIds, boolean regenerate, String domainId);
    /** superAdmin only: enables or disables a global account without deleting it; built-in accounts are protected. */
    void setGlobalUserEnabled(String userId, boolean enabled);

    void unlockGlobalAccount(String userId);

    void revokeGlobalAccountSessions(String userId);

    void configureGlobalAccountLifecycle(String userId, java.time.Instant expiresAt, Integer idleDays);

    void replaceTemporaryPassword(String userId, String loginCode, String currentPassword, String newPassword);
    void deleteByIds(Set<String> userIds, String domainId);
    /** superAdmin only: active accounts other than superAdmin whose loginCode or userName contains the keyword (all when empty), with their domains. */
    Page<GlobalAccount> searchGlobalAccounts(String keyword, Integer pageNum, Integer pageSize);
    /** superAdmin only: the request entry of {@link #deleteGlobalAccounts}. */
    void deleteGlobalByIds(Set<String> userIds);
    /**
     * Deletes whole accounts, enabled or disabled, with every domain membership, organization relation, role and
     * attribute; built-in accounts are refused. For trusted in-process callers; requests go through deleteGlobalByIds.
     */
    void deleteGlobalAccounts(Set<String> userIds);
    void resetUserPasswdByAdmin(String userId, String newPasswd, String domainId);
    /** The member an external or internal Key belongs to; a use of an external Key is recorded on it. */
    UserDetail getUserByApiKeyHash(String apiKeyHash);

    /** One external Key as its member sees it; the plaintext is never part of it. */
    record ApiKeyView(String id, String name, long createdAt, Long lastUsedAt) {}

    /** A Key just created, with the plaintext this response alone carries. */
    record CreatedApiKey(String id, String name, long createdAt, Long lastUsedAt, String apiKey) {}

    /** The member's own external Keys in the domain, newest first. */
    List<ApiKeyView> listApiKeys(String userId, String domainId);

    /** Creates an external Key for the member; callers verify the member's own interactive login. */
    CreatedApiKey createApiKey(String userId, String domainId, String name);

    /** Deletes one of the member's own external Keys; a Key of anyone else counts as missing. */
    void deleteApiKey(String userId, String domainId, String keyId);

    /** Revokes every external Key the member holds in the domain. */
    void revokeApiKeys(String userId, String domainId);

    /** Of the given members of the domain, those holding at least one external Key. */
    Set<String> apiKeyHolders(String domainId, Collection<String> userIds);
    /**
     * Issues (or reissues, invalidating the previous one) the member's internal Key of this domain and returns its
     * plaintext. Callers must verify the member's own domain login or an authorized administrator setting this execution user.
     */
    String issueInternalApiKey(String userId, String domainId);
    Map<String, Map<String, List<String>>> getPermissionAttributes(Collection<String> userIds, String domainId);
    void replacePermissionAttributes(String userId, Map<String, List<String>> attributes, String domainId);

    /** Resolves a mapped ordinary member, creating or joining through the user owner in the caller's transaction. */
    String restoreDomainMember(String loginCode, String userName, String domainId);

    /** Inserts a mapped attribute after old attributes are removed, within the caller's transaction. */
    String restorePermissionAttribute(SysUserPermissionAttr attribute, String domainId);
    String restorePermissionAttributeSource(io.ontomato.dataengine.dao.sys.SysPermissionAttrSource source, String domainId);
    PermissionAttributeCatalog getPermissionAttributeCatalog(String domainId);

    /**
     * Every derived user attribute of the domain with the member's values, read from its source class now; values
     * are read only for sources {@code valueReadable} admits and are null for the others.
     */
    List<DerivedPermissionAttribute> getDerivedPermissionAttributes(
            String userId, String domainId, java.util.function.Predicate<PermissionAttributeSource> valueReadable);

    /** Refuses member-stored attribute names that the domain derives from an ontology class. */
    void requireStorablePermissionAttributes(Collection<String> attrNames, String domainId);
    /** Saves the given attribute keys of existing domain members in one transaction; returns the user count. */
    int importPermissionAttributes(List<PermissionAttributeImport> items, String domainId);

    /** Global account management is reserved to superAdmin outside any domain. */
    static void requireSuperAdmin() {
        if (!isDomainlessSuperAdmin(SystemUtils.getCurUser())) {
            throw GovernanceRefusals.userSuperAdminRequired();
        }
    }

    static User requireSuperAdmin(String refusalMessage) {
        User user = SystemUtils.getCurUser();
        SystemUtils.assertTrue(isDomainlessSuperAdmin(user), refusalMessage);
        return user;
    }

    private static boolean isDomainlessSuperAdmin(User user) {
        return user != null && SystemUtils.SUPER_ADMIN.equals(user.getId()) && user.getDomainId() == null;
    }
}
