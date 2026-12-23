package io.ontomato.dataengine.paneloperations;

import io.ontomato.dataengine.controller.ActionPanelOperations;
import io.ontomato.dataengine.controller.AdminController;
import io.ontomato.dataengine.controller.BusinessConfigController;
import io.ontomato.dataengine.controller.FunctionController;
import io.ontomato.dataengine.controller.MetricViewPanelOperations;
import io.ontomato.dataengine.controller.ModelSettingsController;
import io.ontomato.dataengine.controller.OntologyInterfacePanelDeclarations;
import io.ontomato.dataengine.controller.RailDefaultsController;
import io.ontomato.dataengine.controller.OntologyModelPanelDeclarations;
import io.ontomato.dataengine.controller.WorkflowPanelOperations;
import io.ontomato.dataengine.controller.sys.GovernanceOperationDeclarations;
import io.ontomato.dataengine.schedules.TriggerOperationDeclarations;
import java.util.List;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import org.springframework.beans.factory.SmartInitializingSingleton;
import org.springframework.stereotype.Component;
import java.util.stream.Stream;

/** Collects the declaration lists exported by the Java operation owners. */
final class PanelOperationOwners {
    private PanelOperationOwners() {}

    static List<PanelOperationCatalog.Declaration> declarations() {
        return Stream.of(GovernanceOperationDeclarations.declarations(),
                BusinessConfigController.panelOperationDeclarations(), RailDefaultsController.panelOperationDeclarations(),
                WorkflowPanelOperations.declarations(),
                TriggerOperationDeclarations.declarations(), AdminController.businessKnowledgePanelOperations(),
                ActionPanelOperations.declarations(), OntologyModelPanelDeclarations.declarations(),
                OntologyInterfacePanelDeclarations.declarations(),
                BusinessConfigController.dataAdapterPanelOperationDeclarations(),
                FunctionController.panelOperationDeclarations(), MetricViewPanelOperations.declarations(),
                ModelSettingsController.panelOperationDeclarations())
                .flatMap(List::stream).toList();
    }

    @Component
    record ValidateManagementRequirements(ManagementOperations operations) implements SmartInitializingSingleton {
        @Override
        public void afterSingletonsInstantiated() {
            declarations().forEach(declaration -> declaration.requiredManagement().forEach(operations::require));
        }
    }
}
