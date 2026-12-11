package io.ontomato.dataengine.productstorage;

import java.util.Map;
import java.util.Set;

/**
 * Read-only lookup of current panel existence and ownership facts across the built-in catalog and domain storage.
 * Used by {@link io.ontomato.dataengine.applications.ApplicationCatalog} to evaluate entry openability from owner facts.
 */
@FunctionalInterface
public interface PanelLookup {
    record PanelFacts(String id, String domainId, String ownerId) {
        public boolean builtin() {
            return domainId == null;
        }
    }

    /** Returns facts for each existing panel in {@code panelIds} visible in {@code domainId}; missing IDs are absent. */
    Map<String, PanelFacts> findPanels(String domainId, Set<String> panelIds);
}
