package io.ontomato.dataengine.episteme;

import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.dao.sys.CSysDomain;
import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.dao.sys.CSysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.SysDomain;
import io.ontomato.dataengine.dao.sys.SysDomainDao;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.SysRoleUserRltDao;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Objects;
import java.util.Set;
import lombok.extern.slf4j.Slf4j;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Reconciles Episteme per-domain schemas, ontology models, native Actions, existing operator/read
 * policies, and workflows on every startup, installing the built-in application for new domains.
 *
 * <p>Runs after one-shot {@link io.ontomato.dataengine.migration.DataEngineMigrationRunner}, serializes
 * multi-replica startups with a PostgreSQL transaction advisory lock, performs zero
 * writes on already-aligned domains, and isolates single-domain
 * failures so one broken domain never blocks other domains or application startup.</p>
 */
@Slf4j
@Component
@Order(Ordered.LOWEST_PRECEDENCE)
public class EpistemeStartupReconciler implements ApplicationRunner {

    static final long LOCK_KEY = 0x6570697374656d65L;

    private final SysDomainDao domains;
    private final SysRoleDao roles;
    private final SysRoleUserRltDao roleUsers;
    private final EpistemeSchema schema;
    private final EpistemeActions actions;
    private final EpistemeGovernance governance;
    private final EpistemeWorkflow workflow;
    private final JdbcTemplate jdbc;
    private final TransactionTemplate transactions;

    public EpistemeStartupReconciler(
            SysDomainDao domains,
            SysRoleDao roles,
            SysRoleUserRltDao roleUsers,
            EpistemeSchema schema,
            EpistemeActions actions,
            EpistemeGovernance governance,
            EpistemeWorkflow workflow,
            JdbcTemplate jdbc,
            TransactionTemplate transactions) {
        this.domains = domains;
        this.roles = roles;
        this.roleUsers = roleUsers;
        this.schema = schema;
        this.actions = actions;
        this.governance = governance;
        this.workflow = workflow;
        this.jdbc = jdbc;
        this.transactions = transactions;
    }

    @Override
    public void run(ApplicationArguments args) {
        reconcileAllDomains();
    }

    /** Reconciles every active domain in {@code sys_domain} with per-domain fault isolation. */
    public void reconcileAllDomains() {
        List<String> domainIds;
        try {
            domainIds = domains.queryList(new CSysDomain()).stream()
                    .map(SysDomain::getId)
                    .filter(Objects::nonNull)
                    .toList();
        } catch (Exception error) {
            log.error("Episteme startup reconciliation failed to enumerate domains", error);
            return;
        }
        for (String domainId : domainIds) {
            try {
                initializeDomain(domainId);
            } catch (Exception error) {
                log.error("Episteme startup reconciliation failed for domain {}", domainId, error);
            }
        }
    }

    /** Also called after a new domain's configuration, model, and administrator have been created. */
    public void initializeDomain(String domainId) {
        transactions.executeWithoutResult(status -> {
            jdbc.execute("SELECT pg_advisory_xact_lock(" + LOCK_KEY + ")");
            if (!schema.isInstalled(domainId)) {
                schema.install(domainId);
                governance.initializeAdministrators(domainId);
                schema.initializeDefaultSpace(domainId, resolveActorUserId(domainId));
            }
            reconcileInstalledDomain(domainId);
        });
    }

    void reconcileInstalledDomain(String domainId) {
        EpistemeSchema.Drift drift = schema.inspectDrift(domainId);
        if (drift.needsInstall()) {
            schema.install(domainId);
        }

        String actorUserId = resolveActorUserId(domainId);
        if (drift.missingTables().contains("episteme_space")) {
            schema.initializeDefaultSpace(domainId, actorUserId);
        }
        EpistemeActions.ReconcileResult actionResult = actions.reconcile(domainId, actorUserId);
        EpistemeGovernance.ReconcileResult governanceResult =
                governance.reconcile(domainId, drift.newlyAddedColumnsByTable());

        Set<String> availableApprovalOps = new LinkedHashSet<>();
        for (String operation : EpistemeWorkflow.APPROVAL_OPERATIONS) {
            if (actionResult.ids().containsKey(operation)) {
                availableApprovalOps.add(operation);
            }
        }
        EpistemeWorkflow.ReconcileResult workflowResult =
                workflow.reconcile(domainId, actorUserId, availableApprovalOps);

        boolean anyChanged = drift.needsInstall()
                || actionResult.changed()
                || governanceResult.changed()
                || workflowResult.changed();
        if (!anyChanged) {
            log.info("Episteme startup reconciliation skipped domain {}: already up to date (zero writes)", domainId);
            return;
        }
        log.info(
                "Episteme startup reconciliation updated domain {}: schemaUpdated={} (missingTables={}, addedColumns={}, jsonRuleDrift={}, storageDrift={}), actionsCreated={}, actionsUpdated={}, operatorGrantsAdded={}, readPoliciesUpdated={}, ingestionWorkflowUpdated={}, approvalWorkflowsCreated={}",
                domainId,
                drift.needsInstall(),
                drift.missingTables(),
                drift.newlyAddedColumnsByTable(),
                drift.jsonRuleDrift(),
                drift.storageDrift(),
                actionResult.created(),
                actionResult.updated(),
                governanceResult.addedOperatorGrants(),
                governanceResult.readPolicyChanges().size(),
                workflowResult.ingestionUpdated(),
                workflowResult.approvalsCreated());
    }

    private String resolveActorUserId(String domainId) {
        Action existingRegister = actions.findAction(EpistemeActions.actionId(domainId, "register"));
        if (existingRegister != null && existingRegister.getCreatedBy() != null && !existingRegister.getCreatedBy().isBlank()) {
            return existingRegister.getCreatedBy();
        }
        List<String> adminRoleIds = roles.queryList(CSysRole.builder().domainIdEqual(domainId).build()).stream()
                .filter(role -> Integer.valueOf(1).equals(role.getRoleType()) && role.getId() != null)
                .map(SysRole::getId)
                .toList();
        for (String roleId : adminRoleIds) {
            List<SysRoleUserRlt> members = roleUsers.queryList(CSysRoleUserRlt.builder().roleIdEqual(roleId).build());
            for (SysRoleUserRlt member : members) {
                if (member.getUserId() != null && !member.getUserId().isBlank()) {
                    return member.getUserId();
                }
            }
        }
        return "system";
    }
}
