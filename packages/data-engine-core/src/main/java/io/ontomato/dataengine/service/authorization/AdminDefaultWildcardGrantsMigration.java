package io.ontomato.dataengine.service.authorization;

import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.migration.DataEngineMigration;
import io.ontomato.dataengine.service.sys.PostSvc;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
@RequiredArgsConstructor
public class AdminDefaultWildcardGrantsMigration implements DataEngineMigration {
    public static final String ID = "20261218-admin-default-wildcard-grants";

    private record Administrator(String domain, String role) {}

    private final JdbcTemplate jdbc;
    private final PostSvc policies;
    private final SysRolePostRltDao rolePolicies;
    private final JdbcAuthorizationStore store;
    private final AuthorizationPolicies authorizationPolicies;

    @Override
    public String id() {
        return ID;
    }

    @Override
    public void run() {
        var administrators = jdbc.query("""
                SELECT r.domain_id, r.id FROM sys_role r
                JOIN sys_domain d ON d.id = r.domain_id
                WHERE r.role_type = 1 ORDER BY r.domain_id, r.id
                """, (rs, index) -> new Administrator(rs.getString("domain_id"), rs.getString("id")));
        for (var admin : administrators) {
            // Legacy policies carry no provenance that distinguishes a default from a customized policy.
            createDefault(admin, DomainDefaultPolicies.ADMIN_DATA_POLICY_NAME, PolicyTypes.BUSINESS_DATA);
            String management = createDefault(admin, DomainDefaultPolicies.ADMIN_MANAGEMENT_POLICY_NAME, PolicyTypes.MANAGEMENT);
            authorizationPolicies.restoreManagementOperations(admin.domain(), management, java.util.List.of(AuthorizationWildcards.ALL));
            String objects = createDefault(admin, DomainDefaultPolicies.ADMIN_OBJECT_POLICY_NAME, PolicyTypes.OBJECT);
            DomainDefaultPolicies.grantAdministratorObjects(store, admin.domain(), objects);
        }
    }

    private String createDefault(Administrator admin, String name, int type) {
        return DomainDefaultPolicies.createPolicy(admin.domain(), admin.role(), name, type, policies, rolePolicies);
    }
}
