package io.ontomato.dataengine.service.sys.impl;

import io.ontomato.dataengine.service.authorization.PolicyTypes;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.mockito.Mockito.*;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.bean.workflow.WorkflowDirectoryEntry;
import io.ontomato.dataengine.dao.WorkflowDao;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.List;
import java.util.Set;
import java.util.UUID;

import org.h2.jdbcx.JdbcDataSource;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.util.ReflectionTestUtils;

import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.WorkflowStepGrantDao;
import io.ontomato.dataengine.upgrade.WorkflowStepGrantUpgrade;
import io.ontomato.dataengine.dao.sys.impl.SysRoleDaoJdbcImpl;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantQuery;
import io.ontomato.dataengine.service.sys.impl.MemberPlatformAccessQuery;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;

/**
 * The grant table over real JDBC rather than a mock.
 *
 * <p>Checks storage, revocation and deduplication at the JDBC boundary.</p>
 */
class RoleCapabilityGrantTest {

    private JdbcTemplate jdbc;
    private SysRoleDaoJdbcImpl roles;
    private MemberWorkflowGrantSink sink;
    private WorkflowStepGrantDao stepGrants;
    private final ActionDao actions = org.mockito.Mockito.mock(ActionDao.class);
    private final AdminService admin = org.mockito.Mockito.mock(AdminService.class);

    @BeforeEach
    void database() {
        JdbcDataSource dataSource = new JdbcDataSource();
        dataSource.setURL("jdbc:h2:mem:cap-" + UUID.randomUUID()
                + ";MODE=PostgreSQL;DATABASE_TO_LOWER=TRUE;DB_CLOSE_DELAY=-1");
        jdbc = new JdbcTemplate(dataSource);
        jdbc.execute(AbsJdbcBaseDao.get(SysRole.class).ddl());
        roles = new SysRoleDaoJdbcImpl(jdbc);
        jdbc.execute("CREATE TABLE workflow (id TEXT, domain_id TEXT, version INTEGER, status TEXT)");
        jdbc.execute("CREATE TABLE sys_post (id VARCHAR PRIMARY KEY, domain_id VARCHAR, post_type INTEGER)");
        jdbc.execute("CREATE TABLE sys_role_post_rlt (role_id VARCHAR, post_id VARCHAR)");
        jdbc.execute("""
                CREATE TABLE object_policy_grant (domain_id VARCHAR, policy_id VARCHAR, target_kind VARCHAR,
                    target_key VARCHAR, verb VARCHAR, scope TEXT)
                """);
        new WorkflowStepGrantUpgrade(jdbc).run();
        stepGrants = new WorkflowStepGrantDao(jdbc);
        sink = new MemberWorkflowGrantSink(roles, stepGrants);
    }

    @Test
    void grantingWritesOneRowThatNamesItsWorkflowVersion() {
        role("r1", "d1", "LEADER");

        sink.grant("d1", "w1", "LEADER", MemberCapabilityGrantLookup.ACTION, "approve", 3, 1, GrantScope.ALL);

        var rows = stepGrants.inDomain("d1");
        assertEquals(1, rows.size());
        var grant = rows.getFirst().grant();
        assertEquals("r1", grant.roleId());
        assertEquals("approve", grant.actionId());
        assertEquals(3, grant.activeVersion());
    }

    @Test
    void activatingTheSameVersionTwiceDoesNotDuplicateTheGrant() {
        role("r1", "d1", "LEADER");

        sink.grant("d1", "w1", "LEADER", MemberCapabilityGrantLookup.ACTION, "approve", 3, 1, GrantScope.ALL);
        sink.grant("d1", "w1", "LEADER", MemberCapabilityGrantLookup.ACTION, "approve", 3, 1, GrantScope.ALL);

        assertEquals(1, stepGrants.inDomain("d1").size());
    }

    @Test
    void revokingOneVersionLeavesAnEarlierVersionInForce() {
        role("r1", "d1", "LEADER");
        sink.grant("d1", "w1", "LEADER", MemberCapabilityGrantLookup.ACTION, "approve", 1, 1, GrantScope.ALL);
        sink.grant("d1", "w1", "LEADER", MemberCapabilityGrantLookup.ACTION, "approve", 2, 1, GrantScope.ALL);

        sink.revokeActivatedBy("d1", "w1", 1);

        assertEquals(List.of(2), stepGrants.inDomain("d1").stream().map(row -> row.grant().activeVersion()).toList());
    }

