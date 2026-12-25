package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.DslPermissionUtil;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.SqlArrayValue;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

/** Space access is an additional boundary; it never grants ontology fields or widens a caller's data policy. */
@Service
public class EpistemeSpaceAccess {
    public static final Set<String> TYPES = Set.of("personal", "department", "enterprise", "scenario");
    private final JdbcTemplate jdbc;
    @org.springframework.beans.factory.annotation.Autowired private org.springframework.beans.factory.ObjectProvider<OpportunityArchiveVisibility> archiveVisibility;
    @org.springframework.beans.factory.annotation.Autowired private org.springframework.beans.factory.ObjectProvider<io.ontomato.dataengine.service.sys.UserPermissionSvc> userPermissions;

    public EpistemeSpaceAccess(JdbcTemplate jdbc) { this.jdbc = jdbc; }

    public static String personalSpaceId(String domain, String owner) {
        return UUID.nameUUIDFromBytes(("episteme:personal:" + domain + ":" + owner).getBytes(StandardCharsets.UTF_8)).toString();
    }

    public static boolean isDefaultPersonalSpace(String domain, JSONObject space) {
        return personalSpaceId(domain, space.getString("owner_id")).equals(space.getString("id"));
    }

    private String table(String domain, String kind) { return EpistemeSchema.table(domain, "episteme_" + kind); }

    private boolean installed(String domain) {
        return Boolean.TRUE.equals(jdbc.queryForObject("SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema=? AND table_name='episteme_space' AND column_name='scope_type')", Boolean.class, EpistemeSchema.schema(domain)));
    }

    public List<JSONObject> spaces(String domain) {
        if (!installed(domain)) return List.of();
        return jdbc.queryForList("SELECT * FROM " + table(domain, "space")).stream().map(JSONObject::from).toList();
    }

    public JSONObject space(String domain, String id) {
        var rows = jdbc.queryForList("SELECT * FROM " + table(domain, "space") + " WHERE id=?", id);
        if (rows.size() != 1) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Knowledge space unavailable");
        return JSONObject.from(rows.getFirst());
    }

    private Set<String> organizations(String domain, String user, boolean ancestors) {
        var direct = new LinkedHashSet<>(jdbc.queryForList("SELECT org_id FROM sys_org_membership WHERE domain_id=? AND user_id=?", String.class, domain, user));
        if (!ancestors || direct.isEmpty()) return direct;
        Map<String, String> parents = new HashMap<>();
        for (var row : jdbc.queryForList("SELECT id,parent_id FROM sys_org_unit WHERE domain_id=?", domain))
            parents.put(Objects.toString(row.get("id")), Objects.toString(row.get("parent_id"), ""));
        for (String id : List.copyOf(direct)) {
            String parent = parents.get(id);
            while (parent != null && !parent.isBlank() && direct.add(parent)) parent = parents.get(parent);
        }
        return direct;
    }

    public int role(String user, JSONObject space, Set<String> direct, Set<String> ancestors) {
        if (!"active".equals(space.getString("state"))) return 0;
        if (Objects.equals(user, space.getString("owner_id"))) return 3;
        String type = space.getString("scope_type");
        // Legacy spaces retain their former access only until explicit sharing is configured.
        int role = type == null || type.isBlank() ? (array(space, "access_json").isEmpty() ? 2 : 0) : "enterprise".equals(type) ? 1 : 0;
        if ("department".equals(type) && (space.getBooleanValue("include_descendants") ? ancestors : direct).contains(space.getString("organization_id"))) role = 2;
        for (Object item : array(space, "access_json")) {
            var grant = JSONObject.from(item);
            boolean matches = "user".equals(grant.getString("kind")) ? user.equals(grant.getString("id"))
                : (grant.getBooleanValue("include_descendants") ? ancestors : direct).contains(grant.getString("id"));
            if (matches) role = Math.max(role, rank(grant.getString("role")));
        }
        return role;
    }

    public int role(User user, JSONObject space) {
        return role(user.getId(), space, organizations(user.getDomainId(), user.getId(), false), organizations(user.getDomainId(), user.getId(), true));
    }

    public static int rank(String role) {
        return switch (Objects.toString(role, "")) { case "reader" -> 1; case "contributor" -> 2; case "manager" -> 3; default -> 0; };
    }

    public JSONObject require(User user, String id, int minimum) {
        var row = space(user.getDomainId(), id);
        if (role(user, row) < minimum) throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Knowledge space permission denied");
        return row;
    }

    /** Source authorization is checked separately; a scenario may only reference its selected documents. */
    public void requireEvidenceScope(User user, String scopeId, String documentId, String sourceSpaceId) {
        var scope = require(user, scopeId, 1);
        if (scopeId.equals(sourceSpaceId)) return;
        if (!"scenario".equals(scope.getString("scope_type"))
                || !array(scope, "document_ids").contains(documentId))
            throw new IllegalArgumentException("Evidence belongs to another space");
    }

