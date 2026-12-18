package io.ontomato.dataengine.service.sys.impl;

import static io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationSubjects;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import java.util.Map;
import io.ontomato.dataengine.dao.sys.WorkflowStepGrantDao;
import io.ontomato.dataengine.upgrade.WorkflowStepGrantUpgrade;
import java.util.List;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doReturn;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.spy;
import static org.mockito.Mockito.when;

import java.util.Set;
import java.util.UUID;

import org.h2.jdbcx.JdbcDataSource;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.util.ReflectionTestUtils;

import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.impl.SysRoleDaoJdbcImpl;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;

/**
 * Whether a stored grant actually conveys authority right now.
 *
 * <p>A grant row records what a revision approved. That is not the same question as what is approved
 * today: when a later revision takes a role out of a step, the old row is still in the table, and a
 * deactivated workflow leaves its rows behind on purpose (the record is the point). So the executor
 * must compare the row against the revision currently in force, and these cases fix that comparison —
 * a leftover row must not keep granting an action forever.</p>
 */
class MemberCapabilityGrantLookupTest {

    private static final String DOMAIN = "d1";
    private static final String ROLE = "r1";
    private static final String WORKFLOW = "w1";
    private static final String ACTION = "approve";

    private JdbcTemplate jdbc;
    private WorkflowDao workflows;
    private UserPermissionSvc permissions;
    private MemberCapabilityGrantLookup lookup;
    private WorkflowStepGrantDao stepGrants;
    private MemberWorkflowGrantSink sink;
    private JdbcAuthorizationStore policies;
    private AuthorizationService authorization;
    private final OrganizationSvc organizations = mock(OrganizationSvc.class);

    @BeforeEach
    void database() {
        JdbcDataSource dataSource = new JdbcDataSource();
        dataSource.setURL("jdbc:h2:mem:lookup-" + UUID.randomUUID()
                + ";MODE=PostgreSQL;DATABASE_TO_LOWER=TRUE;DB_CLOSE_DELAY=-1");
        jdbc = new JdbcTemplate(dataSource);
        jdbc.execute(AbsJdbcBaseDao.get(SysRole.class).ddl());

        new SysRoleDaoJdbcImpl(jdbc).insert(role());
        workflows = new WorkflowDao();
        ReflectionTestUtils.setField(workflows, "jdbcTemplate", jdbc);
        workflows.initIndex();
        stepGrants = new WorkflowStepGrantDao(jdbc);
        new WorkflowStepGrantUpgrade(jdbc).run();
        sink = new MemberWorkflowGrantSink(new SysRoleDaoJdbcImpl(jdbc), stepGrants);

        permissions = mock(UserPermissionSvc.class);
        when(permissions.getEffectiveRoleIds("u1", DOMAIN)).thenReturn(Set.of(ROLE));
        lookup = new MemberCapabilityGrantLookup(permissions, stepGrants, organizations);
        var subjects = mock(AuthorizationSubjects.class);
        when(subjects.resolveRoles(DOMAIN, "u1")).thenReturn(
                new RoleResolution(Set.of(ROLE), Set.of(ROLE), List.of(), Set.of(), Map.of(), false));
        jdbc.execute("CREATE TABLE action (id text PRIMARY KEY, domain_id text, status text, created_by text, coauthor_ids text)");
        for (String actionId : List.of(ACTION, "transition-action")) {
            jdbc.update("INSERT INTO action VALUES (?, ?, ?, 'author', '[]')", actionId, DOMAIN,
                    io.ontomato.dataengine.bean.action.Action.STATUS_PUBLISHED);
        }
        policies = spy(new JdbcAuthorizationStore(jdbc, null));
        doReturn(List.of(new PolicyRef(ROLE, "p", PolicyKind.OBJECT))).when(policies).policies(DOMAIN, Set.of(ROLE));
        doReturn(List.of()).when(policies).objectGrants(any(), eq(Verb.EXECUTE), eq(Set.of("p")));
        authorization = new AuthorizationService(subjects, policies, new ManagementOperations(List.of()), lookup, null);
        sink.grant(DOMAIN, WORKFLOW, "LEADER", MemberCapabilityGrantLookup.ACTION, ACTION, 1, 1, GrantScope.ALL);
    }

