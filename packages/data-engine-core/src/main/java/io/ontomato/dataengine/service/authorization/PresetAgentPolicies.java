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

    /**
     * Grants default preset policies for newly inserted agents without overwriting existing grants:
     * agents with no grants receive both member USE and administrator EDIT; agents that already carry
     * legacy grants (such as USE-only on a pre-existing Data Retrieval ID) receive missing administrator
     * EDIT without touching existing member grants.
     */
    @Transactional
    public void initializeIfAbsent(String domainId, List<String> ids) {
        var withoutAnyGrants = new java.util.ArrayList<String>();
        var withoutEditGrants = new java.util.ArrayList<String>();
        for (String id : ids) {
            var target = new ObjectTarget(domainId, Kind.AGENT, id);
            if (!store.hasAnyObjectGrant(target)) {
                withoutAnyGrants.add(id);
            } else if (!store.hasObjectGrant(target, Verb.EDIT)) {
                withoutEditGrants.add(id);
            }
        }
        if (!withoutAnyGrants.isEmpty()) initialize(domainId, withoutAnyGrants);
        if (!withoutEditGrants.isEmpty()) roles.initialize(domainId, withoutEditGrants);
    }
}