    public void requireDocumentWrite(User user, String document) {
        var rows = jdbc.queryForList("SELECT space_id FROM " + table(user.getDomainId(), "document") + " WHERE id=? AND state IS DISTINCT FROM 'deleted'", document);
        if (rows.size() != 1) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Knowledge document unavailable");
        require(user, Objects.toString(rows.getFirst().get("space_id")), 2);
        var archives = archiveVisibility == null ? null : archiveVisibility.getIfAvailable();
        if (archives != null && archives.protectedDocument(user.getDomainId(), document)) {
            var permission = userPermissions.getObject().getDataPermission(user.getId(), user.getDomainId());
            if (archives.visible(permission, user.getId(), user.getDomainId(), List.of(document)).isEmpty())
                throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Opportunity archive is outside the caller’s business data scope");
        }
    }

    public static JSONArray array(JSONObject row, String field) {
        Object value = row.get(field);
        return value == null ? new JSONArray() : value instanceof String text ? JSON.parseArray(text) : JSONArray.from(value);
    }

    /** Required predicates are ANDed even for full-data users, including direct ontology queries. */
    public void constrain(UserDataPermission permission, String user, String domain) {
        if (!installed(domain)) return;
        Set<String> direct = organizations(domain, user, false), ancestors = organizations(domain, user, true);
        var visible = spaces(domain).stream().filter(space -> role(user, space, direct, ancestors) > 0).toList();
        List<String> all = visible.stream().map(space -> space.getString("id")).toList();
        List<String> physical = visible.stream().filter(space -> !"scenario".equals(space.getString("scope_type"))).map(space -> space.getString("id")).toList();
        List<String> documents = physical.isEmpty() ? List.of() : jdbc.queryForList("SELECT id FROM " + table(domain, "document") + " WHERE space_id=ANY(?) AND state IS DISTINCT FROM 'deleted'", String.class, new SqlArrayValue("text", physical.toArray()));
        documents = visibleArchiveDocuments(permission, user, domain, documents);
        Map<String, JSONObject> required = new LinkedHashMap<>();
        for (var entry : EpistemeSchema.TABLES.entrySet()) {
            String type = entry.getKey();
            var fields = entry.getValue();
            JSONObject condition = null;
            if ("episteme_space".equals(type)) condition = in("id", all);
            else if ("episteme_document".equals(type)) condition = in("id", documents);
            else {
                if (fields.containsKey("space_id")) condition = in("space_id", all);
                if (fields.containsKey("document_id") && !"episteme_feedback".equals(type)) condition = and(condition, in("document_id", documents));
                if (fields.containsKey("target_document_id")) condition = and(condition, in("target_document_id", documents));
            }
            if (condition != null) required.put(type, condition);
        }
        required.forEach((type, condition) -> permission.getRequiredRowPermissions().merge(type, condition, EpistemeSpaceAccess::and));
    }

    private List<String> visibleArchiveDocuments(UserDataPermission permission, String user, String domain, List<String> documents) {
        var archives = archiveVisibility == null ? null : archiveVisibility.getIfAvailable();
        return archives == null ? documents : archives.visible(permission, user, domain, documents);
    }

    private static JSONObject in(String field, List<String> values) {
        return values.isEmpty() ? DslPermissionUtil.alwaysFalse(field) : EpistemeReadService.in(field, values);
    }
    private static JSONObject and(JSONObject left, JSONObject right) { return left == null ? right : EpistemeReadService.and(left, right); }

