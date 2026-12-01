package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.EnumSet;
import java.util.List;
import java.util.Set;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class PresetAgentRolePolicies implements PresetAgentPolicies.RolePolicies {
    private final JdbcTemplate jdbc;
    private final AuthorizationStore store;
    private final SysPostDao policies;
    private final SysRolePostRltDao rolePolicies;

    public PresetAgentRolePolicies(JdbcTemplate jdbc, AuthorizationStore store, SysPostDao policies,
            SysRolePostRltDao rolePolicies) {
        this.jdbc = jdbc;
        this.store = store;
        this.policies = policies;
        this.rolePolicies = rolePolicies;
    }

    private record Role(String id, String name, String policyId) {}

    @Override
    public void initialize(String domainId, List<String> ids, boolean grantRoleUse) {
        var administrators = jdbc.query("""
                SELECT r.id, r.role_name, existing.policy_id
                FROM sys_role r
                LEFT JOIN LATERAL (
                    SELECT p.id AS policy_id FROM sys_post p
                    JOIN sys_role_post_rlt link ON link.post_id=p.id AND link.post_type=?
                    WHERE p.domain_id=r.domain_id AND p.post_type=? AND link.role_id=r.id
                      AND NOT EXISTS (
                          SELECT 1 FROM sys_role_post_rlt shared
                          WHERE shared.post_id=p.id AND shared.role_id IS DISTINCT FROM r.id
                      )
                    ORDER BY p.id LIMIT 1
                ) existing ON true
                WHERE r.domain_id=? AND r.role_type=1
                """, (row, index) -> new Role(row.getString("id"), row.getString("role_name"),
                        row.getString("policy_id")), PolicyTypes.OBJECT, PolicyTypes.OBJECT, domainId);
        var verbs = EnumSet.of(Verb.VIEW, Verb.EDIT);
        if (grantRoleUse) verbs.add(Verb.USE);
        for (var administrator : administrators) {
            grantRole(domainId, administrator, ids, verbs);
        }
    }

    private void grantRole(String domainId, Role role, List<String> ids, Set<Verb> verbs) {
        String policyId = role.policyId() != null ? role.policyId() : createPolicy(domainId, role);
        for (String id : ids) {
            var target = new ObjectTarget(domainId, Kind.AGENT, id);
            for (Verb verb : verbs) {
                store.grantObject(new ObjectGrant(policyId, target, verb, null));
            }
        }
    }

    private String createPolicy(String domainId, Role role) {
        var policy = new SysPost();
        policy.setDomainId(domainId);
        policy.setPostName("Preset agents (" + role.name() + ")");
        policy.setPostType(PolicyTypes.OBJECT);
        policy.setFullData(0);
        policy.setParentId(SystemUtils.ROOT_PARENT_ID);
        String policyId = policies.insert(policy);
        rolePolicies.insert(SysRolePostRlt.builder().roleId(role.id()).postId(policyId).postType(PolicyTypes.OBJECT).build());
        return policyId;
    }
}
