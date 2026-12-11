package io.ontomato.dataengine.service.authorization;

import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.productstorage.GovernedEntryDependencies;
import io.ontomato.dataengine.productstorage.PresetAgentInitializer;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.List;
import java.util.Set;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** Writes entry policies for targets validated and locked by the application catalog. */
@Service
public class ApplicationEntryPolicies {
    private final DomainMemberPolicy members;
    private final JdbcAuthorizationStore store;
    private final PostSvc policies;
    private final SysRolePostRltDao rolePolicies;
    private final GovernedEntryDependencies dependencies;
    private final PresetAgentInitializer presetAgents;

    public ApplicationEntryPolicies(DomainMemberPolicy members, JdbcAuthorizationStore store,
            PostSvc policies, SysRolePostRltDao rolePolicies, GovernedEntryDependencies dependencies, PresetAgentInitializer presetAgents) {
        this.members = members;
        this.store = store;
        this.policies = policies;
        this.rolePolicies = rolePolicies;
        this.dependencies = dependencies;
        this.presetAgents = presetAgents;
    }

    @Transactional
    public void initializeDomain(String domainId, String userRoleId, String adminRoleId) {
        String userPolicy = createRolePolicy(domainId, userRoleId, "User");
        String administratorPolicy = createRolePolicy(domainId, adminRoleId, "Administrator");
        presetAgents.initializeDomain(domainId);
        initializeDomainMemberDefaults(domainId);
        grantEntries(domainId, userPolicy, DomainDefaultObjectGrants.userEntries());
        grantEntries(domainId, administratorPolicy, DomainDefaultObjectGrants.administratorRoleEntries());
    }

    List<SavePermissionReconfiguration.MissingPreset> initializeDomainMemberDefaults(String domainId) {
        String policyId = members.require(domainId).policyId();
        grantMemberManagementDefaults(domainId);
        return grantEntries(domainId, policyId, DomainDefaultObjectGrants.memberEntries());
    }

    void grantMemberManagementOperation(String domainId, String operation) {
        store.grantManagementOperation(domainId, members.requireManagement(domainId).policyId(), operation);
    }

    void grantMemberManagementDefaults(String domainId) {
        var policy = members.requireManagement(domainId);
        for (String operation : DomainMemberPolicy.DEFAULT_MANAGEMENT_OPERATIONS) {
            store.grantManagementOperation(domainId, policy.policyId(), operation);
        }
    }

    void grantMemberEntries(String domainId, Set<String> targetKeys) {
        if (!targetKeys.isEmpty()) grantEntries(domainId, members.require(domainId).policyId(), targetKeys);
    }

    private String createRolePolicy(String domainId, String roleId, String roleName) {
        var policy = new SysPost();
        policy.setDomainId(domainId);
        policy.setPostName("Application entries (" + roleName + ")");
        policy.setPostType(PolicyTypes.OBJECT);
        policy.setFullData(0);
        policy.setParentId(SystemUtils.ROOT_PARENT_ID);
        String policyId = policies.createPresetPolicy(policy);
        rolePolicies.insert(SysRolePostRlt.builder().roleId(roleId).postId(policyId).postType(PolicyTypes.OBJECT).build());
        return policyId;
    }

    private List<SavePermissionReconfiguration.MissingPreset> grantEntries(String domainId, String policyId, Set<String> targetKeys) {
        for (String key : targetKeys) {
            store.grantObject(new ObjectGrant(policyId, new ObjectTarget(domainId, Kind.ENTRY, key), Verb.ENTER, null));
        }
        return grantEntryDependencies(domainId, policyId, targetKeys);
    }

    public List<SavePermissionReconfiguration.MissingPreset> grantEntryDependencies(String domainId, String policyId,
            List<GovernedEntryDependencies.Entry> entries) {
        var policy = Set.of(policyId);
        var missing = new java.util.ArrayList<SavePermissionReconfiguration.MissingPreset>();
        for (var entry : entries) {
            for (var dependency : entry.dependencies()) {
                if (dependency.missingTarget()) {
                    missing.add(new SavePermissionReconfiguration.MissingPreset(
                            domainId, policyId, entry.entryKey(), dependency.presetKind()));
                    continue;
                }
                var target = new ObjectTarget(domainId, Kind.valueOf(dependency.objectType()), dependency.objectKey());
                var verb = Verb.valueOf(dependency.verb());
                var satisfying = ObjectPermissionVocabulary.satisfyingStoredVerbs(target.kind(), verb);
                if (!store.objectGrantsForVerbs(target, satisfying, policy).isEmpty()) continue;
                var grant = new ObjectGrant(policyId, target, verb, verb == Verb.EXECUTE ? GrantScope.ALL : null);
                store.grantObject(grant);
            }
        }
        return List.copyOf(missing);
    }

    public List<SavePermissionReconfiguration.MissingPreset> grantEntryDependencies(
            String domainId, String policyId, Set<String> entryIds) {
        return entryIds.isEmpty() ? List.of()
                : grantEntryDependencies(domainId, policyId, dependencies.readRegistered(domainId, entryIds));
    }

    @Transactional
    public void retireEntries(String domainId, Set<String> targetKeys) {
        if (!targetKeys.isEmpty()) store.retireEntries(domainId, targetKeys);
    }
}
