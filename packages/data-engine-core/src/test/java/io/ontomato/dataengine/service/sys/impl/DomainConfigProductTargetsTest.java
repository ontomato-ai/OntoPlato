package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.controller.AuthorizationPolicyGovernanceController;
import io.ontomato.dataengine.controller.AuthorizationPolicyGovernanceController.RegistrationTarget;
import io.ontomato.dataengine.productstorage.GovernedProductStorageService;
import io.ontomato.dataengine.productstorage.ProductStorageTypes;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.jdbc.core.JdbcTemplate;

class DomainConfigProductTargetsTest {
    @Test
    void productGrantsUseTheJavaOwnersInTheTargetDomain() {
        var registrations = mock(AuthorizationPolicyGovernanceController.class);
        var products = mock(GovernedProductStorageService.class);
        var imports = new DomainConfigImportService(null, null, null, null, null, null, null, null,
                registrations, null, null, null, null, null, null, null, null, products);
        var row = new DomainConfigPackage.Row(DomainDataTable.OBJECT_POLICY_GRANT, 1, Map.of(), Map.of());
        var grants = Map.of(new RegistrationTarget(Kind.PANEL, "builtin-product-example"), row,
                new RegistrationTarget(Kind.COMPONENT, "domain-component"), row,
                new RegistrationTarget(Kind.PROJECTION, "domain-projection"), row,
                new RegistrationTarget(Kind.AGENT, "domain-agent"), row,
                new RegistrationTarget(Kind.SKILL, "domain-skill"), row);
        when(products.registered("target", ProductStorageTypes.Kind.PANEL, "builtin-product-example")).thenReturn(true);
        when(products.registered("target", ProductStorageTypes.Kind.COMPONENT, "domain-component")).thenReturn(true);
        when(products.registered("target", ProductStorageTypes.Kind.PROJECTION, "domain-projection")).thenReturn(true);
        when(products.registered("target", ProductStorageTypes.Kind.AGENT, "domain-agent")).thenReturn(true);
        when(products.registered("target", ProductStorageTypes.Kind.SKILL, "domain-skill")).thenReturn(true);
        assertDoesNotThrow(() -> imports.requireExternalTargets("target", grants));
        assertThrows(IllegalArgumentException.class, () -> imports.requireExternalTargets("other", grants));
        verifyNoInteractions(registrations);
    }

    @Test
    void retrieverRegistrationStillBelongsToTheOntologyAgentOwner() {
        var registrations = mock(AuthorizationPolicyGovernanceController.class);
        var products = mock(GovernedProductStorageService.class);
        var imports = new DomainConfigImportService(null, null, null, null, null, null, null, null,
                registrations, null, null, null, null, null, null, null, null, products);
        var target = new RegistrationTarget(Kind.AGENT,
                io.ontomato.dataengine.service.agent.OntologyAgentStore.RETRIEVER);
        when(registrations.registeredTargets(new AuthorizationPolicyGovernanceController.RegistrationRequest(java.util.List.of(target))))
                .thenReturn(io.ontomato.dataengine.core.bean.R.ok(java.util.Set.of(target)));
        var row = new DomainConfigPackage.Row(DomainDataTable.OBJECT_POLICY_GRANT, 1, Map.of(), Map.of());
        assertDoesNotThrow(() -> imports.requireExternalTargets("target", Map.of(target, row)));
        verifyNoInteractions(products);
    }

    @Test
    void releaseAndBackupSnapshotsDelegateDetailEntryFilteringToCatalogOwnerWithoutQueryingPanelUsesInSql() throws Exception {
        var jdbc = mock(JdbcTemplate.class);
        var registrations = mock(AuthorizationPolicyGovernanceController.class);
        var json = new ObjectMapper();
        var imports = new DomainConfigImportService(jdbc, null, json, null, null, null, null, null,
                registrations, null, null, null, null, null, null, null, null, null);
        when(registrations.detailEntryIds("source")).thenReturn(Set.of(
                "permissions/permissions-member-detail",
                "app-custom/item-detail"));

        String rawSnapshot = """
                {
                  "format": "ontomato-domain-config",
                  "formatVersion": 3,
                  "kind": "release",
                  "tables": {
                    "object_policy_grant": [
                      {"policy_id": "p1", "target_kind": "ENTRY", "target_key": "permissions/permissions-members", "verb": "ENTER"},
                      {"policy_id": "p1", "target_kind": "ENTRY", "target_key": "permissions/permissions-member-detail", "verb": "ENTER"},
                      {"policy_id": "p1", "target_kind": "ENTRY", "target_key": "app-custom/item-detail", "verb": "ENTER"},
                      {"policy_id": "p1", "target_kind": "ENTRY", "target_key": "operations/ops-turn-evidence", "verb": "ENTER"},
                      {"policy_id": "p1", "target_kind": "PANEL", "target_key": "permissions/permissions-member-detail", "verb": "USE"}
                    ]
                  },
                  "excluded": {
                    "metric_view": 0,
                    "function": 0,
                    "product_function": 0,
                    "object_policy_grant": 0,
                    "object_policy_grant_details": []
                  }
                }
                """;
        var sqlCaptor = ArgumentCaptor.forClass(String.class);
        when(jdbc.queryForObject(sqlCaptor.capture(), eq(String.class), eq("source"))).thenReturn(rawSnapshot);

        for (String kind : List.of("release", "backup")) {
            var snapshot = imports.snapshot("source", kind, Locale.ENGLISH);
            var grants = snapshot.path("tables").path("object_policy_grant");
            assertEquals(3, grants.size(), kind + " snapshot should exclude only detail ENTRY grants");
            var keys = new java.util.ArrayList<String>();
            grants.forEach(row -> keys.add(row.path("target_kind").asText() + ":" + row.path("target_key").asText()));
            assertEquals(List.of(
                    "ENTRY:permissions/permissions-members",
                    "ENTRY:operations/ops-turn-evidence",
                    "PANEL:permissions/permissions-member-detail"), keys);
        }

        // Verify neither release nor backup SQL touches panel_uses on sys_application.
        assertEquals(2, sqlCaptor.getAllValues().size());
        for (String sql : sqlCaptor.getAllValues()) {
            assertFalse(sql.contains("panel_uses"), "Export SQL must not parse sys_application.panel_uses directly");
        }
        verify(registrations, times(2)).detailEntryIds("source");
    }
}
