package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.QueryPermissions;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.SqlArrayValue;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

/** Protected archives inherit both the original object's row visibility and detail field visibility. */
@Component
final class OpportunityArchiveVisibility {
    private static final Logger LOG = LoggerFactory.getLogger(OpportunityArchiveVisibility.class);
    private static final int BATCH_SIZE = 250;
    private static final String CLASS = "opportunity";
    private final JdbcTemplate jdbc;
    private final OntologyQueryService ontology;

    OpportunityArchiveVisibility(JdbcTemplate jdbc, OntologyQueryService ontology) {
        this.jdbc = jdbc;
        this.ontology = ontology;
    }

    List<String> visible(UserDataPermission permission, String user, String domain, List<String> documents) {
        if (documents.isEmpty()) return documents;
        var map = mappings(domain, documents);
        if (map.isEmpty()) return documents;
        Set<String> visible = visibleOpportunities(permission, user, domain, new ArrayList<>(new HashSet<>(map.values())));
        return documents.stream().filter(document -> !map.containsKey(document) || visible.contains(map.get(document))).toList();
    }

    boolean protectedDocument(String domain, String document) {
        return !mappings(domain, List.of(document)).isEmpty();
    }

    private Map<String, String> mappings(String domain, List<String> documents) {
        String table = EpistemeSchema.table(domain, "episteme_opportunity_archive");
        // Upgrades may briefly serve requests before startup adds the auxiliary table.
        if (!Boolean.TRUE.equals(jdbc.queryForObject("SELECT to_regclass(?) IS NOT NULL", Boolean.class, table)))
            return Map.of();
        var mappings = new LinkedHashMap<String, String>();
        for (var row : jdbc.queryForList("SELECT document_id,object_id FROM " + table + " WHERE document_id=ANY(?)",
                new SqlArrayValue("text", documents.toArray())))
            mappings.put(String.valueOf(row.get("document_id")), String.valueOf(row.get("object_id")));
        return mappings;
    }

    private Set<String> visibleOpportunities(UserDataPermission permission, String user, String domain, List<String> ids) {
        try {
            QueryPermissions.requireClass(permission, CLASS);
            for (String field : EpistemeActions.OPPORTUNITY_ARCHIVE_ATTRIBUTES)
                QueryPermissions.requireField(permission, CLASS, field, QueryPermissions.Use.DETAIL);
        } catch (ResponseStatusException denied) {
            return Set.of();
        }
        // Use the already-derived policy: asking the permission service here would re-enter archive filtering.
        var access = new QueryAccessService.Access(new QueryAccessService.GrantUser(user, domain), permission, null, null, null);
        var visible = new HashSet<String>();
        for (int start = 0; start < ids.size(); start += BATCH_SIZE) {
            var batch = ids.subList(start, Math.min(start + BATCH_SIZE, ids.size()));
            try {
                var node = JSONObject.of("idx", 0, "variable", "record", "class", CLASS,
                    "conditions", JSONObject.of("properties", EpistemeReadService.in("id", batch)));
                var step = JSONObject.of("graph", JSONObject.of("patterns", List.of(JSONObject.of("objects", List.of(node)))),
                    "output", JSONObject.of("to_user", true, "fields", List.of(JSONObject.of("variable", "record", "field", "id", "as", "id")),
                        "limit", JSONObject.of("count", batch.size() + 1, "offset", 0)));
                var raw = ontology.execute(JSONObject.of("answer", JSONObject.of("steps", List.of(step))), access);
                var response = JSON.parseObject(JSON.toJSONString(raw));
                var data = response.getJSONArray("data");
                if (Boolean.FALSE.equals(response.getBoolean("success")) || response.getBooleanValue("truncated")
                        || data == null || data.isEmpty()) continue;
                var page = data.getJSONObject(0);
                var rows = page.getJSONArray("answer");
                if (page.getBooleanValue("truncated") || rows == null) continue;
                for (Object value : rows) {
                    String id = JSONObject.from(value).getString("id");
                    if (batch.contains(id)) visible.add(id);
                }
            } catch (RuntimeException failure) {
                // An unverifiable batch denies its protected archives, not unrelated documents.
                LOG.debug("Could not resolve protected archive row visibility: {}", failure.getClass().getSimpleName());
            }
        }
        return visible;
    }
}
