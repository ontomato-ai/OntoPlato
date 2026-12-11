package io.ontomato.dataengine.applications;

import com.fasterxml.jackson.annotation.JsonInclude;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/** The entry directory for policy governance, using the same roots as entry dependency events. */
public final class PolicyEntryCatalog {
    private PolicyEntryCatalog() {}

    public record EntryRoot(String entryId, String appId, String appLabel, String useId, String label, List<String> panelIds,
                            List<String> agentIds, boolean entryEntitlement,
                            @JsonInclude(JsonInclude.Include.NON_NULL) ApplicationEntryEvents.BoundPanelRoot boundPanelRoot) {}

    public static List<EntryRoot> list(ApplicationCatalog catalog, String domainId,
            Set<String> entryIds, Locale locale) {
        var result = new ArrayList<EntryRoot>();
        for (var application : catalog.entriesInDomain(domainId)) {
            var app = application.application();
            var appId = app.getString("id");
            var names = app.getObject("names", new com.alibaba.fastjson2.TypeReference<java.util.Map<String, String>>() {});
            var appLabel = ApplicationCatalog.localizedText(names, locale);
            var uses = application.entries();
            var roots = ApplicationEntryEvents.roots(app, uses);
            for (var use : uses) {
                var entryId = ApplicationEntryEvents.entryId(appId, use.id());
                if (!entryIds.isEmpty() && !entryIds.contains(entryId)) continue;
                var root = roots.getOrDefault(entryId, ApplicationEntryEvents.Roots.EMPTY);
                result.add(new EntryRoot(entryId, appId, appLabel, use.id(), use.displayName(locale),
                        root.panelIds(), root.agentIds(), false, root.boundPanelRoot()));
            }
        }
        return result;
    }
}
