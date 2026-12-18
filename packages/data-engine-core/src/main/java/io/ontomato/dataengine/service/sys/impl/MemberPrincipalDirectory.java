package io.ontomato.dataengine.service.sys.impl;

import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import java.util.Collection;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.stream.Stream;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class MemberPrincipalDirectory {
    public record PrincipalOption(String id, String name) {}

    private final JdbcTemplate db;

    public MemberPrincipalDirectory(JdbcTemplate db) {
        this.db = db;
    }

    public Map<String, String> principalNames(String domainId, Collection<String> principalIds) {
        return principalNames(domainId, principalIds, false);
    }

    public Map<String, String> activePrincipalNames(String domainId, Collection<String> principalIds) {
        return principalNames(domainId, principalIds, true);
    }

    public java.util.Set<String> activePrincipalIds(String domainId, Collection<String> principalIds) {
        List<String> ids = principalIds.stream().filter(id -> id != null && !id.isBlank()).distinct().toList();
        if (ids.isEmpty()) return java.util.Set.of();
        String placeholders = String.join(",", Collections.nCopies(ids.size(), "?"));
        Object[] parameters = Stream.concat(Stream.of(domainId), ids.stream()).toArray();
        return java.util.Set.copyOf(db.queryForList(
            "SELECT u.id FROM sys_user u JOIN sys_domain_membership m ON m.user_id=u.id "
                + "WHERE m.domain_id=? AND u.active=1 AND u.enable=1 AND u.id IN (" + placeholders + ")",
            String.class, parameters));
    }

    private Map<String, String> principalNames(String domainId, Collection<String> principalIds, boolean activeOnly) {
        List<String> ids = principalIds.stream().filter(id -> id != null && !id.isBlank()).distinct().toList();
        if (ids.isEmpty()) return Map.of();
        String placeholders = String.join(",", Collections.nCopies(ids.size(), "?"));
        Object[] parameters = Stream.concat(Stream.of(domainId), ids.stream()).toArray();
        String activeClause = activeOnly ? " AND u.active=1 AND u.enable=1" : "";
        var rows = db.queryForList(
            "SELECT u.id, u.user_name, u.login_code FROM sys_user u JOIN sys_domain_membership m ON m.user_id=u.id "
                + "WHERE m.domain_id=?" + activeClause + " AND u.id IN (" + placeholders + ")",
            parameters);
        var result = new LinkedHashMap<String, String>();
        for (var row : rows) {
            String id = (String) row.get("id");
            String userName = (String) row.get("user_name");
            String loginCode = (String) row.get("login_code");
            String label = userName != null && !userName.isBlank() ? userName : loginCode;
            if (id != null && label != null && !label.isBlank()) result.put(id, label);
        }
        return result;
    }

    public Map<String, String> roleNames(String domainId, Collection<String> roleIds) {
        if (domainId == null || roleIds == null || roleIds.isEmpty()) return Map.of();
        List<String> ids = roleIds.stream().filter(id -> id != null && !id.isBlank()).distinct().toList();
        if (ids.isEmpty()) return Map.of();
        String placeholders = String.join(",", Collections.nCopies(ids.size(), "?"));
        Object[] args = Stream.concat(Stream.of(domainId), ids.stream()).toArray();
        var rows = db.queryForList(
            "SELECT id, role_name, role_type FROM sys_role WHERE domain_id=? AND id IN (" + placeholders + ")",
            args);
        var result = new LinkedHashMap<String, String>();
        for (var row : rows) {
            String id = (String) row.get("id");
            Integer roleType = row.get("role_type") instanceof Number n ? n.intValue() : null;
            String roleName = DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRoleType(roleType), (String) row.get("role_name"));
            if (id != null && roleName != null && !roleName.isBlank()) result.put(id, roleName);
        }
        return result;
    }

    public List<PrincipalOption> searchPrincipals(String domainId, String keyword, int limit) {
        if (domainId == null || domainId.isBlank()) return List.of();
        String term = keyword == null ? "" : keyword.strip().toLowerCase();
        String pattern = "%" + term + "%";
        var rows = term.isEmpty()
            ? db.queryForList(
                "SELECT u.id, u.user_name, u.login_code FROM sys_user u JOIN sys_domain_membership m ON m.user_id=u.id WHERE m.domain_id=? AND u.active=1 AND u.enable=1 ORDER BY u.user_name ASC, u.id ASC LIMIT ?",
                domainId, limit)
            : db.queryForList(
                "SELECT u.id, u.user_name, u.login_code FROM sys_user u JOIN sys_domain_membership m ON m.user_id=u.id WHERE m.domain_id=? AND u.active=1 AND u.enable=1 AND (LOWER(COALESCE(u.user_name,'')) LIKE ? OR LOWER(COALESCE(u.login_code,'')) LIKE ? OR LOWER(u.id) LIKE ?) ORDER BY u.user_name ASC, u.id ASC LIMIT ?",
                domainId, pattern, pattern, pattern, limit);
        return rows.stream().map(row -> {
            String id = (String) row.get("id");
            String userName = (String) row.get("user_name");
            String loginCode = (String) row.get("login_code");
            String label = userName != null && !userName.isBlank() ? userName : (loginCode != null && !loginCode.isBlank() ? loginCode : id);
            return new PrincipalOption(id, label);
        }).toList();
    }

    public List<PrincipalOption> searchRoles(String domainId, String keyword, int limit) {
        if (domainId == null || domainId.isBlank()) return List.of();
        String term = keyword == null ? "" : keyword.strip().toLowerCase();
        String pattern = "%" + term + "%";
        int reservedType = io.ontomato.dataengine.service.authorization.DomainMemberPolicy.ROLE_TYPE;
        var rows = term.isEmpty()
            ? db.queryForList(
                "SELECT id, role_name FROM sys_role WHERE domain_id=? AND COALESCE(role_type,0)<>? ORDER BY role_name ASC, id ASC LIMIT ?",
                domainId, reservedType, limit)
            : db.queryForList(
                "SELECT id, role_name FROM sys_role WHERE domain_id=? AND COALESCE(role_type,0)<>? AND (LOWER(COALESCE(role_name,'')) LIKE ? OR LOWER(id) LIKE ?) ORDER BY role_name ASC, id ASC LIMIT ?",
                domainId, reservedType, pattern, pattern, limit);
        return rows.stream().map(row -> {
            String id = (String) row.get("id");
            String roleName = (String) row.get("role_name");
            return new PrincipalOption(id, roleName != null && !roleName.isBlank() ? roleName : id);
        }).toList();
    }
}
