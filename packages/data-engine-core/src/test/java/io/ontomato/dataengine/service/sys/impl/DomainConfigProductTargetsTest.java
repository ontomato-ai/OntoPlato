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
                registrations, null, null, null, null, null, null, null, null, products, "http://example.com");
        var row = new DomainConfigPackage.Row(DomainDataTable.OBJECT_POLICY_GRANT, 1, Map.of(), Map.of());
        var grants = Map.of(new RegistrationTarget(Kind.PANEL, "builtin-product-example"), row,
                new RegistrationTarget(Kind.COMPONENT, "domain-component"), row,
                new RegistrationTarget(Kind.PROJECTION, "domain-projection"), row);
        when(products.registered("target", ProductStorageTypes.Kind.PANEL, "builtin-product-example")).thenReturn(true);
        when(products.registered("target", ProductStorageTypes.Kind.COMPONENT, "domain-component")).thenReturn(true);
        when(products.registered("target", ProductStorageTypes.Kind.PROJECTION, "domain-projection")).thenReturn(true);
        assertDoesNotThrow(() -> imports.requireExternalTargets("target", grants, null));
        assertThrows(IllegalArgumentException.class, () -> imports.requireExternalTargets("other", grants, null));
        verifyNoInteractions(registrations);
    }
}
