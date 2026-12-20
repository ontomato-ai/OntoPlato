package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.service.authorization.PresetAgentPolicies;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.SimpleTransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

class PresetAgentInitializerTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private final GovernedProductStore store = mock(GovernedProductStore.class);
    private final PresetAgentPolicies policies = mock(PresetAgentPolicies.class);
    private final PlatformTransactionManager manager = mock(PlatformTransactionManager.class);
    private final SimpleTransactionStatus tx = new SimpleTransactionStatus();
    private final PresetAgentCatalog catalog = mock(PresetAgentCatalog.class);
    private final PresetAgentInitializer initializer = new PresetAgentInitializer(store,
            new TransactionTemplate(manager), catalog, policies);

    PresetAgentInitializerTest() {
        when(manager.getTransaction(any())).thenReturn(tx);
    }

    @Test
    void modelingRequiresAnExplicitPlacementAndNeverChangesTheSourcePreset() {
        var definition = JSON.createObjectNode().put("kind", "gewu-modeling").put("applicationId", "gewu");
        when(catalog.presets()).thenReturn(List.of(new PresetAgentCatalog.Preset(
                "gewu-modeling", "Modeling", 6, "gewu", definition, List.of())));
        assertEquals(new PresetAgentInitializer.Result(0, 0), initializer.reconcileDomain("unbound"));
        when(store.modelingApplication("domain")).thenReturn("app-fixture");
        assertEquals(new PresetAgentInitializer.Result(1, 0), initializer.reconcileDomain("domain"));
        verify(store).insert(any(), isNull(), eq("Modeling"), eq("ACTIVE"), eq(1),
                eq(definition.deepCopy().put("applicationId", "app-fixture").toString()), isNull(), isNull(), eq(false));
        assertEquals("gewu", definition.get("applicationId").asText());
    }

    @Test
    void repairsPlacementAndGrantsOnlyNewPresetsBeforeCommitting() {
        var newDefinition = JSON.createObjectNode().put("kind", "regular");
        var edges = List.of(new Reference(TargetKind.SKILL, "example", "agent.skill"));
        var existing = existing();
        when(catalog.presets()).thenReturn(List.of(
                new PresetAgentCatalog.Preset("analysis", "Analyst", 1, "agents", existing.definition(), List.of()),
                new PresetAgentCatalog.Preset("regular", "Assistant", 0, "agents", newDefinition, edges)));
        when(store.presetAgents("domain", List.of("analysis", "regular"))).thenReturn(List.of(existing));
        when(store.updatePresetPlacement(existing.key(), 1, "agents")).thenReturn(1);

        assertEquals(new PresetAgentInitializer.Result(1, 1), initializer.initializeDomain("domain"));

        var key = ArgumentCaptor.forClass(Key.class);
        var order = inOrder(store, policies, manager);
        order.verify(store).lockDomain("domain");
        order.verify(store).presetAgents("domain", List.of("analysis", "regular"));
        order.verify(store).updatePresetPlacement(existing.key(), 1, "agents");
        order.verify(store).insert(key.capture(), isNull(), eq("Assistant"), eq("ACTIVE"), eq(1),
                eq(newDefinition.toString()), isNull(), isNull(), eq(false));
        assertEquals("domain", key.getValue().domainId());
        assertEquals(Kind.AGENT, key.getValue().kind());
        assertDoesNotThrow(() -> UUID.fromString(key.getValue().id()));
        order.verify(store).insertReferences(key.getValue(), edges);
        order.verify(policies).initialize("domain", List.of(key.getValue().id()));
        order.verify(manager).commit(tx);
    }

    @Test
    void doesNotGrantExistingPresetsAgain() {
        var existing = existing();
        when(catalog.presets()).thenReturn(List.of(
                new PresetAgentCatalog.Preset("analysis", "Analyst", 1, "agents", existing.definition(), List.of())));
        when(store.presetAgents("domain", List.of("analysis"))).thenReturn(List.of(
                new StoredRecord("domain", Kind.AGENT, "installed", null, "Edited", "ACTIVE", 4, "100",
                        "", "", existing.definition(), List.of())));
        assertEquals(new PresetAgentInitializer.Result(0, 0), initializer.initializeDomain("domain"));
        verify(store).lockDomain("domain");
        verifyNoInteractions(policies);
    }

    @Test
    void reconcileDomainInsertsMissingFixedIdAgentsWithoutTouchingExistingDefinitionsOrGrants() {
        var existing = existing();
        var retrieverDef = JSON.createObjectNode().put("kind", "retrieval");
        String retrieverId = "dd3b91b9-9214-4aa6-9937-fb07fd37b232";
        when(catalog.presets()).thenReturn(List.of(
                new PresetAgentCatalog.Preset(null, "analysis", "Analyst", 1, "agents", List.of(), existing.definition(), List.of()),
                new PresetAgentCatalog.Preset(retrieverId, "retrieval", "Data retrieval", 5, null, List.of(), retrieverDef, List.of())));
        when(store.presetAgents("domain", List.of("analysis", "retrieval"))).thenReturn(List.of(existing));

        assertEquals(new PresetAgentInitializer.Result(1, 0), initializer.reconcileDomain("domain"));

        verify(store, never()).updatePresetPlacement(any(), anyInt(), any());
        var expectedKey = new Key("domain", Kind.AGENT, retrieverId);
        verify(store).insert(eq(expectedKey), isNull(), eq("Data retrieval"), eq("ACTIVE"), eq(1),
                eq(retrieverDef.toString()), isNull(), isNull(), eq(false));
        verify(policies).initializeIfAbsent("domain", List.of(retrieverId));
        verify(policies, never()).initialize(any(), any());
    }

    private static StoredRecord existing() {
        return new StoredRecord("domain", Kind.AGENT, "installed", null, "Edited", "ACTIVE", 4, "100",
                "", "", JSON.createObjectNode().put("kind", "analysis"), List.of());
    }
}
