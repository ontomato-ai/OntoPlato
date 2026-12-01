package io.ontomato.dataengine.service.sys;

import com.alibaba.fastjson2.JSON;
import io.ontomato.dataengine.migration.OfflineDataEngineMigration;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.support.TransactionTemplate;

/** The enterprise role owner's release-time merge of duplicate 4.1.9 domain administrators. */
public final class LegacyAdministratorRoleMerge {
    private static final List<Relation> RELATIONS = List.of(
            new Relation("sys_role_user_rlt", List.of("user_id")),
            new Relation("sys_role_post_rlt", List.of("post_id")),
            new Relation("sys_org_role_grant", List.of("domain_id", "grant_type", "source_id")));

    private final JdbcTemplate jdbc;
    private final TransactionTemplate transactions;

    public LegacyAdministratorRoleMerge(JdbcTemplate jdbc, TransactionTemplate transactions) {
        this.jdbc = jdbc;
        this.transactions = transactions;
    }

    public static void main(String[] args) throws Exception {
        if (args.length != 2) {
            throw new IllegalArgumentException("Expected <application-class> <report.json>");
        }
        Result result;
        try (var context = OfflineDataEngineMigration.offlineContext(args[0]);
             var report = Files.newBufferedWriter(Path.of(args[1]), StandardOpenOption.CREATE_NEW, StandardOpenOption.WRITE)) {
            context.refresh();
            result = new LegacyAdministratorRoleMerge(context.getBean(JdbcTemplate.class),
                    context.getBean(TransactionTemplate.class)).run();
            report.write(JSON.toJSONString(result));
            report.newLine();
        }
        System.exit(result.blocked() ? 2 : 0);
    }

    public Result run() {
        List<String> domains = jdbc.queryForList("""
                SELECT r.domain_id FROM sys_role r JOIN sys_domain d ON d.id = r.domain_id
                 WHERE r.role_type = 1
                 GROUP BY r.domain_id HAVING COUNT(*) > 1
                 ORDER BY r.domain_id
                """, String.class);
        var merged = new ArrayList<DomainResult>();
        for (String domain : domains) {
            DomainResult result = transactions.execute(status -> merge(domain));
            merged.add(result);
            if (!result.policyConflicts().isEmpty()) break;
        }
        return new Result(merged, duplicateNames(),
                merged.stream().anyMatch(domain -> !domain.policyConflicts().isEmpty()));
    }

    private DomainResult merge(String domain) {
        var admins = jdbc.queryForList("""
                SELECT id FROM sys_role WHERE domain_id = ? AND role_type = 1
                 ORDER BY create_time NULLS LAST, id COLLATE "C"
                """, String.class, domain);
        String kept = admins.getFirst();
        var removed = admins.subList(1, admins.size());
        var conflicts = policyConflicts(domain);
        if (!conflicts.isEmpty()) {
            return new DomainResult(domain, kept, List.of(), Map.of(), conflicts);
        }

        var counts = new LinkedHashMap<String, LinkCounts>();
        for (Relation relation : RELATIONS) {
            counts.put(relation.table(), mergeLinks(relation, kept, removed));
        }
        for (String old : removed) {
            for (Relation relation : RELATIONS) {
                long remaining = jdbc.queryForObject(
                        "SELECT COUNT(*) FROM " + relation.table() + " WHERE role_id = ?", Long.class, old);
                if (remaining != 0) {
                    throw new IllegalStateException("References remain in " + relation.table() + " for role " + old);
                }
            }
            int deleted = jdbc.update("DELETE FROM sys_role WHERE id = ? AND domain_id = ? AND role_type = 1", old, domain);
            if (deleted != 1) throw new IllegalStateException("Expected one redundant administrator role " + old);
        }
        return new DomainResult(domain, kept, List.copyOf(removed), counts, List.of());
    }

    private List<PolicyConflict> policyConflicts(String domain) {
        return jdbc.query("""
                SELECT rp.id, rp.role_id, rp.post_id, rp.post_type, p.post_type AS expected_type
                  FROM sys_role_post_rlt rp
                  JOIN sys_role r ON r.id = rp.role_id
                  LEFT JOIN sys_post p ON p.id = rp.post_id AND p.domain_id = r.domain_id
                 WHERE r.domain_id = ? AND r.role_type = 1
                   AND (p.id IS NULL OR p.post_type IS DISTINCT FROM rp.post_type)
                 ORDER BY rp.id
                """, (rs, index) -> new PolicyConflict(rs.getString("id"), rs.getString("role_id"),
                rs.getString("post_id"), rs.getObject("post_type", Integer.class),
                rs.getObject("expected_type", Integer.class)), domain);
    }

    private LinkCounts mergeLinks(Relation relation, String kept, List<String> removed) {
        String query = "SELECT id, " + String.join(", ", relation.keyColumns()) + " FROM " + relation.table()
                + " WHERE role_id = ? ORDER BY id COLLATE \"C\"";
        var keys = new HashSet<List<Object>>();
        for (var row : jdbc.queryForList(query, kept)) {
            keys.add(relation.keyColumns().stream().map(row::get).toList());
        }
        var moves = new ArrayList<Object[]>();
        var duplicates = new ArrayList<Object[]>();
        for (String old : removed) {
            for (var row : jdbc.queryForList(query, old)) {
                var key = relation.keyColumns().stream().map(row::get).toList();
                if (keys.add(key)) {
                    moves.add(new Object[]{kept, row.get("id"), old});
                } else {
                    duplicates.add(new Object[]{row.get("id"), old});
                }
            }
        }
        jdbc.batchUpdate("UPDATE " + relation.table() + " SET role_id = ? WHERE id = ? AND role_id = ?", moves);
        jdbc.batchUpdate("DELETE FROM " + relation.table() + " WHERE id = ? AND role_id = ?", duplicates);
        return new LinkCounts(moves.size(), duplicates.size());
    }

    private List<DuplicateName> duplicateNames() {
        var byName = new LinkedHashMap<RoleName, List<String>>();
        jdbc.query("""
                SELECT r.id, r.domain_id, r.role_name FROM sys_role r JOIN sys_domain d ON d.id = r.domain_id
                 WHERE r.role_name IS NOT NULL ORDER BY r.domain_id, r.role_name, r.id
                """, rs -> {
            var name = new RoleName(rs.getString("domain_id"), rs.getString("role_name"));
            byName.computeIfAbsent(name, key -> new ArrayList<>()).add(rs.getString("id"));
        });
        return byName.entrySet().stream().filter(entry -> entry.getValue().size() > 1)
                .map(entry -> new DuplicateName(entry.getKey().domain(), entry.getKey().name(), entry.getValue()))
                .toList();
    }

    private record Relation(String table, List<String> keyColumns) {}
    private record RoleName(String domain, String name) {}
    public record LinkCounts(int moved, int duplicates) {}
    public record PolicyConflict(String linkId, String roleId, String policyId, Integer storedType, Integer expectedType) {}
    public record DuplicateName(String domain, String name, List<String> ids) {}
    public record DomainResult(String domain, String kept, List<String> removed, Map<String, LinkCounts> links,
                               List<PolicyConflict> policyConflicts) {}
    public record Result(List<DomainResult> domains, List<DuplicateName> duplicateNames, boolean blocked) {}
}
