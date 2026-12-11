package io.ontomato.dataengine.upgrade;

import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.migration.DataEngineMigration;
import io.ontomato.dataengine.productstorage.GovernedEntryDependencies;
import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.ObjectSave;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.authorization.SavePermissionReconfiguration;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/** One-time conversion from the authorization model released in rc.17. */
@Component
@RequiredArgsConstructor
@Slf4j
public class P9AuthorizationModelMigration implements DataEngineMigration {
    // The complete operation catalog at the rc.17 cut (23140942). Later registrations cannot acquire a grant here.
    private static final String RC17_OPERATIONS = """
            applications CHANGE applications.connected.create
            audit-logs READ records.audit.read
            authorization CHANGE authorization.policies.change
            authorization READ authorization.policies.read
            business-knowledge CHANGE business-knowledge.change
            business-knowledge READ business-knowledge.read
            diagnostics READ diagnostics.error.read
            diagnostics READ diagnostics.hello.read
            episteme CHANGE episteme.install
            feedback READ feedback.export
            feedback READ feedback.read
            knowledge-governance CHANGE knowledge-governance.knowledge.import
            knowledge-governance CHANGE knowledge-governance.window.close
            knowledge-governance CHANGE knowledge-governance.window.open
            knowledge-governance CHANGE knowledge-governance.work-record.update
            knowledge-governance READ knowledge-governance.evidence.read
            knowledge-governance READ knowledge-governance.history.read
            knowledge-governance READ knowledge-governance.history.search
            knowledge-governance READ knowledge-governance.input.read
            knowledge-governance READ knowledge-governance.knowledge.read
            knowledge-governance READ knowledge-governance.ontology.read
            knowledge-governance READ knowledge-governance.turn-artifacts.collect
            knowledge-governance READ knowledge-governance.work-record.read
            live-logs READ ops.logs.read
            mcp CHANGE mcp.services.change
            mcp CHANGE mcp.services.create
            mcp CHANGE mcp.services.delete
            mcp READ mcp.services.read
            member-api-keys CHANGE members.api-keys.issue-batch
            member-api-keys CHANGE members.api-keys.revoke
            members CHANGE members.add
            members CHANGE members.import
            members CHANGE members.password.reset
            members CHANGE members.permission-attributes.define
            members CHANGE members.permission-attributes.import
            members CHANGE members.remove
            members CHANGE members.save
            members READ members.accounts.lookup
            members READ members.api-keys.inspect
            members READ members.effective-permissions.read
            members READ members.permission-attributes.read
            members READ members.read
            object-details CHANGE object-details.mapping.change
            ontology-model CHANGE ontology-model.change
            ontology-model READ ontology-model.read
            ops CHANGE ops.autotest.case-sets.change
            ops CHANGE ops.autotest.case-sets.create
            ops CHANGE ops.autotest.case-sets.delete
            ops CHANGE ops.autotest.case-sets.import
            ops CHANGE ops.autotest.runs.delete
            ops CHANGE ops.autotest.runs.retention.change
            ops CHANGE ops.autotest.runs.start
            ops CHANGE ops.autotest.runs.stop
            ops CHANGE ops.dsl.execute
            ops CHANGE ops.inspection.start
            ops CHANGE ops.log-sources.change
            ops CHANGE ops.log-sources.probe
            ops CHANGE ops.turn-evidence.build
            ops CHANGE ops.turn-evidence.delete
            ops CHANGE ops.turn-evidence.refresh
            ops CHANGE ops.turn-evidence.retention.change
            ops READ ops.autotest.case-sets.read
            ops READ ops.autotest.runs.read
            ops READ ops.dsl.read
            ops READ ops.evidence.logs.read
            ops READ ops.evidence.read
            ops READ ops.evidence.runtime.read
            ops READ ops.inspection.read
            ops READ ops.knowledge.read
            ops READ ops.log-sources.read
            ops READ ops.turn-evidence.read
            organization CHANGE organization.grants.delete
            organization CHANGE organization.grants.save
            organization CHANGE organization.memberships.add
            organization CHANGE organization.memberships.lock
            organization CHANGE organization.memberships.remove
            organization CHANGE organization.memberships.replace
            organization CHANGE organization.positions.delete
            organization CHANGE organization.positions.save
            organization CHANGE organization.units.delete
            organization CHANGE organization.units.save
            organization READ organization.read
            platform CHANGE platform.assets.synchronize
            production-environment CHANGE production-environment.change
            production-environment READ production-environment.read
            programs READ programs.execute
            published-mcp READ mcp.published.read
            roles CHANGE roles.delete
            roles CHANGE roles.members.replace
            roles CHANGE roles.save
            roles READ roles.members.read
            roles READ roles.read
            settings CHANGE settings.agent-models.change
            settings CHANGE settings.connections.change
            settings CHANGE settings.connections.probe-sandbox
            settings CHANGE settings.connections.test
            settings CHANGE settings.general.change
            settings CHANGE settings.models.change
            settings CHANGE settings.models.discover
            settings CHANGE settings.models.test
            settings CHANGE settings.vectors.change
            settings READ settings.agent-models.read
            settings READ settings.connections.read
            settings READ settings.general.read
            settings READ settings.models.read
            settings READ settings.vectors.read
            skills CHANGE skills.library.change
            skills READ skills.library.read
            system-monitoring READ records.monitoring.config.read
            system-monitoring READ records.monitoring.logs.read
            system-monitoring READ records.monitoring.read
            test-environment CHANGE test-environment.change
            test-environment READ test-environment.read
            trigger CHANGE trigger.lifecycle.change
            workflow CHANGE workflow.lifecycle.change
            workflow READ workflow.grants.read
            """;

