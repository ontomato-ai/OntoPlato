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

    @Override
    public String id() {
        return ID;
    }

    @Override
    public void run() {
        var administrators = jdbc.query("""
                SELECT domain_id, id FROM sys_role WHERE role_type = 1 ORDER BY domain_id, id
                """, (rs, index) -> new Administrator(rs.getString("domain_id"), rs.getString("id")));
        for (var admin : administrators) {
            String data = exclusiveDefault(admin, DomainDefaultPolicies.ADMIN_DATA_POLICY_NAME, PolicyTypes.BUSINESS_DATA);
            jdbc.update("UPDATE sys_post SET full_data = 1 WHERE id = ? AND domain_id = ?", data, admin.domain());
            String management = exclusiveDefault(admin, DomainDefaultPolicies.ADMIN_MANAGEMENT_POLICY_NAME, PolicyTypes.MANAGEMENT);
            store.grantManagementOperation(admin.domain(), management, AuthorizationWildcards.ALL);
            String objects = exclusiveDefault(admin, DomainDefaultPolicies.ADMIN_OBJECT_POLICY_NAME, PolicyTypes.OBJECT);
            DomainDefaultPolicies.grantAdministratorObjects(store, admin.domain(), objects);
        }
    }

    private String exclusiveDefault(Administrator admin, String name, int type) {
        String existing = DomainDefaultPolicies.findExclusiveDefault(jdbc, admin.domain(), admin.role(), name, type);
        return existing != null ? existing
                : DomainDefaultPolicies.createPolicy(admin.domain(), admin.role(), name, type, policies, rolePolicies);
    }
}
