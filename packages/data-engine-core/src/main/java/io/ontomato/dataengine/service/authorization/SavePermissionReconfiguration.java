package io.ontomato.dataengine.service.authorization;

import com.fasterxml.jackson.annotation.JsonInclude;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import java.util.List;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/** Reports missing save operations and unresolved targets found while restoring entry grants. */
@Component
public record SavePermissionReconfiguration(JdbcTemplate jdbc, JdbcAuthorizationStore store) {
    public sealed interface Item permits Impact, MissingTarget {}
    public record Impact(String domainId, String roleId, String roleName, Kind objectKind, String requiredOperation) implements Item {}
    public record MissingTarget(String domainId, String policyId, String entryId, Kind objectKind, String objectKey,
            @JsonInclude(JsonInclude.Include.NON_NULL) String presetKind) implements Item {
        String label() {
            return presetKind == null ? objectKind + "/" + objectKey : presetKind;
        }
    }

    public List<Impact> read() {
        return read(jdbc.queryForList("SELECT id FROM sys_domain ORDER BY id", String.class));
    }

    public List<Impact> read(List<String> domainIds) {
        return domainIds.stream().flatMap(domain -> inDomain(domain).stream()).toList();
    }

    private List<Impact> inDomain(String domain) {
        var managementByPolicy = store.domainManagementOperations(domain);
        var managementByRole = new java.util.HashMap<String, java.util.Set<String>>();
        var domainWide = new java.util.HashSet<String>();
        jdbc.query("""
                SELECT rp.post_id, r.id, r.role_type FROM sys_role_post_rlt rp
                JOIN sys_role r ON r.id = rp.role_id
                WHERE r.domain_id = ? AND rp.post_type = ?
                """, rs -> {
            var operations = managementByPolicy.getOrDefault(rs.getString("post_id"), java.util.Set.of());
            if (rs.getInt("role_type") == DomainMemberPolicy.ROLE_TYPE) domainWide.addAll(operations);
            managementByRole.computeIfAbsent(rs.getString("id"), id -> new java.util.HashSet<>()).addAll(operations);
        }, domain, PolicyTypes.MANAGEMENT);
        return jdbc.query("""
                SELECT DISTINCT r.id, r.role_name, g.target_kind FROM object_policy_grant g
                JOIN sys_role_post_rlt rp ON rp.post_id = g.policy_id AND rp.post_type = ?
                JOIN sys_role r ON r.id = rp.role_id AND r.domain_id = g.domain_id
                WHERE g.domain_id = ? AND g.verb = 'EDIT' AND r.role_type IS DISTINCT FROM 1
                ORDER BY r.id, g.target_kind
                """, (rs, row) -> {
            var kind = Kind.valueOf(rs.getString("target_kind"));
            return new Impact(domain, rs.getString("id"), rs.getString("role_name"), kind,
                    ObjectSave.request(kind).operationId());
        }, PolicyTypes.OBJECT, domain).stream().filter(impact ->
                !AuthorizationWildcards.includesManagement(domainWide, impact.requiredOperation())
                        && !AuthorizationWildcards.includesManagement(
                                managementByRole.getOrDefault(impact.roleId(), java.util.Set.of()), impact.requiredOperation()))
                .toList();
    }
}
