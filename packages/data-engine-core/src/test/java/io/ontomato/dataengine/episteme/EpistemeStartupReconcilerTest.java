package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.applications.ApplicationCatalogUpgrade;
import io.ontomato.dataengine.migration.DataEngineMigrationRunner;
import io.ontomato.dataengine.productstorage.PresetAgentInitializer;
import io.ontomato.dataengine.productstorage.PresetAgentStartupReconciler;
import io.ontomato.dataengine.service.AdminService;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Consumer;
import org.junit.jupiter.api.Test;
import org.springframework.boot.ApplicationRunner;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.AnnotationAwareOrderComparator;
import org.springframework.core.annotation.OrderUtils;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

class EpistemeStartupReconcilerTest {

    private static TransactionTemplate immediateTransactions() {
        var tx = mock(TransactionTemplate.class);
        doAnswer(invocation -> {
            Consumer<TransactionStatus> callback = invocation.getArgument(0);
            callback.accept(mock(TransactionStatus.class));
            return null;
        }).when(tx).executeWithoutResult(any());
        return tx;
    }

    private static SysDomain domain(String id) {
        var d = new SysDomain();
        d.setId(id);
        return d;
    }

    @Test
    void installsFreshDomainAndReconcilesExistingDomain() {
        var domains = mock(SysDomainDao.class);
        var roles = mock(SysRoleDao.class);
        var roleUsers = mock(SysRoleUserRltDao.class);
        var schema = mock(EpistemeSchema.class);
        var actions = mock(EpistemeActions.class);
        var governance = mock(EpistemeGovernance.class);
        var workflow = mock(EpistemeWorkflow.class);
        var jdbc = mock(JdbcTemplate.class);
        var tx = immediateTransactions();

        when(domains.queryList(any())).thenReturn(List.of(domain("uninstalled"), domain("installed")));
        when(schema.isInstalled("uninstalled")).thenReturn(false);
        when(schema.isInstalled("installed")).thenReturn(true);
        when(schema.inspectDrift("uninstalled")).thenReturn(new EpistemeSchema.Drift(
                false, List.of(), Map.of(), false, false));
        when(actions.reconcile("uninstalled", "admin-u1")).thenReturn(
                new EpistemeActions.ReconcileResult(Map.of("register", "a2"), List.of("register"), List.of()));
        when(governance.reconcile("uninstalled", Map.of())).thenReturn(
                new EpistemeGovernance.ReconcileResult(0, 0, List.of()));
        when(workflow.reconcile("uninstalled", "admin-u1", Set.of())).thenReturn(
                new EpistemeWorkflow.ReconcileResult("wf-2", true, List.of()));

        var newlyAdded = Map.of("episteme_passage", Set.of("kind", "structure_json"));
        when(schema.inspectDrift("installed")).thenReturn(new EpistemeSchema.Drift(
                true, List.of("episteme_qa"), newlyAdded, true, true));

        var adminRole = new SysRole(); adminRole.setId("r1"); adminRole.setRoleType(1);
        var roleUser = new SysRoleUserRlt(); roleUser.setRoleId("r1"); roleUser.setUserId("admin-u1");
        when(roles.queryList(any())).thenReturn(List.of(adminRole));
        when(roleUsers.queryList(any())).thenReturn(List.of(roleUser));

        when(actions.reconcile("installed", "admin-u1")).thenReturn(
                new EpistemeActions.ReconcileResult(Map.of("register", "a1"), List.of("save-qa"), List.of("register")));
        when(governance.reconcile("installed", newlyAdded)).thenReturn(
                new EpistemeGovernance.ReconcileResult(2, 0, List.of()));
        when(workflow.reconcile("installed", "admin-u1", Set.of())).thenReturn(
                new EpistemeWorkflow.ReconcileResult("wf-1", true, List.of()));

        var reconciler = new EpistemeStartupReconciler(
                domains, roles, roleUsers, schema, actions, governance, workflow, jdbc, tx);
        reconciler.reconcileAllDomains();

        // First deployment prepares resources, administrator grants, and an empty space.
        verify(schema).install("uninstalled");
        verify(governance).initializeAdministrators("uninstalled");
        verify(schema).initializeDefaultSpace("uninstalled", "admin-u1");
        verify(actions).reconcile("uninstalled", "admin-u1");
        verify(workflow).reconcile("uninstalled", "admin-u1", Set.of());

        verify(schema).install("installed");
        verify(actions).reconcile("installed", "admin-u1");
        verify(governance).reconcile("installed", newlyAdded);
        verify(workflow).reconcile("installed", "admin-u1", Set.of());
    }

