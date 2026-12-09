package io.ontomato.dataengine.service.impl;

import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.dao.VectorResourceNaming;
import io.ontomato.dataengine.dao.sys.SysDomain;
import io.ontomato.dataengine.service.PlatformEvents;
import io.ontomato.dataengine.service.sys.impl.DomainDataTable;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Executes domain sealing and full cascade deletion against PostgreSQL using {@link DomainDataTable}
 * as the single source of truth.
 */
@Component
public class JdbcDomainDataCleaner implements DomainDataCleaner {
    private final JdbcTemplate jdbc;
    private final TransactionTemplate transactions;
    private final PlatformEvents platformEvents;
    private final DomainDeletionCleanupRecovery cleanupRecovery;
    private final VectorResourceDao vectorResourceDao;

    @Autowired
    public JdbcDomainDataCleaner(
            JdbcTemplate jdbc,
            TransactionTemplate transactions,
            PlatformEvents platformEvents,
            DomainDeletionCleanupRecovery cleanupRecovery,
            @Autowired(required = false) VectorResourceDao vectorResourceDao) {
        this.jdbc = jdbc;
        this.transactions = transactions;
        this.platformEvents = platformEvents;
        this.cleanupRecovery = cleanupRecovery;
        this.vectorResourceDao = vectorResourceDao;
    }

    @Override
    public SysDomain sealDomain(String domainId) {
        return transactions.execute(status -> {
            List<SysDomain> locked = jdbc.query(
                    "SELECT id, name, description FROM sys_domain WHERE id = ? FOR UPDATE",
                    (rs, rowNum) -> new SysDomain(
                            rs.getString("id"),
                            rs.getString("name"),
                            rs.getString("description")),
                    domainId);
            if (locked.isEmpty()) return null;
            Set<String> present = existingTables();
            if (present.contains("sys_domain_membership")) {
                jdbc.update("DELETE FROM sys_domain_membership WHERE domain_id = ?", domainId);
            }
            if (present.contains("sys_api_key")) {
                jdbc.update("DELETE FROM sys_api_key WHERE domain_id = ?", domainId);
            }
            if (present.contains("trigger_def")) {
                jdbc.update("UPDATE trigger_def SET enabled = false, pause_code = NULL, pause_message = NULL, next_run_at = NULL WHERE domain_id = ?", domainId);
            }
            if (present.contains("platform_task")) {
                jdbc.update("UPDATE platform_task SET enabled = false, pause_code = NULL, pause_message = NULL, next_run_at = NULL WHERE domain_id = ?", domainId);
            }
            if (present.contains("platform_task_credential")) {
                jdbc.update("DELETE FROM platform_task_credential WHERE domain_id = ?", domainId);
            }
            if (present.contains("query_runtime_grants")) {
                jdbc.update("UPDATE query_runtime_grants SET revoked = true WHERE domain_id = ? AND NOT revoked", domainId);
            }
            if (present.contains("ontology_governance_windows") && present.contains("ontology_governance_records")) {
                jdbc.update("""
                        UPDATE ontology_governance_windows w SET closed = true
                        FROM ontology_governance_records r
                        WHERE w.record_id = r.id AND r.domain_id = ? AND NOT w.closed
                        """, domainId);
            }
            if (present.contains("ontology_agent_runs") && present.contains("ontology_agent_sessions")) {
                jdbc.update("""
                        UPDATE ontology_agent_runs r SET open = false
                        FROM ontology_agent_sessions s
                        WHERE r.session_id = s.id AND s.domain_id = ? AND r.open
                        """, domainId);
            }
            if (present.contains("ontology_retrieval_callers")) {
                jdbc.update("UPDATE ontology_retrieval_callers SET closed = true WHERE domain_id = ? AND NOT closed", domainId);
            }
            return locked.getFirst();
        });
    }

    @Override
    public void deleteDomainAtomically(String domainId, String domainName, String actorId, String actorLoginCode) {
        transactions.executeWithoutResult(status -> {
            // Re-lock sys_domain so concurrent updates/deletes serialize cleanly.
            jdbc.queryForList("SELECT id FROM sys_domain WHERE id = ? FOR UPDATE", String.class, domainId);
            Set<String> present = existingTables();
            for (DomainDataTable table : DomainDataTable.DOMAIN_DELETE_ORDER) {
                if (!present.contains(table.key())) continue;
                jdbc.update(table.domainDeleteSql(), domainId);
            }
            if (vectorResourceDao != null) {
                vectorResourceDao.dropDomainTables(domainId);
            } else {
                dropDynamicVectorTables(domainId);
            }
            jdbc.update("DELETE FROM sys_domain WHERE id = ?", domainId);
            platformEvents.lockStream();
            platformEvents.appendDomainDeleted(domainId, domainName, actorId, actorLoginCode);
            if (cleanupRecovery != null) {
                cleanupRecovery.recordPending(domainId);
            }
        });
    }

    private void dropDynamicVectorTables(String domainId) {
        for (String tableName : VectorResourceNaming.listDomainTables(jdbc, domainId)) {
            jdbc.execute("DROP TABLE IF EXISTS " + VectorResourceNaming.quotedTable(tableName));
        }
    }

    private Set<String> existingTables() {
        List<String> names = jdbc.queryForList(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()",
                String.class);
        Set<String> set = new HashSet<>(names.size());
        for (String name : names) set.add(name.toLowerCase(Locale.ROOT));
        return set;
    }
}
