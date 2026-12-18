package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.service.sys.PostSvc;
import java.util.List;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class PresetAgentRolePolicies {
    private final JdbcTemplate jdbc;
    private final JdbcAuthorizationStore store;
    private final PostSvc policies;
    private final SysRolePostRltDao rolePolicies;

    public PresetAgentRolePolicies(JdbcTemplate jdbc, JdbcAuthorizationStore store, PostSvc policies,
            SysRolePostRltDao rolePolicies) {
        this.jdbc = jdbc;
        this.store = store;
        this.policies = policies;
        this.rolePolicies = rolePolicies;
    }

    public void initialize(String domainId, List<String> ids) {
        for (String policyId : DomainDefaultPolicies.findOrCreateAdministratorObjectPolicies(
                jdbc, policies, rolePolicies, domainId)) {
            for (String id : ids) {
                var target = new ObjectTarget(domainId, Kind.AGENT, id);
                if (store.objectGrants(target, Verb.EDIT, java.util.Set.of(policyId)).isEmpty()) {
                    store.grantObject(new ObjectGrant(policyId, target, Verb.EDIT, null));
                }
            }
        }
    }
}