    @Test
    void skipsAlreadyAlignedInstalledDomainWithZeroSchemaInstallCalls() {
        var domains = mock(SysDomainDao.class);
        var roles = mock(SysRoleDao.class);
        var roleUsers = mock(SysRoleUserRltDao.class);
        var schema = mock(EpistemeSchema.class);
        var actions = mock(EpistemeActions.class);
        var governance = mock(EpistemeGovernance.class);
        var workflow = mock(EpistemeWorkflow.class);
        var jdbc = mock(JdbcTemplate.class);
        var tx = immediateTransactions();

        when(domains.queryList(any())).thenReturn(List.of(domain("aligned")));
        when(schema.isInstalled("aligned")).thenReturn(true);
        when(schema.inspectDrift("aligned")).thenReturn(new EpistemeSchema.Drift(
                false, List.of(), Map.of(), false, false));
        when(actions.reconcile("aligned", "system")).thenReturn(
                new EpistemeActions.ReconcileResult(Map.of("register", "a1"), List.of(), List.of()));
        when(governance.reconcile("aligned", Map.of())).thenReturn(
                new EpistemeGovernance.ReconcileResult(0, 0, List.of()));
        when(workflow.reconcile("aligned", "system", Set.of())).thenReturn(
                new EpistemeWorkflow.ReconcileResult("wf-1", false, List.of()));
        when(roles.queryList(any())).thenReturn(List.of());

        var reconciler = new EpistemeStartupReconciler(
                domains, roles, roleUsers, schema, actions, governance, workflow, jdbc, tx);
        reconciler.reconcileAllDomains();

        verify(schema, never()).install(anyString());
        verify(governance, never()).initializeAdministrators(anyString());
        verify(schema, never()).initializeDefaultSpace(anyString(), anyString());
        verify(actions).reconcile("aligned", "system");
        verify(governance).reconcile("aligned", Map.of());
        verify(workflow).reconcile("aligned", "system", Set.of());
    }

    @Test
    void isolatesSingleDomainFailureAndContinuesReconcilingOtherDomains() {
        var domains = mock(SysDomainDao.class);
        var roles = mock(SysRoleDao.class);
        var roleUsers = mock(SysRoleUserRltDao.class);
        var schema = mock(EpistemeSchema.class);
        var actions = mock(EpistemeActions.class);
        var governance = mock(EpistemeGovernance.class);
        var workflow = mock(EpistemeWorkflow.class);
        var jdbc = mock(JdbcTemplate.class);
        var tx = immediateTransactions();

        when(domains.queryList(any())).thenReturn(List.of(domain("broken"), domain("healthy")));
        when(schema.isInstalled("broken")).thenReturn(true);
        when(schema.isInstalled("healthy")).thenReturn(true);
        when(schema.inspectDrift("broken")).thenThrow(new RuntimeException("simulated db error"));
        when(schema.inspectDrift("healthy")).thenReturn(new EpistemeSchema.Drift(
                false, List.of(), Map.of(), false, false));
        when(roles.queryList(any())).thenReturn(List.of());
        when(actions.reconcile("healthy", "system")).thenReturn(
                new EpistemeActions.ReconcileResult(Map.of(), List.of(), List.of()));
        when(governance.reconcile("healthy", Map.of())).thenReturn(
                new EpistemeGovernance.ReconcileResult(0, 0, List.of()));
        when(workflow.reconcile("healthy", "system", Set.of())).thenReturn(
                new EpistemeWorkflow.ReconcileResult("wf-2", false, List.of()));

        var reconciler = new EpistemeStartupReconciler(
                domains, roles, roleUsers, schema, actions, governance, workflow, jdbc, tx);
        assertDoesNotThrow(reconciler::reconcileAllDomains);

        verify(schema).inspectDrift("healthy");
        verify(actions).reconcile("healthy", "system");
        verify(governance).reconcile("healthy", Map.of());
        verify(workflow).reconcile("healthy", "system", Set.of());
    }