    @Test
    void revokingTouchesOnlyItsOwnDomain() {
        role("r1", "d1", "LEADER");
        role("r2", "d2", "LEADER");
        sink.grant("d1", "w1", "LEADER", MemberCapabilityGrantLookup.ACTION, "approve", 1, 1, GrantScope.ALL);
        sink.grant("d2", "w1", "LEADER", MemberCapabilityGrantLookup.ACTION, "approve", 1, 1, GrantScope.ALL);

        sink.revokeActivatedBy("d1", "w1", 1);

        assertTrue(stepGrants.inDomain("d1").isEmpty());
        assertEquals(1, stepGrants.inDomain("d2").size());
    }

    @Test
    void aStepNamingARoleTheDomainDoesNotHaveFailsLoudly() {
        var refused = assertThrows(IllegalArgumentException.class,
                () -> sink.grant("d1", "w1", "LEADER", MemberCapabilityGrantLookup.ACTION, "approve", 1, 1, GrantScope.ALL));

        assertTrue(refused.getMessage().contains("does not exist"), refused.getMessage());
        assertTrue(stepGrants.inDomain("d1").isEmpty());
    }

    @Test
    void theSameRoleCodeInAnotherDomainIsNotUsed() {
        role("r2", "d2", "LEADER");

        assertThrows(IllegalArgumentException.class,
                () -> sink.grant("d1", "w1", "LEADER", MemberCapabilityGrantLookup.ACTION, "approve", 1, 1, GrantScope.ALL));
    }

    private void role(String id, String domainId, String name) {
        SysRole role = new SysRole();
        role.setId(id);
        role.setDomainId(domainId);
        role.setRoleName(name);
        role.setRoleType(0);
        roles.insert(role);
    }

    @Test
    void stepScopesAndDirectGrantsStayIndependent() {
        role("r1", "d1", "LEADER");
        jdbc.update("INSERT INTO workflow VALUES ('w1','d1',3,'ACTIVE')");
        var assigned = new GrantScope(GrantScope.Kind.assigned_to_self, "Order", "handler");
        sink.grant("d1", "w1", "LEADER", MemberCapabilityGrantLookup.ACTION, "approve", 3, 1, assigned);
        sink.grant("d1", "w1", "LEADER", MemberCapabilityGrantLookup.ACTION, "approve", 3, 2, GrantScope.ALL);

        directGrant("d1", "p1", "r1", "direct", "EXECUTE");
        var query = new MemberCapabilityGrantQuery(jdbc, stepGrants, roles);
        var members = mock(UserPermissionSvc.class);
        when(members.getEffectiveRoleIds("member", "d1")).thenReturn(Set.of("r1"));
        var lookup = new MemberCapabilityGrantLookup(members, stepGrants, mock(OrganizationSvc.class));
        var steps = lookup.stepAdmissions("member", "d1", "w1", 3);
        assertEquals(Set.of(1, 2), steps.keySet());
        assertEquals(List.of(new MemberCapabilityGrantLookup.Match("Order", "handler", List.of("member"))),
                steps.get(1).matches());
        assertTrue(steps.get(2).unrestricted());
        assertTrue(lookup.stepAdmissions("member", "d1", "w1", 2).isEmpty());
        assertEquals(Set.of(
                new MemberCapabilityGrantQuery.Grant("r1", "LEADER", "ACTION", "direct", null, null, null, null, GrantScope.ALL, true),
                new MemberCapabilityGrantQuery.Grant("r1", "LEADER", "ACTION", "approve", null, "w1", "3", 1, assigned, true),
                new MemberCapabilityGrantQuery.Grant("r1", "LEADER", "ACTION", "approve", null, "w1", "3", 2, GrantScope.ALL, true)
        ), Set.copyOf(query.grantsInDomain("d1")));

        sink.revokeWorkflow("d1", "w1");
        assertEquals(List.of(new MemberCapabilityGrantQuery.Grant("r1", "LEADER", "ACTION", "direct",
                null, null, null, null, GrantScope.ALL, true)), query.grantsInDomain("d1"));
        assertTrue(lookup.stepAdmissions("member", "d1", "w1", 3).isEmpty());
    }

