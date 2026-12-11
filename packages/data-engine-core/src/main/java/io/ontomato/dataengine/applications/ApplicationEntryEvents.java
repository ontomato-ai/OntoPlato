package io.ontomato.dataengine.applications;

import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.annotation.JsonInclude;
import io.ontomato.dataengine.service.BuiltinProductIds;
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

    public record BoundEntryRoot(String entryId, String panelId, Map<String, Map<String, Object>> inputs, boolean alsoUnbound) {}

    public record Roots(List<String> panelIds, List<String> agentIds,
                        @JsonInclude(JsonInclude.Include.NON_NULL) BoundPanelRoot boundPanelRoot,
                        @JsonInclude(JsonInclude.Include.NON_EMPTY) List<BoundEntryRoot> detailBoundRoots) {
        static final Roots EMPTY = new Roots(List.of(), List.of(), null, List.of());

        public Roots {
            detailBoundRoots = detailBoundRoots == null ? List.of() : List.copyOf(detailBoundRoots);
        }

        public Roots(List<String> panelIds, List<String> agentIds, BoundPanelRoot boundPanelRoot) {
            this(panelIds, agentIds, boundPanelRoot, List.of());
        }
    }

    public record EntryRoots(String entryId, Roots roots, String domainId) {}

    public record Event(String type, String sequence, String occurredAt, String domainId, String actorId,
                        String entryId, Roots before, Roots after) implements PlatformEvents.PlatformEvent {}

    public static String entryId(String applicationId, String useId) {
        return applicationId + "/" + useId;
    }

    static Map<String, Roots> roots(JSONObject app, List<ApplicationPanelUse> entries) {
        var applicationId = app.getString("id");
        return roots(applicationId, entries, ApplicationCatalog.entryFramePanelId(app));
    }

    static Map<String, Roots> roots(String applicationId, List<ApplicationPanelUse> entries, String framePanelId) {
        var result = new LinkedHashMap<String, Roots>();
        for (var entry : entries) {
            var panels = new LinkedHashSet<String>();
            if (entry.panelEntry()) {
                panels.add(entry.panelId());
                if (framePanelId != null) panels.add(framePanelId);
            }
            if (entry.frameConversationEntry()) panels.add(BuiltinProductIds.PLATFORM_CONVERSATION_PANEL_ID);
            var agents = entry.defaultAgent() != null && "id".equals(entry.defaultAgent().kind())
                    ? List.of(entry.defaultAgent().id()) : List.<String>of();
            if (!panels.isEmpty() || !agents.isEmpty()) {
                var inputs = entry.inputs();
                var boundPanel = entry.panelEntry() && inputs != null && !inputs.isEmpty()
                        ? new BoundPanelRoot(entry.panelId(), inputs, entry.panelId().equals(framePanelId)) : null;
                result.put(entryId(applicationId, entry.id()), new Roots(List.copyOf(panels), agents, boundPanel));
            }
        }
        return result;
    }

    static Map<String, Roots> grantableRoots(JSONObject app, List<ApplicationPanelUse> entries) {
        var applicationId = app.getString("id");
        return grantableRoots(applicationId, entries, ApplicationCatalog.entryFramePanelId(app));
    }

    /**
     * Computes merged dependency roots for independently grantable entries only: each detail entry's panels,
     * agents, and bound inputs are folded into its owning list entry and deduplicated.
     */
    static Map<String, Roots> grantableRoots(String applicationId, List<ApplicationPanelUse> entries, String framePanelId) {
        var detailsByOwner = new LinkedHashMap<String, List<ApplicationPanelUse>>();
        for (var entry : entries) {
            if (entry.isDetailEntry()) {
                detailsByOwner.computeIfAbsent(entry.detailOf(), ignored -> new ArrayList<>()).add(entry);
            }
        }
        var result = new LinkedHashMap<String, Roots>();
        for (var entry : entries) {
            if (entry.isDetailEntry()) continue;
            var group = new ArrayList<ApplicationPanelUse>();
            group.add(entry);
            group.addAll(detailsByOwner.getOrDefault(entry.id(), List.of()));
            var panels = new LinkedHashSet<String>();
            var unboundPanels = new LinkedHashSet<String>();
            var agents = new LinkedHashSet<String>();
            for (var member : group) {
                if (member.panelEntry()) {
                    panels.add(member.panelId());
                    if (framePanelId != null) {
                        panels.add(framePanelId);
                        unboundPanels.add(framePanelId);
                    }
                    if (member.inputs() == null || member.inputs().isEmpty()) {
                        unboundPanels.add(member.panelId());
                    }
                }
                if (member.frameConversationEntry()) {
                    panels.add(BuiltinProductIds.PLATFORM_CONVERSATION_PANEL_ID);
                    unboundPanels.add(BuiltinProductIds.PLATFORM_CONVERSATION_PANEL_ID);
                }
                if (member.defaultAgent() != null && "id".equals(member.defaultAgent().kind())) {
                    agents.add(member.defaultAgent().id());
                }
            }
            var boundPanel = entry.panelEntry() && entry.inputs() != null && !entry.inputs().isEmpty()
                    ? new BoundPanelRoot(entry.panelId(), entry.inputs(), unboundPanels.contains(entry.panelId())) : null;
            var detailBounds = new ArrayList<BoundEntryRoot>();
            for (var detail : detailsByOwner.getOrDefault(entry.id(), List.of())) {
                if (detail.panelEntry() && detail.inputs() != null && !detail.inputs().isEmpty()) {
                    detailBounds.add(new BoundEntryRoot(entryId(applicationId, detail.id()), detail.panelId(),
                            detail.inputs(), unboundPanels.contains(detail.panelId())));
                }
            }
            if (!panels.isEmpty() || !agents.isEmpty()) {
                result.put(entryId(applicationId, entry.id()),
                        new Roots(List.copyOf(panels), List.copyOf(agents), boundPanel, List.copyOf(detailBounds)));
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
