package io.ontomato.dataengine.productstorage;

import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;

class PresetAgentCatalogTest {
    @Test
    void packagedPresetsMatchTheirStoredDefinitions() throws Exception {
        var catalog = new PresetAgentCatalog(new ObjectMapper());
        var presets = catalog.presets();
        assertTrue(presets.stream().anyMatch(preset -> preset.kind().equals("regular")));
        var retrieval = catalog.findByKind("retrieval").orElseThrow();
        assertEquals("dd3b91b9-9214-4aa6-9937-fb07fd37b232", retrieval.id());
        assertNull(retrieval.applicationId());
        assertTrue(retrieval.definition().get("skills").isEmpty());
        assertEquals(2, retrieval.builtInSkills().size());
        assertEquals(java.util.Set.of("retrieval", "retrieval-session"), retrieval.supportedCallbacks());
        for (var preset : presets) {
            assertEquals(preset.kind(), preset.definition().get("kind").textValue());
            assertEquals(preset.name(), preset.definition().get("name").textValue());
            assertEquals(preset.sortOrder(), preset.definition().get("sortOrder").intValue());
            assertEquals(preset.applicationId(), preset.definition().get("applicationId").textValue());
            assertNotNull(preset.references());
        }
    }
}
