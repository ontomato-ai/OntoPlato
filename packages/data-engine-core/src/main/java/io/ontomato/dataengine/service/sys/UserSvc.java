package io.ontomato.dataengine.service.sys;

import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.Set;
import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.core.bean.User;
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
    /** Issues Keys for explicit domain members; without regenerate only members without a Key are issued. */
    List<ApiKeyBatchResult> issueApiKeyBatch(List<String> userIds, boolean regenerate, String domainId);
    /** superAdmin only: enables or disables a global account without deleting it; built-in accounts are protected. */
    void setGlobalUserEnabled(String userId, boolean enabled);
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
    UserDetail getUserByApiKeyHash(String apiKeyHash);
    String generateApiKey(String userId, String domainId);
    String regenerateApiKey(String userId, String domainId);
    void revokeApiKey(String userId, String domainId);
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
        requireSuperAdmin("Only superAdmin can manage global accounts!");
    }

    static User requireSuperAdmin(String refusalMessage) {
        User user = SystemUtils.getCurUser();
        SystemUtils.assertTrue(user != null && SystemUtils.SUPER_ADMIN.equals(user.getId())
                && user.getDomainId() == null, refusalMessage);
        return user;
    }
}
