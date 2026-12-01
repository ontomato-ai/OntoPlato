package io.ontomato.dataengine.service.authorization;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PendingGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.HashSet;
import java.util.Set;
import java.util.stream.Collectors;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** Writes entry policies for targets validated and locked by the application catalog. */
@Service
public class ApplicationEntryPolicies {
    private static final String DOMAIN_OPENING = "domain-entry-opening";

    private final DomainMemberPolicy members;
    private final JdbcAuthorizationStore store;
    private final SysPostDao policies;
    private final SysRolePostRltDao rolePolicies;

    public ApplicationEntryPolicies(DomainMemberPolicy members, JdbcAuthorizationStore store,
            SysPostDao policies, SysRolePostRltDao rolePolicies) {
        this.members = members;
        this.store = store;
        this.policies = policies;
        this.rolePolicies = rolePolicies;
    }

    @Transactional
    public void initializeDomain(String domainId, String userRoleId, String adminRoleId) {
        var ordinary = new HashSet<String>();
        var administrator = new HashSet<String>();
        for (var rule : BuiltinEntryDefaults.ENTRIES.values()) {
            if (rule.audience() == BuiltinEntryDefaults.Audience.DOMAIN) continue;
            if (rule.audience() == BuiltinEntryDefaults.Audience.USER) ordinary.addAll(rule.keys());
            administrator.addAll(rule.keys());
        }
        initializeDomainMemberEntries(domainId);
        grantRoleEntries(domainId, userRoleId, "User", ordinary);
        grantRoleEntries(domainId, adminRoleId, "Administrator", administrator);
    }

    static Set<String> domainMemberEntryKeys() {
        return BuiltinEntryDefaults.ENTRIES.values().stream()
                .filter(rule -> rule.audience() == BuiltinEntryDefaults.Audience.DOMAIN)
                .flatMap(rule -> rule.keys().stream())
                .collect(Collectors.toUnmodifiableSet());
    }

    void initializeDomainMemberEntries(String domainId) {
        grantMemberEntries(domainId, domainMemberEntryKeys());
    }

    void grantMemberEntries(String domainId, Set<String> targetKeys) {
        if (!targetKeys.isEmpty()) grantEntries(domainId, members.require(domainId).policyId(), targetKeys);
    }

    void grantRoleEntries(String domainId, String roleId, String roleName, Set<String> targetKeys) {
        if (targetKeys.isEmpty()) return;
        var policy = new SysPost();
        policy.setDomainId(domainId);
        policy.setPostName("Application entries (" + roleName + ")");
        policy.setPostType(PolicyTypes.OBJECT);
        policy.setFullData(0);
        policy.setParentId(SystemUtils.ROOT_PARENT_ID);
        String policyId = policies.insert(policy);
        rolePolicies.insert(SysRolePostRlt.builder().roleId(roleId).postId(policyId).postType(PolicyTypes.OBJECT).build());
        grantEntries(domainId, policyId, targetKeys);
    }

    private void grantEntries(String domainId, String policyId, Set<String> targetKeys) {
        for (String key : targetKeys) {
            store.grantObject(new ObjectGrant(policyId, new ObjectTarget(domainId, Kind.ENTRY, key), Verb.ENTER, null));
        }
    }

    @Transactional
    public void requestDomainEntryOpening(User user, String targetKey, boolean open) {
        String domainId = user.getDomainId();
        String policyId = members.require(domainId).policyId();
        var entry = new ObjectTarget(domainId, Kind.ENTRY, targetKey);
        if (!open) {
            store.withdrawEntryOpening(entry, policyId, DOMAIN_OPENING);
        } else if (store.objectGrants(entry, Verb.ENTER, Set.of(policyId)).isEmpty()) {
            var grant = new ObjectGrant(policyId, entry, Verb.ENTER, null);
            store.addPendingGrant(new PendingGrant(0, DOMAIN_OPENING, targetKey, user.getId(), entry, grant));
        }
    }

    @Transactional
    public void retireEntries(String domainId, Set<String> targetKeys) {
        if (!targetKeys.isEmpty()) store.retireEntries(domainId, targetKeys);
    }
}
