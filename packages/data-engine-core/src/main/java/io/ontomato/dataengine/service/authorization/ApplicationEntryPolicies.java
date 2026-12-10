package io.ontomato.dataengine.service.authorization;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PendingGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.Set;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** Writes entry policies for targets validated and locked by the application catalog. */
@Service
public class ApplicationEntryPolicies {
    private static final String DOMAIN_OPENING = "domain-entry-opening";

    private final DomainMemberPolicy members;
    private final JdbcAuthorizationStore store;
    private final PostSvc policies;
    private final SysRolePostRltDao rolePolicies;

    public ApplicationEntryPolicies(DomainMemberPolicy members, JdbcAuthorizationStore store,
            PostSvc policies, SysRolePostRltDao rolePolicies) {
        this.members = members;
        this.store = store;
        this.policies = policies;
        this.rolePolicies = rolePolicies;
    }

    @Transactional
    public void initializeDomain(String domainId, String userRoleId, String adminRoleId) {
        initializeDomainMemberDefaults(domainId);
        grantRoleDefaults(domainId, userRoleId, "User",
                DomainDefaultObjectGrants.userEntries(), Set.of());
        grantRoleDefaults(domainId, adminRoleId, "Administrator",
                DomainDefaultObjectGrants.administratorRoleEntries(),
                DomainDefaultObjectGrants.administratorCreateKinds());
    }

    void initializeDomainMemberDefaults(String domainId) {
        String policyId = members.require(domainId).policyId();
        grantEntries(domainId, policyId, DomainDefaultObjectGrants.memberEntries());
        grantCreates(domainId, policyId, DomainDefaultObjectGrants.memberCreateKinds());
    }

    void initializeDomainMemberEntries(String domainId) {
        grantMemberEntries(domainId, DomainDefaultObjectGrants.memberEntries());
    }

    static void grantMemberCreates(JdbcAuthorizationStore store, String domainId) {
        String policyId = store.domainPolicy(domainId).policyId();
        for (Kind kind : DomainDefaultObjectGrants.memberCreateKinds()) {
            store.grantObject(new ObjectGrant(policyId, new ObjectTarget(domainId, kind, ""), Verb.CREATE, null));
        }
    }

    void grantMemberEntries(String domainId, Set<String> targetKeys) {
        if (!targetKeys.isEmpty()) grantEntries(domainId, members.require(domainId).policyId(), targetKeys);
    }

    void grantRoleDefaults(String domainId, String roleId, String roleName,
            Set<String> entryKeys, Set<Kind> createKinds) {
        if (entryKeys.isEmpty() && createKinds.isEmpty()) return;
        var policy = new SysPost();
        policy.setDomainId(domainId);
        policy.setPostName("Application entries (" + roleName + ")");
        policy.setPostType(PolicyTypes.OBJECT);
        policy.setFullData(0);
        policy.setParentId(SystemUtils.ROOT_PARENT_ID);
        String policyId = policies.createPresetPolicy(policy);
        rolePolicies.insert(SysRolePostRlt.builder().roleId(roleId).postId(policyId).postType(PolicyTypes.OBJECT).build());
        grantEntries(domainId, policyId, entryKeys);
        grantCreates(domainId, policyId, createKinds);
    }

    private void grantEntries(String domainId, String policyId, Set<String> targetKeys) {
        for (String key : targetKeys) {
            store.grantObject(new ObjectGrant(policyId, new ObjectTarget(domainId, Kind.ENTRY, key), Verb.ENTER, null));
        }
    }

    private void grantCreates(String domainId, String policyId, Set<Kind> kinds) {
        for (Kind kind : kinds) {
            store.grantObject(new ObjectGrant(policyId, new ObjectTarget(domainId, kind, ""), Verb.CREATE, null));
        }
    }

    /**
     * Grants the built-in entry {@code added} to every object policy, in every domain, that admits entering
     * {@code companion}: how an entry declared after domains were created reaches those who can already enter the page it
     * belongs with. A domain created later gets it from the default grants instead. Each such backfill runs once, as a
     * data engine migration, so an administrator who later revokes the entry keeps it revoked.
     */
    @Transactional
    public void grantAlongside(String companion, String added) {
        for (ObjectGrant grant : store.entryGrantsInAllDomains(companion)) {
            store.grantObject(new ObjectGrant(grant.policyId(),
                    new ObjectTarget(grant.target().domainId(), Kind.ENTRY, added), Verb.ENTER, null));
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
