package io.ontomato.dataengine.paneloperations;

import io.ontomato.dataengine.controller.sys.GovernanceOperationDeclarations;
import java.util.List;

/** Collects the declaration lists exported by the Java operation owners. */
final class PanelOperationOwners {
    private PanelOperationOwners() {}

    static List<PanelOperationCatalog.Declaration> declarations() {
        return GovernanceOperationDeclarations.declarations();
    }
}