    @Test
    void scopedWorkflowStepLinksSelectOnlyInForceStepsAndVisibleWorkflowNames() {
        role("r1", "d1", "Reviewer");
        role("r2", "d1", "Other role");
        role("foreign-role", "d2", "Foreign");
        jdbc.update("INSERT INTO workflow VALUES ('w1', 'd1', 3, 'ACTIVE'), ('inactive', 'd1', 1, 'INACTIVE'), ('w2', 'd2', 3, 'ACTIVE')");
        jdbc.execute("ALTER TABLE workflow ADD COLUMN name VARCHAR");
        jdbc.update("UPDATE workflow SET name = 'Approval' WHERE id = 'w1'");
        var scope = new GrantScope(GrantScope.Kind.self_organization, "Order", "orgId");
        sink.grant("d1", "w1", "Reviewer", MemberCapabilityGrantLookup.ACTION, "review", 3, 2, scope);
        sink.grant("d1", "w1", "Reviewer", MemberCapabilityGrantLookup.ACTION, "old", 2, 1, GrantScope.ALL);
        sink.grant("d1", "inactive", "Reviewer", MemberCapabilityGrantLookup.ACTION, "inactive", 1, 1, GrantScope.ALL);
        sink.grant("d1", "w1", "Other role", MemberCapabilityGrantLookup.ACTION, "other", 3, 1, GrantScope.ALL);
        sink.grant("d2", "w2", "Foreign", MemberCapabilityGrantLookup.ACTION, "foreign", 3, 1, GrantScope.ALL);
        directGrant("d1", "policy", "r1", "direct", "EXECUTE");
        roles.deleteById("r2");
        var directory = new MemberCapabilityGrantQuery(jdbc, stepGrants, roles);
        var step = new MemberCapabilityGrantQuery.WorkflowStepLink("r1", "Reviewer", "w1", 2, "3", scope);
        var outgoing = directory.workflowStepLinks("d1", "r1", true);
        var incoming = directory.workflowStepLinks("d1", "w1", false);
        assertEquals(List.of(step), outgoing.links());
        assertEquals(Set.of(step, new MemberCapabilityGrantQuery.WorkflowStepLink("r2", null, "w1", 1, "3", GrantScope.ALL)),
                Set.copyOf(incoming.links()));
        assertTrue(incoming.workflows().isEmpty());
        assertTrue(directory.workflowStepLinks("d1", "w2", false).links().isEmpty());
        var workflows = new WorkflowDao();
        ReflectionTestUtils.setField(workflows, "jdbcTemplate", jdbc);
        assertEquals(List.of(new WorkflowDirectoryEntry("w1", "Approval", "ACTIVE", 3)), outgoing.workflows());
        assertEquals(outgoing.workflows(), workflows.directoryEntries("d1", Set.of("w1", "w2", "missing")));
        assertEquals(List.of(new WorkflowDirectoryEntry("inactive", null, "INACTIVE", 1)),
                workflows.directoryEntries("d1", Set.of("inactive")));
    }