    private final JdbcTemplate jdbc;
    private final JdbcAuthorizationStore store;
    private final PostSvc policies;
    private final SysRolePostRltDao links;
    private final DomainMemberPolicy members;
    private final ApplicationEntryPolicies entries;
    private final GovernedEntryDependencies dependencies;
    private final SavePermissionReconfiguration reconfiguration;

    private record PolicyKey(String domain, String policy) {}

    @Override
    public String id() {
        return "20261212-p9-authorization-model";
    }

    @Override
    public void run() {
        AuthorizationSchemaUpgrade.ensureManagementPolicyOperationTable(jdbc);
        if (!jdbc.queryForObject("SELECT to_regclass('management_policy_group') IS NOT NULL", Boolean.class)) return;
        expandGroupGrants();
        var report = new java.util.ArrayList<SavePermissionReconfiguration.Item>(grantEntryDependencies());
        convertCreationGrants();
        report.addAll(reconfiguration.read());
        log.info("需要重新配置的组 (role × object kind): {}", report);
    }

    private void expandGroupGrants() {
        jdbc.execute("TRUNCATE TABLE management_policy_operation");
        jdbc.update("""
                INSERT INTO management_policy_operation (domain_id, policy_id, operation_id)
                SELECT DISTINCT g.domain_id, g.policy_id, frozen.operation_id
                FROM management_policy_group g
                JOIN (
                    SELECT split_part(line, ' ', 1) AS group_id, split_part(line, ' ', 2) AS access,
                           split_part(line, ' ', 3) AS operation_id
                    FROM regexp_split_to_table(trim(?), E'\\n') AS line
                ) frozen ON frozen.group_id = g.group_id AND (g.access = 'CHANGE' OR frozen.access = 'READ')
                WHERE frozen.operation_id <> 'platform.assets.synchronize'
                """, RC17_OPERATIONS);
        jdbc.execute("DROP TABLE management_policy_group");
    }