    @Test
    void actionsReconcileUpdatesStaleFrozenWriteClassesAndIsZeroWriteWhenAligned() {
        var jdbc = mock(JdbcTemplate.class);
        var txManager = mock(PlatformTransactionManager.class);
        var actionDao = mock(ActionDao.class);
        var functionDao = mock(FunctionDao.class);
        var ontology = mock(AdminService.class);
        var authority = mock(EpistemeAuthority.class);
        var reads = mock(EpistemeReadService.class);
        var extraction = mock(EpistemeExtraction.class);

        var storedActions = new HashMap<String, Action>();
        var storedFunctions = new HashMap<String, Function>();
        when(actionDao.queryById(anyString())).thenAnswer(call -> {
            Action a = storedActions.get(call.getArgument(0));
            return a == null ? null : new Object[] { a, a.getFunction().getId() };
        });
        when(functionDao.queryById(anyString())).thenAnswer(call -> storedFunctions.get(call.getArgument(0)));
        when(actionDao.saveDraft(any(), anyString())).thenAnswer(call -> {
            Action a = call.getArgument(0);
            storedActions.put(a.getId(), a);
            storedFunctions.put(a.getFunction().getId(), a.getFunction());
            return a;
        });

        var actions = new EpistemeActions(jdbc, txManager, actionDao, functionDao, ontology, authority, reads, extraction);
        String domain = "d-actions";

        // First reconcile installs all actions.
        var first = actions.reconcile(domain, "admin-1");
        assertEquals(EpistemeActions.OPERATIONS.size(), first.created().size());
        assertTrue(first.updated().isEmpty());

        // Second reconcile with everything aligned performs zero saves.
        clearInvocations(actionDao);
        var second = actions.reconcile(domain, "admin-1");
        assertFalse(second.changed());
        verify(actionDao, never()).saveDraft(any(), anyString());

        // With default EpistemeKnowledgeOperations wired, enabledOperations() and reconcile() share the exact enabled list.
        var defaultKnowledgeOps = new EpistemeKnowledgeOperations(null, null);
        var limitedActions = new EpistemeActions(jdbc, txManager, actionDao, functionDao, ontology, authority, reads, extraction);
        limitedActions.setKnowledgeOperations(defaultKnowledgeOps);
        storedActions.clear();
        storedFunctions.clear();
        var limitedResult = limitedActions.reconcile("d-limited", "admin-1");
        List<String> expectedEnabled = EpistemeActions.OPERATIONS.stream().filter(defaultKnowledgeOps::available).toList();
        assertEquals(expectedEnabled, limitedActions.enabledOperations());
        assertEquals(limitedActions.enabledOperations(), limitedResult.created());
        assertEquals(Set.copyOf(limitedActions.enabledOperations()), limitedResult.ids().keySet());

        // Restore full-domain fixture for stale frozenWriteClasses check.
        storedActions.clear();
        storedFunctions.clear();
        actions.reconcile(domain, "admin-1");

        // Simulate an older version: stale frozenWriteClasses on "register" and missing "save-qa".
        storedActions.get(EpistemeActions.actionId(domain, "register"))
                .getFunction().setFrozenWriteClasses(new ArrayList<>(List.of("episteme_space", "episteme_document")));
        storedActions.remove(EpistemeActions.actionId(domain, "save-qa"));

        clearInvocations(actionDao);
        var third = actions.reconcile(domain, "admin-1");
        assertEquals(List.of("save-qa"), third.created());
        assertEquals(List.of("register"), third.updated());
        verify(actionDao, times(2)).saveDraft(any(), eq("zh-CN"));
        assertEquals(
                EpistemeSchema.TABLES.keySet(),
                Set.copyOf(storedActions.get(EpistemeActions.actionId(domain, "register"))
                        .getFunction().getFrozenWriteClasses()));
    }

    @Test
    void runsAfterDataEngineMigrationRunnerInSpringOrder() {
        int migrationOrder = OrderUtils.getOrder(DataEngineMigrationRunner.class, Ordered.LOWEST_PRECEDENCE);
        int presetAgentOrder = OrderUtils.getOrder(PresetAgentStartupReconciler.class, Ordered.LOWEST_PRECEDENCE);
        int builtinsOrder = OrderUtils.getOrder(ApplicationCatalogUpgrade.Builtins.class, Ordered.LOWEST_PRECEDENCE);
        int reconcilerOrder = OrderUtils.getOrder(EpistemeStartupReconciler.class, Ordered.LOWEST_PRECEDENCE);
        assertTrue(
                migrationOrder < presetAgentOrder && presetAgentOrder < builtinsOrder && builtinsOrder < reconcilerOrder,
                "Expected startup order DataEngineMigrationRunner (" + migrationOrder
                        + ") < PresetAgentStartupReconciler (" + presetAgentOrder
                        + ") < ApplicationCatalogUpgrade.Builtins (" + builtinsOrder
                        + ") < EpistemeStartupReconciler (" + reconcilerOrder + ")");

        var migrationRunner = new DataEngineMigrationRunner();
        var presetAgentRunner = new PresetAgentStartupReconciler(mock(PresetAgentInitializer.class));
        var builtinsRunner = new ApplicationCatalogUpgrade.Builtins(mock(ApplicationCatalog.class));
        var reconciler = new EpistemeStartupReconciler(
                mock(SysDomainDao.class),
                mock(SysRoleDao.class),
                mock(SysRoleUserRltDao.class),
                mock(EpistemeSchema.class),
                mock(EpistemeActions.class),
                mock(EpistemeGovernance.class),
                mock(EpistemeWorkflow.class),
                mock(JdbcTemplate.class),
                immediateTransactions());
        List<ApplicationRunner> runners = new ArrayList<>(List.of(reconciler, builtinsRunner, presetAgentRunner, migrationRunner));
        AnnotationAwareOrderComparator.sort(runners);
        assertSame(migrationRunner, runners.get(0));
        assertSame(presetAgentRunner, runners.get(1));
        assertSame(builtinsRunner, runners.get(2));
        assertSame(reconciler, runners.get(3));
    }
}
