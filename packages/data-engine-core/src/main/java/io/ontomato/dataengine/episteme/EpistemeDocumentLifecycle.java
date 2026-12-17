package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.util.SaTokenSession;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

/** The recycle bin retains source bytes and requires the original document's row/field permissions. */
@Component
public class EpistemeDocumentLifecycle {
    private final JdbcTemplate jdbc;
    private final EpistemeReadService reads;
    private final EpistemeSpaceAccess spaces;
    private final EpistemeAuthority authority;
    private final EpistemeKnowledgeOperations operations;
    private final LangService messages;

    public EpistemeDocumentLifecycle(JdbcTemplate jdbc, EpistemeReadService reads, EpistemeSpaceAccess spaces,
            EpistemeAuthority authority, EpistemeKnowledgeOperations operations, LangService messages) {
        this.jdbc = jdbc; this.reads = reads; this.spaces = spaces;
        this.authority = authority; this.operations = operations; this.messages = messages;
    }

    private String table(String domain, String kind) { return EpistemeSchema.table(domain, "episteme_" + kind); }
    private OwnerRefusal refusal(String lang, String code) { return new OwnerRefusal(code, messages.get(lang, "Episteme.errors." + code)); }

    public boolean canManage(User user, JSONObject document) {
        int role = spaces.role(user, spaces.space(user.getDomainId(), document.getString("space_id")));
        return role >= 3 || role >= 2 && user.getId().equals(document.getString("owner_id"));
    }

    private void requireManage(User user, JSONObject document) {
        if (!canManage(user, document)) throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Document management permission denied");
    }

    /** Unknown or inaccessible execution state blocks deletion; callers never assert that a task is finished. */
    private int pendingTasks(User user, String documentId, String lang) {
        int pending = 0;
        var versions = jdbc.queryForList("SELECT run_ref,processing_state FROM " + table(user.getDomainId(), "version")
            + " WHERE document_id=?", documentId);
        var checked = new java.util.HashSet<String>();
        for (var version : versions) {
            String ref = java.util.Objects.toString(version.get("run_ref"), "");
            if (ref.isBlank() || !checked.add(ref)) continue;
            JSONObject run;
            try { run = operations.ingestionRun(user, ref); }
            catch (RuntimeException error) { throw refusal(lang, "EPISTEME_TASK_STATUS_UNAVAILABLE"); }
            if (run == null || run.getString("status") == null) throw refusal(lang, "EPISTEME_TASK_STATUS_UNAVAILABLE");
            if (!Set.of("completed", "failed", "cancelled").contains(run.getString("status"))) pending++;
        }
        return pending;
    }

    public Map<String, Object> preview(QueryAccessService.Access access, String id, String lang) {
        var document = reads.one(access, "document", id);
        requireManage(access.user(), document);
        var counts = new LinkedHashMap<String, Integer>();
        for (String kind : List.of("qa", "article", "proposal")) {
            int count = 0;
            for (Object value : visibleRows(access, kind, null)) {
                var row = JSONObject.from(value);
                String sources = row.getString("sources_json");
                if (sources != null && JSON.parseArray(sources).stream().map(JSONObject::from)
                    .anyMatch(source -> id.equals(source.getString("document_id")))) count++;
            }
            counts.put(kind, count);
        }
        int scenarios = 0;
        for (Object value : visibleRows(access, "space", null)) {
            var row = JSONObject.from(value);
            if ("scenario".equals(row.getString("scope_type")) && EpistemeSpaceAccess.array(row, "document_ids").contains(id)) scenarios++;
        }
        counts.put("scenario", scenarios);
        counts.put("adopted", visibleRows(access, "assertion", EpistemeReadService.and(
            EpistemeReadService.eq("document_id", id), EpistemeReadService.eq("state", "applied"))).size());
        return Map.of("document_id", id, "title", document.getString("title"), "revision", document.getIntValue("revision"),
            "references", counts, "pending_tasks", pendingTasks(access.user(), id, lang));
    }

    private com.alibaba.fastjson2.JSONArray visibleRows(QueryAccessService.Access access, String kind, JSONObject condition) {
        try { return reads.query(access, kind, condition, 10000); }
        catch (ResponseStatusException denied) {
            if (denied.getStatusCode().value() != 403 && denied.getStatusCode().value() != 404) throw denied;
            return new com.alibaba.fastjson2.JSONArray();
        }
    }

    /** Called only inside the native Action transaction, after ordinary Action admission. */
    public JSONObject execute(String operation, JSONObject body, User user, String lang) {
        String id = body.getString("document_id");
        if (id == null || id.isBlank()) throw new IllegalArgumentException("Document identity is required");
        var access = authority.access(user);
        boolean restore = "restore-document".equals(operation);
        JSONObject visible;
        if (restore) {
            var deleted = reads.deletedDocuments(access, EpistemeReadService.eq("id", id), true);
            if (deleted.size() != 1) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Deleted document unavailable");
            visible = deleted.getJSONObject(0);
        } else visible = reads.one(access, "document", id);
        requireManage(user, visible);
        var rows = jdbc.queryForList("SELECT * FROM " + table(user.getDomainId(), "document") + " WHERE id=? FOR UPDATE", id);
        if (rows.size() != 1) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Document unavailable");
        var document = JSONObject.from(rows.getFirst());
        requireManage(user, document);
        if (!body.containsKey("revision") || body.getIntValue("revision") != document.getIntValue("revision"))
            throw refusal(lang, "EPISTEME_DOCUMENT_REVISION_CHANGED");
        if (restore != "deleted".equals(document.getString("state")))
            throw refusal(lang, "EPISTEME_DOCUMENT_REVISION_CHANGED");
        if (!restore && pendingTasks(user, id, lang) > 0) throw refusal(lang, "EPISTEME_DOCUMENT_PROCESSING");
        String state = restore ? document.getString("current_version_id") == null ? "draft" : "offline" : "deleted";
        String now = Instant.now().toString();
        int revision = document.getIntValue("revision") + 1;
        jdbc.update("UPDATE " + table(user.getDomainId(), "document")
            + " SET state=?,deleted_at=?,deleted_by=?,updated_at=?,revision=? WHERE id=?", state,
            restore ? null : now, restore ? null : user.getId(), now, revision, id);
        if (restore && document.getString("current_version_id") != null)
            jdbc.update("UPDATE " + table(user.getDomainId(), "version") + " SET state='offline' WHERE id=?", document.getString("current_version_id"));
        if (!restore) for (String kind : List.of("qa", "article", "proposal"))
            jdbc.update("UPDATE " + table(user.getDomainId(), kind) + " SET state='stale' WHERE EXISTS"
                + " (SELECT 1 FROM jsonb_array_elements(COALESCE(sources_json,'[]')::jsonb) source WHERE source->>'document_id'=?)"
                + " AND state NOT IN ('rejected','unanswered','applied')", id);
        SaTokenSession.invalidateAuthorizationCache();
        return JSONObject.of("document_id", id, "state", state, "revision", revision);
    }
}
