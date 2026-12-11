package io.ontomato.dataengine.applications;

import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.annotation.JsonInclude;
import io.ontomato.dataengine.service.PlatformEvents;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import org.springframework.jdbc.core.JdbcTemplate;

/** Extracts entry root changes from application declarations and appends them to {@link PlatformEvents}. */
public final class ApplicationEntryEvents {
    private static final String TYPE = PlatformEvents.APPLICATION_ENTRY_ROOTS_CHANGED;

    private ApplicationEntryEvents() {}

    public record BoundPanelRoot(String panelId, Map<String, Map<String, Object>> inputs, boolean alsoUnbound) {}

    public record Roots(List<String> panelIds, List<String> agentIds,
                        @JsonInclude(JsonInclude.Include.NON_NULL) BoundPanelRoot boundPanelRoot) {
        static final Roots EMPTY = new Roots(List.of(), List.of(), null);
    }

    public record EntryRoots(String entryId, Roots roots, String domainId) {}

    public record Event(String type, String sequence, String occurredAt, String domainId, String actorId,
                        String entryId, Roots before, Roots after) implements PlatformEvents.PlatformEvent {}

    public static String entryId(String applicationId, String useId) {
        return applicationId + "/" + useId;
    }

    public static Map<String, Roots> rootsInDomain(ApplicationCatalog catalog, String domainId, String entryKey) {
        var result = new LinkedHashMap<String, Roots>();
        for (var application : catalog.entriesInDomain(domainId)) {
            var app = application.application();
            var roots = roots(app, application.entries());
            for (var entry : application.entries()) {
                var key = entryId(app.getString("id"), entry.id());
                if (entryKey == null || entryKey.equals(key)) result.put(key, roots.getOrDefault(key, Roots.EMPTY));
            }
        }
        return result;
    }

    static Map<String, Roots> roots(JSONObject app, List<ApplicationPanelUse> entries) {
        var applicationId = app.getString("id");
        var frame = ApplicationCatalog.admissionFrameId(app);
        return roots(applicationId, entries, frame);
    }

    static Map<String, Roots> roots(String applicationId, List<ApplicationPanelUse> entries, String framePanelId) {
        var result = new LinkedHashMap<String, Roots>();
        for (var entry : entries) {
            var panels = ApplicationCatalog.entryPanels(framePanelId, entry, null);
            var agent = entry.defaultAgent();
            var agents = agent == null ? List.<String>of()
                    : List.of("id".equals(agent.kind()) ? agent.id() : "preset:" + agent.agentKind());
            if (!panels.ids().isEmpty() || !agents.isEmpty()) {
                var inputs = entry.inputs();
                var boundPanel = panels.content() != null && inputs != null && !inputs.isEmpty()
                        ? new BoundPanelRoot(panels.content(), inputs, panels.content().equals(panels.frame())) : null;
                result.put(entryId(applicationId, entry.id()), new Roots(panels.ids(), agents, boundPanel));
            }
        }
        return result;
    }

    static Map<String, Roots> roots(JSONObject app) {
        return roots(app, app.getList("panelUses", ApplicationPanelUse.class));
    }

    static Map<String, String> append(JdbcTemplate db, String domainId, String actorId,
                                      Map<String, Roots> before, Map<String, Roots> after) {
        var changed = new LinkedHashSet<>(before.keySet());
        changed.addAll(after.keySet());
        var changes = new ArrayList<Event>();
        for (var entry : changed) {
            var previous = before.getOrDefault(entry, Roots.EMPTY);
            var next = after.getOrDefault(entry, Roots.EMPTY);
            if (!previous.equals(next)) {
                changes.add(new Event(TYPE, null, null, domainId, actorId, entry, previous, next));
            }
        }
        return PlatformEvents.appendEntryRootsChanged(db, changes);
    }
}
