package io.ontomato.dataengine.paneloperations;

import io.ontomato.dataengine.controller.BusinessConfigController;
import io.ontomato.dataengine.controller.sys.GovernanceOperationDeclarations;
import java.util.List;
import java.util.stream.Stream;

/** Collects the declaration lists exported by the Java operation owners. */
final class PanelOperationOwners {
    private PanelOperationOwners() {}

    static List<PanelOperationCatalog.Declaration> declarations() {
        return Stream.concat(GovernanceOperationDeclarations.declarations().stream(),
                BusinessConfigController.panelOperationDeclarations().stream()).toList();
    }
}
