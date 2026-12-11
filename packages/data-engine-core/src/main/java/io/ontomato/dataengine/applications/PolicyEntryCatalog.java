package io.ontomato.dataengine.applications;

import com.fasterxml.jackson.annotation.JsonInclude;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/** The entry directory for policy governance, using the same roots as entry dependency events. */
public final class PolicyEntryCatalog {
    private PolicyEntryCatalog() {}

    public record EntryRoot(String entryId, String appId, String useId, String label, List<String> panelIds,
                            List<String> agentIds, boolean entryEntitlement,
                            @JsonInclude(JsonInclude.Include.NON_NULL) ApplicationEntryEvents.BoundPanelRoot boundPanelRoot,
                            @JsonInclude(JsonInclude.Include.NON_EMPTY) List<ApplicationEntryEvents.BoundEntryRoot> detailBoundRoots) {
        public EntryRoot {
            detailBoundRoots = detailBoundRoots == null ? List.of() : List.copyOf(detailBoundRoots);
        }

        public EntryRoot(String entryId, String appId, String useId, String label, List<String> panelIds,
                         List<String> agentIds, boolean entryEntitlement,
                         ApplicationEntryEvents.BoundPanelRoot boundPanelRoot) {
            this(entryId, appId, useId, label, panelIds, agentIds, entryEntitlement, boundPanelRoot, List.of());
        }
    }

    public static List<EntryRoot> list(ApplicationCatalog catalog, String domainId,
            Set<String> entryIds, Locale locale) {
        var result = new ArrayList<EntryRoot>();
        for (var application : catalog.entriesInDomain(domainId)) {
            var app = application.application();
            var appId = app.getString("id");
            var uses = application.entries();
            var roots = ApplicationEntryEvents.grantableRoots(app, uses);
            for (var use : uses) {
                if (use.isDetailEntry()) continue;
                var entryId = ApplicationEntryEvents.entryId(appId, use.id());
                if (!entryIds.isEmpty() && !entryIds.contains(entryId)) continue;
                var root = roots.getOrDefault(entryId, ApplicationEntryEvents.Roots.EMPTY);
                result.add(new EntryRoot(entryId, appId, use.id(), use.displayName(locale),
                        root.panelIds(), root.agentIds(), false, root.boundPanelRoot(), root.detailBoundRoots()));
            }
        }
        return result;
    }
}