    private boolean standalone(String actionId) {
        var context = authorization.resolveSubject(new VerifiedIdentity(DOMAIN, "u1", CredentialLimit.UNRESTRICTED));
        return authorization.decideAction(context, new Action(new ObjectTarget(DOMAIN, Kind.ACTION, actionId),
                new Standalone(), io.ontomato.dataengine.service.ExecutionTarget.LIVE,
                new OwnerFacts("author", DefinitionState.PUBLISHED))).decision().allowed();
    }

    @Test
    void standaloneNeverBorrowsAWorkflowRole() {
        assertTrue(lookup.stepAdmissions("unprivileged", DOMAIN, WORKFLOW, 1).isEmpty());
        assertTrue(lookup.stepAdmissions("u1", "other", WORKFLOW, 1).isEmpty());
        publish(WORKFLOW, 1, Workflow.STATUS_ACTIVE);
        assertTrue(lookup.stepAdmissions("u1", DOMAIN, WORKFLOW, 1).get(1).admitted());
        assertFalse(standalone(ACTION));
    }

    @Test
    void activatingAWorkflowDoesNotGrantExecutionOfAnUngrantableAction() {
        String action = "transition-action";
        assertFalse(standalone(action));
        sink.grant(DOMAIN, WORKFLOW, "LEADER", MemberCapabilityGrantLookup.ACTION, action, 1, 2, GrantScope.ALL);
        publish(WORKFLOW, 1, Workflow.STATUS_ACTIVE);
        assertFalse(standalone(action));
        assertFalse(lookup.stepAdmissions("admin", DOMAIN, WORKFLOW, 1).containsKey(2));
        assertTrue(lookup.stepAdmissions("u1", DOMAIN, WORKFLOW, 1).containsKey(2));
    }

    @Test
    void aGrantOfTheRevisionInForceConveysAuthority() {
        publish(WORKFLOW, 1, Workflow.STATUS_ACTIVE);

        assertTrue(lookup.stepAdmissions("u1", DOMAIN, WORKFLOW, 1).get(1).admitted());
    }

    @Test
    void aGrantOfAnOlderRevisionStopsConveyingAuthority() {
        // Revision 2 no longer names this role, so revision 1's row must go quiet even though it is
        // still in the table — that row is the record of what was once approved, not a live permission.
        publish(WORKFLOW, 1, Workflow.STATUS_ACTIVE);
        publish(WORKFLOW, 2, Workflow.STATUS_ACTIVE);

        assertTrue(lookup.stepAdmissions("u1", DOMAIN, WORKFLOW, 1).isEmpty());
    }

    @Test
    void aDeactivatedWorkflowConveysNothingEvenWithItsRowStillPresent() {
        publish(WORKFLOW, 1, Workflow.STATUS_INACTIVE);

        assertTrue(lookup.stepAdmissions("u1", DOMAIN, WORKFLOW, 1).isEmpty());
        // The row is deliberately kept: withdrawing authority is not the same as rewriting history.
        assertTrue(stepGrants.inDomain(DOMAIN).size() == 1);
    }

    @Test
    void stoppingTheWorkflowLeavesAnOrdinaryActionGrantInForce() {
        var action = new ObjectTarget(DOMAIN, Kind.ACTION, ACTION);
        doReturn(List.of(new ObjectGrant("p", action, Verb.EXECUTE, GrantScope.ALL)))
                .when(policies).objectGrants(action, Verb.EXECUTE, Set.of("p"));
        publish(WORKFLOW, 1, Workflow.STATUS_ACTIVE);
        assertTrue(standalone(ACTION));
        publish(WORKFLOW, 1, Workflow.STATUS_INACTIVE);
        sink.revokeActivatedBy(DOMAIN, WORKFLOW, 1);
        assertTrue(lookup.stepAdmissions("u1", DOMAIN, WORKFLOW, 1).isEmpty());
        assertTrue(standalone(ACTION));
    }

