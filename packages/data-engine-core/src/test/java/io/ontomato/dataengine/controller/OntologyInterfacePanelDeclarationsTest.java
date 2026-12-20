package io.ontomato.dataengine.controller;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.Declaration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

/** The Interface owner keeps the platform result and confirmation contracts for child maintenance. */
class OntologyInterfacePanelDeclarationsTest {
    @Test
    void everyInterfaceFormResultHandlesAnAbsentCreatedIdentity() {
        for (String id : List.of(
                "platform:Interface.save",
                "interfaceAttributes.save",
                "interfaceRelationships.save",
                "interfaceActions.save",
                "interfaceImplementations.save")) {
            var created = (Map<?, ?>) ((Map<?, ?>) operation(id).get("result")).get("created");
            assertEquals("data.created", created.get("from"));
            assertEquals(true, created.get("optional"));
        }
    }

    @Test
    void everyInterfaceDeleteUsesOwnerImpactConfirmation() {
        for (String id : List.of(
                "interfaces.delete",
                "interfaceAttributes.delete",
                "interfaceRelationships.delete",
                "interfaceActions.delete",
                "interfaceImplementations.delete")) {
            var impact = (Map<?, ?>) operation(id).get("impact");
            assertEquals(true, impact.get("fromOwner"));
            assertTrue(String.valueOf(impact.get("path")).endsWith("/impact"));
        }
    }

    private static Map<?, ?> operation(String id) {
        return OntologyInterfacePanelDeclarations.declarations().stream()
                .map(Declaration::operation)
                .filter(operation -> id.equals(operation.get("id")))
                .findFirst()
                .orElseThrow();
    }
}
