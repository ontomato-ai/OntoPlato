package io.ontomato.dataengine.productstorage;

import io.ontomato.dataengine.service.BuiltinProductIds;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.Map;
import java.util.Set;
import org.springframework.context.annotation.Lazy;
import org.springframework.stereotype.Component;

@Component
final class GovernedPanelLookup implements PanelLookup {
    private final GovernedProductStore store;
    private final BuiltinProductCatalog builtins;

    GovernedPanelLookup(GovernedProductStore store, @Lazy BuiltinProductCatalog builtins) {
        this.store = store;
        this.builtins = builtins;
    }

    @Override
    public Map<String, PanelFacts> findPanels(String domainId, Set<String> panelIds) {
        if (panelIds == null || panelIds.isEmpty()) return Map.of();
        var result = new HashMap<String, PanelFacts>(panelIds.size());
        var domainIds = new ArrayList<String>();
        for (var id : panelIds) {
            if (id == null || id.isBlank()) continue;
            if (BuiltinProductIds.isReserved(id)) {
                if (builtins.exists(ProductStorageTypes.Kind.PANEL, id)) {
                    result.put(id, new PanelFacts(id, null, null));
                }
            } else {
                domainIds.add(id);
            }
        }
        if (domainId != null && !domainIds.isEmpty()) {
            for (var row : store.byIds(domainId, ProductStorageTypes.Kind.PANEL, domainIds, false, false)) {
                result.put(row.id(), new PanelFacts(row.id(), row.domainId(), row.ownerId(), row.effectiveCoauthorIds()));
            }
        }
        return result;
    }
}
