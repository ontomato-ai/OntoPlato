package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.SysDomain;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.impl.SysPostDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysRoleDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysRolePostRltDaoJdbcImpl;
import io.ontomato.dataengine.productstorage.GovernedEntryDependencies;
import io.ontomato.dataengine.productstorage.PresetAgentInitializer;
import io.ontomato.dataengine.service.authorization.AuthorizationService.CredentialLimit;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Data;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Decision;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Management;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.service.sys.impl.PostSvcImpl;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import io.ontomato.dataengine.upgrade.AuthorizationSchemaUpgrade;
import java.io.BufferedWriter;
import java.io.StringWriter;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

/** Real PostgreSQL atomicity checks for {@link LegacyAuthorizationUpgrade#run} and baseline recording. */
class LegacyAuthorizationUpgradeAtomicityPostgresTest extends PostgresTestDatabase {
    private static final String DOMAIN = "dom-419";
    private static final String MGMT_POLICY = "post-mgmt-1";

    private TransactionTemplate transactions;
    private JdbcAuthorizationStore store;
    private PostSvcImpl postSvc;
    private SysPostDaoJdbcImpl postDao;
    private SysRolePostRltDaoJdbcImpl rolePostDao;
    private DomainMemberPolicy members;

    @BeforeEach
    void setupSchema() {
        transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
        for (Class<? extends Entity> entity : List.of(SysDomain.class, SysRole.class, SysPost.class, SysRolePostRlt.class)) {
            jdbc.execute(AbsJdbcBaseDao.get(entity).ddl());
        }
        jdbc.update("INSERT INTO sys_domain(id, name, description) VALUES (?, 'Legacy 4.1.9', '')", DOMAIN);
        postDao = new SysPostDaoJdbcImpl(jdbc);
        var roleDao = new SysRoleDaoJdbcImpl(jdbc);
        rolePostDao = new SysRolePostRltDaoJdbcImpl(jdbc);
        members = new DomainMemberPolicy(jdbc);
        postSvc = new PostSvcImpl(postDao, null, rolePostDao, members);
        new AuthorizationSchemaUpgrade(jdbc, roleDao, postSvc, rolePostDao).run();
        store = new JdbcAuthorizationStore(jdbc, members);

        var adminRole = new SysRole();
        adminRole.setId("admin-role");
        adminRole.setDomainId(DOMAIN);
        adminRole.setRoleName("admin");
        adminRole.setRoleType(1);
        roleDao.insert(adminRole);

        var mgmtPost = new SysPost();
        mgmtPost.setId(MGMT_POLICY);
        mgmtPost.setDomainId(DOMAIN);
        mgmtPost.setPostName("Skills Readers");
        mgmtPost.setPostType(PolicyTypes.MANAGEMENT);
        mgmtPost.setFullData(0);
        mgmtPost.setParentId("0");
        postSvc.createPresetPolicy(mgmtPost);
    }

    @Test
    void commitsGrantsAndBuiltinBaselineAtomicallyAndRollsBackBothOnBaselineFailure() throws Exception {
        var deps = mock(GovernedEntryDependencies.class);
        when(deps.readBuiltinEntries()).thenReturn(List.of());
        when(deps.readRegistered(any(), any())).thenReturn(List.of());
        var entryPolicies = new ApplicationEntryPolicies(
                members, store, postSvc, rolePostDao, deps, mock(PresetAgentInitializer.class),
                jdbc, transactions, null, null);

        // 1. Failing baseline write rolls back the entire conversion transaction (zero grants committed).
        var failingEntries = mock(ApplicationEntryPolicies.class);
        when(failingEntries.initializeDomainMemberDefaults(DOMAIN)).thenReturn(List.of());
        doThrow(new IllegalStateException("simulated baseline write failure"))
                .when(failingEntries).recordCurrentBuiltinBaseline();
        var failingUpgrade = buildUpgrade(failingEntries, Decision.ALLOWED);
        try (var out = new BufferedWriter(new StringWriter())) {
            assertThrows(IllegalStateException.class, () -> failingUpgrade.run(samplePlan(), new ObjectMapper(), out));
        }
        assertEquals(0, jdbc.queryForObject(
                "SELECT count(*) FROM management_policy_operation WHERE domain_id = ?", Integer.class, DOMAIN));
        assertEquals(Boolean.FALSE, jdbc.queryForObject(
                "SELECT to_regclass('builtin_entry_dependency_baseline') IS NOT NULL", Boolean.class));

        // 2. Successful conversion commits both authorization grants and the full built-in entry baseline atomically.
        var upgrade = buildUpgrade(entryPolicies, Decision.ALLOWED);
        try (var out = new BufferedWriter(new StringWriter())) {
            upgrade.run(samplePlan(), new ObjectMapper(), out);
        }
        assertEquals(1, jdbc.queryForObject(
                "SELECT count(*) FROM management_policy_operation WHERE domain_id = ? AND policy_id = ? AND operation_id = ?",
                Integer.class, DOMAIN, MGMT_POLICY, "skills.library.read"));
        assertTrue(jdbc.queryForObject(
                "SELECT count(*) FROM builtin_entry_dependency_baseline WHERE entry_key = ?",
                Integer.class, ApplicationEntryPolicies.BUILTIN_ADMIN_ENTRY_DEFAULT_BASELINE_KEY) > 0);
        assertTrue(jdbc.queryForObject(
                "SELECT count(*) FROM builtin_entry_dependency_baseline WHERE entry_key = ? AND object_key = 'settings/sandbox-egress'",
                Integer.class, ApplicationEntryPolicies.BUILTIN_ADMIN_ENTRY_DEFAULT_BASELINE_KEY) == 1);
    }

    private LegacyAuthorizationUpgrade buildUpgrade(ApplicationEntryPolicies entryPolicies, Decision decision) {
        var authority = mock(AuthorizationService.class);
        var subject = mock(SubjectContext.class);
        when(authority.resolveSubject(new VerifiedIdentity(DOMAIN, "u1", CredentialLimit.UNRESTRICTED))).thenReturn(subject);
        when(authority.resolveData(subject, new Data(List.of()))).thenReturn(new UserDataPermission());
        when(authority.decide(subject, new Management("skills.library.read"))).thenReturn(decision);
        var reconfiguration = mock(SavePermissionReconfiguration.class);
        when(reconfiguration.read(List.of(DOMAIN))).thenReturn(List.of());
        return new LegacyAuthorizationUpgrade(jdbc, transactions, postDao, postSvc, rolePostDao, null, store,
                authority, mock(AuthorizationPolicies.class), reconfiguration, mock(PresetAgentPolicies.class),
                null, entryPolicies, mock(PresetAgentInitializer.class));
    }

    private static LegacyAuthorizationUpgrade.Plan samplePlan() {
        var target = new LegacyAuthorizationUpgrade.Target("MANAGEMENT", "skills.library.read", null, null, null);
        var candidate = new LegacyAuthorizationUpgrade.Candidate("skill", target, List.of(MGMT_POLICY), false, false,
                Set.of("u1"), Set.of("u1"), Map.of("u1", List.of(MGMT_POLICY)));
        var person = new LegacyAuthorizationUpgrade.Person("u1", true, false, false, List.of("admin-role"), List.of());
        var domain = new LegacyAuthorizationUpgrade.DomainPlan(DOMAIN, "admin-role", List.of(), List.of(person),
                List.of(candidate), List.of());
        return new LegacyAuthorizationUpgrade.Plan(List.of(domain));
    }
}
