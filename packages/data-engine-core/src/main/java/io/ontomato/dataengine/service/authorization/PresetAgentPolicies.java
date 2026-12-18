package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import java.util.List;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** Applies the shipped object policies when an owner installs preset agent definitions. */
@Service
public class PresetAgentPolicies {
    private final JdbcAuthorizationStore store;
    private final PresetAgentRolePolicies roles;

    public PresetAgentPolicies(JdbcAuthorizationStore store, PresetAgentRolePolicies roles) {
        this.store = store;
        this.roles = roles;
    }

    @Transactional
    public void initialize(String domainId, List<String> ids) {
        String policyId = store.domainPolicy(domainId).policyId();
        for (String id : ids) {
            store.grantObject(new ObjectGrant(policyId, new ObjectTarget(domainId, Kind.AGENT, id), Verb.USE, null));
        }
        roles.initialize(domainId, ids);
    }

    @Transactional
    public void initializeIfAbsent(String domainId, List<String> ids) {
        String policy = store.domainPolicy(domainId).policyId();
        for (String id : ids) {
            var target = new ObjectTarget(domainId, Kind.AGENT, id);
            if (store.objectGrants(target, Verb.USE, java.util.Set.of(policy)).isEmpty()) {
                store.grantObject(new ObjectGrant(policy, target, Verb.USE, null));
            }
        }
        if (!ids.isEmpty()) roles.initialize(domainId, ids);
    }
}