    @Test
    void revisionNumbersAreOnlyMeaningfulWithinTheirOwnWorkflow() {
        // Both workflows are active at revision 1. The second workflow's revision 1 must not authorize
        // the first workflow's grant, nor the reverse: the number alone says nothing.
        publish(WORKFLOW, 1, Workflow.STATUS_ACTIVE);
        publish("w2", 1, Workflow.STATUS_ACTIVE);

        assertTrue(lookup.stepAdmissions("u1", DOMAIN, WORKFLOW, 1).get(1).admitted());
        assertTrue(lookup.stepAdmissions("u1", DOMAIN, "w2", 1).isEmpty());
    }

    @Test
    void aSubjectWithoutTheRoleIsRefusedRegardlessOfVersion() {
        publish(WORKFLOW, 1, Workflow.STATUS_ACTIVE);
        when(permissions.getEffectiveRoleIds("u2", DOMAIN)).thenReturn(Set.of());

        assertTrue(lookup.stepAdmissions("u2", DOMAIN, WORKFLOW, 1).isEmpty());
    }

    /**
     * A workflow row at the given status and revision, which is what "in force" is read from.
     *
     * <p>Written as plain SQL on purpose: {@code WorkflowDao.save} uses PostgreSQL's {@code ON CONFLICT},
     * which this H2 mode does not parse, and what these cases need is the resulting row, not the upsert.</p>
     */
    private void publish(String workflowId, int version, String status, String steps) {
        Integer existing = jdbc.queryForObject(
                "SELECT COUNT(*) FROM workflow WHERE id = ?", Integer.class, workflowId);
        long now = System.currentTimeMillis();
        if (existing == null || existing == 0) {
            jdbc.update(
                    "INSERT INTO workflow (id, name, description, domain_id, status, version, steps, "
                            + "run_class_name, create_timestamp, modify_timestamp, created_by) "
                            + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    workflowId, "流程 " + workflowId, "", DOMAIN, status, version, steps, null, now, now, null);
        } else {
            jdbc.update(
                    "UPDATE workflow SET status = ?, version = ?, steps = ? WHERE id = ?",
                    status, version, steps, workflowId);
        }
        jdbc.update(
                "DELETE FROM workflow_version WHERE workflow_id = ? AND version = ?",
                workflowId, version);
        jdbc.update(
                "INSERT INTO workflow_version (id, workflow_id, domain_id, version, name, description, "
                        + "steps, run_class_name, run_contract, temporary, case_form_schema, create_timestamp) "
                        + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                UUID.randomUUID().toString(), workflowId, DOMAIN, version, "流程 " + workflowId, "",
                steps, null, null, false, null, now);
    }

    private SysRole role() {
        SysRole role = new SysRole();
        role.setId(ROLE);
        role.setDomainId(DOMAIN);
        role.setRoleName("LEADER");
        return role;
    }