    @Test
    void countsDistinctGrantedRolesIncludingDeletedRolesFromHistoricalSteps() {
        role("shared", "d1", "Shared");
        role("direct-only", "d1", "Direct");
        role("no-execute", "d1", "No execute");
        role("deleted", "d1", "Deleted");
        role("foreign", "d2", "Foreign");
        directGrant("d1", "p1", "shared", "review", "EXECUTE");
        directGrant("d1", "p2", "direct-only", "review", "EXECUTE");
        directGrant("d1", "p3", "no-execute", "review", "DESIGN");
        directGrant("d2", "p4", "foreign", "review", "EXECUTE");
        sink.grant("d1", "w1", "Shared", MemberCapabilityGrantLookup.ACTION, "review", 3, 1, GrantScope.ALL);
        sink.grant("d1", "w1", "Deleted", MemberCapabilityGrantLookup.ACTION, "review", 3, 1, GrantScope.ALL);
        sink.grant("d1", "w1", "Deleted", MemberCapabilityGrantLookup.ACTION, "publish", 3, 2, GrantScope.ALL);
        roles.deleteById("deleted");

        var grants = new MemberCapabilityGrantQuery(jdbc, stepGrants, roles);
        var platformAccess = new MemberPlatformAccessQuery(roles, mock());
        assertEquals(new MemberCapabilityGrantQuery.RoleCounts(3, 1), grants.countRolesInDomain("d1"));
        assertEquals(3, platformAccess.countRolesInDomain("d1"));
        assertEquals(new MemberCapabilityGrantQuery.RoleCounts(1, 0), grants.countRolesInDomain("d2"));
        var scoped = Set.of("shared", "deleted", "no-execute", "foreign");
        assertEquals(Set.of(new MemberPlatformAccessQuery.RoleName("shared", "Shared"),
                new MemberPlatformAccessQuery.RoleName("deleted", null)), Set.copyOf(grants.grantRoleNamesInDomain("d1", scoped)));
        assertEquals(Set.of(new MemberPlatformAccessQuery.RoleName("shared", "Shared"),
                new MemberPlatformAccessQuery.RoleName("no-execute", "No execute")), Set.copyOf(platformAccess.roleNamesInDomain("d1", scoped)));
    }

    private void directGrant(String domainId, String postId, String roleId, String actionId, String verb) {
        jdbc.update("INSERT INTO sys_post VALUES (?, ?, ?)", postId, domainId, PolicyTypes.OBJECT);
        jdbc.update("INSERT INTO sys_role_post_rlt VALUES (?, ?)", roleId, postId);
        jdbc.update("INSERT INTO object_policy_grant VALUES (?, ?, 'ACTION', ?, ?, ?)", domainId, postId,
                actionId, verb, com.alibaba.fastjson2.JSON.toJSONString(GrantScope.ALL));
    }

    @Test
    void aDirectRestrictedGrantMustNameAFieldOnItsOwnActionTarget() {
        var action = new io.ontomato.dataengine.bean.action.Action();
        action.setDomainId("d1");
        action.setStatus(io.ontomato.dataengine.bean.action.Action.STATUS_PUBLISHED);
        when(actions.queryById("approve")).thenReturn(new Object[]{action, "f"});
        when(admin.getJSONRule("d1")).thenReturn(java.util.Map.of("classDef", List.of(
                java.util.Map.of("className", "Order", "attrs", List.of(java.util.Map.of("name", "department"))))));

        var authorization = mock(io.ontomato.dataengine.service.authorization.AuthorizationService.class);
        var store = mock(io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore.class);
        var ctx = new io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext(
                new io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity("d1", "member", request -> true),
                null, java.util.Map.of(), Set.of(), Set.of());
        when(authorization.decide(org.mockito.ArgumentMatchers.same(ctx), org.mockito.ArgumentMatchers.any()))
                .thenReturn(new io.ontomato.dataengine.service.authorization.AuthorizationService.Decision(true, null, null));
        var policies = new io.ontomato.dataengine.service.authorization.AuthorizationPolicies(
                store, new io.ontomato.dataengine.service.authorization.ManagementOperations(List.of()), authorization, actions, admin, null, null, null);
        var target = new ObjectTarget("d1", Kind.ACTION, "approve");
        var scope = new GrantScope(GrantScope.Kind.self_organization, "Order", "department");
        var grant = new ObjectGrant("policy", target, Verb.EXECUTE, scope);
        assertThrows(IllegalArgumentException.class, () -> policies.grantObject(ctx, grant));
        action.setTarget(new io.ontomato.dataengine.bean.action.ActionTarget("Order", "key"));
        assertThrows(IllegalArgumentException.class, () -> policies.grantObject(ctx, new ObjectGrant("policy", target, Verb.EXECUTE,
                new GrantScope(GrantScope.Kind.self_organization, "Order", "bad_field"))));
        verifyNoInteractions(store);

        policies.grantObject(ctx, grant);

        verify(store).grantObject(grant);
    }
}