    private List<SavePermissionReconfiguration.MissingTarget> grantEntryDependencies() {
        var missing = new java.util.ArrayList<SavePermissionReconfiguration.MissingTarget>();
        var grants = new LinkedHashMap<PolicyKey, Set<String>>();
        jdbc.query("""
                SELECT domain_id, policy_id, target_key FROM object_policy_grant
                WHERE target_kind = 'ENTRY' AND verb = 'ENTER'
                ORDER BY domain_id, policy_id, target_key
                """, rs -> {
            var key = new PolicyKey(rs.getString("domain_id"), rs.getString("policy_id"));
            grants.computeIfAbsent(key, ignored -> new LinkedHashSet<>()).add(rs.getString("target_key"));
        });
        for (var grant : grants.entrySet()) {
            var key = grant.getKey();
            var required = dependencies.readRegistered(key.domain(), grant.getValue()).stream()
                    .map(entry -> new GovernedEntryDependencies.Entry(entry.entryKey(), entry.roots(),
                            entry.dependencies().stream().filter(dependency -> dependency.missingTarget()
                                    || dependency.presetKind() != null || AuthorizationPolicies.builtinProduct(
                                            Kind.valueOf(dependency.objectType()), dependency.objectKey())).toList()))
                    .toList();
            missing.addAll(entries.grantEntryDependencies(key.domain(), key.policy(), required));
        }
        return List.copyOf(missing);
    }

    private void convertCreationGrants() {
        var domainDefaults = new LinkedHashMap<String, String>();
        var domains = jdbc.queryForList("SELECT id FROM sys_domain ORDER BY id", String.class);
        for (String domain : domains) {
            var member = members.require(domain);
            var managementPolicy = DomainMemberPolicy.createManagementPolicy(domain, member.roleId(), policies, links);
            domainDefaults.put(member.policyId(), managementPolicy);
        }

        var grants = new LinkedHashMap<PolicyKey, Set<String>>();
        jdbc.query("""
                SELECT domain_id, policy_id, target_kind FROM object_policy_grant
                WHERE verb = 'CREATE' ORDER BY domain_id, policy_id, target_kind
                """, rs -> {
            var key = new PolicyKey(rs.getString("domain_id"), rs.getString("policy_id"));
            var kind = Kind.valueOf(rs.getString("target_kind"));
            grants.computeIfAbsent(key, ignored -> new LinkedHashSet<>()).add(ObjectSave.request(kind).operationId());
        });
        for (var grant : grants.entrySet()) {
            var key = grant.getKey();
            String policy = domainDefaults.get(key.policy());
            if (policy == null) {
                var roles = jdbc.queryForList("""
                        SELECT DISTINCT r.id FROM sys_role_post_rlt rp
                        JOIN sys_role r ON r.id = rp.role_id
                        WHERE r.domain_id = ? AND rp.post_id = ? AND rp.post_type = ?
                          AND r.role_type IS DISTINCT FROM 1
                        ORDER BY r.id
                        """, String.class, key.domain(), key.policy(), PolicyTypes.OBJECT);
                if (roles.isEmpty()) continue;
                policy = derivePolicy(key, roles);
            }
            for (String operation : grant.getValue()) {
                store.grantManagementOperation(key.domain(), policy, operation);
            }
        }
        jdbc.update("DELETE FROM object_policy_grant WHERE verb = 'CREATE'");
    }

    private String derivePolicy(PolicyKey source, List<String> roles) {
        String name = jdbc.queryForObject("SELECT post_name FROM sys_post WHERE domain_id = ? AND id = ?",
                String.class, source.domain(), source.policy());
        var policy = new SysPost();
        policy.setDomainId(source.domain());
        policy.setPostName(name + " (save operations)");
        policy.setFullData(0);
        policy.setPostType(PolicyTypes.MANAGEMENT);
        policy.setParentId(SystemUtils.ROOT_PARENT_ID);
        String id = policies.createPresetPolicy(policy);
        for (String role : roles) {
            links.insert(SysRolePostRlt.builder().roleId(role).postId(id).postType(PolicyTypes.MANAGEMENT).build());
        }
        return id;
    }
}