    /** A trusted run narrows ordinary ontology queries as well as the dedicated knowledge tools. */
    public void constrainToScopes(UserDataPermission permission, String user, String domain, List<String> selected) {
        if (selected == null || selected.isEmpty()) return;
        Set<String> direct = organizations(domain, user, false), ancestors = organizations(domain, user, true);
        var readable = spaces(domain).stream().filter(space -> role(user, space, direct, ancestors) > 0).toList();
        Set<String> physical = new HashSet<>(), references = new HashSet<>();
        for (var space : readable) if (selected.contains(space.getString("id"))) {
            if ("scenario".equals(space.getString("scope_type"))) references.addAll(array(space, "document_ids").toJavaList(String.class));
            else physical.add(space.getString("id"));
        }
        var sourceSpaces = readable.stream().filter(space -> !"scenario".equals(space.getString("scope_type"))).map(space -> space.getString("id")).toList();
        var ids = new ArrayList<String>();
        var sourceIds = new HashSet<String>();
        if (!sourceSpaces.isEmpty()) for (var row : jdbc.queryForList("SELECT id,space_id FROM " + table(domain, "document") + " WHERE space_id=ANY(?) AND state IS DISTINCT FROM 'deleted'", new SqlArrayValue("text", sourceSpaces.toArray()))) {
            String id = Objects.toString(row.get("id")), source = Objects.toString(row.get("space_id"));
            if (physical.contains(source) || references.contains(id)) { ids.add(id); sourceIds.add(source); }
        }
        var visibleIds = visibleArchiveDocuments(permission, user, domain, ids);
        List<String> metadataScopes = new ArrayList<>(sourceIds);
        readable.stream().map(space -> space.getString("id")).filter(selected::contains).forEach(metadataScopes::add);
        for (var entry : EpistemeSchema.TABLES.entrySet()) {
            var fields = entry.getValue();
            JSONObject required = "episteme_space".equals(entry.getKey()) ? in("id", metadataScopes)
                : "episteme_document".equals(entry.getKey()) ? in("id", visibleIds)
                : fields.containsKey("document_id") ? in("document_id", visibleIds)
                : fields.containsKey("space_id") ? in("space_id", metadataScopes) : null;
            if (required != null) permission.getRequiredRowPermissions().put(entry.getKey(), and(permission.getRequiredRowPermissions().get(entry.getKey()), required));
        }
        permission.setKnowledgeSpaceIds(List.copyOf(selected));
    }

    /**
     * Metadata-only access to deleted documents. This replaces only this service's document predicate;
     * caller field/row policies remain intact, and child evidence keeps its ordinary exclusion.
     * Delegated runs cannot use this interactive recovery path to expand their captured scope.
     */
    QueryAccessService.Access deletedMetadataAccess(QueryAccessService.Access access, boolean managersOnly) {
        if (access.grant() != null || access.target().testing())
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Recovery requires a current user session");
        var user = access.user();
        Set<String> direct = organizations(user.getDomainId(), user.getId(), false);
        Set<String> ancestors = organizations(user.getDomainId(), user.getId(), true);
        var readable = spaces(user.getDomainId()).stream()
            .filter(space -> !"scenario".equals(space.getString("scope_type")) && role(user.getId(), space, direct, ancestors) > 0).toList();
        var all = readable.stream().map(space -> space.getString("id")).toList();
        JSONObject condition = and(in("space_id", all), EpistemeReadService.eq("state", "deleted"));
        if (managersOnly) {
            var managed = readable.stream().filter(space -> role(user.getId(), space, direct, ancestors) == 3)
                .map(space -> space.getString("id")).toList();
            var writable = readable.stream().filter(space -> role(user.getId(), space, direct, ancestors) >= 2)
                .map(space -> space.getString("id")).toList();
            condition = and(condition, JSONObject.of("operator", "logic", "or", List.of(in("space_id", managed),
                and(in("space_id", writable), EpistemeReadService.eq("owner_id", user.getId())))));
        }
        var permission = access.permission();
        var deletedIds = all.isEmpty() ? List.<String>of() : jdbc.queryForList("SELECT id FROM " + table(user.getDomainId(), "document")
            + " WHERE state='deleted' AND space_id=ANY(?)", String.class, new SqlArrayValue("text", all.toArray()));
        var allowedDeletedIds = visibleArchiveDocuments(permission, user.getId(), user.getDomainId(), deletedIds);
        permission.getRequiredRowPermissions().put("episteme_document", and(condition, in("id", allowedDeletedIds)));
        return new QueryAccessService.Access(user, permission, access.grant(), access.credential(), access.expiresAt(),
            access.classNames(), access.target(), access.executionUserId(), access.initiatorUserId(), access.originSessionToken());
    }

    /** A virtual space selects documents but cannot confer access to their original spaces. */
    public JSONObject resolveCondition(User user, String kind, JSONObject condition) {
        if (condition == null || !Set.of("document", "passage", "document_relation").contains(kind)) return condition;
        var copy = JSON.parseObject(condition.toJSONString());
        if ("space_id".equals(copy.getString("field")) && "=".equals(copy.getString("operator"))) {
            var scope = require(user, copy.getString("value"), 1);
            if ("scenario".equals(scope.getString("scope_type"))) {
                var ids = array(scope, "document_ids").toJavaList(String.class);
                var selected = in("document".equals(kind) ? "id" : "document_id", ids);
                return "document_relation".equals(kind) ? and(selected, in("target_document_id", ids)) : selected;
            }
        }
        for (String logic : List.of("and", "or")) if (copy.get(logic) instanceof List<?> values) {
            var parts = new JSONArray();
            for (var value : values) parts.add(resolveCondition(user, kind, JSONObject.from(value)));
            copy.put(logic, parts);
        }
        return copy;
    }
}