    @Test
    void onlyEffectiveRolesAndVersionsContributeTheirOwnScope() {
        publish(WORKFLOW, 1, Workflow.STATUS_ACTIVE);
        var kind = MemberCapabilityGrantLookup.ACTION;
        String action = "scoped";
        var scopes = List.of(GrantScope.Kind.self_organization, GrantScope.Kind.self_subtree, GrantScope.Kind.self_descendants);
        var roots = Set.of("actual-role-root");
        when(permissions.getRoleOrganizationRoots("u1", DOMAIN, ROLE)).thenReturn(roots);
        for (int i = 0; i < scopes.size(); i++) {
            var k = scopes.get(i);
            sink.grant(DOMAIN, WORKFLOW, "LEADER", kind, action, 1, i + 2, new GrantScope(k, "Order", "org"));
            when(organizations.codesFromRoots(roots, io.ontomato.dataengine.service.OrganizationScope.valueOf(k.name().toUpperCase(java.util.Locale.ROOT)), DOMAIN))
                    .thenReturn(List.of(k.name()));
        }
        sink.grant(DOMAIN, WORKFLOW, "LEADER", kind, action, 1, 5, new GrantScope(GrantScope.Kind.initiated_by_self, "Order", "creator"));
        sink.grant(DOMAIN, WORKFLOW, "LEADER", kind, action, 1, 6, new GrantScope(GrantScope.Kind.assigned_to_self, "Order", "holder"));
        sink.grant(DOMAIN, WORKFLOW, "LEADER", kind, action, 2, 1, GrantScope.ALL);
        var active = lookup.stepAdmissions("u1", DOMAIN, WORKFLOW, 1);
        var allowed = active.entrySet().stream().filter(step -> step.getKey() != 1).map(Map.Entry::getValue).toList();
        assertTrue(allowed.stream().noneMatch(MemberCapabilityGrantLookup.Admission::unrestricted));
        org.junit.jupiter.api.Assertions.assertEquals(Set.of(
            new MemberCapabilityGrantLookup.Match("Order", "org", List.of("self_organization")),
            new MemberCapabilityGrantLookup.Match("Order", "org", List.of("self_subtree")),
            new MemberCapabilityGrantLookup.Match("Order", "org", List.of("self_descendants")),
            new MemberCapabilityGrantLookup.Match("Order", "creator", List.of("u1")),
            new MemberCapabilityGrantLookup.Match("Order", "holder", List.of("u1"))), allowed.stream().flatMap(result -> result.matches().stream()).collect(java.util.stream.Collectors.toSet()));
        assertTrue(lookup.stepAdmissions("u2", DOMAIN, WORKFLOW, 1).isEmpty());
        publish(WORKFLOW, 2, Workflow.STATUS_ACTIVE);
        assertTrue(lookup.stepAdmissions("u1", DOMAIN, WORKFLOW, 2).get(1).unrestricted());
    }

    @Test
    void pendingKeepsScopeOnItsStepAndNeverIncludesDirectOrInactiveGrants() {
        publish(WORKFLOW, 1, Workflow.STATUS_ACTIVE);
        sink.grant(DOMAIN, WORKFLOW, "LEADER", MemberCapabilityGrantLookup.ACTION, ACTION, 1, 2,
                   new GrantScope(GrantScope.Kind.assigned_to_self, "Order", "handler"));
        sink.grant(DOMAIN, WORKFLOW, "LEADER", MemberCapabilityGrantLookup.ACTION, ACTION, 2, 3, GrantScope.ALL);
        var target = new ObjectTarget(DOMAIN, Kind.ACTION, ACTION);
        when(policies.objectGrants(target, Verb.EXECUTE, Set.of("p")))
                .thenReturn(List.of(new ObjectGrant("p", target, Verb.EXECUTE, GrantScope.ALL)));
        var steps = lookup.stepAdmissions("u1", DOMAIN, WORKFLOW, 1);
        org.junit.jupiter.api.Assertions.assertEquals(Set.of(1, 2), steps.keySet());
        assertTrue(steps.get(1).unrestricted());
        org.junit.jupiter.api.Assertions.assertEquals(List.of(new MemberCapabilityGrantLookup.Match("Order","handler",List.of("u1"))), steps.get(2).matches());
        assertTrue(lookup.stepAdmissions("u1", DOMAIN, WORKFLOW, 2).isEmpty());
        assertTrue(lookup.stepAdmissions("u2", DOMAIN, WORKFLOW, 1).isEmpty());
    }

    @Test
    void missingObjectPolicyAlwaysDeniesStandaloneExecution() {
        assertFalse(standalone("legacy"));
        publish(WORKFLOW, 1, Workflow.STATUS_ACTIVE);
        assertTrue(lookup.stepAdmissions("u1", DOMAIN, WORKFLOW, 1).get(1).admitted());
        assertFalse(standalone(ACTION));
    }

    @Test
    void caseScopedActionsDoNotFallBackToDirectActionExecution() {
        publish(
                WORKFLOW,
                1,
                Workflow.STATUS_ACTIVE,
                """
                [{"stepNo":1,"name":"评审","roleCode":"LEADER","actionId":"case-action",
                  "caseScoped":true}]
                """);

        assertFalse(standalone("case-action"));
    }

    private void publish(String workflowId, int version, String status) {
        publish(workflowId, version, status, "[]");
    }
}
