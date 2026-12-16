package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.controller.AuthorizationPolicyGovernanceController;
import io.ontomato.dataengine.controller.AuthorizationPolicyGovernanceController.RegistrationTarget;
import io.ontomato.dataengine.productstorage.GovernedProductStorageService;
import io.ontomato.dataengine.productstorage.ProductStorageTypes;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import java.util.Map;
import org.junit.jupiter.api.Test;

class DomainConfigProductTargetsTest {
    @Test
    void productGrantsUseTheJavaOwnersInTheTargetDomain() {
        var registrations = mock(AuthorizationPolicyGovernanceController.class);
        var products = mock(GovernedProductStorageService.class);
        var imports = new DomainConfigImportService(null, null, null, null, null, null, null, null,
                registrations, null, null, null, null, null, null, null, null, products, null, null, null);
        var row = new DomainConfigPackage.Row(DomainDataTable.OBJECT_POLICY_GRANT, 1, Map.of(), Map.of());
        var grants = Map.of(new RegistrationTarget(Kind.PANEL, "builtin-product-example"), row,
                new RegistrationTarget(Kind.COMPONENT, "domain-component"), row,
                new RegistrationTarget(Kind.COMPONENT, "@ontomato/sdk:AgentChat"), row,
                new RegistrationTarget(Kind.PROJECTION, "domain-projection"), row,
                new RegistrationTarget(Kind.AGENT, "domain-agent"), row,
                new RegistrationTarget(Kind.SKILL, "domain-skill"), row,
                new RegistrationTarget(Kind.ENTRY, "object-detail:Customer"), row);
        when(products.registered("target", ProductStorageTypes.Kind.PANEL, "builtin-product-example")).thenReturn(true);
        when(products.registered("target", ProductStorageTypes.Kind.COMPONENT, "domain-component")).thenReturn(true);
        when(products.registered("target", ProductStorageTypes.Kind.COMPONENT, "@ontomato/sdk:AgentChat")).thenReturn(true);
        when(products.registered("target", ProductStorageTypes.Kind.PROJECTION, "domain-projection")).thenReturn(true);
        when(products.registered("target", ProductStorageTypes.Kind.AGENT, "domain-agent")).thenReturn(true);
        when(products.registered("target", ProductStorageTypes.Kind.SKILL, "domain-skill")).thenReturn(true);
        when(products.registered("target", ProductStorageTypes.Kind.OBJECT_DETAIL, "Customer")).thenReturn(true);
        assertDoesNotThrow(() -> imports.requireExternalTargets("target", grants));
        assertThrows(IllegalArgumentException.class, () -> imports.requireExternalTargets("other", grants));
        assertThrows(IllegalArgumentException.class, () -> imports.requireExternalTargets("target",
                Map.of(new RegistrationTarget(Kind.ENTRY, "object-detail:"), row)));
        verifyNoInteractions(registrations);
    }

    @Test
    void retrieverRegistrationUsesUnifiedProductStorageLikeAllOtherAgents() {
        var registrations = mock(AuthorizationPolicyGovernanceController.class);
        var products = mock(GovernedProductStorageService.class);
        var imports = new DomainConfigImportService(null, null, null, null, null, null, null, null,
                registrations, null, null, null, null, null, null, null, null, products, null, null, null);
        var target = new RegistrationTarget(Kind.AGENT,
                io.ontomato.dataengine.service.agent.OntologyAgentStore.RETRIEVER);
        when(products.registered("target", ProductStorageTypes.Kind.AGENT,
                io.ontomato.dataengine.service.agent.OntologyAgentStore.RETRIEVER)).thenReturn(true);
        var row = new DomainConfigPackage.Row(DomainDataTable.OBJECT_POLICY_GRANT, 1, Map.of(), Map.of());
        assertDoesNotThrow(() -> imports.requireExternalTargets("target", Map.of(target, row)));
        verifyNoInteractions(registrations);
    }
}
